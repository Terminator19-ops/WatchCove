"""GET /videos/{video_id}/stream tests (T5-B)."""

from __future__ import annotations

import hashlib
import io
import uuid
from types import SimpleNamespace

from sqlalchemy.exc import OperationalError

from backend import main
from backend.models import Media
from backend.seed import DEV_USER_ID


def _make_video(
    media_env,
    content: bytes = b"0123456789",
    *,
    original_filename: str = "clip.mp4",
    content_type: str = "video/mp4",
) -> SimpleNamespace:
    """Create a media row plus the backing file inside the storage root."""
    media_id = uuid.uuid4()
    key = f"videos/users/{DEV_USER_ID.hex}/media/{media_id.hex}.mp4"
    path = media_env.storage_root / key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)

    with media_env.factory() as session:
        session.add(
            Media(
                id=media_id,
                owner_id=DEV_USER_ID,
                original_filename=original_filename,
                content_type=content_type,
                size_bytes=len(content),
                storage_key=key,
                sha256=hashlib.sha256(content).hexdigest(),
                status="ready",
            )
        )
        session.commit()

    return SimpleNamespace(media_id=media_id, key=key, content=content)


def test_full_file_without_range(media_env) -> None:
    video = _make_video(media_env, content=b"0123456789")

    response = media_env.client.get(f"/videos/{video.media_id.hex}/stream")

    assert response.status_code == 200
    assert response.content == b"0123456789"
    assert response.headers["content-type"] == "video/mp4"
    assert response.headers["content-length"] == "10"
    assert response.headers["accept-ranges"] == "bytes"
    assert "content-range" not in response.headers


def test_partial_range(media_env) -> None:
    video = _make_video(media_env, content=b"0123456789")

    response = media_env.client.get(
        f"/videos/{video.media_id.hex}/stream", headers={"Range": "bytes=2-5"}
    )

    assert response.status_code == 206
    assert response.content == b"2345"
    assert response.headers["content-range"] == "bytes 2-5/10"
    assert response.headers["content-length"] == "4"
    assert response.headers["accept-ranges"] == "bytes"


def test_open_ended_range(media_env) -> None:
    video = _make_video(media_env, content=b"0123456789")

    response = media_env.client.get(
        f"/videos/{video.media_id.hex}/stream", headers={"Range": "bytes=7-"}
    )

    assert response.status_code == 206
    assert response.content == b"789"
    assert response.headers["content-range"] == "bytes 7-9/10"


def test_suffix_range(media_env) -> None:
    video = _make_video(media_env, content=b"0123456789")

    response = media_env.client.get(
        f"/videos/{video.media_id.hex}/stream", headers={"Range": "bytes=-3"}
    )

    assert response.status_code == 206
    assert response.content == b"789"
    assert response.headers["content-range"] == "bytes 7-9/10"


def test_end_beyond_file_size_is_clipped(media_env) -> None:
    video = _make_video(media_env, content=b"0123456789")

    response = media_env.client.get(
        f"/videos/{video.media_id.hex}/stream", headers={"Range": "bytes=5-999"}
    )

    assert response.status_code == 206
    assert response.content == b"56789"
    assert response.headers["content-range"] == "bytes 5-9/10"


def test_unsatisfiable_range_returns_416(media_env) -> None:
    video = _make_video(media_env, content=b"0123456789")

    response = media_env.client.get(
        f"/videos/{video.media_id.hex}/stream", headers={"Range": "bytes=99-"}
    )

    assert response.status_code == 416
    assert response.headers["content-range"] == "bytes */10"


def test_malformed_range_is_ignored(media_env) -> None:
    video = _make_video(media_env, content=b"0123456789")

    response = media_env.client.get(
        f"/videos/{video.media_id.hex}/stream", headers={"Range": "bytes=abc"}
    )

    assert response.status_code == 200
    assert response.content == b"0123456789"


def test_unsupported_range_unit_is_ignored(media_env) -> None:
    video = _make_video(media_env, content=b"0123456789")

    response = media_env.client.get(
        f"/videos/{video.media_id.hex}/stream", headers={"Range": "items=0-3"}
    )

    assert response.status_code == 200
    assert response.content == b"0123456789"


def test_unknown_id_returns_404(media_env) -> None:
    missing = uuid.uuid4()

    response = media_env.client.get(f"/videos/{missing.hex}/stream")

    assert response.status_code == 404


def test_invalid_id_returns_404(media_env) -> None:
    response = media_env.client.get("/videos/not-a-valid-id/stream")
    assert response.status_code == 404


def test_missing_storage_object_returns_404(media_env) -> None:
    media_id = uuid.uuid4()
    key = f"videos/users/{DEV_USER_ID.hex}/media/{media_id.hex}.mp4"
    with media_env.factory() as session:
        session.add(
            Media(
                id=media_id,
                owner_id=DEV_USER_ID,
                original_filename="gone.mp4",
                content_type="video/mp4",
                size_bytes=10,
                storage_key=key,
                sha256="0" * 64,
                status="ready",
            )
        )
        session.commit()

    response = media_env.client.get(f"/videos/{media_id.hex}/stream")

    assert response.status_code == 404


def test_streams_via_storage_adapter_in_bounded_chunks(media_env, monkeypatch) -> None:
    content = b"x" * 100_000
    media_id = uuid.uuid4()
    key = f"videos/users/{DEV_USER_ID.hex}/media/{media_id.hex}.mp4"
    with media_env.factory() as session:
        session.add(
            Media(
                id=media_id,
                owner_id=DEV_USER_ID,
                original_filename="big.mp4",
                content_type="video/mp4",
                size_bytes=len(content),
                storage_key=key,
                sha256=hashlib.sha256(content).hexdigest(),
                status="ready",
            )
        )
        session.commit()

    read_sizes: list[int] = []

    class _TrackingFile:
        def __init__(self, data: bytes) -> None:
            self._io = io.BytesIO(data)

        def read(self, size: int = -1) -> bytes:
            chunk = self._io.read(size)
            read_sizes.append(len(chunk))
            return chunk

        def seek(self, offset: int, whence: int = 0) -> int:
            return self._io.seek(offset, whence)

        def close(self) -> None:
            self._io.close()

    class _FakeStorage:
        def open(self, key: str) -> _TrackingFile:  # noqa: ANN001
            return _TrackingFile(content)

    monkeypatch.setattr(main, "get_storage", lambda: _FakeStorage())

    response = media_env.client.get(f"/videos/{media_id.hex}/stream")

    assert response.status_code == 200
    assert response.content == content
    # No single read should load the whole file into memory.
    assert max(read_sizes) <= 8192


def test_stream_returns_503_when_database_unavailable(media_env, monkeypatch) -> None:
    class _BrokenSession:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def get(self, *args, **kwargs):
            raise OperationalError("SELECT media", None, Exception("connection refused"))

    monkeypatch.setattr(main, "get_session_factory", lambda: _BrokenSession)

    media_id = uuid.uuid4()
    response = media_env.client.get(f"/videos/{media_id.hex}/stream")
    assert response.status_code == 503
