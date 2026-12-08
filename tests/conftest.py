"""Shared PostgreSQL fixtures.

Every integration test gets a brand-new schema. The development schema is
never migrated, truncated, or otherwise touched by the test suite.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from backend.config import get_settings
from backend.db import Base
from backend import models  # noqa: F401  (registers the tables on Base)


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
    Base.metadata.create_all(engine)
    try:
        yield engine
    finally:
        engine.dispose()
