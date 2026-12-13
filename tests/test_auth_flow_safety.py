from concurrent.futures import ThreadPoolExecutor
import logging
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select

from backend import main
from backend.auth_flows import AuthFlows
from backend.models import AccountSession, AccountToken, User
from backend.passwords import verify_password
from backend.seed import DEV_USER_ID, seed_dev_user
from tests.test_auth_flows import (
    PASSWORD, complete_reset, expire_token, flow_env, latest_token, login,
    register, request_reset, verify,
)
from tests.test_database_models import make_media


@pytest.mark.parametrize("operation", ["verification", "reset"])
def test_concurrent_token_consumption_succeeds_once(flow_env, operation):
    register(flow_env)
    if operation == "reset":
        verify(flow_env)
        request_reset(flow_env)
    token = latest_token(flow_env)
    path = "/auth/verify-email" if operation == "verification" else "/auth/password-reset/complete"
    body = {"token": token}
    if operation == "reset":
        body["password"] = "new test-only password"

    def consume(_):
        return TestClient(main.app).post(path, json=body).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(consume, range(2))) == [204, 400]


def test_concurrent_duplicate_registration_has_one_owner(flow_env):
    def attempt(_):
        response = TestClient(main.app).post("/auth/register", json={
            "email": "same@example.org", "username": "same", "password": PASSWORD,
        })
        return response.status_code, response.json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = list(pool.map(attempt, range(2)))
    assert first == second
    assert first[0] == 202
    with flow_env.factory() as db:
        assert db.scalar(select(func.count()).select_from(User)) == 1
        assert db.scalar(select(func.count()).select_from(AccountToken)) == 1
    assert len(flow_env.messages) == 1


@pytest.mark.parametrize("retained", ["media", "session", "verified"])
def test_reservation_release_protects_retained_accounts(flow_env, retained):
    register(flow_env)
    expire_token(flow_env, "email_verification", latest_token(flow_env))
    with flow_env.factory.begin() as db:
        user = db.scalar(select(User))
        owner_id = user.id
        if retained == "media":
            db.add(make_media(user.id))
        elif retained == "session":
            db.add(AccountSession(id=uuid4(), user_id=user.id, secret_hash=b"a" * 32, csrf_hash=b"b" * 32,
                                  idle_expires_at=datetime.now(UTC) + timedelta(minutes=5),
                                  absolute_expires_at=datetime.now(UTC) + timedelta(minutes=10)))
        else:
            user.email_verified_at = datetime.now(UTC)
    register(flow_env)
    with flow_env.factory() as db:
        assert db.scalar(select(User.id)) == owner_id
    assert len(flow_env.messages) == 1


def test_registration_preserves_legacy_development_owner(flow_env):
    with flow_env.factory() as db:
        seed_dev_user(db)
    assert register(flow_env, username="dev").status_code == 202
    with flow_env.factory() as db:
        assert db.scalar(select(User.id)) == DEV_USER_ID
    assert not flow_env.messages


def test_delivery_failure_can_be_recovered_by_resend(flow_env, monkeypatch, caplog):
    assert not logging.getLogger("backend.auth_email").disabled
    with monkeypatch.context() as context:
        def fail(message):
            raise RuntimeError(message.link)
        context.setattr(flow_env.provider, "send", fail)
        assert register(flow_env).status_code == 202
    assert "Authentication email delivery failed" in caplog.text
    assert "#token=" not in caplog.text
    with flow_env.factory() as db:
        assert db.scalar(select(func.count()).select_from(User)) == 1
    response = flow_env.client.post("/auth/resend-verification", json={"email": "member@example.org"})
    assert response.status_code == 202
    assert verify(flow_env).status_code == 204


def test_failed_commit_cannot_send_a_verification_link(flow_env):
    def fail_outer_commit(db):
        if not db.in_nested_transaction():
            raise RuntimeError("simulated commit failure")

    event.listen(flow_env.factory, "before_commit", fail_outer_commit)
    try:
        response = TestClient(main.app, raise_server_exceptions=False).post("/auth/register", json={
            "email": "member@example.org", "username": "member", "password": PASSWORD,
        })
        assert response.status_code == 500
    finally:
        event.remove(flow_env.factory, "before_commit", fail_outer_commit)
    assert not flow_env.messages
    with flow_env.factory() as db:
        assert db.scalar(select(func.count()).select_from(User)) == 0


def test_validation_responses_never_echo_credentials(flow_env):
    response = flow_env.client.post("/auth/login", json={
        "email": "member@example.org", "password": {"value": PASSWORD},
    })
    assert response.status_code == 422
    assert PASSWORD not in response.text
    assert "input" not in response.text


def test_login_production_cookie_is_secure(flow_env):
    register(flow_env)
    verify(flow_env)
    flow_env.settings.environment = "production"
    response = login(flow_env)
    assert response.status_code == 200
    assert "; Secure" in response.headers["set-cookie"]


def test_untrusted_forwarding_header_does_not_bypass_throttle(flow_env):
    register(flow_env)
    verify(flow_env)
    for number in range(5):
        response = flow_env.client.post("/auth/login", json={"email": "member@example.org", "password": "wrong"},
                                        headers={"X-Forwarded-For": f"192.0.2.{number + 1}"})
        assert response.status_code == 401
    assert login(flow_env).status_code == 401


def test_duplicate_registration_cannot_replace_credentials(flow_env):
    register(flow_env)
    register(flow_env, password="a different registration password")
    with flow_env.factory() as db:
        user = db.scalar(select(User))
        assert verify_password(PASSWORD, user.password_hash)
        assert not verify_password("a different registration password", user.password_hash)


def test_reset_rollback_restores_password_token_and_sessions(flow_env):
    register(flow_env)
    verify(flow_env)
    login(flow_env)
    request_reset(flow_env)
    token = latest_token(flow_env)
    with flow_env.factory() as db:
        assert AuthFlows(db, flow_env.settings.auth_public_url).reset_password(token, "new test password for rollback")
        db.rollback()
    assert flow_env.client.get("/auth/me").status_code == 200
    assert login(flow_env).status_code == 200
    assert complete_reset(flow_env, token).status_code == 204


@pytest.mark.parametrize("status", ["inactive", "pending_deletion"])
def test_reset_request_does_not_send_for_ineligible_accounts(flow_env, status):
    register(flow_env)
    verify(flow_env)
    with flow_env.factory.begin() as db:
        db.scalar(select(User)).status = status
    response = request_reset(flow_env)
    unknown = request_reset(flow_env, "unknown@example.org")
    assert response.status_code == unknown.status_code == 202
    assert response.json() == unknown.json()
    assert len(flow_env.messages) == 1
