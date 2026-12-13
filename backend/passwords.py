"""Argon2id credential operations. Callers must never log their inputs."""

from functools import lru_cache
from secrets import token_urlsafe

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError

_hasher = PasswordHasher(type=Type.ID)


def hash_password(password: str) -> str:
    if len(password) < 12:
        raise ValueError("Password must contain at least 12 characters")
    return _hasher.hash(password)


@lru_cache(maxsize=1)
def _dummy_hash() -> str:
    return _hasher.hash(token_urlsafe(32))


def verify_password(password: str, password_hash: str | None) -> bool:
    """Use the library verifier, including comparable work for missing credentials."""
    candidate = password_hash or _dummy_hash()
    try:
        valid = _hasher.verify(candidate, password)
        return bool(password_hash) and valid
    except InvalidHashError:
        verify_password(password, None)
        return False
    except VerificationError:
        return False
