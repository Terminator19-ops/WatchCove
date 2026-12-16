# Local deployment rehearsal

Run from the repository root. These instructions use isolated test data. Keep real credentials and uploaded media outside Git. See `docs/V0_2_IMPLEMENTATION_PLAN.md` for deployment gates.

## Prepare

Install Docker Engine or Docker Desktop and confirm `docker info` works. Copy `.env.production.example` to `.env.production`. Set `AUTH_PUBLIC_URL` to the test HTTPS origin and fill in SMTP values, a random `AUTH_THROTTLE_KEY` of at least 32 bytes, and an explicit comma-separated `REGISTRATION_ALLOWED_EMAILS` list. Production startup rejects an empty list. `POSTGRES_PASSWORD` must match the password in `DATABASE_URL`. URL-encode reserved password characters in the URL. Set `POSTGRES_PASSWORD`, `MEDIA_STORAGE_HOST_PATH` and `SITE_ADDRESS` in the shell or an ignored Compose `.env` file. Do not commit either file.

For an isolated local rehearsal without SMTP credentials, set `SITE_ADDRESS=localhost` and `AUTH_PUBLIC_URL=https://localhost`, then replace `docker compose` in each command with `docker compose -f compose.yaml -f docker/compose.smoke.yaml --env-file .local-smoke/compose.env`. The smoke scripts require a fresh isolated database, `REGISTRATION_ALLOWED_EMAILS=approved@example.org,second@example.org` in `.env.production`, and `.local-smoke/compose.env` containing `POSTGRES_PASSWORD`, `MEDIA_STORAGE_HOST_PATH` and `SITE_ADDRESS=localhost`. Set `AUTH_PUBLIC_URL=https://localhost` there too. This override selects the development email provider and secure cookies on the local HTTPS origin. Verification links appear in container logs. Keep them private. The production configuration remains separate and requires working SMTP.

For production, choose a fresh absolute media directory outside the repository. On Linux, mount the dedicated media disk there before creating the marker below. The marker guards against silently writing to the VM's root disk when the media mount is missing. Confirm the disk with `findmnt`. Do not copy the marker to an unmounted path.

On Windows with Docker Desktop, use a fresh `.local-smoke/media` directory for disposable testing. Create its marker and the ignored Compose variables as follows. Copy `.env.production.example` to `.env.production` and set `AUTH_PUBLIC_URL=https://localhost`, `REGISTRATION_ALLOWED_EMAILS=approved@example.org,second@example.org`, and a random throttle key. Make its database password match the generated value below. Do not print either secret.

```powershell
New-Item -ItemType Directory -Force .local-smoke/media | Out-Null
New-Item -ItemType File -Force .local-smoke/media/.watchcove-media-volume | Out-Null
$env:POSTGRES_PASSWORD = [guid]::NewGuid().ToString('N')
$env:MEDIA_STORAGE_HOST_PATH = (Resolve-Path .local-smoke/media).Path.Replace('\', '/')
$env:SITE_ADDRESS = 'localhost'
Copy-Item .env.production.example .env.production
# Edit the ignored file. Set DATABASE_URL with the generated password and required local smoke values.
@("POSTGRES_PASSWORD=$env:POSTGRES_PASSWORD", "MEDIA_STORAGE_HOST_PATH=$env:MEDIA_STORAGE_HOST_PATH", "SITE_ADDRESS=$env:SITE_ADDRESS") | Set-Content .local-smoke/compose.env
```

Use the same `.local-smoke/compose.env` for subsequent commands. The Compose commands below use Unix shell syntax; on Windows run their `docker compose` portions in PowerShell with the `-f` and `--env-file` arguments shown above. For production Linux, verify the media disk with `findmnt` before creating its marker.

```sh
test -d "$MEDIA_STORAGE_HOST_PATH"
touch "$MEDIA_STORAGE_HOST_PATH/.watchcove-media-volume"
docker compose config --quiet
docker compose build
docker compose up -d db
docker compose run --rm app python -m alembic upgrade head
docker compose run --rm app python -m alembic current
docker compose run --rm app python -m alembic check
docker compose up -d app web
docker compose ps
```

The first migration command is for a fresh isolated database. Back up existing database and media before any later migration. `backend.preflight` checks connectivity and the container start script checks the media marker. Verify the migration head separately.

For a local HTTPS test, use a hostname that resolves to the Docker host and a trusted certificate. Caddy can issue certificates for eligible public names. Keep `AUTH_PUBLIC_URL` equal to the browser origin. Inspect application and Caddy logs without exposing verification links, cookies or secrets.

For the local smoke override, generate a short test MP4, then run `venv/Scripts/python.exe docker/smoke.py path/to/sample.mp4`. After `docker compose -f compose.yaml -f docker/compose.smoke.yaml --env-file .local-smoke/compose.env restart`, run `venv/Scripts/python.exe docker/check_restart.py` and `venv/Scripts/python.exe docker/check_seek.py`. The seek check uses FFmpeg to decode a frame at one second through the authenticated HTTPS media endpoint. These scripts use only disposable test accounts and the public HTTPS routes. Run them against a fresh isolated Compose database.

## Smoke test

Open the root and a deep link such as `/library`. Check `/api/auth/me` returns 401 before sign-in. Register an approved tester and verify their account using the configured SMTP delivery. Confirm a rejected address receives a generic response and creates no account. Sign in, upload a short MP4, play and seek. A range request should return 206 with `Content-Range`. A second user must receive 404 for the first user's media. Restart with `docker compose restart` and verify account and media persistence.

## Stop and recover

Use `docker compose stop` for a normal stop and `docker compose up -d` to restart. Do not use `docker compose down -v` because that removes PostgreSQL and Caddy volumes. If the app reports a missing media marker, verify the disk mount and restore it before starting. If a migration fails, stop the app, restore a coordinated database and media backup, then rerun migration checks. Preserve the Compose volume and media disk during image updates.
