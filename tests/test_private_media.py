"""V1.5 media isolation through real account sessions."""

from pathlib import Path

from backend import main
from backend.models import Media, User
from sqlalchemy import event, select
from sqlalchemy.exc import SQLAlchemyError
from tests.test_auth_flows import flow_env, register, verify, PASSWORD
from tests.test_upload import sample_video


def _login(env, email):
    response = env.client.post("/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["csrf_token"]}


def _account(env, email, username):
    assert register(env, email=email, username=username).status_code == 202
    assert verify(env).status_code == 204
    return _login(env, email)


def _stream_url(env, media_id):
    csrf = env.client.get("/auth/csrf").json()["csrf_token"]
    lease = env.client.post("/playback", json={"video_id": media_id}, headers={"X-CSRF-Token": csrf})
    assert lease.status_code == 200, lease.text
    return f"/videos/{media_id}/stream?playback_id={lease.json()['id']}"


def test_two_user_private_library(flow_env, tmp_path: Path, monkeypatch, sample_video):
    from backend.storage import LocalStorage

    fake_repo = tmp_path / "repo"
    fake_repo.mkdir()
    monkeypatch.setattr("backend.storage.PROJECT_ROOT", fake_repo)
    storage = LocalStorage(tmp_path / "storage")
    monkeypatch.setattr(main, "get_storage", lambda: storage)
    monkeypatch.setattr(main, "get_session_factory", lambda: flow_env.factory)
    staging = tmp_path / "staging"
    staging.mkdir()
    monkeypatch.setattr(main, "STAGING_DIR", staging)

    a_headers = _account(flow_env, "a@example.org", "user_a")
    a_cookie = flow_env.client.cookies.get(flow_env.settings.auth_cookie_name)
    data = sample_video.read_bytes()
    assert flow_env.client.post("/upload", files={"file": ("a.mp4", data, "video/mp4")}).status_code == 401
    uploaded = flow_env.client.post("/upload", files={"file": ("a.mp4", data, "video/mp4")}, headers=a_headers)
    assert uploaded.status_code == 201, uploaded.text
    media_id = uploaded.json()["video_id"]
    with flow_env.factory() as db:
        a = db.scalar(select(User).where(User.email == "a@example.org"))
        row = db.scalar(select(Media))
        assert row.owner_id == a.id
        assert a.id.hex in row.storage_key
    assert flow_env.client.get("/videos").json()[0]["title"] == "a.mp4"
    assert flow_env.client.patch(f"/videos/{media_id}", json={"title": "No csrf"}).status_code == 401
    assert flow_env.client.delete(f"/videos/{media_id}").status_code == 401
    assert flow_env.client.patch(f"/videos/{media_id}", json={"title": "  "}, headers=a_headers).status_code == 422

    b_headers = _account(flow_env, "b@example.org", "user_b")
    assert flow_env.client.get("/videos").json() == []
    assert flow_env.client.get(f"/videos/{media_id}/stream").status_code == 404
    assert flow_env.client.patch(f"/videos/{media_id}", json={"title": "stolen"}, headers=b_headers).status_code == 404
    assert flow_env.client.delete(f"/videos/{media_id}", headers=b_headers).status_code == 404
    assert flow_env.client.get(f"/videos/{'0'*32}/stream").status_code == 404
    b_upload = flow_env.client.post("/upload", files={"file": ("b.mp4", data, "video/mp4")}, headers=b_headers)
    assert b_upload.status_code == 201, b_upload.text
    b_id = b_upload.json()["video_id"]
    assert flow_env.client.patch(f"/videos/{b_id}", json={"title": "B title"}, headers=b_headers).status_code == 200
    assert flow_env.client.get("/videos").json()[0]["title"] == "B title"
    assert flow_env.client.delete(f"/videos/{b_id}", headers=b_headers).status_code == 204
    assert flow_env.client.post("/auth/logout", headers=b_headers).status_code == 204
    assert flow_env.client.get("/videos").status_code == 401

    flow_env.client.cookies.set(flow_env.settings.auth_cookie_name, a_cookie)
    renamed = flow_env.client.patch(f"/videos/{media_id}", json={"title": "New title"}, headers=a_headers)
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["title"] == "New title"
    assert flow_env.client.get(_stream_url(flow_env, media_id), headers={"Range": "bytes=0-9"}).status_code == 206
    with flow_env.factory() as db:
        assert db.scalar(select(Media)).original_filename == "a.mp4"
    assert flow_env.client.delete(f"/videos/{media_id}", headers=a_headers).status_code == 204
    assert flow_env.client.get("/videos").json() == []
    assert not any((tmp_path / "storage").rglob("*.mp4"))


def test_quota_preflight_and_delete_storage_failure(flow_env, tmp_path: Path, monkeypatch, sample_video):
    from backend.models import Plan
    from backend.storage import LocalStorage

    fake_repo = tmp_path / "repo"
    fake_repo.mkdir()
    monkeypatch.setattr("backend.storage.PROJECT_ROOT", fake_repo)
    storage = LocalStorage(tmp_path / "storage")
    monkeypatch.setattr(main, "get_storage", lambda: storage)
    monkeypatch.setattr(main, "get_session_factory", lambda: flow_env.factory)
    staging = tmp_path / "staging"
    staging.mkdir()
    monkeypatch.setattr(main, "STAGING_DIR", staging)
    headers = _account(flow_env, "a@example.org", "user_a")
    data = sample_video.read_bytes()
    with flow_env.factory.begin() as db:
        db.get(Plan, "free").quota_bytes = len(data) - 1
    assert flow_env.client.get("/videos/quota").json()["used_bytes"] == 0
    denied = flow_env.client.post("/upload", files={"file": ("a.mp4", data, "video/mp4")}, headers=headers)
    assert denied.status_code == 413
    with flow_env.factory.begin() as db:
        db.get(Plan, "free").quota_bytes = len(data)
    uploaded = flow_env.client.post("/upload", files={"file": ("a.mp4", data, "video/mp4")}, headers=headers)
    assert uploaded.status_code == 201, uploaded.text
    media_id = uploaded.json()["video_id"]
    assert flow_env.client.get("/videos/quota").json()["remaining_bytes"] == 0

    def fail_quarantine(key):
        raise OSError("simulated storage failure")

    monkeypatch.setattr(storage, "quarantine", fail_quarantine)
    assert flow_env.client.delete(f"/videos/{media_id}", headers=headers).status_code == 503
    assert flow_env.client.get(_stream_url(flow_env, media_id)).status_code == 200
    assert flow_env.client.get("/videos/quota").json()["used_bytes"] == len(data)


def test_delete_database_failure_restores_file(flow_env, tmp_path: Path, monkeypatch, sample_video):
    from backend.storage import LocalStorage

    fake_repo = tmp_path / "repo"
    fake_repo.mkdir()
    monkeypatch.setattr("backend.storage.PROJECT_ROOT", fake_repo)
    storage = LocalStorage(tmp_path / "storage")
    monkeypatch.setattr(main, "get_storage", lambda: storage)
    monkeypatch.setattr(main, "get_session_factory", lambda: flow_env.factory)
    staging = tmp_path / "staging"
    staging.mkdir()
    monkeypatch.setattr(main, "STAGING_DIR", staging)
    headers = _account(flow_env, "a@example.org", "user_a")
    data = sample_video.read_bytes()
    uploaded = flow_env.client.post("/upload", files={"file": ("a.mp4", data, "video/mp4")}, headers=headers)
    assert uploaded.status_code == 201
    media_id = uploaded.json()["video_id"]

    def fail_delete(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("DELETE FROM MEDIA"):
            raise SQLAlchemyError("simulated delete failure")

    engine = flow_env.factory.kw["bind"]
    event.listen(engine, "before_cursor_execute", fail_delete)
    try:
        assert flow_env.client.delete(f"/videos/{media_id}", headers=headers).status_code == 503
    finally:
        event.remove(engine, "before_cursor_execute", fail_delete)
    assert flow_env.client.get(_stream_url(flow_env, media_id)).status_code == 200
    assert flow_env.client.get("/videos/quota").json()["used_bytes"] == len(data)


def test_media_auth_and_pending_deletion(flow_env, tmp_path: Path, monkeypatch):
    monkeypatch.setattr(main, "get_session_factory", lambda: flow_env.factory)
    assert flow_env.client.get("/videos").status_code == 401
    assert flow_env.client.get("/videos/not-an-id/stream").status_code == 401
    headers = _account(flow_env, "a@example.org", "user_a")
    assert flow_env.client.patch("/videos/not-an-id", json={"title": "ok"}, headers=headers).status_code == 404
    assert flow_env.client.post("/account/deletion", json={"current_password": PASSWORD, "confirm": True}, headers=headers).status_code == 204
    assert flow_env.client.get("/videos").status_code == 401
