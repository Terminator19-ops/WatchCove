# V1.7 readiness review

Review scope: V0 checkpoint `9fc1521` through `6719cf5`, plus the uncommitted V1.3–V1.6 implementation. Commit `40f5cbf` removes local skills and is unrelated product housekeeping. Existing test temporary directories and pre-existing changes were preserved. The specifications are the V1 requests, implementation plan, glossary and ADR-0002.

## Findings

| Severity | Location at review start | Scenario and evidence | Minimal correction | Consequence if skipped |
| --- | --- | --- | --- | --- |
| P1 | backend/main.py:519; backend/storage.py:181 | A random quarantine filename lives only in request memory. Crash after rename or failed purge after metadata commit leaves files outside the cleanup path. | Persist or deterministically reconstruct deletion state and reconcile it explicitly. | Permanent loss of playback or retained private bytes after account cleanup. |
| P1 | backend/main.py:299 | A COMMIT succeeds on PostgreSQL but the client receives a connection error; unconditional compensation deletes the committed media file. | Resolve commit outcome before deleting storage; retain bytes when the outcome cannot be established. | A valid media record points to irretrievably deleted bytes. |
| P2 security | backend/auth_routes.py:167 | Re-login on pro issues a new session while the presented old session remains usable. | Revoke the authenticated predecessor before issuing its replacement. | A copied predecessor cookie survives login regeneration. |
| P2 security | backend/main.py:249 | Logout during video validation occurs after the dependency accepted the cookie; upload can still publish from detached authentication. | Revalidate the session inside the account-locked publishing transaction. | Revoked credentials can finish a new media write. |
| P1 | backend/main.py:519 | A delete commits but its acknowledgement fails; unconditional restoration brings back bytes after metadata removal. A regression reproduced the retained file with no media row. | Check committed metadata in a fresh locked transaction before restoring or purging; retain the journal if the outcome is unknown. | Orphaned private bytes evade account cleanup. |

All five findings above were fixed with regressions observed failing before their fixes. No P0 finding was confirmed. Deletion now uses deterministic journals (including reconciliation of older random names); cleanup restores files whose metadata remains and purges files whose metadata is absent. Upload compensation verifies the committed outcome before removing bytes. Login replaces the valid presented predecessor session, and upload rechecks revocation and expiry after validation under the account lock.

Standards review identified the lost persistent deletion state and insufficient mocked transaction evidence. Spec review identified session regeneration and stale upload authentication. Optional structural refactors were deferred.

## Test evidence and limits

Real PostgreSQL schemas and real local files cover account flows, token replay, session expiry/revocation, ownership isolation, concurrent quota and duplicate enforcement, and cleanup retry. The `legacy_media_auth` fixture deliberately bypasses authentication for V0 media mechanics; those tests alone do not prove authorization. Real-session private-media tests provide that evidence. The quota concurrency test replaces media decoding to isolate the transaction race; genuine decoding remains covered by upload tests using FFmpeg. Injected I/O and SQL errors prove compensation paths, but do not establish power-loss durability.

No credentials were found in frontend localStorage. Existing frontend pages still lack full account-flow integration; this review does not add new account UI. Backend test success is not a claim of browser product readiness.

## Verification

The configured development database is behind migration head: `python -m alembic check` reports `Target database is not up to date`. It was not migrated as part of this review. Isolated test schemas apply the migration chain.

`npm audit --json --ignore-scripts` in frontend reported zero known vulnerabilities. This does not audit Python dependencies or prove absence of unknown vulnerabilities.

Final regression and full-suite results are recorded after fixes below.

Final verification (2026-12-14):

- `.\venv\Scripts\python.exe -m pytest -q --basetemp=.pytest-v1-7 --tb=short`: 245 passed, one Starlette/httpx deprecation warning.
- `$env:WATCHCOVE_REQUIRE_DB='1'; .\venv\Scripts\python.exe -m pytest -q --basetemp=.pytest-v1-7-db --tb=short`: 245 passed, the same warning.
- `.\venv\Scripts\python.exe -m alembic check`: failed because the configured database is behind migration head.
- `git diff --check`: passed.

Readiness: the confirmed code findings are fixed; release readiness remains conditional on applying and checking migrations on the intended deployment database and completing the intended browser integration. Abrupt upload process death can still leave an unreferenced object requiring storage repair; tests do not claim an automatic orphan-upload sweeper. Changes remain uncommitted.
