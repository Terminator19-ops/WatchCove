from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.models import Plan, User


@pytest.mark.parametrize("field", ["email", "username"])
def test_canonical_account_identity(schema_engine, field):
    with Session(schema_engine) as session:
        owner = User(id=uuid4(), username=" Owner ", email=" Person@Example.Org ")
        session.add(owner)
        session.commit()
        assert (owner.username, owner.email, owner.plan_name) == ("owner", "person@example.org", "free")
        other = dict(username="other", email="other@example.org")
        other[field] = getattr(owner, field).upper()
        session.add(User(id=uuid4(), **other))
        with pytest.raises(IntegrityError):
            session.flush()


def test_plan_policy(schema_engine):
    with Session(schema_engine) as session:
        free = session.get(Plan, "free")
        assert (free.max_sessions, free.idle_seconds, free.absolute_seconds) == (1, 604800, 2592000)
        assert free.quota_bytes > 0
        assert session.get(Plan, "pro").max_sessions > 1


@pytest.mark.parametrize("status", ["active", "inactive", "pending_deletion", "unknown"])
def test_account_status(schema_engine, status):
    with Session(schema_engine) as session:
        session.add(User(id=uuid4(), username="account", email="a@example.org", status=status))
        if status == "unknown":
            with pytest.raises(IntegrityError):
                session.flush()
        else:
            session.flush()


def test_security_records(schema_engine):
    from datetime import UTC, datetime, timedelta
    from hashlib import sha256

    from backend.models import AccountSession, AccountToken, AuthThrottle, SecurityEvent

    now = datetime.now(UTC)
    owner_id = uuid4()
    digest = sha256(b"fixture").digest()
    with Session(schema_engine) as session:
        session.add(User(id=owner_id, username="account", email="a@example.org"))
        session.flush()
        for _ in range(2):
            session.add(AccountSession(user_id=owner_id, secret_hash=digest, csrf_hash=digest,
                                       idle_expires_at=now + timedelta(minutes=5),
                                       absolute_expires_at=now + timedelta(minutes=10)))
        for purpose, lifetime in [("email_verification", timedelta(hours=24)),
                                  ("password_reset", timedelta(minutes=15))]:
            session.add(AccountToken(user_id=owner_id, purpose=purpose,
                                     token_hash=sha256(purpose.encode()).digest(),
                                     created_at=now, expires_at=now + lifetime))
        session.add(SecurityEvent(kind="login_failure", user_id=owner_id))
        session.add(AuthThrottle(pair_hash=digest, failed_attempts=5, last_failure_at=now,
                                 blocked_until=now + timedelta(minutes=30)))
        session.commit()
        assert len(session.scalars(select(AccountSession)).all()) == 2
        token = session.scalars(select(AccountToken)).first()
        assert token.consumed_at is None
        token.consumed_at = now
        session.commit()
        assert token.consumed_at == now
        assert session.scalar(select(SecurityEvent)).kind == "login_failure"
        assert session.get(AuthThrottle, digest).blocked_until == now + timedelta(minutes=30)
        token.token_hash = b"short"
        with pytest.raises(IntegrityError):
            session.flush()


def test_upgrade_preserves_existing_owner_and_media(db_engine, test_schema):
    from alembic import command
    from sqlalchemy import text
    from tests.test_seed_and_migration import _alembic_config, _schema_engine

    engine = _schema_engine(db_engine, test_schema)
    config = _alembic_config(test_schema)
    owner_id, media_id = uuid4(), uuid4()
    try:
        with engine.connect() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "0001_initial")
            connection.execute(text("INSERT INTO users(id, username) VALUES (:id, 'legacy')"), {"id": owner_id})
            connection.execute(text(
                "INSERT INTO media(id, owner_id, original_filename, content_type, size_bytes, storage_key, sha256) "
                "VALUES (:id, :owner, 'old.mp4', 'video/mp4', 10, 'old.mp4', :hash)"
            ), {"id": media_id, "owner": owner_id, "hash": "a" * 64})
            connection.commit()
            command.upgrade(config, "head")
            command.upgrade(config, "head")
            assert connection.execute(text("SELECT owner_id FROM media WHERE id=:id"), {"id": media_id}).scalar() == owner_id
            assert connection.execute(text("SELECT email FROM users WHERE id=:id"), {"id": owner_id}).scalar() == f"{owner_id}@watchcove.invalid"
            config.attributes.pop("version_table_schema")
            command.check(config)
    finally:
        engine.dispose()


