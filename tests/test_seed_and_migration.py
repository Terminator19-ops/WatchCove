from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import create_engine, func, inspect, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from backend import preflight
from backend import seed as seed_cmd
from backend.config import PROJECT_ROOT, Settings
from backend.db import DatabaseUnavailable
from backend.models import User
from backend.seed import DEV_USER_ID, DEV_USERNAME, seed_dev_user


def test_seed_dev_user_is_idempotent(schema_engine: Engine) -> None:
    with Session(schema_engine, expire_on_commit=False) as session:
        first = seed_dev_user(session)
        second = seed_dev_user(session)
        count = session.scalar(select(func.count()).select_from(User))

    assert first.id == DEV_USER_ID
    assert second.id == DEV_USER_ID
    assert first.username == DEV_USERNAME
    assert count == 1


def test_seed_refuses_conflicting_dev_username(schema_engine: Engine) -> None:
    with Session(schema_engine) as session:
        session.add(User(id=uuid4(), username=DEV_USERNAME, email="owner@example.invalid"))
        session.commit()

        with pytest.raises(RuntimeError, match="different ID"):
            seed_dev_user(session)


def _alembic_config(schema: str) -> Config:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    config.attributes["version_table_schema"] = schema
    return config


def _schema_engine(db_engine: Engine, schema: str) -> Engine:
    return create_engine(
        db_engine.url,
        pool_pre_ping=True,
        connect_args={"options": f"-csearch_path={schema}"},
    )


def test_alembic_upgrade_creates_expected_schema(
    db_engine: Engine, test_schema: str
) -> None:
    engine = _schema_engine(db_engine, test_schema)
    config = _alembic_config(test_schema)

    try:
        with engine.connect() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")

        with engine.connect() as connection:
            inspector = inspect(connection)
            tables = set(inspector.get_table_names(schema=test_schema))
            media_columns = {
                column["name"]
                for column in inspector.get_columns("media", schema=test_schema)
            }
            user_columns = {
                column["name"]
                for column in inspector.get_columns("users", schema=test_schema)
            }
            media_uniques = {
                tuple(constraint["column_names"])
                for constraint in inspector.get_unique_constraints(
                    "media", schema=test_schema
                )
            }
            media_foreign_keys = inspector.get_foreign_keys(
                "media", schema=test_schema
            )
            media_indexes = inspector.get_indexes("media", schema=test_schema)

        assert {"users", "media", "alembic_version"} <= tables
        assert {"id", "username", "created_at", "email", "password_hash", "plan_name"} <= user_columns
        assert media_columns == {
            "id",
            "owner_id",
            "original_filename",
            "title",
            "content_type",
            "size_bytes",
            "storage_key",
            "sha256",
            "status",
            "created_at",
        }
        assert ("owner_id", "sha256") in media_uniques
        assert ("storage_key",) in media_uniques
        assert any(
            foreign_key["referred_table"] == "users"
            and foreign_key["constrained_columns"] == ["owner_id"]
            for foreign_key in media_foreign_keys
        )
        assert any(
            index["name"] == "ix_media_owner_id" for index in media_indexes
        )
    finally:
        engine.dispose()


def test_alembic_upgrade_is_repeatable(
    db_engine: Engine, test_schema: str
) -> None:
    engine = _schema_engine(db_engine, test_schema)
    config = _alembic_config(test_schema)

    try:
        with engine.connect() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        with engine.connect() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
    finally:
        engine.dispose()


def test_alembic_downgrade_removes_domain_tables(
    db_engine: Engine, test_schema: str
) -> None:
    engine = _schema_engine(db_engine, test_schema)
    config = _alembic_config(test_schema)

    try:
        with engine.connect() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        with engine.connect() as connection:
            config.attributes["connection"] = connection
            command.downgrade(config, "base")
        with engine.connect() as connection:
            tables = set(inspect(connection).get_table_names(schema=test_schema))
        assert "users" not in tables
        assert "media" not in tables
    finally:
        engine.dispose()


def test_preflight_reports_success(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(preflight, "check_database_connection", lambda: None)

    assert preflight.main() == 0
    assert "Database connection OK." in capsys.readouterr().out


def test_preflight_reports_failure(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail() -> None:
        raise DatabaseUnavailable("database is down")

    monkeypatch.setattr(preflight, "check_database_connection", fail)

    assert preflight.main() == 1
    assert "database is down" in capsys.readouterr().err


def test_preflight_hides_invalid_configuration_details(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    try:
        Settings(
            database_url="sqlite:///secret.db",
            media_storage_root=PROJECT_ROOT / "media",
        )
    except ValidationError as exc:
        configuration_error = exc
    else:
        pytest.fail("The invalid SQLite URL should have failed validation")

    def fail() -> None:
        raise configuration_error

    monkeypatch.setattr(preflight, "check_database_connection", fail)

    assert preflight.main() == 1
    error = capsys.readouterr().err
    assert "invalid database configuration" in error
    assert "sqlite" not in error.lower()


def test_seed_hides_validation_error_details(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail() -> None:
        raise ValidationError.from_exception_data(
            "Settings",
            [
                {
                    "type": "value_error",
                    "loc": ("database_url",),
                    "msg": "Value error, DATABASE_URL must be a PostgreSQL URL",
                    "input": "sqlite:///u:super-secret-pw@127.0.0.1/db",
                    "ctx": {"error": {}},
                }
            ],
        )

    monkeypatch.setattr(seed_cmd, "get_session_factory", fail)

    assert seed_cmd.main() == 1
    error = capsys.readouterr().err
    assert "super-secret-pw" not in error
    assert "seed failed" in error
