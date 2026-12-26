# Health

**Health** in the side menu checks everything Dubbarr depends on, like Sonarr's *System → Status*. Each line says **OK**, **Warning**, **Problem** or **Off**, and anything that isn't OK says how to fix it. A number on the side-menu link counts the problems.

## What it checks

- **Sonarr and Radarr:** that they're reachable with the saved URL and API key, and their version. If you change a port (for example 6363 → 8999), this is where it shows up first.
- **Every root folder** Sonarr and Radarr use: whether Dubbarr can see it at the same path (after your path mappings). When it can't, Health looks under `/media` for a folder with the same name and suggests the exact path mapping line to add, such as `/media/Movies=/media/Media/Movies`.
- **Read/write:** when keeping originals or track stripping is on, whether those folders are writable.
- **Plex and Subarr**, if set up.
- **ffprobe, ffmpeg and Whisper.** **Test Whisper** runs Whisper on a short sample (up to a minute the first time).
- **Free space** for `/config`.
- **Unlinked files** (below).

## Unlinked files

A video can sit in a movie's or show's folder while Sonarr or Radarr says **Missing**, typically when it was copied in by hand. Plex plays it, but Sonarr/Radarr never linked it, so Dubbarr can't check it either.

Every 6 hours, Dubbarr asks Sonarr/Radarr's own **Manual Import** about folders that may hold such a file: movies Radarr calls Missing that have a video in the folder, and shows with more videos on disk than Sonarr knows about. Dubbarr's `.dubbarr-recycle` folders, samples and tiny files are ignored. **Look now** runs it straight away; **Look in the folder** on a movie or show with no files checks just that one.

Each file found is listed on Health and on its movie or show page, with what Sonarr/Radarr made of it and any warning they gave. **Import** asks Sonarr/Radarr to link it where it is. When they couldn't tell the language (their Import button stays greyed out until you pick one), Dubbarr reads it from the file's audio tracks; when the quality is Unknown, Dubbarr picks the WEB quality that matches the video's height. Files Sonarr can't match to an episode aren't imported blindly: match those in **Sonarr → Wanted → Manual Import**.

In dry run, Import only logs what it would do.

## For scripts

`GET /api/checks` returns the same list as JSON. See [API](API).
