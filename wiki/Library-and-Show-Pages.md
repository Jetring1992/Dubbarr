# Library and Show Pages

## Library (Series / Movies)

Laid out like Sonarr:

- **Toolbar:** **Scan Monitored**, **Check Unknown** (read-only language check of unmonitored items with unknown audio), **Select** (bulk actions), **Search**, **View** (Posters / Table) and **Filter**.
- **Summary line:** counts of *Has it / Unknown / Missing* (click to filter), plus Monitored, Missing language, Replacing, Waiting and Review when any.
- **Posters:**
  - **Corner colour** — green / yellow / red for your primary language.
  - **Bar under the poster** — share of checked files that have the language (green), don't (red), are unknown (yellow) or are being replaced (blue). Hover for counts.
  - **Monitored / Unmonitored**, then language badges: `ENG` primary, `JPN` secondary, `+N` for the rest (tap to see all).

Your colour filter, custom filter and monitored/unmonitored choice are remembered across refreshes.

## Show / movie page

- **Hero:** poster, details, folder, size, and chips for the primary language (`English · 93/94 files`), secondary languages, monitoring, filters, stripping and auto-replace.
- **Buttons:** **Re-check files** (monitored) or **Check languages** (unmonitored, read-only), and **Check with Whisper**.
- **Seasons** collapse like Sonarr's, each with a bookmark (monitor/skip the season) and a **magnifying glass** (season search).
- **Every aired episode** is listed — episodes without a file say *No file*.

### Buttons on each episode

| Icon | What it does |
|---|---|
| 🔖 Bookmark | Monitor or skip this episode |
| 〰 Sound wave | **Check with Whisper** — listen to every audio track, whatever the tags say |
| 👤 Person | **Interactive search** — see what the indexers have and pick a release |
| 🔍 Magnifying glass | **Search** — find a release with your language and replace this file (monitored or not, ignores the hourly cap) |
| Try again / Reset / Mark OK | Shown depending on the episode's status |
| Restore original | When a replaced file's original is kept |

### Interactive search

Lists the releases from Sonarr/Radarr's indexers with Dubbarr's read of each:

- **Language:** *English* (named), *Dual Audio*, *MULTi*, or *Not named*
- quality, size, age, peers, custom format score
- **why Dubbarr would skip it** (French MULTi, already tried, matched to the wrong episode) and Sonarr's own rejections

**Grab** deletes the current file (keeping the original if it can) and grabs your pick, even one Dubbarr would skip.

### Season search

Searches every episode in the season that's missing your language or has no file. Episodes that already have it are left alone.

## Live updates

The top corner shows what Dubbarr is doing (*Check languages: Naruto (34/220)*) and **Complete ✓** when done. Pages refresh their content by themselves — no need to reload. Tap the corner for **[Tasks](Tasks)**.
