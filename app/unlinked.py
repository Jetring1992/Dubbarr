"""Files sitting in a show's or movie's folder that Sonarr/Radarr never linked (copied in by hand, an import that
failed half-way). Sonarr/Radarr then say the episode or movie is Missing, and Dubbarr can't check it.

Dubbarr asks Sonarr/Radarr's own Manual Import what it sees in the folder (so matching and naming stay theirs), keeps
the list, and imports a file on request, filling in the language from the file itself when Sonarr/Radarr couldn't
tell (their Import button stays greyed out until a language is picked, which is the usual reason it "won't import").
"""
import json
import logging
import os
import subprocess
import time

from . import arr, db, lang, languages, settings

log = logging.getLogger("dubbarr.unlinked")

VIDEO = (".mkv", ".mp4", ".avi", ".m4v", ".ts", ".m2ts", ".wmv", ".mov", ".webm", ".mpg", ".mpeg")
MIN_SIZE = 50 * 1024 * 1024  # smaller video files are samples or extras

def _videos(folder, deep):
    """Video files Dubbarr can see in the folder (hidden folders such as .dubbarr-recycle are skipped)."""
    out = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d.lower() not in ("sample", "samples", "extras", "featurettes")]
        for f in files:
            if f.lower().endswith(VIDEO) and "sample" not in f.lower():
                try:
                    if os.path.getsize(os.path.join(root, f)) >= MIN_SIZE:
                        out.append(os.path.join(root, f))
                except OSError:
                    pass
        if not deep:
            break
    return out


def worth_asking(app, item):
    """Cheap pre-check, so Sonarr/Radarr's Manual Import is only asked about folders that may hold a stray file.
    When Dubbarr can't see the media at all, it asks for anything Sonarr/Radarr reports missing."""
    meta = db.jload(item.get("meta"), {}) or {}
    path, root = meta.get("path"), meta.get("root_folder")
    if not path:
        return False
    if app == "radarr":
        missing = not meta.get("has_file")
    else:
        missing = (meta.get("episode_files") or 0) < (meta.get("episodes") or 0)
    local_root = settings.map_path(root) if root else None
    if not (local_root and os.path.isdir(local_root)):
        return missing  # can't look on disk: go by what Sonarr/Radarr say
    local = settings.map_path(path)
    if not os.path.isdir(local):
        return False
    vids = _videos(local, deep=app == "sonarr")
    if app == "radarr":
        return missing and bool(vids)
    return len(vids) > (meta.get("episode_files") or 0)


def _info(app, f):
    rej = [r.get("reason") if isinstance(r, dict) else str(r) for r in f.get("rejections") or []]
    eps = f.get("episodes") or []
    labels = [f"S{e.get('seasonNumber', 0):02d}E{e.get('episodeNumber', 0):02d}" for e in eps]
    matched = bool(eps) if app == "sonarr" else bool(f.get("movie"))
    return {"labels": labels, "matched": matched, "size": f.get("size") or 0,
            "quality": ((f.get("quality") or {}).get("quality") or {}).get("name") or "Unknown",
            "languages": [x.get("name") for x in f.get("languages") or [] if x.get("name") and x.get("id")],
            "rejections": [r for r in rej if r][:4]}


def scan_item(app, item_id, c=None):
    """Ask Sonarr/Radarr's Manual Import about one folder and store what's not linked. Returns how many."""
    c = c or arr.client(app)
    item = db.q1("SELECT * FROM items WHERE app=? AND item_id=?", (app, item_id))
    if not item:
        return 0
    folder = (db.jload(item["meta"], {}) or {}).get("path")
    if not folder:
        return 0
    try:
        found = c.manual_import_scan(folder, item_id)
    except arr.ArrError as e:
        log.info("manual import scan of %s failed: %s", folder, e)
        return 0
    db.x("DELETE FROM unlinked WHERE app=? AND item_id=?", (app, item_id))
    n = 0
    for f in found if isinstance(found, list) else []:
        p = f.get("path") or ""
        if not p or "/." in p.replace("\\", "/"):  # Dubbarr's own recycle folders and other hidden ones
            continue
        if (f.get("size") or MIN_SIZE) < MIN_SIZE:
            continue
        db.x("INSERT OR REPLACE INTO unlinked (app, item_id, path, rel, info, ts) VALUES (?,?,?,?,?,?)",
             (app, item_id, p, f.get("relativePath") or os.path.basename(p), json.dumps(_info(app, f)), time.time()))
        n += 1
    return n


def rows(app=None, item_id=None):
    sql, args = "SELECT * FROM unlinked", []
    if app:
        sql += " WHERE app=?"
        args.append(app)
        if item_id is not None:
            sql += " AND item_id=?"
            args.append(item_id)
    out = []
    for r in db.q(sql + " ORDER BY app, item_id, rel", args):
        r["info"] = db.jload(r["info"], {}) or {}
        out.append(r)
    return out


def count():
    return (db.q1("SELECT COUNT(*) n FROM unlinked") or {}).get("n", 0)


# ------------------------------------------------------------------ importing

def _arr_language(c_langs, code):
    want = languages.name(code).lower()
    for x in c_langs:
        if str(x.get("name", "")).lower() == want:
            return {"id": x["id"], "name": x["name"]}
    return None


def file_languages(c, path, item):
    """The file's audio languages as Sonarr/Radarr language objects: read from the file, else the show's own
    original language. Used when Sonarr/Radarr couldn't tell (their 'Unknown')."""
    c_langs = c.languages()
    codes = []
    for t in lang.probe(settings.map_path(path)) or []:
        code = languages.canonical(t.get("lang"))
        if code and code not in codes:
            codes.append(code)
    out = [x for x in (_arr_language(c_langs, code) for code in codes) if x]
    if not out:
        orig = languages.canonical((db.jload(item["meta"], {}) or {}).get("original_language"))
        x = _arr_language(c_langs, orig) if orig else None
        out = [x] if x else []
    return out


def _height(path):
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=height",
                            "-of", "csv=p=0", path], capture_output=True, text=True, timeout=30, check=False)
        return int((r.stdout or "0").split()[0])
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
        return 0


def guess_quality(c, path):
    """Sonarr/Radarr said Unknown: pick the WEB quality matching the video's height (a safe middle choice)."""
    h = _height(settings.map_path(path))
    if not h:
        return None
    res = min((480, 576, 720, 1080, 2160), key=lambda r: abs(r - h))
    defs = [d.get("quality") or {} for d in c.quality_definitions()]
    for want in ("web", "webdl", "hdtv", "bluray"):
        for q in defs:
            if q.get("resolution") == res and str(q.get("source", "")).lower() == want:
                return {"quality": q, "revision": {"version": 1, "real": 0, "isRepack": False}}
    return None


def import_file(app, item_id, path, wait=45):
    """Import one stray file through Sonarr/Radarr's Manual Import. Returns (ok, message)."""
    c = arr.client(app)
    item = db.q1("SELECT * FROM items WHERE app=? AND item_id=?", (app, item_id))
    if not item:
        return False, "That show or movie isn't in Dubbarr any more."
    folder = (db.jload(item["meta"], {}) or {}).get("path") or os.path.dirname(path)
    entry = next((f for f in c.manual_import_scan(folder, item_id) or [] if f.get("path") == path), None)
    if not entry:
        db.x("DELETE FROM unlinked WHERE app=? AND path=?", (app, path))
        return False, "Sonarr/Radarr don't see that file any more (it may have been imported or moved already)."
    langs = [x for x in entry.get("languages") or [] if x.get("id")]
    filled = []
    if not langs:
        langs = file_languages(c, path, item)
        filled.append("language " + " + ".join(x["name"] for x in langs) if langs else "")
    quality = entry.get("quality") or {}
    if not ((quality.get("quality") or {}).get("id")):
        q = guess_quality(c, path)
        if q:
            quality = q
            filled.append(f"quality {q['quality'].get('name')}")
    if not langs:
        return False, "Couldn't tell the file's language. Pick one in Sonarr/Radarr's Manual Import."
    f = {"path": path, "quality": quality, "languages": langs, "releaseGroup": entry.get("releaseGroup") or "",
         "indexerFlags": entry.get("indexerFlags") or 0, "downloadId": entry.get("downloadId") or ""}
    if app == "sonarr":
        eps = [e["id"] for e in entry.get("episodes") or [] if e.get("id")]
        if not eps:
            return False, "Sonarr can't tell which episode this is. Match it in Sonarr → Wanted → Manual Import."
        f.update({"seriesId": item_id, "episodeIds": eps, "releaseType": entry.get("releaseType") or "singleEpisode"})
    else:
        f["movieId"] = item_id
    cmd = c.command("ManualImport", files=[f], importMode="auto") or {}
    state = cmd.get("status") or "queued"
    deadline = time.time() + wait
    while cmd.get("id") and state not in ("completed", "failed", "aborted", "cancelled") and time.time() < deadline:
        time.sleep(2)
        state = (c.command_status(cmd["id"]) or {}).get("status") or state
    if state in ("failed", "aborted", "cancelled"):
        return False, f"{app.title()} couldn't import it ({state}). Its System → Logs say why."
    db.x("DELETE FROM unlinked WHERE app=? AND path=?", (app, path))
    extra = [x for x in filled if x]
    return True, (f"{app.title()} imported {os.path.basename(path)}" +
                  (f" (Dubbarr filled in the {' and '.join(extra)} from the file)" if extra else "") + ".")
