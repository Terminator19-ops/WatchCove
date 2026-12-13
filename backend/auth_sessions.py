"""Transactional session lifecycle. Callers own commit/rollback and the DB session.

All lifecycle writes lock the account first, serializing issuance and revocation.
Resolution returns None on authentication failure so expiry updates can commit.
"""

import hashlib
import hmac
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import AccountSession, Plan, SecurityEvent, User


def secret_digest(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8")).digest()


def parse_session_cookie(value: str | None) -> tuple[UUID, str] | None:
    if value is None or not re.fullmatch(r"[0-9a-f]{32}\.[A-Za-z0-9_-]{43}", value):
        return None
    identifier, secret = value.split(".")
    return UUID(hex=identifier), secret


def _csrf_token(secret: str) -> str:
    # Deterministic per-session token permits reloads and concurrent browser tabs.
    return hmac.new(secret.encode("ascii"), b"watchcove-csrf-v1", hashlib.sha256).hexdigest()


@dataclass(frozen=True)
class IssuedSession:
    session_id: UUID
    absolute_expires_at: datetime
    cookie_value: str = field(repr=False)
    csrf_token: str = field(repr=False)


@dataclass(frozen=True)
class AuthenticatedSession:
    user: User
    session: AccountSession
    csrf_token: str = field(repr=False)


class SessionService:
    def __init__(self, db: Session, *, clock: Callable[[], datetime] | None = None):
        self.db = db
        self.clock = clock or (lambda: datetime.now(UTC))

    def _lock_user(self, user_id: UUID) -> User | None:
        return self.db.scalar(
            select(User).where(User.id == user_id).with_for_update()
            .execution_options(populate_existing=True)
        )

    def _sessions(self, user: User) -> list[AccountSession]:
        return list(self.db.scalars(
            select(AccountSession).where(AccountSession.user_id == user.id)
            .order_by(AccountSession.created_at, AccountSession.id)
            .execution_options(populate_existing=True)
        ))

    def _active_sessions(self, user: User, now: datetime) -> list[AccountSession]:
        rows = self._sessions(user)
        active = []
        for row in rows:
            deadline = min(row.idle_expires_at, row.absolute_expires_at)
            if row.revoked_at is None and deadline <= now:
                row.revoked_at = deadline
                row.revocation_reason = "expired"
            if row.revoked_at is None:
                active.append(row)
        if rows and not active:
            ended_at = max(row.revoked_at for row in rows)
            if user.last_session_ended_at is None or ended_at > user.last_session_ended_at:
                user.last_session_ended_at = ended_at
        return active

    def expire_user_sessions(self, user_id: UUID) -> None:
        """Reconcile expired rows on access or from a future cleanup worker."""
        user = self._lock_user(user_id)
        if user is not None:
            self._active_sessions(user, self.clock())

    def _revoke(self, row: AccountSession, now: datetime, reason: str) -> None:
        if row.revoked_at is None:
            row.revoked_at = now
            row.revocation_reason = reason
            self.db.add(SecurityEvent(user_id=row.user_id, kind="session_revocation", created_at=now))

    def issue(self, user_id: UUID, *, device_label: str | None = None) -> IssuedSession | None:
        """Issue only after the caller has authenticated the account's credentials.

        When the plan limit is reached, replace the oldest active session.
        """
        user = self._lock_user(user_id)
        if user is None or user.status != "active" or user.email_verified_at is None:
            return None
        now = self.clock()
        policy = self.db.get(Plan, user.plan_name, populate_existing=True)
        active = self._active_sessions(user, now)
        for row in active[:max(0, len(active) - policy.max_sessions + 1)]:
            self._revoke(row, now, "session_limit")
        self._active_sessions(user, now)
        secret = secrets.token_urlsafe(32)
        csrf = _csrf_token(secret)
        row = AccountSession(
            id=uuid4(), user_id=user.id, secret_hash=secret_digest(secret),
            csrf_hash=secret_digest(csrf), created_at=now, last_activity_at=now,
            idle_expires_at=now + timedelta(seconds=policy.idle_seconds),
            absolute_expires_at=now + timedelta(seconds=policy.absolute_seconds),
            device_label=" ".join(device_label.split())[:128] if device_label else None,
        )
        self.db.add(row)
        self.db.flush()
        return IssuedSession(row.id, row.absolute_expires_at, f"{row.id.hex}.{secret}", csrf)

    def resolve(
        self, cookie: str | None, *, csrf_token: str | None = None, require_csrf: bool = False,
    ) -> AuthenticatedSession | None:
        parsed = parse_session_cookie(cookie)
        if parsed is None:
            return None
        session_id, secret = parsed
        user_id = self.db.scalar(select(AccountSession.user_id).where(AccountSession.id == session_id))
        if user_id is None:
            return None
        user = self._lock_user(user_id)
        row = self.db.get(AccountSession, session_id, populate_existing=True)
        if user is None or row is None or not hmac.compare_digest(row.secret_hash, secret_digest(secret)):
            return None
        now = self.clock()
        self._active_sessions(user, now)
        if row.revoked_at is not None or user.status != "active" or user.email_verified_at is None:
            return None
        if require_csrf:
            if csrf_token is None or not re.fullmatch(r"[0-9a-f]{64}", csrf_token):
                return None
            if not hmac.compare_digest(row.csrf_hash, secret_digest(csrf_token)):
                return None
        policy = self.db.get(Plan, user.plan_name, populate_existing=True)
        row.last_activity_at = now
        row.idle_expires_at = min(now + timedelta(seconds=policy.idle_seconds), row.absolute_expires_at)
        return AuthenticatedSession(user, row, _csrf_token(secret))

    def regenerate(self, cookie: str) -> IssuedSession | None:
        authenticated = self.resolve(cookie)
        if authenticated is None:
            return None
        self._revoke(authenticated.session, self.clock(), "regenerated")
        return self.issue(authenticated.user.id, device_label=authenticated.session.device_label)

    def revoke(self, user_id: UUID, session_id: UUID) -> None:
        """The user ID must come from authenticated context, never request input."""
        user = self._lock_user(user_id)
        if user is None:
            return
        now = self.clock()
        for row in self._active_sessions(user, now):
            if row.id == session_id:
                self._revoke(row, now, "logout")
        self._active_sessions(user, now)

    def revoke_all(self, user_id: UUID) -> None:
        user = self._lock_user(user_id)
        if user is None:
            return
        now = self.clock()
        for row in self._active_sessions(user, now):
            self._revoke(row, now, "logout_all")
        self._active_sessions(user, now)
