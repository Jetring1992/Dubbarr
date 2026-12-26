# Settings

## Sonarr / Radarr

URL and API key (**Settings → General** in each app), **Test connection**, and the **webhook URL** to paste into their *Connect → Webhook* (On Import, On Upgrade, On Series/Movie Added).

API keys can also come from environment variables: `SONARR_API_KEY`, `RADARR_API_KEY` (and `*_FILE` variants for Docker secrets).

## Subarr (optional)

URL (default port **6464**) and Subarr's API key, plus Dubbarr's own key with a copy button to paste into Subarr. See **[Subarr](Subarr)**.

## Language

- **Primary language** — required; English by default (30 to choose from).
- **Secondary languages** — allowed to stay when stripping.

Filters can override both.

## Track cleanup

[Track stripping](Track-Stripping) defaults (when Subarr is connected, Subarr decides which subtitles are kept; Dubbarr does the remux for both. The *strip subtitles* switch then reads *Controlled by Subarr*): on/off for items no filter covers, strip subtitles too, auto-strip recent imports (24 h), skip hardlinked files, set default track, keep originals (7 days).

## Replaced files

- **Keep the original until the replacement checks out** (on; needs media read/write)
- **Restore automatically if the replacement doesn't work out** (on)
- **Delete originals that never check out after** (14 days)

The top of this section tells you whether media is read/write.

## Behaviour

- **Dry run** — report only, change nothing (on at first install)
- **Scan interval** — 60 minutes
- **Max replacements per hour** — 5
- **Max attempts per episode** — 3
- **Give up on a download after** — 48 hours
- **Skip specials** — season 0 starts unmonitored

## Waiting for dub

Weekly checks for 8 weeks, then monthly; optional cut-off in months (0 = never stop).

## Detection

- **Whisper for untagged tracks** (on)
- **Double-check with Whisper before replacing** (on)
- **Whisper model** (base), **Confidence needed** (0.7), **Clips per track** (3) — see [Whisper](Whisper)
- **Path mappings** — `/path/in/sonarr=/path/in/dubbarr`, one per line ([Installation](Installation#when-paths-dont-match))
- **Advanced: release-name words per language** — override the patterns used to recognise a language in release names

## Notifications

[Apprise](https://github.com/caronc/apprise/wiki) URLs, one per line (Discord, Telegram, Pushover, ntfy, email…). Choose events: missing language, replaced, waiting for dub, dub found, gave up, needs review — plus an optional daily digest. **Send test** checks them.

## Plex (optional)

See **[Plex](Plex)**.

## Security

Mirrors Sonarr/Radarr:

- **Authentication method** — Forms (login page), Basic, or External (only behind a proxy with its own login, like Authelia/Authentik)
- **Authentication required** — Enabled, or Disabled for local addresses
- Username and password
- **API Key** — with copy and regenerate buttons. Used by Subarr, webhooks and scripts; regenerating means updating those too.

## Prefer dubbed releases

Adds a custom format called **Dubbarr: English audio** (named after your primary language) to Sonarr and Radarr, and gives it a score in the quality profiles you tick (100 by default). It matches releases Sonarr/Radarr parse as English, and names that say ENG, English, Dubbed, Dual Audio or Multi ("Multi-Subs" doesn't count). Sonarr and Radarr then prefer those releases, so fewer wrong files get grabbed in the first place.

It only adds a score: nothing is rejected and each profile's minimum score is left alone. **Apply** again to change the profiles or the score; **Remove** takes the format and its scores out. After changing your primary language, Apply again and the old format is replaced. Sonarr needs v4 (v3 has no custom formats).

## Health

The checks that used to be here (ffprobe, Whisper, media paths) are on the [Health](Health) page, with more of them and a fix for each.
