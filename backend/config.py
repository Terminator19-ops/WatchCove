"""Application configuration loaded from environment variables and ``.env``."""

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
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
    environment: Literal["development", "test", "production"] = "development"
    auth_cookie_name: str = Field(default="watchcove_session", pattern=r"^[A-Za-z0-9_-]+$")
    auth_cookie_path: str = Field(default="/", pattern=r"^/[^\x00-\x20;]*$")
    auth_cookie_domain: str | None = Field(default=None, pattern=r"^\.?[A-Za-z0-9.-]+$")
    auth_cookie_secure: bool = False
    auth_throttle_key: SecretStr | None = Field(default=None, repr=False)
    auth_public_url: str = "http://localhost:5173"
    email_provider: Literal["development", "smtp"] | None = None
    email_from: str | None = None
    smtp_host: str | None = None
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_security: Literal["starttls", "ssl"] = "starttls"
    smtp_username: str | None = Field(default=None, repr=False)
    smtp_password: SecretStr | None = Field(default=None, repr=False)
    registration_allowed_emails: str = ""

    @model_validator(mode="after")
    def validate_registration_allowlist(self) -> "Settings":
        if self.environment == "production" and not any(
            email.strip() for email in self.registration_allowed_emails.split(",")
        ):
            raise ValueError("REGISTRATION_ALLOWED_EMAILS is required in production")
        return self

    @field_validator("auth_public_url")
    @classmethod
    def validate_auth_public_url(cls, value: str) -> str:
        url = urlsplit(value)
        if (url.scheme not in {"http", "https"} or not url.hostname or url.username
                or url.password or url.query or url.fragment):
            raise ValueError("AUTH_PUBLIC_URL must be an HTTP(S) base URL without credentials, query or fragment")
        return value.rstrip("/")

    @property
    def secure_auth_cookie(self) -> bool:
        return self.environment == "production" or self.auth_cookie_secure

    @model_validator(mode="after")
    def validate_cookie_prefix(self) -> "Settings":
        if self.auth_cookie_name.startswith("__Secure-") and not self.secure_auth_cookie:
            raise ValueError("__Secure- cookies require secure transport")
        if self.auth_cookie_name.startswith("__Host-"):
            if not self.secure_auth_cookie or self.auth_cookie_path != "/" or self.auth_cookie_domain:
                raise ValueError("__Host- cookies require secure transport, root path and no domain")
        return self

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
