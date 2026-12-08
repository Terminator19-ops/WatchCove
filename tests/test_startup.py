import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.db import DatabaseUnavailable


def test_startup_preflight_failure_is_clear_and_safe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail() -> None:
        raise DatabaseUnavailable("password=super-secret is not the issue")

    monkeypatch.setattr(main, "check_database_connection", fail)

    with pytest.raises(RuntimeError, match="startup preflight failed") as error:
        with TestClient(main.app):
            pass

    assert "super-secret" not in str(error.value)


def test_startup_succeeds_when_preflight_passes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(main, "check_database_connection", lambda: None)

    # GET /videos now queries PostgreSQL, so provide an empty in-memory session
    # to keep this a pure unit test of the startup gate (no real database).
    class _EmptyResult:
        def all(self) -> list:  # noqa: A003
            return []

    class _FakeSession:
        def scalars(self, stmt):  # noqa: ANN001
            return _EmptyResult()

        def __enter__(self) -> "_FakeSession":
            return self

        def __exit__(self, *args) -> bool:  # noqa: ANN001
            return False

    monkeypatch.setattr(main, "get_session_factory", lambda: _FakeSession)

    with TestClient(main.app) as client:
        assert client.get("/videos").status_code == 200
