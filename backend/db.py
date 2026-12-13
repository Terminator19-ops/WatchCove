"""Database engine, session factory, and startup connectivity check."""

from functools import lru_cache

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from backend.config import get_settings


class Base(DeclarativeBase):
    """Declarative base shared by the application models and Alembic."""


def build_engine(database_url: str | None = None) -> Engine:
    """Build a pre-pinged engine from ``DATABASE_URL`` or an explicit URL."""
    url = database_url or get_settings().database_url
    return create_engine(url, pool_pre_ping=True)


@lru_cache
def get_engine() -> Engine:
    """Return the lazily created application engine."""
    return build_engine()


@lru_cache
def get_session_factory() -> sessionmaker[Session]:
    """Return the application session factory."""
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


class DatabaseUnavailable(RuntimeError):
    """Raised when the application cannot reach PostgreSQL."""


def check_database_connection(engine: Engine | None = None) -> None:
    """Fail with a safe, actionable error when PostgreSQL is unreachable.

    The underlying exception is intentionally chained rather than rendered, so
    a database URL or credentials never reach application output.
    """
    try:
        target = engine or get_engine()
        with target.connect() as connection:
            connection.execute(text("SELECT 1"))
    except (SQLAlchemyError, ValueError) as exc:
        raise DatabaseUnavailable(
            "Cannot connect to PostgreSQL. Check DATABASE_URL and that the "
            "database is running."
        ) from exc
