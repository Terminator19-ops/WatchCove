# WatchCove v0.2 progress

## Step 1 — deployment preparation

**Status — PASS for local preparation.**

Changed `backend/config.py`, `backend/auth_routes.py`, `tests/test_config.py`, `tests/test_auth_flows.py`, `.gitignore`, `.env.production.example` and this progress record. Production now requires an explicit tester email list. Registration rejects addresses outside the list with the same generic acknowledgement used for duplicates. Development remains unrestricted. Added accepted and rejected registration coverage and validation coverage. Real secrets stay in ignored `.env` and `.env.production` files.

The existing local PostgreSQL target was confirmed by preflight. Alembic reported `0006_viewing_window_index (head)` and no pending schema changes. No migration was applied to the local database. Integration tests use isolated PostgreSQL schemas and temporary media. The full backend baseline passed, 249 tests with one Starlette/httpx deprecation warning. The focused tests including the new allowlist checks passed, 32 total. Frontend baseline passed, 11 tests, lint and production build. npm emitted a Windows profile access warning but exited successfully. Initial tree contained extensive pre-existing modified and untracked work, which was preserved.

Next action is the Step 2 container rehearsal once Docker Engine is available.

## Step 2 — local Compose packaging

**Status — PASS for local deployment rehearsal.**

Changed `Dockerfile`, `docker/Dockerfile.web`, `docker/Caddyfile`, `docker/start.sh`, `docker/compose.smoke.yaml`, `docker/smoke.py`, `docker/check_restart.py`, `compose.yaml`, `.dockerignore` and `docs/DEPLOY_LOCAL.md`. The package uses a single FastAPI worker, FFmpeg, PostgreSQL with a named volume, Caddy with SPA fallback and `/api` proxy, and an explicit media bind mount and marker. Docker images built successfully. A disposable local PostgreSQL volume was migrated to `0006_viewing_window_index (head)` and `alembic check` reported no schema changes.

Compose configuration syntax validated with placeholder values. The local HTTPS smoke test passed for the root and deep link, anonymous API denial, approved and rejected registration, email verification, sign-in, upload, owner listing, cross-account denial, 206 byte ranges and 416 unsatisfiable ranges. Container restart preserved accounts and media, including a different valid range response and cross-account denial. The rebuilt proxy returned API 404 for `/api` and the SPA for `/library`. Local tests used a development email override with secure cookies. Production SMTP remains untested until staging credentials are available.

Final checks after the security fix passed with `WATCHCOVE_REQUIRE_DB=1`: 251 backend tests, 11 frontend tests, frontend lint and production build, `git diff --check`, and Python compilation of the smoke scripts. Review found a comma-only allowlist bypass. A red test reproduced it and the validator was corrected; the focused test and final full suite passed. Review also corrected the production SMTP sender placeholder and local smoke instructions. The existing Starlette/httpx deprecation warning remains. All local Compose containers were stopped after testing. The isolated database volume and media remain for repeatable inspection. The ignored local smoke configuration contains disposable test credentials only.

The local rehearsal used the complete working tree. Required v0.1 application modules and migrations are still untracked or modified from earlier work. A commit containing only this step's files is not a deployable snapshot. The Docker build now fails early if the private playback router or migration 0006 is absent, preventing the older unauthenticated API from being packaged. Include and verify those existing files before building a deployment from Git. HTTP byte ranges and an authenticated FFmpeg seek to one second both passed through the HTTPS proxy. Interactive browser seeking remains for the later browser trial.

Next action is Step 3. Verify Azure cost and availability before provisioning. Production SMTP delivery, a trusted public certificate, remote devices and Azure persistence remain for later steps.
