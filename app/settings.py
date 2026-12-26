"""Settings stored in the database, with environment-variable overrides for secrets."""
import json
import os
import secrets

from . import db

DEFAULTS = {
    "sonarr_url": "",
    "sonarr_api_key": "",
    "radarr_url": "",
    "radarr_api_key": "",
    # security (mirrors Sonarr/Radarr)
    "auth_method": "forms",            # forms | basic | external
    "auth_required": "enabled",        # enabled | disabled_for_local
    "api_key": "",
    "secret_key": "",
    # behaviour
    "dry_run": True,
    "scan_interval_min": 60,
    "max_actions_per_hour": 5,
    "max_attempts": 3,
    "replace_timeout_hours": 48,
    # waiting for dub
    "wait_weekly_weeks": 8,
    "wait_cutoff_months": 0,           # 0 = never stop waiting
    # detection
    "whisper_enabled": True,
    "whisper_model": "base",
    "whisper_threshold": 0.70,
    "whisper_clips": 3,
    "verify_before_replace": True,     # listen to non-English-tagged tracks before deleting anything (mislabeled dubs)
    "path_mappings": "",               # lines of  /path/in/sonarr=/path/in/dubbarr
    "primary_language": "eng",         # required: a file without it gets replaced
    "secondary_languages": [],         # allowed to stay when stripping
    # track stripping (remux, no re-encode)
    "strip_default": False,            # for items no filter covers
    "strip_subtitles": True,
    "strip_auto_hours": 24,            # auto-strip files imported this recently (older: button)
    "strip_skip_hardlinks": True,      # don't rewrite files still hardlinked to a seeding torrent
    "set_default_track": True,         # make the primary-language audio the default track
    "recycle_days": 7,
    "replace_keep_originals": True,   # move a file being replaced into .dubbarr-recycle instead of deleting it
    "replace_keep_days": 14,          # originals of replacements that never resolve are deleted after this
    "replace_auto_restore": True,     # put the kept original back by itself when a replacement doesn't work out
    # subarr (the sister app): subtitle status per episode, shares what each audio track really is, takes turns
    "subarr_url": "",
    "subarr_api_key": "",
    "skip_specials": True,             # season 0 starts unmonitored (often Japanese-only extras)
    "language_keywords": "",           # lines of  spa=regex  to override release-name words
    # notifications (Apprise URLs, one per line)
    "notify_urls": "",
    "notify_events": ["missing", "replaced", "waiting", "dub_found", "gave_up", "review"],
    "digest_enabled": True,
    "last_digest": 0,
    # plex (optional)
    "plex_url": "",
    "plex_token": "",
    "plex_path_mappings": "",
    "last_backup": 0,
    "last_unlinked": 0,
    "cf_score": 100,                   # "Prefer dubbed releases" custom format score
    "cf_profiles": {},                 # {"sonarr": [profile ids], "radarr": [...]} it was applied to
    "default_filters_done": False,
    "default_filter_fix_done": False,
}

SECRET_KEYS = {"sonarr_api_key", "radarr_api_key", "plex_token", "secret_key", "api_key", "subarr_api_key"}

ENV_OVERRIDES = {
    "sonarr_url": "SONARR_URL",
    "sonarr_api_key": "SONARR_API_KEY",
    "radarr_url": "RADARR_URL",
    "radarr_api_key": "RADARR_API_KEY",
    "subarr_url": "SUBARR_URL",
    "subarr_api_key": "SUBARR_API_KEY",
    "plex_url": "PLEX_URL",
    "plex_token": "PLEX_TOKEN",
    "api_key": "DUBBARR_API_KEY",
}


def _secret_file(var):
    """Support Docker secrets: FOO_FILE=/run/secrets/foo."""
    path = os.environ.get(var + "_FILE")
    if path and os.path.isfile(path):
        with open(path) as f:
            return f.read().strip()
    return None


def env_value(key):
    var = ENV_OVERRIDES.get(key)
    if not var:
        return None
    return _secret_file(var) or os.environ.get(var) or None


def get(key):
    ev = env_value(key)
    if ev is not None:
        return ev
    row = db.q1("SELECT value FROM settings WHERE key=?", (key,))
    if row is None:
        return DEFAULTS.get(key)
    try:
        return json.loads(row["value"])
    except ValueError:
        return row["value"]


def set(key, value):  # noqa: A001
    db.x("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
         (key, json.dumps(value)))


def all_public():
    """Settings for the UI. Secrets are masked and never sent to the browser."""
    out = {}
    for k in DEFAULTS:
        v = get(k)
        if k in SECRET_KEYS and k != "api_key":
            out[k] = mask(v)
        else:
            out[k] = v
        out[k + "_from_env"] = env_value(k) is not None
    return out


def mask(v):
    if not v:
        return ""
    return "•" * 8 + str(v)[-4:]


def ensure_bootstrap():
    if not get("default_filters_done"):
        # a ready-made "Anime" filter: checks anime, keeps Japanese as a secondary language, never acts on its own
        if not db.q1("SELECT 1 FROM filters WHERE name='Anime'"):
            db.x("INSERT INTO filters (name, app, match, conditions, auto_monitor, auto_replace, whisper, pinned, "
                 "scan_on_save, primary_language, secondary_languages, strip) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                 ("Anime", "both", "any", json.dumps([
                     {"field": "series_type", "op": "is", "value": "anime"},
                     {"field": "tag", "op": "any_of", "value": "anime"},
                     {"field": "genre", "op": "is", "value": "anime"}]),
                  0, 0, 1, 1, 0, "", json.dumps(["jpn"]), 0))
        set("default_filters_done", True)
        set("default_filter_fix_done", True)
    if not get("default_filter_fix_done"):
        # v1.6.0 created the Anime filter with auto-monitor on, which monitored every anime. Undo that:
        # turn auto-monitor off and unmonitor only what the filter monitored (hand-picked shows stay).
        db.x("UPDATE filters SET auto_monitor=0 WHERE name='Anime'")
        db.x("UPDATE items SET monitored=0, monitor_source=NULL WHERE monitor_source='filter'")
        set("default_filter_fix_done", True)
    if not get("secret_key"):
        set("secret_key", secrets.token_urlsafe(48))
    if not get("api_key"):
        set("api_key", secrets.token_hex(16))


def path_mappings(key="path_mappings"):
    maps = []
    for line in (get(key) or "").splitlines():
        if "=" in line:
            a, b = line.split("=", 1)
            a, b = a.strip(), b.strip()
            if a and b:
                maps.append((a.rstrip("/"), b.rstrip("/")))
    return maps


def map_path(path, key="path_mappings"):
    """Translate a path as Sonarr/Radarr sees it into a path inside this container."""
    if not path:
        return None
    for src, dst in path_mappings(key):
        if path == src or path.startswith(src + "/"):
            return dst + path[len(src):]
    return path
