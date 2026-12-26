# Installation

Dubbarr runs as a single Docker container on port **6363**. It needs:

- your **appdata** folder for its database and settings (`/config`)
- your **media**, at the **same paths Sonarr and Radarr use** (or a [path mapping](#when-paths-dont-match))

## Unraid (Community Applications)

1. **Apps** tab → search **Dubbarr** → **Install**.
2. Check the paths:

| Setting | Container path | Example host path | Notes |
|---|---|---|---|
| Config | `/config` | `/mnt/user/appdata/dubbarr` | Database, settings, nightly backups |
| Media | match Sonarr/Radarr | `/mnt/user/Media` | See below |
| WebUI Port | `6363` | `6363` | |
| PUID / PGID | | `99` / `100` | Unraid defaults |

3. **Apply**, then open `http://YOUR-SERVER:6363` and create your login.

### Matching Sonarr and Radarr's paths

Sonarr and Radarr tell Dubbarr where a file is, e.g. `/media/TV Shows/Naruto/S01E01.mkv`. Dubbarr has to find the file at that **same path inside its own container**.

Easiest: open **Docker → Sonarr → Edit**, find the path whose container path holds your media (e.g. `/media` or `/tv`), and give Dubbarr the **same container path → same host path**. Do the same for Radarr if its paths differ.

To check: **Sonarr → Settings → Media Management → Root Folders** lists the paths it uses. Every root folder must exist inside Dubbarr at the same path. **Health** in Dubbarr tests this and suggests the path mapping to add.

### Read-only or read/write?

| Media mounted… | You get |
|---|---|
| **Read-only** | Checking, Whisper, replacing (Sonarr/Radarr do the deleting) |
| **Read/write** | All of the above, plus [keeping originals with Restore](Replacing-Files#keeping-the-original) and [track stripping](Track-Stripping) |

Read/write is recommended: it's what lets a bad replacement be undone.

### When paths don't match

If Sonarr sees `/media/Movies/...` but Dubbarr has that folder at `/media/Media/Movies/...`, add a **path mapping** instead of another Docker path:

**Settings → Detection → Path mappings**, one per line:

```
/media/Movies=/media/Media/Movies
/media/Movies Kids=/media/Media/Movies Kids
```

Left side: the path Sonarr/Radarr report. Right side: where Dubbarr finds it. Capitals and spaces must match exactly.

## Docker Compose

```yaml
services:
  dubbarr:
    image: ghcr.io/jetring1992/dubbarr:latest
    container_name: dubbarr
    environment:
      - PUID=1000
      - PGID=1000
      - TZ=America/New_York
    volumes:
      - ./dubbarr:/config
      - /path/to/media:/media        # same container path as Sonarr/Radarr
    ports:
      - 6363:6363
    restart: unless-stopped
```

The image is hardened: it runs as your PUID/PGID, can run with a read-only root filesystem, and needs no extra capabilities. See `docker-compose.yml` in the repo for the full example.

## Updating

- **Unraid:** Docker tab → Dubbarr → **Force Update** (or wait for the update notice).
- **Compose:** `docker compose pull && docker compose up -d`.

The version shows at the bottom of the sidebar. Your settings and history are in `/config` and survive updates.

Next: **[Getting Started](Getting-Started)**
