"""Small local-filesystem storage boundary for video objects.

Storage keys are relative, POSIX-style strings. The configured root and all
physical path handling stay inside this module; database rows and API responses
only ever see keys.
"""

from __future__ import annotations

import errno
import os
import re
import shutil
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import BinaryIO
from uuid import UUID, uuid4

from backend.config import PROJECT_ROOT, get_settings

# ``os.link`` failures that safely fall back to a copy. Everything else
# (permission errors, I/O errors) must propagate rather than be masked.
_LINK_FALLBACK_ERRNOS = (
    errno.EXDEV,       # cross-device link
    errno.ENOTSUP,     # hard links not supported
    errno.EOPNOTSUPP,  # operation not supported (Windows)
)


class InvalidStorageKey(ValueError):
    """Raised when a key is absolute, traversing, or otherwise unsafe."""


class StorageObjectNotFound(FileNotFoundError):
    """Raised when a storage key has no readable object."""


def media_storage_key(owner_id: UUID, media_id: UUID, extension: str) -> str:
    """Build the canonical relative storage key for one media object.

    Keys use UUID hex (no dashes) for both the owner and the media id, so they
    are path-safe and keep the existing 32-character API shape for ``video_id``.
    ``extension`` is the lowercased file suffix including the dot (``.mp4``).
    """
    suffix = extension.lower()
    if not suffix.startswith("."):
        suffix = f".{suffix}"
    if suffix in {"", "."} or "/" in suffix or "\\" in suffix or "\x00" in suffix:
        raise InvalidStorageKey("extension must be a safe file suffix")
    return f"videos/users/{owner_id.hex}/media/{media_id.hex}{suffix}"


class LocalStorage:
    """Store objects under one configured local root."""

    def __init__(self, root: Path | str | None = None) -> None:
        candidate = Path(root or get_settings().media_storage_root).expanduser()
        if not candidate.is_absolute():
            raise ValueError("storage root must be an absolute path")

        resolved = candidate.resolve()
        if resolved == PROJECT_ROOT or PROJECT_ROOT in resolved.parents:
            raise ValueError("storage root must point outside the source repository")
        self._root = resolved

    def _resolve(self, key: str) -> Path:
        """Map a safe relative key to a path under the configured root.

        Resolution is deterministic under concurrent writers: only the deepest
        already-existing ancestor is resolved on the filesystem (to catch an
        existing symlink that escapes the root), and the not-yet-created suffix
        is appended lexically. Resolving a half-created tree with ``resolve``
        races with concurrent ``mkdir`` and can transiently report the path as
        outside the root.
        """
        self._validate_key(key)

        candidate = self._root / key
        ancestor = candidate
        while ancestor != self._root and not ancestor.exists():
            ancestor = ancestor.parent

        resolved = ancestor.resolve(strict=False) / candidate.relative_to(ancestor)
        if resolved == self._root or self._root not in resolved.parents:
            raise InvalidStorageKey("storage key escapes the configured root")
        return resolved

    @staticmethod
    def _validate_key(key: str) -> None:
        if not isinstance(key, str) or not key:
            raise InvalidStorageKey("storage key must be a non-empty string")
        if "\x00" in key:
            raise InvalidStorageKey("storage key contains a null byte")
        if "\\" in key:
            raise InvalidStorageKey("storage key must use forward slashes")
        if ":" in key:
            raise InvalidStorageKey("storage key must not contain a drive or stream")

        pure = PurePosixPath(key)
        if pure.is_absolute():
            raise InvalidStorageKey("storage key must be relative")

        parts = key.split("/")
        if any(part in {"", ".", ".."} for part in parts):
            raise InvalidStorageKey("storage key contains an unsafe path segment")

    def save(self, staged_path: Path, key: str) -> None:
        """Move a staged file to ``key`` without overwriting an existing object.

        The staged file is first linked (or copied, when a hard link is not
        possible) to a unique temporary name in the destination directory, then
        published with an atomic no-overwrite link. The final path never holds a
        partial write, and the source is removed only after the object is
        durably in place.
        """
        source = Path(staged_path)
        if not source.is_file():
            raise FileNotFoundError(f"staged file does not exist: {source}")

        destination = self._resolve(key)
        destination.parent.mkdir(parents=True, exist_ok=True)

        tmp = destination.parent / f".{destination.name}.{uuid4().hex}.part"
        try:
            self._stage(source, tmp)
            try:
                self._publish(tmp, destination)
            except FileExistsError:
                raise FileExistsError(f"storage object already exists: {key}") from None
            source.unlink()
        finally:
            if tmp.exists():
                tmp.unlink()

    @staticmethod
    def _stage(source: Path, tmp: Path) -> None:
        """Put the source bytes at ``tmp`` in the destination directory."""
        try:
            os.link(source, tmp)
        except OSError as exc:
            if exc.errno not in _LINK_FALLBACK_ERRNOS:
                raise
            # Cross-device link or a filesystem without hard-link support:
            # copy the bytes into the destination directory instead.
            shutil.copy2(source, tmp)

    @staticmethod
    def _publish(tmp: Path, destination: Path) -> None:
        """Atomically publish ``tmp`` at ``destination`` without overwriting."""
        try:
            os.link(tmp, destination)
        except OSError:
            if os.name != "nt":
                raise
            # Windows os.rename (MoveFileEx without replace) also fails with
            # FileExistsError when the destination exists.
            os.rename(tmp, destination)

    def open(self, key: str) -> BinaryIO:
        """Open an object for binary reading."""
        path = self._resolve(key)
        try:
            return path.open("rb")
        except FileNotFoundError as exc:
            raise StorageObjectNotFound(
                f"storage object not found: {key}"
            ) from exc

    def delete(self, key: str) -> bool:
        """Delete an object if present; return whether a file was removed."""
        path = self._resolve(key)
        if not path.is_file():
            return False
        path.unlink()
        return True

    def quarantine(self, key: str) -> str:
        """Atomically hide an object for a database-coordinated deletion."""
        source = self._resolve(key)
        if not source.is_file():
            raise StorageObjectNotFound(f"storage object not found: {key}")
        tombstone = f"{key}.deleting"
        if self._resolve(tombstone).exists():
            raise FileExistsError("Media deletion already requires reconciliation")
        source.rename(self._resolve(tombstone))
        return tombstone

    def restore(self, tombstone: str, key: str) -> None:
        """Restore an object when its database deletion did not commit."""
        self._resolve(tombstone).rename(self._resolve(key))

    def purge(self, tombstone: str) -> None:
        """Remove a quarantined object after database deletion commits."""
        self._resolve(tombstone).unlink(missing_ok=True)

    def pending_deletions(self):
        """Yield durable deletion journals, including pre-V1.7 random names."""
        for path in self._root.glob("videos/users/*/media/*.deleting"):
            tombstone = path.relative_to(self._root).as_posix()
            self._resolve(tombstone)  # enforce the same containment boundary
            key = tombstone.removesuffix(".deleting")
            key = re.sub(r"\.[0-9a-f]{32}$", "", key)
            yield key, tombstone

    def exists(self, key: str) -> bool:
        """Return whether ``key`` names a readable regular file."""
        return self._resolve(key).is_file()


@lru_cache
def get_storage() -> LocalStorage:
    """Return the application storage adapter."""
    return LocalStorage(get_settings().media_storage_root)
