# WatchCove — DeepSeek Project Handoff

This document is the handoff from the architectural grilling session to the next coding agent. It is intentionally split between what is verified in the repository, what was agreed during discussion, what is only proposed for the next milestone, and what remains unresolved.

> Implementation status (2026-12-09): T1-T7 of the V0 plan are implemented and
> verified: configuration, PostgreSQL schema/migrations/dev seed, startup
> preflight, the local storage adapter, upload integration, PostgreSQL-backed
> listing/streaming, and the explicit legacy importer. `GET /videos` and
> `GET /videos/{video_id}/stream` read `media` rows and open files through the
> storage adapter; the application no longer reads
> `backend/metadata/videos.json`. Run `python -m backend.migrate_legacy` once to
> copy the three unique legacy files into the configured storage root and insert
> their preserved IDs and display names (the fourth record is duplicate content
> and is reported, not imported); it is idempotent, never moves originals, and is
> not a startup dependency. T7 documentation and the two-axis milestone review
> are complete; `docs/LOCAL_SETUP.md` has the setup, verification, and
> integrity-label troubleshooting steps. The verified
> implementation section below is retained as the historical pre-T2 baseline;
> the current state is described by `docs/V0_IMPLEMENTATION_PLAN.md` and
> `docs/decisions/0001-postgresql-metadata-and-local-storage.md`.

## 1. Project overview

WatchCove is a browser-based personal media library that is intended to become a synchronized watch-party application. Users will eventually upload and manage their own videos, create private rooms, invite friends, and watch the same selected media on separate devices. Each participant should stream the video independently; this is not a screen-sharing product.

The long-term vision includes:

- Private per-user media libraries with backend-enforced ownership.
- Two-person watch rooms initially, with room invitations and access limited to the selected video rather than the owner’s whole library.
- Authoritative room playback state, synchronized play/pause/seek/media changes, presence, reconnection, late joining, drift correction, and conflict handling.
- HTTP/progressive or HLS video delivery separate from WebSocket playback events.
- FFmpeg-based HLS conversion, thumbnails, subtitles, and eventually multiple renditions/adaptive bitrate.
- Optional voice/video communication through WebRTC and separate signaling infrastructure.
- Future chat, playlists, watch history, profiles, notifications, and larger group rooms.
- Cloud deployment with portable storage that can later target Azure Blob Storage or OCI Object Storage.

None of the future authentication, rooms, synchronization, WebRTC, HLS, cloud, or social functionality is part of the current V0 implementation milestone.

## 2. VERIFIED IMPLEMENTATION

Repository inspection found a small FastAPI backend and React/Vite frontend. There is no PostgreSQL, SQLAlchemy, Alembic, authentication, cloud storage, storage abstraction, or backend test suite in the current checkout.

### Upload flow actually implemented

`backend/main.py` currently:

1. Receives an `UploadFile` at `POST /upload`.
2. Sanitizes the original filename with `Path(file.filename or "").name`.
3. Writes the upload to `backend/staging/<random-id>.part` in 1 MiB chunks.
4. Enforces a 500 MiB maximum and rejects empty files.
5. Validates the staged file asynchronously via `asyncio.to_thread(validate_video, ...)`.
6. Generates a new UUID4 hex ID and renames the staged file to `backend/uploads/<video_id><extension>`.
7. Appends metadata to `backend/metadata/videos.json`.
8. Returns the generated `video_id` and original filename.
9. Closes the upload and removes the staging file in `finally` when it still exists.

The current upload is not transactional across the file move and JSON write. A move can succeed before metadata persistence fails, leaving an orphaned file. The current implementation also does **not** calculate SHA-256 hashes, reject duplicates, or store content types in JSON.

### Validation actually implemented

`validate_video` in `backend/main.py` performs:

- Extension checks for `.mp4`, `.mov`, and `.webm`.
- MIME checks using the browser-provided MIME header, with `application/octet-stream` tolerated.
- `ffprobe` container/stream inspection.
- Container validation against configured format names.
- A check for a real video stream, excluding attached-picture streams.
- Full FFmpeg decoding validation with `-xerror`.
- Timeouts and error conversion for missing FFmpeg/FFprobe, invalid metadata, invalid media, and decoding failure.

### Metadata and local files actually implemented

Metadata is stored in `backend/metadata/videos.json`. The checked-in file currently contains four test records with:

- `video_id`
- `original_filename`
- `filename`
- `extension`
- `file_size`
- `uploaded_at`

The corresponding test files are currently under `backend/uploads/`. The physical file name is the UUID hex value plus its extension. Metadata loading and saving are simple JSON read/write helpers in `backend/main.py`.

### Playback and streaming actually implemented

- `GET /videos` reads and returns all JSON metadata.
- `GET /videos/{video_id}/stream` finds the matching JSON record and serves the corresponding local file.
- Full responses use `StreamingResponse`, `Accept-Ranges: bytes`, and `Content-Length`.
- A `Range` header produces a `206` response with `Content-Range`, `Content-Length`, and `Accept-Ranges`.
- The frontend video element uses this stream URL, so browser seeking relies on the Range path.

The current Range parser assumes a broadly well-formed `bytes=start-end` header. Malformed values can raise errors, and invalid ranges are clamped rather than returned as `416 Range Not Satisfiable`. Hardening this is part of the agreed V0 refactor.

### Frontend actually implemented

- `frontend/src/pages/uploadpage.jsx` posts a selected file to `http://127.0.0.1:8000/upload`.
- `frontend/src/pages/librarypage.jsx` fetches `GET /videos` and navigates by `video_id`.
- `frontend/src/pages/playerpage.jsx` uses `http://127.0.0.1:8000/videos/{video_id}/stream` in a native `<video>` element.
- `frontend/src/App.jsx` defines upload, library, player, and home routes.
- Vite/React configuration is in `frontend/vite.config.js`, `frontend/package.json`, and related frontend files.

## 3. Current architecture

### Relevant structure

```text
WatchCove/
├── backend/
│   ├── main.py                  # FastAPI app, upload, validation, metadata, streaming
│   ├── metadata/videos.json     # Current JSON metadata store
│   ├── staging/                 # Current temporary upload directory
│   └── uploads/                 # Current repository-local permanent video directory
├── frontend/
│   ├── src/App.jsx              # Routes and top-level UI
│   ├── src/pages/uploadpage.jsx
│   ├── src/pages/librarypage.jsx
│   ├── src/pages/playerpage.jsx
│   └── package.json              # Vite scripts and React dependencies
├── .gitignore
└── skills-lock.json
```

The backend is currently a single modularity boundary: frontend HTTP requests call route functions in `backend/main.py`; those functions directly read/write JSON and directly construct filesystem paths. No service, repository, database, or storage interfaces exist yet.

### Current endpoints

| Method | Path | Current behavior |
|---|---|---|
| `POST` | `/upload` | Stage, validate, rename into `backend/uploads`, append JSON metadata |
| `GET` | `/videos` | Return all JSON metadata |
| `GET` | `/videos/{video_id}/stream` | Stream local file, including current Range support |

The app enables local-development CORS for ports 5173/5174 and localhost/127.0.0.1 origins.

## 4. GRILLING SESSION

The following decisions were confirmed during the one-question-at-a-time review:

1. **Existing IDs:** Preserve current UUID4 hex `video_id` values exactly during any import. Do not regenerate them.
2. **Development owner:** Seed one `dev` user. Upload logic must resolve the owner through the database rather than hardcoding ownership throughout the application.
3. **Physical naming:** Keep UUID-based physical names. The original filename is metadata for display, not the stored file name.
4. **Storage key:** Use exactly `videos/users/{owner_id}/media/{media_id}{extension}`. There is no additional `{media_id}/` directory level.
5. **Database/file failure:** If a permanent file move succeeds but the database insert fails, delete the newly moved file and fail the upload.
6. **Hashing:** Hash the validated staging file once with SHA-256 before the move and persist the digest.
7. **Duplicate scope:** Enforce uniqueness per owner on `(owner_id, sha256)`, not globally across all users.
8. **Legacy import:** Existing test uploads are not important. A simple optional importer is acceptable if easy, but no migration pipeline or startup migration is wanted.
9. **Storage root:** New permanent media must live outside the repository, configured through `MEDIA_STORAGE_ROOT`; the backend must not silently fall back to a repository directory.
10. **Database configuration:** Configure PostgreSQL through required `DATABASE_URL`; do not embed connection details in code.
11. **Status:** V0 persists only successful `ready` media. Failed attempts are removed rather than kept as `failed` records.
12. **UUID type:** Use native PostgreSQL `UUID` columns while APIs serialize UUIDs normally.
13. **Storage boundary:** The storage adapter owns root resolution and traversal protection. Routes/services should not construct physical paths directly.
14. **Range behavior:** Preserve valid `206` seeking and return `416` for malformed or unsatisfiable ranges.
15. **Content type:** Store a normalized server-derived type based on validated media, not an untrusted browser header.
16. **Duplicate response:** A duplicate upload returns `409 Conflict`, cleans up staging, and leaves the existing record unchanged.
17. **Table name:** Use a `media` table rather than `videos` to leave room for future media types.
18. **ORM style:** Use ordinary synchronous SQLAlchemy sessions for V0 rather than adding async ORM plumbing.
19. **Migration entry point:** Keep legacy import explicit, for example `python -m backend.migrate_legacy`.

The key correction during the session was the storage-key shape: the desired key is `videos/users/{owner_id}/media/{media_id}{extension}`, not a key with an extra media-ID directory.

## 5. AGREED DECISIONS

The immediate V0 objective is:

> Store media metadata in PostgreSQL while keeping actual video bytes on a local filesystem outside the source repository, with one seeded development user and a replaceable storage boundary.

The database should represent at least:

### `users`

- `id UUID PRIMARY KEY`
- `username`
- `created_at`

### `media`

- `id UUID PRIMARY KEY`
- `owner_id UUID NOT NULL REFERENCES users(id)`
- `original_filename`
- `content_type`
- `size_bytes`
- `storage_key`
- `sha256`
- `status`
- `created_at`

Add a uniqueness constraint/index for `(owner_id, sha256)`. The exact SQLAlchemy/Alembic naming and length constraints were not separately specified and should follow the project’s simplest sound convention.

## 6. PROPOSED DESIGN / IMPLEMENTATION PLAN

This is the agreed implementation direction, not current code.

### Step 1 — Establish configuration and dependencies

- Add environment-driven settings for required `DATABASE_URL` and `MEDIA_STORAGE_ROOT`.
- Keep the actual `.env` values out of source control and out of this document.
- Add the minimum PostgreSQL/SQLAlchemy/Alembic dependencies and project configuration needed by the existing Python environment.
- Refuse startup with a clear error when required configuration is absent or the database cannot be reached.

### Step 2 — Add database schema and seed

- Add SQLAlchemy models for `users` and `media`.
- Add Alembic configuration and an initial migration.
- Seed one stable `dev` user through an explicit initialization/seed process.
- Use native UUID columns and timezone-aware timestamps where the chosen SQLAlchemy/PostgreSQL setup supports them cleanly.

### Step 3 — Add the local storage adapter

Create the smallest useful interface, with operations equivalent to:

- Save/move a staged file under a relative storage key.
- Open/retrieve a file for streaming.
- Delete a file.
- Check existence.

The local implementation must:

- Resolve `MEDIA_STORAGE_ROOT / storage_key`.
- Reject absolute keys and traversal outside the configured root.
- Create required parent directories.
- Never expose the physical absolute root in database values or API contracts.

### Step 4 — Refactor upload flow

Target sequence:

1. Stream `UploadFile` into staging and enforce size limits.
2. Validate the staged media with the existing FFprobe/FFmpeg checks.
3. Calculate SHA-256 from the staged bytes.
4. Resolve the seeded development owner.
5. Check for an existing `(owner_id, sha256)` and return `409` if found.
6. Generate/preserve the media UUID and construct `videos/users/{owner_id}/media/{media_id}{extension}`.
7. Move the validated staging file through the storage adapter.
8. Insert the `ready` media row in PostgreSQL.
9. If the insert fails, delete the moved file as compensation and surface the failure.
10. Clean up staging in all paths.

The existing validation, 500 MiB limit, and chunked upload behavior should remain intact unless a focused bug fix is required.

### Step 5 — Refactor list and stream routes

- `GET /videos` should query PostgreSQL, scoped to the V0 development user.
- `GET /videos/{media_id}/stream` should query the media row, confirm it is ready, and obtain the file through the storage adapter.
- Preserve browser-compatible content types, `Content-Length`, `Accept-Ranges`, and `206` behavior.
- Replace the current permissive Range parsing with validated parsing and `416` responses for invalid/unsatisfiable ranges.
- Do not change frontend URLs unless the new backend contract requires it; preserving `video_id` compatibility is a priority.

### Step 6 — Optional legacy import

Implement only an explicit one-off command, such as `python -m backend.migrate_legacy`:

- Read the existing JSON if present.
- Preserve each existing `video_id`.
- If a referenced legacy file is available, hash it and move/copy it into the configured external storage key.
- Derive normalized content type from the extension/validated file.
- Attach imported records to the seeded `dev` user.
- Avoid destructive deletion of legacy files unless explicitly decided later.
- Report missing or invalid legacy files clearly.

If the old test files are absent or incomplete, normal application startup should still work; migration is not a startup prerequisite.

### Step 7 — Verify incrementally

Run focused backend checks after configuration/schema, upload, migration, and streaming changes rather than rewriting the whole project.

## 7. IMPORTANT CONSTRAINTS

- Do not store video bytes in PostgreSQL.
- Do not use a hardcoded absolute media path.
- Do not put new permanent media in `backend/uploads/` or another source-tree directory.
- Preserve existing UUIDs and current frontend playback URL shape where practical.
- Preserve upload validation, hashing once introduced, listing, playback, HTTP Range, and seeking behavior.
- No full authentication system in V0.
- No watch rooms, invitations, synchronized playback, WebSockets, WebRTC, voice/video calls, chat, notifications, HLS, FFmpeg transcoding pipeline, adaptive bitrate, cloud object storage, Kubernetes, Redis, Kafka, or microservices in this milestone.
- Keep the backend a modular monolith.
- Do not expose secrets or actual `.env` values in documentation or commits.

## 8. TESTING

### Verified current test status

No backend test files, Python dependency manifest, Alembic configuration, or automated test command were found in the repository listing. The frontend has the standard Vite scripts in `frontend/package.json`, including `npm run dev`, `npm run build`, and `npm run preview`; no project-specific frontend test script was found.

The current verification method is therefore primarily manual:

- Start the FastAPI app and Vite frontend using the developer’s local environment.
- Upload a video from the upload page.
- Confirm it appears in the library.
- Open the player and seek through the video.
- Inspect browser/network behavior for stream responses and Range requests.
- Inspect `backend/metadata/videos.json` and `backend/uploads/` directly.

Do not assume a command such as `pytest` is currently configured until a test runner and dependencies are added or discovered.

### Additional tests needed for the PostgreSQL milestone

At minimum, add focused tests for:

- Required environment configuration and startup failure behavior.
- Storage-key resolution, directory creation, absolute-key rejection, and traversal rejection.
- Upload staging size and empty-file handling.
- Existing FFprobe/FFmpeg validation behavior (mock external processes where appropriate).
- SHA-256 calculation and duplicate `(owner_id, sha256)` rejection with `409`.
- Compensation when storage move succeeds but database insert fails.
- Seeded `dev` owner lookup and foreign-key behavior.
- JSON-to-PostgreSQL legacy import with preserved UUIDs.
- Missing legacy file reporting without breaking normal startup.
- Full-file stream responses.
- Valid open-ended and bounded Range requests returning `206`.
- Malformed, reversed, and unsatisfiable ranges returning `416`.
- Restart persistence: database metadata and external files remain available.
- Changing `MEDIA_STORAGE_ROOT` after moving the external files, with unchanged relative keys.

## 9. UNRESOLVED ITEMS

These items were not finalized and should be decided only when implementation requires them:

- Exact PostgreSQL version and local provisioning method.
- Exact Python dependency/packaging approach; no backend requirements file is currently present.
- Whether to use `pydantic-settings`, `python-dotenv`, or another minimal configuration mechanism.
- Exact Alembic directory/configuration layout.
- Timestamp timezone convention and exact database column lengths/check constraints.
- Whether a `GET /videos` endpoint should keep the current unscoped shape permanently once authentication exists.
- Whether legacy import should copy or move legacy files by default; the session only established that it must be explicit and non-destructive unless later authorized.
- Whether the stable seeded development-user UUID is fixed in migration data or generated once and looked up by username.
- Whether the frontend should eventually receive a renamed `media_id` field; V0 should preserve compatibility with the current `video_id` contract where possible.
- Exact behavior for database-unreachable startup versus lazy connection failure.

## 10. RISKS AND KNOWN ISSUES

### Current repository risks

- Current JSON writes are not transactional or concurrency-safe.
- Current upload flow can leave an orphaned permanent file if JSON persistence fails.
- Current streaming path directly concatenates `UPLOAD_DIR` and metadata filename; this must be replaced by storage-adapter resolution.
- Current Range parsing can throw on malformed input and does not implement correct `416` semantics.
- Current metadata has no hash, content type, owner, status, storage key, or database ID separate from `video_id`.
- Existing files are inside the repository tree; moving storage root changes the operational layout and must be planned before deleting anything.
- `ffprobe` and `ffmpeg` are external runtime dependencies; their presence is not declared by a repository manifest.
- The current backend has no automated tests, so regressions in upload, validation, and seeking are possible during refactoring.

### Migration/data-loss risks

- Do not delete `backend/uploads/` or `backend/metadata/videos.json` until any desired legacy import has been verified.
- A database insert and filesystem move cannot be made one atomic transaction with a local filesystem; use the agreed compensation delete and make failures visible.
- A failed compensation delete could still leave an orphaned file; log the exact key/path and provide a safe manual cleanup path.
- Duplicate detection depends on hashing the actual bytes. Do not use filename or size as a substitute.
- Do not silently fall back to repository-local storage when `MEDIA_STORAGE_ROOT` is missing.
- Do not put absolute physical paths into PostgreSQL; moving the configured root should work as long as relative keys and files move together.

### Handoff rule for the next agent

Before changing application code, re-check the repository against this document, make the proposed-versus-verified distinction explicit in the implementation notes, and work in small testable steps. The completed grilling session should not be repeated unless one of the unresolved items materially changes the design.
