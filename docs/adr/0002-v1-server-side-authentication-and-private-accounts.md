# V1 server-side authentication and private accounts

WatchCove will use PostgreSQL-backed server-side sessions and backend-enforced ownership for private accounts and media libraries. The browser will hold an opaque `session_id.session_secret` cookie; PostgreSQL stores only hashes of session secrets and CSRF tokens, enabling expiry, revocation, logout-all, and future plan-based session policies without putting credentials in browser storage. V1 uses verified email login, globally unique changeable usernames, Argon2id passwords, a recoverable 30-day account-deletion state, and provider-independent email flows. This keeps authentication replaceable and keeps future multi-device/pro-plan behavior in policy rather than in route-specific assumptions.

## Considered options

- Client-held JWTs were rejected for V1 because revocation and logout-all are less direct.
- Browser `localStorage` credentials were rejected because authentication material should not be script-readable.
- Immediate account deletion was rejected because users need a 30-day recovery window.

## V1.1 persistence decisions

Revision `0002_accounts` preserves owner UUIDs and assigns existing accounts an unverified UUID-based address under `watchcove.invalid`. Legacy accounts have a null password hash until a future credential flow provisions one. Username and email assignments trim whitespace and lowercase the value. PostgreSQL checks canonical form and enforces uniqueness across concurrent writes.

Plan rows hold editable policy defaults. Initial free and future pro storage allowances are 5 GiB and 50 GiB. The future pro row allows five sessions with 30-minute idle and 24-hour absolute lifetimes. Session counts and quota enforcement belong to later checkpoints.

Token writers must supply creation and expiry from the same clock reading. PostgreSQL checks the exact lifetime for each purpose. Future consumption must atomically update an unconsumed, unexpired row. Throttle writers will use a keyed digest of the canonical account identifier and IP, increment the failure count atomically, and apply progressive temporary delays after five failures with a roughly 30-minute cap. Audit rows retain only an event kind, timestamp and optional account reference.

## V1.2 authentication services

The V1.2 request explicitly rejects inactive accounts for normal access. This
supersedes the V1.1 assumption that inactivity was only a future classification.
Session issuance, credential authentication and request authentication require
an active account with verified email. Account recovery remains a future flow.

`backend/identity.py` is the canonical normalization boundary, including ORM
assignments. Usernames use ASCII letters, digits, underscores and hyphens with
a normalized length of 3–30 characters. PostgreSQL remains the uniqueness
authority. Passwords retain their exact characters and require at least 12.
`argon2-cffi==25.1.0` supplies Argon2id hashing and verification using its standard
PasswordHasher parameters. Missing credentials use a dummy hash verification.

### Session and transaction contract

`SessionService` accepts a synchronous SQLAlchemy session. The caller owns its
transaction and commits before delivering a newly issued cookie. Every lifecycle
operation locks the account row first. This serializes concurrent issuance,
refresh, regeneration and revocation. Issuance replaces the oldest active
sessions when needed to meet the current plan limit. Regeneration revokes the
old session and creates fresh credentials in the same transaction.

Expiry uses the earlier of the idle and absolute deadlines. Valid activity moves
the idle deadline forward within the absolute lifetime. Invalid secrets or CSRF
tokens cannot extend activity. When all sessions have ended, the account records
the latest ending time. Expiry records its actual deadline. Reconciliation runs
when the account is accessed and is also available through
`expire_user_sessions` for a future cleanup worker.

`authenticate_password` holds the throttle row lock through verification and
outcome recording, returning an account or `None`. Callers must commit either
outcome before returning an HTTP response. Raising an HTTP error inside that
transaction would roll back the failed-attempt counter and audit event.
`SessionService.resolve` similarly returns `None` for failed authentication so
the HTTP dependency can commit expiry bookkeeping before returning a generic 401.

### Browser boundary

`get_current_user` is the reusable FastAPI dependency for future protected routes.
It checks the cookie and requires a session-bound `X-CSRF-Token` for every method
except GET, HEAD and OPTIONS. Routes must use explicit response schemas when
serializing account data.

`GET /auth/csrf` returns the authenticated session's CSRF token with `no-store`.
The token is derived using HMAC-SHA256 keyed by the random session secret, with
a fixed CSRF-specific message. PostgreSQL stores only its SHA-256 digest. This
allows browser reloads and multiple tabs to obtain the same token without a
rotation race. Session regeneration produces a new token. The frontend can keep
the token in memory and send it in the header for subsequent mutations.

Cookie helpers always set HttpOnly and SameSite=Lax. Cookie expiration is bounded
by the session's absolute deadline. The environment configuration is as follows.

| Setting | Default and behavior |
| --- | --- |
| `ENVIRONMENT` | `development`, also accepts `test` and `production` |
| `AUTH_COOKIE_NAME` | `watchcove_session` |
| `AUTH_COOKIE_PATH` | `/` |
| `AUTH_COOKIE_DOMAIN` | Host-only when unset |
| `AUTH_COOKIE_SECURE` | `false` locally, always enforced in production |
| `AUTH_THROTTLE_KEY` | Deployment-managed random secret of at least 32 bytes, required by credential authentication |

Cookie deletion uses the same name, domain and path. The `__Host-` and `__Secure-`
prefix requirements are validated. Deployment must set `ENVIRONMENT=production`
for HTTPS cookies. All workers must share the same throttle key. Rotating it
starts a fresh throttle namespace.

### Throttle policy

The key is an HMAC of canonical email and canonical connection IP. IPv4-mapped
IPv6 addresses normalize to IPv4. The caller supplies the trusted connection IP,
with proxy trust configured before accepting forwarded addresses. Raw account/IP
pairs are absent from throttle and audit records.

The fifth failure starts a 30-second delay. Subsequent counted failures double
the delay up to 30 minutes. Blocked retries leave the deadline intact and skip
password verification. Success resets the count. Thirty minutes since the last
counted failure also resets the count and block. Short delay expiration permits
another attempt while retaining the escalation level. PostgreSQL upsert and row
locking protect the first-attempt race and concurrent increments.

Security events record successful and failed credential checks and session
revocations. Event records contain only their kind, timestamp and account ID
when known. A blocked retry adds no further event.

The password implementation follows the library's documented high-level API.
[Argon2-cffi password hashing documentation](https://argon2-cffi.readthedocs.io/en/stable/howto.html)

## V1.4 account lifecycle decisions

Authenticated account mutations revalidate the cookie and CSRF in their own
transaction while holding the account row lock. This closes the gap between an
authentication dependency and credential changes or revocation by another request.

Email changes use account_tokens with purpose email_change and a proposed email.
The login address remains authoritative until verification. PostgreSQL uniqueness
arbitrates simultaneous claims at completion. Proposed addresses carry a 24-hour
token lifetime and are never returned in profile responses. Password confirmation
is required to initiate the change.

Account deletion keeps the identity and media for 30 days. Recovery requires
verified-email credentials inside that deadline and uses the existing throttle.
Every credential transition invalidates outstanding tokens and sessions before
a fresh login or recovery session.
