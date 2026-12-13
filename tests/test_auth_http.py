from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi import Depends, FastAPI, Response
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.orm import Session, sessionmaker

from backend import auth_http, main
from backend.auth_http import clear_session_cookie, get_current_user, set_session_cookie
from backend.auth_sessions import SessionService
from backend.models import AccountSession, User
from tests.test_config import make_settings


@pytest.fixture
def authenticated_client(schema_engine, monkeypatch):
    settings = make_settings()
    factory = sessionmaker(schema_engine, expire_on_commit=False)
    with factory.begin() as db:
        user = User(id=uuid4(), username="tester", email="tester@example.org", email_verified_at=datetime.now(UTC))
        db.add(user)
        db.flush()
        issued = SessionService(db).issue(user.id)
    monkeypatch.setattr(auth_http, "get_session_factory", lambda: factory)
    monkeypatch.setattr(auth_http, "get_settings", lambda: settings)
    app = FastAPI()
    app.include_router(auth_http.router)

    @app.api_route("/protected", methods=["GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"])
    def protected(user: User = Depends(get_current_user)):
        return {"id": user.id.hex}

    client = TestClient(app)
    client.cookies.set(settings.auth_cookie_name, issued.cookie_value)
    return client, issued, settings, factory


def test_authenticated_csrf_retrieval_is_stable_and_uncacheable(authenticated_client):
    client, issued, _, _ = authenticated_client
    response = client.get("/auth/csrf")
    assert response.status_code == 200
    assert response.json() == {"csrf_token": issued.csrf_token}
    assert response.headers["cache-control"] == "no-store"
    assert client.get("/auth/csrf").json() == response.json()
    application_client = TestClient(main.app)
    application_client.cookies.update(client.cookies)
    assert application_client.get("/auth/csrf").status_code == 200


@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS"])
def test_safe_reads_do_not_require_csrf(authenticated_client, method):
    client, _, _, _ = authenticated_client
    assert client.request(method, "/protected").status_code == 200


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_mutations_require_session_bound_csrf(authenticated_client, method):
    client, issued, _, _ = authenticated_client
    assert client.request(method, "/protected").status_code == 401
    assert client.request(method, "/protected", headers={"X-CSRF-Token": "invalid"}).status_code == 401
    assert client.request(method, "/protected", headers={"X-CSRF-Token": issued.csrf_token}).status_code == 200


@pytest.mark.parametrize("failure", ["missing", "malformed", "unknown", "wrong_secret", "revoked", "expired", "inactive", "pending_deletion"])
def test_authentication_errors_are_generic(authenticated_client, failure):
    client, issued, settings, factory = authenticated_client
    if failure in {"missing", "malformed", "unknown", "wrong_secret"}:
        client.cookies.clear()
        values = {"malformed": "bad", "unknown": f"{uuid4().hex}." + "x" * 43,
                  "wrong_secret": f"{issued.session_id.hex}." + "x" * 43}
        if failure != "missing":
            client.cookies.set(settings.auth_cookie_name, values[failure])
    else:
        with factory.begin() as db:
            row = db.get(AccountSession, issued.session_id)
            if failure == "revoked":
                row.revoked_at = datetime.now(UTC)
            elif failure == "expired":
                row.idle_expires_at = datetime.now(UTC) - timedelta(seconds=1)
            else:
                db.get(User, row.user_id).status = failure
    response = client.get("/auth/csrf")
    assert response.status_code == 401
    assert response.json() == {"detail": "Authentication required"}
    assert response.headers["cache-control"] == "no-store"
    if failure == "expired":
        with factory() as db:
            row = db.get(AccountSession, issued.session_id)
            assert row.revoked_at == row.idle_expires_at
            assert db.get(User, row.user_id).last_session_ended_at == row.idle_expires_at


@pytest.mark.parametrize("environment,secure", [("development", False), ("production", True)])
def test_cookie_security_flags(authenticated_client, environment, secure):
    _, issued, _, _ = authenticated_client
    settings = make_settings(environment=environment)
    response = Response()
    set_session_cookie(response, issued, settings)
    header = response.headers["set-cookie"].lower()
    assert "httponly" in header and "samesite=lax" in header
    assert ("; secure" in header) is secure
    assert "max-age=" in header and "path=/" in header
    cleared = Response()
    clear_session_cookie(cleared, settings)
    assert "max-age=0" in cleared.headers["set-cookie"].lower()
    assert ("; secure" in cleared.headers["set-cookie"].lower()) is secure


def test_cookie_settings_from_environment(monkeypatch):
    monkeypatch.setenv("AUTH_COOKIE_NAME", "custom_session")
    monkeypatch.setenv("AUTH_COOKIE_PATH", "/api")
    monkeypatch.setenv("AUTH_COOKIE_SECURE", "true")
    settings = make_settings()
    assert settings.auth_cookie_name == "custom_session"
    assert settings.auth_cookie_path == "/api"
    assert settings.auth_cookie_secure


@pytest.mark.parametrize("overrides", [{"auth_cookie_name": "bad;name"}, {"auth_cookie_path": "relative"}])
def test_invalid_cookie_configuration_is_rejected(overrides):
    with pytest.raises(ValidationError):
        make_settings(**overrides)


def test_cookie_custom_scope_is_used_for_set_and_clear(authenticated_client):
    _, issued, _, _ = authenticated_client
    settings = make_settings(auth_cookie_name="custom", auth_cookie_path="/api", auth_cookie_domain="example.org", auth_cookie_secure=True)
    response = Response()
    set_session_cookie(response, issued, settings)
    cleared = Response()
    clear_session_cookie(cleared, settings)
    for header in (response.headers["set-cookie"], cleared.headers["set-cookie"]):
        assert header.startswith("custom=")
        assert "Domain=example.org" in header
        assert "Path=/api" in header
        assert "Secure" in header


@pytest.mark.parametrize("overrides", [
    {"auth_cookie_name": "__Secure-session"},
    {"auth_cookie_name": "__Host-session", "environment": "production", "auth_cookie_path": "/api"},
    {"auth_cookie_name": "__Host-session", "environment": "production", "auth_cookie_domain": "example.org"},
])
def test_cookie_prefix_requirements_are_enforced(overrides):
    with pytest.raises(ValidationError):
        make_settings(**overrides)
