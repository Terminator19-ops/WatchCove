from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from backend import auth_http, auth_routes, main
from backend.auth_sessions import secret_digest
from backend.models import AccountSession, AccountToken, AuthThrottle, SecurityEvent, User
from backend.passwords import verify_password
from tests.test_config import make_settings

PASSWORD = "a test password for registration"


@pytest.fixture
def flow_env(schema_engine, monkeypatch):
    settings = make_settings(auth_throttle_key="test-only-throttle-key-material-32-bytes")
    factory = sessionmaker(schema_engine, expire_on_commit=False)
    messages = []

    class RecordingProvider:
        def send(self, message):
            messages.append(message)

    provider = RecordingProvider()
    for module in (auth_http, auth_routes):
        monkeypatch.setattr(module, "get_settings", lambda: settings)
        monkeypatch.setattr(module, "get_session_factory", lambda: factory)
    main.app.dependency_overrides[auth_routes.email_provider] = lambda: provider
    client = TestClient(main.app, client=("127.0.0.1", 50000))
    yield SimpleNamespace(client=client, factory=factory, messages=messages, settings=settings, provider=provider)
    main.app.dependency_overrides.pop(auth_routes.email_provider, None)


def register(env, **overrides):
    data = {"email": " Member@Example.Org ", "username": " Member_1 ", "password": PASSWORD}
    data.update(overrides)
    return env.client.post("/auth/register", json=data)


def latest_token(env):
    return parse_qs(urlsplit(env.messages[-1].link).fragment)["token"][0]


def verify(env):
    return env.client.post("/auth/verify-email", json={"token": latest_token(env)})


def login(env, password=PASSWORD):
    return env.client.post("/auth/login", json={"email": " MEMBER@EXAMPLE.ORG ", "password": password})


def expire_token(env, purpose, token):
    lifetime = timedelta(hours=24) if purpose == "email_verification" else timedelta(minutes=15)
    with env.factory.begin() as db:
        row = db.scalar(select(AccountToken).where(AccountToken.token_hash == secret_digest(token)))
        row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        row.created_at = row.expires_at - lifetime


def test_registration_creates_unverified_free_account_and_hashed_token(flow_env):
    env = flow_env
    response = register(env)
    assert response.status_code == 202
    assert response.headers["cache-control"] == "no-store"
    assert len(env.messages) == 1
    with env.factory() as db:
        user = db.scalar(select(User))
        token = db.scalar(select(AccountToken))
        assert (user.email, user.username, user.plan_name) == ("member@example.org", "member_1", "free")
        assert user.email_verified_at is None
        assert verify_password(PASSWORD, user.password_hash)
        assert token.token_hash == secret_digest(latest_token(env))
        assert token.expires_at - token.created_at == timedelta(hours=24)
        assert token.consumed_at is None
        assert db.scalar(select(SecurityEvent)).kind == "registration"
    assert latest_token(env) not in response.text
    assert not response.cookies


def test_staging_registration_allowlist(flow_env, monkeypatch):
    settings = make_settings(environment="production", auth_public_url="https://test.example.org",
                             registration_allowed_emails=" member@example.org ",
                             auth_throttle_key="test-only-throttle-key-material-32-bytes")
    monkeypatch.setattr(auth_routes, "get_settings", lambda: settings)
    rejected = register(flow_env, email="outsider@example.org", username="outsider")
    accepted = register(flow_env)
    assert rejected.status_code == accepted.status_code == 202
    assert rejected.json() == accepted.json()
    assert len(flow_env.messages) == 1
    with flow_env.factory() as db:
        assert db.scalar(select(func.count()).select_from(User)) == 1


@pytest.mark.parametrize("overrides", [{"username": "other"}, {"email": "other@example.org"}, {}])
def test_duplicate_registration_has_generic_response(flow_env, overrides):
    first = register(flow_env)
    duplicate = register(flow_env, **overrides)
    assert duplicate.status_code == first.status_code == 202
    assert duplicate.json() == first.json()
    assert len(flow_env.messages) == 1
    with flow_env.factory() as db:
        assert db.scalar(select(func.count()).select_from(User)) == 1


def test_verification_and_replay_rejection(flow_env):
    register(flow_env)
    assert verify(flow_env).status_code == 204
    assert verify(flow_env).status_code == 400
    with flow_env.factory() as db:
        assert db.scalar(select(User)).email_verified_at is not None
        assert db.scalar(select(AccountToken)).consumed_at is not None


def test_expired_verification_is_rejected(flow_env):
    register(flow_env)
    expire_token(flow_env, "email_verification", latest_token(flow_env))
    assert verify(flow_env).status_code == 400
    with flow_env.factory() as db:
        assert db.scalar(select(User)).email_verified_at is None


def test_resend_and_unknown_email_have_generic_responses(flow_env):
    register(flow_env)
    original = latest_token(flow_env)
    known = flow_env.client.post("/auth/resend-verification", json={"email": "member@example.org"})
    unknown = flow_env.client.post("/auth/resend-verification", json={"email": "unknown@example.org"})
    assert known.status_code == unknown.status_code == 202
    assert known.json() == unknown.json()
    assert len(flow_env.messages) == 2
    assert latest_token(flow_env) != original
    assert verify(flow_env).status_code == 204
    assert flow_env.client.post("/auth/verify-email", json={"token": original}).status_code == 400
    assert flow_env.client.post("/auth/resend-verification", json={"email": "member@example.org"}).json() == known.json()
    assert len(flow_env.messages) == 2


def test_expired_registration_releases_both_reservations(flow_env):
    register(flow_env)
    old_token = latest_token(flow_env)
    with flow_env.factory() as db:
        old_id = db.scalar(select(User.id))
    expire_token(flow_env, "email_verification", old_token)
    assert register(flow_env).status_code == 202
    assert len(flow_env.messages) == 2
    with flow_env.factory() as db:
        assert db.scalar(select(User.id)) != old_id
        assert db.scalar(select(func.count()).select_from(User)) == 1
    assert flow_env.client.post("/auth/verify-email", json={"token": old_token}).status_code == 400


@pytest.mark.parametrize("overrides", [{"username": "a"}, {"password": "short"}, {"email": "not-an-email"}])
def test_invalid_registration_is_safe_and_has_no_side_effects(flow_env, overrides):
    response = register(flow_env, **overrides)
    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid authentication request"}
    assert not flow_env.messages
    with flow_env.factory() as db:
        assert db.scalar(select(func.count()).select_from(User)) == 0


def test_login_requires_verified_email_and_creates_session_cookie(flow_env):
    register(flow_env)
    assert login(flow_env).status_code == 401
    assert verify(flow_env).status_code == 204
    response = login(flow_env)
    assert response.status_code == 200
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie
    assert response.json()["user"]["email"] == "member@example.org"
    assert flow_env.client.get("/auth/csrf").json()["csrf_token"] == response.json()["csrf_token"]
    me = flow_env.client.get("/auth/me")
    assert me.status_code == 200
    assert set(me.json()) == {"id", "email", "username", "plan", "email_verified"}
    assert me.json()["email_verified"] is True
    assert me.headers["cache-control"] == "no-store"


def test_login_enforces_single_free_session(flow_env):
    register(flow_env)
    verify(flow_env)
    assert login(flow_env).status_code == 200
    old_cookie = flow_env.client.cookies.get(flow_env.settings.auth_cookie_name)
    assert login(flow_env).status_code == 200
    new_cookie = flow_env.client.cookies.get(flow_env.settings.auth_cookie_name)
    assert new_cookie != old_cookie
    flow_env.client.cookies.clear()
    flow_env.client.cookies.set(flow_env.settings.auth_cookie_name, old_cookie)
    assert flow_env.client.get("/auth/me").status_code == 401
    flow_env.client.cookies.set(flow_env.settings.auth_cookie_name, new_cookie)
    assert flow_env.client.get("/auth/me").status_code == 200


def test_login_failure_is_generic_and_throttle_commits(flow_env):
    register(flow_env)
    verify(flow_env)
    unknown = flow_env.client.post("/auth/login", json={"email": "unknown@example.org", "password": PASSWORD})
    for _ in range(5):
        wrong = login(flow_env, "wrong")
        assert wrong.status_code == unknown.status_code == 401
        assert wrong.json() == unknown.json() == {"detail": "Authentication required"}
    assert login(flow_env).status_code == 401
    with flow_env.factory() as db:
        rows = db.scalars(select(AuthThrottle)).all()
        assert sorted(row.failed_attempts for row in rows) == [1, 5]
        assert any(row.blocked_until is not None for row in rows)


def test_logout_rejects_cookie_reuse_and_updates_last_session_ended(flow_env):
    register(flow_env)
    verify(flow_env)
    response = login(flow_env)
    cookie = flow_env.client.cookies.get(flow_env.settings.auth_cookie_name)
    assert flow_env.client.post("/auth/logout").status_code == 401
    logout = flow_env.client.post("/auth/logout", headers={"X-CSRF-Token": response.json()["csrf_token"]})
    assert logout.status_code == 204
    assert "Max-Age=0" in logout.headers["set-cookie"]
    flow_env.client.cookies.set(flow_env.settings.auth_cookie_name, cookie)
    assert flow_env.client.get("/auth/me").status_code == 401
    with flow_env.factory() as db:
        session = db.scalar(select(AccountSession))
        assert session.revoked_at is not None
        assert db.scalar(select(User)).last_session_ended_at == session.revoked_at
        assert "logout" in db.scalars(select(SecurityEvent.kind)).all()


@pytest.mark.parametrize("status", ["inactive", "pending_deletion"])
def test_login_enforces_account_status(flow_env, status):
    register(flow_env)
    verify(flow_env)
    with flow_env.factory.begin() as db:
        db.scalar(select(User)).status = status
    assert login(flow_env).status_code == 401


def test_login_rejects_cross_site_origin(flow_env):
    response = flow_env.client.post("/auth/login", json={"email": "member@example.org", "password": PASSWORD},
                                    headers={"Origin": "https://untrusted.example.org"})
    assert response.status_code == 403


def request_reset(env, email="member@example.org"):
    return env.client.post("/auth/password-reset/request", json={"email": email})


def complete_reset(env, token, password="a different test password"):
    return env.client.post("/auth/password-reset/complete", json={"token": token, "password": password})


def test_password_reset_requests_are_generic_and_store_only_hashes(flow_env):
    register(flow_env)
    unverified = request_reset(flow_env)
    assert len(flow_env.messages) == 1
    verify(flow_env)
    known = request_reset(flow_env)
    unknown = request_reset(flow_env, "unknown@example.org")
    assert known.status_code == unknown.status_code == unverified.status_code == 202
    assert known.json() == unknown.json() == unverified.json()
    assert len(flow_env.messages) == 2
    assert flow_env.messages[-1].purpose == "password_reset"
    with flow_env.factory() as db:
        row = db.scalar(select(AccountToken).where(AccountToken.purpose == "password_reset"))
        assert row.token_hash == secret_digest(latest_token(flow_env))
        assert row.expires_at - row.created_at == timedelta(minutes=15)


def test_reset_changes_password_revokes_sessions_and_rejects_replay(flow_env):
    register(flow_env)
    verify(flow_env)
    with flow_env.factory.begin() as db:
        db.scalar(select(User)).plan_name = "pro"
    login(flow_env)
    old_cookie = flow_env.client.cookies.get(flow_env.settings.auth_cookie_name)
    login(flow_env)
    request_reset(flow_env)
    token = latest_token(flow_env)
    response = complete_reset(flow_env, token)
    assert response.status_code == 204
    assert "Max-Age=0" in response.headers["set-cookie"]
    assert complete_reset(flow_env, token).status_code == 400
    flow_env.client.cookies.set(flow_env.settings.auth_cookie_name, old_cookie)
    assert flow_env.client.get("/auth/me").status_code == 401
    with flow_env.factory() as db:
        user = db.scalar(select(User))
        assert verify_password("a different test password", user.password_hash)
        assert not verify_password(PASSWORD, user.password_hash)
        assert all(row.revoked_at is not None for row in db.scalars(select(AccountSession)))
        assert user.last_session_ended_at is not None
        assert "password_reset" in db.scalars(select(SecurityEvent.kind)).all()
    assert login(flow_env).status_code == 401
    assert login(flow_env, "a different test password").status_code == 200


def test_expired_reset_cannot_change_password(flow_env):
    register(flow_env)
    verify(flow_env)
    request_reset(flow_env)
    token = latest_token(flow_env)
    expire_token(flow_env, "password_reset", token)
    assert complete_reset(flow_env, token).status_code == 400
    assert login(flow_env).status_code == 200


def test_reset_consumes_other_outstanding_reset_tokens(flow_env):
    register(flow_env)
    verify(flow_env)
    request_reset(flow_env)
    first = latest_token(flow_env)
    request_reset(flow_env)
    second = latest_token(flow_env)
    assert first != second
    assert complete_reset(flow_env, second).status_code == 204
    assert complete_reset(flow_env, first).status_code == 400


def test_wrong_purpose_and_weak_password_do_not_consume_token(flow_env):
    register(flow_env)
    verification = latest_token(flow_env)
    assert complete_reset(flow_env, verification).status_code == 400
    verify(flow_env)
    request_reset(flow_env)
    token = latest_token(flow_env)
    assert flow_env.client.post("/auth/verify-email", json={"token": token}).status_code == 400
    assert complete_reset(flow_env, token, "short").status_code == 422
    assert complete_reset(flow_env, token).status_code == 204
