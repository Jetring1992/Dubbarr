"""Optional: ask Plex to refresh a folder after Dubbarr removes a file, so it disappears quickly."""
import logging
import os

import httpx

from . import settings

log = logging.getLogger("dubbarr.plex")


def refresh(path):
    url = (settings.get("plex_url") or "").rstrip("/")
    token = settings.get("plex_token")
    if not (url and token and path):
        return
    folder = os.path.dirname(settings.map_path(path, "plex_path_mappings"))
    headers = {"X-Plex-Token": token, "Accept": "application/json"}
    try:
        secs = httpx.get(f"{url}/library/sections", headers=headers, timeout=15).json()
        for d in secs.get("MediaContainer", {}).get("Directory", []):
            for loc in d.get("Location", []):
                root = loc.get("path", "").rstrip("/")
                if root and (folder == root or folder.startswith(root + "/")):
                    httpx.get(f"{url}/library/sections/{d['key']}/refresh",
                              params={"path": folder}, headers=headers, timeout=15)
                    return
    except (httpx.HTTPError, ValueError) as e:
        log.warning("plex refresh failed: %s", e.__class__.__name__)
