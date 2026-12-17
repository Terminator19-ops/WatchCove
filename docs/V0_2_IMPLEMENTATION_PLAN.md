# WatchCove v0.2 | Private watch parties

Planning handoff, 16 December 2026. The owner approved the product decisions and deployment order through Q50. This is a specification only. No implementation, provisioning, purchase, migration or deployment was requested in the planning session. Wait for an explicit start request. When authorized, begin with step 1.
`
## Outcome and constraints

Two signed-in people on different networks watch one privately owned video together. The host chooses the video and controls a server-maintained timeline. Each browser independently streams from WatchCove. The viewer never receives ownership or library access. Preserve existing solo playback.

Use a participant collection with configurable capacity, initially **two including the host**. Larger groups will require bandwidth, admission and buffering tests. Never hard-code a second user column. Keep one active room per account across devices for this release.

Read [the glossary](../GLOSSARY.md), [room decisions](adr/0004-private-watch-parties.md), [viewing policy](adr/0003-viewing-allowance-and-browser-accounts.md), [browser account notes](FRONTEND_ACCOUNTS.md) and [local setup](LOCAL_SETUP.md). The repository's V1 and V1.7 labels refer to earlier work. Use the owner's v0.2 label for this milestone. ADR-0003 supersedes the short session durations still mentioned in earlier docs and the glossary.

## Required delivery order

Complete and record evidence for each step before advancing. The first five steps prove the existing app works online. **Do not start room implementation until step 5 passes.**

| Step | Work | Exit check |
|---|---|---|
| 1 | Prepare the current app for deployment. Inspect working tree, runtime requirements, production configuration, email and tester restrictions. Run baseline checks below. | Known failures recorded, secrets excluded, isolated staging configuration ready. |
| 2 | Package with Docker Compose. Build React assets, serve through Caddy, run FastAPI with FFmpeg and FFprobe, and persist PostgreSQL and media separately. | Local production-like smoke test passes including restart, deep links, upload and seeking. |
| 3 | Verify Azure subscription, remaining credits, Central India quota, exact price and storage costs. Provision the approved VM, networking, disk, DNS, shutdown schedule and backups when authorized. | Cost estimate fits budget, HTTPS hostname resolves, persistent mounts verified. |
| 4 | Deploy the existing app to private staging. Apply migrations explicitly, validate schema, configure SMTP, restrict registration and check persistence. | Approved testers can verify accounts and sign in. Unapproved registrations fail. |
| 5 | Test two computers with separate accounts and networks, such as home Wi-Fi and mobile data. | Both can upload, list, play and seek their own media. Cross-account access fails. Data survives deallocation and restart. |
| 6 | Build temporary rooms, invites, approval, membership, capacity, blocking and lifecycle rules. | Admission races, access boundaries, seat reservation and expiry pass tests. |
| 7 | Add authenticated WebSockets for presence, room snapshots and host commands. | Both browsers see consistent membership. Invalid commands fail. Reconnect restores the correct state. |
| 8 | Integrate room viewing grants, the shared player, server timeline, readiness, drift correction and accounting. Add speed choices once 1x works. | Two local clients follow host actions. Solo playback still works. |
| 9 | Deploy room changes to staging and run the two-network watch test below. | Record actual drift, stalls, recovery and resource use for at least 30 minutes. |
| 10 | Complete privacy, authorization, concurrency, reliability and regression checks. | Record pass/fail evidence, unresolved risks and tuning changes before declaring v0.2 complete. |

## Staging infrastructure

- Azure Central India, Ubuntu Linux, one burstable x64 VM with 2 vCPUs and 4 GiB RAM. Prefer `Standard_B2als_v2` (AMD) if available and cheaper, otherwise `Standard_B2ls_v2` (Intel). Confirm the exact SKU in the portal. `B2ats_v2` and `B2ts_v2` have only 1 GiB each. Separate VMs do not pool memory.
- Owner has Azure for Students and reports paid credit consumption. Assume billable resources. Budget INR 500–1,000 monthly, roughly three hours daily or 90 hours per 30 days. Estimate 90 times the subscription hourly rate plus OS disk, data disk, IP, traffic, backups, DNS and taxes. Check remaining credit and expiry. Set alerts, schedule daily deallocation (midnight IST proposed), and verify Stopped (Deallocated). Storage and networking can still cost money. A 5 Mbps video watched by two people transfers about 4.5 GB per hour before retries.
- Keep local development PostgreSQL and media independent. Run a fresh staging PostgreSQL instance on the VM with a persistent volume. No Azure SQL migration or paid Flexible Server. The owner saw a USD 302/month managed PostgreSQL quote. Azure SQL's free offer uses a different engine. WatchCove uses psycopg, PostgreSQL UUID migrations and PostgreSQL conflict handling in login throttling.
- Use a dedicated 32 GiB managed media disk. Mount persistently before app startup and fail safely if absent. Keep database data outside disposable containers. Back up database and media independently of the VM and test restoration. Monitor aggregate disk space alongside individual plan quotas.
- Use a provider HTTPS hostname if available, otherwise a staging subdomain of the owner's .tech domain. Exact hostname and DNS ownership remain unverified. Caddy terminates TLS, serves the production SPA with deep-link fallback and proxies same-origin `/api` requests, stripping that prefix as Vite does. Route WebSocket upgrades before the SPA fallback. Preserve Range and partial responses. Check upload limits and timeouts end to end.
- Restrict registration to approved testers on the server. Expose HTTPS, HTTP as needed for redirects/certificates and restricted administrative access. Keep PostgreSQL and the app port private. Never put credentials, invite secrets, session cookies or email links in the repo or diagnostic output.
- Use `ENVIRONMENT=production`, `DATABASE_URL` for PostgreSQL, absolute `MEDIA_STORAGE_ROOT` outside the repo, `AUTH_PUBLIC_URL` matching the HTTPS origin, and an independent random `AUTH_THROTTLE_KEY` of at least 32 bytes. Configure `EMAIL_PROVIDER=smtp`, `EMAIL_FROM`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY`, `SMTP_USERNAME` and `SMTP_PASSWORD` as required. Verify secure HttpOnly cookies, CSRF handling and verification/reset links. Keep secrets server-side.
- Verify the actual deployment hostname, SMTP credentials, tester list, subscription rates and resource permissions at deployment time. No provider, domain name or resource ID beyond these decisions is implied.

## Room experience

1. Offer **Create Room** for an empty room and **Watch Together** on each library video for a preselected room. Preserve **Play** for solo use. Generate a name such as “Aditya’s Watch Party” from the host username. No custom naming yet.
2. Show a copyable invitation link and a manually entered room code such as `K7MX-9PQT`. Both expire, require authentication and submit a request for host approval. Rate-limit attempts. Use unpredictable credentials. Regeneration invalidates old credentials and preserves admitted members. Expire all credentials at closure. Exact lifetime and rate limits are tuning choices.
3. The host accepts or declines by username. Pending requests grant no stream or room controls. Check capacity and account membership atomically at acceptance. Count reserved seats. Show usernames, host badge, participant count and connection indicators. Hide email, quota, other account details, library contents and original filenames.
4. Confirm before switching rooms. Warn a host that switching ends their current room. Explicit viewer departure frees the seat. A deliberate host exit ends the room. Treat transient connection loss separately.
5. Removing a viewer ends current viewing authorization immediately. Then ask “Block this person from requesting access to this room again?” **Yes** blocks that account for this room's lifetime, even after invite rotation. **No** permits a fresh request requiring approval. Use immutable account IDs for decisions.
6. The host can watch while alone. Admission keeps the host's existing player mounted, with the same media, position, settings, controls and fullscreen state. Coordinate readiness at the current position. Never restart the movie just because someone joined.
7. Only the host selects from their own library, plays, pauses, seeks and changes shared speed. Confirm switching away from a playing video. Keep browsing private. Viewers see the selected display title and playback information. Confirm stopping presentation before deleting selected media. Invalidate old grants and keep the room open. At natural end allow replay or another selection.
8. Reuse one player for solo, host and viewer modes. Volume, mute, fullscreen and available subtitles are personal. Viewers can stop watching or leave without controlling the shared timeline. Replace or constrain native shared controls for viewers. Handle autoplay denial with a local readiness gesture.

## Networking and state

Use HTTPS REST for room management and media, secure WebSockets for control and presence. No peer-to-peer upload or video bytes over WebSockets. The following implementation details are suggested contracts. Adapt names to the repository.

- Start with one FastAPI worker and in-memory temporary rooms. A backend restart ends rooms and invalidates their invites and grants. Persist accounts, usage and stored media. Separate serializable room state and transitions from socket objects so later recovery can restore membership and timeline. Do not add Redis, multiple workers or durable room tables for this release.
- Track room ID, host ID, capacity, members, pending requests, blocks, invitation expiry, disconnect deadlines, last activity, selected media, timeline revision, position, server reference time, shared rate, play intent, pause reason and readiness per member. Distinguish membership from live presence. A reserved seat is disconnected.
- Suggested HTTP operations include create, resolve/request invite, approve/decline, rotate, remove, block, leave, end, fetch state, start room playback and stream the current selection. Keep the ordinary owner-only stream intact. A room stream should derive the selected media from authorized room state.
- Authenticate the socket with the existing session, validate allowed origins, authorize each command server-side, validate payloads and bound message rates. Preserve CSRF protection for HTTP mutations. Check session revocation and expiry throughout the connection. Reject stale requests, forged host commands and messages from previous connections.
- On connect or reconnect send a complete authorized snapshot. Clients send readiness, buffering, clock probes and host commands. The server validates and broadcasts ordered state changes with increasing revisions. Ignore stale events and readiness for prior selections or seeks. Recover missed changes with a fresh snapshot. Serialize competing transitions per room.

## Synchronization and interruption policy

The server owns the timeline for both players. Estimate server time with periodic round-trip samples. At each command anchor position and time together. While playing, expected media seconds equal anchor position plus elapsed server seconds times shared speed. Freeze position while paused and clamp to media duration. On speed change first settle elapsed time at the previous rate.

- Coordinate readiness on start, admission, switching and seeking. Resume together only when ready and the host intended playback. A manual pause overrides every automatic resume. Keep loading state separate from play intent.
- Shared speeds are 0.5x, 0.75x, 1x, 1.25x, 1.5x and 2x. Temporary correction is local and relative to the selected speed. Restore that speed after convergence. Do not echo corrections as host commands.
- Initial tuning targets below apply to playable media. Measure drift separately from time spent stalled. Avoid speeding up a player that lacks buffered data.

| Absolute drift | Behind | Ahead |
|---|---|---|
| Under 100 ms | No correction | No correction |
| 100 to under 250 ms | Rate × 1.02 | Rate × 0.98 |
| 250 through 500 ms | Rate × 1.05 | Rate × 0.95 |
| Over 500 ms | Seek to expected position | Seek to expected position |

| Event | Required behavior |
|---|---|
| Brief stall | Allow recovery under 500 ms. Monitor from 500 ms to one second. |
| Sustained buffering | Pause together after one second. Offer the host an option to continue after 15 seconds. Otherwise resume when ready if play intent remains active. |
| Either participant disconnects | Pause and reserve their place for 60 seconds. Restore authenticated membership and resynchronize on timely return. |
| Host timeout | End room and revoke room access. |
| Viewer timeout | Release seat. Host may continue or invite someone else. |
| Idle room | Warn at 25 minutes and close at 30. Active playback prevents expiry. Deliberate interaction resets the timer. Heartbeats do not. |
| Explicit end or process restart | End room immediately. Clear playback authority and reject old credentials. |

Show a steady green dot for synchronized, slowly blinking green for catching up, steady yellow for buffering and steady red for disconnected. Provide text equivalents and reduced-motion behavior. Development diagnostics should show role, participant count, socket state, round-trip latency, drift, buffer ahead, rate and correction. Never display invitation credentials in diagnostics.

## Private media and accounting

- Existing ownership checks occur at playback creation and again on the stream route. Preserve both for solo use. Add a distinct room authorization path with a participant-specific lease bound to account, room and current selection. Keep one active playback lease per account. A room grant cannot be replayed against the owner's personal route.
- Check authenticated account, live membership, room state, host ownership, current selection and lease on every media request including byte ranges. Stop ongoing delivery promptly on revocation where feasible. Bound long responses so removal cannot leave an unrestricted download open. Already delivered bytes cannot be recalled. This is access control, not DRM.
- Store one copy against the owner's storage quota. Never insert media into the viewer's library. Each account independently consumes elapsed playing time across solo and room use over the preceding seven days. Ten seconds at 2x consumes ten seconds. Exclude pauses, buffering and waiting.
- Existing initial allowance is 600 seconds via `plans.viewing_seconds` with optional `users.viewing_seconds_override`. Browser reports arrive about every five seconds. Preserve short lease expiry, serialized accounting and server enforcement. Report transitions promptly. Allow recovery from expired leases only after reauthorization. Browser reports cannot prove actual viewing.
- Warn privately at one minute remaining. Viewer exhaustion stops their playback and permits the host to continue. Host exhaustion ends the room. Login remains separate. Test with dedicated staging overrides sufficient for the 30-minute run and restore them afterward.

## Code and verification map

| Area | Existing entry points |
|---|---|
| Configuration and identity | `backend/config.py`, `backend/auth_http.py`, `backend/auth_sessions.py`, `backend/auth_routes.py`, `backend/auth_email.py` |
| Upload, storage and stream | `backend/main.py`, `backend/storage.py`, `backend/playback.py` |
| Persistence | `backend/db.py`, `backend/models.py`, `backend/preflight.py`, `migrations/versions/` |
| Browser | `frontend/src/App.jsx`, `frontend/src/pages/librarypage.jsx`, `frontend/src/pages/playerpage.jsx`, `frontend/src/api.js`, `frontend/src/auth.jsx`, `frontend/src/playback-client.js`, `frontend/vite.config.js` |
| Regression coverage | `tests/test_private_media.py`, `tests/test_playback.py`, `tests/test_upload.py`, `tests/test_auth_sessions.py`, `frontend/src/playback-client.test.js` |

Inspect `git status --short` first. The handoff workspace contains pre-existing modified and untracked application files. Preserve them and ensure the intended deployment includes required untracked modules and migrations without secrets or local data.

Run these checks during implementation against isolated development/test resources. For staging, back up first and deliberately target the staging environment before migrating. Preflight checks connectivity only. Verify migration head separately.

```powershell
.\venv\Scripts\python.exe -m backend.preflight
.\venv\Scripts\python.exe -m alembic current
.\venv\Scripts\python.exe -m alembic upgrade head
.\venv\Scripts\python.exe -m alembic check
$env:WATCHCOVE_REQUIRE_DB = "1"
.\venv\Scripts\python.exe -m pytest -q
Push-Location frontend
npm test
npm run lint
npm run build
Pop-Location
git diff --check
```

## Acceptance checklist

- [ ] Baseline and final backend tests with PostgreSQL, frontend tests, lint, production build and migration checks pass. Record skipped tests and existing failures.
- [ ] Verify separate accounts on different networks, including verification/reset, private uploads, quota limits, partial streams, seeking and persistence after deallocation. Confirm neither participant's computer serves the other's video.
- [ ] Exercise empty and preselected rooms, invite link/code, expiration, regeneration, decline, concurrent approvals, full room, username change, switching, removal with both block choices and reconnection races.
- [ ] Reject anonymous, unapproved, removed, blocked and expired access. Test direct media IDs, forged commands, old leases after selection changes, concurrent solo playback, logout and account deletion. Verify no library or filename leaks.
- [ ] Run at least 30 minutes across two networks. Target sustained absolute drift below 250 ms under normal playback. Record drift distribution, exceptions, buffering, reconnect time, CPU, memory, bandwidth and disk. Exercise every speed, rapid seeks, late join, manual pause during recovery, local settings and end-of-video behavior.
- [ ] Simulate stalls and both disconnect roles inside and outside the grace window. Test idle warning and closure, backend restart and automatic deallocation. Verify accounting for waits, speed changes, low balances and exhaustion separately for each role.
- [ ] Confirm rollback and restore procedure before retaining valuable media. Report costs from actual subscription usage and deallocate test resources after the session.

## Deferred work

After synchronization passes, evaluate private Azure Blob Storage with range support and revocable access. Later consider larger rooms, presenter delegation, host transfer, persistent room recovery, plan-based per-device concurrency and multi-worker coordination. Future chat, voice and video calls should require at least two actively connected participants. A lone host or reserved disconnected seat does not qualify. No chat, calling, public discovery, adaptive streaming or DRM work belongs in this milestone.
