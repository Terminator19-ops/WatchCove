# WatchCove V0 Implementation Plan

Status date: 2026-12-08.

This is the working plan for the PostgreSQL/local-storage milestone. The
architectural handoff remains `docs/DEEPSEEK_HANDOFF.md`; the repository is the
source of truth for what is implemented.

## Verified baseline

- FastAPI monolith in `backend/main.py`: stage upload, validate with
  FFprobe/FFmpeg, move to `backend/uploads`, append `backend/metadata/videos.json`.
- `GET /videos` returns the JSON records; `GET /videos/{video_id}/stream`
  serves local files with a permissive Range parser.
- React pages depend on `video_id`, `original_filename`, `file_size`, and
  `uploaded_at`.
- No database, storage abstraction, backend tests, or dependency manifest
  existed before this plan.
- `venv/` is the canonical Python environment. Runtime and test dependencies
  are declared in `requirements.txt` and `requirements-dev.txt`.

## Handoff discrepancies found during verification

1. The handoff says four records have corresponding files. The JSON has four
   records, but `backend/uploads/` has eight files. Four files are orphaned:
   `06bbbbab...`, `5b94040a...`, `c85a5188...`, `cee8e649...`.
2. Two imported records (`faa1c4a1...` and `a5f7ec5b...`) reference files with
   the same SHA-256 (`b8cb764f...`). A per-owner `(owner_id, sha256)` unique
   constraint will reject the second record during legacy import.
3. There is no dependency manifest, but two Python environments exist. The
   repository `venv` was chosen and now contains the runtime/test dependencies.
4. At initial T1 verification, PostgreSQL 18 was installed and running, but
   there was no `.env`, database, or application role. Provisioning is now
   complete: the `watchcove` database and role exist, `.env.example` is tracked,
   and the baseline migration has been applied.
5. Existing `video_id` values are 32-character UUID hex strings. Serializing
   native UUIDs with `str()` adds dashes and would change the API/URL shape.
   Proposal: keep database columns native UUID, serialize API `video_id` as
   `uuid.hex`.
6. Legacy `uploaded_at` values are naive local timestamps. Proposal: interpret
   them in the machine timezone (Asia/Calcutta) and store timezone-aware UTC.
7. Minor drift: CORS now accepts any localhost port via regex (handoff mentions
   5173/5174), and the Range header binding was changed in the working tree.

## Tickets

### T1 - Configuration and dependency foundation (done)

Deliver required `DATABASE_URL` and `MEDIA_STORAGE_ROOT` settings, dependency
manifests, `.env.example`, and pytest configuration.

Acceptance: settings validate required values, normalize PostgreSQL URLs,
require an absolute storage root outside the repository, and tests pass without
touching the running application. `.env.example` was restored after verification
found it missing.

### T2 - Database schema, migrations, and development seed (done)

Add SQLAlchemy models for `users` and `media`, an Alembic baseline migration,
and an idempotent seed for the single `dev` user. Add a startup/preflight
database connectivity check.

Acceptance: migration applies to an empty database; re-running the seed does
not duplicate the dev user; `(owner_id, sha256)` is unique; startup fails with a
clear error when the database is unreachable.

Implemented:

- `backend/db.py`: lazy engine/session factory, `Base`, and a safe
  `check_database_connection()` that never renders the URL.
- `backend/models.py`: native UUID `users` and `media`, timezone-aware
  timestamps, `(owner_id, sha256)` and `storage_key` uniqueness, a non-negative
  size check, and an indexed `owner_id` foreign key with `ON DELETE CASCADE`.
- `alembic.ini` and `migrations/versions/0001_initial.py`: baseline
  `0001_initial`; applied to the development database.
- `backend/seed.py`: deterministic, idempotent `dev` seed; refuses conflicting
  `dev` identities. Run with `python -m backend.seed`.
- `backend/preflight.py`: explicit `python -m backend.preflight` check.
- `backend/main.py`: FastAPI lifespan preflight with a generic, secret-free
  startup error.
- Tests use a unique `test_<uuid4hex>` PostgreSQL schema per test and drop it
  with `CASCADE`; the development schema is never touched.

### T3 - Local storage adapter (done)

Add the smallest storage boundary: save/move a staged file by relative key,
open for streaming, delete, and exists. Reject absolute keys and traversal.
Create parent directories. Never store or return the physical root.

Acceptance: unit tests cover valid keys, absolute-key rejection, `..`
traversal rejection, nested key creation, move, delete, and missing keys.

Implemented:

- `backend/storage.py`: `LocalStorage` with `save`, `open`, `delete`, and
  `exists`; parent creation; overwrite refusal; idempotent delete; explicit
  `InvalidStorageKey` and `StorageObjectNotFound` errors.
- Rejects absolute paths, Windows drive/stream syntax, backslashes, empty or dot
  segments, `..`, and paths that resolve outside the configured root.
- Keys are relative and POSIX-style; the adapter never returns the physical root.
- `get_storage()` is the application factory. Upload/stream integration is
  intentionally deferred to T4/T5.

### T4 - Upload writes to PostgreSQL and external storage (done)

Refactor upload to stage, validate, hash, resolve the dev owner, reject
duplicates with `409`, save through the storage adapter, insert a `ready` media
row, and delete the moved file if the insert fails.

Blocked by: T2, T3.

Acceptance: successful upload creates one row and one external file; duplicate
content returns `409` and leaves the existing row/file unchanged; failed insert
compensates the file; staging is cleaned in all paths.

Implemented:

- `backend/storage.py`: `media_storage_key(owner_id, media_id, extension)` is the
  single source of truth for key shape, so the upload route and any future importer
  share one definition.
- `backend/main.py` upload refactored to: stage upload → enforce size → validate
  with `validate_video` → hash → resolve the seeded dev user → generate a media
  UUID → build the storage key → `storage.save` → insert a `ready` `Media` row →
  commit → return `{"video_id": <32-hex>, "original_filename": <name>}`.
- Duplicate content is detected by the `(owner_id, sha256)` unique constraint as
  the final authority and surfaced as `409`; no orphan files are left behind.
- If the storage write succeeds but the database insert/commit fails, the stored
  file is deleted (best-effort, logged) so no unreferenced bytes persist.
- Staging files are removed on every path; cleanup failures are logged, never
  silently swallowed.
- `tests/test_upload.py` covers success, duplicate `409`, concurrent duplicates,
  insert-failure compensation, validation failure, oversize, empty upload, and
  unsupported/invalid media. `tests/test_storage.py` gained key-shape and symlink
  escape tests.
- The `validate_video` pipeline (extension/MIME/FFprobe/FFmpeg/SHA-256), the
  existing `{"video_id", "original_filename"}` response contract, and the JSON
  `GET /videos`/stream routes are unchanged.

### T5 - List and stream from PostgreSQL (done)

Query `media` for `GET /videos` and the stream route, mapped to the existing API
field names. Resolve files through the storage adapter. Parse single-range
requests and return `416` for unsatisfiable ranges.

Blocked by: T2, T3.

Acceptance: library and player work unchanged in the browser; full, bounded,
open-ended, and suffix ranges return `206`; end positions clip to the file size;
unsatisfiable ranges return `416`; malformed or unsupported-unit Range headers
are ignored and return `200`.

Implemented:

- `GET /videos` queries `media` owned by the dev user (ordered by creation time,
  then id) and returns the four frontend-consumed fields: `video_id` (32-hex),
  `original_filename`, `file_size` (from `size_bytes`), and `uploaded_at`
  (ISO-8601). It no longer reads `backend/metadata/videos.json`.
- `GET /videos/{video_id}/stream` parses the ID as UUID hex, loads the `media`
  row, verifies ownership, opens the object through `LocalStorage.open`, and
  streams without loading the whole file (8 KiB chunks, file closed in a
  `finally`). Unknown/invalid IDs and missing storage objects return `404`.
- Single-range `Range` handling: no header -> `200`; valid/open-ended/suffix ->
  `206`; end beyond size -> clipped to size -> `206`; unsatisfiable
  (`start >= size`, zero-length suffix) -> `416` with
  `Content-Range: bytes */<size>`; malformed or unsupported unit -> ignored ->
  `200`. Multipart ranges are not supported (a comma-separated header is treated
  as malformed and ignored).
- `_parse_range_header` runs before the file is opened, so a `416` response needs
  no file handle.

### T6 - Explicit legacy JSON import

Implemented in `backend/migrate_legacy.py` as `python -m backend.migrate_legacy`
(optional `--metadata` / `--uploads`). The importer:

- reads `backend/metadata/videos.json` and preserves each legacy `video_id`;
- copies (never moves) the referenced `backend/uploads/<filename>` through
  `LocalStorage.save`, hashing the bytes with SHA-256;
- attaches rows to the seeded `dev` user and derives the content type from the
  validated extension;
- is idempotent by video ID and skips content already present for the dev user
  (`(owner_id, sha256)`), reporting duplicates instead of failing;
- commits each record independently and reports missing files, storage-key
  conflicts, and per-record errors while continuing the run;
- leaves the legacy JSON and uploads untouched and is never a startup dependency.

Tests: 10 focused tests in `tests/test_migrate_legacy.py` cover preserved IDs and
display names, copy-not-move, duplicate detection, missing files, unsafe
filenames, invalid records, idempotency, storage-key conflicts, and
commit-failure compensation. A one-off isolated-schema run against the real
four-record JSON imported 3 files, preserved their legacy display names, and
reported 1 duplicate (`a5f7...` shares `faa1...`'s bytes), with IDs, sizes, and
hashes verified.

Blocked by: T4, T5 (satisfied).

Acceptance met: imported IDs match legacy IDs; files are copied; missing files
and duplicate hashes are reported; normal startup does not depend on the
importer.

### T7 - Documentation, ADRs, and milestone review

Completed: this plan and ADR-001 record the T2-T6 decisions, the handoff status
was updated, local setup and verification (`docs/LOCAL_SETUP.md`) plus the
migration command are documented, and the two-axis review was run over the
T6/T7 changes.

Blocked by: T1-T6 (satisfied).

## Milestone status

T1-T7 are implemented and verified. One Windows-specific caveat remains: a venv
created inside the Codex-sandboxed repository can inherit a Low mandatory
integrity label, so `python.exe` cannot write to `C:\WatchCoveMedia`. Fix it with
`icacls "venv\Scripts\python.exe" /setintegritylevel Medium` (see
`docs/LOCAL_SETUP.md`). The real four-record import has been run successfully:
3 rows imported, 1 duplicate skipped, files and display names verified.

## Adopted conventions

- Synchronous SQLAlchemy sessions for V0 (per handoff decision 18).
- Native PostgreSQL `UUID` columns; API serializes `uuid.hex`.
- Storage keys: `videos/users/{owner_id}/media/{media_id}{extension}`.
- Only `ready` media rows are persisted; failed uploads leave no row.
- Required configuration has no repository-local fallback.
- One deterministic `dev` user: `uuid5(NAMESPACE_URL, "https://watchcove.local/users/dev")`.
- Integration tests run in disposable PostgreSQL schemas, never the development schema.
- FastAPI startup performs a database connectivity preflight.
