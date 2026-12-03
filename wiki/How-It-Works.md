# How It Works

## Checking a file

For each file, Dubbarr works out which languages its audio tracks are in:

1. **Sonarr/Radarr's media info** — quick, but sometimes missing or out of date.
2. **The file's own tags**, read with `ffprobe` — the real track list, including newer language tags (`en-US`, IETF tags) and odd values like `undefined`.
3. **[Whisper](Whisper)** — listens to short clips when a track has **no language tag**, or when the tags don't add up:
   - the release name says *English* but no track is tagged English, or
   - the show was originally in your language (e.g. an American cartoon) but the track is tagged something else.

The result:

| Corner / badge | Meaning |
|---|---|
| 🟩 Green | Has your primary language |
| 🟨 Yellow | Unknown — untagged or not checked yet |
| 🟥 Red | Missing your primary language |

## Primary and secondary languages

- **Primary** (English by default) is **required**. A file without it is flagged.
- **Secondary** languages (e.g. Japanese) are **allowed to stay**. They don't make a file pass, but [track stripping](Track-Stripping) keeps them.

Both are set globally in **Settings → Language** and can be changed per [filter](Filters).

## When a file is missing the language

Dubbarr marks it **Missing language**. Then, by your click (**Try again**) or automatically (per filter):

1. **Search first.** Dubbarr asks Sonarr/Radarr's indexers for releases and keeps ones whose name says your language, *Dual Audio*, or *MULTi* (best first; French MULTi and repeat-offender groups are skipped).
2. **Nothing found?** → **Waiting for dub**. The current file stays. Dubbarr checks again weekly, then monthly.
3. **Found one?** → Dubbarr double-checks the current file with Whisper (in case it's a mislabeled dub), then:
   - keeps the original in a hidden recycle folder (media read/write),
   - has Sonarr/Radarr remove the file, blocklists the bad release, re-monitors the episode,
   - grabs the new release.
4. **The new file arrives** and is checked. Has the language → done, the kept original is deleted. Doesn't → the next release is tried (up to 3 attempts, 5 actions per hour by default).
5. **It doesn't work out** (out of tries, nothing else, never arrives) → the **original is restored automatically**.

Details: **[Replacing Files](Replacing-Files)**.

## Monitored vs. not monitored

| | Not monitored | Monitored |
|---|---|---|
| Languages shown | ✓ (read-only) | ✓ |
| Episode statuses, history | | ✓ |
| Try again / automatic replacement | Magnifying glass only | ✓ |
| Waiting for dub checks | | ✓ |
| Track stripping | | ✓ (if on) |

Dubbarr's monitoring is its own — it doesn't change what Sonarr/Radarr monitor (except re-monitoring an episode right before grabbing its replacement).
