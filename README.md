<p align="center"><img src="unraid/dubbarr.png" width="120" alt="Dubbarr logo"></p>

# Dubbarr

<p align="center">
  <a href="https://github.com/Jetring1992/dubbarr/wiki"><b>Wiki</b></a> ·
  <a href="https://github.com/Jetring1992/dubbarr/wiki/Installation">Installation</a> ·
  <a href="https://github.com/Jetring1992/dubbarr/discussions">Discussions</a> ·
  <a href="https://github.com/Jetring1992/dubbarr/issues/new/choose">Report a bug</a>
</p>

Dubbarr checks the files in Sonarr and Radarr for an audio track in **the language you choose: English by default**, or Spanish, French, German, Portuguese, Japanese and 25+ others. It's built for anime, where releases labeled "Dual Audio" or "Multi" sometimes turn out to be Japanese and Portuguese, or Japanese and other languages (Spanish, German, Italian, French, etc.), with no English at all. If you need Spanish instead, it catches Japanese + English releases with no Spanish the same way.

- **Primary + secondary languages:** the **primary** language is required (English out of the box); **secondary** languages are allowed to stay but don't count toward passing. Set defaults in Settings and override per filter. For example, Anime: primary English, secondary Japanese; a "Latino" filter: primary Spanish.
- **Passes** any file with a track in that language, no matter how many other languages it has.
- **Flags** files without it and notifies you. You keep the file until something better exists.
- **Try again** (by button, or automatically per filter) checks the indexers for a release in that language first. Only if one exists does Dubbarr blocklist the bad release, remove the file, re-monitor the episode and grab the new one.
- **Undo for replacements:** with media mounted read/write, the file being replaced is moved into a hidden `.dubbarr-recycle` folder next to it instead of being deleted. If the replacement doesn't work out (out of tries, nothing else to grab, or the download never arrives), the original is **put back automatically**, so an episode is never left without a file. You can also click **Restore original** yourself. Once the new file arrives with the right language, the kept original is deleted for good (or after 14 days if it never checks out).
- **Search like Sonarr:** a magnifying glass on every episode (or movie) and every season searches for a release in your language, monitored or not. **Interactive search** lists what the indexers have, with Dubbarr's read of each release's language, and lets you pick one.
- **Check languages:** read-only checks for unmonitored shows whose audio language is unknown, one show at a time or all of them from the library.
- **Health page:** checks Sonarr, Radarr, Plex, Subarr, every root folder (and suggests the path mapping when Dubbarr can't see one), read/write access, ffprobe and Whisper, each with how to fix it.
- **Unlinked files:** finds videos sitting in a folder that Sonarr/Radarr never linked (they say Missing, often after copying a file in by hand) and imports them with one click, filling in the language from the file when Sonarr/Radarr can't tell.
- **Prefer dubbed releases:** one click adds a custom format to Sonarr and Radarr that scores releases looking like they have your language (parsed as English, or ENG / Dubbed / Dual Audio / Multi in the name), so fewer wrong files get grabbed in the first place.
- **Tasks page:** see what's running (with a Stop button that really stops, a running Whisper included) and everything waiting, lane by lane: your clicks, scans, checks and Whisper. Cancel one task, a kind, a lane or all of them, move any task to the front with Run next, and pause background work.
- **Waits for dubs:** if no release in that language exists yet, the episode goes to *Waiting for dub*. Dubbarr checks weekly, then monthly, with no time limit by default, and keeps your current file in the meantime.
- **Strips extra tracks (optional):** once a file has primary-language audio, Dubbarr can remove audio and subtitle tracks in languages you don't keep. English + Japanese stays, Portuguese/Spanish/etc. go. No re-encoding, and the original is kept for 7 days by default (adjustable) with a Restore button.
- **Listens to untagged tracks:** when a track has no language tag, Whisper (running locally) listens to a few clips to decide. If it isn't sure, the file goes to *Needs review* and nothing is deleted.

## How a replacement works

1. Sonarr imports a file, sends Dubbarr a webhook, and Dubbarr checks it within seconds. A scheduled scan catches anything the webhook missed.
2. Dubbarr reads `audioLanguages` from Sonarr/Radarr's API, which needs no disk access. Before failing a file, it confirms with `ffprobe` if the media folder is mounted.
3. **Language not found → Missing language.** You get a notification.
4. **Try again:** Dubbarr runs Sonarr's interactive search and looks for releases whose names mention the language (e.g. *ENG / English / Dub*, *Latino / Castellano / SPA*, *VF / TRUEFRENCH*). Those rank first, then *Dual Audio*, then *MULTi*. French-scene MULTi releases (VFF/TRUEFRENCH tags or known French groups, which usually mean French + the original language) are skipped unless French is your language, as are Dual Audio/MULTi releases from groups that keep mislabeling, and "MULTi-SUB" (subtitles only). You can edit the words per language in Settings. It skips releases that are blocklisted, below your profile's minimum score, or have already failed.
   - **Found one:** keep the original in `.dubbarr-recycle` (if media is read/write) → have Sonarr/Radarr remove the file → re-monitor (undoes Sonarr's *Unmonitor Deleted Episodes*) → grab the new release → mark the old grab failed, which blocklists it. Grabbing before marking failed means Sonarr's own *Redownload Failed* search sees the queue and doesn't grab something else.
   - **Found nothing:** *Waiting for dub*. Nothing is deleted.
5. The new file gets checked on import. If it still doesn't have the language, the loop repeats, up to *Max tries* (3 by default), then it stops and tells you.
6. **Season packs:** if several failed episodes came from the same download, they're handled together and a season pack is preferred.

## Track cleanup (stripping)

Turn on **Strip other audio and subtitle tracks** in a filter (or for everything in Settings → Track cleanup).

| File has | With primary English + secondary Japanese |
|---|---|
| English + Japanese + Portuguese | Pass, strip Portuguese |
| English + Spanish | Pass, strip Spanish |
| Japanese + Portuguese | Missing English → replace / wait for dub. **Not stripped** |
| English + untagged track | Pass. Whisper checks the untagged track, which is stripped only if Whisper is confident it isn't English or Japanese |

- It only runs on files that already have primary-language audio, and never removes the last audio track.
- Video, chapters and fonts/attachments are always kept. Untagged subtitles are kept, and forced subtitles in your languages are kept.
- It remuxes with ffmpeg (no re-encode), checks the new file (same video, same length, expected tracks), then swaps it in. The original goes to a hidden `.dubbarr-recycle` folder next to the file (a rename on the same disk, nothing is copied) for 7 days by default, with a **Restore original** button on the item page. On Unraid it follows the share's cache/mover settings like any other file.
- It optionally makes the primary-language audio the default track (so Plex starts in English), and writes the language tag on untagged tracks Whisper identified.
- New imports are stripped automatically within 24 hours of import, while they're still on your SSD cache if you use one. Older files have a **Strip** button and a bulk *Strip extra tracks* action.
- Files still hardlinked to a seeding torrent are skipped by default.
- **Requires the media folder mounted read/write.** Leave it read-only if you don't use stripping or kept originals.

## Install

### Unraid

1. Docker → Add Container → Template: paste the URL of [`unraid/dubbarr.xml`](unraid/dubbarr.xml) (or fill in the fields from it).
2. Map `/config` to appdata and your media share. **Read-only** is enough for checking and replacing; **read/write** is needed for track stripping and for keeping originals of replaced files.
3. Open `http://SERVER:6363` and create your login.

### Docker Compose

See [`docker-compose.yml`](docker-compose.yml). It runs read-only, drops all capabilities except the three needed to switch to `PUID/PGID`, and sets `no-new-privileges`.


## First-time setup

1. **Settings → Sonarr / Radarr:** add the URL and API key, then click *Test connection*.
2. **Webhooks:** in Sonarr *and* Radarr go to Settings → Connect → + → Webhook. Paste the URL shown on Dubbarr's Settings page and tick *On Import*, *On Upgrade* and *On Series/Movie Added*.
3. **Filters → New filter**, for example **Anime**: *Series type is anime* OR *Tag is anime*. Turn on *Monitor everything that matches now* and *Auto-monitor new matches*. Turn on *Replace automatically* if you don't want to click Try again yourself.
4. Leave **Dry run** on for the first scan. The Activity page shows exactly what Dubbarr *would* do. When it looks right, turn dry run off.
5. **Undo safety:** mount media read/write so Dubbarr keeps the original of every replacement until the new file checks out. With media read-only, replaced files are deleted by Sonarr/Radarr, so they only go to a recycle bin if you turned on Settings → Media Management → **Recycle Bin** there.

### Keep bad files off your hard drives (Unraid)

If your media share writes straight to the array, every import, good or bad, is written to the HDDs. Set the media share to **Primary storage: Cache → Secondary: Array** (mover action Cache → Array) and set a **Minimum free space** on the cache pool. New imports then land on the SSD, Dubbarr checks them within seconds via the webhook, and bad files are deleted before mover ever writes them to the array. Paths stay `/mnt/user/...`, so Sonarr and Plex don't notice. The *Mover Tuning* plugin can also hold files on the cache for a few days.

## Settings worth knowing

| Setting | Default | What it does |
|---|---|---|
| Primary language | English | Required. Filters can set their own |
| Secondary languages | none | Kept when stripping; don't count toward passing |
| Track cleanup | off | Per filter, or for everything. Auto-strips imports from the last 24 h; originals kept 7 days by default |
| Keep originals of replaced files | on | Needs media read/write. Deleted once the replacement checks out, or after 14 days |
| Dry run | on | Log only, change nothing |
| Max replacements per hour | 5 | Keeps a first big scan from hammering your indexers |
| Max tries | 3 | Replacements per episode before giving up |
| Replacement timeout | 48 h | If the grabbed release never imports, it's marked ready for the next try |
| Waiting: weekly for | 8 weeks | Then monthly. *Stop after* = 0 means never stop |
| Whisper | on, `base` | Confidence 0.70, 3 clips per untagged track |
| Path mappings | — | `/path/in/sonarr=/path/in/dubbarr`, only needed if the paths differ |
| Notifications | — | Any [Apprise URL](https://github.com/caronc/apprise/wiki): Discord, Pushover, ntfy, Telegram, email… |
| Plex | — | Optional: refresh the folder in Plex right after a bad file is removed |

## Security

- **Login like Sonarr/Radarr:** Forms, Basic or External (reverse proxy), with authentication required everywhere or off for local addresses. A login must be created on first start.
- Passwords are hashed with scrypt, logins are rate-limited (5 failures in 5 minutes), sessions are signed HttpOnly cookies, and every action is CSRF-protected.
- **API key** for webhooks and scripts (`X-Api-Key` header or `?apikey=`). A webhook only uses the series/movie ID from the payload; everything else is looked up fresh from Sonarr/Radarr.
- Sonarr/Radarr/Plex keys are masked in the UI and never logged. They can come from env vars or Docker secrets (`SONARR_API_KEY_FILE=/run/secrets/...`).
- The container runs as `PUID:PGID` with a read-only filesystem, and no outbound internet needed (the Whisper model is built into the image). Media can be mounted read-only; only track stripping needs read/write, and stripping only ever remuxes files, never deletes them outright.
- Deletes only happen through Sonarr/Radarr's API, never directly on disk.
- Don't expose port 6363 to the internet. Behind a reverse proxy, use *Authentication required: Enabled*, because every proxied request looks local.

## Pages

- **Series / Movies:** poster view or table. Each poster has a Sonarr-style colored corner: 🟢 every file has the primary language, 🟡 unknown (untagged audio, not checked yet), 🔴 at least one file is missing it, ⚪ no files. Audio and subtitle language badges appear for **every** show and movie, monitored or not. They're read from Sonarr/Radarr without touching your files, so you can see what you have before deciding to monitor something. Click a color to list just those items.
- **Missing language / Waiting for dub / Replacing / Needs review:** work queues with bulk Try again, Mark OK, Stop and Reset.
- **Item page:** a summary of every audio and subtitle language across the files (e.g. *English 24/24 · Japanese 24/24 · Portuguese 3/24*), then each episode's audio and subtitle tracks, result, release name and actions. Unmonitored shows get a read-only preview.
- **Release groups:** which groups' "Dual Audio" releases keep missing your language. Good candidates for a negative custom-format score.
- **Filters:** Sonarr-style custom filters (tag, series type, genre, root folder, quality profile, original language, network, year, title, status) with All/Any matching.
- **Activity:** everything Dubbarr did or would have done.

## Development

```bash
pip install -r requirements.txt
python -m tests.smoke_test          # end-to-end test against a fake Sonarr/Radarr
DUBBARR_CONFIG=./config uvicorn app.main:app --reload --port 6363
```

Python 3.12 + FastAPI + SQLite. Background work runs on a single worker thread, so actions never race each other.

## Subarr (optional)

[Subarr](https://github.com/Jetring1992/Subarr) keeps subtitles in sync with the audio. Connect the two (Settings → **Subarr** here, Settings → **Dubbarr** there: each takes the other's URL and API key) and:

- **Each shows the other's status** on episode pages ("Subs: In sync" here, "Dub: English ✓" there) with a link across.
- **Subarr uses what Dubbarr heard.** When Dubbarr's Whisper finds that a track tagged Japanese is really English (or an untagged track's language), Subarr checks and generates subtitles against the right track.
- **No dub? Subtitles first.** Files without audio in your language rely on their subtitles, so Subarr looks after those first.
- **Subarr decides which subtitles stay.** When Subarr is connected, Subarr decides which subtitles are kept; Dubbarr does the remux for both. With Subarr's subtitle clean-up on, Dubbarr keeps the subtitle languages Subarr chose when it strips, and removes the subtitle tracks Subarr asks it to in the same remux, so a file is rebuilt once. If Subarr can't be reached, Dubbarr's own settings apply.
- **They take turns.** Both can rewrite a video (Dubbarr strips tracks, Subarr removes a bad embedded subtitle), so each asks the other first and waits if it's busy with that file.
- **Files Dubbarr is replacing** are skipped by Subarr until the new file arrives.

Either app works fine without the other.

## License

Dubbarr is licensed under the [GNU General Public License v3.0](LICENSE), the same license as Sonarr and Radarr.
