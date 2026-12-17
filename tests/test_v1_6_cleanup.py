"""V1.6 quota preflight and explicit lifecycle cleanup."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from backend import main
from backend.auth_sessions import secret_digest
from backend.models import AccountToken, Media, Plan, SecurityEvent, User
from backend.storage import LocalStorage
from tests.test_auth_flows import flow_env
from tests.test_private_media import _account


def test_cleanup_reconciles_interrupted_media_deletion(schema_engine, tmp_path, monkeypatch):
    from backend.cleanup_accounts import cleanup_expired_accounts
    from sqlalchemy.orm import sessionmaker
    fake_repo = tmp_path / "repo"
    fake_repo.mkdir()
    monkeypatch.setattr("backend.storage.PROJECT_ROOT", fake_repo)
    storage = LocalStorage(tmp_path / "storage")
    factory = sessionmaker(schema_engine, expire_on_commit=False)
    user_id, media_id = uuid4(), uuid4()
    key = f"videos/users/{user_id.hex}/media/{media_id.hex}.mp4"
    with factory.begin() as db:
        db.add(User(id=user_id, email="repair@example.org", username="repair"))
        db.add(Media(id=media_id, owner_id=user_id, original_filename="a.mp4",
                     content_type="video/mp4", size_bytes=3, storage_key=key, sha256="f" * 64))
    source = tmp_path / "source"
    source.write_bytes(b"abc")
    storage.save(source, key)
    tombstone = storage.quarantine(key)
    cleanup_expired_accounts(factory, storage)
    assert storage.exists(key)
    assert not storage.exists(tombstone)
    tombstone = storage.quarantine(key)
    with factory.begin() as db:
        db.delete(db.get(Media, media_id))
    cleanup_expired_accounts(factory, storage)
    assert not storage.exists(tombstone)


def test_quota_preflight_and_concurrent_uploads(flow_env, tmp_path, monkeypatch):
    fake_repo = tmp_path / "repo"
    fake_repo.mkdir()
    monkeypatch.setattr("backend.storage.PROJECT_ROOT", fake_repo)
    storage = LocalStorage(tmp_path / "storage")
    monkeypatch.setattr(main, "get_storage", lambda: storage)
    monkeypatch.setattr(main, "get_session_factory", lambda: flow_env.factory)
    staging = tmp_path / "staging"
    staging.mkdir()
    monkeypatch.setattr(main, "STAGING_DIR", staging)
    monkeypatch.setattr(main, "validate_video", lambda *args: True)
    headers = _account(flow_env, "a@example.org", "user_a")
    with flow_env.factory.begin() as db:
        db.get(Plan, "free").quota_bytes = 100

    preflight = flow_env.client.get("/videos/quota/preflight", params={"size_bytes": 60})
    assert preflight.status_code == 200
    assert preflight.json() == {"fits": True, "used_bytes": 0, "quota_bytes": 100,
                                "remaining_bytes": 100, "reason": None}
    assert flow_env.client.get("/videos/quota/preflight", params={"size_bytes": 101}).json()["fits"] is False
    assert flow_env.client.get("/videos/quota/preflight", params={"size_bytes": 0}).status_code == 422

    cookie = flow_env.client.cookies.get(flow_env.settings.auth_cookie_name)

    def upload(index):
        client = TestClient(main.app)
        client.cookies.set(flow_env.settings.auth_cookie_name, cookie)
        return client.post("/upload", files={"file": (f"{index}.mp4", bytes([index]) * 60, "video/mp4")}, headers=headers).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(upload, (1, 2)))
    assert sorted(results) == [201, 413]
    after = flow_env.client.get("/videos/quota/preflight", params={"size_bytes": 60}).json()
    assert after == {"fits": False, "used_bytes": 60, "quota_bytes": 100,
                     "remaining_bytes": 40, "reason": "Storage quota exceeded"}
    media_id = flow_env.client.get("/videos").json()[0]["video_id"]
    assert flow_env.client.delete(f"/videos/{media_id}", headers=headers).status_code == 204
    assert flow_env.client.get("/videos/quota").json()["used_bytes"] == 0


def test_storage_failure_releases_quota_slot(flow_env, tmp_path, monkeypatch):
    fake_repo = tmp_path / "repo"
    fake_repo.mkdir()
    monkeypatch.setattr("backend.storage.PROJECT_ROOT", fake_repo)
    storage = LocalStorage(tmp_path / "storage")
    monkeypatch.setattr(main, "get_storage", lambda: storage)
    monkeypatch.setattr(main, "get_session_factory", lambda: flow_env.factory)
    staging = tmp_path / "staging"
    staging.mkdir()
    monkeypatch.setattr(main, "STAGING_DIR", staging)
    monkeypatch.setattr(main, "validate_video", lambda *args: True)
    headers = _account(flow_env, "a@example.org", "user_a")
    with flow_env.factory.begin() as db:
        db.get(Plan, "free").quota_bytes = 60
    original_save = storage.save

    def failed_save(source, key):
        raise OSError("simulated storage failure")

    monkeypatch.setattr(storage, "save", failed_save)
    file = {"file": ("a.mp4", b"a" * 60, "video/mp4")}
    assert flow_env.client.post("/upload", files=file, headers=headers).status_code == 503
    assert flow_env.client.get("/videos/quota").json()["used_bytes"] == 0
    monkeypatch.setattr(storage, "save", original_save)
    assert flow_env.client.post("/upload", files=file, headers=headers).status_code == 201


def test_pending_deletion_media_counts_toward_quota(schema_engine, tmp_path, monkeypatch):
    from backend.cleanup_accounts import cleanup_expired_accounts
    from sqlalchemy.orm import sessionmaker

    fake_repo = tmp_path / "repo"
    fake_repo.mkdir()
    monkeypatch.setattr("backend.storage.PROJECT_ROOT", fake_repo)
    storage = LocalStorage(tmp_path / "storage")
    factory = sessionmaker(schema_engine, expire_on_commit=False)
    now = datetime.now(UTC)
    user_id, media_id = uuid4(), uuid4()
    key = f"videos/users/{user_id.hex}/media/{media_id.hex}.mp4"
    with factory.begin() as db:
        db.add(User(id=user_id, email="pending@example.org", username="pending",
                    status="pending_deletion", deletion_requested_at=now,
                    deletion_deadline=now + timedelta(days=30)))
        db.add(Media(id=media_id, owner_id=user_id, original_filename="a.mp4", title="a.mp4",
                     content_type="video/mp4", size_bytes=42, storage_key=key, sha256="a" * 64))
    assert cleanup_expired_accounts(factory, storage, now=now).pending_removed == 0
    with factory() as db:
        assert db.scalar(select(func.sum(Media.size_bytes)).where(Media.owner_id == user_id)) == 42
        assert db.get(User, user_id).status == "pending_deletion"


def test_cleanup_retries_failed_media_and_is_idempotent(schema_engine, tmp_path, monkeypatch):
    from backend.cleanup_accounts import cleanup_expired_accounts
    from sqlalchemy.orm import sessionmaker

    fake_repo = tmp_path / "repo"
    fake_repo.mkdir()
    monkeypatch.setattr("backend.storage.PROJECT_ROOT", fake_repo)
    storage = LocalStorage(tmp_path / "storage")
    factory = sessionmaker(schema_engine, expire_on_commit=False)
    now = datetime.now(UTC)
    user_id = uuid4()
    keys = []
    with factory.begin() as db:
        db.add(User(id=user_id, email="delete@example.org", username="delete_me",
                    status="pending_deletion", deletion_requested_at=now - timedelta(days=31),
                    deletion_deadline=now - timedelta(days=1)))
        for index in range(2):
            media_id = uuid4()
            key = f"videos/users/{user_id.hex}/media/{media_id.hex}.mp4"
            keys.append(key)
            db.add(Media(id=media_id, owner_id=user_id, original_filename=f"{index}.mp4",
                         title=f"{index}.mp4", content_type="video/mp4", size_bytes=3,
                         storage_key=key, sha256=f"{index:064x}"))
            path = storage._resolve(key)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"abc")

    original_delete = storage.delete
    failed = False

    def fail_once(key):
        nonlocal failed
        if key == keys[1] and not failed:
            failed = True
            raise OSError("simulated file failure")
        return original_delete(key)

    monkeypatch.setattr(storage, "delete", fail_once)
    first = cleanup_expired_accounts(factory, storage, now=now)
    assert first.pending_failed == 1
    with factory() as db:
        assert db.get(User, user_id) is not None
        assert db.scalar(select(func.count()).select_from(Media)) == 2
    assert cleanup_expired_accounts(factory, storage, now=now).pending_removed == 1
    assert cleanup_expired_accounts(factory, storage, now=now).pending_removed == 0
    with factory() as db:
        assert db.get(User, user_id) is None
        assert db.scalar(select(func.count()).select_from(Media)) == 0
    assert all(not storage.exists(key) for key in keys)


def test_cleanup_releases_only_expired_unverified_registration(schema_engine, tmp_path, monkeypatch):
    from backend.cleanup_accounts import cleanup_expired_accounts
    from sqlalchemy.orm import sessionmaker

    fake_repo = tmp_path / "repo"
    fake_repo.mkdir()
    monkeypatch.setattr("backend.storage.PROJECT_ROOT", fake_repo)
    storage = LocalStorage(tmp_path / "storage")
    factory = sessionmaker(schema_engine, expire_on_commit=False)
    now = datetime.now(UTC)
    expired_id, live_id = uuid4(), uuid4()
    with factory.begin() as db:
        for user_id, name, expires in ((expired_id, "expired", now - timedelta(minutes=1)),
                                       (live_id, "live", now + timedelta(hours=1))):
            db.add(User(id=user_id, email=f"{name}@example.org", username=name))
            db.flush()
            db.add(SecurityEvent(user_id=user_id, kind="registration", created_at=now - timedelta(days=1)))
            db.add(AccountToken(user_id=user_id, purpose="email_verification",
                                token_hash=secret_digest(name), created_at=expires - timedelta(hours=24),
                                expires_at=expires))
    result = cleanup_expired_accounts(factory, storage, now=now)
    assert result.unverified_removed == 1
    with factory() as db:
        assert db.get(User, expired_id) is None
        assert db.get(User, live_id) is not None
    assert cleanup_expired_accounts(factory, storage, now=now).unverified_removed == 0
