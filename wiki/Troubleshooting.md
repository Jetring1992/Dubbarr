# Troubleshooting

Start with **[Health](Health)** and **Activity** — most problems show up there, with a fix.

## "Can't reach the file at /media/…"

Dubbarr can't find the file at the path Sonarr/Radarr reported. Its media folder isn't mounted at the same path.

- Compare **Sonarr/Radarr → Settings → Media Management → Root Folders** with Dubbarr's Docker paths.
- Fix by adding the folder to Dubbarr at the same container path, or add a **path mapping** (Settings → Detection): `/media/Movies=/media/Media/Movies`.

See [Installation → Matching paths](Installation#matching-sonarr-and-radarrs-paths).

## Plex plays a file but Sonarr/Radarr say Missing

The file was never linked (often copied in by hand), so Dubbarr shows "No files yet". Open the movie or show in Dubbarr and click **Look in the folder**, or see **Health → Unlinked files**, then **Import**. Dubbarr fills in the language from the file when Sonarr/Radarr can't tell, which is usually why their own Import button is greyed out. See [Health](Health#unlinked-files).

## "Original not kept"

Media is mounted read-only (or the file can't be reached), so the file being replaced couldn't be moved into `.dubbarr-recycle`. Mount media **read/write** in Docker. **Settings → Replaced files** shows the current state.

## A file has English but Dubbarr says "no English"

- The track is probably **mislabelled** (e.g. a Latin-American web release tagged Portuguese). Use **Check with Whisper** on the episode.
- Or Sonarr linked the wrong file to the episode — e.g. a recap special named `S02E05.5` filed as `S02E05`. Plex then shows two *versions* of the episode. Fix it in Sonarr with **Manual Import**.
- If it really is English and Whisper agrees, it turns green and stays green.

## Whisper says "not sure (maybe English 64%, needs 70%)"

Busy soundtracks make Whisper less certain. Try **Check with Whisper** (5 clips, centre channel on surround). Still unsure? Switch to the **small** model (Settings → Detection) or lower *Confidence needed* a little (0.6).

## Stuck on "Working…"

Probably just slow: Whisper takes 10–30 s per file. Open **[Tasks](Tasks)** to see what it's doing and how far it's got. **Stop current** or **Clear queue** if you want; restarting the container also clears the queue (results are kept).

## A replacement won't import ("not an upgrade", wrong episode)

Dubbarr removes the stuck download from Sonarr's queue, skips that release for this episode, and tries the next one. If an episode is left without a file, the original is restored automatically (media read/write).

## Releases keep being skipped

Interactive search (person icon) shows *why* each release would be skipped. **Waiting for dub** with an explanation in Activity means nothing with your language was found.

## The container won't start after an update

Check the container log (Unraid: Docker → Dubbarr → Logs). Permission problems on `/config`: make sure PUID/PGID match the owner of your appdata folder.

## Still stuck?

Ask in **[Discussions](https://github.com/Jetring1992/dubbarr/discussions)** or open an **[issue](https://github.com/Jetring1992/dubbarr/issues/new/choose)** with your version, the Activity lines and the container log.
