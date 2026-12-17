"""Shared PostgreSQL fixtures.

Every integration test gets a brand-new schema. The development schema is
never migrated, truncated, or otherwise touched by the test suite.
"""

from __future__ import annotations

import os
import re
from datetime import UTC, datetime
from collections.abc import Iterator
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from backend import main
from backend.auth_http import get_authenticated_session
from backend.seed import DEV_USER_ID
from backend import models  # noqa: F401  (registers the tables on Base)
from backend.config import get_settings
from alembic import command
from alembic.config import Config
from backend.config import PROJECT_ROOT
from backend.seed import seed_dev_user
from backend.storage import LocalStorage


def _require_db() -> bool:
    """Return whether PostgreSQL integration tests must fail instead of skip."""
    return os.environ.get("WATCHCOVE_REQUIRE_DB", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


@pytest.fixture(scope="session")
def db_engine() -> Iterator[Engine]:
    require = _require_db()

    try:
        settings = get_settings()
    except Exception as exc:
        if require:
            pytest.fail(
                "PostgreSQL settings unavailable and WATCHCOVE_REQUIRE_DB is set: "
                f"{type(exc).__name__}"
            )
        # Configuration is optional for pure unit tests.
        pytest.skip(f"PostgreSQL settings unavailable: {type(exc).__name__}")

    try:
        engine = create_engine(
            settings.database_url,
            pool_pre_ping=True,
            connect_args={"connect_timeout": 3},
        )
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception as exc:
        engine.dispose()
        if require:
            pytest.fail(
                "PostgreSQL unavailable and WATCHCOVE_REQUIRE_DB is set: "
                f"{type(exc).__name__}"
            )
        pytest.skip(f"PostgreSQL unavailable: {type(exc).__name__}")

    yield engine
    engine.dispose()


@pytest.fixture
def test_schema(db_engine: Engine) -> Iterator[str]:
    schema = f"test_{uuid4().hex}"
    if not re.fullmatch(r"test_[0-9a-f]{32}", schema):
        raise RuntimeError("refusing to use an unsafe test schema name")

    with db_engine.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))

    try:
        yield schema
    finally:
        with db_engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))


@pytest.fixture
def schema_engine(db_engine: Engine, test_schema: str) -> Iterator[Engine]:
    """Engine whose connections resolve unqualified tables to the test schema."""
    engine = create_engine(
        db_engine.url,
        pool_pre_ping=True,
        connect_args={"options": f"-csearch_path={test_schema}"},
    )
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    with engine.connect() as connection:
        config.attributes["connection"] = connection
        config.attributes["version_table_schema"] = test_schema
        command.upgrade(config, "head")
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def legacy_media_auth(monkeypatch):
    """Keep V0 media mechanics tests focused; V1.5 tests use real sessions."""
    main.app.dependency_overrides[get_authenticated_session] = lambda: SimpleNamespace(
        user=SimpleNamespace(id=DEV_USER_ID)
    )
    monkeypatch.setattr(main, "_require_current_media_session", lambda *args: None)
    monkeypatch.setattr(main, "validate_stream", lambda *args: None)
    yield
    main.app.dependency_overrides.pop(get_authenticated_session, None)


@pytest.fixture
def media_env(tmp_path, schema_engine: Engine, monkeypatch: pytest.MonkeyPatch, legacy_media_auth):
    """Isolated storage root and DB session for listing/streaming tests.

    Mirrors the upload fixture: the storage root must sit outside the source
    repository, so ``backend.storage.PROJECT_ROOT`` is pointed at a fake sibling
    directory under ``tmp_path``. The FastAPI session factory and storage adapter
    are monkeypatched to the isolated test schema and storage root.
    """
    fake_repo = tmp_path / "repo"
    fake_repo.mkdir()
    monkeypatch.setattr("backend.storage.PROJECT_ROOT", fake_repo)

    storage_root = tmp_path / "media"
    storage_root.mkdir()
    storage = LocalStorage(storage_root)

    factory = sessionmaker(bind=schema_engine, expire_on_commit=False)
    with factory() as session:
        user = seed_dev_user(session)
        user.email_verified_at = datetime.now(UTC)
        session.commit()

    monkeypatch.setattr(main, "get_storage", lambda: storage)
    monkeypatch.setattr(main, "get_session_factory", lambda: factory)

    return SimpleNamespace(
        client=TestClient(main.app),
        storage=storage,
        storage_root=storage_root,
        factory=factory,
    )
