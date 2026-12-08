import asyncio
import hashlib
import json
import logging
import subprocess
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import FastAPI, File, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from backend.db import (
    DatabaseUnavailable,
    check_database_connection,
    get_session_factory,
)
from backend.models import Media, User
from backend.seed import DEV_USER_ID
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

# Enable CORS for frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://localhost:5174"],
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Base directory
BASE_DIR = Path(__file__).resolve().parent

# Storage directories
STAGING_DIR = BASE_DIR / "staging"
UPLOAD_DIR = BASE_DIR / "uploads"
METADATA_DIR = BASE_DIR / "metadata"

# Create directories if they don't exist
for directory in [STAGING_DIR, UPLOAD_DIR, METADATA_DIR]:
    directory.mkdir(parents=True, exist_ok=True)

# Metadata file
METADATA_FILE = METADATA_DIR / "videos.json"

# Initialize metadata file if it doesn't exist
if not METADATA_FILE.exists():
    METADATA_FILE.write_text("[]")


# Upload configuration
MAX_FILE_SIZE = 500 * 1024 * 1024  # 500 MB
CHUNK_SIZE = 1024 * 1024  # 1 MB

FFPROBE_TIMEOUT = 20
FFMPEG_TIMEOUT = 300

MAX_FILE_SIZE = 500 * 1024 * 1024  # 500 MB
CHUNK_SIZE = 1024 * 1024  # 1 MB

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
# Allowed extensions and MIME types
ALLOWED_EXTENSIONS = {".mp4": "mp4", ".mov": "mov", ".webm": "webm"}


def load_metadata():
    """Load video metadata from JSON file"""
    try:
        content = METADATA_FILE.read_text()
        return json.loads(content) if content else []
    except (json.JSONDecodeError, FileNotFoundError):
        return []


def save_metadata(metadata):
    """Save video metadata to JSON file"""
    METADATA_FILE.write_text(json.dumps(metadata, indent=2))


def validate_video(file_path: Path, original_filename: str, mime_type: str):

    # STEP 1: Extension validation
    extension = Path(original_filename).suffix.lower()

    if extension not in ALLOWED_FORMATS:
        raise HTTPException(415, "Unsupported file extension")

    # STEP 2: MIME validation
    mime_type = (mime_type or "").split(";")[0].strip().lower()

    allowed_mimes = ALLOWED_MIME_TYPES[extension]

    if (
        mime_type
        and mime_type != "application/octet-stream"
        and mime_type not in allowed_mimes
    ):
        raise HTTPException(415, "Unsupported MIME type")

    try:
        # STEP 3: FFprobe validation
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
            timeout=20,
            check=False,
        )

        if probe.returncode != 0:
            raise HTTPException(422, "Invalid video file")

        data = json.loads(probe.stdout)

        # STEP 4: Validate actual container format
        format_name = data.get("format", {}).get("format_name", "")
        detected_formats = set(format_name.split(","))

        if not detected_formats.intersection(ALLOWED_FORMATS[extension]):
            raise HTTPException(415, "Invalid video container")

        # STEP 5: Check for actual video stream
        video_streams = [
            stream
            for stream in data.get("streams", [])
            if stream.get("codec_type") == "video"
            and not stream.get("disposition", {}).get("attached_pic", 0)
        ]

        if not video_streams:
            raise HTTPException(422, "No video stream found")

        # STEP 6: FFmpeg decoding validation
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
            timeout=300,
        )

        if result.returncode != 0:
            print("FFmpeg error:", result.stderr[-1000:])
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


@app.post("/upload", status_code=201)
async def upload_video(file: UploadFile = File(...)):

    original_filename = Path(file.filename or "").name
    extension = Path(original_filename).suffix.lower()
    uploaded_content_type = (file.content_type or "application/octet-stream").split(";")[
        0
    ].strip().lower()

    temp_id = uuid4().hex
    staging_path = STAGING_DIR / f"{temp_id}.part"

    try:
        # STEP 1: stream the upload, enforce the size limit, and hash in one pass.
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

        # STEP 2: video validation.
        await asyncio.to_thread(
            validate_video, staging_path, original_filename, uploaded_content_type
        )
        content_type = MEDIA_CONTENT_TYPES[extension]

        # STEP 3: confirm the development owner is seeded.
        with get_session_factory()() as session:
            if session.get(User, DEV_USER_ID) is None:
                raise HTTPException(
                    500,
                    "Development user is not seeded. Run `python -m backend.seed` "
                    "before uploading.",
                )

        # STEP 4: generate the media identity and its safe relative key.
        sha256_hex = hasher.hexdigest()
        media_id = uuid4()
        key = media_storage_key(DEV_USER_ID, media_id, extension)

        # STEP 5: persist the bytes outside the repository.
        get_storage().save(staging_path, key)

        # STEP 6: insert metadata and commit. The unique (owner_id, sha256)
        # constraint is the final authority on duplicates.
        try:
            with get_session_factory()() as session:
                session.add(
                    Media(
                        id=media_id,
                        owner_id=DEV_USER_ID,
                        original_filename=original_filename,
                        content_type=content_type,
                        size_bytes=total_size,
                        storage_key=key,
                        sha256=sha256_hex,
                        status="ready",
                    )
                )
                session.commit()
        except IntegrityError as exc:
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
            _delete_stored_object(key)
            logger.error(
                "Failed to insert media metadata (key=%s): %s",
                key,
                type(exc).__name__,
            )
            raise HTTPException(500, "Failed to save media metadata") from None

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
    except (ValueError, TypeError, AttributeError):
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
async def get_videos():
    """List the development user's uploaded videos from PostgreSQL."""
    try:
        with get_session_factory()() as session:
            media_rows = session.scalars(
                select(Media)
                .where(Media.owner_id == DEV_USER_ID)
                .order_by(Media.created_at.asc(), Media.id.asc())
            ).all()
            return [
                {
                    "video_id": media.id.hex,
                    "original_filename": media.original_filename,
                    "file_size": media.size_bytes,
                    "uploaded_at": media.created_at.isoformat(),
                }
                for media in media_rows
            ]
    except SQLAlchemyError:
        raise HTTPException(503, "Database unavailable") from None


@app.get("/videos/{video_id}/stream")
async def stream_video(
    video_id: str,
    range_header: str | None = Header(default=None, alias="Range"),
):
    """Stream a stored video with single-range support for seeking."""
    media_id = _parse_media_id(video_id)
    if media_id is None:
        raise HTTPException(404, "Video not found")

    try:
        with get_session_factory()() as session:
            media = session.get(Media, media_id)
            if media is None or media.owner_id != DEV_USER_ID:
                raise HTTPException(404, "Video not found")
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
