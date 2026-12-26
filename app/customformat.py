"""'Prefer dubbed releases': one custom format in Sonarr/Radarr, scored in the quality profiles you pick, so they grab
releases that look like they carry your language in the first place (fewer wrong files for Dubbarr to replace).

The format matches when Sonarr/Radarr parse your language from the release, or the release name says so the way
Dubbarr reads names (ENG, English, Dubbed, Dual Audio, Multi…; "Multi-Subs" doesn't count). It only adds a score:
nothing is rejected, and the minimum score of each profile is left alone.
"""
from . import arr, languages, settings

PREFIX = "Dubbarr: "


def name():
    return f"{PREFIX}{languages.name(languages.primary())} audio"


def supported(c):
    """Sonarr v3 has no custom formats (v4 does)."""
    try:
        c.custom_formats()
        return True
    except arr.ArrError as e:
        if "HTTP 404" in str(e) or "HTTP 405" in str(e):
            return False
        raise


def _spec(schema, impl, label, value):
    tpl = next((s for s in schema if s.get("implementation") == impl), None)
    if not tpl:
        raise arr.ArrError(f"this version has no {impl}")
    fields = [dict(f) for f in tpl.get("fields") or []]
    for f in fields:
        if f.get("name") == "value":
            f["value"] = value
    if not any(f.get("name") == "value" for f in fields):
        fields.append({"name": "value", "value": value})
    return {"name": label, "implementation": impl, "implementationName": tpl.get("implementationName", impl),
            "negate": False, "required": False, "fields": fields}


def build(c):
    code = languages.primary()
    lname = languages.name(code)
    schema = c.custom_format_schema()
    lid = next((x["id"] for x in c.languages() if str(x.get("name", "")).lower() == lname.lower()), None)
    specs = []
    if lid is not None:
        specs.append(_spec(schema, "LanguageSpecification", f"{lname} (parsed)", lid))
    specs.append(_spec(schema, "ReleaseTitleSpecification", f"{lname} in the name",
                       languages.release_rx([code], include_multi=True).pattern))
    return {"name": name(), "includeCustomFormatWhenRenaming": False, "specifications": specs}


def ours(c):
    """Dubbarr's format(s): the current one first. An older one (your language changed) is cleaned up on Apply."""
    all_cf = [f for f in c.custom_formats() if str(f.get("name", "")).startswith(PREFIX)]
    return sorted(all_cf, key=lambda f: f.get("name") != name())


def status(app):
    """{'supported', 'name', 'exists', 'profiles': [{id, name, score}], 'score'} for the Settings page."""
    c = arr.client(app)
    if not c.configured:
        return {"configured": False}
    if not supported(c):
        return {"configured": True, "supported": False}
    mine = ours(c)
    cf = mine[0] if mine and mine[0].get("name") == name() else None
    profiles = []
    for p in c.profiles_full():
        score = 0
        if cf:
            score = next((i.get("score", 0) for i in p.get("formatItems") or [] if i.get("format") == cf["id"]), 0)
        profiles.append({"id": p["id"], "name": p.get("name", ""), "score": score})
    return {"configured": True, "supported": True, "name": name(), "exists": bool(cf), "profiles": profiles,
            "score": int(settings.get("cf_score") or 100)}


def _set_scores(c, cf_id, picked, score):
    changed = 0
    for p in c.profiles_full():
        want = score if p["id"] in picked else 0
        items = p.get("formatItems") or []
        item = next((i for i in items if i.get("format") == cf_id), None)
        if item is None:
            if not want:
                continue
            items.append({"format": cf_id, "name": name(), "score": want})
        elif item.get("score") == want:
            continue
        else:
            item["score"] = want
        p["formatItems"] = items
        c.put(f"/qualityprofile/{p['id']}", p)
        changed += 1
    return changed


def apply(app, profile_ids, score):
    """Create or update the format, give it `score` in the picked profiles and 0 in the rest. Returns a message."""
    c = arr.client(app)
    if not supported(c):
        raise arr.ArrError(f"{app.title()} has no custom formats in this version (Sonarr needs v4)")
    body = build(c)
    mine = ours(c)
    cf = mine[0] if mine and mine[0].get("name") == body["name"] else None
    for old in [f for f in mine if f is not cf]:  # a format for a previous primary language
        _set_scores(c, old["id"], set(), 0)
        c.delete(f"/customformat/{old['id']}")
    if cf:
        cf = c.put(f"/customformat/{cf['id']}", {**body, "id": cf["id"]}) or {**body, "id": cf["id"]}
    else:
        cf = c.post("/customformat", body)
    if not cf or not cf.get("id"):
        raise arr.ArrError(f"{app.title()} didn't save the custom format")
    picked = {int(i) for i in profile_ids}
    _set_scores(c, cf["id"], picked, score)
    saved = dict(settings.get("cf_profiles") or {})
    saved[app] = sorted(picked)
    settings.set("cf_profiles", saved)
    settings.set("cf_score", score)
    n = len(picked)
    return (f"“{body['name']}” is in {app.title()}" +
            (f" with a score of {score} in {n} profile{'s' if n != 1 else ''}." if n else ", scored 0 everywhere."))


def remove(app):
    c = arr.client(app)
    if not supported(c):
        return "Nothing to remove."
    mine = ours(c)
    for cf in mine:
        _set_scores(c, cf["id"], set(), 0)
        c.delete(f"/customformat/{cf['id']}")
    saved = dict(settings.get("cf_profiles") or {})
    saved.pop(app, None)
    settings.set("cf_profiles", saved)
    return f"Removed from {app.title()}." if mine else "It wasn't in " + app.title() + "."
