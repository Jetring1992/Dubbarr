# Tasks

Dubbarr works through one task at a time in the background. **Sidebar → Tasks** (the number next to it is running + waiting), or tap the status in the top bar.

## Running now

The task, a progress bar when it has one (*34 of 220 files*), how long it has run and when it last moved.

**Stop** stops it at its next step — before the next file, or the next Whisper clip. A Whisper detection that's in progress is stopped right away: Whisper runs in its own process, and Stop kills it. The button shows *stopping…* until it has. Anything the task already finished is kept, and Activity says *Stopped by you*.

## Waiting

One card per lane that has something in it, in the order they run:

| Lane | What's in it | While paused |
|---|---|---|
| **Your clicks** | Try again, searches, Whisper checks, restores, queue checks | still runs |
| **Scans** | Syncing with Sonarr/Radarr, re-checking monitored files | waits |
| **Checks** | Waiting-for-dub checks, track stripping, Subarr's subtitle removals | waits |
| **Whisper** | Check languages / Check unknown (Whisper on untagged tracks) | waits |

Each card has:

- **Cancel all** for that lane
- a **chip per kind of task** with its count — the **×** cancels all of that kind
- a numbered list of the first 200 tasks with **Run next** (moves it to the very front: it runs next, even while paused) and **Cancel**, then *…and N more*

Empty lanes collapse to one line: *Nothing waiting in: …*.

An episode with a waiting **Try again** or **Strip tracks** shows *Queued*; cancelling the task puts it back to how it was.

## Header buttons

- **Pause / Resume** (also in the side menu under *Worker*) — scans, checks and Whisper wait; a running one stops at its next file and continues on Resume. Your clicks still run. A restart un-pauses.
- **Cancel all** — drops everything waiting. Scheduled scans and checks come back on their own; anything you clicked needs clicking again.

The page updates by itself when the running task or the queue changes. Restarting the container also empties the queue (results are always saved).

## Why is it slow?

Whisper takes about 10–30 seconds per file. **Check unknown** on a large library, or **Check with Whisper** on a long show, can run for hours.

For scripts: the same controls are in the **[API](API#tasks)**.
