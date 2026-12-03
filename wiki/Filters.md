# Filters

Filters work like Sonarr's custom filters: they pick a group of shows or movies, and can also change how that group is handled.

**Sidebar → Filters → New filter.**

## Conditions

Match **all** or **any** of the conditions. Fields:

- series type (anime, standard…), tag, genre, original language
- network, year, status, title
- root folder, quality profile
- **audio language** and **subtitle language** (what's actually in the files)

## What a filter can set

| Option | Effect |
|---|---|
| **Primary language** | The language required for this group (default: Settings → Language) |
| **Secondary languages** | Allowed to stay (e.g. Japanese for anime) |
| **Auto-monitor new matches** | Shows/movies added to Sonarr/Radarr later that match are monitored automatically |
| **Replace automatically** | Search and replace files missing the language without waiting for a click; also grabs dubs as soon as they appear |
| **Track stripping** | Strip unwanted tracks for this group |
| **Whisper** | Use Whisper for this group |
| **Pinned** | Show the filter as a sidebar shortcut |

If several filters match an item, an on/off option is on when any of them turns it on; anything no filter sets falls back to **Settings**.

## The built-in Anime filter

Created on first run: *series type is anime*, *tag is anime* or *genre is anime*, Japanese as secondary, pinned. It's **for viewing only** — it doesn't monitor anything by itself. Turn on *Auto-monitor* or *Replace automatically* in it if you want that.
