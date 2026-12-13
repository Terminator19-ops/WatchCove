"""PostgreSQL login throttling. Callers commit both successful and failed attempts."""

import hashlib
import hmac
import ipaddress
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.config import Settings
from backend.identity import normalize_email
from backend.models import AuthThrottle, SecurityEvent, User
from backend.passwords import verify_password

THROTTLE_WINDOW = timedelta(minutes=30)


def throttle_key(email: str, client_ip: str, key: bytes) -> bytes:
    """Use a deployment key to prevent dictionary recovery of account/IP pairs."""
    if len(key) < 32:
        raise ValueError("Throttle key must contain at least 32 bytes")
    address = ipaddress.ip_address(client_ip)
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    message = normalize_email(email).encode("utf-8") + b"\0" + str(address).encode("ascii")
    return hmac.new(key, message, hashlib.sha256).digest()


class LoginThrottle:
    def __init__(self, db: Session, key: bytes, *, clock: Callable[[], datetime] | None = None):
        self.db = db
        self.key = key
        self.clock = clock or (lambda: datetime.now(UTC))

    def _locked_state(self, email: str, client_ip: str, now: datetime) -> AuthThrottle:
        pair = throttle_key(email, client_ip, self.key)
        self.db.execute(
            insert(AuthThrottle).values(pair_hash=pair, failed_attempts=0, last_failure_at=now)
            .on_conflict_do_nothing(index_elements=[AuthThrottle.pair_hash])
        )
        row = self.db.scalar(
            select(AuthThrottle).where(AuthThrottle.pair_hash == pair).with_for_update()
            .execution_options(populate_existing=True)
        )
        if now >= row.last_failure_at + THROTTLE_WINDOW:
            row.failed_attempts = 0
            row.blocked_until = None
        return row

    def allowed(self, email: str, client_ip: str) -> bool:
        """Hold the row lock through password verification and outcome recording."""
        now = self.clock()
        row = self._locked_state(email, client_ip, now)
        return row.blocked_until is None or row.blocked_until <= now

    def failed(self, email: str, client_ip: str, *, user_id: UUID | None = None) -> None:
        now = self.clock()
        row = self._locked_state(email, client_ip, now)
        if row.blocked_until is not None and row.blocked_until > now:
            return
        row.failed_attempts = min(row.failed_attempts + 1, 11)
        row.last_failure_at = now
        if row.failed_attempts >= 5:
            delay = min(30 * 2 ** (row.failed_attempts - 5), 1800)
            row.blocked_until = now + timedelta(seconds=delay)
        self.db.add(SecurityEvent(user_id=user_id, kind="login_failure", created_at=now))

    def succeeded(self, email: str, client_ip: str, *, user_id: UUID) -> None:
        now = self.clock()
        row = self._locked_state(email, client_ip, now)
        row.failed_attempts = 0
        row.blocked_until = None
        self.db.add(SecurityEvent(user_id=user_id, kind="login_success", created_at=now))


def authenticate_password(
    db: Session, email: str, password: str, client_ip: str, settings: Settings,
) -> User | None:
    """Credential primitive for V1.3. The caller must commit before returning an error.

    Supply the trusted connection IP, never an unvalidated forwarding header.
    A successful result can be passed to SessionService.issue in this transaction.
    """
    if settings.auth_throttle_key is None or len(settings.auth_throttle_key.get_secret_value().encode()) < 32:
        raise RuntimeError("AUTH_THROTTLE_KEY must contain at least 32 bytes")
    throttle = LoginThrottle(db, settings.auth_throttle_key.get_secret_value().encode())
    if not throttle.allowed(email, client_ip):
        return None
    user = db.scalar(
        select(User).where(User.email == normalize_email(email)).with_for_update()
        .execution_options(populate_existing=True)
    )
    verified = verify_password(password, user.password_hash if user else None)
    if verified and user is not None and user.status == "active" and user.email_verified_at is not None:
        throttle.succeeded(email, client_ip, user_id=user.id)
        return user
    throttle.failed(email, client_ip, user_id=user.id if user else None)
    return None
