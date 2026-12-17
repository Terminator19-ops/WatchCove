# Private watch parties

Model a room as a collection of signed-in participants with one host and a configurable capacity. Launch with two seats including the host so we can test synchronization across networks before handling larger groups.

## Access and usage

Rooms are temporary and invitation-only. Only the host selects media from their own library and controls shared playback. Viewers may watch the current selection while authorized in the room. Ownership and storage usage stay with the host. Each participant spends their own rolling viewing allowance under ADR-0003. Solo playback remains available.

The host approves join requests. Regenerating the invitation invalidates the old link and preserves current memberships. Removal ends current room playback authorization immediately, regardless of the optional block. After removal, ask the host whether to block the account for this room. Yes prevents further requests until the room closes. No allows a fresh request subject to approval.

For this release, each account can participate in one room across all devices. Confirm before switching and warn hosts that switching closes their room.

Warn each participant privately with one minute of allowance left. At exhaustion, stop the viewer's playback and let the host continue, or end the room if the host runs out. Deleting selected media requires confirmation to stop presenting before deletion. Keep the room open.

## Playback and interruptions

The host can watch alone. Admission preserves the host's player, selection, timeline, controls and settings. The viewer joins at the current position. Coordinate readiness on admission, start, media changes and seeks. Resume together when ready only if playback was intended to continue.

Correct small drift gradually after recovery. Monitor stalls from 500 ms, pause together after one second of buffering and offer the host a choice to continue after 15 seconds. A manual pause overrides automatic resume.

Pause on disconnect and reserve the participant's place for 60 seconds. Restore membership on timely reconnection. On timeout, close the room if the host is absent or release the viewer's seat and let the host continue or invite someone else.

Explicitly ending the room closes it immediately and invalidates invitations. Close inactive rooms after 30 minutes with a warning five minutes before closure. Active playback prevents expiry. Deliberate room interactions reset the timer. Heartbeats do not.

## Player

Reuse one player for solo, host and viewer modes. Each participant controls local volume, mute, fullscreen and available subtitles and can stop watching. Only the host controls the shared timeline and speed (0.5x, 0.75x, 1x, 1.25x, 1.5x or 2x). Apply gradual drift corrections relative to that speed.

Keep library browsing and original filenames private. Show viewers the selected display title and playback information. Confirm switching away from a playing video. Keep the room open when playback finishes.

Show a steady green dot when synchronized, slowly blinking green when catching up, steady yellow when buffering and steady red when disconnected. Include a text label and respect reduced motion. Expose latency, drift and buffered duration during development.

## Rollout

Test the existing application on private staging with persistent disk storage and PostgreSQL across two networks before implementing rooms.

Use Azure Central India with credits and a monthly target of INR 500 to 1,000. Use a provider HTTPS address initially if available and a .tech domain for the public site.

Budget for paid Azure usage against remaining credits. Use Docker Compose on one 2-vCPU, 4 GiB Linux VM for roughly three hours of daily testing with scheduled deallocation. Prefer Standard_B2als_v2 if available and cheaper than Standard_B2ls_v2 in the subscription. Restrict staging registration to approved testers.

Keep development PostgreSQL local. Run separate staging PostgreSQL on the VM with persistent database storage. This preserves existing migrations and avoids a managed database charge. Use a 32 GiB managed disk for media and revisit Blob Storage after synchronized playback passes cross-network testing.

The first release ends temporary rooms on backend restart. Keep room state transitions independent of live socket connections so a later release can restore the timeline and membership from persisted state. Preserve accounts, media and viewing history across restarts.

Test two networks for at least 30 minutes with sufficient viewing allowance. Target sustained drift below 250 ms during normal playback. Verify correction, shared pauses, reconnects and rejection of unauthorized commands and media requests.
