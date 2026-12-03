# Plex

Optional. Plex notices file changes on its own; this just makes good replacements show up right away.

## What Dubbarr does

It asks Plex to rescan a folder **only once a replacement has arrived and checked out** (or an original was restored) — never in between, so Plex doesn't drop the episode mid-swap.

## Setup

**Settings → Plex (optional):**

- **Plex URL** — e.g. `http://192.168.1.10:32400`
- **Plex token** — in Plex on the web, open any item → **⋯ → Get Info → View XML**; the address of that page ends in `X-Plex-Token=…`. Copy the part after `=`.
- **Path mappings** — only if Plex sees your media under a different path than Sonarr/Radarr: `/path/in/sonarr=/path/in/plex`, one per line.

## Keep the episode in Plex while it's swapped

In **Plex → Settings → Library**, turn off **Empty trash automatically after every scan**. During a swap the episode then shows as *unavailable* for a bit and keeps its place, watch history and metadata, instead of vanishing and coming back as new.
