# ADR-001: PostgreSQL metadata with external local media

## Status

Accepted for V0.

## Date

2026-12-08

## Context

The verified baseline stored video metadata in `backend/metadata/videos.json`
and video bytes in `backend/uploads/`. That worked for one user and a single
process, but it had no ownership model, no database constraints, no duplicate
detection, and no storage boundary. The next milestone needs PostgreSQL
metadata, local video files outside the repository, and a migration path that
does not require re-uploading existing videos.

V0 is still a modular monolith with one development user. Authentication, watch
rooms, cloud storage, HLS, and transcoding are deliberately out of scope.

## Decision

1. Store users and media metadata in PostgreSQL 18 using synchronous SQLAlchemy
   2.1 sessions and Alembic migrations.
2. Keep video bytes on a local filesystem, addressed by relative keys of the
   form `videos/users/{owner_id}/media/{media_id}{extension}`. The configured
   `MEDIA_STORAGE_ROOT` is external to the source repository.
3. Model `users` and `media` with native PostgreSQL `UUID` columns. Enforce one
   media row per `(owner_id, sha256)` and keep the existing UUID hex API shape
   when the routes are migrated.
4. Seed one deterministic development user with
   `uuid5(NAMESPACE_URL, "https://watchcove.local/users/dev")`. The seed is
   idempotent and refuses to create a second `dev` identity.
5. Put all physical path resolution behind `backend.storage.LocalStorage`
   (`save`, `open`, `delete`, `exists`). The adapter rejects absolute keys,
   backslashes, drive/stream syntax, empty or dot segments, `..` traversal, and
   paths that resolve outside the configured root.
6. Run a database preflight during FastAPI startup. A failed preflight stops
   startup with a generic message that does not include the database URL or
   credentials.
7. Integrate upload (T4) so one request produces one external file plus one
   `ready` `media` row: stage → size-check → validate → hash → resolve the dev
   owner → generate a media UUID → build the storage key via the shared
   `backend.storage.media_storage_key()` helper → `LocalStorage.save` → insert →
   commit. Duplicate content is detected by the `(owner_id, sha256)` unique
   constraint as the final authority and surfaced as `409`; a failed
   insert/commit compensates by deleting the stored file (best-effort, logged),
   and staging is removed on every path.
8. Migrate `GET /videos` and `GET /videos/{video_id}/stream` (T5) to read `media`
   rows owned by the dev user and open files through `LocalStorage`. Listing
   returns only the frontend-consumed fields (`video_id` as 32-hex,
   `original_filename`, `file_size`, `uploaded_at`). Streaming parses a single
   `Range` header: satisfiable ranges (full, bounded, open-ended, suffix,
   clipped) return `200`/`206`; unsatisfiable ranges return `416` with
   `Content-Range: bytes */<size>`; malformed or unsupported-unit headers are
   ignored and return `200`. Multipart ranges are not supported. A database row
   whose storage object is missing returns `404` without exposing the path.
9. Make legacy migration explicit (T6) through `python -m backend.migrate_legacy`.
   It preserves legacy video IDs and display names (`original_filename`), copies
   (never moves) files into the storage root, hashes the bytes, attaches rows to
   the dev user, is idempotent by ID, skips content already stored for the dev
   user, commits per record, and reports missing files/duplicates without
   aborting the run. Startup never depends on the importer.

## Alternatives considered

### Keep JSON as the metadata store

Rejected: it cannot enforce ownership, uniqueness, or transactional writes, and
it has no migration path to multi-user rooms.

### SQLite

Rejected: the agreed V0 target is PostgreSQL, and the schema uses native UUID
types and PostgreSQL constraints.

### Store video bytes in PostgreSQL

Rejected: large binary objects would make backup, streaming, and future object
storage migration harder.

### Let routes build physical paths directly

Rejected: it spreads root-path knowledge across handlers and makes traversal
checks easy to miss.

## Consequences

- The database and filesystem cannot be updated atomically. T4 must delete a
  moved file if the metadata insert fails and surface compensation failures.
- Legacy import must copy files, preserve existing IDs, hash the bytes, and
  report duplicates or missing files without making startup depend on import.
- The FastAPI app now requires a reachable, migrated database at startup even
  though the upload/list/stream handlers still read JSON until T4/T5. This is
  intentional: the database is part of the application's required runtime.
- Integration tests create and drop an isolated PostgreSQL schema per test; they
  never migrate, truncate, or seed the development schema.
- The storage adapter is local-only. A future object-store implementation can
  replace it without changing database values, because rows store relative keys,
  not absolute paths.
- Legacy JSON records are not listed by `GET /videos` until
  `python -m backend.migrate_legacy` is run. The importer leaves the JSON file
  and `backend/uploads/` intact, so it is safe to re-run.
