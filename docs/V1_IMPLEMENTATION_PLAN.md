# WatchCove V1 implementation plan

This plan covers user accounts, authentication, and private media libraries. It does not add watch rooms, synchronized playback, WebRTC, HLS, cloud storage, or social features.

## Agreed V1 behavior

- Registration requires a canonical email and globally unique username.
- Email verification is required before normal login.
- Passwords use Argon2id.
- Login uses PostgreSQL-backed server-side sessions in an opaque `session_id.session_secret` cookie.
- Session secrets and CSRF tokens are stored only as hashes.
- Cookies are `HttpOnly`; production cookies are `Secure` and use `SameSite=Lax`.
- State-changing requests require a session-bound `X-CSRF-Token`.
- Free defaults: one active session, five-minute idle timeout, ten-minute absolute lifetime.
- Plan policies are configurable; a future pro plan may allow multiple sessions and different limits.
- Password changes, email changes, resets, and account recovery revoke existing sessions.
- Usernames are normalized, globally unique, changeable, and reserved through pending deletion.
- Account statuses are `active`, `inactive` (future inactivity classification), and `pending_deletion`.
- Account deletion is recoverable for 30 days, then permanently removes metadata and files through retryable cleanup.
- Individual media deletion is immediate and reclaims quota.
- Media remains private; every operation requires authentication and ownership verification.
- Storage quota is plan-based and represented in integer bytes.
- A quota preflight improves UI feedback, but the upload endpoint performs authoritative atomic enforcement.
- Verification and reset email delivery use a provider-independent interface. Development logs links locally; production providers are environment-configured and never log links.
- Verification tokens last 24 hours; password-reset tokens last 15 minutes. Both are single-use and stored only as hashes.
- Authentication events have a minimal audit trail. Failed login protection uses progressive throttling by account/IP combination, not permanent account lockout.

## Suggested implementation sequence

### V1.1 — Domain and schema

Add account fields and migrations for canonical email, username, password hash, account status, plan, `last_session_ended_at`, verification state, and deletion deadline. Preserve the existing immutable user ID and media ownership relationship.

Add session records with user association, secret/CSRF hashes, creation and expiry timestamps, revocation state, and minimal device metadata. Add plan-policy data for session limits, idle/absolute lifetimes, and byte quotas.

### V1.2 — Authentication primitives

Implement Argon2id password handling, email/username normalization, opaque cookie parsing, session lookup, expiry, revocation, session regeneration, CSRF validation, and generic authentication errors.

Implement database-backed login throttling and minimal security-event recording.

### V1.3 — Email flows

Implement registration, verification, resend verification, login, logout, current-user lookup, and password reset request/consume. Use development-only link logging and a production provider interface. The requested V1.3 checkpoint covers these core flows. Password and email changes belong to later account-settings work.

### V1.4 — Account and session management

Implement current-user/profile endpoints, username changes, session listing, individual revocation, logout-all, account deletion request, recovery, and explicit password-confirmed deletion actions.

### V1.5 — Private library and quota enforcement

Replace the V0 development-user assumption with the authenticated user from the session. Scope list, stream, upload, rename, and delete operations by owner. Add title support, newest-first ordering, quota usage, quota preflight, atomic upload enforcement, and immediate media deletion.

### V1.6 — Lifecycle cleanup and verification

Add retryable scheduled cleanup for expired pending-deletion accounts and expired unverified registrations. Verify that failed cleanup preserves retry state and that pending-deletion media continues counting toward quota.

## Acceptance scenarios

1. User A registers, verifies email, logs in, and sees an empty private library.
2. User A uploads, renames, streams, and deletes owned media.
3. User B registers and cannot list, stream, rename, or delete User A’s media, including by changing media IDs in direct requests.
4. Unverified accounts cannot log in normally; expired verification reservations are released.
5. Logout, expiry, password changes, email changes, reset, and revocation invalidate old sessions.
6. Free-plan session limits and five-/ten-minute timeouts are enforced from policy data.
7. Quota preflight can reject an obviously oversized selection before upload, while the backend still enforces actual bytes atomically.
8. Account deletion enters `pending_deletion`, revokes sessions, preserves data for 30 days, supports recovery, and eventually retries physical cleanup until complete.
9. Development email links are never logged in production.

## Explicit non-goals

No friends, username search UI, invitations, watch rooms, synchronized playback, chat, WebRTC, HLS, transcoding, cloud object storage, billing, or production email-provider integration is required for V1 itself.

### V1.1 implementation

Added account identity and lifecycle fields, editable plan policy rows, sessions,
single-use token state, minimal audit events, and persistent authentication
throttle state in revision 0002_accounts. The migration preserves media ownership
and supplies reserved legacy email identities. See ADR-0002 for policy defaults
and the credential transition. Authentication services are the V1.2 checkpoint.

### V1.2 implementation

Added Argon2id password helpers, canonical identity validation, transactional
session services, cookie helpers, FastAPI authentication/CSRF dependencies,
authenticated CSRF retrieval, PostgreSQL login throttling and minimal audit
recording. ADR-0002 documents the public service contracts and configuration.

The V1.2 request makes inactive accounts ineligible for normal access, alongside
pending-deletion and unverified accounts. Session limits are enforced by replacing
the oldest active sessions when issuing a new session. Plan policy remains in
PostgreSQL.

V1.3 connects these services to registration, verification, resend, login,
logout, current-user lookup and password reset, including email delivery.
Its handlers commit credential-attempt outcomes before returning generic
authentication errors. Media authorization integration belongs to V1.5.

Verification on 2026-12-13 completed with the following commands.

```powershell
.\venv\Scripts\python.exe -m pytest -q tests/test_auth_credentials.py tests/test_auth_sessions.py tests/test_auth_http.py tests/test_auth_throttle.py --tb=short
$env:WATCHCOVE_REQUIRE_DB="1"
.\venv\Scripts\python.exe -m pytest -q --basetemp=.pytest_cache/v1-2 --tb=short
.\venv\Scripts\python.exe -m pip check
.\venv\Scripts\python.exe -m alembic check
```

Results were 70 focused tests passed and 174 full-suite tests passed, with the
existing Starlette/httpx deprecation warning. Dependency checks passed and
Alembic reported no new upgrade operations. V1.2 changes remain uncommitted.

### V1.3 implementation

Implemented the core authentication REST flows in `backend/auth_routes.py`,
using the existing password, identity, session, cookie, CSRF and throttle services.
`backend/auth_flows.py` owns registration and single-use token transactions.
`backend/auth_email.py` defines the email-provider interface and development/SMTP
adapters. The existing V1.1 schema supports this checkpoint.

#### API behavior

Request bodies use JSON. Every new auth response is marked `Cache-Control:
no-store`. Input validation errors return 422 with
`{"detail":"Invalid authentication request"}`, excluding rejected input values.

| Method and path | Input | Success |
| --- | --- | --- |
| `POST /auth/register` | `email`, `username`, `password` | 202 generic acknowledgement |
| `POST /auth/verify-email` | `token` | 204, marks email verified and consumes outstanding verification tokens |
| `POST /auth/resend-verification` | `email` | 202 generic acknowledgement |
| `POST /auth/login` | `email`, `password` | 200, returns `user` and `csrf_token`, sets session cookie |
| `POST /auth/logout` | Session cookie and `X-CSRF-Token` header | 204, revokes current session and clears cookie |
| `GET /auth/me` | Session cookie | 200 account response |
| `POST /auth/password-reset/request` | `email` | 202 generic acknowledgement |
| `POST /auth/password-reset/complete` | `token`, `password` | 204, changes password, consumes reset tokens, revokes all sessions and clears cookie |
| `GET /auth/csrf` | Session cookie | Existing V1.2 endpoint returns `csrf_token` |

The account response contains `id` as UUID hex, `email`, `username`, `plan`, and
`email_verified`. Login returns this object under `user`. Password hashes,
session secrets and stored token digests are excluded from response schemas.

Registration, resend and reset-request acknowledgements have identical content
for eligible, duplicate, unknown and otherwise ineligible account cases.

```json
{"detail":"If the request is eligible, instructions will be sent by email."}
```

Unknown accounts, wrong passwords, unverified email, inactive/pending-deletion
status and login throttling return the same 401
`{"detail":"Authentication required"}`. Token completion returns 400
`{"detail":"Invalid or expired token"}` for an unknown, expired, consumed,
wrong-purpose or ineligible-account token. A successful verification requires a
separate login. A successful reset requires a fresh login with the new password.

Registration creates an active, unverified account on the free plan. Existing
email and username uniqueness constraints arbitrate concurrent registrations.
Duplicate requests preserve existing credentials and return the same 202.

Unverified registration identifiers are reserved until the latest verification
token expires, normally 24 hours after the most recent registration or resend.
When a new registration conflicts with an expired reservation, the transaction
can release an active, never-verified registration that has a registration audit
event and has no media or sessions. Legacy owners, verified accounts and accounts
with retained assets remain protected. Expired reservation cleanup on a schedule
belongs to V1.6.

Verification tokens last 24 hours and reset tokens last 15 minutes. Both are
cryptographically random and persisted only as SHA-256 digests. Account row locks
serialize token consumption with session lifecycle operations. A successful
completion consumes all outstanding tokens of its purpose. Resending or
requesting another reset leaves older links usable until completion or expiry.
Password replacement, reset-token consumption and all-session revocation commit
in one transaction. Rollback restores all three.

Login uses the trusted connection IP for the existing account/IP throttle.
Forwarding headers are accepted only through deployment-level proxy trust
configuration. Failed-attempt counters and audit events commit before returning
401. A successful login issues fresh session credentials under the plan policy.
Free accounts retain one active session. Logout requires the existing CSRF
dependency and records the last-session-ended time through the session service.

The public registration, login and token flows authenticate through their inputs.
Browser mutation requests with an Origin header must match the origin of
`AUTH_PUBLIC_URL`; cross-site Fetch Metadata requests receive 403. JSON clients
without browser origin headers can use the API directly. Authenticated logout
additionally requires the session-bound CSRF header.

#### Email delivery and client links

Email tasks are added after a successful database commit and run after the HTTP
response. Delivery failures emit a generic server error log and are recoverable
through resend/reset-request. This is in-process best-effort delivery. A worker
termination can lose a pending delivery, so clients can repeat those requests.

Development and test environments use the `watchcove.development_email` logger,
whose messages are explicitly marked `[DEVELOPMENT EMAIL]`. SMTP transport is
enabled only for production. Production requires explicit `EMAIL_PROVIDER=smtp`,
an HTTPS public URL and valid SMTP configuration. Selecting the development
provider in production fails closed. Provider exceptions are never included in
delivery logs. Missing provider configuration produces a generic 503 before
account lookup on email-request endpoints.

| Environment setting | Behavior |
| --- | --- |
| `ENVIRONMENT` | `development`, `test` or `production` |
| `AUTH_PUBLIC_URL` | Client base URL, defaults to `http://localhost:5173`; HTTPS required for production email |
| `EMAIL_PROVIDER` | Automatic development logger locally; explicit `smtp` in production |
| `EMAIL_FROM` | Sender email address for SMTP |
| `SMTP_HOST` | SMTP server hostname |
| `SMTP_PORT` | Defaults to 587 |
| `SMTP_SECURITY` | `starttls` by default, or `ssl` for implicit TLS, typically on port 465 |
| `SMTP_USERNAME`, `SMTP_PASSWORD` | Optional paired SMTP authentication credentials |
| `AUTH_THROTTLE_KEY` | Existing V1.2 deployment secret, required for login |

SMTP uses certificate-validated TLS and a ten-second network timeout. Authentication
logic depends only on `EmailProvider.send`, allowing another adapter to be selected
later. Tests exercise SMTP through a fake transport without sending real email.

Verification links have the form `AUTH_PUBLIC_URL/verify-email#token=...` and
reset links use `AUTH_PUBLIC_URL/reset-password#token=...`. The client reads the
fragment and submits the token in the corresponding POST body. Fragments keep
tokens out of HTTP request paths and referrer headers. The current React client
still needs these link-consumer pages; this checkpoint implements the REST flows.

Email syntax validation uses `email-validator==2.3.0` with DNS checks disabled.
Canonical identity remains the existing trim-and-lowercase application rule.
SMTP uses Python's standard library. [Email-validator documentation](https://pypi.org/project/email-validator/)
[Python SMTP documentation](https://docs.python.org/3/library/smtplib.html)

#### V1.3 verification

Verified on 2026-12-13 with the following commands.

```powershell
.\venv\Scripts\python.exe -m pytest -q tests -k auth --tb=short
.\venv\Scripts\python.exe -m pytest -q --basetemp=.pytest_cache/v1-3 --tb=short
$env:WATCHCOVE_REQUIRE_DB="1"
.\venv\Scripts\python.exe -m pytest -q --basetemp=.pytest_cache/v1-3-db --tb=short
.\venv\Scripts\python.exe -m pip check
.\venv\Scripts\python.exe -m alembic check
```

The focused run passed 116 tests, with 104 unrelated tests deselected. Both full
runs passed all 220 tests, including the database-required run. Each run reported
the existing Starlette/httpx deprecation warning. Dependency checks passed and
Alembic reported no schema drift.

Coverage includes concurrent duplicate registration, concurrent single-use token
consumption, expired reservations, preservation of retained media/session owners,
delivery failure recovery, failed-commit email suppression, reset rollback,
production cookie flags and production email-link logging prohibition. Alembic's
logging setup now preserves application loggers when schemas are migrated within
the test process.

The missing local `AUTH_THROTTLE_KEY` was generated in the ignored `.env` and its
successful configuration was verified without displaying the value. V1.3 changes
remain uncommitted.
