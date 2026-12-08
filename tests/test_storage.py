import errno
import os
import threading
from pathlib import Path
from uuid import uuid4

import pytest

from backend.config import PROJECT_ROOT
from backend.storage import (
    InvalidStorageKey,
    LocalStorage,
    StorageObjectNotFound,
    media_storage_key,
)


@pytest.fixture
def storage_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    # Python's file sandbox in this environment only permits writes inside the
    # repository. Point the guard's repository constant at a sibling fixture
    # directory so the temporary storage root still exercises the containment
    # logic without weakening the production check in backend.config.
    fake_repo = tmp_path / "repo"
    fake_repo.mkdir()
    monkeypatch.setattr("backend.storage.PROJECT_ROOT", fake_repo)

    root = tmp_path / "media"
    root.mkdir()
    yield root


@pytest.fixture
def storage(storage_root: Path) -> LocalStorage:
    return LocalStorage(storage_root)


def staged_file(storage_root: Path, content: bytes = b"video-bytes") -> Path:
    path = storage_root / "staged.part"
    path.write_bytes(content)
    return path


def media_key() -> str:
    return f"videos/users/{uuid4()}/media/{uuid4().hex}.mp4"


def test_save_moves_file_and_creates_nested_parents(
    storage: LocalStorage, storage_root: Path
) -> None:
    source = staged_file(storage_root)
    key = media_key()

    storage.save(source, key)

    assert not source.exists()
    assert (storage_root / key).is_file()
    assert storage.exists(key)
    with storage.open(key) as file:
        assert file.read() == b"video-bytes"


def test_save_does_not_overwrite_an_existing_object(
    storage: LocalStorage, storage_root: Path
) -> None:
    key = media_key()
    first = staged_file(storage_root, b"first")
    storage.save(first, key)

    second = storage_root / "second.part"
    second.write_bytes(b"second")
    with pytest.raises(FileExistsError):
        storage.save(second, key)

    assert second.exists()
    with storage.open(key) as file:
        assert file.read() == b"first"


def test_concurrent_saves_do_not_overwrite(
    storage: LocalStorage, storage_root: Path
) -> None:
    key = media_key()
    thread_count = 8
    barrier = threading.Barrier(thread_count)
    outcomes: list[tuple[str, int]] = []
    lock = threading.Lock()

    def attempt(index: int) -> None:
        source = storage_root / f"src-{index}.part"
        source.write_bytes(f"content-{index}".encode())
        barrier.wait()
        try:
            storage.save(source, key)
            outcome = "ok"
        except FileExistsError:
            outcome = "exists"
        except Exception as exc:  # pragma: no cover - defensive
            outcome = f"error:{type(exc).__name__}"
        with lock:
            outcomes.append((outcome, index))

    threads = [
        threading.Thread(target=attempt, args=(index,))
        for index in range(thread_count)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    ok = [index for outcome, index in outcomes if outcome == "ok"]
    exists = [index for outcome, index in outcomes if outcome == "exists"]
    assert len(ok) == 1, outcomes
    assert len(exists) == thread_count - 1, outcomes

    with storage.open(key) as file:
        assert file.read() == f"content-{ok[0]}".encode()


def test_save_copies_cross_volume_staged_file(
    storage: LocalStorage,
    storage_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    staged = staged_file(storage_root, b"cross-volume-bytes")
    real_link = os.link

    def fake_link(src: str | Path, dst: str | Path) -> None:
        if Path(src) == staged:
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        real_link(src, dst)

    monkeypatch.setattr("backend.storage.os.link", fake_link)

    key = media_key()
    storage.save(staged, key)

    assert not staged.exists()
    with storage.open(key) as file:
        assert file.read() == b"cross-volume-bytes"


def test_save_propagates_permission_error_without_copy(
    storage: LocalStorage,
    storage_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    staged = staged_file(storage_root, b"permission-denied-bytes")

    def fake_link(src: str | Path, dst: str | Path) -> None:
        raise OSError(errno.EPERM, "Operation not permitted")

    monkeypatch.setattr("backend.storage.os.link", fake_link)

    key = media_key()
    with pytest.raises(OSError, match="Operation not permitted"):
        storage.save(staged, key)

    assert staged.exists()
    assert not (storage_root / key).exists()


@pytest.mark.parametrize(
    "key",
    [
        "/absolute.mp4",
        "C:/absolute.mp4",
        "videos\\..\\outside.mp4",
        "../outside.mp4",
        "videos/../../outside.mp4",
        "videos/./clip.mp4",
        "videos//clip.mp4",
        "videos/",
        "",
    ],
)
def test_rejects_unsafe_keys(storage: LocalStorage, key: str) -> None:
    with pytest.raises(InvalidStorageKey):
        storage.exists(key)


def test_rejects_relative_storage_root() -> None:
    with pytest.raises(ValueError, match="absolute"):
        LocalStorage(Path("media"))


def test_rejects_repository_storage_root() -> None:
    with pytest.raises(ValueError, match="outside the source repository"):
        LocalStorage(PROJECT_ROOT / "media")


def test_delete_is_idempotent(
    storage: LocalStorage, storage_root: Path
) -> None:
    key = media_key()
    storage.save(staged_file(storage_root), key)

    assert storage.delete(key) is True
    assert storage.exists(key) is False
    assert storage.delete(key) is False


def test_missing_object_raises_clear_error(storage: LocalStorage) -> None:
    key = media_key()

    assert storage.exists(key) is False
    with pytest.raises(StorageObjectNotFound, match="storage object not found"):
        storage.open(key)


def test_save_requires_a_real_staged_file(storage: LocalStorage) -> None:
    with pytest.raises(FileNotFoundError, match="staged file"):
        storage.save(Path.home() / "does-not-exist.part", media_key())


def test_media_storage_key_is_relative_and_hex() -> None:
    owner = uuid4()
    media = uuid4()
    key = media_storage_key(owner, media, ".mp4")

    assert key == f"videos/users/{owner.hex}/media/{media.hex}.mp4"
    assert not Path(key).is_absolute()
    assert "\\" not in key
    assert ".." not in key.split("/")


def test_media_storage_key_normalizes_extension() -> None:
    owner = uuid4()
    media = uuid4()

    assert media_storage_key(owner, media, "mp4").endswith(".mp4")
    assert media_storage_key(owner, media, ".MP4").endswith(".mp4")


@pytest.mark.parametrize(
    "extension",
    ["", ".", "/", "\\", "a/b", "a\\b", ".mp4/", "\x00"],
)
def test_media_storage_key_rejects_unsafe_extension(extension: str) -> None:
    with pytest.raises(InvalidStorageKey):
        media_storage_key(uuid4(), uuid4(), extension)


def test_symlinked_directory_cannot_escape_root(
    storage: LocalStorage, storage_root: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "marker.txt").write_text("outside")

    link = storage_root / "videos"
    try:
        os.symlink(outside, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not supported in this environment")

    key = "videos/users/00000000-0000-0000-0000-000000000000/media/x.mp4"
    try:
        with pytest.raises(InvalidStorageKey):
            storage.exists(key)
    finally:
        if link.is_symlink():
            link.unlink()
