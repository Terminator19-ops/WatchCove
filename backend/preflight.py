"""Explicit database preflight check.

Run with ``python -m backend.preflight``. The same check is wired into the
FastAPI lifespan; the upload/list/stream routes still read JSON until T4/T5.
"""

import sys

from backend.db import DatabaseUnavailable, check_database_connection
from pydantic import ValidationError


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
