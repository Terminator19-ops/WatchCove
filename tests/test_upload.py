"""Upload-endpoint integration with PostgreSQL and local storage.

These tests exercise the T4 upload workflow end to end. Database-backed tests
use the shared ``schema_engine`` fixture (a fresh schema per test) and skip
unless PostgreSQL is reachable. Failure-path tests that never touch the
database run against the ordinary unit-test suite.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from backend import main
from backend.models import Media
from backend.seed import DEV_USER_ID, seed_dev_user
from backend.storage import LocalStorage


def _ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


@pytest.fixture(scope="session")
def sample_video(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A tiny, decodable H.264 MP4 used as valid upload input."""
    if not _ffmpeg_available():
        pytest.skip("ffmpeg/ffprobe not available")

    path = tmp_path_factory.mktemp("video") / "sample.mp4"
    result = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=64x64:rate=10",
            "-t",
            "0.2",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if result.returncode != 0 or not path.is_file():
        pytest.skip(f"could not generate sample video: {result.stderr[-300:]}")
    return path


@pytest.fixture
def staging_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, legacy_media_auth) -> SimpleNamespace:
    """Isolated staging directory; no database required."""
    staging_dir = tmp_path / "staging"
    staging_dir.mkdir()
    monkeypatch.setattr(main, "STAGING_DIR", staging_dir)
    return SimpleNamespace(client=TestClient(main.app), staging_dir=staging_dir)


@pytest.fixture
def upload_env(
    tmp_path: Path, schema_engine, monkeypatch: pytest.MonkeyPatch, legacy_media_auth
) -> SimpleNamespace:
    """Isolated storage root, staging dir, and DB session for upload tests."""
    # Mirror test_storage.py: the Python file sandbox only permits writes inside
    # the repository, so point the storage guard's repository constant at a
    # sibling fixture directory to keep the containment logic exercised.
    fake_repo = tmp_path / "repo"
    fake_repo.mkdir()
    monkeypatch.setattr("backend.storage.PROJECT_ROOT", fake_repo)

    storage_root = tmp_path / "media"
    storage_root.mkdir()
    storage = LocalStorage(storage_root)

    staging_dir = tmp_path / "staging"
    staging_dir.mkdir()

    factory = sessionmaker(bind=schema_engine, expire_on_commit=False)
    with factory() as session:
        user = seed_dev_user(session)
        from datetime import UTC, datetime
        user.email_verified_at = datetime.now(UTC)
        session.commit()

    monkeypatch.setattr(main, "get_storage", lambda: storage)
    monkeypatch.setattr(main, "STAGING_DIR", staging_dir)
    monkeypatch.setattr(main, "get_session_factory", lambda: factory)

    return SimpleNamespace(
        client=TestClient(main.app),
        storage=storage,
        storage_root=storage_root,
        factory=factory,
        schema_engine=schema_engine,
        staging_dir=staging_dir,
    )


def _files_under(root: Path) -> list[Path]:
    return [p for p in root.rglob("*") if p.is_file()]


def test_upload_success_writes_storage_and_inserts_metadata(
    upload_env: SimpleNamespace, sample_video: Path
) -> None:
    data = sample_video.read_bytes()

    response = upload_env.client.post(
        "/upload", files={"file": ("sample.mp4", data, "application/octet-stream")}
    )
    assert response.status_code == 201, response.text

    body = response.json()
    assert re.fullmatch(r"[0-9a-f]{32}", body["video_id"])
    assert body["original_filename"] == "sample.mp4"

    expected_key = f"videos/users/{DEV_USER_ID.hex}/media/{body['video_id']}.mp4"
    stored = upload_env.storage_root / expected_key
    assert stored.is_file()
    assert stored.read_bytes() == data

    with upload_env.factory() as session:
        media = session.get(Media, uuid.UUID(body["video_id"]))
        assert media is not None
        assert media.owner_id == DEV_USER_ID
        assert media.storage_key == expected_key
        assert media.original_filename == "sample.mp4"
        assert media.content_type == "video/mp4"
        assert media.size_bytes == len(data)
        assert media.sha256 == hashlib.sha256(data).hexdigest()
        assert media.status == "ready"


def test_duplicate_upload_returns_409_and_leaves_no_orphan(
    upload_env: SimpleNamespace, sample_video: Path
) -> None:
    data = sample_video.read_bytes()
    files = {"file": ("sample.mp4", data, "video/mp4")}

    first = upload_env.client.post("/upload", files=files)
    assert first.status_code == 201, first.text

    second = upload_env.client.post("/upload", files=files)
    assert second.status_code == 409, second.text

    surviving_files = _files_under(upload_env.storage_root)
    assert len(surviving_files) == 1
    with upload_env.factory() as session:
        assert session.scalar(select(func.count()).select_from(Media)) == 1
        media = session.scalar(select(Media))
        assert media is not None
        assert upload_env.storage_root / media.storage_key == surviving_files[0]


def test_concurrent_duplicate_uploads_leave_no_orphans(
    upload_env: SimpleNamespace, sample_video: Path
) -> None:
    data = sample_video.read_bytes()
    thread_count = 4
    barrier = threading.Barrier(thread_count)
    statuses: list[int] = []
    lock = threading.Lock()

    def attempt() -> None:
        # Each thread uses its own client; the endpoint's module-level
        # storage/staging/session dependencies are already patched.
        client = TestClient(main.app)
        barrier.wait()
        response = client.post(
            "/upload", files={"file": ("sample.mp4", data, "video/mp4")}
        )
        with lock:
            statuses.append(response.status_code)

    with ThreadPoolExecutor(max_workers=thread_count) as pool:
        futures = [pool.submit(attempt) for _ in range(thread_count)]
        for future in futures:
            future.result()

    assert sorted(statuses).count(201) == 1, statuses
    assert sorted(statuses).count(409) == thread_count - 1, statuses

    assert len(_files_under(upload_env.storage_root)) == 1
    with upload_env.factory() as session:
        assert session.scalar(select(func.count()).select_from(Media)) == 1


def test_db_insert_failure_cleans_up_stored_file(
    upload_env: SimpleNamespace, sample_video: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = sample_video.read_bytes()

    class FailingSession:
        def __init__(self):
            self.calls = 0

        def scalar(self, stmt):
            self.calls += 1
            return SimpleNamespace(status="active", email_verified_at=True, plan_name="free") if self.calls == 1 else 0

        def get(self, model, pk):  # noqa: ANN001
            return None if model is Media else SimpleNamespace(quota_bytes=10**12)

        def add(self, obj):  # noqa: ANN001
            pass

        def commit(self):
            raise SQLAlchemyError("simulated insert failure")

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):  # noqa: ANN001
            return False

    def new_session():
        return FailingSession()

    def fake_factory():
        return new_session

    monkeypatch.setattr(main, "get_session_factory", fake_factory)

    response = upload_env.client.post(
        "/upload", files={"file": ("sample.mp4", data, "video/mp4")}
    )
    assert response.status_code == 500, response.text

    assert _files_under(upload_env.storage_root) == []


def test_non_duplicate_integrity_error_returns_500(
    upload_env: SimpleNamespace, sample_video: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = sample_video.read_bytes()

    class FailingSession:
        def __init__(self):
            self.calls = 0

        def scalar(self, stmt):
            self.calls += 1
            return SimpleNamespace(status="active", email_verified_at=True, plan_name="free") if self.calls == 1 else 0

        def get(self, model, pk):  # noqa: ANN001
            return None if model is Media else SimpleNamespace(quota_bytes=10**12)

        def add(self, obj):  # noqa: ANN001
            pass

        def commit(self):
            raise IntegrityError(
                'insert or update on table "media" violates foreign key '
                'constraint "fk_media_owner_id_users"',
                None,
                None,
            )

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):  # noqa: ANN001
            return False

    def new_session():
        return FailingSession()

    def fake_factory():
        return new_session

    monkeypatch.setattr(main, "get_session_factory", fake_factory)

    response = upload_env.client.post(
        "/upload", files={"file": ("sample.mp4", data, "video/mp4")}
    )
    assert response.status_code == 500, response.text

    assert _files_under(upload_env.storage_root) == []


def test_validation_failure_cleans_up_staged_file(
    staging_env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_validation(*args, **kwargs):  # noqa: ANN001, ANN002
        raise HTTPException(415, "Unsupported file extension")

    monkeypatch.setattr(main, "validate_video", fail_validation)

    response = staging_env.client.post(
        "/upload", files={"file": ("bad.mp4", b"x" * 64, "video/mp4")}
    )
    assert response.status_code == 415

    assert list(staging_env.staging_dir.iterdir()) == []


def test_oversized_upload_rejected(
    staging_env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(main, "MAX_FILE_SIZE", 10)

    response = staging_env.client.post(
        "/upload", files={"file": ("big.mp4", b"x" * 100, "video/mp4")}
    )
    assert response.status_code == 413

    assert list(staging_env.staging_dir.iterdir()) == []


def test_empty_upload_rejected(staging_env: SimpleNamespace) -> None:
    response = staging_env.client.post(
        "/upload", files={"file": ("empty.mp4", b"", "video/mp4")}
    )
    assert response.status_code == 400


def test_unsupported_extension_rejected(staging_env: SimpleNamespace) -> None:
    response = staging_env.client.post(
        "/upload", files={"file": ("evil.txt", b"x", "text/plain")}
    )
    assert response.status_code == 415


def test_invalid_media_rejected(staging_env: SimpleNamespace) -> None:
    if not _ffmpeg_available():
        pytest.skip("ffmpeg/ffprobe not available")

    response = staging_env.client.post(
        "/upload",
        files={"file": ("fake.mp4", b"not a real video" * 100, "video/mp4")},
    )
    assert response.status_code == 422
