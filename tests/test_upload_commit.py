"""A lost commit acknowledgement must not destroy committed media."""

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from backend import main
from backend.models import Media
from tests.test_upload import upload_env, sample_video


def test_lost_delete_ack_does_not_restore_untracked_file(upload_env, sample_video, monkeypatch):
    from sqlalchemy import event

    uploaded = upload_env.client.post("/upload", files={"file": ("sample.mp4", sample_video.read_bytes(), "video/mp4")})
    assert uploaded.status_code == 201
    media_id = uploaded.json()["video_id"]
    factory = upload_env.factory

    def session_factory():
        session = factory()

        def lost_ack(db):
            raise SQLAlchemyError("simulated lost delete acknowledgement")

        event.listen(session, "after_commit", lost_ack)
        return session

    monkeypatch.setattr(main, "get_session_factory", lambda: session_factory)
    assert upload_env.client.delete(f"/videos/{media_id}").status_code == 503
    with factory() as db:
        assert db.scalar(select(Media)) is None
    assert not any(path.is_file() for path in upload_env.storage_root.rglob("*"))


def test_lost_commit_acknowledgement_preserves_playable_media(upload_env, sample_video, monkeypatch):
    factory = upload_env.factory

    def session_factory():
        session = factory()
        commit = session.commit

        def lost_ack():
            commit()
            raise SQLAlchemyError("simulated lost commit acknowledgement")

        session.commit = lost_ack
        return session

    monkeypatch.setattr(main, "get_session_factory", lambda: session_factory)
    response = upload_env.client.post("/upload", files={"file": ("sample.mp4", sample_video.read_bytes(), "video/mp4")})
    assert response.status_code == 500
    with factory() as db:
        row = db.scalar(select(Media))
        assert row is not None
        media_id = row.id.hex
    assert upload_env.client.get(f"/videos/{media_id}/stream").status_code == 200


def test_failed_commit_rolls_back_and_removes_file(upload_env, sample_video, monkeypatch):
    factory = upload_env.factory

    def session_factory():
        session = factory()

        def failed_commit():
            session.flush()
            raise SQLAlchemyError("simulated commit failure before commit")

        session.commit = failed_commit
        return session

    monkeypatch.setattr(main, "get_session_factory", lambda: session_factory)
    response = upload_env.client.post("/upload", files={"file": ("sample.mp4", sample_video.read_bytes(), "video/mp4")})
    assert response.status_code == 500
    with factory() as db:
        assert db.scalar(select(Media)) is None
    assert not any(path.is_file() for path in upload_env.storage_root.rglob("*"))


def test_unknown_commit_outcome_preserves_file_for_reconciliation(upload_env, sample_video, monkeypatch):
    factory = upload_env.factory
    calls = 0

    def session_factory():
        nonlocal calls
        calls += 1
        if calls > 1:
            raise SQLAlchemyError("database unavailable during reconciliation")
        session = factory()
        commit = session.commit

        def lost_ack():
            commit()
            raise SQLAlchemyError("simulated lost commit acknowledgement")

        session.commit = lost_ack
        return session

    monkeypatch.setattr(main, "get_session_factory", lambda: session_factory)
    response = upload_env.client.post("/upload", files={"file": ("sample.mp4", sample_video.read_bytes(), "video/mp4")})
    assert response.status_code == 500
    with factory() as db:
        row = db.scalar(select(Media))
        assert row is not None
        assert upload_env.storage.exists(row.storage_key)
