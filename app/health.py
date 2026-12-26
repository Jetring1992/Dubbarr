"""Health: one list of everything Dubbarr depends on, each with what's wrong and how to fix it.
Like Sonarr's System → Status. Checks run side by side with short timeouts, so a server that's down doesn't stall
the page; the last result is kept for the sidebar badge."""
import concurrent.futures as cf
import os
import shutil
import time

import httpx

from . import arr, db, filters, lang, peer, settings, unlinked

LAST = {"at": 0, "errors": 0, "warnings": 0}


def _r(group, name, state, detail, fix="", link=""):
    return {"group": group, "name": name, "state": state, "detail": detail, "fix": fix, "link": link}


def _guess_mapping(arr_path):
    """Sonarr/Radarr call it /tv/Anime; Dubbarr can't see that. Look a few levels under /media for a folder with
    the same name and suggest the path mapping that would make it line up."""
    want = os.path.basename(arr_path.rstrip("/"))
    if not want or not os.path.isdir("/media"):
        return None
    for root, dirs, _ in os.walk("/media"):
        depth = root.count("/") - 1
        if want in dirs:
            return f"{arr_path.rstrip('/')}={os.path.join(root, want)}"
        dirs[:] = [d for d in dirs if not d.startswith(".")] if depth < 2 else []
    return None


def _needs_write():
    if settings.get("replace_keep_originals") or settings.get("strip_default"):
        return True
    return any(f.get("strip") for f in filters.all_filters())


def check_arr(app):
    name = app.title()
    c = arr.client(app)
    if not c.configured:
        return [_r(name, f"{name} connection", "off", "Not set up.", "Add its URL and API key in Settings.", "/settings")]
    out = []
    try:
        st = c.get("/system/status", timeout=8) or {}
    except arr.ArrError as e:
        return [_r(name, f"{name} connection", "error", str(e),
                   f"Check the URL and API key in Settings, and that {name} is running. If you changed {name}'s port, "
                   "update it here.", "/settings")]
    ver = str(st.get("version") or "?")
    out.append(_r(name, f"{name} connection", "ok", f"Connected, version {ver}."))
    if app == "sonarr" and ver[:1].isdigit() and int(ver.split(".")[0]) < 4:
        out.append(_r(name, "Custom formats", "warn", f"Sonarr {ver} has no custom formats, so “Prefer dubbed "
                      "releases” can't be used.", "Update Sonarr to v4."))
    try:
        roots = c.get("/rootfolder", timeout=8) or []
    except arr.ArrError:
        roots = []
    write = _needs_write()
    for rf in roots:
        p = (rf.get("path") or "").rstrip("/")
        if not p:
            continue
        local = settings.map_path(p)
        shown = p if local == p else f"{p} (in Dubbarr: {local})"
        if not os.path.isdir(local):
            guess = _guess_mapping(p)
            out.append(_r(name, f"Folder {p}", "error", f"Dubbarr can't see {shown}, so it can't read these files "
                          "itself (Whisper, track stripping and keeping originals won't work for them).",
                          (f"Add this line under Settings → Detection → Path mappings:  {guess}" if guess else
                           "Mount your media in Dubbarr at the same path, or add a path mapping in Settings → "
                           "Detection (Sonarr/Radarr's path=Dubbarr's path)."), "/settings"))
            continue
        if write and not os.access(local, os.W_OK):
            out.append(_r(name, f"Folder {p}", "warn", f"{shown} is read-only for Dubbarr.",
                          "Keeping originals of replaced files and track stripping need read/write: set the Media path "
                          "to Read/Write in the Unraid template.", ""))
        else:
            out.append(_r(name, f"Folder {p}", "ok", f"Found {shown}" + (", read/write." if write else ".")))
    return out


def check_plex():
    url = (settings.get("plex_url") or "").rstrip("/")
    token = settings.get("plex_token")
    if not (url and token):
        return [_r("Plex", "Plex", "off", "Not set up (optional). Without it Plex notices replaced files on its own "
                   "next scan.", "", "/settings")]
    try:
        r = httpx.get(f"{url}/library/sections", headers={"X-Plex-Token": token, "Accept": "application/json"},
                      timeout=8)
    except httpx.HTTPError as e:
        return [_r("Plex", "Plex", "error", f"Unreachable ({e.__class__.__name__}).", "Check the Plex URL in Settings.",
                   "/settings")]
    if r.status_code == 401:
        return [_r("Plex", "Plex", "error", "Plex rejected the token.", "Get a fresh X-Plex-Token and save it in "
                   "Settings.", "/settings")]
    if r.status_code >= 400:
        return [_r("Plex", "Plex", "error", f"Plex returned HTTP {r.status_code}.", "", "/settings")]
    try:
        n = len(r.json().get("MediaContainer", {}).get("Directory", []))
    except ValueError:
        n = 0
    return [_r("Plex", "Plex", "ok", f"Connected, {n} librar{'y' if n == 1 else 'ies'}.")]


def check_subarr():
    if not peer.configured():
        return [_r("Subarr", "Subarr", "off", "Not set up (optional).", "", "/settings")]
    try:
        v = peer.hello().get("version", "?")
        return [_r("Subarr", "Subarr", "ok", f"Connected, version {v}.")]
    except RuntimeError as e:
        return [_r("Subarr", "Subarr", "error", str(e) + ".", "Check Subarr's URL and API key in Settings. If you "
                   "changed Subarr's port, update it here.", "/settings")]


def check_local():
    out = []
    for tool in ("ffprobe", "ffmpeg"):
        out.append(_r("Dubbarr", tool, "ok" if shutil.which(tool) else "error",
                      "Installed." if shutil.which(tool) else "Missing from the container.",
                      "" if shutil.which(tool) else "Pull the latest image."))
    if not settings.get("whisper_enabled"):
        out.append(_r("Dubbarr", "Whisper", "warn", "Turned off: untagged and mislabeled tracks can't be identified.",
                      "Turn it on in Settings → Detection.", "/settings"))
    elif lang.whisper_available():
        out.append(_r("Dubbarr", "Whisper", "ok", f"Installed ({settings.get('whisper_model') or 'base'} model). Use "
                      "“Test Whisper” to run it on a sample."))
    else:
        out.append(_r("Dubbarr", "Whisper", "error", "Not installed in this image.", "Pull the latest image."))
    try:
        free = shutil.disk_usage(db.CONFIG_DIR).free
        gb = free / 1024 ** 3
        out.append(_r("Dubbarr", "Config disk", "ok" if gb >= 1 else "warn", f"{gb:.1f} GB free for /config.",
                      "" if gb >= 1 else "Free some space on the appdata disk: the database and nightly backups live "
                      "there."))
    except OSError:
        pass
    n = unlinked.count()
    last = float(settings.get("last_unlinked") or 0)
    out.append(_r("Dubbarr", "Unlinked files", "warn" if n else "ok",
                  (f"{n} file(s) sit in your folders but aren't linked in Sonarr/Radarr (they show as Missing there)."
                   if n else "Every file Dubbarr looked at is linked in Sonarr/Radarr.") +
                  (f" Last looked {_ago(last)}." if last else " Not looked yet."),
                  "Import them below." if n else "", "#unlinked" if n else ""))
    return out


def _ago(ts):
    d = max(0, time.time() - ts)
    return "just now" if d < 120 else f"{int(d // 60)} min ago" if d < 3600 else f"{int(d // 3600)} h ago"


def run():
    jobs = [lambda: check_arr("sonarr"), lambda: check_arr("radarr"), check_plex, check_subarr, check_local]
    results = []
    with cf.ThreadPoolExecutor(max_workers=len(jobs)) as ex:
        futs = [ex.submit(j) for j in jobs]
        for f in futs:
            try:
                results += f.result(timeout=20)
            except Exception as e:  # noqa: BLE001
                results.append(_r("Dubbarr", "Health check", "error", f"{e.__class__.__name__}: {e}"))
    LAST.update(at=time.time(), errors=sum(r["state"] == "error" for r in results),
                warnings=sum(r["state"] == "warn" for r in results))
    return results
