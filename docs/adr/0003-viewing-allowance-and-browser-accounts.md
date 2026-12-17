# Rolling viewing allowance and browser account integration

Accepted 2026-12-14 after the frontend grilling session. This supersedes the short session-duration defaults in ADR-0002: viewing allowance and login expiry represent different policies.

## Decision

Use plain white React pages and visible controls for registration, verification, login, reset, account settings, recovery and private media operations. Local requests use the Vite `/api` proxy so cookies and video requests share an origin. Production hosting must provide the equivalent reverse proxy. Keep CSRF tokens in memory and credentials in HttpOnly cookies.

Login expires after seven days without activity or 30 days total. The initial viewing policy is 600 seconds during the preceding seven days, configurable through plan data with an optional per-account override. Logging in again does not reset usage. Record viewing intervals by account and time rather than resetting all accounts at midnight.

Permit one playback lease per account. Starting another replaces the previous lease. The normal browser reports playback state every five seconds; pause and buffering stop consumption. Serialize accounting through the account row lock. Media requests require a live lease for the owned video.

## Consequences and limits

Short grants bound normal-browser overrun, with a five-second target. Browser reports cannot prove actual viewing against a modified client. Direct MP4 files can buffer or be copied, and delivered bytes cannot be recalled. This implementation does not claim prevention of offline replay or all deliberate bypasses. No HLS, rooms, cloud storage or general job framework is introduced.

Development verification and reset pages explain that links appear in the backend terminal. Production email stays behind the existing provider interface. Account deletion retains the existing 30-day grace period.
