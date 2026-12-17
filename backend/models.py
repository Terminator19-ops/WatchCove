"""SQLAlchemy models for the V0 users and media tables."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from backend.db import Base
from backend.identity import normalize_email, normalize_username


class Plan(Base):
    __tablename__ = "plans"
    __table_args__ = (
        CheckConstraint("max_sessions > 0 AND idle_seconds > 0 AND absolute_seconds >= idle_seconds AND quota_bytes >= 0", name="ck_plan_limits"),
        CheckConstraint("viewing_seconds >= 0", name="ck_plan_viewing"),
    )

    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    max_sessions: Mapped[int]
    idle_seconds: Mapped[int]
    absolute_seconds: Mapped[int]
    quota_bytes: Mapped[int] = mapped_column(BigInteger)
    viewing_seconds: Mapped[int] = mapped_column(server_default="600")


class User(Base):
    """A media owner. V0 seeds exactly one development user."""

    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("username", name="uq_users_username"),
        UniqueConstraint("email", name="uq_users_email"),
        CheckConstraint("email = lower(btrim(email)) AND username = lower(btrim(username)) AND email <> '' AND username <> ''", name="ck_users_identity"),
        CheckConstraint("status IN ('active','inactive','pending_deletion')", name="ck_users_status"),
        CheckConstraint("password_hash LIKE '$argon2id$%'", name="ck_users_password_hash"),
        CheckConstraint("viewing_seconds_override >= 0", name="ck_user_viewing"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    username: Mapped[str] = mapped_column(String(50), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    email: Mapped[str] = mapped_column(String(320))
    password_hash: Mapped[str | None] = mapped_column(String(512))
    status: Mapped[str] = mapped_column(String(20), server_default="active")
    plan_name: Mapped[str] = mapped_column(ForeignKey("plans.name", name="fk_users_plan"), server_default="free")
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_session_ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deletion_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deletion_deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    viewing_seconds_override: Mapped[int | None]

    @validates("email", "username")
    def normalize_identity(self, key: str, value: str) -> str:
        if key == "email":
            return normalize_email(value)
        return normalize_username(value)

    media: Mapped[list[Media]] = relationship(
        back_populates="owner",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class Media(Base):
    """Metadata for one video stored outside PostgreSQL."""

    __tablename__ = "media"
    __table_args__ = (
        UniqueConstraint("owner_id", "sha256", name="uq_media_owner_sha256"),
        UniqueConstraint("storage_key", name="uq_media_storage_key"),
        CheckConstraint(
            "size_bytes >= 0", name="ck_media_size_bytes_nonnegative"
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    title: Mapped[str | None] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    storage_key: Mapped[str] = mapped_column(String(500), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="ready"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    owner: Mapped[User] = relationship(back_populates="media")


class AccountSession(Base):
    __tablename__ = "account_sessions"
    __table_args__ = (
        CheckConstraint("octet_length(secret_hash) = 32 AND octet_length(csrf_hash) = 32", name="ck_account_sessions_1"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    secret_hash: Mapped[bytes] = mapped_column()
    csrf_hash: Mapped[bytes] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_activity_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    idle_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    absolute_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revocation_reason: Mapped[str | None] = mapped_column(String(128))
    device_label: Mapped[str | None] = mapped_column(String(128))


class AccountToken(Base):
    __tablename__ = "account_tokens"
    __table_args__ = (
        CheckConstraint("purpose IN ('email_verification','password_reset','email_change')", name="ck_account_tokens_1"),
        CheckConstraint("expires_at = created_at + CASE purpose WHEN 'password_reset' THEN interval '15 minutes' ELSE interval '24 hours' END", name="ck_token_lifetime"),
        CheckConstraint("octet_length(token_hash) = 32", name="ck_account_tokens_2"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    purpose: Mapped[str] = mapped_column(String(128))
    token_hash: Mapped[bytes] = mapped_column(unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    target_email: Mapped[str | None] = mapped_column(String(320))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SecurityEvent(Base):
    __tablename__ = "security_events"
    __table_args__ = (
        CheckConstraint("kind IN ('registration','login_success','login_failure','logout','password_change','password_reset','email_change','session_revocation','deletion_request','recovery')", name="ck_security_events_1"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    kind: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuthThrottle(Base):
    __tablename__ = "auth_throttles"
    __table_args__ = (
        CheckConstraint("octet_length(pair_hash) = 32 AND failed_attempts >= 0", name="ck_auth_throttles_1"),
    )

    pair_hash: Mapped[bytes] = mapped_column(primary_key=True)
    failed_attempts: Mapped[int] = mapped_column(server_default="0")
    last_failure_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    blocked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PlaybackLease(Base):
    __tablename__ = "playback_leases"
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    id: Mapped[UUID] = mapped_column(default=uuid4, unique=True)
    media_id: Mapped[UUID] = mapped_column(ForeignKey("media.id", ondelete="CASCADE"))
    last_report_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    playing: Mapped[bool] = mapped_column(default=False)


class ViewingInterval(Base):
    __tablename__ = "viewing_intervals"
    __table_args__ = (
        CheckConstraint("ended_at >= started_at", name="ck_viewing_interval"),
        Index("ix_viewing_user_end", "user_id", "ended_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
