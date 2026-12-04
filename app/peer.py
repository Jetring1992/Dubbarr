"""The sister app: Subarr <-> Dubbarr.

Optional. Each app works on its own; if the other one isn't set up or can't be reached, nothing waits on it.

The two talk over a small HTTP API, each with the other's API key (X-Api-Key):
  GET  /api/peer/hello                          who's there
  GET  /api/peer/files?app=sonarr&item_id=12    status of every file of a show/movie, keyed by Sonarr/Radarr file id
  GET  /api/peer/nodub?app=sonarr               (Dubbarr) files with no audio in your language
  POST /api/peer/lock    {"key", "owner"}       "I'm about to rewrite this video": 409 if the other is busy with it
  POST /api/peer/unlock  {"key", "owner"}
  GET  /api/peer/subs_policy                    (Subarr) which subtitles to keep:
                                                {"keep_all": bool, "languages": ["eng", ...]}
  POST /api/peer/strip   {"app", "file_id", "path", "tracks": [{"n", "codec", "lang", "title", "why"}], "by"}
                                                (Dubbarr) remove these subtitle tracks in your next remux of the
                                                file: 202 queued, 409 busy, 4xx refused

hello also lists "features", so each side only uses what the other has.

Both apps rewrite videos (Dubbarr strips extra tracks, Subarr strips a bad embedded subtitle), so before either
rebuilds a file it takes the lock on its own side and asks the other app for it too. Whoever gets it first goes;
the other waits.

This file is the same in both apps apart from ME/OTHER.
"""
import contextlib
import logging
import threading
import time

import httpx

from . import settings

ME, OTHER = "dubbarr", "subarr"
LOCK_TTL = 3 * 3600          # a lock that's never released (crash) expires
WAIT = 30 * 60               # how long to wait for the other app to finish with a file
log = logging.getLogger("subarr.peer")

_locks = {}                   # key -> (owner, expires)
_lk = threading.Lock()


class Busy(Exception):
    pass


def key(app, file_id):
    return f"{app}:{int(file_id)}"


def url():
    return (settings.get(f"{OTHER}_url") or "").rstrip("/")


def api_key():
    return settings.get(f"{OTHER}_api_key") or ""


def configured():
    return bool(url() and api_key())


def _req(method, path, timeout=5, base=None, key_=None, **kw):
    base = (base or url()).rstrip("/")
    k = key_ or api_key()
    if not (base and k):
        return None
    try:
        return httpx.request(method, base + path, headers={"X-Api-Key": k}, timeout=timeout, **kw)
    except httpx.HTTPError as e:
        log.info("%s unreachable: %s", OTHER, e.__class__.__name__)
        return None


def hello(base=None, key_=None):
    """For the Test button: {'app': ..., 'version': ...} or raises with a readable reason."""
    r = _req("GET", "/api/peer/hello", base=base, key_=key_)
    if r is None:
        raise RuntimeError(f"{OTHER.title()} unreachable")
    if r.status_code == 401:
        raise RuntimeError(f"{OTHER.title()} rejected the API key")
    if r.status_code == 404:
        raise RuntimeError(f"that {OTHER.title()} is too old to connect (update it)")
    if r.status_code >= 400:
        raise RuntimeError(f"{OTHER.title()} returned HTTP {r.status_code}")
    data = r.json()
    if data.get("app") != OTHER:
        raise RuntimeError(f"that's {data.get('app') or 'something else'}, not {OTHER.title()}")
    return data


def get_json(path, default, **params):
    if not configured():
        return default
    r = _req("GET", path, params=params)
    if r is None or r.status_code != 200:
        return default
    try:
        return r.json()
    except ValueError:
        return default


def files(app, item_id):
    """{file_id (int): info} from the other app for one show/movie. Empty if not set up / unreachable."""
    data = get_json("/api/peer/files", {}, app=app, item_id=item_id)
    out = {}
    for k, v in (data.get("files") or {}).items() if isinstance(data, dict) else []:
        try:
            out[int(k)] = v
        except (TypeError, ValueError):
            pass
    return out


def link(path=""):
    return url() + path if url() else ""


_info = {"t": 0.0, "data": None}


def info(max_age=300):
    """The other app's hello (cached), or None if it isn't set up or reachable. Never raises."""
    if not configured():
        return None
    if time.time() - _info["t"] > max_age:
        try:
            _info["data"] = hello()
        except Exception:  # noqa: BLE001
            _info["data"] = None
        _info["t"] = time.time()
    return _info["data"]


def has(feature):
    return feature in ((info() or {}).get("features") or [])


def subs_policy():
    """(Dubbarr) Subarr's subtitle policy, or None: then use your own settings."""
    if not has("subs_policy"):
        return None
    data = get_json("/api/peer/subs_policy", None)
    return data if isinstance(data, dict) and "keep_all" in data else None


def request_strip(app, file_id, path, tracks):
    """(Subarr) ask Dubbarr to remove these subtitle tracks in its remux. True if it took the job."""
    if not has("strip_request"):
        return False
    r = _req("POST", "/api/peer/strip", timeout=15,
             json={"app": app, "file_id": int(file_id), "path": path, "tracks": tracks, "by": ME})
    return r is not None and r.status_code in (200, 202)


# ------------------------------------------------------------------ the shared file lock

def take(k, owner):
    now = time.time()
    with _lk:
        for kk in [kk for kk, (_, exp) in _locks.items() if exp < now]:
            del _locks[kk]
        cur = _locks.get(k)
        if cur and cur[0] != owner:
            return False
        _locks[k] = (owner, now + LOCK_TTL)
        return True


def release(k, owner):
    with _lk:
        cur = _locks.get(k)
        if cur and cur[0] == owner:
            del _locks[k]


@contextlib.contextmanager
def file_lock(app, file_id, wait=WAIT, poll=20):
    """Hold the video for a rewrite: here, and in the other app if it's connected. Raises Busy after `wait`."""
    k = key(app, file_id)
    deadline = time.time() + wait
    while True:
        if take(k, ME):
            r = _req("POST", "/api/peer/lock", json={"key": k, "owner": ME}) if configured() else None
            if r is None or r.status_code != 409:
                break  # got it (or the other app isn't there: nothing to coordinate with)
            release(k, ME)
        if time.time() >= deadline:
            raise Busy(f"{OTHER.title()} is working on this file")
        time.sleep(poll)
    try:
        yield
    finally:
        release(k, ME)
        if configured():
            _req("POST", "/api/peer/unlock", json={"key": k, "owner": ME})
