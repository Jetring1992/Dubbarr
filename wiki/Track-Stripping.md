# Track Stripping

Optionally remove audio and subtitle tracks you don't want — keeping only your **primary** and **secondary** languages. Off by default.

## What it does

- **Remuxes** with ffmpeg (`-c copy`): no re-encoding, no quality loss, usually seconds per file.
- Keeps primary + secondary audio and subtitles; can make the primary-language audio the default track.
- **Untagged tracks** are only removed when Whisper is confident they're a language you don't keep.
- Only runs **after** a file has passed the primary-language check — a file is never stripped down to nothing useful.
- Verifies the new file before swapping it in.
- The original goes to a hidden **`.dubbarr-recycle`** folder for **7 days** (adjustable), with a **Restore original** button.

## Subtitles and Subarr

When Subarr is connected, Subarr decides which subtitles are kept; Dubbarr does the remux for both.

- Without Subarr: subtitles in your primary/secondary languages and untagged subtitles are kept (if *Strip subtitles too* is on).
- With Subarr (0.12+, subtitle clean-up): the subtitle languages Subarr keeps replace that list — or all subtitles are kept if Subarr keeps all. Untagged subtitles are always kept; forced ones when their language is kept or unknown. Audio rules don't change.
- Subarr can also ask Dubbarr to remove specific subtitle tracks. They're merged into Dubbarr's own plan for that file (or done as a subtitle-only remux if Dubbarr wouldn't otherwise touch it), with the same checks and a restorable original.

## Turning it on

- Per [filter](Filters): *Track stripping*, or globally in **Settings → Track cleanup**.
- Files imported in the last 24 hours are stripped automatically; older ones with the **Strip tracks** button.
- Use **Dry run** first: Activity shows exactly what would be removed.

## Requirements and safety

- Media must be mounted **read/write**.
- Files still **hardlinked** to a seeding torrent are skipped by default (rewriting them would break seeding).
- If [Subarr](Subarr) is connected, the two take turns so they never rewrite the same video at once.
