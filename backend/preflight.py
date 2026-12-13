"""Explicit database preflight check.

Run with ``python -m backend.preflight``. The same check is wired into the
FastAPI lifespan.
"""

import sys

from pydantic import ValidationError

from backend.db import DatabaseUnavailable, check_database_connection


def main() -> int:
    try:
        check_database_connection()
    except DatabaseUnavailable as exc:
        print(f"Database preflight failed: {exc}", file=sys.stderr)
        return 1
    except ValidationError:
        print(
            "Database preflight failed: invalid database configuration. "
            "Check DATABASE_URL and MEDIA_STORAGE_ROOT.",
            file=sys.stderr,
        )
        return 1

    print("Database connection OK.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
