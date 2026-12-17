# WatchCove v0.2 implementation prompts

Send the six fenced prompts in order, one at a time. Each works in a fresh agent session with the same checkout. The [implementation plan](V0_2_IMPLEMENTATION_PLAN.md) contains the full requirements. This file only divides the work.

| Prompt | Steps | Stop after |
|---|---|---|
| 1 | 1–2 | Local staging rehearsal |
| 2 | 3–4 | Private Azure deployment |
| 3 | 5 | Two-network solo playback proof |
| 4 | 6–7 | Room membership and live state |
| 5 | 8 | Synchronized playback locally |
| 6 | 9–10 | Staging trial and release decision |

Each agent records evidence in `docs/V0_2_PROGRESS.md`. Keep that file with the checkout when switching agents. If a step is blocked, provide the missing access or test results and resend the same prompt. The agent should resume from verified progress. **Do not send prompt 4 until step 5 passes.**

For prompts 2, 3 and 6, arrange access to the staging environment. Prompts 3 and 6 also need two computers on separate networks and two approved accounts. Supply credentials through secure local configuration, never in the prompts.

## Prompt 1 — Prepare and package the current app

```text
Implement only WatchCove v0.2 steps 1–2. Read docs/V0_2_IMPLEMENTATION_PLAN.md in full first. This prompt authorizes starting the listed work. Preserve unrelated changes and keep secrets out of logs and documentation.

Create docs/V0_2_PROGRESS.md if missing. Resume verified work without repeating completed operations. Follow the plan in order. For each step record PASS, FAIL or BLOCKED, changed files, checks run, actual results and the next action in that progress file. If a required check fails or cannot run, resolve what you can within scope and stop before the next step. Report any missing access or evidence.

Step 1. Inspect git status, repository instructions, the linked setup and account docs, and actual runtime dependencies. Run the plan's backend and frontend baseline checks against isolated local resources. Confirm the database target before migrations. Record pre-existing failures separately. Prepare production configuration with placeholder values, secret exclusions, SMTP and server-enforced tester registration restrictions. Check approved and rejected registration and preserve local development behavior. Document configuration and recovery steps. Advance only once the step 1 exit check passes.

Step 2. Package the current app with Docker Compose. Serve built React assets and SPA deep links through Caddy. Strip /api as Vite does, preserve Range responses and allow future WebSocket upgrades. Run FastAPI with FFmpeg and FFprobe, PostgreSQL on a private network and separate persistent database and media mounts. Prevent silent writes to the wrong disk. Test from a clean local environment with isolated data. Verify migrations, sign-in, deep links, uploads, seeking, private access and persistence after restart. Provide reproducible startup, shutdown and recovery commands. Stop before Azure provisioning.
```

## Prompt 2 — Provision Azure and deploy private staging

```text
Implement only WatchCove v0.2 steps 3–4. Read docs/V0_2_IMPLEMENTATION_PLAN.md in full first. This prompt authorizes starting the listed work. Preserve unrelated changes and keep secrets out of logs and documentation.

Read docs/V0_2_PROGRESS.md and verify prior steps passed before starting. Resume verified work without repeating completed operations. Follow the plan in order. For each step record PASS, FAIL or BLOCKED, changed files, checks run, actual results and the next action in that progress file. If a required check fails or cannot run, resolve what you can within scope and stop before the next step. Report any missing access or evidence.

Step 3. Verify the target subscription, remaining credits, Central India availability and live prices. Estimate 90 monthly compute hours plus persistent costs against INR 500–1,000. Prefer B2als_v2 or use B2ls_v2 as specified. Show the proposed resources and estimate before incurring charges. Obtain explicit authorization for billable provisioning or DNS changes if not already granted. Reuse verified resources on retries. Configure the Ubuntu VM, restricted networking, 32 GiB managed media disk, persistent mounts, backups, cost alerts, scheduled deallocation and staging hostname. Verify resolution and mounts before advancing.

Step 4. Deploy the step 2 build to private staging. Keep local accounts, media and secrets separate. Use self-hosted PostgreSQL, Caddy HTTPS and production SMTP. Back up existing data before migrations, apply Alembic explicitly and verify the schema and application health. Test registration restrictions, verification, reset, sign-in, secure cookies and persistence. Record the deployed revision or build identifier, rollback procedure and startup/deallocation instructions. Stop before the cross-network trial. Report the actual VM power state and avoid idle charges.
```

## Prompt 3 — Prove the existing app works over the internet

```text
Implement only WatchCove v0.2 step 5. Read docs/V0_2_IMPLEMENTATION_PLAN.md in full first. This prompt authorizes starting the listed work. Preserve unrelated changes and keep secrets out of logs and documentation.

Read docs/V0_2_PROGRESS.md and verify prior steps passed before starting. Resume verified work without repeating completed operations. Follow the plan in order. For each step record PASS, FAIL or BLOCKED, changed files, checks run, actual results and the next action in that progress file. If a required check fails or cannot run, resolve what you can within scope and stop before the next step. Report any missing access or evidence.

Start the approved staging environment and verify the expected build. Run the existing solo experience on two actual computers with different networks and distinct approved accounts. If you cannot operate both, give the testers a short synchronized checklist and wait for their results. Two tabs, simulated latency or local automated tests alone cannot pass this step.

For each account verify authentication, upload, listing, playback, seeking and storage quota behavior. Check that each account is denied the other's media and stream requests. Confirm playback comes from staging. Coordinate a safe VM deallocation and restart, then verify both accounts' files and database records survive. Record anonymized device/network descriptions, build, results and observed failures. Fix in-scope defects and repeat affected checks. Deallocate after testing. Explicitly state whether step 5 passed. Stop without writing room code even if it passed.
```

## Prompt 4 — Build rooms and real-time coordination

```text
Implement only WatchCove v0.2 steps 6–7. Read docs/V0_2_IMPLEMENTATION_PLAN.md in full first. This prompt authorizes starting the listed work. Preserve unrelated changes and keep secrets out of logs and documentation.

Read docs/V0_2_PROGRESS.md and verify prior steps passed before starting. Resume verified work without repeating completed operations. Follow the plan in order. For each step record PASS, FAIL or BLOCKED, changed files, checks run, actual results and the next action in that progress file. If a required check fails or cannot run, resolve what you can within scope and stop before the next step. Report any missing access or evidence.

Step 6. Require recorded proof that step 5 passed. Implement the room experience in the plan, including empty and preselected creation, generated names, links and codes, approval, rotation, expiration, rate limits, usernames and participant count. Use one worker and temporary in-memory rooms with state transitions separate from live connections. Enforce configurable capacity of two including the host, atomic admission, one room per account, switch confirmation, removal, optional room-only blocking, seat reservations, departure, idle expiry and closure. Test races, expired credentials, access boundaries, block choices and timers before advancing.

Step 7. Implement authenticated WebSockets, origin checks, session expiry and revocation, role checks, message validation and rate limits. Add live presence, ordered snapshots, revision handling, host commands and reconnect recovery. Keep pending applicants outside authorized room state. Exercise stale messages, two browser clients, simultaneous joins, viewer commands, reconnects inside and outside 60 seconds and process restart. Record the actual HTTP and WebSocket contracts for the player work. Stop before room streaming and player integration.
```

## Prompt 5 — Integrate authorized synchronized playback

```text
Implement only WatchCove v0.2 step 8. Read docs/V0_2_IMPLEMENTATION_PLAN.md in full first. This prompt authorizes starting the listed work. Preserve unrelated changes and keep secrets out of logs and documentation.

Read docs/V0_2_PROGRESS.md and verify prior steps passed before starting. Resume verified work without repeating completed operations. Follow the plan in order. For each step record PASS, FAIL or BLOCKED, changed files, checks run, actual results and the next action in that progress file. If a required check fails or cannot run, resolve what you can within scope and stop before the next step. Report any missing access or evidence.

Use the step 7 contracts. Preserve both existing owner checks for solo playback. Add room-scoped, participant-specific grants for the current selection. Enforce active membership, ownership, lease and selection on every range request. Revoke promptly on removal, switch, deletion, closure or logout. Preserve one lease per account and independent rolling usage, warnings and exhaustion behavior. Test direct URLs, stale grants, concurrent solo use and paused or buffering time.

Reuse one player for solo, host and viewer modes. Preserve the host's mounted player and settings on admission. Keep library browsing private. Implement host-only controls, personal controls, readiness, late joining, autoplay recovery, end-of-video behavior and confirmation for switching or deleting playing media.

First prove 1x playback with two local clients. Implement the server clock and revisioned timeline, drift thresholds, buffering and reconnect rules exactly as specified. Test manual pause during recovery. Then add all shared speeds and relative corrections. Include the four specified accessible status indicators, reduced motion and development diagnostics. Use deterministic timing tests and real browser checks. Verify solo regressions, report measured behavior and stop before staging deployment.
```

## Prompt 6 — Run the staging trial and assess release readiness

```text
Implement only WatchCove v0.2 steps 9–10. Read docs/V0_2_IMPLEMENTATION_PLAN.md in full first. This prompt authorizes starting the listed work. Preserve unrelated changes and keep secrets out of logs and documentation.

Read docs/V0_2_PROGRESS.md and verify prior steps passed before starting. Resume verified work without repeating completed operations. Follow the plan in order. For each step record PASS, FAIL or BLOCKED, changed files, checks run, actual results and the next action in that progress file. If a required check fails or cannot run, resolve what you can within scope and stop before the next step. Report any missing access or evidence.

Step 9. Verify the approved staging target, backup and rollback path. Deploy the tested room build. Give two dedicated test accounts enough allowance for the trial, record previous settings and restore them afterward. Run at least 30 minutes on two computers across separate networks. Coordinate with human testers if needed. Record actual duration, build, drift distribution, time above the 250 ms target, stalls, reconnect times, CPU, memory, bandwidth and disk. Exercise all speeds, seeks, late joins, network disruption and recovery. Separate normal playback from intentional interruptions. Fix and retest failures before advancing. Never substitute estimates for measurements.

Step 10. Map every acceptance checklist item in the plan to evidence. Run complete backend tests with PostgreSQL required, frontend tests, lint, production build, migration checks and diff checks. Exercise privacy, forged commands, concurrency, expiry, revocation, accounting, restarts, backup restoration in isolation and rollback. Re-run affected staging checks after fixes and identify the final tested build. Restore test overrides and deallocate staging after testing, including on a blocked run. Report actual costs where available, unresolved risks, tuning changes and a release verdict. Leave unverified items open. Stop before public release or deferred features.
```
