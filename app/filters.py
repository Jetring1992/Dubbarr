"""Sonarr-style custom filters. Conditions only use preset fields and operators; nothing is eval'd."""
from . import db, languages

FIELDS = {
    "tag": {"label": "Tag", "apps": ["sonarr", "radarr"], "list": True},
    "series_type": {"label": "Series type", "apps": ["sonarr"], "options": ["anime", "standard", "daily"]},
    "genre": {"label": "Genre", "apps": ["sonarr", "radarr"], "list": True},
    "original_language": {"label": "Original language", "apps": ["sonarr", "radarr"]},
    "root_folder": {"label": "Root folder", "apps": ["sonarr", "radarr"]},
    "quality_profile": {"label": "Quality profile", "apps": ["sonarr", "radarr"]},
    "network": {"label": "Network / studio", "apps": ["sonarr", "radarr"]},
    "audio_language": {"label": "Has audio language", "apps": ["sonarr", "radarr"], "list": True},
    "subtitle_language": {"label": "Has subtitle language", "apps": ["sonarr", "radarr"], "list": True},
    "year": {"label": "Year", "apps": ["sonarr", "radarr"], "number": True},
    "title": {"label": "Title", "apps": ["sonarr", "radarr"]},
    "status": {"label": "Language status", "apps": ["sonarr", "radarr"],
               "options": ["ok", "missing", "replacing", "waiting", "review", "gave_up", "unscanned"]},
}

OPS = {
    "is": "is",
    "is_not": "is not",
    "contains": "contains",
    "not_contains": "doesn't contain",
    "any_of": "is any of",
    "gt": "greater than",
    "lt": "less than",
}


def _values(item, field):
    meta = db.jload(item.get("meta"), {}) or {}
    if field == "status":
        v = item.get("status")
    elif field == "title":
        v = item.get("title")
    elif field == "year":
        v = item.get("year")
    else:
        v = meta.get(field)
    if v is None:
        return []
    if isinstance(v, list):
        return [str(x).lower() for x in v]
    return [str(v).lower()]


def match_condition(item, cond):
    field, op, value = cond.get("field"), cond.get("op"), str(cond.get("value", "")).strip().lower()
    if field not in FIELDS or op not in OPS:
        return False
    vals = _values(item, field)
    if op in ("gt", "lt"):
        try:
            n, target = float(vals[0]), float(value)
        except (IndexError, ValueError):
            return False
        return n > target if op == "gt" else n < target
    if op == "is":
        return value in vals
    if op == "is_not":
        return value not in vals
    if op == "contains":
        return any(value in v for v in vals)
    if op == "not_contains":
        return not any(value in v for v in vals)
    if op == "any_of":
        wanted = {w.strip() for w in value.split(",") if w.strip()}
        return bool(wanted & set(vals))
    return False


def matches(item, flt):
    if flt.get("app") not in ("both", item.get("app")):
        return False
    conds = db.jload(flt.get("conditions"), []) or []
    if not conds:
        return True
    results = [match_condition(item, c) for c in conds]
    return all(results) if flt.get("match") == "all" else any(results)


def all_filters():
    return db.q("SELECT * FROM filters ORDER BY name COLLATE NOCASE")


def get(fid):
    return db.q1("SELECT * FROM filters WHERE id=?", (fid,))


def item_flags(item, flist=None):
    """What the matching filters say about an item: auto_replace and whisper."""
    flist = flist if flist is not None else all_filters()
    hits = [f for f in flist if matches(item, f)]
    primary, secondary = languages.primary(), None
    for f in hits:  # first filter (by name) that sets a language wins
        if f.get("primary_language") in languages.LANGS:
            primary = f["primary_language"]
            if f.get("secondary_languages") is not None:
                secondary = db.jload(f["secondary_languages"], [])
            break
    if secondary is None:
        for f in hits:
            if f.get("secondary_languages") is not None:
                secondary = db.jload(f["secondary_languages"], [])
                break
    if secondary is None:
        secondary = languages.secondaries()
    secondary = [c for c in secondary if c in languages.LANGS and c != primary]
    from . import settings
    return {
        "auto_replace": any(f["auto_replace"] for f in hits),
        "whisper": (not hits) or any(f["whisper"] for f in hits),
        "filters": [f["name"] for f in hits],
        "primary": primary,
        "secondary": secondary,
        "keep": [primary] + secondary,
        "languages": [primary],
        "lang_name": languages.name(primary),
        "keep_name": " + ".join(languages.name(c) for c in [primary] + secondary),
        "strip": any(f.get("strip") for f in hits) if hits else bool(settings.get("strip_default")),
    }


def clean(data):
    """Validate a filter coming from the browser."""
    conds = []
    for c in (data.get("conditions") or [])[:20]:
        if c.get("field") in FIELDS and c.get("op") in OPS:
            conds.append({"field": c["field"], "op": c["op"], "value": str(c.get("value", ""))[:200]})
    return {
        "name": (str(data.get("name") or "").strip() or "Untitled")[:60],
        "app": data.get("app") if data.get("app") in ("both", "sonarr", "radarr") else "both",
        "match": "all" if data.get("match") == "all" else "any",
        "conditions": conds,
        "auto_monitor": 1 if data.get("auto_monitor") else 0,
        "auto_replace": 1 if data.get("auto_replace") else 0,
        "whisper": 1 if data.get("whisper", True) else 0,
        "pinned": 1 if data.get("pinned") else 0,
        "scan_on_save": 1 if data.get("scan_on_save") else 0,
        "primary_language": data.get("primary_language") if data.get("primary_language") in languages.LANGS else "",
        "secondary_languages": None if data.get("secondary_default", True) else
        [c for c in (data.get("secondary_languages") or []) if c in languages.LANGS][:10],
        "strip": 1 if data.get("strip") else 0,
    }
