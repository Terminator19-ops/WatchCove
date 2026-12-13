import pytest

from backend.identity import normalize_email, normalize_username
from backend.passwords import hash_password, verify_password


def test_password_hashes_are_salted_argon2id():
    password = "a long test password"
    first = hash_password(password)
    assert first.startswith("$argon2id$")
    assert first != hash_password(password)
    assert verify_password(password, first)
    assert not verify_password("wrong password", first)
    assert not verify_password(password, None)
    assert not verify_password(password, "invalid hash")


@pytest.mark.parametrize("password", ["", "a" * 11])
def test_weak_password_is_rejected(password):
    with pytest.raises(ValueError, match="12 characters"):
        hash_password(password)


def test_password_boundary_preserves_whitespace():
    password = " " + "a" * 11
    assert verify_password(password, hash_password(password))


def test_identity_normalization():
    assert normalize_email(" Person@Example.Org ") == "person@example.org"
    assert normalize_username(" Person_123-X ") == "person_123-x"
    assert normalize_username("a" * 30) == "a" * 30


@pytest.mark.parametrize("username", ["ab", "a" * 31, "a b", "a.b", "a/b", "a\nb", "éab"])
def test_username_validation(username):
    with pytest.raises(ValueError):
        normalize_username(username)
