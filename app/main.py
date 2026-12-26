"""Dubbarr web app."""
import json
import logging
import os
from contextlib import asynccontextmanager
import re
import time
import urllib.parse
from datetime import datetime

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import arr, auth, customformat, db, filters, lang, languages, notify, peer, settings, strip, unlinked
from . import engine as engine_mod
from . import health as health_mod
from .engine import engine

__version__ = "1.16.0"

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")

HERE = os.path.dirname(__file__)


@asynccontextmanager
async def lifespan(_app):
    db.conn()
    settings.ensure_bootstrap()
    if os.environ.get("DUBBARR_NO_WORKER") != "1":
        engine.start()
    yield


app = FastAPI(title="Dubbarr", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=os.path.join(HERE, "static")), name="static")
templates = Jinja2Templates(directory=os.path.join(HERE, "templates"))

STATUS = {
    "ok": ("{} ✓", "ok"),
    "missing": ("Missing {}", "miss"),
    "replacing": ("Replacing", "rep"),
    "waiting": ("Waiting for dub", "wait"),
    "review": ("Needs review", "rev"),
    "gave_up": ("Gave up", "gave"),
    "unscanned": ("Not scanned", "off"),
    "ignored": ("Not monitored", "off"),
    "nofile": ("No file", "off"),
}


def ago(ts):
    if not ts:
        return "Never"
    d = time.time() - ts
    if d < 0:
        d = -d
        if d < 3600:
            return f"in {int(d // 60)} min"
        if d < 86400:
            return f"in {int(d // 3600)} h"
        return f"in {int(d // 86400)} d"
    if d < 60:
        return "just now"
    if d < 3600:
        return f"{int(d // 60)} min ago"
    if d < 86400:
        return f"{int(d // 3600)} h ago"
    return f"{int(d // 86400)} d ago"


templates.env.filters["ago"] = ago
templates.env.filters["jload"] = lambda s: db.jload(s, []) or []
templates.env.filters["dt"] = lambda ts: datetime.fromtimestamp(ts).strftime("%b %d, %H:%M") if ts else ""
templates.env.globals["STATUS"] = STATUS
templates.env.globals["version"] = __version__
templates.env.globals["lang_choices"] = languages.choices
templates.env.filters["langname"] = languages.name
templates.env.globals["default_lang"] = lambda: languages.name(languages.primary())
templates.env.globals["default_secondary"] = lambda: " + ".join(languages.name(c) for c in languages.secondaries()) or "none"


# ------------------------------------------------------------------ middleware

PUBLIC = ("/static/", "/api/health", "/login", "/setup", "/favicon.ico")


@app.middleware("http")
async def security(request: Request, call_next):
    path = request.url.path
    method = request.method
    request.state.user = None
    request.state.csrf = request.cookies.get(auth.CSRF_COOKIE) or auth.new_csrf()

    if path.startswith("/api/webhook/"):
        if not auth.api_key_ok(request):
            return JSONResponse({"error": "invalid api key"}, status_code=401)
    elif path.startswith(PUBLIC):
        if path == "/setup" and auth.has_user():
            return RedirectResponse("/login", 303)
    elif path.startswith("/api/") and auth.api_key_ok(request):
        request.state.user = "api"
    else:
        if settings.get("auth_method") != "external" and not auth.has_user():
            return RedirectResponse("/setup", 303) if not path.startswith("/api/") else \
                JSONResponse({"error": "setup required"}, status_code=401)
        user = auth.browser_user(request)
        if user is None:
            if settings.get("auth_method") == "basic":
                return Response("Login required", 401, {"WWW-Authenticate": 'Basic realm="Dubbarr"'})
            if path.startswith("/api/"):
                return JSONResponse({"error": "login required"}, status_code=401)
            return RedirectResponse("/login", 303)
        request.state.user = user
        if method not in ("GET", "HEAD", "OPTIONS") and path.startswith("/api/") and not auth.csrf_ok(request):
            return JSONResponse({"error": "bad csrf token"}, status_code=403)

    response = await call_next(request)
    if not request.cookies.get(auth.CSRF_COOKIE):
        response.set_cookie(auth.CSRF_COOKIE, request.state.csrf, samesite="strict", httponly=False,
                            secure=request.url.scheme == "https", max_age=auth.SESSION_AGE)
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'self'")
    return response


@app.exception_handler(Exception)
async def crash_page(request: Request, exc: Exception):
    logging.getLogger("dubbarr").exception("error on %s", request.url.path)
    msg = f"{exc.__class__.__name__}: {exc}"[:500]
    if request.url.path.startswith("/api/"):
        return JSONResponse({"error": msg}, status_code=500)
    from html import escape
    return HTMLResponse(f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Error · Dubbarr</title><link rel="stylesheet" href="/static/style.css"></head><body>
<div class="card authbox"><div class="brand"><img src="/static/logo.svg" alt="" style="width:40px;height:40px"> Dubbarr</div>
<h2>Something went wrong on this page</h2><p class="sub">Send this to the developer:</p>
<code style="white-space:pre-wrap;overflow-wrap:anywhere;background:#0f1114;border:1px solid #2f3540;padding:10px;border-radius:8px">{escape(request.url.path)}\n{escape(msg)}</code>
<a class="btn" href="/" style="justify-content:center">Back to Dubbarr</a></div></body></html>""", status_code=500)


# ------------------------------------------------------------------ page helpers

def counts():
    rows = db.q("SELECT status, COUNT(*) n FROM slots GROUP BY status")
    c = {r["status"]: r["n"] for r in rows}
    c["series"] = (db.q1("SELECT COUNT(*) n FROM items WHERE app='sonarr'") or {}).get("n", 0)
    c["movies"] = (db.q1("SELECT COUNT(*) n FROM items WHERE app='radarr'") or {}).get("n", 0)
    return c


def render(request, name, **ctx):
    cookie = request.state.csrf
    base = {
        "request": request,
        "path": request.url.path,
        "counts": counts(),
        "csrf": cookie,
        "dry_run": settings.get("dry_run"),
        "apps": {a: arr.client(a).configured for a in ("sonarr", "radarr")},
        "subarr_on": peer.configured(),
        "next_scan": engine.next_full_scan,
        "busy": engine.current is not None or engine.queue_size() > 0, "paused": engine.paused,
        "queued": engine.queue_size() + (1 if engine.current is not None else 0),
        "pinned": [f for f in filters.all_filters() if f["pinned"]],
        "user": request.state.user,
        "auth_method": settings.get("auth_method"),
        "health_bad": health_mod.LAST["errors"], "health_warn": health_mod.LAST["warnings"] + (1 if unlinked.count() else 0),
    }
    base.update(ctx)
    return templates.TemplateResponse(request, name, base)


async def body(request):
    try:
        data = await request.json()
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


def ids_of(data):
    out = []
    for v in (data.get("ids") or [])[:5000]:
        try:
            out.append(int(v))
        except (TypeError, ValueError):
            pass
    return out


def app_of(data):
    a = data.get("app")
    return a if a in ("sonarr", "radarr") else None


# ------------------------------------------------------------------ auth pages

@app.get("/setup", response_class=HTMLResponse)
def setup_page(request: Request):
    return templates.TemplateResponse(request, "setup.html", {"request": request, "error": None,
                                                              "csrf": request.state.csrf})


@app.post("/setup")
async def setup_post(request: Request):
    form = await request.form()
    if not auth.csrf_ok(request, form.get("csrf")):
        return RedirectResponse("/setup", 303)
    user, pw, pw2 = (form.get("username") or "").strip(), form.get("password") or "", form.get("password2") or ""
    method = form.get("auth_method") if form.get("auth_method") in ("forms", "basic") else "forms"
    required = form.get("auth_required") if form.get("auth_required") in ("enabled", "disabled_for_local") else "enabled"
    error = None
    if len(user) < 1 or len(pw) < 8:
        error = "Pick a username and a password of at least 8 characters."
    elif pw != pw2:
        error = "The passwords don't match."
    if error:
        return templates.TemplateResponse(request, "setup.html", {"request": request, "error": error,
                                                                  "csrf": request.state.csrf})
    auth.create_user(user, pw)
    settings.set("auth_method", method)
    settings.set("auth_required", required)
    resp = RedirectResponse("/settings?welcome=1", 303)
    resp.set_cookie(auth.SESSION_COOKIE, auth.make_session(user), httponly=True, samesite="lax",
                    secure=request.url.scheme == "https", max_age=auth.SESSION_AGE)
    return resp


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    if settings.get("auth_method") != "forms":
        return RedirectResponse("/", 303)
    return templates.TemplateResponse(request, "login.html", {"request": request, "error": None,
                                                              "csrf": request.state.csrf})


@app.post("/login")
async def login_post(request: Request):
    form = await request.form()
    ip = request.client.host if request.client else ""
    ctx = {"request": request, "csrf": request.state.csrf}
    if not auth.csrf_ok(request, form.get("csrf")):
        return templates.TemplateResponse(request, "login.html", {**ctx, "error": "Session expired, try again."})
    if auth.rate_limited(ip):
        return templates.TemplateResponse(request, "login.html", {**ctx, "error": "Too many attempts. Wait 5 minutes."},
                                          status_code=429)
    user = (form.get("username") or "").strip()
    if not auth.check_credentials(user, form.get("password") or ""):
        auth.record_failure(ip)
        return templates.TemplateResponse(request, "login.html", {**ctx, "error": "Wrong username or password."},
                                          status_code=401)
    resp = RedirectResponse("/", 303)
    resp.set_cookie(auth.SESSION_COOKIE, auth.make_session(user), httponly=True, samesite="lax",
                    secure=request.url.scheme == "https", max_age=auth.SESSION_AGE)
    return resp


@app.post("/logout")
async def logout(request: Request):
    form = await request.form()
    resp = RedirectResponse("/login", 303)
    if auth.csrf_ok(request, form.get("csrf")):
        resp.delete_cookie(auth.SESSION_COOKIE)
    return resp


# ------------------------------------------------------------------ pages

@app.get("/")
def home():
    return RedirectResponse("/series", 303)


LIB_KEYS = ("lang", "filter", "show")


def library(request, app_name, page_title):
    # The colour filter, custom filter and monitored/unmonitored choice stick (per app) until changed, so a refresh
    # or coming back from a show keeps them. Links only override what they set.
    qp = dict(request.query_params)
    ck = f"dubbarr_lib_{app_name}"
    try:  # anything the link doesn't set comes from the last choice
        for k, v in urllib.parse.parse_qsl(request.cookies.get(ck, "")):
            if k in LIB_KEYS and k not in qp:
                qp[k] = v
    except ValueError:
        pass
    q = (qp.get("q") or "").strip().lower()
    status = qp.get("status") or ""
    fid = qp.get("filter")
    show = qp.get("show") or "all"
    flt = filters.get(int(fid)) if fid and fid.isdigit() else None
    items = db.q("SELECT * FROM items WHERE app=? ORDER BY sort_title", (app_name,))
    if flt:
        items = [i for i in items if filters.matches(i, flt)]
    view_total = len(items)
    if q:
        items = [i for i in items if q in (i["title"] or "").lower()]
    if status:
        items = [i for i in items if i["status"] == status]
    lstate = qp.get("lang") or ""
    if lstate not in ("green", "yellow", "red", "none"):
        lstate = ""
    states = {k: sum(1 for i in items if i.get("lang_state") == k) for k in ("green", "yellow", "red")}
    if lstate:
        items = [i for i in items if (i.get("lang_state") or "none") == lstate]
    if show == "monitored":
        items = [i for i in items if i["monitored"]]
    elif show == "unmonitored":
        items = [i for i in items if not i["monitored"]]
    flist = filters.all_filters()
    for i in items:
        i["m"] = db.jload(i["meta"], {}) or {}
        fl = filters.item_flags(i, flist)
        i["ln"], i["primary"], i["secondary"] = fl["lang_name"], fl["primary"], fl["secondary"]
        i["audio"] = db.jload(i.get("audio_langs"), []) or []
        i["subs"] = db.jload(i.get("sub_langs"), []) or []
    mon = [i for i in items if i["monitored"]]
    stats = {k: sum(1 for i in mon if i["status"] == k) for k in ("ok", "missing", "replacing", "waiting", "review", "gave_up")}
    stats["monitored"] = len(mon)
    view = "posters" if request.query_params.get("view") == "posters" else "table"
    if not request.query_params.get("view") and request.cookies.get("dubbarr_view") == "posters":
        view = "posters"
    # Sonarr-style bar under each poster: share of checked files with / without the language
    bars, agg = {}, {}
    for r in db.q("SELECT item_id, status, COUNT(*) n FROM slots WHERE app=? AND status NOT IN ('ignored','nofile') "
                  "GROUP BY item_id, status", (app_name,)):
        agg.setdefault(r["item_id"], {})[r["status"]] = r["n"]
    group = {"ok": "g", "replacing": "b", "unscanned": "y", "review": "y"}
    for iid, st in agg.items():
        tot = sum(st.values())
        if not tot:
            continue
        parts = {}
        for k, n in st.items():
            cls = group.get(k, "r")
            parts[cls] = parts.get(cls, 0) + n
        order = [c for c in ("g", "b", "y", "r") if c in parts]
        bars[iid] = {"parts": [(c, round(parts[c] * 100 / tot, 1)) for c in order],
                     "tip": f"{parts.get('g', 0)} of {tot} checked files have the language"}
    unknown_unmon = db.q1("SELECT COUNT(*) n FROM items WHERE app=? AND monitored=0 AND lang_state='yellow'", (app_name,))["n"]
    resp = render(request, "library.html", view=view, states=states, bars=bars, unknown_unmon=unknown_unmon, lstate=lstate, app_name=app_name, page_title=page_title, items=items[:2000],
                  total=view_total, stats=stats, q=q, status=status, show=show, flt=flt,
                  filter_list=[f for f in filters.all_filters() if f["app"] in ("both", app_name)])
    if request.query_params.get("view"):
        resp.set_cookie("dubbarr_view", view, samesite="lax", max_age=365 * 86400)
    resp.set_cookie(ck, urllib.parse.urlencode({"lang": lstate, "filter": str(flt["id"]) if flt else "", "show": show}),
                    samesite="lax", max_age=365 * 86400, httponly=True)
    return resp


@app.get("/series", response_class=HTMLResponse)
def series(request: Request):
    return library(request, "sonarr", "Series")


@app.get("/movies", response_class=HTMLResponse)
def movies(request: Request):
    return library(request, "radarr", "Movies")


@app.get("/item/{app_name}/{item_id}", response_class=HTMLResponse)
def item_page(request: Request, app_name: str, item_id: int):
    if app_name not in ("sonarr", "radarr"):
        return RedirectResponse("/", 303)
    item = db.q1("SELECT * FROM items WHERE app=? AND item_id=?", (app_name, item_id))
    if not item:
        return RedirectResponse("/series" if app_name == "sonarr" else "/movies", 303)
    item["m"] = db.jload(item["meta"], {}) or {}
    slots = db.q("SELECT * FROM slots WHERE app=? AND item_id=? ORDER BY season, label", (app_name, item_id))
    seasons = {}
    for s in sorted(slots, key=lambda x: (-(x["season"] or 0), x["label"])):
        seasons.setdefault(s["season"], []).append(s)
    for rows in seasons.values():
        rows.sort(key=lambda x: x["label"])
    acts = db.q("SELECT * FROM activity WHERE app=? AND item_id=? ORDER BY id DESC LIMIT 40", (app_name, item_id))
    strips = {}
    strips_by_file = {}
    for r in db.q("SELECT * FROM strips WHERE app=? AND item_id=? AND status='done' ORDER BY id", (app_name, item_id)):
        if r["slot_id"] is not None:
            strips[r["slot_id"]] = r
        if r["file_id"] is not None:
            strips_by_file[r["file_id"]] = r
    kept = {r["slot_id"]: r for r in db.q("SELECT * FROM replaced WHERE app=? AND item_id=? AND status='kept'",
                                           (app_name, item_id))}
    flags = filters.item_flags(item)
    preview, preview_error = [], None
    if True:  # every file's languages, read-only from Sonarr/Radarr (also used for the summary)
        try:
            c = arr.client(app_name)
            files = c.files(item_id)
            if app_name == "sonarr":
                eps = {}
                all_eps = c.episodes(item_id)
                for e in all_eps:
                    if e.get("episodeFileId"):
                        eps.setdefault(e["episodeFileId"], []).append(e)
                now_iso = datetime.utcnow().isoformat()
                for e in all_eps:
                    if not e.get("episodeFileId") and e.get("airDateUtc") and str(e["airDateUtc"]) <= now_iso:
                        preview.append({"label": f"S{e.get('seasonNumber', 0):02d}E{e.get('episodeNumber', 0):02d}",
                                        "season": e.get("seasonNumber", 0), "ep_ids": [e["id"]], "source": "sonarr",
                                        "mon": engine_mod.episode_monitored(item, e.get("seasonNumber", 0), [e["id"]]),
                                        "audio": [], "subs": [], "release": "", "has_primary": True, "nofile": True})
            for f in files:
                mi = f.get("mediaInfo") or {}
                a = [languages.canonical(x) for x in lang.parse_api_languages(mi.get("audioLanguages") or "")]
                pa = engine_mod.probed_audio(app_name, f["id"])
                source = "file" if pa is not None else "sonarr"
                if pa is not None:
                    a = pa
                sb = [languages.canonical(x) for x in lang.parse_api_languages(mi.get("subtitles") or "")]
                fe = eps.get(f["id"], []) if app_name == "sonarr" else []
                label = "Movie"
                if fe:
                    fe.sort(key=lambda e: (e.get("seasonNumber", 0), e.get("episodeNumber", 0)))
                    label = f"S{fe[0].get('seasonNumber', 0):02d}E{fe[0].get('episodeNumber', 0):02d}" + \
                        (f"-E{fe[-1].get('episodeNumber', 0):02d}" if len(fe) > 1 else "")
                season_no = fe[0].get("seasonNumber") if fe else f.get("seasonNumber")
                if season_no is None:
                    season_no = -1  # file Sonarr hasn't matched to an episode
                ep_ids = [e["id"] for e in fe]
                preview.append({"label": label, "season": season_no, "ep_ids": ep_ids, "source": source,
                                "mon": engine_mod.episode_monitored(item, season_no, ep_ids), "audio": a,
                                "subs": sb, "release": f.get("sceneName") or os.path.basename(f.get("relativePath") or ""),
                                "has_primary": flags["primary"] in a, "file_id": f["id"]})
            preview.sort(key=lambda r: (-(r["season"] or 0), r["label"]))
        except arr.ArrError as e:
            preview_error = str(e)
    audio_count, sub_count = {}, {}
    real = [r for r in preview if not r.get("nofile")]  # counts cover files on disk only, not episodes without one
    for r in real:
        for code in set(r["audio"]):
            audio_count[code] = audio_count.get(code, 0) + 1
        for code in set(r["subs"]):
            sub_count[code] = sub_count.get(code, 0) + 1
    order = lambda d: sorted(d.items(), key=lambda kv: (kv[0] != flags["primary"], kv[0] not in flags["secondary"], -kv[1],
                                                        languages.name(kv[0]) if kv[0] else "~"))
    summary = {"files": len(real), "audio": order(audio_count), "subs": order(sub_count)}
    subs_peer = peer.files(app_name, item_id) if peer.configured() else {}
    # season header buttons (like Subarr's): counts and the episodes each one acts on
    BAD = ("missing", "review", "waiting", "gave_up")
    bulk = {}
    if slots:
        for season, rows in seasons.items():
            files = [r for r in rows if r["status"] not in ("ignored", "nofile") and r["file_id"]]
            eps = lambda rs: [e for r in rs for e in (db.jload(r["episode_ids"], []) or [])]
            extra = [r for r in files if r["status"] == "ok" and r["strip_state"] != "done" and (
                any(t.get("kind") in ("other", "whisper_other") for t in (db.jload(r["tracks"], []) or []))
                or any(c and c not in flags["keep"] for c in (db.jload(r["subs"], []) or [])))]
            unconf = [r for r in files if r["status"] in BAD]
            bulk[season] = {"files": len(files),
                            "search": sum(1 for r in rows if r["status"] in BAD + ("nofile",)),
                            "tries": [r["slot_id"] for r in rows if r["status"] in BAD + ("nofile",)],
                            "unconf": eps(unconf), "unconf_n": len(unconf), "all_eps": eps(files), "all_n": len(files),
                            "strip": [r["slot_id"] for r in extra]}
    else:
        for r in preview:
            g = bulk.setdefault(r["season"], {"files": 0, "search": 0, "tries": [], "unconf": [], "all_eps": [],
                                              "strip": [], "unconf_n": 0, "all_n": 0})
            if not r.get("mon"):
                continue
            if r.get("nofile"):
                g["search"] += 1
                continue
            g["files"] += 1
            g["all_n"] += 1
            g["all_eps"] += list(r.get("ep_ids") or [])
            if not r["has_primary"]:
                g["search"] += 1
                g["unconf_n"] += 1
                g["unconf"] += list(r.get("ep_ids") or [])
    return render(request, "item.html", bulk=bulk, subs_peer=subs_peer, subarr_link=peer.link(f"/item/{app_name}/{item_id}"),
                  preview=preview, preview_error=preview_error, summary=summary, kept=kept, unlinked=unlinked.rows(app_name, item_id), item=item, seasons=seasons, slots=slots, acts=acts, flags=flags,
                  app_name=app_name, strips=strips, strips_by_file=strips_by_file, recycle_days=settings.get("recycle_days"))


QUEUE_TABS = [("missing", "Missing language"), ("waiting", "Waiting for dub"), ("replacing", "Replacing"),
              ("review", "Needs review"), ("gave_up", "Gave up")]


@app.get("/queue", response_class=HTMLResponse)
def queue_page(request: Request):
    tab = request.query_params.get("tab") or "missing"
    if tab not in dict(QUEUE_TABS):
        tab = "missing"
    order = "s.waiting_since" if tab == "waiting" else "s.updated_at DESC"
    rows = db.q(f"SELECT s.*, i.title, i.meta, i.year, i.status AS item_status FROM slots s JOIN items i "
                f"ON i.app=s.app AND i.item_id=s.item_id WHERE s.status=? ORDER BY {order} LIMIT 1000", (tab,))
    flist = filters.all_filters()
    for r in rows:
        r["ln"] = filters.item_flags({"app": r["app"], "title": r["title"], "year": r["year"], "meta": r["meta"],
                                      "status": r["item_status"]}, flist)["lang_name"]
    return render(request, "queue.html", rows=rows, tab=tab, tabs=QUEUE_TABS)


@app.get("/activity", response_class=HTMLResponse)
def activity_page(request: Request):
    kind = request.query_params.get("kind") or ""
    if kind:
        rows = db.q("SELECT a.*, i.title AS item_title FROM activity a LEFT JOIN items i ON i.app=a.app AND i.item_id=a.item_id "
                    "WHERE a.kind=? ORDER BY a.id DESC LIMIT 300", (kind,))
    else:
        rows = db.q("SELECT a.*, i.title AS item_title FROM activity a LEFT JOIN items i ON i.app=a.app AND i.item_id=a.item_id "
                    "ORDER BY a.id DESC LIMIT 300")
    return render(request, "activity.html", rows=rows, kind=kind)


@app.get("/groups", response_class=HTMLResponse)
def groups_page(request: Request):
    rows = db.q("SELECT *, (failed*1.0/(failed+passed)) AS rate FROM groups WHERE failed+passed>0 "
                "ORDER BY claimed_failed DESC, failed DESC LIMIT 300")
    return render(request, "groups.html", rows=rows)


@app.get("/filters", response_class=HTMLResponse)
def filters_page(request: Request):
    fid = request.query_params.get("id")
    flist = filters.all_filters()
    current = None
    if fid == "new":
        current = {"id": None, "name": "", "app": "both", "match": "any", "conditions": "[]", "auto_monitor": 1,
                   "auto_replace": 0, "whisper": 1, "pinned": 0, "scan_on_save": 1, "languages": "[]",
                   "primary_language": "", "secondary_languages": None, "strip": 0}
    elif fid and fid.isdigit():
        current = filters.get(int(fid))
    elif flist:
        current = flist[0]
    items = db.q("SELECT app, item_id, title, year, meta, status, monitored FROM items")
    for f in flist:
        hits = [i for i in items if filters.matches(i, f)]
        f["match_count"] = len(hits)
        f["conds"] = db.jload(f["conditions"], []) or []
    options = {"tag": set(), "genre": set(), "quality_profile": set(), "root_folder": set(), "original_language": set(),
               "network": set(), "audio_language": set(), "subtitle_language": set()}
    for i in items:
        m = db.jload(i["meta"], {}) or {}
        for k in options:
            v = m.get(k)
            for x in (v if isinstance(v, list) else [v]):
                if x:
                    options[k].add(str(x))
    return render(request, "filters.html", flist=flist, current=current, fields=filters.FIELDS, ops=filters.OPS,
                  options={k: sorted(v, key=str.lower)[:300] for k, v in options.items()})


def _media_writable():
    """Can Dubbarr move files where Sonarr/Radarr keep them? Checked on a real file's folder when there is one."""
    for r in db.q("SELECT path FROM slots WHERE path IS NOT NULL AND path!='' LIMIT 20"):
        d = os.path.dirname(settings.map_path(r["path"]))
        if os.path.isdir(d):
            return os.access(d, os.W_OK)
    return os.path.isdir("/media") and os.access("/media", os.W_OK)


@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request):
    base = str(request.base_url).rstrip("/")
    subs_ctrl = None
    if peer.configured() and peer.has("subs_policy"):
        pol = strip.subs_policy()
        if pol:
            subs_ctrl = ("keeping all subtitles" if pol["keep_all"] else
                         "keeping " + (", ".join(languages.name(c) for c in sorted(pol["languages"])) or "untagged only"))
    return render(request, "settings.html", s=settings.all_public(), base_url=base, media_writable=_media_writable(),
                  subs_ctrl=subs_ctrl, subarr_connected=peer.configured(),
                  whisper_ok=lang.whisper_available(), username=(db.q1("SELECT username FROM users") or {}).get("username", ""),
                  events=notify.EVENTS, welcome=request.query_params.get("welcome"))


# ------------------------------------------------------------------ JSON API

@app.get("/api/health")
def health():
    return {"status": "ok"}


def _task_now():
    job = engine.current
    if not job:
        return None
    pr = engine.progress or {}
    label = pr.get("text") or engine.describe(job)
    ran = int(time.time() - (engine.current_since or time.time()))
    return {"label": label, "for": ran, "stopping": engine.stopping,
            # Dubbarr's progress bar
            "text": label, "done": pr.get("done"), "total": pr.get("total"), "running_for": ran,
            "since_update": int(time.time() - pr["at"]) if pr.get("at") else None}


LANE_INFO = {
    "urgent": ("Your clicks", "Try again, searches, Whisper checks, restores. Run first, even while paused."),
    "sync": ("Scans", "Syncing with Sonarr/Radarr and checking monitored files. Wait while paused."),
    "checks": ("Checks", "Waiting-for-dub checks, track stripping, Subarr's subtitle removals. Wait while paused."),
    "whisper": ("Whisper", "Check languages / Check unknown: Whisper on untagged tracks, the slow part. "
                           "Wait while paused."),
}
JOB_NAMES = {
    "probe_item": "Check languages", "whisper_check": "Whisper check", "scan_item": "Re-check files",
    "survey": "Read languages", "survey_all": "Read all languages", "try": "Try again", "strip": "Strip tracks",
    "force_search": "Search", "force_season": "Season search", "manual_grab": "Interactive grab",
    "check_queue": "Queue check", "sync_item": "Sync", "sync": "Sync library", "full_scan": "Full scan",
    "restore_original": "Restore original", "restore": "Restore stripped file", "waiting_checks": "Dub checks",
    "peer_strip": "Subtitles for Subarr", "digest": "Digest", "recycle_cleanup": "Recycle clean-up",
    "reset": "Reset", "accept": "Mark OK", "stop_waiting": "Stop waiting",
    "find_unlinked": "Look for unlinked files", "import_unlinked": "Import a file",
}


def tasks_state():
    lanes = []
    for name, jobs, total in engine.snapshot(200):
        title, note = LANE_INFO[name]
        kinds = sorted(engine.kinds(name).items(), key=lambda kv: -kv[1])
        lanes.append({"lane": name, "title": title, "note": note, "total": total,
                      "jobs": [{"id": jid, "kind": job[0], "label": engine.describe(job)} for jid, job in jobs],
                      "kinds": [{"kind": k, "name": JOB_NAMES.get(k, k.replace("_", " ").capitalize()), "n": n}
                                for k, n in kinds]})
    return {"now": _task_now(), "lanes": lanes, "queued": engine.queue_size(), "paused": engine.paused,
            # Dubbarr has no hours window: every lane may run whenever it isn't paused
            "schedule_open": True}


@app.get("/api/tasks")
def api_tasks():
    """What's running and what's waiting, lane by lane, in the order it'll run."""
    return tasks_state()


@app.post("/api/pause")
async def api_pause(request: Request):
    """Pause background work (scans, language checks, waiting-for-dub checks). Your clicks still run."""
    data = await body(request)
    engine.paused = bool(data.get("paused"))
    db.log("info", "Worker paused" if engine.paused else "Worker resumed",
           "Background work waits until you resume. Things you click still run." if engine.paused else
           "Background work continues where it left off.")
    return {"ok": True, "paused": engine.paused}


@app.post("/api/tasks/{action}")
async def api_tasks_action(request: Request, action: str):
    data = await body(request)
    if action == "stop":
        return {"ok": engine.stop_current()}
    if action in ("cancel", "clear"):
        if action == "clear":
            data = {"all": True}
        ids = [int(i) for i in data.get("ids") or [] if str(i).isdigit()]
        lane = data.get("lane") if data.get("lane") in engine.LANES else None
        kind = str(data.get("kind") or "") or None
        if not ids and not lane and not kind and not data.get("all"):
            return JSONResponse({"error": "nothing selected"}, 400)
        n = engine.cancel(ids=ids, lane=lane, kind=kind)
        if n and len(ids) != 1:
            db.log("info", "Tasks cancelled", f"Dropped {n} waiting task(s). Scheduled scans and checks come back "
                   "on their own; anything you clicked needs clicking again.")
        return {"ok": True, "cancelled": n, "dropped": n}
    if action == "next":
        try:
            jid = int(data.get("id") or 0)
        except (TypeError, ValueError):
            jid = 0
        return {"ok": engine.run_next(jid)}
    return JSONResponse({"error": "unknown action"}, 400)


# ------------------------------------------------------------------ health, unlinked files, custom format

def _unlinked_rows():
    out = []
    for r in unlinked.rows():
        r["title"] = engine_mod.item_title(r["app"], r["item_id"])
        out.append(r)
    return out


@app.get("/health", response_class=HTMLResponse)
def page_health(request: Request):
    checks = health_mod.run()
    groups = []
    for ch in checks:
        if not groups or groups[-1][0] != ch["group"]:
            groups.append((ch["group"], []))
        groups[-1][1].append(ch)
    return render(request, "health.html", groups=groups, checks=checks, unlinked=_unlinked_rows(),
                  looking=any(j[0] == "find_unlinked" for j in ([engine.current] if engine.current else [])))


@app.get("/api/checks")
def api_checks():
    """Everything Health checks, as JSON (also for scripts): [{group, name, state: ok|warn|error|off, detail, fix}]."""
    return {"checks": health_mod.run(), "unlinked": unlinked.rows()}


@app.post("/api/checks/whisper")
async def api_check_whisper(request: Request):
    if not lang.whisper_available():
        return {"ok": False, "msg": "Whisper isn't installed in this image."}
    ok, msg = await run_in_threadpool(lang.selftest)
    return {"ok": ok, "msg": msg}


@app.post("/api/unlinked/scan")
async def api_unlinked_scan(request: Request):
    data = await body(request)
    a = app_of(data)
    try:
        iid = int(data["item_id"]) if data.get("item_id") is not None else None
    except (TypeError, ValueError):
        return JSONResponse({"error": "bad item"}, 400)
    if iid is not None and not a:
        return JSONResponse({"error": "bad app"}, 400)
    engine.enqueue("find_unlinked", a, iid)
    return {"ok": True}


@app.post("/api/unlinked/import")
async def api_unlinked_import(request: Request):
    data = await body(request)
    a, path = app_of(data), str(data.get("path") or "")
    paths = [path] if path else []
    if data.get("all"):  # every listed file (of one app, or both)
        rows = [r for r in unlinked.rows(a) if r["info"].get("matched")]
    else:
        rows = [r for r in unlinked.rows(a) if r["path"] in paths]
    if not rows:  # only files Dubbarr found itself can be imported: no arbitrary paths
        return JSONResponse({"error": "That file isn't on Dubbarr's list. Look again first."}, 400)
    for r in rows:
        engine.enqueue("import_unlinked", r["app"], r["item_id"], r["path"])
    return {"ok": True, "count": len(rows)}


@app.get("/api/customformat/{app_name}")
def api_cf_status(app_name: str):
    if app_name not in ("sonarr", "radarr"):
        return JSONResponse({"error": "bad app"}, 400)
    try:
        return customformat.status(app_name)
    except arr.ArrError as e:
        return JSONResponse({"error": str(e)}, 502)


@app.post("/api/customformat/{app_name}")
async def api_cf_apply(request: Request, app_name: str):
    if app_name not in ("sonarr", "radarr"):
        return JSONResponse({"error": "bad app"}, 400)
    data = await body(request)
    try:
        score = max(1, min(10000, int(data.get("score") or 100)))
        ids = [int(i) for i in data.get("profiles") or []][:100]
    except (TypeError, ValueError):
        return JSONResponse({"error": "bad score or profile"}, 400)
    try:
        if data.get("remove"):
            msg = await run_in_threadpool(customformat.remove, app_name)
        else:
            msg = await run_in_threadpool(customformat.apply, app_name, ids, score)
    except arr.ArrError as e:
        return JSONResponse({"error": str(e)}, 502)
    db.log("action", "Prefer dubbed releases", msg, app_name)
    return {"ok": True, "msg": msg}


@app.get("/tasks", response_class=HTMLResponse)
def page_tasks(request: Request):
    return render(request, "tasks.html", tasks=tasks_state(), lane_info=LANE_INFO)


@app.get("/api/status")
def api_status():
    last = db.q1("SELECT MAX(id) m FROM activity")
    return {"version": __version__, "busy": engine.current is not None or engine.queue_size() > 0,
            "paused": engine.paused,
            "task": _task_now(),
            "queued": engine.queue_size() + (1 if engine.current is not None else 0),
            "activity": (last or {}).get("m") or 0, "queue": engine.queue_size(),
            "counts": counts(), "dry_run": settings.get("dry_run"), "next_scan": engine.next_full_scan}


@app.post("/api/items/monitor")
async def api_monitor(request: Request):
    data = await body(request)
    a, ids, on = app_of(data), ids_of(data), bool(data.get("monitored"))
    if not a:
        return JSONResponse({"error": "bad app"}, 400)
    for i in ids:
        db.x("UPDATE items SET monitored=?, monitor_source='manual' WHERE app=? AND item_id=?", (1 if on else 0, a, i))
        if on:
            engine.enqueue("scan_item", a, i, False)
    return {"ok": True, "count": len(ids)}


@app.post("/api/items/scan")
async def api_scan_items(request: Request):
    data = await body(request)
    a, ids = app_of(data), ids_of(data)
    if not a:
        return JSONResponse({"error": "bad app"}, 400)
    for i in ids:
        db.x("UPDATE items SET monitored=1, monitor_source=COALESCE(monitor_source,'manual') WHERE app=? AND item_id=?", (a, i))
        engine.enqueue("scan_item", a, i, bool(data.get("force")))
    return {"ok": True, "queued": len(ids)}


@app.post("/api/items/check-season")
async def api_check_season(request: Request):
    """Check all on a season: re-check its files (monitored) or check their languages read-only (not monitored)."""
    data = await body(request)
    a = app_of(data)
    try:
        iid, season = int(data.get("item_id")), int(data.get("season"))
    except (TypeError, ValueError):
        return JSONResponse({"error": "bad request"}, 400)
    item = db.q1("SELECT monitored FROM items WHERE app=? AND item_id=?", (a, iid)) if a else None
    if not item:
        return JSONResponse({"error": "unknown item"}, 404)
    if item["monitored"]:
        engine.enqueue("scan_item", a, iid, True, False, season)
    else:
        engine.enqueue("probe_item", a, iid, season)
    return {"ok": True}


@app.post("/api/scan")
async def api_scan_all(request: Request):
    engine.next_full_scan = time.time() + max(5, int(settings.get("scan_interval_min") or 60)) * 60
    engine.enqueue("full_scan")
    return {"ok": True}


@app.post("/api/sync")
async def api_sync(request: Request):
    for a in arr.configured_apps():
        engine.enqueue("sync", a)
    return {"ok": True}


@app.post("/api/slots/{action}")
async def api_slots(request: Request, action: str):
    data = await body(request)
    a, ids = app_of(data), ids_of(data)
    if not a or action not in ("try", "reset", "stop", "accept", "strip"):
        return JSONResponse({"error": "bad request"}, 400)
    for sid in ids:
        if action == "try":
            engine.enqueue("try", a, sid, True, True)
        elif action == "reset":
            engine.reset(a, sid)
        elif action == "stop":
            engine.stop_waiting(a, sid)
        elif action == "strip":
            engine.enqueue("strip", a, sid, True)
        else:
            engine.accept(a, sid)
    return {"ok": True, "count": len(ids)}


@app.post("/api/items/strip")
async def api_strip_items(request: Request):
    data = await body(request)
    a, ids = app_of(data), ids_of(data)
    if not a:
        return JSONResponse({"error": "bad app"}, 400)
    n = 0
    for i in ids:
        for s in db.q("SELECT slot_id FROM slots WHERE app=? AND item_id=? AND status='ok'", (a, i)):
            engine.enqueue("strip", a, s["slot_id"], True)
            n += 1
    return {"ok": True, "queued": n}


@app.post("/api/items/search")
async def api_force_search(request: Request):
    """Magnifying glass: search for and grab a release in the right language for one episode (or the movie),
    whether or not it's monitored. The current file is deleted only once a candidate is found."""
    data = await body(request)
    a = app_of(data)
    try:
        iid = int(data.get("item_id"))
        eps = [int(x) for x in (data.get("episode_ids") or []) if str(x).strip()]
    except (TypeError, ValueError):
        return JSONResponse({"error": "bad request"}, 400)
    if not a or not db.q1("SELECT 1 FROM items WHERE app=? AND item_id=?", (a, iid)):
        return JSONResponse({"error": "unknown item"}, 404)
    if a == "sonarr" and not eps:
        return JSONResponse({"error": "which episode?"}, 400)
    engine.enqueue("force_search", a, iid, tuple(eps))
    return {"ok": True}


@app.post("/api/items/whisper")
async def api_whisper_check(request: Request):
    """"Check with Whisper": listen to every audio track of one episode/movie, or of a show's unconfirmed files."""
    data = await body(request)
    a = app_of(data)
    try:
        iid = int(data.get("item_id"))
        eps = [int(x) for x in (data.get("episode_ids") or []) if str(x).strip()]
    except (TypeError, ValueError):
        return JSONResponse({"error": "bad request"}, 400)
    if not a or not db.q1("SELECT 1 FROM items WHERE app=? AND item_id=?", (a, iid)):
        return JSONResponse({"error": "unknown item"}, 404)
    if not settings.get("whisper_enabled"):
        return JSONResponse({"error": "Whisper is turned off (Settings → Detection)"}, 400)
    engine.enqueue("whisper_check", a, iid, tuple(eps))
    return {"ok": True}


@app.post("/api/items/search-season")
async def api_force_season(request: Request):
    """Season magnifying glass: search every episode in the season that lacks the language or a file."""
    data = await body(request)
    a = app_of(data)
    try:
        iid, season = int(data.get("item_id")), int(data.get("season"))
    except (TypeError, ValueError):
        return JSONResponse({"error": "bad request"}, 400)
    if a != "sonarr" or not db.q1("SELECT 1 FROM items WHERE app=? AND item_id=?", (a, iid)):
        return JSONResponse({"error": "unknown show"}, 404)
    engine.enqueue("force_season", a, iid, season)
    return {"ok": True}


@app.post("/api/items/releases")
async def api_releases(request: Request):
    """Interactive search: list what the indexers have for one episode or a movie. Nothing is grabbed."""
    data = await body(request)
    a = app_of(data)
    try:
        iid = int(data.get("item_id"))
        eps = [int(x) for x in (data.get("episode_ids") or []) if str(x).strip()]
    except (TypeError, ValueError):
        return JSONResponse({"error": "bad request"}, 400)
    if not a or (a == "sonarr" and not eps):
        return JSONResponse({"error": "which episode?"}, 400)
    try:
        return await run_in_threadpool(engine.releases_for, a, iid, eps)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, 404)
    except arr.ArrError as e:
        return JSONResponse({"error": f"Search failed: {e}"}, 502)


@app.post("/api/items/grab")
async def api_manual_grab(request: Request):
    """Interactive search pick: delete the current file and grab this release instead."""
    data = await body(request)
    a = app_of(data)
    try:
        iid = int(data.get("item_id"))
        eps = [int(x) for x in (data.get("episode_ids") or []) if str(x).strip()]
    except (TypeError, ValueError):
        return JSONResponse({"error": "bad request"}, 400)
    guid = str(data.get("guid") or "")
    if not a or not guid:
        return JSONResponse({"error": "bad request"}, 400)
    engine.enqueue("manual_grab", a, iid, tuple(eps), guid)
    return {"ok": True}


@app.post("/api/items/episodes")
async def api_episode_monitor(request: Request):
    """Monitor or unmonitor a whole season, or single episodes, inside a show (Dubbarr only, never Sonarr)."""
    data = await body(request)
    a = app_of(data)
    try:
        iid = int(data.get("item_id"))
    except (TypeError, ValueError):
        return JSONResponse({"error": "bad item"}, 400)
    item = db.q1("SELECT * FROM items WHERE app=? AND item_id=?", (a, iid))
    if not item:
        return JSONResponse({"error": "unknown item"}, 404)
    on = bool(data.get("monitored"))
    sm = db.jload(item.get("season_mon"), {}) or {}
    em = db.jload(item.get("ep_mon"), {}) or {}
    if data.get("season") is not None:
        season = int(data["season"])
        sm[str(season)] = on
        try:  # a season switch resets that season's single-episode choices
            for e in arr.client(a).episodes(iid):
                if e.get("seasonNumber") == season:
                    em.pop(str(e["id"]), None)
        except arr.ArrError:
            pass
    for eid in ids_of({"ids": data.get("episode_ids")}):
        em[str(eid)] = on
    db.x("UPDATE items SET season_mon=?, ep_mon=? WHERE app=? AND item_id=?", (json.dumps(sm), json.dumps(em), a, iid))
    engine.enqueue("scan_item", a, iid, False) if item["monitored"] else engine.enqueue("survey", a, iid)
    return {"ok": True}


@app.post("/api/items/probe")
async def api_probe(request: Request):
    data = await body(request)
    a, ids = app_of(data), ids_of(data)
    if not a:
        return JSONResponse({"error": "bad app"}, 400)
    for i in ids:
        engine.enqueue("probe_item", a, i)
    return {"ok": True}


@app.post("/api/items/probe-unknown")
async def api_probe_unknown(request: Request):
    """Check languages (read-only) for every unmonitored show/movie whose audio language is unknown (yellow)."""
    a = request.query_params.get("app")
    if a not in ("sonarr", "radarr"):
        return JSONResponse({"error": "bad app"}, 400)
    rows = db.q("SELECT item_id FROM items WHERE app=? AND monitored=0 AND lang_state='yellow'", (a,))
    for r in rows:
        engine.enqueue("probe_item", a, r["item_id"])
    return {"ok": True, "count": len(rows)}


@app.post("/api/replaced/{rid}/restore")
async def api_restore_replaced(rid: int):
    if not db.q1("SELECT 1 FROM replaced WHERE id=? AND status='kept'", (rid,)):
        return JSONResponse({"error": "That original isn't kept any more"}, 404)
    engine.enqueue("restore_original", rid)
    return {"ok": True}


@app.post("/api/strips/{strip_id}/restore")
async def api_restore(strip_id: int):
    engine.enqueue("restore", strip_id)
    return {"ok": True}


@app.post("/api/filters")
async def api_filter_save(request: Request):
    data = await body(request)
    f = filters.clean(data)
    fid = data.get("id")
    cols = ["name", "app", "match", "conditions", "auto_monitor", "auto_replace", "whisper", "pinned", "scan_on_save",
            "primary_language", "secondary_languages", "strip"]
    vals = [json.dumps(f[c]) if c == "conditions" else
            (None if f[c] is None else json.dumps(f[c])) if c == "secondary_languages" else f[c] for c in cols]
    if fid and str(fid).isdigit() and filters.get(int(fid)):
        db.x(f"UPDATE filters SET {','.join(c + '=?' for c in cols)} WHERE id=?", (*vals, int(fid)))
        fid = int(fid)
    else:
        fid = db.x(f"INSERT INTO filters ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", vals)
    flt = filters.get(fid)
    hits = [i for i in db.q("SELECT * FROM items") if filters.matches(i, flt)]
    if data.get("monitor_now"):
        for i in hits:
            if not i["monitored"]:
                db.x("UPDATE items SET monitored=1, monitor_source='filter' WHERE app=? AND item_id=?", (i["app"], i["item_id"]))
    if f["scan_on_save"]:
        for i in hits:
            if i["monitored"] or data.get("monitor_now"):
                engine.enqueue("scan_item", i["app"], i["item_id"], False)
    return {"ok": True, "id": fid, "matches": len(hits)}


@app.post("/api/filters/preview")
async def api_filter_preview(request: Request):
    data = await body(request)
    f = filters.clean(data)
    f["conditions"] = json.dumps(f["conditions"])
    items = db.q("SELECT * FROM items")
    hits = [i for i in items if filters.matches(i, f)]
    return {"series": sum(1 for i in hits if i["app"] == "sonarr"), "movies": sum(1 for i in hits if i["app"] == "radarr")}


@app.delete("/api/filters/{fid}")
def api_filter_delete(fid: int):
    db.x("DELETE FROM filters WHERE id=?", (fid,))
    return {"ok": True}


SETTING_TYPES = {
    "sonarr_url": str, "radarr_url": str, "sonarr_api_key": str, "radarr_api_key": str,
    "subarr_url": str, "subarr_api_key": str,
    "dry_run": bool, "scan_interval_min": int, "max_actions_per_hour": int, "max_attempts": int,
    "replace_timeout_hours": int, "wait_weekly_weeks": int, "wait_cutoff_months": int,
    "whisper_enabled": bool, "verify_before_replace": bool, "whisper_model": str, "whisper_threshold": float, "whisper_clips": int,
    "path_mappings": str, "language_keywords": str, "primary_language": str, "secondary_languages": list,
    "strip_default": bool, "strip_subtitles": bool, "strip_auto_hours": int, "strip_skip_hardlinks": bool,
    "set_default_track": bool, "recycle_days": int, "replace_keep_originals": bool, "replace_auto_restore": bool, "replace_keep_days": int, "skip_specials": bool,
    "notify_urls": str, "notify_events": list, "digest_enabled": bool,
    "plex_url": str, "plex_token": str, "plex_path_mappings": str,
    "auth_method": str, "auth_required": str,
}
LIMITS = {"scan_interval_min": (5, 1440), "max_actions_per_hour": (1, 100), "max_attempts": (1, 10),
          "replace_timeout_hours": (6, 336), "wait_weekly_weeks": (1, 52), "wait_cutoff_months": (0, 60),
          "whisper_clips": (1, 6), "strip_auto_hours": (0, 720), "recycle_days": (1, 90), "replace_keep_days": (1, 180)}


@app.post("/api/settings")
async def api_settings(request: Request):
    data = await body(request)
    errors = []
    was_dry = settings.get("dry_run")
    before = {k: settings.get(k) for k in ("sonarr_url", "sonarr_api_key", "radarr_url", "radarr_api_key")}
    before_specials = settings.get("skip_specials")
    for k, typ in SETTING_TYPES.items():
        if k not in data or settings.env_value(k) is not None:
            continue
        v = data[k]
        if k in settings.SECRET_KEYS and (v is None or str(v).startswith("•") or str(v) == ""):
            continue  # unchanged secret
        try:
            if typ is bool:
                v = bool(v)
            elif typ is int:
                v = int(v)
                lo, hi = LIMITS.get(k, (0, 10 ** 6))
                v = max(lo, min(hi, v))
            elif typ is float:
                v = max(0.3, min(0.99, float(v)))
            elif typ is list and k == "secondary_languages":
                v = [c for c in v if c in languages.LANGS][:10]
            elif typ is list:
                v = [e for e in v if e in notify.EVENTS]
            else:
                v = str(v).strip()[:4000]
        except (TypeError, ValueError):
            errors.append(k)
            continue
        if k.endswith("_url") and k != "notify_urls" and v and not re.match(r"^https?://", v):
            errors.append(k)
            continue
        if k == "language_keywords":
            try:
                for line in v.splitlines():
                    if "=" in line:
                        re.compile(line.split("=", 1)[1])
            except re.error:
                errors.append(k)
                continue
        if k == "auth_method" and v not in ("forms", "basic", "external"):
            continue
        if k == "auth_required" and v not in ("enabled", "disabled_for_local"):
            continue
        if k == "whisper_model" and v not in ("tiny", "base", "small", "medium"):
            continue
        if k == "primary_language" and v not in languages.LANGS:
            continue
        settings.set(k, v)
    if settings.get("skip_specials") != before_specials:
        engine.enqueue("full_scan")
    if any(settings.get(k) != v for k, v in before.items()):
        # Sonarr/Radarr connection changed: pull the library (and its languages) now instead of at the next scan
        engine.enqueue("full_scan")
    if was_dry and not settings.get("dry_run"):
        # dry run just ended: carry out the strips that were only previewed
        for r in db.q("SELECT app, slot_id FROM slots WHERE strip_state='dry_run' AND status='ok'"):
            engine.enqueue("strip", r["app"], r["slot_id"], False)
    if errors:
        return JSONResponse({"ok": False, "errors": errors}, 400)
    return {"ok": True}


@app.post("/api/settings/credentials")
async def api_credentials(request: Request):
    data = await body(request)
    user, pw = str(data.get("username") or "").strip(), str(data.get("password") or "")
    if not user or len(pw) < 8:
        return JSONResponse({"error": "Username required and password must be at least 8 characters"}, 400)
    auth.create_user(user, pw)
    return {"ok": True}


@app.post("/api/settings/test/{app_name}")
async def api_test(request: Request, app_name: str):
    if app_name not in ("sonarr", "radarr", "subarr"):
        return JSONResponse({"error": "bad app"}, 400)
    data = await body(request)
    url = str(data.get("url") or settings.get(f"{app_name}_url") or "")
    key = data.get("api_key")
    if not key or str(key).startswith("•"):
        key = settings.get(f"{app_name}_api_key")
    if app_name == "subarr":
        try:
            return {"ok": True, "version": (await run_in_threadpool(peer.hello, url, key)).get("version", "?")}
        except RuntimeError as e:
            return JSONResponse({"ok": False, "error": str(e)}, 400)
    try:
        st = arr.client(app_name, url, key).status() or {}
        return {"ok": True, "version": st.get("version", "?")}
    except arr.ArrError as e:
        return JSONResponse({"ok": False, "error": str(e)}, 400)


# ------------------------------------------------------------------ the sister app (Subarr)

PEER_STATUS = {"ok": ("{lang} ✓", "ok"), "missing": ("No {lang}", "miss"), "gave_up": ("No {lang}", "miss"),
               "waiting": ("Waiting for dub", "wait"), "replacing": ("Replacing", "rep"),
               "review": ("Needs review", "rev"), "unscanned": ("Not checked", "off"), "ignored": ("Ignored", "off")}


def _peer_audio(tracks):
    """What each audio track really is, in file order, only when read from the file itself (so Subarr can line
    them up with its own ffprobe)."""
    tracks = tracks or []
    if not tracks or not all(isinstance(t, dict) and "index" in t for t in tracks):
        return None
    return [t.get("code") or "" for t in sorted(tracks, key=lambda t: t["index"])]


@app.get("/api/peer/hello")
def peer_hello():
    return {"app": peer.ME, "version": __version__, "features": ["strip_request"]}


@app.get("/api/peer/files")
def peer_files(app: str, item_id: int):
    """Dub status of every file of a show/movie, keyed by Sonarr/Radarr file id, for Subarr's episode page."""
    if app not in ("sonarr", "radarr"):
        return JSONResponse({"error": "bad app"}, 400)
    item = db.q1("SELECT * FROM items WHERE app=? AND item_id=?", (app, item_id))
    if not item:
        return {"files": {}, "url": f"/item/{app}/{item_id}"}
    flags = filters.item_flags(item)
    ln = flags["lang_name"]
    out = {}
    for sl in db.q("SELECT * FROM slots WHERE app=? AND item_id=? AND file_id IS NOT NULL", (app, item_id)):
        label, cls = PEER_STATUS.get(sl["status"], (sl["status"], "off"))
        out[str(sl["file_id"])] = {"status": sl["status"], "label": label.format(lang=ln), "class": cls,
                                   "detail": (sl["detail"] or "")[:300],
                                   "audio": _peer_audio(db.jload(sl["tracks"], [])),
                                   "nodub": sl["status"] in ("missing", "waiting", "gave_up")}
    # not monitored here: what checking the files found (read-only)
    for pr in db.q("SELECT * FROM probes WHERE app=? AND item_id=?", (app, item_id)):
        if str(pr["file_id"]) in out:
            continue
        codes = db.jload(pr["audio"], []) or []
        if flags["primary"] in codes:
            status, (label, cls) = "ok", PEER_STATUS["ok"]
        elif "" in codes:
            status, label, cls = "review", "Not confirmed", "rev"
        else:
            status, (label, cls) = "missing", PEER_STATUS["missing"]
        out[str(pr["file_id"])] = {"status": status, "label": label.format(lang=ln), "class": cls,
                                   "detail": (pr["detail"] or "")[:300], "audio": codes,
                                   "nodub": status == "missing"}
    return {"files": out, "url": f"/item/{app}/{item_id}"}


@app.get("/api/peer/nodub")
def peer_nodub(app: str):
    """Files with no audio in your language (their subtitles are all there is): Subarr looks after these first."""
    if app not in ("sonarr", "radarr"):
        return JSONResponse({"error": "bad app"}, 400)
    rows = [{"file_id": r["file_id"], "item_id": r["item_id"]} for r in db.q(
        "SELECT file_id, item_id FROM slots WHERE app=? AND file_id IS NOT NULL "
        "AND status IN ('missing','waiting','gave_up')", (app,))]
    seen = {r["file_id"] for r in rows}
    prim = languages.primary()
    for pr in db.q("SELECT file_id, item_id, audio FROM probes WHERE app=? AND item_id IS NOT NULL", (app,)):
        codes = db.jload(pr["audio"], []) or []
        if pr["file_id"] not in seen and codes and prim not in codes and "" not in codes:
            rows.append({"file_id": pr["file_id"], "item_id": pr["item_id"]})
    return {"files": rows}


@app.post("/api/peer/strip")
async def peer_strip(request: Request):
    """Subarr asks Dubbarr to remove these subtitle tracks in its remux of the file, so a file is rebuilt once.
    202 queued; 409 when Dubbarr can't do it (dry run, hardlinked/seeding, unreachable): Subarr then does it."""
    data = await body(request)
    a = data.get("app")
    if a not in ("sonarr", "radarr"):
        return JSONResponse({"error": "bad app"}, 400)
    try:
        file_id = int(data.get("file_id"))
    except (TypeError, ValueError):
        return JSONResponse({"error": "bad file_id"}, 400)
    tracks = data.get("tracks")
    if not isinstance(tracks, list) or not tracks or not all(isinstance(t, dict) and "n" in t for t in tracks):
        return JSONResponse({"error": "tracks: a list of {n, codec, lang, title, why}"}, 400)
    # trust Sonarr/Radarr for which file this is; fall back to what Subarr sent if they can't be asked
    path, item_id = str(data.get("path") or ""), None
    try:
        f = arr.client(a).file(file_id) or {}
        path = f.get("path") or path
        item_id = f.get("seriesId") if a == "sonarr" else f.get("movieId")
    except arr.ArrError as e:
        if "HTTP 404" in str(e):
            return JSONResponse({"error": "unknown file"}, 404)
        sl = db.q1("SELECT item_id, path FROM slots WHERE app=? AND file_id=?", (a, file_id))
        if sl:
            item_id, path = sl["item_id"], sl["path"] or path
    if not path:
        return JSONResponse({"error": "unknown file"}, 404)
    if settings.get("dry_run"):
        return JSONResponse({"error": "Dubbarr is in dry run"}, 409)
    try:
        strip.check_writable(settings.map_path(path))
    except (strip.StripError, OSError) as e:
        return JSONResponse({"error": str(e)}, 409)
    db.x("INSERT OR REPLACE INTO peer_strip (app, file_id, item_id, path, tracks, by, ts) VALUES (?,?,?,?,?,?,?)",
         (a, file_id, item_id, path, json.dumps(tracks), str(data.get("by") or peer.OTHER), time.time()))
    engine.enqueue("peer_strip", a, file_id)
    return JSONResponse({"queued": True}, 202)


@app.post("/api/peer/lock")
async def peer_lock(request: Request):
    data = await body(request)
    k, owner = str(data.get("key") or ""), str(data.get("owner") or "")
    if not k or not owner:
        return JSONResponse({"error": "key and owner"}, 400)
    if not peer.take(k, owner):
        return JSONResponse({"ok": False, "busy": True}, 409)
    return {"ok": True}


@app.post("/api/peer/unlock")
async def peer_unlock(request: Request):
    data = await body(request)
    peer.release(str(data.get("key") or ""), str(data.get("owner") or ""))
    return {"ok": True}


@app.post("/api/settings/test-notify")
async def api_test_notify(request: Request):
    ok = notify.send("digest", "Test notification", "If you can read this, Dubbarr notifications work.", force=True)
    return {"ok": ok}


@app.post("/api/settings/regenerate-key")
async def api_regen(request: Request):
    if settings.env_value("api_key"):
        return JSONResponse({"error": "API key is set by DUBBARR_API_KEY"}, 400)
    import secrets as _s
    settings.set("api_key", _s.token_hex(16))
    return {"ok": True, "api_key": settings.get("api_key")}


@app.post("/api/diagnostics")
def api_diagnostics():
    """Checks for the things that silently break detection: tools, Whisper, and whether media paths are reachable."""
    import shutil
    import subprocess
    out = []

    def add(name, ok, msg):
        out.append({"name": name, "ok": ok, "msg": msg})

    for tool in ("ffprobe", "ffmpeg"):
        path = shutil.which(tool)
        add(tool, bool(path), path or "not found in the container")
    if lang.whisper_available():
        ok, msg = lang.selftest()
        add("Whisper", ok, msg)
    else:
        add("Whisper", False, "not installed in this image")
    add("Whisper setting", bool(settings.get("whisper_enabled")), "on" if settings.get("whisper_enabled") else "off in Settings → Detection")
    # media reachability, using real paths Sonarr/Radarr reported
    samples = db.q("SELECT app, title, meta FROM items ORDER BY RANDOM() LIMIT 200")
    checked = 0
    for it in samples:
        p = (db.jload(it["meta"], {}) or {}).get("path")
        if not p:
            continue
        local = settings.map_path(p)
        exists = os.path.isdir(local)
        add(f"Media path ({it['title']})", exists,
            f"Sonarr/Radarr path {p} → in Dubbarr {local}: " + ("found" if exists else
            "NOT found. Mount your media at the same container path Sonarr uses, or add a path mapping."))
        if exists:
            writable = os.access(local, os.W_OK)
            add("Media access", True, "read/write (stripping can work)" if writable else
                "read-only. That's fine; only track stripping needs read/write")
        checked += 1
        if checked >= 3:
            break
    if not checked:
        add("Media path", False, "no library synced yet")
    return {"checks": out}


@app.post("/api/webhook/{app_name}")
async def webhook(request: Request, app_name: str):
    if app_name not in ("sonarr", "radarr"):
        return JSONResponse({"error": "bad app"}, 400)
    raw = await request.body()
    if len(raw) > 2_000_000:
        return JSONResponse({"error": "too large"}, 413)
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        return JSONResponse({"error": "bad json"}, 400)
    event = data.get("eventType", "")
    if event == "Test":
        db.log("info", f"{app_name.title()} webhook test received", "The connection works.")
        return {"ok": True}
    obj = data.get("series" if app_name == "sonarr" else "movie") or {}
    try:
        iid = int(obj.get("id"))
    except (TypeError, ValueError):
        return {"ok": True, "ignored": True}
    # only the id is used: everything else is looked up fresh from Sonarr/Radarr
    if event in ("Download", "Upgrade", "SeriesAdd", "MovieAdded", "Rename", "MovieFileDelete", "EpisodeFileDelete"):
        engine.enqueue("sync_item", app_name, iid)
    return {"ok": True}


POSTER_DIR = os.path.join(db.CONFIG_DIR, "cache", "posters")
PLACEHOLDER = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 170 250"><rect width="170" height="250" fill="#1a1d22"/>'
               '<path d="M70 105h14a20 20 0 0 1 0 40H70z" fill="none" stroke="#3a414c" stroke-width="6"/></svg>')


@app.get("/poster/{app_name}/{item_id}")
def poster(app_name: str, item_id: int):
    """Posters come through Dubbarr so the Sonarr/Radarr API key never reaches the browser. Cached 7 days."""
    return _cover(app_name, item_id, "poster-500.jpg", "poster")


@app.get("/fanart/{app_name}/{item_id}")
def fanart(app_name: str, item_id: int):
    return _cover(app_name, item_id, "fanart.jpg", "fanart")


def _cover(app_name, item_id, remote, kind):
    if app_name not in ("sonarr", "radarr"):
        return Response(PLACEHOLDER, media_type="image/svg+xml")
    path = os.path.join(POSTER_DIR, f"{app_name}-{item_id}-{kind}.jpg")
    if not (os.path.isfile(path) and time.time() - os.path.getmtime(path) < 7 * 86400):
        c = arr.client(app_name)
        try:
            import httpx
            r = httpx.get(f"{c.url}/api/v3/mediacover/{item_id}/{remote}", headers={"X-Api-Key": c.api_key},
                          timeout=30)
            if r.status_code == 200 and r.headers.get("content-type", "").startswith("image/") and len(r.content) < 15_000_000:
                os.makedirs(POSTER_DIR, exist_ok=True)
                with open(path + ".tmp", "wb") as fh:
                    fh.write(r.content)
                os.replace(path + ".tmp", path)
        except Exception:  # noqa: BLE001 - fall back to the cached copy or a placeholder
            pass
    if os.path.isfile(path):
        with open(path, "rb") as fh:
            return Response(fh.read(), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})
    if kind == "fanart":
        return Response(status_code=404)
    return Response(PLACEHOLDER, media_type="image/svg+xml", headers={"Cache-Control": "private, max-age=600"})


@app.get("/favicon.ico")
def favicon():
    return RedirectResponse("/static/logo.svg")
