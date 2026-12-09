"""Import legacy JSON metadata and video files into PostgreSQL and storage.

``python -m backend.migrate_legacy`` reads ``backend/metadata/videos.json`` and
copies each referenced file from ``backend/uploads/`` into the configured
storage root. Existing video IDs are preserved, bytes are hashed with SHA-256,
and every record is committed independently so one bad row does not abort the
whole import.

The import is idempotent: a video ID that already has a ``media`` row is skipped,
and duplicate content (same owner and SHA-256) is reported rather than inserted.
The legacy JSON file and the original uploads are never modified or moved.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from backend.config import PROJECT_ROOT
from backend.db import get_session_factory
from backend.models import Media
from backend.seed import DEV_USER_ID, seed_dev_user
from backend.storage import (
    InvalidStorageKey,
    LocalStorage,
    StorageObjectNotFound,
    get_storage,
    media_storage_key,
)

DEFAULT_METADATA_PATH = PROJECT_ROOT / "backend" / "metadata" / "videos.json"
DEFAULT_UPLOADS_DIR = PROJECT_ROOT / "backend" / "uploads"

# Kept local so the importer never imports the FastAPI application module.
SUPPORTED_EXTENSIONS = {".mp4", ".mov", ".webm"}
CONTENT_TYPES = {
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
}
_HASH_CHUNK_SIZE = 1024 * 1024
_DUPLICATE_HASH_CONSTRAINT = "uq_media_owner_sha256"


@dataclass
class ImportReport:
    """Outcome of one legacy import run."""

    imported: list[str] = field(default_factory=list)
    already_imported: list[str] = field(default_factory=list)
    duplicates: list[tuple[str, str]] = field(default_factory=list)
    missing: list[tuple[str, str]] = field(default_factory=list)
    conflicts: list[tuple[str, str]] = field(default_factory=list)
    errors: list[tuple[str, str]] = field(default_factory=list)
    warnings: list[tuple[str, str]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """Return whether every record was imported or safely skipped."""
        return not (self.missing or self.conflicts or self.errors)

    def print(self) -> None:
        for video_id in self.imported:
            print(f"  imported {video_id}")
        for video_id in self.already_imported:
            print(f"  already imported {video_id}")
        for video_id, reason in self.duplicates:
            print(f"  duplicate {video_id}: {reason}")
        for video_id, reason in self.missing:
            print(f"  missing {video_id}: {reason}")
        for video_id, reason in self.conflicts:
            print(f"  conflict {video_id}: {reason}")
        for video_id, reason in self.errors:
            print(f"  error {video_id}: {reason}")
        for video_id, reason in self.warnings:
            print(f"  warning {video_id}: {reason}")

        print(
            "Summary: "
            f"imported={len(self.imported)}, "
            f"already_imported={len(self.already_imported)}, "
            f"duplicates={len(self.duplicates)}, "
            f"missing={len(self.missing)}, "
            f"conflicts={len(self.conflicts)}, "
            f"errors={len(self.errors)}"
        )


def _load_records(metadata_path: Path) -> list[object]:
    """Read the legacy JSON array; a malformed file is a fatal error."""
    content = metadata_path.read_text(encoding="utf-8")
    records = json.loads(content)
    if not isinstance(records, list):
        raise ValueError("legacy metadata must be a JSON array")
    return records


def _parse_video_id(value: object) -> UUID | None:
    if not isinstance(value, str):
        return None
    try:
        return UUID(hex=value)
    except (ValueError, TypeError):
        return None


def _safe_filename(value: object) -> str | None:
    """Accept a bare file name with no directory component or traversal."""
    if not isinstance(value, str) or not value or "\x00" in value:
        return None
    if "/" in value or "\\" in value:
        return None
    if value in {".", ".."} or Path(value).name != value:
        return None
    return value


def _normalize_extension(record: dict, filename: str) -> str | None:
    """Prefer the physical file's suffix; fall back to the legacy field."""
    suffix = Path(filename).suffix.lower()
    raw = record.get("extension")
    declared = raw.lower() if isinstance(raw, str) and raw else ""
    if declared and not declared.startswith("."):
        declared = f".{declared}"
    if declared and declared not in SUPPORTED_EXTENSIONS:
        return None
    extension = suffix or declared
    if not extension.startswith("."):
        extension = f".{extension}"
    return extension if extension in SUPPORTED_EXTENSIONS else None


def _parse_uploaded_at(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed.astimezone(timezone.utc)


def _sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as file_obj:
        while chunk := file_obj.read(_HASH_CHUNK_SIZE):
            hasher.update(chunk)
    return hasher.hexdigest()


def _sha256_stored(storage: LocalStorage, key: str) -> str | None:
    try:
        with storage.open(key) as file_obj:
            hasher = hashlib.sha256()
            while chunk := file_obj.read(_HASH_CHUNK_SIZE):
                hasher.update(chunk)
        return hasher.hexdigest()
    except StorageObjectNotFound:
        return None


def _copy_into_storage(
    source: Path, key: str, sha256_hex: str, storage: LocalStorage
) -> bool:
    """Copy ``source`` to ``key`` and return whether a new object was created.

    ``LocalStorage.save`` moves its argument, so the caller's file is first
    copied to a temporary path. An existing object is reused only when its bytes
    match the expected hash; otherwise the import reports a conflict.
    """
    with tempfile.TemporaryDirectory() as temp_dir:
        staged = Path(temp_dir) / source.name
        shutil.copy2(source, staged)
        try:
            storage.save(staged, key)
            return True
        except FileExistsError:
            if _sha256_stored(storage, key) == sha256_hex:
                return False
            raise FileExistsError("storage key already holds different content")


def _record_video_id(record: object) -> str:
    if isinstance(record, dict):
        value = record.get("video_id")
        if isinstance(value, str):
            return value
    return "<unknown>"


def _import_record(
    record: object,
    uploads_dir: Path,
    session: Session,
    storage: LocalStorage,
    seen_hashes: set[str],
    report: ImportReport,
) -> None:
    if not isinstance(record, dict):
        report.errors.append(("<unknown>", "record is not a JSON object"))
        return

    video_id = _parse_video_id(record.get("video_id"))
    if video_id is None:
        report.errors.append((_record_video_id(record), "invalid video_id"))
        return
    video_id_hex = video_id.hex

    if session.get(Media, video_id) is not None:
        report.already_imported.append(video_id_hex)
        return

    filename = _safe_filename(record.get("filename"))
    if filename is None:
        report.errors.append((video_id_hex, "unsafe or missing filename"))
        return

    # The physical name is a UUID; the library must show the human name.
    display_name = _safe_filename(record.get("original_filename")) or filename

    extension = _normalize_extension(record, filename)
    if extension is None:
        report.errors.append((video_id_hex, "unsupported file extension"))
        return

    source = uploads_dir / filename
    if not source.is_file():
        report.missing.append((video_id_hex, f"file not found: {source}"))
        return

    sha256_hex = _sha256_file(source)
    if sha256_hex in seen_hashes:
        report.duplicates.append(
            (video_id_hex, "content already imported earlier in this run")
        )
        return

    existing = session.scalar(
        select(Media).where(
            Media.owner_id == DEV_USER_ID, Media.sha256 == sha256_hex
        )
    )
    if existing is not None:
        report.duplicates.append(
            (video_id_hex, f"content already imported as {existing.id.hex}")
        )
        return

    uploaded_at = _parse_uploaded_at(record.get("uploaded_at"))
    if uploaded_at is None:
        report.errors.append((video_id_hex, "invalid uploaded_at timestamp"))
        return

    try:
        key = media_storage_key(DEV_USER_ID, video_id, extension)
    except InvalidStorageKey as exc:
        report.errors.append((video_id_hex, f"invalid storage key: {exc}"))
        return

    try:
        created = _copy_into_storage(source, key, sha256_hex, storage)
    except (OSError, ValueError) as exc:
        report.conflicts.append(
            (video_id_hex, f"could not store file: {type(exc).__name__}")
        )
        return

    legacy_size = record.get("file_size")
    actual_size = source.stat().st_size
    if isinstance(legacy_size, int) and legacy_size != actual_size:
        report.warnings.append(
            (
                video_id_hex,
                f"legacy size {legacy_size} differs from file size {actual_size}",
            )
        )

    media = Media(
        id=video_id,
        owner_id=DEV_USER_ID,
        original_filename=display_name,
        content_type=CONTENT_TYPES[extension],
        size_bytes=actual_size,
        storage_key=key,
        sha256=sha256_hex,
        status="ready",
        created_at=uploaded_at,
    )
    session.add(media)

    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        if created:
            _delete_quietly(storage, key)
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        if constraint == _DUPLICATE_HASH_CONSTRAINT or _DUPLICATE_HASH_CONSTRAINT in str(
            exc
        ):
            report.duplicates.append(
                (video_id_hex, "content was imported concurrently")
            )
        else:
            report.errors.append((video_id_hex, "database integrity error"))
        return
    except SQLAlchemyError:
        session.rollback()
        if created:
            _delete_quietly(storage, key)
        report.errors.append((video_id_hex, "database error"))
        return

    seen_hashes.add(sha256_hex)
    report.imported.append(video_id_hex)


def _delete_quietly(storage: LocalStorage, key: str) -> None:
    """Best-effort compensation; cleanup failures must not mask the real error."""
    try:
        storage.delete(key)
    except (OSError, ValueError):
        pass


def run_import(
    metadata_path: Path,
    uploads_dir: Path,
    session_factory: sessionmaker[Session],
    storage: LocalStorage,
) -> ImportReport:
    """Import every record, committing each success independently."""
    records = _load_records(metadata_path)
    report = ImportReport()

    with session_factory() as session:
        seed_dev_user(session)
        seen_hashes: set[str] = set()
        for record in records:
            _import_record(
                record, uploads_dir, session, storage, seen_hashes, report
            )

    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Import legacy JSON video metadata into PostgreSQL.",
    )
    parser.add_argument(
        "--metadata",
        type=Path,
        default=DEFAULT_METADATA_PATH,
        help="path to the legacy videos.json file",
    )
    parser.add_argument(
        "--uploads",
        type=Path,
        default=DEFAULT_UPLOADS_DIR,
        help="directory holding the legacy video files",
    )
    args = parser.parse_args(argv)

    print(f"Legacy import from {args.metadata}")
    try:
        report = run_import(
            args.metadata,
            args.uploads,
            get_session_factory(),
            get_storage(),
        )
    except (OSError, ValueError, json.JSONDecodeError, SQLAlchemyError, ValidationError):
        print(
            "Legacy import failed. Check DATABASE_URL, the metadata path, and "
            "that `alembic upgrade head` has run.",
            file=sys.stderr,
        )
        return 1

    report.print()
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
