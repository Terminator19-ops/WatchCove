from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.auth_sessions import SessionService, parse_session_cookie, secret_digest
from backend.models import AccountSession, Plan, SecurityEvent, User

NOW = datetime(2026, 12, 13, tzinfo=UTC)


@pytest.fixture
def account(schema_engine):
    with Session(schema_engine) as db:
        # Deliberately short configurable policy exercises expiry boundaries.
        policy = db.get(Plan, "free")
        policy.idle_seconds, policy.absolute_seconds = 300, 600
        user = User(id=uuid4(), username="member", email="member@example.org", email_verified_at=NOW)
        db.add(user)
        db.commit()
        return user.id


@pytest.mark.parametrize("cookie", [None, "", "bad", "a.b.c", "../x", "0" * 32 + ".short"])
def test_invalid_cookie_is_rejected(cookie):
    assert parse_session_cookie(cookie) is None


def test_issue_resolve_policy_and_hash_storage(schema_engine, account):
    with Session(schema_engine) as db:
        service = SessionService(db, clock=lambda: NOW)
        issued = service.issue(account)
        session_id, secret = parse_session_cookie(issued.cookie_value)
        row = db.get(AccountSession, session_id)
        assert row.secret_hash == secret_digest(secret)
        assert row.csrf_hash == secret_digest(issued.csrf_token)
        assert row.idle_expires_at == NOW + timedelta(minutes=5)
        assert row.absolute_expires_at == NOW + timedelta(minutes=10)
        assert service.resolve(issued.cookie_value).user.id == account
        assert service.resolve(issued.cookie_value).csrf_token == issued.csrf_token
        assert issued.cookie_value not in repr(issued)


@pytest.mark.parametrize("expiry", ["idle", "absolute"])
def test_expired_session_ends_at_actual_deadline(schema_engine, account, expiry):
    with Session(schema_engine) as db:
        service = SessionService(db, clock=lambda: NOW)
        issued = service.issue(account)
        row = db.get(AccountSession, issued.session_id)
        if expiry == "absolute":
            row.idle_expires_at = NOW + timedelta(hours=1)
            deadline = row.absolute_expires_at
        else:
            deadline = row.idle_expires_at
        service.clock = lambda: deadline
        assert service.resolve(issued.cookie_value) is None
        assert db.get(User, account).last_session_ended_at == deadline
        assert row.revocation_reason == "expired"


def test_activity_extends_idle_but_never_absolute(schema_engine, account):
    with Session(schema_engine) as db:
        service = SessionService(db, clock=lambda: NOW)
        issued = service.issue(account)
        for minutes in (4, 8):
            service.clock = lambda: NOW + timedelta(minutes=minutes)
            assert service.resolve(issued.cookie_value)
        row = db.get(AccountSession, issued.session_id)
        assert row.idle_expires_at == row.absolute_expires_at == NOW + timedelta(minutes=10)


def test_invalid_secret_and_csrf_do_not_refresh_activity(schema_engine, account):
    with Session(schema_engine) as db:
        service = SessionService(db, clock=lambda: NOW)
        issued = service.issue(account)
        service.clock = lambda: NOW + timedelta(minutes=1)
        assert service.resolve(f"{issued.session_id.hex}." + "x" * 43) is None
        for csrf in (None, "bad", "x" * 64):
            assert service.resolve(issued.cookie_value, csrf_token=csrf, require_csrf=True) is None
        assert db.get(AccountSession, issued.session_id).last_activity_at == NOW
        assert service.resolve(issued.cookie_value, csrf_token=issued.csrf_token, require_csrf=True)


def test_regeneration_revokes_old_session_and_csrf(schema_engine, account):
    with Session(schema_engine) as db:
        service = SessionService(db, clock=lambda: NOW)
        original = service.issue(account)
        replacement = service.regenerate(original.cookie_value)
        assert replacement.session_id != original.session_id
        assert replacement.csrf_token != original.csrf_token
        assert service.resolve(original.cookie_value) is None
        assert service.resolve(replacement.cookie_value)
        assert service.resolve(replacement.cookie_value, csrf_token=original.csrf_token, require_csrf=True) is None
        assert service.regenerate(original.cookie_value) is None


def test_individual_revoke_and_logout_all(schema_engine, account):
    with Session(schema_engine) as db:
        db.get(User, account).plan_name = "pro"
        service = SessionService(db, clock=lambda: NOW)
        first, second = service.issue(account), service.issue(account)
        service.revoke(account, first.session_id)
        assert service.resolve(first.cookie_value) is None
        assert service.resolve(second.cookie_value)
        assert db.get(User, account).last_session_ended_at is None
        service.clock = lambda: NOW + timedelta(seconds=10)
        service.revoke_all(account)
        assert service.resolve(second.cookie_value) is None
        assert db.get(User, account).last_session_ended_at == NOW + timedelta(seconds=10)
        assert len(db.scalars(select(SecurityEvent)).all()) == 2


@pytest.mark.parametrize("status,verified", [("inactive", True), ("pending_deletion", True), ("active", False)])
def test_normal_access_requires_active_verified_account(schema_engine, account, status, verified):
    with Session(schema_engine) as db:
        service = SessionService(db, clock=lambda: NOW)
        issued = service.issue(account)
        user = db.get(User, account)
        user.status = status
        user.email_verified_at = NOW if verified else None
        assert service.resolve(issued.cookie_value) is None
        assert service.issue(account) is None


def test_concurrent_free_session_creation_enforces_limit(schema_engine, account):
    def issue():
        with Session(schema_engine) as db, db.begin():
            return SessionService(db, clock=lambda: NOW).issue(account)

    with ThreadPoolExecutor(max_workers=2) as pool:
        issued = list(pool.map(lambda _: issue(), range(2)))
    with Session(schema_engine) as db:
        rows = db.scalars(select(AccountSession)).all()
        assert len(rows) == 2
        assert sum(row.revoked_at is None for row in rows) == 1
        service = SessionService(db, clock=lambda: NOW)
        assert sum(service.resolve(item.cookie_value) is not None for item in issued) == 1


def test_pro_policy_is_read_from_database(schema_engine, account):
    with Session(schema_engine) as db:
        db.get(User, account).plan_name = "pro"
        policy = db.get(Plan, "pro")
        policy.max_sessions = 2
        policy.idle_seconds = 90
        policy.absolute_seconds = 180
        service = SessionService(db, clock=lambda: NOW)
        first = service.issue(account)
        service.clock = lambda: NOW + timedelta(seconds=1)
        second = service.issue(account)
        service.clock = lambda: NOW + timedelta(seconds=2)
        third = service.issue(account)
        assert service.resolve(first.cookie_value) is None
        assert service.resolve(second.cookie_value)
        assert service.resolve(third.cookie_value)
        row = db.get(AccountSession, third.session_id)
        assert row.idle_expires_at == NOW + timedelta(seconds=92)
        assert row.absolute_expires_at == NOW + timedelta(seconds=182)


def test_revoke_cannot_target_another_account(schema_engine, account):
    with Session(schema_engine) as db:
        other = User(id=uuid4(), username="other", email="other@example.org", email_verified_at=NOW)
        db.add(other)
        db.flush()
        service = SessionService(db, clock=lambda: NOW)
        first, second = service.issue(account), service.issue(other.id)
        service.revoke(other.id, first.session_id)
        assert service.resolve(first.cookie_value)
        assert service.resolve(first.cookie_value, csrf_token=second.csrf_token, require_csrf=True) is None


def test_regeneration_rollback_keeps_original_session(schema_engine, account):
    with Session(schema_engine) as db:
        service = SessionService(db, clock=lambda: NOW)
        original = service.issue(account)
        db.commit()
        replacement = service.regenerate(original.cookie_value)
        db.rollback()
        assert service.resolve(original.cookie_value)
        assert service.resolve(replacement.cookie_value) is None


def test_expiry_reconciliation_is_idempotent(schema_engine, account):
    with Session(schema_engine) as db:
        service = SessionService(db, clock=lambda: NOW)
        service.issue(account)
        service.clock = lambda: NOW + timedelta(hours=1)
        service.expire_user_sessions(account)
        db.commit()
        service.expire_user_sessions(account)
        assert db.get(User, account).last_session_ended_at == NOW + timedelta(minutes=5)
