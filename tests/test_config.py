from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.config import PROJECT_ROOT, Settings, get_settings


# Configuration validation does not require the directory to exist. Using a
# home-relative path keeps this test independent of the machine's temp setup.
MEDIA_ROOT = Path.home() / ".watchcove-test-media"


def make_settings(**overrides) -> Settings:
    values = {
        "database_url": "postgresql://watchcove:secret@127.0.0.1:5432/watchcove",
        "media_storage_root": MEDIA_ROOT,
    }
    values.update(overrides)
    if values.get("environment") == "production" and "registration_allowed_emails" not in overrides:
        values["registration_allowed_emails"] = "tester@example.org"
    return Settings(_env_file=None, **values)


def test_loads_required_values_and_normalizes_driver() -> None:
    settings = make_settings()

    assert settings.database_url == (
        "postgresql+psycopg://watchcove:secret@127.0.0.1:5432/watchcove"
    )
    assert settings.media_storage_root == MEDIA_ROOT.resolve()


def test_accepts_explicit_psycopg_url() -> None:
    settings = make_settings(
        database_url="postgresql+psycopg://u:p@localhost:5432/db",
    )

    assert settings.database_url == "postgresql+psycopg://u:p@localhost:5432/db"


def test_production_requires_registration_allowlist() -> None:
    with pytest.raises(ValidationError, match="REGISTRATION_ALLOWED_EMAILS"):
        make_settings(environment="production", registration_allowed_emails="")
    with pytest.raises(ValidationError, match="REGISTRATION_ALLOWED_EMAILS"):
        make_settings(environment="production", registration_allowed_emails=", ,")


def test_rejects_non_postgresql_url() -> None:
    with pytest.raises(ValidationError, match="DATABASE_URL must be a PostgreSQL URL"):
        make_settings(database_url="sqlite:///watchcove.db")


def test_validation_error_does_not_expose_database_url() -> None:
    secret = "super-secret-pw"
    with pytest.raises(ValidationError) as error:
        make_settings(database_url=f"sqlite:///u:{secret}@127.0.0.1/db")

    assert secret not in str(error.value)


def test_rejects_relative_storage_root() -> None:
    with pytest.raises(
        ValidationError, match="MEDIA_STORAGE_ROOT must be an absolute path"
    ):
        make_settings(media_storage_root=Path("media"))


def test_rejects_storage_root_inside_repository() -> None:
    with pytest.raises(
        ValidationError, match="must point outside the source repository"
    ):
        make_settings(media_storage_root=PROJECT_ROOT / "media")


def test_missing_required_settings_fail(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("MEDIA_STORAGE_ROOT", raising=False)
    get_settings.cache_clear()

    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None)

    missing_fields = {item["loc"][0] for item in error.value.errors()}
    assert missing_fields == {"database_url", "media_storage_root"}
