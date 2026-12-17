import asyncio
import hashlib
import json
import logging
import subprocess
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from backend.auth_http import router as auth_router
from backend.auth_http import get_authenticated_session
from backend.auth_sessions import AuthenticatedSession
from backend.auth_routes import router as auth_flows_router
from backend.account_routes import router as account_router
from backend.playback import router as playback_router, validate_stream
from backend.db import (
    DatabaseUnavailable,
    check_database_connection,
    get_session_factory,
)
from backend.models import AccountSession, Media, Plan, User
from backend.storage import StorageObjectNotFound, get_storage, media_storage_key

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Fail startup with a safe message when PostgreSQL is not ready."""
    try:
        check_database_connection()
    except (DatabaseUnavailable, ValidationError):
        raise RuntimeError(
            "WatchCove startup preflight failed. Check DATABASE_URL, "
            "MEDIA_STORAGE_ROOT, and PostgreSQL availability."
        ) from None
    yield


app = FastAPI(lifespan=lifespan)
app.include_router(auth_router)
app.include_router(auth_flows_router)
app.include_router(account_router)
app.include_router(playback_router)


@app.middleware("http")
async def private_response_cache(request, call_next):
    response = await call_next(request)
    if request.url.path == "/videos" or request.url.path.startswith("/videos/"):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Vary"] = "Cookie"
    return response

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://localhost:5174"],
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

BASE_DIR = Path(__file__).resolve().parent
STAGING_DIR = BASE_DIR / "staging"
STAGING_DIR.mkdir(parents=True, exist_ok=True)

MAX_FILE_SIZE = 500 * 1024 * 1024  # 500 MB
CHUNK_SIZE = 1024 * 1024  # 1 MB

FFPROBE_TIMEOUT = 20
FFMPEG_TIMEOUT = 300

ALLOWED_MIME_TYPES = {
    ".mp4": {"video/mp4"},
    ".mov": {"video/quicktime", "video/mp4"},
    ".webm": {"video/webm"},
}

ALLOWED_FORMATS = {
    ".mp4": {"mov", "mp4", "m4a", "3gp", "3g2", "mj2"},
    ".mov": {"mov", "mp4", "m4a", "3gp", "3g2", "mj2"},
    ".webm": {"matroska", "webm"},
}
MEDIA_CONTENT_TYPES = {
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
}


def validate_video(file_path: Path, original_filename: str, mime_type: str):
    extension = Path(original_filename).suffix.lower()

    if extension not in ALLOWED_FORMATS:
        raise HTTPException(415, "Unsupported file extension")

    mime_type = (mime_type or "").split(";")[0].strip().lower()

    allowed_mimes = ALLOWED_MIME_TYPES[extension]

    if (
        mime_type
        and mime_type != "application/octet-stream"
        and mime_type not in allowed_mimes
    ):
        raise HTTPException(415, "Unsupported MIME type")

    try:
        probe = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_format",
                "-show_streams",
                "-of",
                "json",
                str(file_path),
            ],
            capture_output=True,
            text=True,
            timeout=FFPROBE_TIMEOUT,
            check=False,
        )

        if probe.returncode != 0:
            raise HTTPException(422, "Invalid video file")

        data = json.loads(probe.stdout)

        format_name = data.get("format", {}).get("format_name", "")
        detected_formats = set(format_name.split(","))

        if not detected_formats.intersection(ALLOWED_FORMATS[extension]):
            raise HTTPException(415, "Invalid video container")

        video_streams = [
            stream
            for stream in data.get("streams", [])
            if stream.get("codec_type") == "video"
            and not stream.get("disposition", {}).get("attached_pic", 0)
        ]

        if not video_streams:
            raise HTTPException(422, "No video stream found")

        result = subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-xerror",
                "-i",
                str(file_path),
                "-map",
                "0:{}".format(video_streams[0]["index"]),
                "-f",
                "null",
                "-",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            timeout=FFMPEG_TIMEOUT,
        )

        if result.returncode != 0:
            logger.error(
                "FFmpeg decoding failed (exit=%s): %s",
                result.returncode,
                result.stderr[-1000:],
            )
            raise HTTPException(422, "Video decoding failed")

        return True

    except subprocess.TimeoutExpired:
        raise HTTPException(422, "Video validation timed out")

    except FileNotFoundError:
        raise HTTPException(500, "FFmpeg or FFprobe not found")

    except json.JSONDecodeError:
        raise HTTPException(422, "Invalid video metadata")


def _delete_stored_object(key: str) -> None:
    """Remove a stored object, logging rather than raising on failure."""
    try:
        get_storage().delete(key)
    except Exception as exc:  # pragma: no cover - defensive
        logger.error(
            "Failed to remove stored media object (key=%s): %s",
            key,
            type(exc).__name__,
        )


_DUPLICATE_HASH_CONSTRAINT = "uq_media_owner_sha256"


def _compensate_upload(media_id: UUID, owner_id: UUID, key: str) -> None:
    """Delete only after a fresh transaction proves the upload did not commit.

    Waiting for the account lock also waits for any still-finishing original
    transaction. If PostgreSQL is unavailable, preserve the bytes for repair.
    """
    try:
        with get_session_factory()() as session:
            session.scalar(select(User).where(User.id == owner_id).with_for_update())
            if session.get(Media, media_id) is None:
                _delete_stored_object(key)
    except SQLAlchemyError:
        logger.error("Upload commit outcome unavailable; stored object retained for reconciliation")


def _is_duplicate_hash_error(exc: IntegrityError) -> bool:
    """Return whether an integrity failure is the duplicate-hash constraint.

    The ``(owner_id, sha256)`` unique constraint is the application's duplicate
    detector. Other integrity failures (foreign-key, schema, storage-key) must
    be reported as server errors rather than "already uploaded".
    """
    orig = getattr(exc, "orig", None)
    diag = getattr(orig, "diag", None)
    constraint = getattr(diag, "constraint_name", None)
    if constraint is not None:
        return constraint == _DUPLICATE_HASH_CONSTRAINT
    return _DUPLICATE_HASH_CONSTRAINT in str(exc)


def _require_current_media_session(session, authenticated: AuthenticatedSession) -> None:
    """Call under the account lock before publishing a validated upload."""
    current = session.get(AccountSession, authenticated.session.id, populate_existing=True)
    now = datetime.now(UTC)
    if (current is None or current.user_id != authenticated.user.id
            or current.revoked_at is not None
            or min(current.idle_expires_at, current.absolute_expires_at) <= now):
        raise HTTPException(401, "Authentication required")


@app.post("/upload", status_code=201)
async def upload_video(
    file: UploadFile = File(...),
    authenticated: AuthenticatedSession = Depends(get_authenticated_session),
):

    original_filename = Path(file.filename or "").name
    extension = Path(original_filename).suffix.lower()
    uploaded_content_type = (file.content_type or "application/octet-stream").split(";")[
        0
    ].strip().lower()

    temp_id = uuid4().hex
    staging_path = STAGING_DIR / f"{temp_id}.part"

    try:
        total_size = 0
        hasher = hashlib.sha256()

        with staging_path.open("wb") as buffer:
            while chunk := await file.read(CHUNK_SIZE):
                total_size += len(chunk)
                if total_size > MAX_FILE_SIZE:
                    raise HTTPException(413, "File exceeds 500 MB limit")
                hasher.update(chunk)
                buffer.write(chunk)

        if total_size == 0:
            raise HTTPException(400, "Empty file")

        await asyncio.to_thread(
            validate_video, staging_path, original_filename, uploaded_content_type
        )
        content_type = MEDIA_CONTENT_TYPES[extension]

        sha256_hex = hasher.hexdigest()
        media_id = uuid4()
        owner_id = authenticated.user.id
        key = media_storage_key(owner_id, media_id, extension)

        # The unique (owner_id, sha256) constraint is the final authority on
        # duplicates.
        stored = False
        try:
            with get_session_factory()() as session:
                # Serialize uploads for one account so quota checks cannot race.
                owner = session.scalar(select(User).where(User.id == owner_id).with_for_update())
                if owner is None or owner.status != "active" or owner.email_verified_at is None:
                    raise HTTPException(401, "Authentication required")
                _require_current_media_session(session, authenticated)
                policy = session.get(Plan, owner.plan_name)
                used = session.scalar(select(func.coalesce(func.sum(Media.size_bytes), 0)).where(Media.owner_id == owner_id))
                if used + total_size > policy.quota_bytes:
                    raise HTTPException(413, "Storage quota exceeded")
                get_storage().save(staging_path, key)
                stored = True
                session.add(
                    Media(
                        id=media_id,
                        owner_id=owner_id,
                        original_filename=original_filename,
                        title=original_filename,
                        content_type=content_type,
                        size_bytes=total_size,
                        storage_key=key,
                        sha256=sha256_hex,
                        status="ready",
                    )
                )
                session.commit()
        except IntegrityError as exc:
            if stored:
                _delete_stored_object(key)
            if _is_duplicate_hash_error(exc):
                raise HTTPException(
                    409, "This video has already been uploaded"
                ) from None
            logger.error(
                "Failed to insert media metadata (key=%s): %s",
                key,
                type(exc).__name__,
            )
            raise HTTPException(500, "Failed to save media metadata") from None
        except SQLAlchemyError as exc:
            if stored:
                _compensate_upload(media_id, owner_id, key)
            logger.error(
                "Failed to insert media metadata (key=%s): %s",
                key,
                type(exc).__name__,
            )
            raise HTTPException(500, "Failed to save media metadata") from None
        except OSError as exc:
            # A storage adapter can fail after publishing the final key.
            # The generated key belongs only to this attempt unless it collided.
            if not isinstance(exc, FileExistsError):
                _delete_stored_object(key)
            logger.error("Failed to save media object: %s", type(exc).__name__)
            raise HTTPException(503, "Media storage unavailable") from None

        return {"video_id": media_id.hex, "original_filename": original_filename}

    finally:
        await file.close()

        if staging_path.exists():
            staging_path.unlink()


@dataclass(frozen=True)
class _ByteRange:
    """A single satisfiable inclusive byte range."""

    start: int
    end: int  # inclusive


# Sentinel for a syntactically valid but unsatisfiable range (416). Distinct
# from None, which means "ignore the Range header and serve the full file".
_RANGE_UNSATISFIABLE = object()


def _parse_media_id(video_id: str) -> UUID | None:
    """Parse a 32-hex media id, returning None when it is malformed."""
    try:
        return UUID(hex=video_id)
    except (ValueError, TypeError):
        return None


def _parse_range_header(
    range_header: str | None, file_size: int
) -> _ByteRange | None | object:
    """Parse a single byte range (single-range-only policy).

    Returns ``_ByteRange`` for a satisfiable range, ``None`` when the header
    should be ignored (missing, malformed, unsupported unit, or a multi-range
    request), or ``_RANGE_UNSATISFIABLE`` for a valid but unsatisfiable range.
    """
    if not range_header:
        return None

    unit, separator, spec = range_header.strip().partition("=")
    if not separator or unit.strip().lower() != "bytes":
        return None

    # Multi-range requests are not supported; serving the full file is safer
    # than claiming partial support.
    if "," in spec:
        return None

    spec = spec.strip()
    start_text, dash, end_text = spec.partition("-")
    if not dash:
        return None  # no "-" separator, e.g. "bytes=123"

    start_text = start_text.strip()
    end_text = end_text.strip()

    try:
        if start_text and end_text:
            start = int(start_text)
            end = int(end_text)
        elif start_text:  # "bytes=N-" open-ended
            start = int(start_text)
            end = file_size - 1
        elif end_text:  # "bytes=-N" suffix
            if not end_text.isdigit():
                return None  # negative or non-numeric suffix length
            suffix_length = int(end_text)
            if suffix_length == 0:
                return _RANGE_UNSATISFIABLE
            start = max(0, file_size - suffix_length)
            end = file_size - 1
        else:  # "bytes=-" or "bytes="
            return None
    except ValueError:
        return None  # non-integer bounds are malformed

    if start < 0:
        return None  # negative bounds are malformed

    if start >= file_size:
        return _RANGE_UNSATISFIABLE

    if end < start:
        return None  # reversed bounds are malformed

    return _ByteRange(start=start, end=min(end, file_size - 1))


@app.get("/videos")
async def get_videos(authenticated: AuthenticatedSession = Depends(get_authenticated_session)):
    """List only the current account's uploaded videos."""
    try:
        with get_session_factory()() as session:
            media_rows = session.scalars(
                select(Media)
                .where(Media.owner_id == authenticated.user.id)
                .order_by(Media.created_at.desc(), Media.id.desc())
            ).all()
            return [
                {
                    "video_id": media.id.hex,
                    "original_filename": media.original_filename,
                    "title": media.title or media.original_filename,
                    "file_size": media.size_bytes,
                    "uploaded_at": media.created_at.isoformat(),
                }
                for media in media_rows
            ]
    except SQLAlchemyError:
        raise HTTPException(503, "Database unavailable") from None


class RenameMediaInput(BaseModel):
    title: str = Field(min_length=1, max_length=255)

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        value = value.strip()
        if not value or any(not character.isprintable() for character in value):
            raise ValueError("Invalid title")
        return value


def _quota_snapshot(owner_id: UUID):
    try:
        with get_session_factory()() as session:
            user = session.get(User, owner_id)
            if user is None or user.status != "active":
                raise HTTPException(401, "Authentication required")
            policy = session.get(Plan, user.plan_name)
            used = session.scalar(
                select(func.coalesce(func.sum(Media.size_bytes), 0))
                .where(Media.owner_id == owner_id)
            )
            return {"used_bytes": used, "quota_bytes": policy.quota_bytes,
                    "remaining_bytes": max(0, policy.quota_bytes - used)}
    except SQLAlchemyError:
        raise HTTPException(503, "Database unavailable") from None


@app.get("/videos/quota")
def get_video_quota(authenticated: AuthenticatedSession = Depends(get_authenticated_session)):
    """Advisory quota snapshot; upload repeats the check under an account lock."""
    return _quota_snapshot(authenticated.user.id)


@app.get("/videos/quota/preflight")
def preflight_video_quota(
    size_bytes: int = Query(gt=0),
    authenticated: AuthenticatedSession = Depends(get_authenticated_session),
):
    snapshot = _quota_snapshot(authenticated.user.id)
    fits = size_bytes <= snapshot["remaining_bytes"]
    return {**snapshot, "fits": fits, "reason": None if fits else "Storage quota exceeded"}


def _owned_media(session, video_id: str, owner_id: UUID, *, lock: bool = False) -> Media:
    media_id = _parse_media_id(video_id)
    if media_id is None:
        raise HTTPException(404, "Video not found")
    query = select(Media).where(Media.id == media_id, Media.owner_id == owner_id)
    if lock:
        query = query.with_for_update()
    media = session.scalar(query)
    if media is None:
        raise HTTPException(404, "Video not found")
    return media


@app.patch("/videos/{video_id}")
def rename_video(
    video_id: str,
    body: RenameMediaInput,
    authenticated: AuthenticatedSession = Depends(get_authenticated_session),
):
    try:
        with get_session_factory()() as session, session.begin():
            media = _owned_media(session, video_id, authenticated.user.id, lock=True)
            media.title = body.title
            return {"video_id": media.id.hex, "title": media.title,
                    "original_filename": media.original_filename}
    except SQLAlchemyError:
        raise HTTPException(503, "Database unavailable") from None


@app.delete("/videos/{video_id}", status_code=204)
def delete_video(
    video_id: str,
    authenticated: AuthenticatedSession = Depends(get_authenticated_session),
) -> Response:
    storage = get_storage()
    tombstone = None
    key = None
    try:
        with get_session_factory()() as session, session.begin():
            media = _owned_media(session, video_id, authenticated.user.id, lock=True)
            key = media.storage_key
            # Hide the file before committing the row deletion. If the commit
            # fails, restore it so the row remains playable.
            tombstone = storage.quarantine(key)
            session.delete(media)
    except Exception as exc:
        if tombstone is not None:
            try:
                with get_session_factory()() as check:
                    check.scalar(select(User).where(User.id == authenticated.user.id).with_for_update())
                    persisted = check.scalar(select(Media).where(Media.storage_key == key).with_for_update())
                    if persisted is None:
                        storage.purge(tombstone)
                    else:
                        storage.restore(tombstone, key)
            except (OSError, SQLAlchemyError):
                logger.error("Media deletion outcome unavailable; deletion journal retained for cleanup")
                raise HTTPException(503, "Media deletion requires repair") from None
        if isinstance(exc, HTTPException):
            raise
        logger.error("Media deletion failed: %s", type(exc).__name__)
        raise HTTPException(503, "Media deletion failed") from None
    try:
        storage.purge(tombstone)
    except OSError:
        logger.exception("Media row deleted but quarantined file requires cleanup")
        raise HTTPException(503, "Media deletion requires cleanup") from None
    return Response(status_code=204)


@app.get("/videos/{video_id}/stream")
async def stream_video(
    video_id: str,
    range_header: str | None = Header(default=None, alias="Range"),
    playback_id: str | None = Query(default=None),
    authenticated: AuthenticatedSession = Depends(get_authenticated_session),
):
    """Stream a stored video with single-range support for seeking."""
    media_id = _parse_media_id(video_id)
    if media_id is None:
        raise HTTPException(404, "Video not found")

    try:
        with get_session_factory()() as session:
            media = session.get(Media, media_id)
            if media is None or media.owner_id != authenticated.user.id:
                raise HTTPException(404, "Video not found")
            validate_stream(session, authenticated.user.id, media_id, playback_id)
            storage_key = media.storage_key
            content_type = media.content_type
            file_size = media.size_bytes
    except SQLAlchemyError:
        raise HTTPException(503, "Database unavailable") from None

    parsed_range = _parse_range_header(range_header, file_size)

    if parsed_range is _RANGE_UNSATISFIABLE:
        return Response(
            status_code=416,
            headers={
                "Content-Range": f"bytes */{file_size}",
                "Accept-Ranges": "bytes",
            },
        )

    try:
        file_obj = get_storage().open(storage_key)
    except StorageObjectNotFound:
        raise HTTPException(404, "Video file not found") from None

    if parsed_range is None:
        return _stream_full_response(file_obj, content_type, file_size)

    return _stream_partial_response(
        file_obj, content_type, file_size, parsed_range.start, parsed_range.end
    )


def _stream_full_response(
    file_obj, content_type: str, file_size: int
) -> StreamingResponse:
    """Stream the whole object, closing the handle when the generator ends."""

    def iter_file():
        try:
            while chunk := file_obj.read(8192):
                yield chunk
        finally:
            file_obj.close()

    return StreamingResponse(
        iter_file(),
        media_type=content_type,
        headers={
            "Accept-Ranges": "bytes",
            "Content-Length": str(file_size),
        },
    )


def _stream_partial_response(
    file_obj, content_type: str, file_size: int, start: int, end: int
) -> StreamingResponse:
    """Stream a single byte range, closing the handle when the generator ends."""
    content_length = end - start + 1

    def iter_file():
        try:
            file_obj.seek(start)
            remaining = content_length
            while remaining > 0:
                data = file_obj.read(min(8192, remaining))
                if not data:
                    break
                remaining -= len(data)
                yield data
        finally:
            file_obj.close()

    return StreamingResponse(
        iter_file(),
        status_code=206,
        media_type=content_type,
        headers={
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(content_length),
        },
    )
