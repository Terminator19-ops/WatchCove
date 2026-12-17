from sqlalchemy import select, func

from backend import main
from backend.auth_sessions import SessionService
from backend.models import User, Media
from backend.storage import LocalStorage
from tests.test_auth_flows import flow_env, register, verify, login


def test_pro_login_replaces_presented_session(flow_env):
    register(flow_env)
    verify(flow_env)
    with flow_env.factory.begin() as db:
        db.scalar(select(User)).plan_name = "pro"
    assert login(flow_env).status_code == 200
    old_cookie = flow_env.client.cookies.get(flow_env.settings.auth_cookie_name)
    assert login(flow_env).status_code == 200
    assert flow_env.client.get("/auth/me").status_code == 200
    flow_env.client.cookies.set(flow_env.settings.auth_cookie_name, old_cookie)
    assert flow_env.client.get("/auth/me").status_code == 401


def test_upload_revoked_during_validation_is_rejected(flow_env, tmp_path, monkeypatch):
    register(flow_env)
    verify(flow_env)
    headers = {"X-CSRF-Token": login(flow_env).json()["csrf_token"]}
    fake_repo = tmp_path / "repo"
    fake_repo.mkdir()
    monkeypatch.setattr("backend.storage.PROJECT_ROOT", fake_repo)
    storage = LocalStorage(tmp_path / "media")
    staging = tmp_path / "staging"
    staging.mkdir()
    monkeypatch.setattr(main, "STAGING_DIR", staging)
    monkeypatch.setattr(main, "get_storage", lambda: storage)
    monkeypatch.setattr(main, "get_session_factory", lambda: flow_env.factory)

    def revoke_during_validation(*args):
        with flow_env.factory.begin() as db:
            user = db.scalar(select(User))
            SessionService(db).revoke_all(user.id)

    monkeypatch.setattr(main, "validate_video", revoke_during_validation)
    response = flow_env.client.post("/upload", files={"file": ("a.mp4", b"video", "video/mp4")}, headers=headers)
    assert response.status_code == 401
    with flow_env.factory() as db:
        assert db.scalar(select(func.count()).select_from(Media)) == 0
    assert list(staging.iterdir()) == []
