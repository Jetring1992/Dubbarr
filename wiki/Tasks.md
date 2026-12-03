# Tasks

Dubbarr works through one task at a time in the background. **Sidebar → Tasks** (or tap the top corner) shows:

- **Running now** — e.g. *Check languages: Naruto*, with a progress bar (*34 of 220 files*), how long it's been running and when it last moved. If nothing moves for 10 minutes it says so.
- **Waiting** — the queue, grouped: *Check languages · 80 · next up: Bleach, One Piece…*

## Buttons

- **Pause / Resume** (also in the sidebar under *Worker*) — background work (scans, language checks, waiting-for-dub checks) waits; a running check stops at its next file and picks up again on Resume. Things you click — Try again, searches, Whisper checks, restores — still run. The top corner shows *Paused*. A restart un-pauses.
- **Stop current** — stops the running task at its next file. What it already finished is kept.
- **Clear queue** — drops everything waiting. Scheduled scans and checks come back on their own; anything you clicked would need clicking again.

Restarting the container also clears the queue (it's kept in memory); results are always saved.

## Order

Your clicks — Try again, searches, Whisper checks, restores — jump ahead of long scans, so they don't wait behind a library-wide check.

## Why is it slow?

Whisper takes about 10–30 seconds per file. **Check unknown** on a large library, or **Check with Whisper** on a long show, can run for hours. It keeps going in the background; the top corner and Tasks show how far it's got.
