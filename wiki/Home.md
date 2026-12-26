# Dubbarr

Dubbarr connects to **Sonarr** and **Radarr** and checks the *actual* audio language of your files. If a release says "Dual Audio" but turns out to be Japanese + Portuguese with no English, Dubbarr flags it, can find a release that really has your language, and swaps it in — or waits for the dub to come out.

English is the default required ("primary") language; any of 30 languages can be chosen, and others (like Japanese) can be kept as "secondary".

## Start here

- **[Installation](Installation)** — Unraid or Docker Compose, folders, permissions
- **[Getting Started](Getting-Started)** — connect Sonarr/Radarr, webhooks, first scan, dry run
- **[How It Works](How-It-Works)** — how languages are checked and how a replacement happens

## Using Dubbarr

- **[Library and Show Pages](Library-and-Show-Pages)** — corners, badges, buttons, searches
- **[Filters](Filters)** — choose what's checked and how
- **[Whisper](Whisper)** — listening to tracks that are untagged or mislabeled
- **[Replacing Files](Replacing-Files)** — Try again, waiting for dubs, keeping and restoring originals
- **[Track Stripping](Track-Stripping)** — remove unwanted audio and subtitle tracks
- **[Tasks](Tasks)** — see what's running, stop it, clear the queue
- **[Health](Health)** — everything Dubbarr depends on, files Sonarr/Radarr never linked, each with a fix

## Reference

- **[Settings](Settings)** — every setting explained
- **[Subarr](Subarr)** — the sister subtitle app
- **[Plex](Plex)** — optional Plex refreshes
- **[Troubleshooting](Troubleshooting)** — common problems and fixes
- **[FAQ](FAQ)**
- **[API](API)** — endpoints for scripts, including `/api/tasks`

## Getting help

- Questions and ideas: **[Discussions](https://github.com/Jetring1992/dubbarr/discussions)**
- Bugs: **[Issues](https://github.com/Jetring1992/dubbarr/issues/new/choose)**
- Security problems: see the **[Security policy](https://github.com/Jetring1992/dubbarr/security/policy)** (please don't open a public issue)
