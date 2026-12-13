"""Create the single stable development user."""

import sys
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from backend.db import get_session_factory
from backend.models import User

DEV_USERNAME = "dev"
DEV_USER_ID: UUID = uuid5(NAMESPACE_URL, "https://watchcove.local/users/dev")


def seed_dev_user(session: Session) -> User:
    """Return the dev user, creating it once.

    The ID is derived deterministically so storage keys and tests remain stable
    across runs. A conflicting ``dev`` username with another ID is an error: the
    seed will not silently create a second development identity.
    """
    user = session.get(User, DEV_USER_ID)
    if user is not None:
        if user.username != DEV_USERNAME:
            raise RuntimeError(
                "The deterministic dev user ID belongs to a different username."
            )
        return user

    existing = session.scalar(
        select(User).where(User.username == DEV_USERNAME)
    )
    if existing is not None:
        raise RuntimeError(
            "A 'dev' user already exists with a different ID; refusing to "
            "create a second development user."
        )

    user = User(id=DEV_USER_ID, username=DEV_USERNAME, email="dev@watchcove.invalid")
    session.add(user)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        user = session.get(User, DEV_USER_ID)
        if user is None or user.username != DEV_USERNAME:
            raise RuntimeError(
                "Could not create the development user because of a conflicting "
                "row."
            ) from None
    return user


def main() -> int:
    try:
        with get_session_factory()() as session:
            user = seed_dev_user(session)
    except (RuntimeError, SQLAlchemyError, ValidationError):
        print(
            "Development-user seed failed. Check DATABASE_URL, run "
            "`alembic upgrade head` first, and verify there is no conflicting "
            "dev user.",
            file=sys.stderr,
        )
        return 1

    print(f"Development user ready: {user.id.hex} ({user.username})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
