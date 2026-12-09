# WatchCove — Local Setup and Verification

Windows/PowerShell commands. Run everything from the repository root unless stated.

## 1. Prerequisites

- Python 3.12
- PostgreSQL (18 is what this project was verified against) running on `127.0.0.1:5432`
- `ffmpeg` and `ffprobe` on `PATH`
- Node.js + npm for the frontend

## 2. Python environment

```powershell
python -m venv venv
venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-dev.txt
```

If `venv` already exists, just activate/use `venv\Scripts\python.exe`.

### Windows integrity-label caveat

This repository and its `venv` were originally created inside the Codex sandbox and
carry a **Low mandatory integrity label**. A Low-integrity `python.exe` cannot write
to a normal (Medium-integrity) folder such as `C:\WatchCoveMedia`, which shows up as:

```
conflict ... could not store file: PermissionError
```

Fix the interpreter once (it does not change code):

```powershell
icacls "venv\Scripts\python.exe" /setintegritylevel Medium
```

Verify:

```powershell
icacls "venv\Scripts\python.exe" | Select-String "Mandatory Label"
# Mandatory Label\Medium Mandatory Level
```

If you recreate the venv inside this repository, the new `python.exe` inherits Low
again — re-run the `icacls` command.

## 3. Database and `.env`

Create the database and role (adjust names/password as needed):

```sql
CREATE ROLE watchcove LOGIN PASSWORD '...';
CREATE DATABASE watchcove OWNER watchcove;
```

Copy `.env.example` to `.env` and fill in:

```dotenv
DATABASE_URL=postgresql+psycopg://watchcove:...@127.0.0.1:5432/watchcove
MEDIA_STORAGE_ROOT=C:/WatchCoveMedia
```

`MEDIA_STORAGE_ROOT` may be outside the repository; it may not be the repository
root or one of its ancestors. `.env` must not be committed.

## 4. Schema and dev user

```powershell
venv\Scripts\python.exe -m alembic upgrade head
venv\Scripts\python.exe -m backend.seed
venv\Scripts\python.exe -m backend.preflight
```

Expected: `Development user ready: … (dev)` and `Database connection OK.`

## 5. Run the backend

```powershell
venv\Scripts\python.exe -m uvicorn backend.main:app --reload
```

API: <http://127.0.0.1:8000> (docs at `/docs`). Startup fails fast if PostgreSQL is
unreachable or configuration is invalid.

## 6. Run the frontend

```powershell
cd frontend
npm install
npm run dev
```

Open the printed Vite URL (normally <http://localhost:5173>).

## 7. One-time legacy import

Only needed for the pre-PostgreSQL JSON data:

```powershell
venv\Scripts\python.exe -m backend.migrate_legacy
```

Expected on the current data: 3 imported, 1 duplicate, originals untouched.
Re-running is safe and reports `already_imported=3`.

## 8. Verify the whole stack

### Automated

```powershell
venv\Scripts\python.exe -m pytest -q
$env:WATCHCOVE_REQUIRE_DB = "1"
venv\Scripts\python.exe -m pytest -q
venv\Scripts\python.exe -m alembic check
```

Expected: `94 passed, 1 skipped` both times (the skip is the symlink test when
symlink creation is unavailable), and `No new upgrade operations detected.`

### API smoke test

```powershell
Invoke-RestMethod http://127.0.0.1:8000/videos
```

Expected: `200` and the three legacy rows with human names.

```powershell
$id = "65ecb523b47b41488db6c3ba3fe14e0a"
$r = Invoke-WebRequest -Uri "http://127.0.0.1:8000/videos/$id/stream" -Headers @{ Range = "bytes=0-99" }
$r.StatusCode          # 206
$r.Headers["Content-Range"]  # bytes 0-99/4037
$r.RawContentLength    # 100
```

Full request without `Range` returns `200` with the whole file. An unknown or
malformed id returns `404`.

### Upload checks

```powershell
curl.exe -F "file=@C:\path\to\clip.mp4" http://127.0.0.1:8000/videos
```

Expected: `200` with `{"video_id": "...", "original_filename": "..."}`; the row
appears in `GET /videos`, and the file appears under
`C:\WatchCoveMedia\videos\users\<dev-uuid>\media\`. Uploading the same bytes again
returns `409`. Uploading a non-video extension returns `415`.

### Database and filesystem

```powershell
venv\Scripts\python.exe -c "from backend.db import get_session_factory; from backend.models import Media; from sqlalchemy import select; s=get_session_factory()(); print([(m.original_filename, m.size_bytes, m.status) for m in s.scalars(select(Media))])"
Get-ChildItem C:\WatchCoveMedia\videos -Recurse -File
```

Expected: 3 `ready` rows whose names/sizes match the files on disk.

### UI

Open the library: the three imported videos should show their original names
(`2026-11-18 22-29-31.mp4`, `2026-11-18 22-29-44.mp4`, `AI_project.mp4`), play, and
seek. Seeking exercises the `206` path.
