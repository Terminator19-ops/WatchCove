"""GET /videos listing tests (T5-A)."""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy.exc import OperationalError

from backend import main
from backend.models import Media, User
from backend.seed import DEV_USER_ID


def _insert_media(
    factory,
    *,
    owner_id=DEV_USER_ID,
    original_filename: str = "clip.mp4",
    size_bytes: int = 123,
    content_type: str = "video/mp4",
    created_at: datetime | None = None,
    storage_key: str | None = None,
) -> Media:
    """Insert one Media row, generating a fresh id and unique sha256."""
    media_id = uuid.uuid4()
    media = Media(
        id=media_id,
        owner_id=owner_id,
        original_filename=original_filename,
        content_type=content_type,
        size_bytes=size_bytes,
        storage_key=storage_key
        or f"videos/users/{owner_id.hex}/media/{media_id.hex}.mp4",
        sha256=uuid.uuid4().hex + uuid.uuid4().hex,
        status="ready",
    )
    if created_at is not None:
        media.created_at = created_at
    with factory() as session:
        session.add(media)
        session.commit()
    return media


def test_empty_library_returns_empty_list(media_env) -> None:
    # backend/metadata/videos.json still holds 4 legacy records. An empty
    # database must therefore return [], proving the listing no longer depends
    # on the JSON file.
    response = media_env.client.get("/videos")
    assert response.status_code == 200
    assert response.json() == []


def test_lists_single_video_with_frontend_contract(media_env) -> None:
    media = _insert_media(
        media_env.factory, original_filename="clip.mp4", size_bytes=123
    )

    response = media_env.client.get("/videos")
    assert response.status_code == 200
    body = response.json()
    assert len(body) == 1

    item = body[0]
    # Only the fields the frontend consumes; no internal database columns.
    assert set(item) == {"video_id", "original_filename", "title", "file_size", "uploaded_at"}
    assert item["title"] == "clip.mp4"
    assert item["video_id"] == media.id.hex
    assert item["original_filename"] == "clip.mp4"
    assert item["file_size"] == 123
    assert isinstance(item["uploaded_at"], str) and item["uploaded_at"]


def test_lists_multiple_videos_newest_first(media_env) -> None:
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    first = _insert_media(media_env.factory, original_filename="a.mp4", created_at=base)
    second = _insert_media(
        media_env.factory,
        original_filename="b.mp4",
        created_at=base + timedelta(seconds=1),
    )
    third = _insert_media(
        media_env.factory,
        original_filename="c.mp4",
        created_at=base + timedelta(seconds=2),
    )

    body = media_env.client.get("/videos").json()
    assert [v["video_id"] for v in body] == [
        third.id.hex,
        second.id.hex,
        first.id.hex,
    ]


def test_lists_only_the_development_users_videos(media_env) -> None:
    dev_media = _insert_media(media_env.factory)

    other_owner_id = uuid.uuid4()
    with media_env.factory() as session:
        session.add(User(id=other_owner_id, username="someone-else", email="owner@example.invalid"))
        session.commit()
    _insert_media(media_env.factory, owner_id=other_owner_id)

    body = media_env.client.get("/videos").json()
    assert [v["video_id"] for v in body] == [dev_media.id.hex]


def test_video_ids_are_32_character_hex(media_env) -> None:
    media = _insert_media(media_env.factory)

    body = media_env.client.get("/videos").json()
    video_id = body[0]["video_id"]
    assert re.fullmatch(r"[0-9a-f]{32}", video_id)
    assert video_id == media.id.hex


def test_listing_returns_503_when_database_unavailable(media_env, monkeypatch) -> None:
    class _BrokenSession:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def scalars(self, stmt):
            raise OperationalError("SELECT media", None, Exception("connection refused"))

    monkeypatch.setattr(main, "get_session_factory", lambda: _BrokenSession)

    response = media_env.client.get("/videos")
    assert response.status_code == 503
