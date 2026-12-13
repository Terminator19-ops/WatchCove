from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.auth_throttle import LoginThrottle, authenticate_password, throttle_key
from backend.models import AuthThrottle, SecurityEvent, User
from backend.passwords import hash_password
from tests.test_config import make_settings

NOW = datetime(2026, 12, 13, tzinfo=UTC)
KEY = b"test-only-key-material-32-bytes!!"


def test_pair_key_canonicalizes_identity_and_ip():
    first = throttle_key(" User@Example.Org ", "127.0.0.1", KEY)
    assert first == throttle_key("user@example.org", "::ffff:127.0.0.1", KEY)
    assert first != throttle_key("other@example.org", "127.0.0.1", KEY)
    assert first != throttle_key("user@example.org", "127.0.0.2", KEY)
    assert len(first) == 32
    with pytest.raises(ValueError):
        throttle_key("user@example.org", "127.0.0.1", b"short")


def test_progressive_throttle_and_expiry_reset(schema_engine):
    with Session(schema_engine) as db:
        clock = NOW
        throttle = LoginThrottle(db, KEY, clock=lambda: clock)
        for _ in range(4):
            throttle.failed("person@example.org", "127.0.0.1")
            assert throttle.allowed("person@example.org", "127.0.0.1")
        throttle.failed("person@example.org", "127.0.0.1")
        row = db.scalar(select(AuthThrottle))
        assert row.failed_attempts == 5
        assert row.blocked_until == clock + timedelta(seconds=30)
        assert not throttle.allowed("person@example.org", "127.0.0.1")
        throttle.failed("person@example.org", "127.0.0.1")
        assert row.failed_attempts == 5
        for seconds in [60, 120, 240, 480, 960, 1800]:
            clock = row.blocked_until
            assert throttle.allowed("person@example.org", "127.0.0.1")
            throttle.failed("person@example.org", "127.0.0.1")
            assert row.blocked_until == clock + timedelta(seconds=seconds)
        clock = row.blocked_until
        assert throttle.allowed("person@example.org", "127.0.0.1")
        assert row.failed_attempts == 0
        assert row.blocked_until is None


def test_concurrent_failures_are_counted_atomically(schema_engine):
    def fail(_):
        with Session(schema_engine) as db, db.begin():
            LoginThrottle(db, KEY, clock=lambda: NOW).failed("person@example.org", "127.0.0.1")
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(fail, range(4)))
    with Session(schema_engine) as db:
        assert db.scalar(select(AuthThrottle)).failed_attempts == 4


def test_authentication_success_resets_and_records_audit(schema_engine):
    settings = make_settings(auth_throttle_key=KEY.decode())
    with Session(schema_engine) as db:
        user = User(id=uuid4(), username="member", email="member@example.org",
                    password_hash=hash_password("test password for account"), email_verified_at=NOW)
        db.add(user)
        db.commit()
        assert authenticate_password(db, "member@example.org", "wrong", "127.0.0.1", settings) is None
        db.commit()
        assert authenticate_password(db, " MEMBER@example.org ", "test password for account", "127.0.0.1", settings).id == user.id
        db.commit()
        assert db.scalar(select(AuthThrottle)).failed_attempts == 0
        assert [row.kind for row in db.scalars(select(SecurityEvent).order_by(SecurityEvent.created_at))] == ["login_failure", "login_success"]


@pytest.mark.parametrize("state", ["unknown", "inactive", "pending_deletion", "unverified", "no_password"])
def test_login_failures_have_same_return_value(schema_engine, state):
    settings = make_settings(auth_throttle_key=KEY.decode())
    with Session(schema_engine) as db:
        if state != "unknown":
            db.add(User(id=uuid4(), username="member", email="member@example.org",
                        password_hash=None if state == "no_password" else hash_password("test password for account"),
                        status=state if state in {"inactive", "pending_deletion"} else "active",
                        email_verified_at=None if state == "unverified" else NOW))
            db.commit()
        assert authenticate_password(db, "member@example.org", "test password for account", "127.0.0.1", settings) is None
        db.commit()
        assert db.scalar(select(AuthThrottle)).failed_attempts == 1
        assert db.scalar(select(SecurityEvent)).kind == "login_failure"


def test_throttle_configuration_fails_closed(schema_engine):
    with Session(schema_engine) as db:
        with pytest.raises(RuntimeError, match="AUTH_THROTTLE_KEY"):
            authenticate_password(db, "a@example.org", "wrong", "127.0.0.1", make_settings(auth_throttle_key=None))


def test_blocked_login_keeps_deadline_and_does_not_verify_password(schema_engine, monkeypatch):
    settings = make_settings(auth_throttle_key=KEY.decode())
    with Session(schema_engine) as db:
        throttle = LoginThrottle(db, KEY)
        for _ in range(5):
            throttle.failed("member@example.org", "127.0.0.1")
        db.commit()
        deadline = db.scalar(select(AuthThrottle)).blocked_until

        def unexpected_verification(*args):
            pytest.fail("A blocked request reached expensive password verification")

        monkeypatch.setattr("backend.auth_throttle.verify_password", unexpected_verification)
        assert authenticate_password(db, "member@example.org", "wrong", "127.0.0.1", settings) is None
        db.commit()
        assert db.scalar(select(AuthThrottle)).blocked_until == deadline


def test_throttle_key_is_hidden_in_settings():
    settings = make_settings(auth_throttle_key=KEY.decode())
    assert KEY.decode() not in repr(settings)
