"""Canonical account identifiers at the application boundary."""

import re


def normalize_email(value: str) -> str:
    return value.strip().lower()


def normalize_username(value: str) -> str:
    username = value.strip().lower()
    if not re.fullmatch(r"[a-z0-9_-]{3,30}", username, flags=re.ASCII):
        raise ValueError("Username must contain 3–30 letters, numbers, underscores or hyphens")
    return username
