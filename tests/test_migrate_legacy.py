"""Legacy JSON import: copy, hash, preserve IDs, and report failures."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from backend import migrate_legacy
from backend.migrate_legacy import run_import
from backend.models import Media
from backend.seed import DEV_USER_ID, seed_dev_user
from backend.storage import LocalStorage, media_storage_key


@pytest.fixture
def legacy_env(
    tmp_path: Path, schema_engine, monkeypatch: pytest.MonkeyPatch
) -> SimpleNamespace:
    """Isolated storage root, uploads dir, and session factory."""
    fake_repo = tmp_path / "repo"
    fake_repo.mkdir()
    monkeypatch.setattr("backend.storage.PROJECT_ROOT", fake_repo)

    storage_root = tmp_path / "media"
    storage_root.mkdir()
    storage = LocalStorage(storage_root)

    uploads = tmp_path / "uploads"
    uploads.mkdir()

    factory = sessionmaker(bind=schema_engine, expire_on_commit=False)
    with factory() as session:
        seed_dev_user(session)

    return SimpleNamespace(
        uploads=uploads,
        storage=storage,
        storage_root=storage_root,
        factory=factory,
        metadata=tmp_path / "videos.json",
    )


def _record(
    video_id: uuid.UUID,
    filename: str,
    *,
    original_filename: str | None = None,
    uploaded_at: str = "2026-11-20T22:32:09.945461",
    extension: str = ".mp4",
    file_size: int | None = None,
) -> dict:
    return {
        "video_id": video_id.hex,
        "original_filename": original_filename or filename,
        "filename": filename,
        "extension": extension,
        "file_size": file_size if file_size is not None else 0,
        "uploaded_at": uploaded_at,
    }


def _write_metadata(path: Path, records: list[dict]) -> None:
    path.write_text(json.dumps(records, indent=2), encoding="utf-8")


def _write_upload(uploads: Path, name: str, data: bytes) -> Path:
    path = uploads / name
    path.write_bytes(data)
    return path


def _count_media(legacy_env: SimpleNamespace) -> int:
    with legacy_env.factory() as session:
        return session.scalar(select(func.count()).select_from(Media))


def test_import_preserves_ids_copies_files_and_hashes(legacy_env: SimpleNamespace) -> None:
    first_id = uuid.uuid4()
    second_id = uuid.uuid4()
    first_bytes = b"first video bytes"
    second_bytes = b"second video bytes"
    _write_upload(legacy_env.uploads, f"{first_id.hex}.mp4", first_bytes)
    _write_upload(legacy_env.uploads, f"{second_id.hex}.mp4", second_bytes)
    _write_metadata(
        legacy_env.metadata,
        [
            _record(first_id, f"{first_id.hex}.mp4", file_size=len(first_bytes)),
            _record(
                second_id,
                f"{second_id.hex}.mp4",
                uploaded_at="2026-11-23T00:07:35.975042",
                file_size=len(second_bytes),
            ),
        ],
    )
    before = legacy_env.metadata.read_text(encoding="utf-8")

    report = run_import(
        legacy_env.metadata, legacy_env.uploads, legacy_env.factory, legacy_env.storage
    )

    assert report.ok, report.errors
    assert sorted(report.imported) == sorted([first_id.hex, second_id.hex])
    assert _count_media(legacy_env) == 2

    expected_first_key = media_storage_key(DEV_USER_ID, first_id, ".mp4")
    assert (legacy_env.storage_root / expected_first_key).read_bytes() == first_bytes

    with legacy_env.factory() as session:
        media = session.get(Media, first_id)
        assert media is not None
        assert media.owner_id == DEV_USER_ID
        assert media.original_filename == f"{first_id.hex}.mp4"
        assert media.content_type == "video/mp4"
        assert media.size_bytes == len(first_bytes)
        assert media.sha256 == hashlib.sha256(first_bytes).hexdigest()
        assert media.storage_key == expected_first_key
        assert media.status == "ready"
        assert media.created_at == datetime.fromisoformat(
            "2026-11-20T22:32:09.945461"
        ).astimezone(timezone.utc)

    # Copy, not move: the legacy uploads and metadata file are untouched.
    assert (legacy_env.uploads / f"{first_id.hex}.mp4").is_file()
    assert (legacy_env.uploads / f"{second_id.hex}.mp4").is_file()
    assert legacy_env.metadata.read_text(encoding="utf-8") == before


def test_import_is_idempotent(legacy_env: SimpleNamespace) -> None:
    video_id = uuid.uuid4()
    data = b"idempotent bytes"
    _write_upload(legacy_env.uploads, f"{video_id.hex}.mp4", data)
    _write_metadata(
        legacy_env.metadata, [_record(video_id, f"{video_id.hex}.mp4")]
    )

    first = run_import(
        legacy_env.metadata, legacy_env.uploads, legacy_env.factory, legacy_env.storage
    )
    second = run_import(
        legacy_env.metadata, legacy_env.uploads, legacy_env.factory, legacy_env.storage
    )

    assert first.imported == [video_id.hex]
    assert second.imported == []
    assert second.already_imported == [video_id.hex]
    assert _count_media(legacy_env) == 1
    key = media_storage_key(DEV_USER_ID, video_id, ".mp4")
    stored = [p for p in legacy_env.storage_root.rglob("*") if p.is_file()]
    assert stored == [legacy_env.storage_root / key]


def test_missing_file_is_reported_and_other_records_import(
    legacy_env: SimpleNamespace,
) -> None:
    present_id = uuid.uuid4()
    missing_id = uuid.uuid4()
    _write_upload(legacy_env.uploads, f"{present_id.hex}.mp4", b"present")
    _write_metadata(
        legacy_env.metadata,
        [
            _record(present_id, f"{present_id.hex}.mp4"),
            _record(missing_id, f"{missing_id.hex}.mp4"),
        ],
    )

    report = run_import(
        legacy_env.metadata, legacy_env.uploads, legacy_env.factory, legacy_env.storage
    )

    assert report.imported == [present_id.hex]
    assert [video_id for video_id, _ in report.missing] == [missing_id.hex]
    assert report.ok is False
    assert _count_media(legacy_env) == 1


def test_duplicate_hash_is_reported_and_not_inserted(
    legacy_env: SimpleNamespace,
) -> None:
    first_id = uuid.uuid4()
    duplicate_id = uuid.uuid4()
    data = b"identical bytes"
    _write_upload(legacy_env.uploads, f"{first_id.hex}.mp4", data)
    _write_upload(legacy_env.uploads, f"{duplicate_id.hex}.mp4", data)
    _write_metadata(
        legacy_env.metadata,
        [
            _record(first_id, f"{first_id.hex}.mp4"),
            _record(duplicate_id, f"{duplicate_id.hex}.mp4"),
        ],
    )

    report = run_import(
        legacy_env.metadata, legacy_env.uploads, legacy_env.factory, legacy_env.storage
    )

    assert report.imported == [first_id.hex]
    assert [video_id for video_id, _ in report.duplicates] == [duplicate_id.hex]
    assert report.ok is True
    assert _count_media(legacy_env) == 1


def test_duplicate_hash_against_existing_row_is_reported(
    legacy_env: SimpleNamespace,
) -> None:
    data = b"already present elsewhere"
    existing_id = uuid.uuid4()
    record_id = uuid.uuid4()
    with legacy_env.factory() as session:
        session.add(
            Media(
                id=existing_id,
                owner_id=DEV_USER_ID,
                original_filename="existing.mp4",
                content_type="video/mp4",
                size_bytes=len(data),
                storage_key=media_storage_key(DEV_USER_ID, existing_id, ".mp4"),
                sha256=hashlib.sha256(data).hexdigest(),
                status="ready",
            )
        )
        session.commit()

    _write_upload(legacy_env.uploads, f"{record_id.hex}.mp4", data)
    _write_metadata(
        legacy_env.metadata, [_record(record_id, f"{record_id.hex}.mp4")]
    )

    report = run_import(
        legacy_env.metadata, legacy_env.uploads, legacy_env.factory, legacy_env.storage
    )

    assert report.imported == []
    assert [video_id for video_id, _ in report.duplicates] == [record_id.hex]
    assert _count_media(legacy_env) == 1


def test_unsafe_filename_and_invalid_id_are_reported(
    legacy_env: SimpleNamespace,
) -> None:
    _write_metadata(
        legacy_env.metadata,
        [
            {"video_id": "not-a-uuid", "filename": "x.mp4"},
            {**_record(uuid.uuid4(), "../escape.mp4")},
            {**_record(uuid.uuid4(), "ok.mp4"), "extension": ".exe"},
        ],
    )

    report = run_import(
        legacy_env.metadata, legacy_env.uploads, legacy_env.factory, legacy_env.storage
    )

    assert len(report.errors) == 3
    assert report.imported == []
    assert report.ok is False


def test_existing_storage_key_with_different_bytes_is_a_conflict(
    legacy_env: SimpleNamespace,
) -> None:
    video_id = uuid.uuid4()
    _write_upload(legacy_env.uploads, f"{video_id.hex}.mp4", b"new bytes")
    _write_metadata(
        legacy_env.metadata, [_record(video_id, f"{video_id.hex}.mp4")]
    )

    key = media_storage_key(DEV_USER_ID, video_id, ".mp4")
    conflicting = legacy_env.storage_root / key
    conflicting.parent.mkdir(parents=True)
    conflicting.write_bytes(b"different bytes")

    report = run_import(
        legacy_env.metadata, legacy_env.uploads, legacy_env.factory, legacy_env.storage
    )

    assert report.imported == []
    assert [video_id_hex for video_id_hex, _ in report.conflicts] == [video_id.hex]
    assert report.ok is False
    assert _count_media(legacy_env) == 0
    assert conflicting.read_bytes() == b"different bytes"


def test_main_returns_nonzero_when_a_file_is_missing(
    legacy_env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing_id = uuid.uuid4()
    _write_metadata(
        legacy_env.metadata, [_record(missing_id, f"{missing_id.hex}.mp4")]
    )
    monkeypatch.setattr(
        migrate_legacy, "get_session_factory", lambda: legacy_env.factory
    )
    monkeypatch.setattr(migrate_legacy, "get_storage", lambda: legacy_env.storage)

    exit_code = migrate_legacy.main(
        ["--metadata", str(legacy_env.metadata), "--uploads", str(legacy_env.uploads)]
    )

    assert exit_code == 1
    assert _count_media(legacy_env) == 0


def test_import_preserves_legacy_original_filename(
    legacy_env: SimpleNamespace,
) -> None:
    video_id = uuid.uuid4()
    _write_upload(legacy_env.uploads, f"{video_id.hex}.mp4", b"named bytes")
    _write_metadata(
        legacy_env.metadata,
        [
            _record(
                video_id,
                f"{video_id.hex}.mp4",
                original_filename="Holiday clip.mp4",
            )
        ],
    )

    report = run_import(
        legacy_env.metadata, legacy_env.uploads, legacy_env.factory, legacy_env.storage
    )

    assert report.imported == [video_id.hex]
    with legacy_env.factory() as session:
        media = session.get(Media, video_id)
        assert media is not None
        assert media.original_filename == "Holiday clip.mp4"


def test_database_failure_removes_the_new_stored_file(
    legacy_env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    video_id = uuid.uuid4()
    _write_upload(legacy_env.uploads, f"{video_id.hex}.mp4", b"compensated bytes")
    _write_metadata(
        legacy_env.metadata, [_record(video_id, f"{video_id.hex}.mp4")]
    )
    key = media_storage_key(DEV_USER_ID, video_id, ".mp4")
    real_factory = legacy_env.factory

    class _CommitFailingSession:
        def __init__(self) -> None:
            self._session = real_factory()

        def __enter__(self) -> "_CommitFailingSession":
            return self

        def __exit__(self, *args: object) -> bool:
            self._session.close()
            return False

        def __getattr__(self, name: str) -> object:
            return getattr(self._session, name)

        def commit(self) -> None:
            raise IntegrityError("insert", {}, Exception("simulated"))

    monkeypatch.setattr(migrate_legacy, "seed_dev_user", lambda session: None)

    report = run_import(
        legacy_env.metadata,
        legacy_env.uploads,
        lambda: _CommitFailingSession(),
        legacy_env.storage,
    )

    assert report.imported == []
    assert [video_id_hex for video_id_hex, _ in report.errors] == [video_id.hex]
    assert not (legacy_env.storage_root / key).exists()
    assert _count_media(legacy_env) == 0
