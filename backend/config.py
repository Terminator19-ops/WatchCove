"""Application configuration loaded from environment variables and ``.env``."""

from functools import lru_cache
from pathlib import Path

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Required runtime configuration.

    Values are read from the process environment first and then from the
    project-root ``.env`` file. Both settings are required so the application
    never silently falls back to repository-local storage or an implicit
    database.
    """

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        hide_input_in_errors=True,
    )

    database_url: str
    media_storage_root: Path

    @field_validator("database_url")
    @classmethod
    def normalize_database_url(cls, value: str) -> str:
        value = value.strip()
        if value.startswith("postgres://"):
            value = "postgresql+psycopg://" + value.removeprefix("postgres://")
        elif value.startswith("postgresql://"):
            value = "postgresql+psycopg://" + value.removeprefix("postgresql://")

        if not value.startswith("postgresql+psycopg://"):
            raise ValueError(
                "DATABASE_URL must be a PostgreSQL URL "
                "(postgresql:// or postgresql+psycopg://)"
            )
        return value

    @field_validator("media_storage_root")
    @classmethod
    def require_absolute_media_root(cls, value: Path) -> Path:
        value = value.expanduser()
        if not value.is_absolute():
            raise ValueError("MEDIA_STORAGE_ROOT must be an absolute path")
        return value.resolve()

    @model_validator(mode="after")
    def refuse_repository_local_media(self) -> "Settings":
        root = self.media_storage_root
        if root == PROJECT_ROOT or PROJECT_ROOT in root.parents:
            raise ValueError(
                "MEDIA_STORAGE_ROOT must point outside the source repository"
            )
        return self


@lru_cache
def get_settings() -> Settings:
    """Return the validated settings singleton."""
    return Settings()
