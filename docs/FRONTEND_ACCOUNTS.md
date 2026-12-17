# Browser accounts and private library

The accepted frontend design is plain white pages with visible navigation and controls. ADR-0003 records the separate login and rolling viewing policies.

## Local setup

Use the repository Python environment and existing PostgreSQL configuration. Apply migrations explicitly with `.\venv\Scripts\python.exe -m alembic upgrade head`, then start the backend with `.\venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000`. In `frontend`, run `npm run dev` and open the Vite URL. The Vite `/api` proxy forwards requests to port 8000; browser requests and cookies use the frontend origin. Production hosting must provide an equivalent `/api` reverse proxy.

`AUTH_PUBLIC_URL` must match the frontend origin used for email links. Use that same origin throughout local testing. Authentication requires `AUTH_THROTTLE_KEY` to contain deployment-managed random secret material of at least 32 bytes; never put this value in frontend configuration. Production uses HTTPS and the configured production email provider.

Create an account, then open the development verification link printed in the backend terminal. No real development email is sent. Password-reset and proposed email-change links use the same development mechanism. Production providers never print those links. Open links in the same frontend deployment; tokens are carried in the URL fragment.

If only HTTP access lines appear, `422` means the submitted form was invalid and no email was generated. `202` is a generic acknowledgement, not proof of a new account or email delivery: a duplicate email or username also returns 202 without sending a new link. For an existing unverified account, use Resend verification with its email address. A verified account does not receive another verification email. Look in the terminal belonging to the process actually listening on port 8000, not the Vite terminal; stop any older backend before starting a replacement. Development links are warnings written to standard error, so capture stderr as well if redirecting output.

## Browser behavior

Visitors see login and create-account options. Authenticated navigation exposes Library, Upload and Account. Cookies carry the session; the browser keeps the CSRF token in memory. Expiry returns the user to login with the protected destination preserved.

Account controls use password confirmation for sensitive changes and explicit confirmation for deletion. Email change keeps the old address until verification. Password/email changes require fresh login. Deletion is recoverable for 30 days.

Storage quota and viewing allowance are separate. The library displays both. Upload preflight is advisory; the backend repeats its quota check. Playback uses a single account lease and reports active playback every five seconds. Pause and buffering stop consumption. Exhaustion blocks playback while retaining login. Browser reporting and already buffered media have the security limits documented in ADR-0003.

## Backend policy configuration

`plans.viewing_seconds` sets the plan allowance (initially 600). `users.viewing_seconds_override` optionally sets an individual allowance; NULL uses the plan. Both use integer seconds. Session policy uses `plans.idle_seconds` (604800) and `plans.absolute_seconds` (2592000). These are administrator-managed database policies; no public endpoint lets users increase their own allowance. A rolling-window query uses the account/time index introduced by revision `0006_viewing_window_index`.

## Verification commands

Run `npm test`, `npm run lint`, and `npm run build` in `frontend`. Frontend tests exercise the request boundary, React forms and protected redirects, and serialized playback reports. Backend integration tests use isolated PostgreSQL schemas and local storage; run `.\venv\Scripts\python.exe -m pytest -q` from the repository root. Live-browser checks verify public account navigation and unauthenticated library redirection; they do not substitute for a complete manual authenticated playback test.

Verified 2026-12-14: backend full suite 248 passed; `WATCHCOVE_REQUIRE_DB=1` full suite 248 passed. Frontend `npm test` 11 passed; lint and production build passed. `alembic check` reports no new upgrade operations after explicitly applying revisions 0004–0006 to the local database. `git diff --check` passed. The backend suite reports the existing Starlette/httpx deprecation warning. A paused player with under five seconds remaining may need Start playback again when its short lease expires; it does not consume paused time. Changes remain uncommitted.
