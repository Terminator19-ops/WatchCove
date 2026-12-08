import asyncio
import hashlib
import json
import logging
import subprocess
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, File, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from backend.db import (
    DatabaseUnavailable,
    check_database_connection,
    get_session_factory,
)
from backend.models import Media, User
from backend.seed import DEV_USER_ID
from backend.storage import get_storage, media_storage_key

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


@app.get("/videos")
async def get_videos():
    """Get all uploaded videos metadata"""
    metadata = load_metadata()
    return metadata


@app.get("/videos/{video_id}/stream")
async def stream_video(
    video_id: str,
    range_header: str | None = Header(default=None, alias="Range"),
):
    """Stream a video file with range request support for seeking"""

    from fastapi.responses import StreamingResponse

    metadata = load_metadata()
    video = next((v for v in metadata if v["video_id"] == video_id), None)

    if not video:
        raise HTTPException(404, "Video not found")

    file_path = UPLOAD_DIR / video["filename"]

    if not file_path.exists():
        raise HTTPException(404, "Video file not found")

    # Determine media type based on extension
    extension = video.get("extension", "").lower()
    media_types = {
        ".mp4": "video/mp4",
        ".mov": "video/quicktime",
        ".webm": "video/webm",
    }
    media_type = media_types.get(extension, "video/mp4")

    file_size = file_path.stat().st_size

    # Handle range requests for video seeking
    if range_header:
        # Parse range header (e.g., "bytes=0-1023")
        range_match = range_header.replace("bytes=", "").split("-")
        start = int(range_match[0]) if range_match[0] else 0
        end = int(range_match[1]) if range_match[1] else file_size - 1

        # Ensure valid range
        start = max(0, min(start, file_size - 1))
        end = max(start, min(end, file_size - 1))
        content_length = end - start + 1

        def iter_file():
            with open(file_path, "rb") as f:
                f.seek(start)
                remaining = content_length
                chunk_size = 8192
                while remaining > 0:
                    read_size = min(chunk_size, remaining)
                    data = f.read(read_size)
                    if not data:
                        break
                    remaining -= len(data)
                    yield data

        headers = {
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(content_length),
        }

        return StreamingResponse(
            iter_file(), status_code=206, media_type=media_type, headers=headers
        )

    # Full file response
    def iter_file():
        with open(file_path, "rb") as f:
            while chunk := f.read(8192):
                yield chunk

    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(file_size),
    }

    return StreamingResponse(iter_file(), media_type=media_type, headers=headers)
