"""Registration and one-time-token services. The caller owns the transaction."""

import secrets
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.auth_email import AuthEmail
from backend.auth_sessions import SessionService, secret_digest
from backend.identity import normalize_email, normalize_username
from backend.models import AccountSession, AccountToken, Media, SecurityEvent, User
from backend.passwords import hash_password


class AuthFlows:
    def __init__(self, db: Session, public_url: str, *, clock: Callable[[], datetime] | None = None):
        self.db = db
        self.public_url = public_url
        self.clock = clock or (lambda: datetime.now(UTC))

    def _issue_token(self, user: User, purpose: str, now: datetime) -> AuthEmail:
        secret = secrets.token_urlsafe(32)
        lifetime = timedelta(hours=24) if purpose == "email_verification" else timedelta(minutes=15)
        path = "verify-email" if purpose == "email_verification" else "reset-password"
        self.db.add(AccountToken(
            user_id=user.id, purpose=purpose, token_hash=secret_digest(secret),
            created_at=now, expires_at=now + lifetime,
        ))
        return AuthEmail(purpose, user.email, f"{self.public_url}/{path}#token={secret}")

    def _release_expired_reservations(self, email: str, username: str, now: datetime) -> None:
        conflicts = self.db.scalars(
            select(User).where(or_(User.email == email, User.username == username))
            .order_by(User.id).with_for_update().execution_options(populate_existing=True)
        ).all()
        for user in conflicts:
            if user.email_verified_at is not None or user.status != "active":
                continue
            deadline = self.db.scalar(select(func.max(AccountToken.expires_at)).where(
                AccountToken.user_id == user.id, AccountToken.purpose == "email_verification",
            ))
            registered = self.db.scalar(select(SecurityEvent.id).where(
                SecurityEvent.user_id == user.id, SecurityEvent.kind == "registration",
            ).limit(1))
            if deadline is None or deadline > now or registered is None:
                continue
            # Only an expired, never-verified registration without retained assets
            # can release its identifiers. Legacy owners cannot qualify.
            self.db.execute(delete(User).where(
                User.id == user.id,
                ~select(Media.id).where(Media.owner_id == user.id).exists(),
                ~select(AccountSession.id).where(AccountSession.user_id == user.id).exists(),
            ))

    def register(self, email: str, username: str, password: str) -> AuthEmail | None:
        email, username = normalize_email(email), normalize_username(username)
        password_hash = hash_password(password)
        now = self.clock()
        self._release_expired_reservations(email, username, now)
        user = User(id=uuid4(), email=email, username=username, password_hash=password_hash,
                    plan_name="free", status="active", created_at=now)
        try:
            with self.db.begin_nested():
                self.db.add(user)
                self.db.flush()
        except IntegrityError as exc:
            constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
            if constraint not in {"uq_users_email", "uq_users_username"}:
                raise
            return None
        self.db.add(SecurityEvent(user_id=user.id, kind="registration", created_at=now))
        return self._issue_token(user, "email_verification", now)

    def resend_verification(self, email: str) -> AuthEmail | None:
        user = self.db.scalar(select(User).where(User.email == normalize_email(email)).with_for_update())
        if user is None or user.status != "active" or user.email_verified_at is not None or user.password_hash is None:
            return None
        return self._issue_token(user, "email_verification", self.clock())

    def _token_account(self, secret: str, purpose: str) -> tuple[User, AccountToken] | None:
        reference = self.db.execute(select(AccountToken.id, AccountToken.user_id).where(
            AccountToken.token_hash == secret_digest(secret), AccountToken.purpose == purpose,
        )).first()
        if reference is None:
            return None
        # Match the account-first locking order used by session lifecycle writes.
        user = self.db.scalar(select(User).where(User.id == reference.user_id).with_for_update()
                              .execution_options(populate_existing=True))
        token = self.db.get(AccountToken, reference.id, populate_existing=True)
        if user is None or token is None or user.status != "active":
            return None
        if token.consumed_at is not None or token.expires_at <= self.clock():
            return None
        return user, token

    def _consume_tokens(self, user: User, purpose: str, now: datetime) -> None:
        self.db.execute(update(AccountToken).where(
            AccountToken.user_id == user.id, AccountToken.purpose == purpose,
            AccountToken.consumed_at.is_(None),
        ).values(consumed_at=now))

    def verify_email(self, secret: str) -> bool:
        result = self._token_account(secret, "email_verification")
        if result is None:
            return False
        user, _ = result
        if user.email_verified_at is not None:
            return False
        now = self.clock()
        user.email_verified_at = now
        self._consume_tokens(user, "email_verification", now)
        return True

    def request_password_reset(self, email: str) -> AuthEmail | None:
        user = self.db.scalar(select(User).where(User.email == normalize_email(email)).with_for_update())
        if user is None or user.status != "active" or user.email_verified_at is None:
            return None
        return self._issue_token(user, "password_reset", self.clock())

    def reset_password(self, secret: str, password: str) -> bool:
        result = self._token_account(secret, "password_reset")
        if result is None:
            return False
        user, _ = result
        if user.email_verified_at is None:
            return False
        user.password_hash = hash_password(password)
        now = self.clock()
        self._consume_tokens(user, "password_reset", now)
        self._consume_tokens(user, "email_change", now)
        SessionService(self.db, clock=self.clock).revoke_all(user.id)
        self.db.add(SecurityEvent(user_id=user.id, kind="password_reset", created_at=now))
        return True
