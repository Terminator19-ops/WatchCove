from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import Media, Plan, User
from backend.playback import PlaybackService
from tests.test_auth_flows import flow_env, register, verify, login


def test_http_grants_require_csrf_and_account_budget(flow_env, monkeypatch):
    from backend import main
    from backend.models import ViewingInterval
    from backend.auth_sessions import SessionService
    monkeypatch.setattr(main, "get_session_factory", lambda: flow_env.factory)
    register(flow_env); verify(flow_env)
    headers = {"X-CSRF-Token": login(flow_env).json()["csrf_token"]}
    with flow_env.factory.begin() as db:
        user = db.scalar(select(User))
        user_id = user.id
        media = Media(id=uuid4(), owner_id=user.id, original_filename="a.mp4", content_type="video/mp4", size_bytes=1, storage_key="a.mp4", sha256="a"*64)
        db.add(media)
        media_id = media.id.hex
    assert flow_env.client.post("/playback", json={"video_id": media_id}).status_code == 401
    assert flow_env.client.get(f"/videos/{media_id}/stream").status_code == 403
    first = flow_env.client.post("/playback", json={"video_id": media_id}, headers=headers).json()["id"]
    second = flow_env.client.post("/playback", json={"video_id": media_id}, headers=headers).json()["id"]
    assert flow_env.client.post(f"/playback/{first}", json={"playing": True}, headers=headers).status_code == 409
    now = datetime.now(UTC)
    with flow_env.factory.begin() as db:
        db.add(ViewingInterval(user_id=user_id, started_at=now-timedelta(seconds=600), ended_at=now))
    assert flow_env.client.get(f"/videos/{media_id}/stream?playback_id={second}").status_code == 403
    assert flow_env.client.post("/playback", json={"video_id": media_id}, headers=headers).status_code == 403


def test_rolling_allowance_pause_override_and_single_player(schema_engine):
    now = datetime.now(UTC)
    with Session(schema_engine) as db, db.begin():
        user = User(id=uuid4(), username="viewer", email="viewer@example.org", email_verified_at=now)
        db.add(user)
        db.flush()
        media = Media(id=uuid4(), owner_id=user.id, original_filename="a.mp4", title="a", content_type="video/mp4", size_bytes=1, storage_key="a.mp4", sha256="a"*64)
        db.add(media)
        db.flush()
        user.viewing_seconds_override = 12
        service = PlaybackService(db, clock=lambda: now)
        first = service.start(user, media.id)
        first_id = first.id
        service.heartbeat(user, first.id, True)
        now += timedelta(seconds=5)
        assert service.heartbeat(user, first.id, False)["remaining_seconds"] == 7
        now += timedelta(seconds=5)
        assert service.heartbeat(user, first.id, True)["remaining_seconds"] == 7
        second = service.start(user, media.id)
        with pytest.raises(HTTPException):
            service.heartbeat(user, first_id, True)
        service.heartbeat(user, second.id, True)
        now += timedelta(seconds=7)
        assert service.heartbeat(user, second.id, False)["remaining_seconds"] == 0
        with pytest.raises(HTTPException):
            service.start(user, media.id)
        now += timedelta(days=7, seconds=1)
        assert service.usage(user)["remaining_seconds"] == 12


def test_playback_isolation_and_expiry(schema_engine):
    now = datetime.now(UTC)
    with Session(schema_engine) as db, db.begin():
        a = User(id=uuid4(), username="viewer_a", email="a@example.org")
        b = User(id=uuid4(), username="viewer_b", email="b@example.org")
        db.add_all([a,b]); db.flush()
        media = Media(id=uuid4(), owner_id=a.id, original_filename="a.mp4", content_type="video/mp4", size_bytes=1, storage_key="a.mp4", sha256="a"*64)
        db.add(media); db.flush()
        service = PlaybackService(db, clock=lambda: now)
        with pytest.raises(HTTPException): service.start(b, media.id)
        lease = service.start(a, media.id)
        service.heartbeat(a, lease.id, True)
        now += timedelta(seconds=20)
        with pytest.raises(HTTPException): service.heartbeat(a, lease.id, True)
        assert service.usage(a)["used_seconds"] == 10
