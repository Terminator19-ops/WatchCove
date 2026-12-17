from tests.test_auth_flows import flow_env, register, verify, login, latest_token, PASSWORD
from sqlalchemy import select
from backend.models import User
from datetime import UTC, datetime, timedelta


def setup(env):
    register(env)
    verify(env)
    return {"X-CSRF-Token": login(env).json()["csrf_token"]}


def test_profile_and_username(flow_env):
    headers = setup(flow_env)
    profile = flow_env.client.get("/account").json()
    assert profile["status"] == "active"
    assert profile["session_policy"]["max_sessions"] == 1
    assert "password_hash" not in profile
    result = flow_env.client.patch("/account/username", json={"username": " New_Name "}, headers=headers)
    assert result.status_code == 204
    assert flow_env.client.get("/account").json()["id"] == profile["id"]
    assert flow_env.client.patch("/account/username", json={"username": "other"}).status_code == 401


def test_password_and_sessions(flow_env):
    headers = setup(flow_env)
    rows = flow_env.client.get("/account/sessions").json()
    assert len(rows) == 1
    assert "secret_hash" not in rows[0]
    response = flow_env.client.post("/account/password", json={"current_password": PASSWORD, "password": "new password for testing"}, headers=headers)
    assert response.status_code == 204
    assert flow_env.client.get("/account").status_code == 401
    assert login(flow_env, "new password for testing").status_code == 200


def test_email_change(flow_env):
    headers = setup(flow_env)
    response = flow_env.client.post("/account/email", json={"email": "new@example.org", "current_password": PASSWORD}, headers=headers)
    assert response.status_code == 202
    with flow_env.factory() as db:
        assert db.scalar(select(User)).email == "member@example.org"
    token = latest_token(flow_env)
    assert flow_env.client.post("/account/email/verify", json={"token": token}).status_code == 204
    assert flow_env.client.post("/account/email/verify", json={"token": token}).status_code == 400
    assert flow_env.client.get("/account").status_code == 401


def test_deletion_recovery_and_reservation(flow_env):
    headers = setup(flow_env)
    body = {"current_password": PASSWORD, "confirm": True}
    assert flow_env.client.post("/account/deletion", json={**body, "current_password": "wrong"}, headers=headers).status_code == 401
    assert flow_env.client.post("/account/deletion", json={**body, "confirm": False}, headers=headers).status_code == 422
    assert flow_env.client.post("/account/deletion", json=body, headers=headers).status_code == 204
    assert login(flow_env).status_code == 401
    with flow_env.factory() as db:
        user = db.scalar(select(User))
        assert user.status == "pending_deletion"
        assert (user.deletion_deadline - user.deletion_requested_at).days == 30
    register(flow_env, email="another@example.org")
    assert len(flow_env.messages) == 1
    assert flow_env.client.post("/account/recovery", json={"email": "member@example.org", "password": PASSWORD}).status_code == 200
    assert flow_env.client.get("/account").json()["status"] == "active"
    headers = {"X-CSRF-Token": flow_env.client.get("/auth/csrf").json()["csrf_token"]}
    flow_env.client.post("/account/deletion", json=body, headers=headers)
    with flow_env.factory.begin() as db:
        db.scalar(select(User)).deletion_deadline = datetime.now(UTC) - timedelta(seconds=1)
    assert flow_env.client.post("/account/recovery", json={"email": "member@example.org", "password": PASSWORD}).status_code == 401


def test_session_isolation_and_logout_all(flow_env):
    headers = setup(flow_env)
    first_cookie = flow_env.client.cookies.get(flow_env.settings.auth_cookie_name)
    own = flow_env.client.get("/account/sessions").json()[0]["id"]
    register(flow_env, email="second@example.org", username="second")
    verify(flow_env)
    response = flow_env.client.post("/auth/login", json={"email": "second@example.org", "password": PASSWORD})
    second_headers = {"X-CSRF-Token": response.json()["csrf_token"]}
    assert all(row["id"] != own for row in flow_env.client.get("/account/sessions").json())
    assert flow_env.client.delete("/account/sessions/" + own, headers=second_headers).status_code == 404
    assert flow_env.client.post("/account/sessions/logout-all", headers=second_headers).status_code == 204
    assert flow_env.client.get("/account").status_code == 401
    flow_env.client.cookies.set(flow_env.settings.auth_cookie_name, first_cookie)
    assert flow_env.client.delete("/account/sessions/" + own, headers=headers).status_code == 204
    assert flow_env.client.get("/account").status_code == 401


def test_username_and_email_conflicts(flow_env):
    headers = setup(flow_env)
    register(flow_env, email="taken@example.org", username="taken")
    assert flow_env.client.patch("/account/username", json={"username": "TAKEN"}, headers=headers).status_code == 409
    response = flow_env.client.post("/account/email", json={"email": "taken@example.org", "current_password": PASSWORD}, headers=headers)
    assert response.status_code == 202
    assert len(flow_env.messages) == 2


def test_email_and_password_confirmation(flow_env):
    headers = setup(flow_env)
    assert flow_env.client.post("/account/password", json={"current_password": "wrong", "password": "new password test"}, headers=headers).status_code == 401
    assert flow_env.client.post("/account/email", json={"current_password": "wrong", "email": "new@example.org"}, headers=headers).status_code == 401
    assert flow_env.client.get("/account").status_code == 200


def test_deletion_preserves_media_and_old_sessions_stay_revoked(flow_env):
    from tests.test_database_models import make_media
    from backend.models import Media
    headers = setup(flow_env)
    old_cookie = flow_env.client.cookies.get(flow_env.settings.auth_cookie_name)
    with flow_env.factory.begin() as db:
        user = db.scalar(select(User))
        db.add(make_media(user.id))
    assert flow_env.client.post("/account/deletion", json={"current_password": PASSWORD, "confirm": True}, headers=headers).status_code == 204
    with flow_env.factory() as db:
        assert db.scalar(select(Media)).size_bytes == 10
    assert flow_env.client.post("/account/recovery", json={"email": "member@example.org", "password": PASSWORD}).status_code == 200
    flow_env.client.cookies.clear()
    flow_env.client.cookies.set(flow_env.settings.auth_cookie_name, old_cookie)
    assert flow_env.client.get("/account").status_code == 401


def test_email_expiry_and_reset_invalidate_proposed_change(flow_env):
    from backend.models import AccountToken
    from tests.test_auth_flows import request_reset, complete_reset
    headers = setup(flow_env)
    body = {"email": "new@example.org", "current_password": PASSWORD}
    flow_env.client.post("/account/email", json=body, headers=headers)
    token = latest_token(flow_env)
    with flow_env.factory.begin() as db:
        row = db.scalar(select(AccountToken).where(AccountToken.purpose == "email_change"))
        row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        row.created_at = row.expires_at - timedelta(hours=24)
    assert flow_env.client.post("/account/email/verify", json={"token": token}).status_code == 400
    flow_env.client.post("/account/email", json=body, headers=headers)
    token = latest_token(flow_env)
    request_reset(flow_env)
    assert complete_reset(flow_env, latest_token(flow_env)).status_code == 204
    assert flow_env.client.post("/account/email/verify", json={"token": token}).status_code == 400
