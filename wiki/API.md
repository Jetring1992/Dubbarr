# API

Dubbarr has a small JSON API, used by its own pages, the Sonarr/Radarr webhooks, [Subarr](Subarr) and your scripts.

## Authentication

Send the API key (**Settings → Security → API Key**) as a header:

```
X-Api-Key: YOUR_KEY
```

or as `?apikey=YOUR_KEY`. Requests with the key need no login or CSRF token. Without it, the API answers `401`.

## Status

| Method | Path | What it does |
|---|---|---|
| GET | `/api/health` | `{"ok": true}` when Dubbarr is up (no key needed) |
| GET | `/api/status` | Version, busy/paused, queue size, and the running task with its progress |

## Tasks

| Method | Path | Body | What it does |
|---|---|---|---|
| GET | `/api/tasks` | | What's running and waiting (below) |
| POST | `/api/tasks/stop` | | Stop the running task at its next step; a running Whisper is stopped right away |
| POST | `/api/tasks/cancel` | `{"ids": [12, 13]}` · `{"lane": "whisper"}` · `{"kind": "probe_item"}` · `{"all": true}` | Drop waiting tasks. `lane` and `kind` can be combined. Episodes marked *Queued* go back to their status |
| POST | `/api/tasks/clear` | | Same as `cancel` with `{"all": true}` |
| POST | `/api/tasks/next` | `{"id": 12}` | Move a waiting task to the very front: it runs next, even while paused |
| POST | `/api/pause` | `{"paused": true}` | Pause or resume background work (your clicks still run) |

`GET /api/tasks` returns:

```json
{
  "now": {"label": "Check languages: Naruto", "for": 312, "stopping": false,
          "done": 34, "total": 220, "since_update": 4},
  "lanes": [
    {"lane": "urgent", "title": "Your clicks", "note": "…", "total": 1,
     "jobs": [{"id": 41, "kind": "try", "label": "Try again: Dan Da Dan S01E02"}],
     "kinds": [{"kind": "try", "name": "Try again", "n": 1}]},
    {"lane": "sync", …}, {"lane": "checks", …}, {"lane": "whisper", …}
  ],
  "queued": 81, "paused": false, "schedule_open": true
}
```

Lanes run in this order: **urgent** (your clicks: Try again, searches, Whisper checks, restores), **sync** (scans), **checks** (dub checks, stripping, Subarr's subtitle removals), **whisper** (Check languages / Check unknown). `jobs` lists the first 200 of each lane; `total` is the full count. `now` is `null` when nothing is running. Dubbarr has no hours window, so `schedule_open` is always `true`.

## Library actions

| Method | Path | Body |
|---|---|---|
| POST | `/api/scan` | Scan everything monitored |
| POST | `/api/sync` | Sync the library from Sonarr/Radarr |
| POST | `/api/items/monitor` | `{"app", "ids": [...], "monitored": true}` |
| POST | `/api/items/scan` | `{"app", "ids": [...]}` re-check files |
| POST | `/api/items/probe` | `{"app", "ids": [...]}` Check languages (read-only) |
| POST | `/api/items/probe-unknown?app=sonarr` | Check every unmonitored item with unknown audio |
| POST | `/api/items/whisper` | `{"app", "item_id", "episode_ids": [...]}` Check with Whisper |
| POST | `/api/items/search` | `{"app", "item_id", "episode_ids": [...]}` search and replace |
| POST | `/api/items/search-season` | `{"app", "item_id", "season"}` |
| POST | `/api/items/releases` | `{"app", "item_id", "episode_ids"}` interactive search results |
| POST | `/api/items/grab` | `{"app", "item_id", "episode_ids", "guid"}` grab one of them |
| POST | `/api/items/strip` | `{"app", "ids": [...]}` strip tracks |
| POST | `/api/slots/{try,reset,stop,accept,strip}` | `{"app", "ids": [...]}` per episode |
| POST | `/api/replaced/{id}/restore` | Put back a replaced file's original |
| POST | `/api/strips/{id}/restore` | Put back a stripped file's original |

## Health and unlinked files

| Method | Path | |
|---|---|---|
| GET | `/api/checks` | Everything Health checks: `{"checks": [{group, name, state: ok\|warn\|error\|off, detail, fix}], "unlinked": [...]}` |
| POST | `/api/checks/whisper` | Run Whisper on a sample: `{"ok", "msg"}` |
| POST | `/api/unlinked/scan` | `{}` look everywhere, or `{"app", "item_id"}` one folder |
| POST | `/api/unlinked/import` | `{"app", "path"}` one listed file, or `{"all": true}` every matched one |

`GET /api/health` stays a plain `{"status": "ok"}` for Docker's health check, with no login.

## Prefer dubbed releases

| Method | Path | |
|---|---|---|
| GET | `/api/customformat/{sonarr,radarr}` | Whether the format exists, and each quality profile's score |
| POST | `/api/customformat/{sonarr,radarr}` | `{"profiles": [ids], "score": 100}` apply, or `{"remove": true}` |

## Webhooks

`POST /api/webhook/sonarr` and `/api/webhook/radarr` (with `?apikey=`): point Sonarr/Radarr's *Connect → Webhook* here (On Import, On Upgrade, On Series/Movie Added).

## Subarr

`/api/peer/*`: hello (with `features`), files, nodub, strip, lock and unlock. See [Subarr](Subarr) and the top of `app/peer.py` in the repo.
