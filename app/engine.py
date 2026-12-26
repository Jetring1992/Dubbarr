"""The work: sync libraries, check files, replace releases missing the wanted language, wait for dubs.

Everything runs on one background worker thread so Sonarr/Radarr never get
hammered and actions never race each other.
"""
import collections
import itertools
import json
import logging
import os
import queue
import re
import threading
import time
from datetime import datetime

from . import arr, db, filters, lang, languages, notify, peer, plex, settings, strip, unlinked

log = logging.getLogger("dubbarr.engine")

DAY = 86400
BAD = ("missing", "review", "waiting", "replacing", "gave_up")
PRIORITY = ["replacing", "missing", "review", "waiting", "gave_up", "ok", "unscanned", "nofile", "ignored"]
ACCEPTABLE_REJECTIONS = ("existing file", "not an upgrade", "meets cutoff", "already meets",
                         "equal or higher", "is not an upgrade")


def now():
    return time.time()


# ------------------------------------------------------------------ helpers

def _meta(app, raw, tags, profiles):
    m = {
        "tag": [tags.get(t, str(t)) for t in raw.get("tags", [])],
        "genre": raw.get("genres", []),
        "root_folder": (raw.get("rootFolderPath") or "").rstrip("/"),
        "quality_profile": profiles.get(raw.get("qualityProfileId"), ""),
        "original_language": (raw.get("originalLanguage") or {}).get("name", ""),
        "path": raw.get("path", ""),
        "arr_monitored": raw.get("monitored", False),
        "slug": raw.get("titleSlug", ""),
        "overview": (raw.get("overview") or "")[:1200],
        "runtime": raw.get("runtime") or 0,
        "arr_status": raw.get("status", ""),
        "size": (raw.get("statistics") or {}).get("sizeOnDisk") or raw.get("sizeOnDisk") or 0,
    }
    if app == "sonarr":
        m["series_type"] = raw.get("seriesType", "")
        m["network"] = raw.get("network", "")
        st = raw.get("statistics") or {}
        m["seasons"] = len([s for s in raw.get("seasons", []) if s.get("seasonNumber", 0) > 0])
        m["episode_files"] = st.get("episodeFileCount", 0)
        m["episodes"] = st.get("episodeCount", 0)
        m["ended"] = bool(raw.get("ended")) or raw.get("status") == "ended"
        last = str(raw.get("lastAired") or "")[:4]
        m["years"] = f"{raw.get('year')}-{last}" if m["ended"] and last and str(raw.get("year")) != last else str(raw.get("year") or "")
    else:
        m["network"] = raw.get("studio", "")
        m["has_file"] = raw.get("hasFile", False)
    return m


def _rejections(r):
    out = []
    for x in r.get("rejections") or []:
        out.append((x.get("reason") if isinstance(x, dict) else str(x)) or "")
    return out


def _rejection_ok(text):
    t = text.lower()
    return any(p in t for p in ACCEPTABLE_REJECTIONS)


RESTORE_WAIT = 12  # x 5 s


Cancelled = lang.Cancelled
Stopped = Cancelled  # older name


def _season_txt(season):
    return "" if season is None else (" Specials" if season == 0 else f" Season {season}")


def _in_flight(app, item_id):
    """A manual search is replacing a file here: keep checking this item even if it isn't monitored."""
    return bool(db.q1("SELECT 1 FROM slots WHERE app=? AND item_id=? AND status='replacing'", (app, item_id)))


def _suspicious(item, f, flags):
    """Worth listening to before believing the tags: the name says the language (e.g. "[English Dub]"), or the
    show's original language is the one we want (a Fairy OddParents track tagged Portuguese is probably English)."""
    orig = languages.canonical((db.jload(item.get("meta"), {}) or {}).get("original_language") or "")
    return bool(languages.release_rx(flags["languages"], include_multi=False).search(
        f.get("sceneName") or f.get("relativePath") or "") or orig in flags["languages"])


def _norm(t):
    return re.sub(r"[^a-z0-9]", "", (t or "").lower())


def _ep_label(eps):
    eps = sorted(eps, key=lambda e: (e.get("seasonNumber", 0), e.get("episodeNumber", 0)))
    if not eps:
        return ""
    first = eps[0]
    s = f"S{first.get('seasonNumber', 0):02d}E{first.get('episodeNumber', 0):02d}"
    if len(eps) > 1:
        s += f"-E{eps[-1].get('episodeNumber', 0):02d}"
    return s


def probed_audio(app, file_id):
    """Audio languages Dubbarr read from the file itself (ffprobe/Whisper), if it has checked it."""
    r = db.q1("SELECT audio FROM probes WHERE app=? AND file_id=?", (app, file_id))
    return db.jload(r["audio"], None) if r else None


def _file_langs(f, app=None):
    """(audio codes, subtitle codes) for one file. '' = untagged. Dubbarr's own check beats Sonarr's info."""
    mi = f.get("mediaInfo") or {}
    audio = [languages.canonical(c) for c in lang.parse_api_languages(mi.get("audioLanguages") or "")]
    if app:
        pa = probed_audio(app, f.get("id"))
        if pa is not None:
            audio = pa
    subs = [languages.canonical(c) for c in lang.parse_api_languages(mi.get("subtitles") or "")]
    return audio, subs


def _ordered(codes):
    out = []
    for c in codes:
        if c not in out:
            out.append(c)
    return out


def episode_monitored(item, season, ep_ids=()):
    """Season/episode monitoring inside a monitored show. Episode choices beat the season's."""
    if (item or {}).get("app") == "radarr" or season is None:
        return True
    sm = db.jload(item.get("season_mon"), {}) or {}
    em = db.jload(item.get("ep_mon"), {}) or {}
    overrides = [em[str(e)] for e in ep_ids if str(e) in em]
    if overrides:
        return any(overrides)
    default = not (season == 0 and settings.get("skip_specials"))
    return sm.get(str(season), default)


def _added_at(f):
    try:
        return datetime.fromisoformat(str(f.get("dateAdded")).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return now()


def item_title(app, item_id):
    row = db.q1("SELECT title FROM items WHERE app=? AND item_id=?", (app, item_id))
    return row["title"] if row else f"{app} #{item_id}"


class Engine:
    # Lanes, in the order they run. "Your clicks" always run, even while paused.
    LANES = ("urgent", "sync", "checks", "whisper")
    URGENT = ("try", "whisper_check", "restore_original", "force_search", "force_season", "manual_grab",
              "check_queue", "reset", "accept", "stop_waiting", "restore", "import_unlinked")
    SYNC = ("full_scan", "sync", "sync_item", "survey_all", "survey", "scan_item", "find_unlinked")
    WHISPER = ("probe_item",)  # Check languages / Check unknown: Whisper on untagged tracks, the slow part
    QUEUED_MARK = ("try", "strip")  # jobs that show "Queued" on their episode until they run (or are cancelled)

    def __init__(self):
        self.lanes = {n: collections.deque() for n in self.LANES}  # of (id, job)
        self._ids = itertools.count(1)
        self.pending = set()
        self.pending_lock = threading.Lock()
        self.progress = None      # what the current job is doing right now, for the Tasks page
        self.current = None
        self.current_since = None
        self.stopping = False
        self.paused = False       # Pause: background work waits; your clicks (Try again, searches…) still run
        self.actions = collections.deque()
        self.started = False
        self.last_full_scan = 0
        self.next_full_scan = 0
        lang.CHECKPOINT = self.checkpoint

    # ------------------------------------------------------------- queue
    def start(self):
        if self.started:
            return
        self.started = True
        try:  # nothing survives a restart in the queue: nothing is "queued" either
            db.x("UPDATE slots SET queued=NULL WHERE queued IS NOT NULL")
        except Exception:  # noqa: BLE001
            pass
        threading.Thread(target=self._worker, daemon=True, name="dubbarr-worker").start()
        threading.Thread(target=self._scheduler, daemon=True, name="dubbarr-scheduler").start()

    def lane_of(self, job):
        k = job[0]
        return ("urgent" if k in self.URGENT else "sync" if k in self.SYNC else
                "whisper" if k in self.WHISPER else "checks")

    def enqueue(self, *job):
        with self.pending_lock:
            if job in self.pending:
                return False
            self.pending.add(job)
            # your clicks, replacements and queue checks go ahead of long scans
            self.lanes[self.lane_of(job)].append((next(self._ids), job))
        if job[0] in self.QUEUED_MARK and len(job) > 2:
            db.x("UPDATE slots SET queued=? WHERE app=? AND slot_id=? AND status!='replacing'", (job[0], job[1], job[2]))
        return True

    def take(self, gates=None):
        """The next job whose lane may run now (None if none): your clicks first, then scans, checks, Whisper.
        Paused: only your clicks. (Dubbarr has no hours window, so outside pause every lane is open.)"""
        gates = gates or {"urgent": True, "sync": not self.paused, "checks": not self.paused,
                          "whisper": not self.paused}
        with self.pending_lock:
            for name in self.LANES:
                if gates.get(name) and self.lanes[name]:
                    _, job = self.lanes[name].popleft()
                    self.pending.discard(job)
                    return job
        return None

    def _next_job(self):
        while True:
            job = self.take()
            if job is not None:
                return job
            time.sleep(0.5)

    def queue_size(self):
        with self.pending_lock:
            return sum(len(d) for d in self.lanes.values())

    def _worker(self):
        while True:
            self.run_job(self._next_job())

    def run_job(self, job):
        self.current, self.current_since, self.progress, self.stopping = job, now(), None, False
        self._clear_mark(job)
        try:
            getattr(self, "job_" + job[0])(*job[1:])
        except lang.Cancelled:
            self.undo_queued_status(job)
            db.log("info", "Stopped by you", f"{self.describe(job)}"
                   + (f" (after {self.progress['done']} of {self.progress['total']})" if self.progress and
                      self.progress.get("total") else "") + ". Anything it had already finished is kept.")
        except arr.ArrError as e:
            db.log("error", "Sonarr/Radarr error", str(e))
            log.warning("%s: %s", job, e)
        except Exception as e:  # noqa: BLE001 - never let the worker die
            log.exception("job %s failed", job)
            db.log("error", "Internal error", f"{job[0]}: {e.__class__.__name__}: {e}")
        finally:
            self.current, self.progress, self.current_since, self.stopping = None, None, None, False

    # ---- the Tasks page: see, stop, cancel, run next ----

    def step(self, text, done=None, total=None):
        """Long jobs call this as they go: shows progress, and is where Stop and Pause take effect."""
        self.progress = {"text": text, "done": done, "total": total, "at": now()}
        self.checkpoint()
        # paused: background work (not something you clicked) waits here until Resume, between files
        while self.paused and self.current and self.lane_of(self.current) != "urgent":
            time.sleep(1)
            self.checkpoint()
        self.progress["at"] = now()

    def checkpoint(self):
        if self.stopping:
            raise Cancelled()

    def stop_current(self):
        """Stop the running task at its next step; a running Whisper is killed right away."""
        if self.current is None:
            return False
        self.stopping = True
        lang.backend.cancel()
        return True

    def snapshot(self, limit=200):
        """[(lane, [(id, job), ...first `limit`], total)] in the order they'll run."""
        with self.pending_lock:
            return [(n, list(itertools.islice(self.lanes[n], limit)), len(self.lanes[n])) for n in self.LANES]

    def kinds(self, lane):
        with self.pending_lock:
            return collections.Counter(job[0] for _, job in self.lanes[lane])

    def cancel(self, ids=None, lane=None, kind=None):
        """Drop waiting jobs: by id, or every job of a kind (in a lane), or a whole lane, or everything."""
        ids = set(ids or [])
        dropped = []
        with self.pending_lock:
            for name in self.LANES:
                if lane and name != lane:
                    continue
                keep = collections.deque()
                for jid, job in self.lanes[name]:
                    hit = jid in ids if ids else (kind is None or job[0] == kind)
                    (dropped if hit else keep).append((jid, job))
                self.lanes[name] = keep
            for _, job in dropped:
                self.pending.discard(job)
        for _, job in dropped:
            self.undo_queued_status(job)
        return len(dropped)

    def run_next(self, jid):
        """Move a waiting job to the very front: it runs next, even while paused."""
        with self.pending_lock:
            for name in self.LANES:
                for entry in self.lanes[name]:
                    if entry[0] == jid:
                        self.lanes[name].remove(entry)
                        self.lanes["urgent"].appendleft(entry)
                        return True
        return False

    def clear_queue(self):
        """Drop everything waiting (not the job running now). Scheduled work comes back on its own."""
        return self.cancel()

    def queued(self):
        return [job for _, jobs, _ in self.snapshot(10 ** 9) for _, job in jobs]

    def _clear_mark(self, job):
        if job[0] in self.QUEUED_MARK and len(job) > 2:
            db.x("UPDATE slots SET queued=NULL WHERE app=? AND slot_id=?", (job[1], job[2]))

    def undo_queued_status(self, job):
        """A cancelled or stopped job: the episode goes back to showing what it was before it was queued.
        A cancelled Subarr subtitle request is dropped (Subarr does it itself next time)."""
        self._clear_mark(job)
        if job[0] == "peer_strip" and len(job) > 2:
            db.x("DELETE FROM peer_strip WHERE app=? AND file_id=?", (job[1], job[2]))

    def describe(self, job):
        name, args = job[0], job[1:]
        def title(i=1):
            try:
                return item_title(args[0], args[i]) if len(args) > i else ""
            except Exception:  # noqa: BLE001
                return ""
        def slot_name():
            try:
                sl = db.q1("SELECT item_id, label FROM slots WHERE app=? AND slot_id=?", (args[0], args[1]))
                return f"{item_title(args[0], sl['item_id'])} {sl['label']}" if sl else ""
            except Exception:  # noqa: BLE001
                return ""
        return {
            "full_scan": lambda: "Full scan", "sync": lambda: f"Syncing {args[0].title()}",
            "sync_item": lambda: f"Syncing {title()}", "survey_all": lambda: "Reading languages of unmonitored shows",
            "survey": lambda: f"Reading languages: {title()}",
            "scan_item": lambda: f"Checking {title()}{_season_txt(args[4] if len(args) > 4 else None)}",
            "probe_item": lambda: f"Check languages: {title()}{_season_txt(args[2] if len(args) > 2 else None)}",
            "whisper_check": lambda: f"Whisper check: {title()}",
            "try": lambda: f"Try again: {slot_name()}", "strip": lambda: f"Stripping tracks: {slot_name()}",
            "force_search": lambda: f"Search: {title()}", "force_season": lambda: f"Season search: {title()}",
            "manual_grab": lambda: f"Interactive grab: {title()}", "check_queue": lambda: "Checking Sonarr/Radarr queue",
            "restore_original": lambda: "Restoring an original", "restore": lambda: "Restoring a stripped file",
            "waiting_checks": lambda: "Checking for dubs", "digest": lambda: "Sending the digest",
            "recycle_cleanup": lambda: "Emptying the recycle bins",
            "peer_strip": lambda: "Removing subtitles for Subarr",
            "find_unlinked": lambda: f"Looking for unlinked files{(': ' + title()) if len(args) > 1 else ''}",
            "import_unlinked": lambda: f"Importing a file: {title()}",
        }.get(name, lambda: name.replace("_", " ").capitalize())().strip(": ")

    def _scheduler(self):
        time.sleep(5)
        while True:
            try:
                interval = max(5, int(settings.get("scan_interval_min") or 60)) * 60
                if now() >= self.next_full_scan:
                    self.next_full_scan = now() + interval
                    self.enqueue("full_scan")
                self.enqueue("waiting_checks")
                if db.q1("SELECT 1 FROM slots WHERE status='replacing'"):
                    self.enqueue("check_queue")
                # Subarr's subtitle removals that had to wait (the file was busy): try again every 10 minutes
                for r in db.q("SELECT app, file_id FROM peer_strip WHERE ts < ?", (now() - 600,)):
                    self.enqueue("peer_strip", r["app"], r["file_id"])
                from . import health  # the sidebar's Health badge stays current without opening the page
                if now() - health.LAST["at"] > 3600:
                    health.run()
                if now() - float(settings.get("last_unlinked") or 0) > 6 * 3600:
                    settings.set("last_unlinked", now())
                    self.enqueue("find_unlinked")
                if settings.get("digest_enabled") and now() - float(settings.get("last_digest") or 0) > 30 * DAY:
                    self.enqueue("digest")
                if now() - float(settings.get("last_backup") or 0) > DAY:
                    db.backup()
                    settings.set("last_backup", now())
                    self.enqueue("recycle_cleanup")
            except Exception:  # noqa: BLE001
                log.exception("scheduler tick failed")
            time.sleep(60)

    # ------------------------------------------------------------- budget
    def _budget_ok(self):
        cap = int(settings.get("max_actions_per_hour") or 5)
        while self.actions and self.actions[0] < now() - 3600:
            self.actions.popleft()
        return len(self.actions) < cap

    def _spend(self):
        self.actions.append(now())

    # ------------------------------------------------------------- jobs
    def job_full_scan(self):
        self.last_full_scan = now()
        for app in arr.configured_apps():
            self.job_sync(app)
            failed = 0
            todo = db.q("SELECT item_id FROM items WHERE app=? AND (monitored=1 OR item_id IN "
                        "(SELECT item_id FROM slots WHERE app=? AND status='replacing'))", (app, app))
            for n, it in enumerate(todo):
                self.step(f"Full scan: {item_title(app, it['item_id'])}", n, len(todo))
                try:  # one broken show must not stop the rest
                    self.job_scan_item(app, it["item_id"])
                except arr.ArrError as e:
                    failed += 1
                    log.warning("scan of %s %s failed: %s", app, it["item_id"], e)
            if failed:
                db.log("error", f"{failed} {app.title()} item(s) couldn't be checked", "They'll be retried on the next scan.")
            self.job_survey_all(app)

    def job_survey_all(self, app):
        """Languages for shows Dubbarr isn't monitoring (read-only, refreshed every 6 h)."""
        if app != "sonarr":
            return  # Radarr's movie list already carries the languages
        rows = db.q("SELECT item_id FROM items WHERE app='sonarr' AND monitored=0 "
                    "AND (langs_at IS NULL OR langs_at<?)", (now() - 6 * 3600,))
        failed = 0
        for n, it in enumerate(rows):
            self.step(f"Reading languages: {item_title('sonarr', it['item_id'])}", n, len(rows))
            try:
                self.job_survey("sonarr", it["item_id"])
            except arr.ArrError as e:
                failed += 1
                log.warning("language survey of series %s failed: %s", it["item_id"], e)
        if failed:
            db.log("error", f"Couldn't read languages for {failed} show(s)", "Sonarr didn't answer for them; retrying next scan.")

    def job_probe_item(self, app, item_id, season=None):
        """Read-only: open the files Sonarr says lack the primary language and check them with ffprobe (and Whisper
        for untagged tracks). Nothing is changed; results only correct what Dubbarr shows."""
        item = db.q1("SELECT * FROM items WHERE app=? AND item_id=?", (app, item_id))
        if not item:
            return
        flags = filters.item_flags(item)
        files = arr.client(app).files(item_id)
        if season is not None:
            files = [f for f in files if f.get("seasonNumber") == season]
        checked = found = 0
        for n, f in enumerate(files):
            self.step(f"Check languages: {item['title']}" + ("" if season is None else
                      f" {'Specials' if season == 0 else f'Season {season}'}"), n, len(files))
            if not episode_monitored(item, f.get("seasonNumber")):
                continue
            a, _ = _file_langs(f)
            if flags["primary"] in a:
                continue
            prev = db.q1("SELECT detail FROM probes WHERE app=? AND file_id=?", (app, f["id"]))
            if prev and (prev["detail"] or "").startswith("Whisper heard"):
                continue  # the user already had Whisper listen to this file
            res = lang.evaluate((f.get("mediaInfo") or {}).get("audioLanguages") or "", f.get("path"),
                                use_whisper=flags["whisper"], wanted=flags["languages"])
            if res["status"] == "missing" and _suspicious(item, f, flags):
                # tagged as another language, but the name or the show's original language says otherwise: listen
                hit = lang.verify_mislabeled(f.get("path"), flags["languages"])
                if hit:
                    code, conf, idx, tagged = hit
                    for t in res["tracks"]:
                        if t.get("index") == idx:
                            t["code"] = code
                    res["status"] = "ok"
                    res["detail"] = (f"Track tagged {languages.name(tagged) if tagged else 'untagged'} is actually "
                                     f"{languages.name(code)} (Whisper {conf:.0%})")
            if any("index" in t for t in res["tracks"]):
                db.x("INSERT OR REPLACE INTO probes (app, file_id, audio, detail, ts, item_id) VALUES (?,?,?,?,?,?)",
                     (app, f["id"], json.dumps([t.get("code", "") for t in res["tracks"]]), res["detail"], now(), item_id))
                checked += 1
                found += res["status"] == "ok"
        self._store_langs(app, item_id, files)
        db.log("info", f"Checked files of {item['title']}",
               f"Read {checked} file(s) Sonarr listed without {flags['lang_name']}: {found} actually have it.", app, item_id)

    def job_whisper_check(self, app, item_id, ep_ids=()):
        """"Check with Whisper": listen to every audio track of one episode (or the movie), or of every file in the
        show that isn't confirmed to have the language. Tags are ignored; what Whisper hears wins.
        Read-only on disk. Updates what Dubbarr shows (and a monitored episode's status)."""
        item = db.q1("SELECT * FROM items WHERE app=? AND item_id=?", (app, item_id))
        if not item:
            return
        flags = filters.item_flags(item)
        c = arr.client(app)
        files = c.files(item_id)
        name = item["title"]
        if app == "sonarr":
            eps = c.episodes(item_id)
            by_file = {}
            for e in eps:
                if e.get("episodeFileId"):
                    by_file.setdefault(e["episodeFileId"], []).append(e)
        want = set(ep_ids or [])
        targets = []
        for f in files:
            feps = by_file.get(f["id"], []) if app == "sonarr" else []
            if want:
                if app == "radarr" or {e["id"] for e in feps} & want:
                    targets.append((f, feps))
                continue
            slot = db.q1("SELECT status FROM slots WHERE app=? AND file_id=?", (app, f["id"]))
            if slot:
                if slot["status"] in ("missing", "review", "waiting", "gave_up"):
                    targets.append((f, feps))
            elif flags["primary"] not in _file_langs(f, app)[0] and episode_monitored(item, f.get("seasonNumber")):
                targets.append((f, feps))
        if not targets:
            db.log("info", f"{name}: nothing to listen to", "No files without a confirmed "
                   f"{flags['lang_name']} track.", app, item_id)
            return
        ok = changed = heard_n = 0
        for n, (f, feps) in enumerate(targets):
            label = _ep_label(feps) if app == "sonarr" else "Movie"
            self.step(f"Whisper check: {name} {label if app == 'sonarr' else ''}".strip(), n, len(targets))
            try:
                res = lang.listen_all(f.get("path"), flags["languages"])
            except (lang.WhisperUnavailable, FileNotFoundError) as e:
                db.log("error", f"{name} {label}: Whisper check failed", str(e), app, item_id)
                if isinstance(e, lang.WhisperUnavailable):
                    return
                continue
            except Exception as e:  # noqa: BLE001
                log.exception("whisper check failed")
                db.log("error", f"{name} {label}: Whisper check failed", f"{e.__class__.__name__}: {e}", app, item_id)
                continue
            ok += res["status"] == "ok"
            heard_n += 1
            db.x("INSERT OR REPLACE INTO probes (app, file_id, audio, detail, ts, item_id) VALUES (?,?,?,?,?,?)",
                 (app, f["id"], json.dumps([t.get("code", "") for t in res["tracks"]]), res["detail"], now(), item_id))
            slot = db.q1("SELECT * FROM slots WHERE app=? AND file_id=?", (app, f["id"]))
            if slot and slot["status"] != "replacing":
                status = slot["status"]
                if res["status"] == "ok":
                    status = "ok"
                elif slot["status"] == "ok":  # tags said yes, Whisper says no: have a human look
                    status = "review"
                elif slot["status"] == "review" and res["status"] == "missing":
                    status = "missing"
                changed += status != slot["status"]
                self._set(slot, status=status, tracks=json.dumps(res["tracks"]), detail=res["detail"])
            db.log("ok" if res["status"] == "ok" else "info", f"{name} {label}: Whisper check", res["detail"],
                   app, item_id, slot["slot_id"] if slot else None)
        self._refresh_item(app, item_id)
        self._store_langs(app, item_id, files)
        missed = len(targets) - heard_n
        if not heard_n:
            db.log("error", f"{name}: Whisper check couldn't run",
                   f"Dubbarr can't reach {'this file' if missed == 1 else f'any of the {missed} files'} inside the "
                   "container, so there was nothing to listen to. Add the media folder Sonarr/Radarr use to Dubbarr "
                   "(same container path), or a path mapping in Settings.", app, item_id)
            return
        db.log("info", f"{name}: Whisper check done",
               f"Listened to {heard_n} file(s): {ok} have {flags['lang_name']}"
               + (f", {changed} status change(s)" if changed else "")
               + (f". {missed} file(s) couldn't be reached." if missed else "."), app, item_id)

    def job_survey(self, app, item_id):
        """Record which audio/subtitle languages an item's files have. Reads Sonarr/Radarr only."""
        self._store_langs(app, item_id, arr.client(app).files(item_id))

    def _store_langs(self, app, item_id, files):
        row = db.q1("SELECT * FROM items WHERE app=? AND item_id=?", (app, item_id))
        if not row:
            return
        primary = filters.item_flags(row)["primary"]
        audio, subs, states = [], [], []
        for f in files:
            a, s = _file_langs(f, app)
            audio += a
            subs += s
            if not episode_monitored(row, f.get("seasonNumber")):
                continue
            # per file: has primary → green; untagged/unknown audio → yellow; otherwise → red
            states.append("green" if primary in a else ("yellow" if (not a or "" in a) else "red"))
        audio, subs = _ordered(audio), _ordered(subs)
        state = "red" if "red" in states else "yellow" if "yellow" in states else "green" if states else "none"
        meta = db.jload(row["meta"], {}) or {}
        meta["audio_language"] = [languages.name(c).lower() for c in audio if c]
        meta["subtitle_language"] = [languages.name(c).lower() for c in subs if c]
        db.x("UPDATE items SET audio_langs=?, sub_langs=?, langs_at=?, meta=? WHERE app=? AND item_id=?",
             (json.dumps(audio), json.dumps(subs), now(), json.dumps(meta), app, item_id))
        # monitored items with checked files get their colour from the checks (Whisper included) instead
        if not db.q1("SELECT 1 FROM slots WHERE app=? AND item_id=?", (app, item_id)):
            db.x("UPDATE items SET lang_state=? WHERE app=? AND item_id=?", (state, app, item_id))

    def job_sync(self, app):
        """Pull the library from Sonarr/Radarr and apply auto-monitor filters to new items."""
        c = arr.client(app)
        if not c.configured:
            return
        raw_items = c.items()
        tags, profiles = c.tags(), c.quality_profiles()
        flist = filters.all_filters()
        seen = set()
        for raw in raw_items:
            iid = raw["id"]
            seen.add(iid)
            meta = _meta(app, raw, tags, profiles)
            existing = db.q1("SELECT * FROM items WHERE app=? AND item_id=?", (app, iid))
            if existing:  # language info comes from file surveys; keep it across syncs
                old = db.jload(existing["meta"], {}) or {}
                for k in ("audio_language", "subtitle_language"):
                    if k in old:
                        meta[k] = old[k]
            title = raw.get("title", "")
            if existing:
                db.x("UPDATE items SET title=?, sort_title=?, year=?, meta=? WHERE app=? AND item_id=?",
                     (title, raw.get("sortTitle") or title.lower(), raw.get("year"), json.dumps(meta), app, iid))
            else:
                db.x("INSERT INTO items (app, item_id, title, sort_title, year, meta, first_seen) VALUES (?,?,?,?,?,?,?)",
                     (app, iid, title, raw.get("sortTitle") or title.lower(), raw.get("year"), json.dumps(meta), now()))
            if app == "radarr":  # the movie list already carries the file's languages
                mf = raw.get("movieFile")
                self._store_langs(app, iid, [mf] if mf else [])
            item = db.q1("SELECT * FROM items WHERE app=? AND item_id=?", (app, iid))
            # auto-monitor: only items the user hasn't set by hand
            if item["monitor_source"] != "manual" and not item["monitored"]:
                if any(f["auto_monitor"] and filters.matches(item, f) for f in flist):
                    db.x("UPDATE items SET monitored=1, monitor_source='filter' WHERE app=? AND item_id=?", (app, iid))
                    self.enqueue("scan_item", app, iid, False)
        if raw_items or not seen:
            gone = [r["item_id"] for r in db.q("SELECT item_id FROM items WHERE app=?", (app,)) if r["item_id"] not in seen]
            for iid in gone:
                db.x("DELETE FROM items WHERE app=? AND item_id=?", (app, iid))
                db.x("DELETE FROM slots WHERE app=? AND item_id=?", (app, iid))
        if app == "sonarr":  # fill in languages right after a sync, not just on the hourly scan
            self.enqueue("survey_all", app)

    def job_find_unlinked(self, app=None, item_id=None):
        """Files in a show's or movie's folder that Sonarr/Radarr never linked (they say Missing): found through
        their own Manual Import, listed on the item page and on Health with an Import button."""
        apps = [app] if app else arr.configured_apps()
        found = 0
        for a in apps:
            c = arr.client(a)
            if item_id is not None:
                todo = db.q("SELECT * FROM items WHERE app=? AND item_id=?", (a, item_id))
            else:
                todo = [it for it in db.q("SELECT * FROM items WHERE app=?", (a,)) if unlinked.worth_asking(a, it)]
                # anything listed before but no longer worth asking about (imported meanwhile) goes
                keep = {it["item_id"] for it in todo}
                for r in db.q("SELECT DISTINCT item_id FROM unlinked WHERE app=?", (a,)):
                    if r["item_id"] not in keep:
                        db.x("DELETE FROM unlinked WHERE app=? AND item_id=?", (a, r["item_id"]))
            for n, it in enumerate(todo):
                self.step(f"Looking for unlinked files: {it['title']}", n, len(todo))
                self.checkpoint()
                found += unlinked.scan_item(a, it["item_id"], c)
        if item_id is None:
            settings.set("last_unlinked", now())
            if found:
                db.log("warn", f"{found} file(s) in your folders aren't linked in Sonarr/Radarr",
                       "They show as Missing there, so Dubbarr can't check them. Import them from Health.")
        return found

    def job_import_unlinked(self, app, item_id, path):
        name = item_title(app, item_id)
        if settings.get("dry_run"):
            db.log("info", f"{name}: would import a file (dry run)", os.path.basename(path), app, item_id)
            return
        ok, msg = unlinked.import_file(app, item_id, path)
        db.log("action" if ok else "error", f"{name}: {'file imported' if ok else 'import failed'}", msg, app, item_id)
        if ok:
            self._resync_one(app, item_id)

    def _resync_one(self, app, item_id):
        """Pull one show/movie again (after an import) and check it the way a webhook would."""
        c = arr.client(app)
        raw = c.item(item_id)
        if not raw:
            return
        row = db.q1("SELECT * FROM items WHERE app=? AND item_id=?", (app, item_id))
        meta = _meta(app, raw, c.tags(), c.quality_profiles())
        old = db.jload(row["meta"], {}) if row else {}
        for k in ("audio_language", "subtitle_language"):
            if k in (old or {}):
                meta[k] = old[k]
        db.x("UPDATE items SET meta=? WHERE app=? AND item_id=?", (json.dumps(meta), app, item_id))
        if row and (row["monitored"] or _in_flight(app, item_id)):
            self.job_scan_item(app, item_id)
        else:
            self.job_survey(app, item_id)

    def job_sync_item(self, app, item_id):
        """Webhook path: refresh one item, then scan it if monitored."""
        known = db.q1("SELECT 1 FROM items WHERE app=? AND item_id=?", (app, item_id))
        if not known:
            self.job_sync(app)
        item = db.q1("SELECT monitored FROM items WHERE app=? AND item_id=?", (app, item_id))
        if item and (item["monitored"] or _in_flight(app, item_id)):
            self.job_scan_item(app, item_id)
        elif item:
            self.job_survey(app, item_id)

    def job_scan_item(self, app, item_id, force=False, quiet=False, season=None):
        """season: Check all on one season: only its files are re-checked (everything else is left as it is)."""
        c = arr.client(app)
        item = db.q1("SELECT * FROM items WHERE app=? AND item_id=?", (app, item_id))
        if not item:
            return
        if not item["monitored"] and not force and not _in_flight(app, item_id):
            return  # unmonitored since this was queued
        flags = filters.item_flags(item)
        files = c.files(item_id)
        self._store_langs(app, item_id, files)
        current = {}
        eps = []
        if app == "sonarr":
            eps = c.episodes(item_id)
            by_file = collections.defaultdict(list)
            for e in eps:
                if e.get("episodeFileId"):
                    by_file[e["episodeFileId"]].append(e)
            for f in files:
                feps = by_file.get(f["id"], [])
                if not feps:
                    continue
                current[min(e["id"] for e in feps)] = (f, feps)
        else:
            for f in files[:1]:
                current[item_id] = (f, [])

        todo = [(sid, ff) for sid, ff in current.items()
                if season is None or (ff[1][0].get("seasonNumber") if ff[1] else ff[0].get("seasonNumber")) == season]
        where = item["title"] + ("" if season is None else f" {'Specials' if season == 0 else f'Season {season}'}")
        for n, (slot_id, (f, feps)) in enumerate(todo):
            if force:  # a full scan shows its own overall progress
                self.step(f"Checking {where}", n, len(todo))
            excluded = app == "sonarr" and not episode_monitored(
                item, feps[0].get("seasonNumber") if feps else f.get("seasonNumber"), [e["id"] for e in feps])
            self._check_file(app, item, slot_id, f, feps, flags, force, excluded)
        if force and not quiet:
            rows = db.q("SELECT status FROM slots WHERE app=? AND item_id=?" + ("" if season is None else " AND season=?"),
                        (app, item_id) + (() if season is None else (season,)))
            cnt = collections.Counter(r["status"] for r in rows)
            db.log("info", f"Re-checked {where}",
                   f"{len(rows)} files: {cnt.get('ok', 0)} with {flags['lang_name']}, {cnt.get('missing', 0)} missing, "
                   f"{cnt.get('waiting', 0)} waiting for dub, {cnt.get('review', 0)} need review.", app, item_id)

        # episodes (or the movie) without any file: list them as "No file" so nothing silently disappears
        with_file = {e["id"] for f, feps in current.values() for e in feps}
        no_file = []
        if app == "sonarr":
            for e in eps:
                aired = e.get("airDateUtc") and str(e["airDateUtc"]) <= datetime.utcnow().isoformat()
                if not e.get("episodeFileId") and e["id"] not in with_file and aired:
                    no_file.append(e)
        elif not files:
            no_file.append(None)
        for e in no_file:
            sid = e["id"] if e else item_id
            prev = db.q1("SELECT * FROM slots WHERE app=? AND slot_id=?", (app, sid))
            if prev and prev["status"] in ("replacing", "missing", "waiting", "gave_up") and prev["file_id"] is None:
                continue  # Dubbarr is already working on it (handled below)
            season = e.get("seasonNumber") if e else None
            excluded = app == "sonarr" and not episode_monitored(item, season, [sid])
            row = dict(app=app, slot_id=sid, item_id=item_id, label=_ep_label([e]) if e else "Movie", season=season,
                       episode_ids=json.dumps([sid]), file_id=None, path="", release="", release_group="",
                       langs_raw="", tracks="[]", status="ignored" if excluded else "nofile",
                       detail="Not monitored" if excluded else "No file found",
                       attempts=prev["attempts"] if prev else 0, waiting_since=None, next_check=None,
                       replacing_since=None, last_scan=now(), updated_at=now(), strip_state=None, strip_file_id=None,
                       added_at=None, subs="[]", grabbed=None)
            db.x(f"INSERT OR REPLACE INTO slots ({','.join(row)}) VALUES ({','.join('?' * len(row))})", tuple(row.values()))
            current.setdefault(sid, None)

        # slots whose file is gone
        for s in db.q("SELECT * FROM slots WHERE app=? AND item_id=?", (app, item_id)):
            if s["slot_id"] in current:
                continue
            if s["status"] == "replacing":
                timeout = float(settings.get("replace_timeout_hours") or 48) * 3600
                if now() - (s["replacing_since"] or now()) > timeout:
                    self._set(s, status="missing", detail="Replacement never arrived; ready to try the next release")
                    self._maybe_auto_restore(s)
                    db.log("warn", f"{item['title']} {s['label']}: replacement didn't arrive",
                           "No new file after the timeout.", app, item_id, s["slot_id"])
            elif s["status"] in ("waiting", "gave_up"):
                continue
            elif s["file_id"] is None or (s["attempts"] or 0) > 0:
                # Dubbarr removed this file to replace it: keep the episode visible until a new file arrives
                if s["status"] != "missing" or not (s["detail"] or "").startswith("No file"):
                    self._set(s, status="missing", detail="No file right now (Dubbarr removed the old one). "
                                                          "Try again searches for an English release.")
            else:
                db.x("DELETE FROM slots WHERE app=? AND slot_id=?", (app, s["slot_id"]))

        self._refresh_item(app, item_id)
        self._settle_originals(app, item_id)

        if flags["auto_replace"] and item["monitored"]:
            for s in db.q("SELECT slot_id FROM slots WHERE app=? AND item_id=? AND status='missing'", (app, item_id)):
                self.job_try(app, s["slot_id"], True, False)

    def _check_file(self, app, item, slot_id, f, feps, flags, force, excluded=False):
        prev = db.q1("SELECT * FROM slots WHERE app=? AND slot_id=?", (app, slot_id))
        langs = (f.get("mediaInfo") or {}).get("audioLanguages") or ""
        new_file = not prev or prev["file_id"] != f["id"]
        same_mode = bool(prev) and (prev["status"] == "ignored") == excluded
        if prev and not new_file and not force and prev["status"] != "unscanned" and same_mode:
            db.x("UPDATE slots SET last_scan=?, subs=? WHERE app=? AND slot_id=?",
                 (now(), json.dumps(_file_langs(f)[1]), app, slot_id))
            return
        if excluded:  # season/episode not monitored: show its languages, never act on it
            res = lang.evaluate(langs, None, use_whisper=False, wanted=flags["languages"])
            season = feps[0].get("seasonNumber") if feps else None
            row = dict(app=app, slot_id=slot_id, item_id=item["item_id"], label=_ep_label(feps), season=season,
                       episode_ids=json.dumps([e["id"] for e in feps]), file_id=f["id"], path=f.get("path", ""),
                       release=f.get("sceneName") or os.path.basename(f.get("relativePath") or ""),
                       release_group=f.get("releaseGroup") or "", langs_raw=langs, tracks=json.dumps(res["tracks"]),
                       status="ignored", detail="Not monitored" + (" (specials)" if season == 0 else ""),
                       attempts=prev["attempts"] if prev else 0, waiting_since=None, next_check=None,
                       replacing_since=None, last_scan=now(), updated_at=now(),
                       strip_state=prev["strip_state"] if prev else None, strip_file_id=prev["strip_file_id"] if prev else None,
                       added_at=prev["added_at"] if prev else _added_at(f), subs=json.dumps(_file_langs(f)[1]))
            db.x(f"INSERT OR REPLACE INTO slots ({','.join(row)}) VALUES ({','.join('?' * len(row))})", tuple(row.values()))
            return
        result = lang.evaluate(langs, f.get("path"), use_whisper=flags["whisper"], wanted=flags["languages"])
        ln = flags["lang_name"]
        heard = db.q1("SELECT audio, detail FROM probes WHERE app=? AND file_id=?", (app, f["id"]))
        if heard and not (heard["detail"] or "").startswith("Whisper heard"):
            heard = None
        if any("index" in t for t in result["tracks"]) and not heard:  # read from the file itself: remember it
            db.x("INSERT OR REPLACE INTO probes (app, file_id, audio, detail, ts, item_id) VALUES (?,?,?,?,?,?)",
                 (app, f["id"], json.dumps([t.get("code", "") for t in result["tracks"]]), result["detail"], now(), item["item_id"]))
        status, detail = result["status"], result["detail"]
        label = _ep_label(feps) if app == "sonarr" else "Movie"
        release = f.get("sceneName") or os.path.basename(f.get("relativePath") or "")
        group = f.get("releaseGroup") or ""
        attempts = prev["attempts"] if prev else 0
        was = prev["status"] if prev else None
        title = item["title"]

        # name says English (e.g. "[English Dub]") but the tags don't: listen before calling it missing
        suspicious = _suspicious(item, f, flags)
        if status == "missing" and (new_file or force) and suspicious:
            # name says English, or the show is originally English: the tag is probably wrong, so listen first
            hit = lang.verify_mislabeled(f.get("path"), flags["languages"])
            if hit:
                code, conf, idx, tagged = hit
                status = "ok"
                detail = (f"Track tagged {languages.name(tagged) if tagged else 'untagged'} is actually "
                          f"{languages.name(code)} (Whisper {conf:.0%})")
                for t in result["tracks"]:
                    if t.get("index") == idx:
                        t.update({"label": f"{languages.short(tagged) or 'UND'} → {languages.short(code)}",
                                  "kind": "whisper_want", "code": code})

        # the user had Whisper listen to this exact file: what it heard beats the tags
        if heard and status != "ok":
            if set(db.jload(heard["audio"], []) or []) & set(flags["languages"]):
                status, detail = "ok", heard["detail"]

        # a file the user accepted stays accepted until it changes
        if prev and not new_file and prev["status"] == "ok" and (prev["detail"] or "").startswith("Marked OK"):
            status, detail = "ok", prev["detail"]

        # keep waiting/gave-up state when the same file is re-checked and still lacks the language
        if prev and not new_file and was in ("waiting", "gave_up") and status == "missing":
            status, detail = was, prev["detail"]

        row = dict(app=app, slot_id=slot_id, item_id=item["item_id"], label=label,
                   season=(feps[0].get("seasonNumber") if feps else None),
                   episode_ids=json.dumps([e["id"] for e in feps] or [item["item_id"]]),
                   file_id=f["id"], path=f.get("path", ""), release=release, release_group=group,
                   langs_raw=langs, tracks=json.dumps(result["tracks"]), status=status, detail=detail,
                   attempts=attempts, waiting_since=prev["waiting_since"] if prev and status == "waiting" else None,
                   next_check=prev["next_check"] if prev and status == "waiting" else None,
                   replacing_since=None, last_scan=now(), updated_at=now(),
                   strip_state=prev["strip_state"] if prev and not new_file else None,
                   strip_file_id=prev["strip_file_id"] if prev and not new_file else None,
                   added_at=_added_at(f) if new_file or not prev else prev["added_at"],
                   subs=json.dumps(_file_langs(f)[1]))
        cols = ",".join(row)
        db.x(f"INSERT OR REPLACE INTO slots ({cols}) VALUES ({','.join('?' * len(row))})", tuple(row.values()))
        if was == "replacing" and status == "ok":
            plex.refresh(f.get("path"))  # the replacement arrived and has the language: now Plex may look

        if new_file and group:
            self._group_stat(group, release, status, flags["languages"])

        if status == "ok" and flags["strip"] and not row["strip_state"]:
            hours = float(settings.get("strip_auto_hours") or 24)
            if now() - (row["added_at"] or now()) <= hours * 3600:
                self.enqueue("strip", app, slot_id, False)

        name = f"{title} {label}".strip()
        if status == "ok" and was == "replacing":
            db.log("ok", f"{name}: {ln} found", detail, app, item["item_id"], slot_id)
            notify.send("replaced", f"{name} replaced", f"New release has {ln} audio. {detail}.")
        elif status == "ok" and new_file:
            db.log("ok", f"{name} passed", detail, app, item["item_id"], slot_id)
        elif status == "missing" and was != "missing":
            db.log("missing", f"{name}: no {ln} audio", f"{detail}. Release: {release}", app, item["item_id"], slot_id)
            notify.send("missing", f"No {ln} in {name}", f"{detail}\nRelease: {release}")
        elif status == "review" and was != "review":
            db.log("review", f"{name} needs review", detail, app, item["item_id"], slot_id)
            notify.send("review", f"{name} needs a look", detail)

    def _group_stat(self, group, release, status, wanted):
        if status not in ("ok", "missing"):
            return
        claimed = bool(languages.release_rx(wanted).search(release or ""))
        db.x("INSERT INTO groups (name, last_seen, last_release) VALUES (?,?,?) ON CONFLICT(name) DO UPDATE SET "
             "last_seen=excluded.last_seen, last_release=excluded.last_release", (group, now(), release))
        if status == "ok":
            db.x("UPDATE groups SET passed=passed+1 WHERE name=?", (group,))
        else:
            db.x("UPDATE groups SET failed=failed+1, claimed_failed=claimed_failed+? WHERE name=?",
                 (1 if claimed else 0, group))

    def _set(self, slot, **kw):
        kw["updated_at"] = now()
        sets = ",".join(f"{k}=?" for k in kw)
        db.x(f"UPDATE slots SET {sets} WHERE app=? AND slot_id=?", (*kw.values(), slot["app"], slot["slot_id"]))
        self._refresh_item(slot["app"], slot["item_id"])
        if kw.get("status") in ("waiting", "gave_up"):
            self._maybe_auto_restore(slot)

    def _maybe_auto_restore(self, slot):
        """A replacement didn't work out (no more releases, out of tries, never arrived) while the original is kept
        in .dubbarr-recycle: put it back instead of leaving the episode without a file."""
        if not settings.get("replace_auto_restore"):
            return
        kept = db.q1("SELECT id FROM replaced WHERE app=? AND slot_id=? AND status='kept'", (slot["app"], slot["slot_id"]))
        if kept:
            self.enqueue("restore_original", kept["id"], True)

    def _refresh_item(self, app, item_id):
        slots = db.q("SELECT status, tracks FROM slots WHERE app=? AND item_id=?", (app, item_id))
        statuses = {s["status"] for s in slots} - ({"ignored", "nofile"} if len({s["status"] for s in slots} - {"ignored", "nofile"}) else set())
        status = next((p for p in PRIORITY if p in statuses), "unscanned")
        labels = []
        for s in slots:
            for t in db.jload(s["tracks"], []) or []:
                lab = t["label"].split(" → ")[-1].rstrip("?")
                if lab not in labels:
                    labels.append(lab)
        colour = {"ok": "green", "review": "yellow", "unscanned": "yellow"}
        states = [colour.get(s["status"], "red") for s in slots if s["status"] not in ("ignored", "nofile")]
        state = "red" if "red" in states else "yellow" if "yellow" in states else "green" if states else None
        db.x("UPDATE items SET status=?, file_count=?, audio_summary=?, last_scan=? WHERE app=? AND item_id=?",
             (status, len(slots), " · ".join(labels[:5]), now(), app, item_id))
        if state:
            db.x("UPDATE items SET lang_state=? WHERE app=? AND item_id=?", (state, app, item_id))

    # ------------------------------------------------------------- replacing
    def _find_grab(self, app, history, slot):
        """The 'grabbed' history record that produced this slot's current file."""
        eps = set(db.jload(slot["episode_ids"], []) or [])
        key = "episodeId" if app == "sonarr" else "movieId"
        mine = [h for h in history if h.get(key) in eps] if app == "sonarr" else history
        download_id = None
        for h in mine:
            if h.get("eventType") in ("downloadFolderImported", "downloadImported"):
                data = h.get("data") or {}
                if slot["path"] and data.get("importedPath") == slot["path"]:
                    download_id = h.get("downloadId")
                    break
        grabs = [h for h in mine if h.get("eventType") == "grabbed"]
        if download_id:
            for h in grabs:
                if h.get("downloadId") == download_id:
                    return h
        for h in grabs:  # fall back to the release name
            if slot["release"] and h.get("sourceTitle") == slot["release"]:
                return h
        return None

    def _candidates(self, app, c, slot, group_slots, wanted, releases=None):
        """Releases worth grabbing, best first. Every release looked at also gets r["_tier"] (3 names the language,
        2 Dual Audio, 1 MULTi, 0 nothing) and r["_skip"] (why Dubbarr wouldn't pick it), for interactive search."""
        rx = languages.release_rx(wanted)
        explicit = languages.release_rx(wanted, include_multi=False)
        ids = [s["slot_id"] for s in group_slots]
        blocked = {_norm(r["release"]) for r in db.q(
            f"SELECT release FROM local_blocklist WHERE app=? AND slot_id IN ({','.join('?' * len(ids))})", (app, *ids))}
        blocked |= {_norm(s["release"]) for s in group_slots if s["release"]}
        if releases is not None:
            pass
        elif app == "sonarr" and len(group_slots) > 1 and slot["season"] is not None:
            releases = c.releases(seriesId=slot["item_id"], seasonNumber=slot["season"])
        elif app == "sonarr":
            releases = c.releases(episodeId=(db.jload(slot["episode_ids"], []) or [slot["slot_id"]])[0])
        else:
            releases = c.releases(movieId=slot["item_id"])
        bad_groups = {g["name"].lower() for g in db.q(
            "SELECT name FROM groups WHERE claimed_failed>=2 AND failed>passed")}
        good = []
        why = self.last_search = {"total": len(releases), "no_lang_words": 0, "blocked": 0, "rejected": [], "skipped": []}
        # which episodes we need, so a release Sonarr mapped to a different episode is never grabbed
        want_ids = set(db.jload(slot["episode_ids"], []) or []) if app == "sonarr" else set()
        for s2 in group_slots:
            if app == "sonarr":
                want_ids |= set(db.jload(s2["episode_ids"], []) or [])
        want_nums = set()
        if app == "sonarr" and want_ids:
            try:
                want_nums = {(e.get("seasonNumber"), e.get("episodeNumber")) for e in c.episodes(slot["item_id"])
                             if e.get("id") in want_ids}
            except arr.ArrError:
                want_nums = set()
        for r in releases:
            title = r.get("title") or ""
            r["_tier"], r["_skip"] = 0, ""
            if not title:
                continue
            if explicit.search(title):
                r["_tier"] = 3
            elif languages.DUAL_RX.search(title):
                r["_tier"] = 2
            elif languages.MULTI_ONLY_RX.search(title):
                r["_tier"] = 1
            if app == "sonarr" and want_ids:
                mapped_ids = {m.get("id") for m in (r.get("mappedEpisodeInfo") or []) if m.get("id")}
                mapped_nums = {(r.get("mappedSeasonNumber"), n) for n in (r.get("mappedEpisodeNumbers") or [])}
                if r.get("fullSeason") and len(group_slots) > 1:
                    pass  # season pack for a group: Sonarr maps the whole season
                elif mapped_ids and not want_ids & mapped_ids:
                    why["skipped"].append(f"{title} — Sonarr matched it to a different episode")
                    r["_skip"] = "Sonarr matched it to a different episode"
                    continue
                elif not mapped_ids and mapped_nums and want_nums and not want_nums & mapped_nums:
                    s_, e_ = sorted(mapped_nums)[0]
                    r["_skip"] = (f"Sonarr matched it to {s_}x{e_:02d}" if isinstance(e_, int) else
                                  "Sonarr matched it to a different episode")
                    why["skipped"].append(f"{title} — {r['_skip']}")
                    continue
            if _norm(title) in blocked:
                why["blocked"] += 1
                r["_skip"] = "Already tried, or the file you have now"
                continue
            if not rx.search(title):
                why["no_lang_words"] += 1
                r["_skip"] = "Name doesn't mention the language, Dual or MULTi"
                continue
            if r.get("rejected") and not all(_rejection_ok(x) for x in _rejections(r)):
                bad = [x for x in _rejections(r) if not _rejection_ok(x)]
                why["rejected"].append(f"{title} — {bad[0] if bad else 'rejected'}")
                r["_skip"] = f"Sonarr/Radarr: {bad[0] if bad else 'rejected'}"
                continue
            # tier 3: names the language (ENG, English, Dub...); 2: Dual Audio; 1: MULTi
            if explicit.search(title):
                tier = 3
            elif languages.DUAL_RX.search(title):
                tier = 2
            elif languages.MULTI_ONLY_RX.search(title):
                tier = 1
            else:
                continue
            if tier < 3:
                grp = (r.get("releaseGroup") or (title.rsplit("-", 1)[-1] if "-" in title else "")).strip().lower()
                if "fre" not in wanted and (languages.FRENCH_MARK_RX.search(title) or
                                            (tier == 1 and grp in languages.FRENCH_GROUPS)):
                    why["skipped"].append(f"{title} — French MULTi")
                    r["_skip"] = "French MULTi (usually no English)"
                    continue  # French MULTi: French + original language, usually no English
                if grp and grp in bad_groups:
                    why["skipped"].append(f"{title} — group keeps mislabeling")
                    r["_skip"] = "This group keeps mislabeling languages"
                    continue  # this group's Dual Audio/MULTi releases keep turning out without the language
            r["_tier"] = tier
            good.append(r)
        pack = len(group_slots) > 1
        good.sort(key=lambda r: (
            r["_tier"],
            1 if (pack and r.get("fullSeason")) else 0,
            r.get("customFormatScore") or 0,
            r.get("qualityWeight") or 0,
            r.get("seeders") or 0,
        ), reverse=True)
        return good

    def _mark_mislabeled(self, slot, code, conf, idx, tagged, name):
        tracks = db.jload(slot["tracks"], []) or []
        for t in tracks:
            if t.get("index") == idx or (not any("index" in x for x in tracks) and t.get("code") == tagged):
                t.update({"label": f"{languages.short(tagged) or 'UND'} → {languages.short(code)}", "kind": "whisper_want",
                          "code": code, "whisper": {"lang": code, "conf": round(conf, 2)}})
                break
        detail = (f"Track tagged {languages.name(tagged) if tagged else 'untagged'} is actually "
                  f"{languages.name(code)} (Whisper {conf:.0%}); kept the file")
        self._set(slot, status="ok", detail=detail, tracks=json.dumps(tracks))
        db.log("ok", f"{name}: mislabeled track, not replaced", detail, slot["app"], slot["item_id"], slot["slot_id"])

    def _schedule_wait(self, slot):
        since = slot["waiting_since"] or now()
        weekly = int(settings.get("wait_weekly_weeks") or 8) * 7 * DAY
        step = 7 * DAY if now() - since < weekly else 30 * DAY
        return since, now() + step

    def job_try(self, app, slot_id, act=True, manual=True, force=False, pick=None, verify=False):
        """Look for a release in the wanted language; replace the file if one exists, otherwise wait for the dub.
        force: the user hit the magnifying glass on this episode: search and replace no matter what Dubbarr thinks
        of the current file, monitored or not, ignoring the try limit and the hourly cap."""
        slot = db.q1("SELECT * FROM slots WHERE app=? AND slot_id=?", (app, slot_id))
        if not slot:
            return
        allowed = ("missing", "waiting", "review", "gave_up", "nofile") if manual else ("missing", "waiting")
        if force:
            if slot["status"] == "replacing":
                return
        elif slot["status"] not in allowed:
            return
        # in dry run, don't re-search the indexers for the same slot more than once a day
        if not manual and (slot["detail"] or "").startswith("Dry run") and now() - (slot["updated_at"] or 0) < DAY:
            return
        if not force and slot["status"] != "nofile" and (slot["status"] == "review" or not (db.jload(slot["tracks"], []) or [])):
            # language never confirmed: check the file again (ffprobe + Whisper) before searching for replacements
            self.job_scan_item(app, slot["item_id"], True, quiet=True)
            slot = db.q1("SELECT * FROM slots WHERE app=? AND slot_id=?", (app, slot_id))
            # still unsure after the re-check: a manual Try again goes on to search anyway
            if not slot or (slot["status"] not in ("missing", "waiting") and not (manual and slot["status"] == "review")):
                return
        title = item_title(app, slot["item_id"])
        name = f"{title} {slot['label'] if app == 'sonarr' else ''}".strip()
        item = db.q1("SELECT * FROM items WHERE app=? AND item_id=?", (app, slot["item_id"])) or {"app": app}
        flags = filters.item_flags(item)
        ln = flags["lang_name"]
        max_attempts = int(settings.get("max_attempts") or 3)
        if slot["attempts"] >= max_attempts and not force:
            if slot["status"] != "gave_up":
                self._set(slot, status="gave_up", detail=f"Tried {slot['attempts']} releases without {ln}")
                db.log("gave_up", f"{name}: gave up", f"{slot['attempts']} replacements failed.", app, slot["item_id"], slot_id)
                notify.send("gave_up", f"Gave up on {name}", f"Tried {slot['attempts']} releases, none had {ln}. Reset it in Dubbarr to try again.")
            return
        if act and not force and not self._budget_ok():
            db.log("info", f"{name}: waiting for the hourly limit", "Max replacements per hour reached; will retry next scan.",
                   app, slot["item_id"], slot_id)
            return

        c = arr.client(app)
        history = c.history(slot["item_id"])
        grab = self._find_grab(app, history, slot)
        group = [slot]
        if app == "sonarr" and grab and grab.get("downloadId") and not pick and not force:
            for s in db.q("SELECT * FROM slots WHERE app=? AND item_id=? AND status IN ('missing','waiting') AND slot_id!=?",
                          (app, slot["item_id"], slot_id)):
                g2 = self._find_grab(app, history, s)
                if g2 and g2.get("downloadId") == grab["downloadId"]:
                    group.append(s)

        # Last safety check before anything is deleted: is a track tagged e.g. Japanese actually the English dub?
        if act and not pick and (not force or verify) and slot["status"] in ("missing", "review"):
            hit = lang.verify_mislabeled(slot["path"], flags["languages"])
            if hit:
                code, conf, idx, tagged = hit
                self._mark_mislabeled(slot, code, conf, idx, tagged, name)
                return
        cands = [pick] if pick else self._candidates(app, c, slot, group, flags["languages"])
        if not cands and force and slot["status"] in ("ok", "ignored"):
            w = getattr(self, "last_search", {}) or {}
            db.log("info", f"{name}: no other release found",
                   f"Indexers returned {w.get('total', 0)} release(s), none with {ln} that hasn't been tried. "
                   "Kept the current file.", app, slot["item_id"], slot_id)
            return
        if not cands:
            for s in group:
                since, nxt = self._schedule_wait(s)
                cutoff = int(settings.get("wait_cutoff_months") or 0)
                if cutoff and now() - since > cutoff * 30 * DAY:
                    self._set(s, status="gave_up", detail=f"No {ln} release after {cutoff} months")
                    continue
                first = s["status"] != "waiting"
                self._set(s, status="waiting", waiting_since=since, next_check=nxt,
                          detail=f"No {ln} release available yet")
                if first or manual:
                    w = getattr(self, "last_search", {}) or {}
                    parts = [f"Indexers returned {w.get('total', 0)} release(s)"]
                    if w.get("no_lang_words"):
                        parts.append(f"{w['no_lang_words']} don't mention {ln}/Dual/MULTi in the name")
                    if w.get("blocked"):
                        parts.append(f"{w['blocked']} already tried")
                    if w.get("rejected"):
                        parts.append(f"{len(w['rejected'])} rejected by Sonarr/Radarr, e.g. {w['rejected'][0]}")
                    if w.get("skipped"):
                        parts.append(f"{len(w['skipped'])} skipped, e.g. {w['skipped'][0]}")
                    db.log("waiting", f"{title} {s['label']}: waiting for dub",
                           "; ".join(parts) + ". Keeping the current file.", app, s["item_id"], s["slot_id"])
            if slot["status"] != "waiting":
                notify.send("waiting", f"Waiting for dub: {name}",
                            f"No {ln} release yet{' (season pack, ' + str(len(group)) + ' episodes)' if len(group) > 1 else ''}. "
                            "Dubbarr will keep checking.")
            return

        best = cands[0]
        was_waiting = slot["status"] == "waiting"
        if not act:
            for s in group:
                self._set(s, status="missing", detail=f"{ln} release available: {best['title']}")
            db.log("dub_found", f"{name}: {ln} release found", best["title"], app, slot["item_id"], slot_id)
            notify.send("dub_found", f"{ln} release found for {name}", f"{best['title']}\nOpen Dubbarr and click Try again.")
            return

        if settings.get("dry_run"):
            for s in group:
                self._set(s, detail=f"Dry run: would replace with {best['title']}")
            db.log("dry_run", f"Dry run: would replace {name}",
                   f"Would blocklist “{slot['release']}”, delete {len(group)} file(s), re-monitor and grab “{best['title']}”.",
                   app, slot["item_id"], slot_id)
            return

        # 1) delete file(s) while history still links them, 2) re-monitor (undoes unmonitor-on-delete),
        # 3) grab the new release, 4) mark the old grab failed so it's blocklisted.
        # Grabbing before step 4 means Sonarr's own "redownload failed" search sees the queue and stands down.
        ids = set()
        for s in group:
            ids.update(db.jload(s["episode_ids"], []) or [])
        # Delete whatever file Sonarr/Radarr has for these episodes *right now* (ids can change after a rename or
        # upgrade), and make sure it's really gone before grabbing. If the old file stayed, Sonarr would refuse to
        # import the new one as "not an upgrade".
        def current_files():
            if app == "sonarr":
                return {e["episodeFileId"] for e in c.episodes(slot["item_id"])
                        if e.get("id") in ids and e.get("episodeFileId")}
            return {f["id"] for f in c.files(slot["item_id"])}
        kept = []  # (replaced row id, original path, recycle path)
        try:
            doomed = current_files()
            if doomed:
                kept = self._keep_originals(app, c, slot, group, doomed, name)
            for fid in doomed:
                try:
                    c.delete_file(fid)
                except arr.ArrError as e:
                    if "404" not in str(e):
                        raise
            left = current_files()
        except arr.ArrError as e:
            left, err = {"?"}, str(e)
        else:
            err = ""
        if left:
            for rid, orig, rpath in kept:  # nothing will be grabbed: put the originals straight back
                try:
                    strip.restore(orig, rpath)
                    db.x("DELETE FROM replaced WHERE id=?", (rid,))
                except (OSError, strip.StripError) as e:
                    log.warning("couldn't put %s back: %s", orig, e)
            msg = err or "Sonarr/Radarr still lists the old file after deleting it"
            for s in group:
                self._set(s, detail=f"Couldn't remove the old file, so nothing was grabbed: {msg}")
            db.log("error", f"{name}: replacement stopped", f"Couldn't remove the old file ({msg}). Nothing was grabbed; "
                   "try again, or delete it in Sonarr/Radarr.", app, slot["item_id"], slot_id)
            return
        c.monitor(sorted(ids) or [slot["item_id"]], True)
        c.grab(best)
        if grab:
            try:
                c.mark_failed(grab["id"])
            except arr.ArrError as e:
                log.warning("mark failed: %s", e)
        self._spend()
        for s in group:
            if s["release"]:
                db.x("INSERT INTO local_blocklist (app, slot_id, release, ts) VALUES (?,?,?,?)",
                     (app, s["slot_id"], s["release"], now()))
            self._set(s, status="replacing", attempts=s["attempts"] + 1, replacing_since=now(), file_id=None,
                      waiting_since=None, next_check=None, detail=f"Grabbed {best['title']}", grabbed=best["title"])
        pack = f" ({len(group)} episodes from one pack)" if len(group) > 1 else ""
        db.log("replacing", f"Replacing {name}{pack}",
               f"Blocklisted “{slot['release']}” and grabbed “{best['title']}”. Attempt {slot['attempts'] + 1} of {max_attempts}.",
               app, slot["item_id"], slot_id)
        if was_waiting:
            notify.send("dub_found", f"{ln} dub found for {name}", f"Grabbed {best['title']}")

    def _keep_originals(self, app, c, slot, group, file_ids, name):
        """Before Sonarr/Radarr delete the files being replaced, move them into .dubbarr-recycle so a bad replacement
        can be undone. Only the first original of an episode is kept: a failed replacement isn't worth keeping.
        Read-only media (or the setting off) means plain deletion, as before."""
        if not settings.get("replace_keep_originals"):
            return []
        out = []
        try:
            files = {f["id"]: f for f in c.files(slot["item_id"])}
            eps = c.episodes(slot["item_id"]) if app == "sonarr" else []
        except arr.ArrError:
            return []
        for fid in file_ids:
            f = files.get(fid)
            if not f or not f.get("path"):
                continue
            owner = slot
            if app == "sonarr":
                f_eps = {e["id"] for e in eps if e.get("episodeFileId") == fid}
                owner = next((s for s in group if set(db.jload(s["episode_ids"], []) or []) & f_eps), slot)
            if db.q1("SELECT 1 FROM replaced WHERE app=? AND slot_id=? AND status='kept'", (app, owner["slot_id"])):
                continue  # the real original is already kept
            local = settings.map_path(f["path"])
            try:
                if not os.path.isfile(local):
                    raise strip.StripError("file isn't reachable inside the container")
                rpath = strip.recycle(local)
            except (OSError, strip.StripError) as e:
                db.log("warn", f"{name}: original not kept", f"Couldn't move it to .dubbarr-recycle ({e}); "
                       "Sonarr/Radarr deletes it as usual. Mount media read/write to keep originals.",
                       app, owner["item_id"], owner["slot_id"])
                continue
            rid = db.x("INSERT INTO replaced (ts, app, item_id, slot_id, path, recycle_path, release, status) "
                       "VALUES (?,?,?,?,?,?,?, 'kept')", (now(), app, owner["item_id"], owner["slot_id"], local, rpath,
                                                         f.get("sceneName") or os.path.basename(local)))
            out.append((rid, local, rpath))
        return out

    def _settle_originals(self, app, item_id):
        """A replacement arrived and has the language: the kept original isn't needed any more."""
        for r in db.q("SELECT r.*, s.status AS slot_status, s.file_id FROM replaced r JOIN slots s "
                      "ON s.app=r.app AND s.slot_id=r.slot_id WHERE r.app=? AND r.item_id=? AND r.status='kept'",
                      (app, item_id)):
            if r["slot_status"] == "ok" and r["file_id"]:
                try:
                    if os.path.isfile(r["recycle_path"]):
                        os.remove(r["recycle_path"])
                    d = os.path.dirname(r["recycle_path"])
                    if os.path.isdir(d) and not os.listdir(d):
                        os.rmdir(d)
                except OSError as e:
                    log.warning("couldn't delete kept original %s: %s", r["recycle_path"], e)
                    continue
                db.x("UPDATE replaced SET status='deleted' WHERE id=?", (r["id"],))

    def job_restore_original(self, rid, auto=False):
        """Undo a replacement: cancel its download, remove the new file, put the original back, have Sonarr/Radarr
        pick it up again. By hand: Dubbarr then leaves that episode alone until you click Try again.
        auto (the replacement didn't work out): an episode waiting for its dub keeps waiting, with the original."""
        r = db.q1("SELECT * FROM replaced WHERE id=?", (rid,))
        if not r or r["status"] != "kept":
            return
        app, slot = r["app"], db.q1("SELECT * FROM slots WHERE app=? AND slot_id=?", (r["app"], r["slot_id"]))
        if auto and slot and slot["status"] == "replacing":
            return  # a new attempt started in the meantime
        if auto and slot and slot["status"] == "waiting":
            final = dict(status="waiting", waiting_since=slot["waiting_since"], next_check=slot["next_check"],
                         detail="Original restored while waiting for the dub. Dubbarr keeps checking for it.")
        elif auto:
            final = dict(status="gave_up", detail="Replacement didn't work out, so the original was put back. "
                                                  "Click Try again to search once more.")
        else:
            final = dict(status="gave_up", detail="Original restored. Dubbarr leaves it alone until you click "
                                                  "Try again or Reset.")
        name = f"{item_title(app, r['item_id'])} {slot['label'] if slot and app == 'sonarr' else ''}".strip()
        c = arr.client(app)
        ids = set(db.jload(slot["episode_ids"], []) or []) if slot else set()
        try:
            for q in c.queue():
                if (app == "sonarr" and q.get("episodeId") in ids) or (app == "radarr" and q.get("movieId") == r["item_id"]):
                    c.remove_from_queue(q["id"], blocklist=False)
            if app == "sonarr":
                fids = {e["episodeFileId"] for e in c.episodes(r["item_id"]) if e.get("id") in ids and e.get("episodeFileId")}
            else:
                fids = {f["id"] for f in c.files(r["item_id"])}
            for fid in fids:
                c.delete_file(fid)
        except arr.ArrError as e:
            db.log("error", f"{name}: restore failed", f"Sonarr/Radarr: {e}", app, r["item_id"], r["slot_id"])
            return
        try:
            if os.path.exists(r["path"]):
                raise strip.StripError("another file is already at the original's place")
            strip.restore(r["path"], r["recycle_path"])
        except (OSError, strip.StripError) as e:
            db.log("error", f"{name}: restore failed", str(e), app, r["item_id"], r["slot_id"])
            return
        db.x("UPDATE replaced SET status='restored' WHERE id=?", (rid,))
        plex.refresh(r["path"])
        if slot and slot["grabbed"]:
            db.x("INSERT INTO local_blocklist (app, slot_id, release, ts) VALUES (?,?,?,?)",
                 (app, slot["slot_id"], slot["grabbed"], now()))
        try:
            c.command("RescanSeries", seriesId=r["item_id"]) if app == "sonarr" else \
                c.command("RescanMovie", movieId=r["item_id"])
        except arr.ArrError as e:
            log.warning("rescan after restore: %s", e)
        if slot:
            self._set(slot, replacing_since=None, grabbed=None, **final)
        db.log("ok", f"{name}: original restored" + (" automatically" if auto else ""),
               f"Put back “{r['release']}” and asked Sonarr/Radarr to rescan." +
               (" The replacement didn't work out." if auto else ""), app, r["item_id"], r["slot_id"])
        for _ in range(RESTORE_WAIT):  # let Sonarr/Radarr finish the rescan, then show it
            time.sleep(5)
            try:
                if any(settings.map_path(f.get("path") or "") == r["path"] for f in c.files(r["item_id"])):
                    break
            except arr.ArrError:
                break
        self.job_scan_item(app, r["item_id"], True, quiet=True)
        slot = db.q1("SELECT * FROM slots WHERE app=? AND slot_id=?", (app, r["slot_id"]))
        if slot and slot["status"] in ("missing", "waiting", "gave_up"):
            self._set(slot, **final)

    STUCK_STATES = ("importBlocked", "importFailed", "failedPending", "failed")

    def job_check_queue(self):
        """A replacement that can't be imported (wrong episode, not an upgrade, failed download...) is removed from
        the download client, blocklisted, and the next release is tried."""
        if not hasattr(self, "_stuck"):
            self._stuck = {}
        for app in arr.configured_apps():
            slots = db.q("SELECT * FROM slots WHERE app=? AND status='replacing'", (app,))
            if not slots:
                continue
            c = arr.client(app)
            try:
                records = c.queue()
            except arr.ArrError as e:
                log.warning("queue check failed: %s", e)
                continue
            for r in records:
                state = r.get("trackedDownloadState") or ""
                status = (r.get("trackedDownloadStatus") or "").lower()
                stuck = state in self.STUCK_STATES or (state == "importPending" and status in ("warning", "error"))
                if not stuck:
                    self._stuck.pop((app, r.get("id")), None)
                    continue
                log.info("queue: %s is stuck (%s/%s)", r.get("title"), state, status)
                for s in slots:
                    same_title = bool(s["grabbed"] and r.get("title")) and _norm(r.get("title")) == _norm(s["grabbed"])
                    if app == "sonarr":
                        # The download client's name can differ a little from the indexer's, so also accept a
                        # download in this series whose name carries this episode's number (S02E07).
                        names_ep = r.get("seriesId") == s["item_id"] and s["label"] and \
                            s["label"].split("-")[0].lower() in (r.get("title") or "").lower()
                        mine = r.get("episodeId") in (db.jload(s["episode_ids"], []) or []) or \
                            (r.get("seriesId") == s["item_id"] and same_title) or names_ep
                    else:
                        mine = r.get("movieId") == s["item_id"]
                    if not mine:
                        continue
                    if s["grabbed"] and r.get("title") and not same_title and not (app == "sonarr" and names_ep):
                        continue  # some other download for this episode: not ours to touch
                    wrong_ep = app == "sonarr" and r.get("episodeId") and \
                        r.get("episodeId") not in (db.jload(s["episode_ids"], []) or [])
                    first = self._stuck.setdefault((app, r.get("id")), now())
                    # Sonarr tied our download to a different episode: it can never import, so act right away.
                    # Otherwise give Sonarr a few minutes to sort it out itself.
                    if not wrong_ep and now() - first < 240:
                        continue
                    msgs = [m for sm in (r.get("statusMessages") or []) for m in (sm.get("messages") or [])]
                    reason = msgs[0] if msgs else (r.get("errorMessage") or state)
                    # Only a broken download is blocklisted in Sonarr/Radarr. An import problem (wrong episode match,
                    # "not an upgrade") says nothing bad about the release, and a Sonarr blocklist would also stop the
                    # right episode from grabbing it. Dubbarr just skips it for this episode.
                    broken = state in ("failedPending", "failed")
                    try:
                        c.remove_from_queue(r["id"], blocklist=broken)
                    except arr.ArrError as e:
                        db.log("error", f"{item_title(app, s['item_id'])} {s['label']}: couldn't remove stuck download",
                               str(e), app, s["item_id"], s["slot_id"])
                        continue
                    self._stuck.pop((app, r.get("id")), None)
                    for rel in {s["grabbed"], r.get("title")} - {None, ""}:
                        db.x("INSERT INTO local_blocklist (app, slot_id, release, ts) VALUES (?,?,?,?)",
                             (app, s["slot_id"], rel, now()))
                    name = f"{item_title(app, s['item_id'])} {s['label'] if app == 'sonarr' else ''}".strip()
                    db.log("missing", f"{name}: download couldn't be imported",
                           f"{r.get('title')}: {reason}. Removed it" + (", blocklisted it (broken download)" if broken else
                                                                       " (not blocklisted; skipped for this episode only)")
                           + ", trying the next release.",
                           app, s["item_id"], s["slot_id"])
                    self._set(s, status="missing", replacing_since=None, grabbed=None,
                              detail=f"Last download couldn't be imported ({reason[:120]}); trying the next release")
                    self.enqueue("try", app, s["slot_id"], True, False)
                    break

    def job_force_search(self, app, item_id, ep_ids):
        """Magnifying glass on one episode (or the movie): read the show's files, then search and replace that one."""
        self.job_scan_item(app, item_id, True, quiet=True)
        want = set(ep_ids or [])
        slot = None
        for s in db.q("SELECT * FROM slots WHERE app=? AND item_id=?", (app, item_id)):
            if app == "radarr" or set(db.jload(s["episode_ids"], []) or [s["slot_id"]]) & want:
                slot = s
                break
        name = item_title(app, item_id)
        if not slot:
            db.log("warn", f"{name}: couldn't search", "That episode isn't in Sonarr's list any more.", app, item_id)
            return
        if slot["status"] == "replacing":
            db.log("info", f"{name} {slot['label']}: already replacing", "A replacement is already downloading.",
                   app, item_id, slot["slot_id"])
            return
        db.log("info", f"{name} {slot['label'] if app == 'sonarr' else ''}: manual search".replace("  ", " "),
               "Searching for a release with the right language.", app, item_id, slot["slot_id"])
        self.job_try(app, slot["slot_id"], True, True, force=True)

    BAD = ("missing", "review", "waiting", "gave_up", "nofile", "unscanned")

    def job_force_season(self, app, item_id, season):
        """Season magnifying glass: read the show's files, then search for every episode in the season that has
        no file or no confirmed primary language. Episodes that already have it are left alone."""
        self.job_scan_item(app, item_id, True, quiet=True)
        name = item_title(app, item_id)
        slots = db.q("SELECT * FROM slots WHERE app=? AND item_id=? AND season=? ORDER BY label", (app, item_id, season))
        targets = [s for s in slots if s["status"] in self.BAD]
        label = "Specials" if season == 0 else f"Season {season}"
        if not targets:
            db.log("info", f"{name} {label}: nothing to search",
                   "Every episode in this season already has the right language (or is downloading).", app, item_id)
            return
        db.log("info", f"{name} {label}: season search",
               f"Searching {len(targets)} episode(s) without the right language or without a file: "
               + ", ".join(s["label"] for s in targets[:12]) + ("…" if len(targets) > 12 else ""), app, item_id)
        for n, s in enumerate(targets):
            self.step(f"Season search: {name} {s['label']}", n, len(targets))
            try:
                self.job_try(app, s["slot_id"], True, True, force=True, verify=True)
            except arr.ArrError as e:
                db.log("error", f"{name} {s['label']}: search failed", str(e), app, item_id, s["slot_id"])

    def releases_for(self, app, item_id, ep_ids):
        """Interactive search (runs in the request): every release the indexers return for one episode or a movie,
        with Dubbarr's read of each. Nothing is grabbed."""
        item = db.q1("SELECT * FROM items WHERE app=? AND item_id=?", (app, item_id))
        if not item:
            raise ValueError("unknown item")
        c = arr.client(app)
        flags = filters.item_flags(item)
        slot_id = min(ep_ids) if app == "sonarr" else item_id
        slot = db.q1("SELECT * FROM slots WHERE app=? AND slot_id=?", (app, slot_id))
        if not slot:  # not scanned yet: enough of a slot to judge releases
            release = ""
            try:
                for f in c.files(item_id):
                    if app == "radarr" or set(ep_ids) & {e["id"] for e in c.episodes(item_id) if e.get("episodeFileId") == f["id"]}:
                        release = f.get("sceneName") or os.path.basename(f.get("relativePath") or "")
                        break
            except arr.ArrError:
                pass
            slot = {"app": app, "slot_id": slot_id, "item_id": item_id, "episode_ids": json.dumps(list(ep_ids)),
                    "season": None, "release": release}
        rels = c.releases(episodeId=ep_ids[0]) if app == "sonarr" else c.releases(movieId=item_id)
        self._candidates(app, c, slot, [slot], flags["languages"], releases=rels)
        out = []
        for r in rels:
            q = ((r.get("quality") or {}).get("quality") or {}).get("name") or ""
            out.append({"guid": r.get("guid"), "indexerId": r.get("indexerId"), "title": r.get("title") or "",
                        "indexer": r.get("indexer") or "", "size": r.get("size") or 0, "quality": q,
                        "age": r.get("ageHours") if r.get("ageHours") is not None else (r.get("age") or 0) * 24,
                        "seeders": r.get("seeders"), "leechers": r.get("leechers"), "protocol": r.get("protocol") or "",
                        "score": r.get("customFormatScore") or 0, "tier": r.get("_tier", 0), "skip": r.get("_skip", ""),
                        "rejections": _rejections(r), "_raw": r})
        out.sort(key=lambda x: (not x["skip"], x["tier"], x["score"], x["seeders"] or 0), reverse=True)
        self._release_cache = {k: v for k, v in (getattr(self, "_release_cache", {}) or {}).items() if now() - v[0] < 3600}
        for x in out:
            self._release_cache[(app, x["guid"])] = (now(), x.pop("_raw"))
        return {"releases": out, "language": flags["lang_name"], "current": slot.get("release") or ""}

    def job_manual_grab(self, app, item_id, ep_ids, guid):
        """Interactive search pick: replace this episode's (or movie's) file with the chosen release."""
        hit = (getattr(self, "_release_cache", {}) or {}).get((app, guid))
        name = item_title(app, item_id)
        if not hit:
            db.log("error", f"{name}: grab expired", "That search result is too old. Search again and pick it.", app, item_id)
            return
        self.job_scan_item(app, item_id, True, quiet=True)
        want = set(ep_ids or [])
        slot = next((s for s in db.q("SELECT * FROM slots WHERE app=? AND item_id=?", (app, item_id))
                     if app == "radarr" or set(db.jload(s["episode_ids"], []) or [s["slot_id"]]) & want), None)
        if not slot:
            db.log("error", f"{name}: couldn't grab", "That episode isn't in Sonarr's list any more.", app, item_id)
            return
        if slot["status"] == "replacing":
            db.log("info", f"{name} {slot['label']}: already replacing", "A replacement is already downloading.",
                   app, item_id, slot["slot_id"])
            return
        db.log("info", f"{name} {slot['label'] if app == 'sonarr' else ''}: interactive grab".replace("  ", " "),
               hit[1].get("title") or "", app, item_id, slot["slot_id"])
        self.job_try(app, slot["slot_id"], True, True, force=True, pick=hit[1])

    def job_waiting_checks(self):
        due = db.q("SELECT * FROM slots WHERE status='waiting' AND (next_check IS NULL OR next_check<=?) LIMIT 20", (now(),))
        flist = filters.all_filters()
        for s in due:
            item = db.q1("SELECT * FROM items WHERE app=? AND item_id=?", (s["app"], s["item_id"]))
            if not item or not item["monitored"]:
                continue
            flags = filters.item_flags(item, flist)
            self.job_try(s["app"], s["slot_id"], flags["auto_replace"], False)

    def job_digest(self):
        settings.set("last_digest", now())
        rows = db.q("SELECT s.*, i.title FROM slots s JOIN items i ON i.app=s.app AND i.item_id=s.item_id "
                    "WHERE s.status IN ('waiting','missing','review') ORDER BY s.waiting_since")
        if not rows:
            return
        counts = collections.Counter(r["status"] for r in rows)
        oldest = min((r["waiting_since"] for r in rows if r["waiting_since"]), default=None)
        lines = [f"{counts.get('waiting', 0)} waiting for dub, {counts.get('missing', 0)} missing their language, "
                 f"{counts.get('review', 0)} need review."]
        if oldest:
            lines.append(f"Oldest wait: {int((now() - oldest) / DAY)} days.")
        lines += [f"• {r['title']} {r['label']}: {r['status']}" for r in rows[:15]]
        notify.send("digest", "Monthly summary", "\n".join(lines))

    # ------------------------------------------------------------- stripping
    def job_strip(self, app, slot_id, manual=False):
        s = db.q1("SELECT * FROM slots WHERE app=? AND slot_id=?", (app, slot_id))
        if not s or s["status"] != "ok" or not s["path"]:
            return
        if not manual and s["strip_state"] and not (s["strip_state"] == "dry_run" and not settings.get("dry_run")):
            return
        item = db.q1("SELECT * FROM items WHERE app=? AND item_id=?", (app, s["item_id"])) or {"app": app}
        flags = filters.item_flags(item)
        name = f"{item.get('title', '')} {s['label'] if app == 'sonarr' else ''}".strip()
        local = settings.map_path(s["path"])

        def state(v, detail=None):
            db.x("UPDATE slots SET strip_state=?, strip_file_id=? WHERE app=? AND slot_id=?", (v, s["file_id"], app, slot_id))
            if detail:
                db.log("stripped" if v == "done" else "info", detail[0], detail[1], app, s["item_id"], slot_id)

        try:
            if settings.get("dry_run"):  # a preview only reads the file, so read-only media is fine
                if not local or not os.path.isfile(local):
                    raise strip.StripError("file isn't reachable inside the container (check the media mount)")
            else:
                strip.check_writable(local)
            p = strip.plan(local, flags["primary"], flags["keep"], flags["whisper"])
        except (strip.StripError, OSError) as e:
            state("skipped", (f"{name}: didn't strip tracks", str(e)) if manual or s["strip_state"] != "skipped" else None)
            return
        if not p["changes"]:
            state("done", (f"{name}: tracks already clean", f"Only {flags['keep_name']} found.") if manual else None)
            return
        what = strip.describe(p)
        if settings.get("dry_run"):
            state("dry_run", (f"Dry run: would strip {name}", what + (". " + "; ".join(p["notes"]) if p["notes"] else "")))
            return
        tmp = None
        try:
            # Subarr may want to rewrite this video too (removing a bad embedded subtitle): take turns
            with peer.file_lock(app, s["file_id"] or slot_id):
                tmp = strip.remux(local, p)
                new_size = strip.verify(tmp, p)
                dest = strip.swap(local, tmp)
        except peer.Busy as e:
            state("skipped", (f"{name}: strip postponed", f"{e}. Click Strip tracks to try again."))
            return
        except (strip.StripError, OSError) as e:
            if tmp:
                strip._rm(tmp)
            state("failed", (f"{name}: strip failed, original untouched", str(e)))
            return
        saved = max(0, p["size"] - new_size)
        db.x("INSERT INTO strips (ts, app, item_id, slot_id, path, recycle_path, removed, saved_bytes, status) "
             "VALUES (?,?,?,?,?,?,?,?, 'done')",
             (now(), app, s["item_id"], slot_id, local, dest, json.dumps([r for _, r in p["drop"]]), saved))
        tracks = []
        for st in p["keep"]:
            if st["type"] == "audio":
                code = p["tags"].get(st["index"]) or st["lang"]
                tracks.append({"label": languages.short(code), "kind": "want" if code == flags["primary"] else
                               ("unknown" if not code else "other")})
        db.x("UPDATE slots SET tracks=? WHERE app=? AND slot_id=?", (json.dumps(tracks), app, slot_id))
        state("done", (f"Stripped {name}", f"{what[0].upper() + what[1:]}. Saved {saved / 1e9:.2f} GB. "
                                           f"Original kept {int(settings.get('recycle_days') or 7)} days."))
        notify.send("stripped", f"Stripped {name}", what)
        try:
            arr.client(app).rescan(s["item_id"])
        except arr.ArrError as e:
            log.warning("rescan failed: %s", e)
        plex.refresh(s["path"])
        self._refresh_item(app, s["item_id"])

    def job_peer_strip(self, app, file_id):
        """Subarr asked for subtitle tracks to go. Do it in ONE remux together with Dubbarr's own plan for the file
        (its audio/subtitle drops and default-track fix), or a subtitle-only remux if Dubbarr wouldn't otherwise
        touch it. Same safety as stripping: -c copy, verified, original recycled and restorable."""
        req = db.q1("SELECT * FROM peer_strip WHERE app=? AND file_id=?", (app, file_id))
        if not req:
            return
        local = settings.map_path(req["path"])
        slot = db.q1("SELECT * FROM slots WHERE app=? AND file_id=?", (app, file_id))
        item_id = req["item_id"] or (slot["item_id"] if slot else None)
        item = db.q1("SELECT * FROM items WHERE app=? AND item_id=?", (app, item_id)) if item_id else None
        name = (f"{item['title']} {slot['label'] if slot and app == 'sonarr' else ''}".strip() if item
                else os.path.basename(local))
        sid = slot["slot_id"] if slot else None

        def done_with(level=None, title=None, msg=None):
            db.x("DELETE FROM peer_strip WHERE app=? AND file_id=? AND ts=?", (app, file_id, req["ts"]))
            if title:
                db.log(level, title, msg, app, item_id, sid)

        if settings.get("dry_run"):
            return done_with("info", f"{name}: didn't remove subtitles for Subarr", "Dubbarr is in dry run.")
        try:
            strip.check_writable(local)
        except (strip.StripError, OSError) as e:
            return done_with("warn", f"{name}: didn't remove subtitles for Subarr", str(e))
        self.step(f"Removing subtitles for Subarr: {name}")
        tmp = None
        try:
            with peer.file_lock(app, file_id):
                streams, _, _ = strip.probe_all(local)
                requested, stale = strip.match_requested(streams, db.jload(req["tracks"], []))
                for t in stale:
                    db.log("info", f"{name}: skipped a subtitle Subarr asked to remove",
                           f"Track {t.get('n')} ({t.get('lang') or 'untagged'} {t.get('codec') or ''} "
                           f"“{t.get('title') or ''}”) isn't in the file any more as described; the file changed.",
                           app, item_id, sid)
                if not requested:
                    return done_with()
                flags = filters.item_flags(item) if item else None
                p = None
                if flags and flags["strip"] and slot and slot["status"] == "ok":
                    try:  # Dubbarr's own plan for the file, with Subarr's tracks merged in
                        p = strip.plan(local, flags["primary"], flags["keep"], flags["whisper"], requested=requested)
                    except strip.StripError:
                        p = None
                if p is None:  # Dubbarr wouldn't touch this file itself: just Subarr's subtitles
                    p = strip.plan_subs_only(local, requested)
                tmp = strip.remux(local, p)
                new_size = strip.verify(tmp, p, tolerance=1.5)
                dest = strip.swap(local, tmp)
        except peer.Busy as e:
            db.log("info", f"{name}: removing subtitles for Subarr postponed", f"{e}; tried again later.",
                   app, item_id, sid)
            return  # the request stays; the scheduler queues it again
        except (strip.StripError, OSError) as e:
            if tmp:
                strip._rm(tmp)
            return done_with("error", f"{name}: couldn't remove subtitles for Subarr, original untouched", str(e))
        theirs = [why for st, why in p["drop"] if st["index"] in requested]
        mine = [why for st, why in p["drop"] if st["index"] not in requested]
        extra = []
        if mine:
            extra.append("also removed " + ", ".join(mine))
        if p["tags"] or p["default_audio"] is not None:
            extra.append("fixed audio tags/default track")
        saved = max(0, p["size"] - new_size)
        db.x("INSERT INTO strips (ts, app, item_id, slot_id, path, recycle_path, removed, saved_bytes, status, file_id) "
             "VALUES (?,?,?,?,?,?,?,?, 'done', ?)",
             (now(), app, item_id, sid, local, dest, json.dumps([r for _, r in p["drop"]]), saved, file_id))
        if slot and (mine or p["tags"]):
            db.x("UPDATE slots SET strip_state='done', strip_file_id=? WHERE app=? AND slot_id=?", (file_id, app, sid))
        done_with("stripped", f"Removed subtitles for Subarr: {', '.join(theirs)}",
                  f"{name}." + (" " + "; ".join(extra).capitalize() + "." if extra else "") +
                  f" One remux, nothing re-encoded. Original kept {int(settings.get('recycle_days') or 7)} days.")
        try:
            if item_id:
                arr.client(app).rescan(item_id)
        except arr.ArrError as e:
            log.warning("rescan failed: %s", e)
        plex.refresh(req["path"])
        if item_id:
            self._refresh_item(app, item_id)

    def job_restore(self, strip_id):
        r = db.q1("SELECT * FROM strips WHERE id=?", (strip_id,))
        if not r or r["status"] != "done":
            return
        try:
            strip.restore(r["path"], r["recycle_path"])
        except (strip.StripError, OSError) as e:
            db.log("error", "Restore failed", str(e), r["app"], r["item_id"], r["slot_id"])
            return
        db.x("UPDATE strips SET status='restored' WHERE id=?", (strip_id,))
        db.x("UPDATE slots SET strip_state='restored' WHERE app=? AND slot_id=?", (r["app"], r["slot_id"]))
        db.log("info", "Original restored", os.path.basename(r["path"]), r["app"], r["item_id"], r["slot_id"])
        try:
            arr.client(r["app"]).rescan(r["item_id"])
        except arr.ArrError:
            pass
        self.enqueue("scan_item", r["app"], r["item_id"], True)

    def job_recycle_cleanup(self):
        keep = int(settings.get("replace_keep_days") or 14)
        for r in db.q("SELECT * FROM replaced WHERE status='kept' AND ts<?", (now() - keep * DAY,)):
            try:
                if os.path.isfile(r["recycle_path"]):
                    os.remove(r["recycle_path"])
                db.x("UPDATE replaced SET status='expired' WHERE id=?", (r["id"],))
            except OSError as e:
                log.warning("couldn't delete old original %s: %s", r["recycle_path"], e)
        days = int(settings.get("recycle_days") or 7)
        rows = db.q("SELECT * FROM strips WHERE status='done' AND ts<?", (now() - days * DAY,))
        strip.cleanup_recycle([r["recycle_path"] for r in rows], days)
        for r in rows:
            if not os.path.exists(r["recycle_path"]):
                db.x("UPDATE strips SET status='expired' WHERE id=?", (r["id"],))

    # ------------------------------------------------------------- user actions
    def reset(self, app, slot_id):
        s = db.q1("SELECT * FROM slots WHERE app=? AND slot_id=?", (app, slot_id))
        if s:
            db.x("UPDATE slots SET attempts=0, status='unscanned', waiting_since=NULL, next_check=NULL WHERE app=? AND slot_id=?",
                 (app, slot_id))
            db.x("DELETE FROM local_blocklist WHERE app=? AND slot_id=?", (app, slot_id))
            self.enqueue("scan_item", app, s["item_id"], True)

    def stop_waiting(self, app, slot_id):
        s = db.q1("SELECT * FROM slots WHERE app=? AND slot_id=?", (app, slot_id))
        if s and s["status"] in ("waiting", "missing", "review"):
            self._set(s, status="gave_up", next_check=None, detail="You stopped this one")

    def accept(self, app, slot_id):
        s = db.q1("SELECT * FROM slots WHERE app=? AND slot_id=?", (app, slot_id))
        if s:
            self._set(s, status="ok", next_check=None, detail="Marked OK by you")


engine = Engine()
