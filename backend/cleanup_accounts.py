"""Explicit, retryable cleanup for expired account reservations and deletion grace periods.

Run with ``python -m backend.cleanup_accounts`` from a scheduler or manually.
Nothing in normal login or application startup invokes this command.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
import logging

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from backend.db import get_session_factory
from backend.models import AccountSession, AccountToken, Media, SecurityEvent, User
from backend.storage import LocalStorage, get_storage

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CleanupResult:
    pending_removed: int = 0
    pending_failed: int = 0
    unverified_removed: int = 0


def cleanup_expired_accounts(factory, storage: LocalStorage, *, now: datetime | None = None) -> CleanupResult:
    """Delete expired accounts; missing files count as already cleaned on retry.

    Account row locks serialize this command with recovery and verification.
    File deletion precedes metadata deletion. If a file delete or database commit
    fails, the account stays eligible for a later run. A previous successful file
    delete may leave a row pointing at a missing file until that retry succeeds.
    """
    now = now or datetime.now(UTC)
    pending_removed = pending_failed = unverified_removed = 0

    # The filename is a durable journal across process failure. Lock the media
    # row so reconciliation waits for an in-flight delete transaction to end.
    for key, tombstone in storage.pending_deletions():
        with factory() as db, db.begin():
            owner_id = db.scalar(select(Media.owner_id).where(Media.storage_key == key))
            if owner_id is not None:
                db.scalar(select(User).where(User.id == owner_id).with_for_update())
            media = db.scalar(select(Media).where(Media.storage_key == key).with_for_update())
            if media is None:
                storage.purge(tombstone)
            elif storage.exists(tombstone):
                if storage.exists(key):
                    storage.purge(tombstone)
                else:
                    storage.restore(tombstone, key)

    with factory() as db:
        pending_ids = list(db.scalars(select(User.id).where(
            User.status == "pending_deletion", User.deletion_deadline <= now,
        ).order_by(User.id)))
        unverified_ids = list(db.scalars(select(User.id).where(
            User.status == "active", User.email_verified_at.is_(None),
        ).order_by(User.id)))

    for user_id in pending_ids:
        try:
            with factory() as db, db.begin():
                user = db.scalar(select(User).where(User.id == user_id).with_for_update(skip_locked=True))
                if user is None or user.status != "pending_deletion" or user.deletion_deadline is None or user.deletion_deadline > now:
                    continue
                media = db.scalars(select(Media).where(Media.owner_id == user_id).order_by(Media.id)).all()
                for row in media:
                    storage.delete(row.storage_key)
                db.delete(user)
            pending_removed += 1
        except OSError:
            pending_failed += 1
            logger.warning("Expired account media cleanup failed; retry is required")

    for user_id in unverified_ids:
        with factory() as db, db.begin():
            user = db.scalar(select(User).where(User.id == user_id).with_for_update(skip_locked=True))
            if user is None or user.status != "active" or user.email_verified_at is not None:
                continue
            registered = db.scalar(select(SecurityEvent.id).where(
                SecurityEvent.user_id == user_id, SecurityEvent.kind == "registration",
            ).limit(1))
            latest_expiry = db.scalar(select(func.max(AccountToken.expires_at)).where(
                AccountToken.user_id == user_id, AccountToken.purpose == "email_verification",
            ))
            has_media = db.scalar(select(Media.id).where(Media.owner_id == user_id).limit(1))
            has_session = db.scalar(select(AccountSession.id).where(AccountSession.user_id == user_id).limit(1))
            if registered is None or latest_expiry is None or latest_expiry > now or has_media is not None or has_session is not None:
                continue
            db.delete(user)
        unverified_removed += 1

    return CleanupResult(pending_removed, pending_failed, unverified_removed)


def main() -> int:
    try:
        result = cleanup_expired_accounts(get_session_factory(), get_storage())
    except (SQLAlchemyError, OSError, ValueError) as exc:
        logger.error("Account cleanup failed (%s); retry is required", type(exc).__name__)
        return 1
    print(f"Pending accounts removed: {result.pending_removed}; failures: {result.pending_failed}; "
          f"expired unverified registrations removed: {result.unverified_removed}")
    return 1 if result.pending_failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
