from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import ArgumentError, IntegrityError, OperationalError
from sqlalchemy.orm import Session

from backend.db import (
    DatabaseUnavailable,
    build_engine,
    check_database_connection,
)
from backend.models import Media, User


class BrokenEngine:
    def connect(self):
        raise OperationalError(
            "connect", {}, RuntimeError("password=super-secret")
        )


def make_media(owner_id: UUID, **overrides) -> Media:
    values = {
        "id": uuid4(),
        "owner_id": owner_id,
        "original_filename": "clip.mp4",
        "content_type": "video/mp4",
        "size_bytes": 10,
        "storage_key": f"videos/users/{owner_id}/media/{uuid4().hex}.mp4",
        "sha256": "a" * 64,
        "status": "ready",
    }
    values.update(overrides)
    return Media(**values)


def test_build_engine_accepts_postgresql_url() -> None:
    engine = build_engine("postgresql+psycopg://u:p@localhost:5432/db")
    try:
        assert engine.url.drivername == "postgresql+psycopg"
        assert engine.url.database == "db"
    finally:
        engine.dispose()


def test_connectivity_check_succeeds(schema_engine: Engine) -> None:
    check_database_connection(schema_engine)


def test_connectivity_failure_is_clear_and_safe() -> None:
    with pytest.raises(DatabaseUnavailable) as error:
        check_database_connection(BrokenEngine())  # type: ignore[arg-type]

    message = str(error.value)
    assert "Cannot connect to PostgreSQL" in message
    assert "super-secret" not in message


def test_connectivity_check_wraps_engine_construction_value_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken_engine() -> Engine:
        raise ValueError("postgresql+psycopg://u:super-secret@host:badport/db")

    monkeypatch.setattr("backend.db.get_engine", broken_engine)

    with pytest.raises(DatabaseUnavailable) as error:
        check_database_connection()

    message = str(error.value)
    assert "Cannot connect to PostgreSQL" in message
    assert "super-secret" not in message


def test_connectivity_check_wraps_engine_construction_sqlalchemy_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken_engine() -> Engine:
        raise ArgumentError("postgresql+psycopg://u:super-secret@host:badport/db")

    monkeypatch.setattr("backend.db.get_engine", broken_engine)

    with pytest.raises(DatabaseUnavailable) as error:
        check_database_connection()

    message = str(error.value)
    assert "Cannot connect to PostgreSQL" in message
    assert "super-secret" not in message


def test_media_owner_relationship_and_native_uuid(schema_engine: Engine) -> None:
    user_id = uuid4()

    with Session(schema_engine, expire_on_commit=False) as session:
        user = User(id=user_id, username="owner", email="owner@example.invalid")
        session.add(user)
        session.commit()

        media = make_media(user_id)
        session.add(media)
        session.commit()

        assert isinstance(media.id, UUID)
        assert media.id.hex == str(media.id).replace("-", "")
        assert media.owner.username == "owner"
        assert media in user.media
        assert media.status == "ready"


def test_duplicate_owner_sha256_is_rejected(schema_engine: Engine) -> None:
    user_id = uuid4()

    with Session(schema_engine, expire_on_commit=False) as session:
        session.add(User(id=user_id, username="owner", email="owner@example.invalid"))
        session.commit()
        session.add(make_media(user_id))
        session.commit()

        duplicate = make_media(
            user_id,
            sha256="a" * 64,
            storage_key=f"videos/users/{user_id}/media/{uuid4().hex}.mp4",
        )
        session.add(duplicate)
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()


def test_foreign_key_requires_existing_owner(schema_engine: Engine) -> None:
    with Session(schema_engine) as session:
        session.add(make_media(uuid4()))
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()
