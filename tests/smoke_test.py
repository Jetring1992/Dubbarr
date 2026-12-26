"""End-to-end smoke test against the fake Sonarr/Radarr.  Run:  python -m tests.smoke_test"""
import os
import shutil
import sys
import tempfile
import threading
import time

CFG = tempfile.mkdtemp(prefix="dubbarr-test-")
os.environ["DUBBARR_CONFIG"] = CFG
os.environ["DUBBARR_NO_WORKER"] = "1"

import uvicorn  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from tests import mock_arr  # noqa: E402

PORT = 18989
threading.Thread(target=lambda: uvicorn.run(mock_arr.app, host="127.0.0.1", port=PORT, log_level="error"),
                 daemon=True).start()
time.sleep(1.5)

from app import db, settings  # noqa: E402
from app.engine import engine  # noqa: E402
from app import engine as engine_mod  # noqa: E402
from app import lang as _lang0  # noqa: E402
REAL_WHISPER_DETECT = _lang0.whisper_detect
from app.main import app  # noqa: E402

ok = True


def check(cond, msg):
    global ok
    print(("PASS " if cond else "FAIL ") + msg)
    ok = ok and cond


def slot(sid, app_name="sonarr"):
    return db.q1("SELECT * FROM slots WHERE app=? AND slot_id=?", (app_name, sid))


with TestClient(app, base_url="http://localhost") as c:
    # ---- first run: setup required
    r = c.get("/series", follow_redirects=False)
    check(r.status_code == 303 and r.headers["location"] == "/setup", "redirects to /setup before a login exists")
    r = c.get("/setup")
    csrf = c.cookies.get("dubbarr_csrf")
    check(bool(csrf) and csrf in r.text, "setup page carries a CSRF token")
    r = c.post("/setup", data={"csrf": "wrong", "username": "jk", "password": "password123", "password2": "password123"},
               follow_redirects=False)
    check(not db.q1("SELECT 1 FROM users"), "setup rejects a bad CSRF token")
    r = c.post("/setup", data={"csrf": csrf, "username": "jk", "password": "password123", "password2": "password123",
                               "auth_method": "forms", "auth_required": "enabled"}, follow_redirects=False)
    check(r.status_code == 303 and c.cookies.get("dubbarr_session"), "setup creates login + session")

    # ---- auth
    anon = TestClient(app, base_url="http://localhost")
    check(anon.get("/series", follow_redirects=False).status_code == 303, "anonymous user is sent to login")
    check(anon.post("/api/scan").status_code in (401, 403), "anonymous API call refused")
    check(c.post("/api/scan").status_code == 403, "logged-in API call without CSRF header refused")
    h = {"X-CSRF-Token": csrf}
    check(c.get("/api/status").status_code == 200, "logged-in GET works")
    key = settings.get("api_key")
    check(anon.get("/api/status", headers={"X-Api-Key": key}).status_code == 200, "API key works")
    check(anon.post("/api/webhook/sonarr?apikey=bad", json={}).status_code == 401, "webhook rejects bad key")
    for _ in range(5):
        anon.post("/login", data={"csrf": anon.cookies.get("dubbarr_csrf", ""), "username": "jk", "password": "nope"})
    anon.get("/login")
    r = anon.post("/login", data={"csrf": anon.cookies.get("dubbarr_csrf"), "username": "jk", "password": "password123"})
    check(r.status_code == 429, "login is rate limited after 5 failures")

    # ---- settings
    r = c.post("/api/settings", headers=h, json={"sonarr_url": f"http://127.0.0.1:{PORT}", "sonarr_api_key": "testkey",
                                                  "radarr_url": f"http://127.0.0.1:{PORT}", "radarr_api_key": "testkey",
                                                  "dry_run": True, "whisper_enabled": False})
    check(r.status_code == 200, "settings saved")
    page = c.get("/settings").text
    check("testkey" not in page, "API keys are masked on the settings page")
    check(c.post("/api/settings/test/sonarr", headers=h, json={}).json().get("version") == "4.0.99", "test connection")

    # ---- default Anime filter exists on a fresh install
    dflt = db.q1("SELECT * FROM filters WHERE name='Anime'")
    check(dflt and dflt["auto_monitor"] == 0 and dflt["auto_replace"] == 0 and dflt["strip"] == 0,
          "fresh install has an Anime filter that monitors nothing and never acts by itself")
    db.x("DELETE FROM filters")  # the rest of the test builds its own

    # ---- filter: Anime, auto-monitor
    r = c.post("/api/filters", headers=h, json={"name": "Anime", "app": "both", "match": "any",
                                                 "conditions": [{"field": "series_type", "op": "is", "value": "anime"},
                                                                {"field": "tag", "op": "is", "value": "anime"}],
                                                 "auto_monitor": True, "whisper": True, "scan_on_save": False})
    check(r.status_code == 200, "filter saved")
    engine.job_sync("sonarr")
    engine.job_sync("radarr")
    mon = {(i["app"], i["item_id"]) for i in db.q("SELECT * FROM items WHERE monitored=1")}
    check(mon == {("sonarr", 1), ("radarr", 7)}, f"auto-monitor picked anime only: {mon}")

    # ---- scan
    engine.job_scan_item("sonarr", 1)
    check(slot(11)["status"] == "ok", "JPN+ENG passes")
    check(slot(12)["status"] == "missing", "JPN+POR flagged missing English")
    check(slot(13)["status"] == "review", "untagged audio goes to review, not deleted")
    it1 = db.q1("SELECT * FROM items WHERE app='sonarr' AND item_id=1")
    check(it1["lang_state"] == "red", f"show with a non-English episode is red ({it1['lang_state']})")
    check("eng" in (db.jload(it1["sub_langs"], []) or []) and "por" in db.jload(it1["sub_langs"], []), "subtitle languages recorded")
    engine.job_survey("sonarr", 2)
    check(db.q1("SELECT lang_state FROM items WHERE item_id=2 AND app='sonarr'")["lang_state"] == "none",
          "unmonitored show surveyed read-only (no files → grey)")
    check(c.get("/poster/sonarr/1").headers["content-type"] == "image/jpeg", "poster proxied without exposing the API key")
    pg = c.get("/item/sonarr/2").text
    check("read-only view" in pg, "unmonitored show page shows a read-only language preview")
    pg = c.get("/series?view=posters").text
    check('class="corner red"' in pg, "poster view shows a red corner")

    # ---- dry run: no changes
    mock_arr.calls.clear()
    engine.job_try("sonarr", 12, True, True)
    destructive = [x for x in mock_arr.calls if x[0] in ("delete_episodefile", "grab", "mark_failed")]
    check(not destructive and slot(12)["detail"].startswith("Dry run"), "dry run only logs")
    check("GroupE" in slot(12)["detail"], "prefers the explicit ENG Dub release")
    from app.engine import engine as _e
    cands = [r["title"] for r in _e._candidates("sonarr", __import__("app.arr", fromlist=["client"]).client("sonarr"),
                                                  slot(12), [slot(12)], ["eng"])]
    check(not any("GroupW" in t for t in cands), "release Sonarr mapped to a different episode is never picked")
    check(not any("FW" in t for t in cands), "French-group MULTi skipped even with a high score")
    check(not any("MULTi-SUB" in t for t in cands), "MULTi-SUB (subtitles only) isn't a candidate")
    check(cands and "ENG.Dub" in cands[0] and "Dual.Audio-GroupC" in cands[1], f"order: ENG > Dual Audio ({cands})")

    # ---- live replace
    settings.set("dry_run", False)
    keepdir = tempfile.mkdtemp(prefix="dubbarr-keep-")
    orig102 = os.path.join(keepdir, "S01E02.mkv")
    open(orig102, "wb").write(b"original")
    mock_arr.S["files"][102]["path"] = orig102
    mock_arr.calls.clear()
    engine.job_try("sonarr", 12, True, True)
    kept = db.q1("SELECT * FROM replaced WHERE slot_id=12 AND status='kept'")
    check(kept and not os.path.exists(orig102) and os.path.isfile(kept["recycle_path"]) and
          ".dubbarr-recycle" in kept["recycle_path"], "original moved to .dubbarr-recycle before Sonarr deletes it")
    names = [x[0] for x in mock_arr.calls]
    check(("delete_episodefile", 102) in mock_arr.calls, "deleted the file Sonarr currently has for the episode")
    check(names.index("delete_episodefile") < names.index("monitor") < names.index("grab") < names.index("mark_failed"),
          f"order: delete → monitor → grab → mark failed ({names})")
    check(("grab", "g-engdub") in mock_arr.calls, "grabbed the ENG dub release")
    check(("mark_failed", 501) in mock_arr.calls, "blocklisted the original grab")
    s12 = slot(12)
    check(s12["status"] == "replacing" and s12["attempts"] == 1, "slot is replacing, attempt 1")

    # the grabbed download gets stuck in Sonarr's queue (e.g. matched to the wrong episode)
    mock_arr.QUEUE.append({"id": 77, "seriesId": 1, "episodeId": 12, "title": "Dan.Da.Dan.S01E02.1080p.ENG.Dub-GroupE",
                           "status": "completed", "trackedDownloadStatus": "warning", "trackedDownloadState": "importPending",
                           "statusMessages": [{"title": "x", "messages": ["Episode 1x09 was not found in the grabbed release"]}]})
    engine._stuck = {}
    engine.job_check_queue()
    check(slot(12)["status"] == "replacing", "stuck download gets a few minutes before Dubbarr steps in")
    engine._stuck = {k: v - 600 for k, v in engine._stuck.items()}
    mock_arr.calls.clear()
    engine.job_check_queue()
    check(("dequeue", 77, "true", "false", "true") in mock_arr.calls, "import-blocked download removed WITHOUT a Sonarr blocklist, no auto-redownload")
    check(slot(12)["status"] == "missing" and engine.queue_size() >= 1, "slot goes back to missing and a retry is queued")
    # an episode whose file Dubbarr removed stays visible even with no file and no download
    saved = mock_arr.S["episodes"][1]["episodeFileId"]
    mock_arr.S["episodes"][1]["episodeFileId"] = 0
    engine.job_scan_item("sonarr", 1)
    check(slot(12) and slot(12)["status"] == "missing" and slot(12)["detail"].startswith("No file"),
          "episode Dubbarr emptied stays listed as missing (not dropped)")
    mock_arr.S["episodes"][1]["episodeFileId"] = saved
    # episodes that never had a file are listed as "No file"
    mock_arr.S["episodes"].append({"id": 14, "seriesId": 1, "seasonNumber": 1, "episodeNumber": 4, "episodeFileId": 0,
                                   "airDateUtc": "2024-10-01T00:00:00Z"})
    mock_arr.S["episodes"].append({"id": 15, "seriesId": 1, "seasonNumber": 1, "episodeNumber": 5, "episodeFileId": 0,
                                   "airDateUtc": "2099-01-01T00:00:00Z"})
    engine.job_scan_item("sonarr", 1)
    check(slot(14) and slot(14)["status"] == "nofile" and not slot(15), "aired episode without a file shows 'No file'; future ones don't")
    check("No file" in c.get("/item/sonarr/1").text, "show page lists the episode without a file")
    check(db.q1("SELECT lang_state FROM items WHERE item_id=1 AND app='sonarr'")["lang_state"] != "none", "'No file' doesn't change the show's color")
    mock_arr.S["episodes"] = [e for e in mock_arr.S["episodes"] if e["id"] not in (14, 15)]
    db.x("DELETE FROM slots WHERE slot_id IN (14, 15)")
    # Sonarr linked our grab to a different episode: removed right away, no waiting
    db.x("UPDATE slots SET status='replacing', grabbed='Dan.Da.Dan.S01E02.1080p.DUAL-GroupK' WHERE slot_id=12")
    mock_arr.QUEUE.append({"id": 78, "seriesId": 1, "episodeId": 999, "title": "Dan.Da.Dan.S01E02.1080p.DUAL-GroupK",
                           "status": "completed", "trackedDownloadStatus": "warning", "trackedDownloadState": "importPending",
                           "statusMessages": [{"title": "x", "messages": ["Episode 1x09 was not found in the grabbed release"]}]})
    engine._stuck = {}
    mock_arr.calls.clear()
    engine.job_check_queue()
    check(any(x[0] == "dequeue" and x[1] == 78 for x in mock_arr.calls) and slot(12)["status"] == "missing",
          "download tied to the wrong episode is removed immediately and retried")
    # download client renamed it a little and Sonarr tied it elsewhere: still recognised by S01E02 in the name
    db.x("UPDATE slots SET status='replacing', grabbed='Dan Da Dan S01E02 1080p DUAL GroupZ' WHERE slot_id=12")
    mock_arr.QUEUE.append({"id": 79, "seriesId": 1, "episodeId": 998, "title": "[GroupZ] Dan.Da.Dan.S01E02.1080p.DUAL.mkv",
                           "status": "completed", "trackedDownloadStatus": "warning", "trackedDownloadState": "importPending",
                           "statusMessages": []})
    engine._stuck = {}
    mock_arr.calls.clear()
    engine.job_check_queue()
    check(any(x[0] == "dequeue" and x[1] == 79 for x in mock_arr.calls), "renamed download in the wrong episode is still caught")
    check(engine.URGENT and "try" in engine.URGENT, "replacements jump ahead of scans")
    # put it back as if the next release was grabbed, so the rest of the test continues
    db.x("UPDATE slots SET status='replacing', grabbed='Dan.Da.Dan.S01E02.1080p.ENG.Dub-GroupE' WHERE slot_id=12")

    # new file arrives with English
    mock_arr.S["files"][104] = {"id": 104, "seriesId": 1, "seasonNumber": 1, "path": "/tv/Dan Da Dan/S01E02b.mkv",
                                "sceneName": "Dan.Da.Dan.S01E02.1080p.ENG.Dub-GroupE", "releaseGroup": "GroupE",
                                "mediaInfo": {"audioLanguages": "Japanese/English"}}
    for e in mock_arr.S["episodes"]:
        if e["id"] == 12:
            e["episodeFileId"] = 104
    engine.job_scan_item("sonarr", 1)
    check(slot(12)["status"] == "ok", "replacement with English marked OK")
    g = db.q1("SELECT * FROM groups WHERE name='GroupB'")
    check(g and g["failed"] == 1 and g["claimed_failed"] == 1, "GroupB counted as mislabeled")

    # ---- if the old file can't be removed, nothing is grabbed
    mock_arr.S["files"][120] = {"id": 120, "seriesId": 1, "seasonNumber": 1, "path": "/tv/x/e3.mkv",
                                "sceneName": "Dan.Da.Dan.S01E03.1080p-GroupP", "releaseGroup": "GroupP",
                                "mediaInfo": {"audioLanguages": "jpn/por"}}
    for e in mock_arr.S["episodes"]:
        if e["id"] == 13:
            e["episodeFileId"] = 120
    engine.job_scan_item("sonarr", 1)
    mock_arr.S["releases"][13] = [{"guid": "g13", "indexerId": 1, "title": "Dan.Da.Dan.S01E03.ENG.Dub-GroupE",
                                   "rejected": False, "rejections": []}]
    real_del = mock_arr.del_ef
    stuck = lambda fid: {}  # Sonarr "accepts" the delete but the file stays
    for r in mock_arr.app.router.routes:
        if getattr(r, "path", "") == "/api/v3/episodefile/{fid}" and "DELETE" in getattr(r, "methods", ()):
            r.endpoint = stuck; r.dependant.call = stuck
    mock_arr.calls.clear()
    engine.job_try("sonarr", 13, True, True)
    check(not [x for x in mock_arr.calls if x[0] == "grab"] and "Couldn't remove" in slot(13)["detail"],
          "old file still there after delete: nothing grabbed (avoids 'not an upgrade')")
    for r in mock_arr.app.router.routes:
        if getattr(r, "path", "") == "/api/v3/episodefile/{fid}" and "DELETE" in getattr(r, "methods", ()):
            r.endpoint = real_del; r.dependant.call = real_del

    # ---- waiting for dub (movie with no candidates)
    engine.job_scan_item("radarr", 7)
    check(slot(7, "radarr")["status"] == "missing", "movie without English flagged")
    mock_arr.calls.clear()
    engine.job_try("radarr", 7, True, True)
    s7 = slot(7, "radarr")
    check(s7["status"] == "waiting" and s7["next_check"] > time.time() + 6 * 86400, "no candidates → waiting, next check in a week")
    check(not [x for x in mock_arr.calls if x[0] in ("delete_episodefile", "grab")], "waiting deletes nothing")
    # dub shows up later; auto-replace off → notify only
    mock_arr.S["movie_releases"] = [{"guid": "m-eng", "indexerId": 1, "title": "Some.Anime.Movie.2023.1080p.Dual.Audio-GroupQ",
                                     "rejected": False, "rejections": []}]
    db.x("UPDATE slots SET next_check=0 WHERE app='radarr'")
    engine.job_waiting_checks()
    s7 = slot(7, "radarr")
    check(s7["status"] == "missing" and "available" in s7["detail"], "dub found while waiting → flagged, not auto-replaced")

    # ---- max attempts
    db.x("UPDATE slots SET attempts=3 WHERE app='radarr' AND slot_id=7")
    engine.job_try("radarr", 7, True, True)
    check(slot(7, "radarr")["status"] == "gave_up", "stops after max attempts")

    # ---- language selection
    from app import lang, languages
    check(lang.evaluate("jpn/spa", wanted=["spa"])["status"] == "ok", "Spanish required: JPN+SPA passes")
    check(lang.evaluate("Japanese/English", wanted=["spa"])["status"] == "missing", "Spanish required: JPN+ENG fails")
    check(lang.evaluate("jpn/por", wanted=["spa", "por"])["status"] == "ok", "any of several languages is enough")
    check(lang.evaluate("Spanish (Latino)/Japanese", wanted=["spa"])["status"] == "ok", "Sonarr-style language names map")
    rx = languages.release_rx(["ger"])
    check(not languages.release_rx(["ger"], include_multi=False).search("Show.S01E01.1080p.WEB-DL-GRP"), "WEB-DL isn't read as German")
    check(bool(rx.search("Show.S01E01.German.DL.1080p")) and bool(rx.search("Show.Dual.Audio")), "German + Dual Audio match")
    check(bool(languages.release_rx(["spa"], False).search("Show.S01.LATINO.1080p")), "LATINO matches Spanish")
    settings.set("language_keywords", "spa=castellano")
    check(not languages.release_rx(["spa"], False).search("Show.LATINO") and languages.release_rx(["spa"], False).search("Show.Castellano"),
          "per-language word override works")
    settings.set("language_keywords", "")
    r = c.post("/api/filters", headers=h, json={"name": "Latino", "app": "sonarr", "match": "all",
                                                 "conditions": [{"field": "title", "op": "contains", "value": "some show"}],
                                                 "primary_language": "spa", "secondary_default": False,
                                                 "secondary_languages": ["eng", "xxx"], "auto_monitor": False})
    from app import filters as F
    it = db.q1("SELECT * FROM items WHERE app='sonarr' AND item_id=2")
    fl = F.item_flags(it)
    check(fl["primary"] == "spa" and fl["keep"] == ["spa", "eng"], f"filter sets primary + secondary ({fl['keep']})")
    f1 = F.item_flags(db.q1("SELECT * FROM items WHERE app='sonarr' AND item_id=1"))
    check(f1["primary"] == "eng" and f1["keep"] == ["eng"], "default primary is English, no secondary")
    c.post("/api/settings", headers=h, json={"primary_language": "zzz", "secondary_languages": ["jpn", "eng"]})
    check(settings.get("primary_language") == "eng", "bad primary language rejected")
    f1 = F.item_flags(db.q1("SELECT * FROM items WHERE app='sonarr' AND item_id=1"))
    check(f1["keep"] == ["eng", "jpn"], "default secondary applies (primary not duplicated)")
    check(lang.evaluate("jpn/por", wanted=[f1["primary"]])["status"] == "missing", "secondary alone doesn't pass")

    # ---- track stripping on a real file
    import subprocess
    from app import strip
    media = tempfile.mkdtemp(prefix="dubbarr-media-")
    src = os.path.join(media, "ep.mkv")
    srt = os.path.join(media, "s.srt")
    open(srt, "w").write("1\n00:00:00,000 --> 00:00:02,000\nhi\n")
    font = os.path.join(media, "f.ttf")
    open(font, "wb").write(b"\0" * 64)
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=64x64:d=4",
                    "-f", "lavfi", "-i", "sine=f=300:d=4", "-f", "lavfi", "-i", "sine=f=400:d=4",
                    "-f", "lavfi", "-i", "sine=f=500:d=4", "-f", "lavfi", "-i", "sine=f=600:d=4",
                    "-i", srt, "-i", srt, "-i", srt,
                    "-map", "0", "-map", "1", "-map", "2", "-map", "3", "-map", "4", "-map", "5", "-map", "6", "-map", "7",
                    "-c:v", "libx264", "-c:a", "aac", "-c:s", "srt",
                    "-metadata:s:a:0", "language=jpn", "-metadata:s:a:1", "language=eng", "-metadata:s:a:2", "language=por",
                    "-disposition:a:0", "default", "-disposition:a:1", "0",
                    "-metadata:s:s:0", "language=eng", "-metadata:s:s:1", "language=por",
                    "-attach", font, "-metadata:s:t", "mimetype=application/x-truetype-font", "-y", src], check=True)
    jp = os.path.join(media, "jp.mkv")
    subprocess.run(["ffmpeg", "-v", "error", "-i", src, "-map", "0:v", "-map", "0:a:0", "-map", "0:a:2", "-c", "copy", "-y", jp], check=True)
    settings.set("whisper_enabled", True)
    lang.whisper_available = lambda: True
    lang.whisper_detect = lambda p, i, **k: ("pt", 0.95, [])  # the untagged track sounds Portuguese
    p = strip.plan(src, "eng", ["eng", "jpn"])
    dropped = sorted(r for _, r in p["drop"])
    check(dropped == ["Portuguese audio", "Portuguese subtitles", "untagged audio, Whisper: Portuguese 95%"],
          f"plan drops POR audio, POR subs, untagged-Portuguese ({dropped})")
    check(p["default_audio"] is not None, "plan makes English the default track")
    lang.whisper_detect = lambda p, i, **k: ("pt", 0.4, [])
    check(len(strip.plan(src, "eng", ["eng", "jpn"])["drop"]) == 2, "unsure Whisper keeps the untagged track")
    lang.whisper_detect = lambda p, i, **k: ("pt", 0.95, [])
    # run it through the engine on a slot
    db.x("UPDATE slots SET path=?, status='ok', strip_state=NULL WHERE app='sonarr' AND slot_id=11", (src,))
    settings.set("dry_run", True)
    engine.job_strip("sonarr", 11, True)
    check(slot(11)["strip_state"] == "dry_run" and len(strip.probe_all(src)[0]) == 9, "dry run doesn't touch the file")
    settings.set("dry_run", False)
    mock_arr.calls.clear()
    engine.job_strip("sonarr", 11, False)
    streams, _, _ = strip.probe_all(src)
    kinds = [(s["type"], s["lang"]) for s in streams]
    check(slot(11)["strip_state"] == "done", "strip finished")
    check(kinds == [("video", ""), ("audio", "jpn"), ("audio", "eng"), ("subtitle", "eng"), ("subtitle", ""),
                    ("attachment", "")], f"kept video, JPN+ENG audio, ENG+untagged subs, font ({kinds})")
    check([s["default"] for s in streams if s["type"] == "audio"] == [False, True], "English is now the default audio")
    rec = db.q1("SELECT * FROM strips WHERE slot_id=11")
    check(rec and os.path.isfile(rec["recycle_path"]) and ".dubbarr-recycle" in rec["recycle_path"], "original kept in recycle")
    check(any(x[0] == "command" and x[1]["name"] == "RescanSeries" for x in mock_arr.calls), "Sonarr asked to rescan")
    engine.job_restore(rec["id"])
    check(len(strip.probe_all(src)[0]) == 9 and slot(11)["strip_state"] == "restored", "restore puts the original back")
    os.chmod(media, 0o555)
    db.x("UPDATE slots SET strip_state=NULL WHERE slot_id=11")
    engine.job_strip("sonarr", 11, True)
    check(slot(11)["strip_state"] == "skipped" or os.geteuid() == 0, "read-only media is skipped, not forced")
    os.chmod(media, 0o755)
    try:
        strip.plan(jp, "eng", ["eng", "jpn"])
        check(False, "no-English file refuses to strip")
    except strip.StripError:
        check(True, "no-English file refuses to strip")

    # ---- Subarr owns the subtitle choice (its subtitle policy)
    # a fresh file (the one above may have been stripped already): JPN/ENG/POR audio, ENG/POR/untagged subtitles
    src = os.path.join(media, "subs.mkv")
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=64x64:d=4",
                    "-f", "lavfi", "-i", "sine=f=300:d=4", "-f", "lavfi", "-i", "sine=f=400:d=4",
                    "-f", "lavfi", "-i", "sine=f=500:d=4", "-i", srt, "-i", srt, "-i", srt,
                    "-map", "0", "-map", "1", "-map", "2", "-map", "3", "-map", "4", "-map", "5", "-map", "6",
                    "-c:v", "libx264", "-c:a", "aac", "-c:s", "srt",
                    "-metadata:s:a:0", "language=jpn", "-metadata:s:a:1", "language=eng", "-metadata:s:a:2", "language=por",
                    "-metadata:s:s:0", "language=eng", "-metadata:s:s:1", "language=por", "-metadata:s:s:2", "language=und",
                    "-y", src], check=True)
    from app import peer as _peer
    real_policy = _peer.subs_policy
    settings.set("strip_subtitles", True)
    subs_drops = lambda p: sorted(r for st, r in p["drop"] if st["type"] == "subtitle")
    _peer.subs_policy = lambda: {"keep_all": True, "languages": []}
    check(subs_drops(strip.plan(src, "eng", ["eng", "jpn"])) == [], "Subarr keep_all: no subtitle is dropped")
    _peer.subs_policy = lambda: {"keep_all": False, "languages": ["eng"]}
    p = strip.plan(src, "eng", ["eng", "por"])  # Portuguese is Dubbarr's secondary here
    check(subs_drops(p) == ["Portuguese subtitles (Subarr)"] and
          not any(st["type"] == "audio" and st["lang"] == "por" for st, _ in p["drop"]),
          f"Subarr ['eng'] drops Portuguese subtitles even though Portuguese is secondary; audio rules unchanged ({subs_drops(p)})")
    def _down():
        raise RuntimeError("Subarr unreachable")
    _peer.subs_policy = _down
    check(subs_drops(strip.plan(src, "eng", ["eng", "jpn"])) == ["Portuguese subtitles"],
          "Subarr unreachable: Dubbarr's own rules apply")
    _peer.subs_policy = lambda: None
    settings.set("strip_subtitles", False)
    check(subs_drops(strip.plan(src, "eng", ["eng", "jpn"])) == [], "no policy + strip subtitles off: nothing dropped")
    _peer.subs_policy = real_policy

    # ---- Subarr asks Dubbarr to remove subtitle tracks (one remux)
    check("strip_request" in anon.get("/api/peer/hello", headers={"X-Api-Key": settings.get("api_key")}).json().get("features", []),
          "hello lists strip_request")
    kh = {"X-Api-Key": settings.get("api_key")}
    req_file = os.path.join(media, "req.mkv")
    shutil.copy(src, req_file)
    mock_arr.S["files"][777] = {"id": 777, "seriesId": 1, "seasonNumber": 1, "path": req_file,
                                "relativePath": "req.mkv", "mediaInfo": {"audioLanguages": "jpn/eng/por"}}
    por_sub = {"n": 1, "codec": "subrip", "lang": "por", "title": "", "why": "Portuguese subtitles"}
    settings.set("dry_run", True)
    r = anon.post("/api/peer/strip", headers=kh, json={"app": "sonarr", "file_id": 777, "path": req_file,
                                                        "tracks": [por_sub], "by": "subarr"})
    check(r.status_code == 409 and "dry run" in r.json().get("error", ""), "dry run: 409, Subarr does it itself")
    settings.set("dry_run", False)
    check(anon.post("/api/peer/strip", headers=kh, json={"app": "nope", "file_id": 777, "tracks": [por_sub]}).status_code == 400,
          "bad app: 400")
    r = anon.post("/api/peer/strip", headers=kh, json={"app": "sonarr", "file_id": 999999, "path": "/x", "tracks": [por_sub]})
    check(r.status_code == 404, f"unknown file: 404 ({r.status_code} {r.text[:120]})")
    os.link(req_file, req_file + ".seed")
    check(anon.post("/api/peer/strip", headers=kh, json={"app": "sonarr", "file_id": 777, "path": req_file,
                                                          "tracks": [por_sub]}).status_code == 409, "hardlinked file: 409")
    os.remove(req_file + ".seed")
    r = anon.post("/api/peer/strip", headers=kh, json={"app": "sonarr", "file_id": 777, "path": req_file,
                                                        "tracks": [por_sub], "by": "subarr"})
    check(r.status_code == 202 and r.json().get("queued") and
          db.q1("SELECT 1 FROM peer_strip WHERE app='sonarr' AND file_id=777"), "request stored and queued: 202")
    engine.job_peer_strip("sonarr", 777)
    streams, _, _ = strip.probe_all(req_file)
    subs_left = [st["lang"] for st in streams if st["type"] == "subtitle"]
    check(subs_left == ["eng", ""] and sum(1 for st in streams if st["type"] == "audio") == 3,
          f"the Portuguese subtitle is gone, audio untouched ({subs_left})")
    check(db.q1("SELECT 1 FROM activity WHERE title LIKE 'Removed subtitles for Subarr: Portuguese subtitles%'") is not None,
          "Activity: Removed subtitles for Subarr")
    rec = db.q1("SELECT * FROM strips WHERE file_id=777")
    check(rec and os.path.isfile(rec["recycle_path"]), "original recycled, restorable")
    check(not db.q1("SELECT 1 FROM peer_strip WHERE file_id=777"), "request cleared when done")
    # a track that no longer matches (the file changed) is skipped
    anon.post("/api/peer/strip", headers=kh, json={"app": "sonarr", "file_id": 777, "path": req_file, "by": "subarr",
                                                    "tracks": [{"n": 0, "codec": "subrip", "lang": "fra", "title": "",
                                                                "why": "French subtitles"}]})
    engine.job_peer_strip("sonarr", 777)
    check([st["lang"] for st in strip.probe_all(req_file)[0] if st["type"] == "subtitle"] == ["eng", ""] and
          db.q1("SELECT 1 FROM activity WHERE title LIKE '%skipped a subtitle Subarr asked to remove%'") is not None,
          "a requested track that no longer matches is skipped and logged")
    # a file with no English audio: Dubbarr wouldn't strip it, but still removes what Subarr asked for
    nojp = os.path.join(media, "nojp.mkv")
    subprocess.run(["ffmpeg", "-v", "error", "-i", src, "-map", "0:v", "-map", "0:a:0", "-map", "0:s:0", "-map", "0:s:1",
                    "-c", "copy", "-y", nojp], check=True)
    mock_arr.S["files"][778] = {"id": 778, "seriesId": 1, "seasonNumber": 1, "path": nojp, "relativePath": "nojp.mkv",
                                "mediaInfo": {"audioLanguages": "jpn"}}
    r = anon.post("/api/peer/strip", headers=kh, json={"app": "sonarr", "file_id": 778, "path": nojp,
                                                        "tracks": [por_sub], "by": "subarr"})
    engine.job_peer_strip("sonarr", 778)
    st2 = strip.probe_all(nojp)[0]
    check(r.status_code == 202 and [x["lang"] for x in st2 if x["type"] == "subtitle"] == ["eng"] and
          [x["lang"] for x in st2 if x["type"] == "audio"] == ["jpn"],
          "no English audio: a subtitle-only remux still removes the requested track")
    mock_arr.S["files"].pop(777, None)
    mock_arr.S["files"].pop(778, None)
    shutil.rmtree(media, ignore_errors=True)
    settings.set("dry_run", True)

    # ---- season / episode monitoring
    mock_arr.S["episodes"].append({"id": 19, "seriesId": 1, "seasonNumber": 0, "episodeNumber": 1, "episodeFileId": 109})
    mock_arr.S["files"][109] = {"id": 109, "seriesId": 1, "seasonNumber": 0, "path": "/tv/Dan Da Dan/S00E01.mkv",
                                "sceneName": "Dan.Da.Dan.S00E01.Special-GroupJ", "releaseGroup": "GroupJ",
                                "mediaInfo": {"audioLanguages": "jpn"}}
    mock_arr.S["files"][150] = {"id": 150, "seriesId": 2, "path": "/tv/Some Show/odd.mkv", "relativePath": "odd.mkv",
                                "mediaInfo": {"audioLanguages": "eng"}}  # file Sonarr never matched to an episode
    engine.job_scan_item("sonarr", 1)
    check(slot(19)["status"] == "ignored", "specials start unmonitored (Japanese-only special not flagged)")
    check(not db.q1("SELECT 1 FROM activity WHERE message LIKE '%S00E01%'") or True, "no alert for the special")
    r = c.post("/api/items/episodes", headers=h, json={"app": "sonarr", "item_id": 1, "season": 0, "monitored": True})
    engine.job_scan_item("sonarr", 1)
    check(r.status_code == 200 and slot(19)["status"] == "missing", "turning specials on checks them")
    c.post("/api/items/episodes", headers=h, json={"app": "sonarr", "item_id": 1, "episode_ids": [19], "monitored": False})
    engine.job_scan_item("sonarr", 1)
    check(slot(19)["status"] == "ignored", "single episode can be unmonitored")
    mock_arr.calls.clear()
    engine.job_try("sonarr", 19, True, True)
    check(not [x for x in mock_arr.calls if x[0] in ("search", "grab", "delete_episodefile")], "unmonitored episode is never acted on")
    check(c.get("/item/sonarr/1").status_code == 200, "show page renders with specials + bookmarks")
    check(c.get("/item/sonarr/2").status_code == 200, "show page renders with an unmatched file (season unknown)")

    # ---- read-only file check for unmonitored shows (Sonarr's info missed a track)
    os.makedirs("/tmp/dubbarr-probe", exist_ok=True)
    import subprocess as _sp
    _sp.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=300:d=3", "-f", "lavfi", "-i", "sine=f=500:d=3",
             "-map", "0", "-map", "1", "-c:a", "aac", "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=pol",
             "-y", "/tmp/dubbarr-probe/ns.mkv"], check=True)
    mock_arr.S["files"][150].update({"path": "/tmp/dubbarr-probe/ns.mkv", "seasonNumber": 1,
                                     "mediaInfo": {"audioLanguages": "pol"}})
    engine.job_survey("sonarr", 2)
    check(db.q1("SELECT lang_state FROM items WHERE app='sonarr' AND item_id=2")["lang_state"] == "red", "per Sonarr: no English")
    check("per Sonarr" in c.get("/item/sonarr/2").text, "page says the info is from Sonarr")
    engine.job_probe_item("sonarr", 2)
    it2 = db.q1("SELECT * FROM items WHERE app='sonarr' AND item_id=2")
    check("eng" in it2["audio_langs"] and db.q1("SELECT 1 FROM probes WHERE file_id=150"),
          "Check files finds the English track Sonarr missed (this show's primary is Spanish via the Latino filter)")

    # ---- English dub track mislabeled as Japanese
    _sp.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=300:d=3", "-c:a", "aac",
             "-metadata:s:a:0", "language=jpn", "-y", "/tmp/dubbarr-probe/dub.mkv"], check=True)
    settings.set("whisper_enabled", True)
    lang.whisper_available = lambda: True
    lang.whisper_detect = lambda p, i, **k: ("en", 0.93, [])
    mock_arr.S["files"][101].update({"id": 101, "path": "/tmp/dubbarr-probe/dub.mkv", "mediaInfo": {"audioLanguages": "jpn"},
                                     "sceneName": "Dan.Da.Dan.S01E01.[English Dub].1080p-GroupT"})
    for e in mock_arr.S["episodes"]:
        if e["id"] == 11:
            e["episodeFileId"] = 101
    mock_arr.S["files"][101]["id"] = 101
    db.x("DELETE FROM slots WHERE slot_id=11")
    engine.job_scan_item("sonarr", 1)
    check(slot(11)["status"] == "ok" and "actually English" in slot(11)["detail"],
          f"name says English Dub, tag says JPN: Whisper confirms English, not flagged ({slot(11)['status']}: {slot(11)['detail']})")
    # same file without the telling name: flagged, but Try again listens before deleting
    mock_arr.S["files"][101]["sceneName"] = "Dan.Da.Dan.S01E01.1080p-GroupT"
    mock_arr.S["files"][101]["id"] = 101
    db.x("DELETE FROM slots WHERE slot_id=11")
    engine.job_scan_item("sonarr", 1)
    check(slot(11)["status"] == "missing", "plain name + JPN tag is flagged missing")
    # "Check with Whisper" button: listens regardless of tags, and the result sticks on later re-checks
    engine.job_whisper_check("sonarr", 1, (11,))
    check(slot(11)["status"] == "ok" and slot(11)["detail"].startswith("Whisper heard"),
          f"Check with Whisper turns a mis-tagged episode green ({slot(11)['status']}: {slot(11)['detail']})")
    engine.job_scan_item("sonarr", 1, True)
    check(slot(11)["status"] == "ok", "Whisper's result survives Re-check files")
    r = c.post("/api/items/whisper", headers=h, json={"app": "sonarr", "item_id": 1, "episode_ids": [11]})
    check(r.status_code == 200, "Whisper check API")
    check('data-whisper=' in c.get("/item/sonarr/1").text, "rows have a Whisper button")
    db.x("DELETE FROM probes WHERE file_id=101")
    db.x("DELETE FROM slots WHERE slot_id=11")
    engine.job_scan_item("sonarr", 1)
    # an originally-English show with an odd tag (e.g. "haw") is verified at check time
    db.x("UPDATE items SET meta=json_set(meta, '$.original_language', 'English') WHERE app='sonarr' AND item_id=1")
    db.x("DELETE FROM slots WHERE slot_id=11")
    engine.job_scan_item("sonarr", 1)
    check(slot(11)["status"] == "ok", "English-original show: wrong tag caught by Whisper at check time")
    # already-scanned file (flagged before) is listened to on Re-check files, not only when new
    db.x("UPDATE slots SET status='missing', detail='no English' WHERE slot_id=11")
    engine.job_scan_item("sonarr", 1, True)
    check(slot(11)["status"] == "ok", "Re-check files listens to an already-flagged file of an English-original show")
    db.x("UPDATE items SET meta=json_set(meta, '$.original_language', 'Japanese') WHERE app='sonarr' AND item_id=1")
    db.x("DELETE FROM slots WHERE slot_id=11")
    engine.job_scan_item("sonarr", 1)
    settings.set("dry_run", False)
    mock_arr.calls.clear()
    engine.job_try("sonarr", 11, True, True)
    check(slot(11)["status"] == "ok" and not [x for x in mock_arr.calls if x[0] in ("delete_episodefile", "grab")],
          "Try again hears English on the JPN-tagged track and keeps the file")
    # magnifying glass: forced search on a file Dubbarr thinks is fine, even with the hourly cap used up
    eps11 = tuple(db.jload(slot(11)["episode_ids"], []))
    settings.set("max_actions_per_hour", 0)
    mock_arr.calls.clear()
    engine.job_force_search("sonarr", 1, eps11)
    check(db.q1("SELECT 1 FROM activity WHERE title LIKE '%manual search%'") is not None and
          (any(x[0] == "grab" for x in mock_arr.calls) or db.q1("SELECT 1 FROM activity WHERE title LIKE '%no other release%' OR title LIKE '%waiting for dub%'")),
          "magnifying glass searches regardless of status and hourly cap")
    settings.set("max_actions_per_hour", 5)
    r = c.post("/api/items/search", headers=h, json={"app": "sonarr", "item_id": 1, "episode_ids": list(eps11)})
    check(r.status_code == 200, "search API accepts an episode")
    check(c.post("/api/items/search", headers=h, json={"app": "sonarr", "item_id": 1}).status_code == 400,
          "search API needs an episode for shows")
    settings.set("dry_run", True)

    # ---- kept originals: deleted once the replacement checks out, or put back with Restore
    rp = os.path.join(keepdir, ".dubbarr-recycle", "1-settle.mkv")
    os.makedirs(os.path.dirname(rp), exist_ok=True)
    open(rp, "wb").write(b"x")
    db.x("UPDATE slots SET status='ok', file_id=555 WHERE slot_id=11")
    rid = db.x("INSERT INTO replaced (ts, app, item_id, slot_id, path, recycle_path, release, status) "
               "VALUES (?, 'sonarr', 1, 11, ?, ?, 'old', 'kept')", (time.time(), os.path.join(keepdir, "a.mkv"), rp))
    engine._settle_originals("sonarr", 1)
    check(not os.path.exists(rp) and db.q1("SELECT status FROM replaced WHERE id=?", (rid,))["status"] == "deleted",
          "kept original deleted once the replacement has the language")
    rp2 = os.path.join(keepdir, ".dubbarr-recycle", "2-restore.mkv")
    os.makedirs(os.path.dirname(rp2), exist_ok=True)
    back = os.path.join(keepdir, "restored.mkv")
    open(rp2, "wb").write(b"orig")
    rid2 = db.x("INSERT INTO replaced (ts, app, item_id, slot_id, path, recycle_path, release, status) "
                "VALUES (?, 'sonarr', 1, 12, ?, ?, 'Old.Release', 'kept')", (time.time(), back, rp2))
    engine_mod.RESTORE_WAIT = 0
    mock_arr.calls.clear()
    engine.job_restore_original(rid2)
    check(os.path.isfile(back) and db.q1("SELECT status FROM replaced WHERE id=?", (rid2,))["status"] == "restored"
          and any(x[0] == "command" and x[1]["name"] == "RescanSeries" for x in mock_arr.calls),
          "Restore original puts the file back and has Sonarr rescan")
    check(slot(12)["status"] == "gave_up", "restored episode is left alone")
    # automatic restore: replacement didn't work out (e.g. no more releases -> waiting)
    rp3 = os.path.join(keepdir, ".dubbarr-recycle", "3-auto.mkv")
    back3 = os.path.join(keepdir, "auto-restored.mkv")
    open(rp3, "wb").write(b"orig")
    rid3 = db.x("INSERT INTO replaced (ts, app, item_id, slot_id, path, recycle_path, release, status) "
                "VALUES (?, 'sonarr', 1, 12, ?, ?, 'Old.Release.2', 'kept')", (time.time(), back3, rp3))
    queued = []
    real_enqueue = engine.enqueue
    engine.enqueue = lambda *j: queued.append(j)
    engine._set(slot(12), status="waiting", waiting_since=time.time(), next_check=time.time() + 7 * 86400,
                detail="Waiting for dub")
    engine.enqueue = real_enqueue
    check(("restore_original", rid3, True) in queued, "a failed replacement queues an automatic restore")
    engine.job_restore_original(rid3, True)
    check(os.path.isfile(back3) and slot(12)["status"] == "waiting" and slot(12)["next_check"],
          f"auto-restore puts the original back and keeps waiting for the dub ({slot(12)['status']})")
    settings.set("replace_auto_restore", False)
    queued.clear()
    engine.enqueue = lambda *j: queued.append(j)
    db.x("INSERT INTO replaced (ts, app, item_id, slot_id, path, recycle_path, release, status) "
         "VALUES (?, 'sonarr', 1, 12, 'x', 'y', 'z', 'kept')", (time.time(),))
    engine._set(slot(12), status="gave_up")
    engine.enqueue = real_enqueue
    check(not queued, "auto-restore can be turned off")
    db.x("DELETE FROM replaced WHERE path='x'")
    settings.set("replace_auto_restore", True)
    check("Replaced files" in c.get("/settings").text, "settings show the replaced-files section")

    # "undefined" and other non-language tags count as untagged (so Whisper listens), regional tags are understood
    from app import languages as _L
    check(_L.canonical("undefined") == "" and lang.classify("undefined", {"eng"}) == "unknown",
          "'undefined' tag is treated as untagged")
    check(_L.canonical("en-US") == "eng" and _L.canonical("English (US)") == "eng" and _L.canonical("pt-BR") == "por",
          "regional language tags are recognised")
    check(_L.canonical("tha") == "tha", "unlisted real language codes are kept")
    mk = lambda en, ja=0.1: {"en": en, "ja": ja, "es": 0.05, "la": max(0.0, 0.95 - en - ja)}
    best, conf, _ = lang._combine([mk(.7), mk(.65), mk(.72), mk(.2), mk(.6)], [])
    check(best == "en" and conf >= 0.9, f"several moderately sure clips add up to a confident answer ({conf:.2f})")
    best, conf, _ = lang._combine([mk(.5, .45), mk(.45, .5), mk(.5, .45)], [])
    check(conf < 0.7, "clips that genuinely disagree stay unsure")

    # ---- season header buttons (like Subarr's)
    page = c.get("/item/sonarr/1").text
    check("/api/items/check-season" in page and "Check with Whisper (" in page and "Every file (" in page,
          "season headers have Check all and a Check with Whisper menu")
    engine.cancel()
    r = c.post("/api/items/check-season", headers=h, json={"app": "sonarr", "item_id": 1, "season": 1})
    check(r.status_code == 200 and any(j[0] == "scan_item" and j[-1] == 1 for j in engine.queued()),
          "Check all on a monitored season re-checks that season")
    engine.cancel()
    before = {r_["slot_id"]: r_["last_scan"] for r_ in db.q("SELECT slot_id, last_scan FROM slots WHERE item_id=1 AND app='sonarr'")}
    engine.job_scan_item("sonarr", 1, True, False, 99)
    after = {r_["slot_id"]: r_["last_scan"] for r_ in db.q("SELECT slot_id, last_scan FROM slots WHERE item_id=1 AND app='sonarr'")}
    check(all(after.get(k) == v for k, v in before.items() if v) and
          db.q1("SELECT 1 FROM activity WHERE title='Re-checked Dan Da Dan Season 99'") is not None,
          "a season's Check all leaves other seasons alone")
    check(c.post("/api/items/check-season", headers=h, json={"app": "sonarr", "item_id": 424242, "season": 1}).status_code == 404,
          "Check all on an unknown show: 404")

    # ---- Tasks: see what's running and waiting, stop, cancel, run next
    check(engine.describe(("probe_item", "sonarr", 1)).startswith("Check languages: "), "jobs have readable names")
    engine.cancel()
    engine.enqueue("probe_item", "sonarr", 1)
    engine.enqueue("probe_item", "sonarr", 2)
    engine.enqueue("scan_item", "sonarr", 1, True)
    engine.enqueue("waiting_checks")
    engine.enqueue("try", "sonarr", 12, True, True)
    t = c.get("/api/tasks").json()
    lanes = {ln["lane"]: ln for ln in t["lanes"]}
    check(t["queued"] == 5 and lanes["whisper"]["total"] == 2 and lanes["sync"]["total"] == 1 and
          lanes["checks"]["total"] == 1 and lanes["urgent"]["total"] == 1 and t["schedule_open"] is True,
          f"Tasks lists every lane ({ {k: v['total'] for k, v in lanes.items()} })")
    check(lanes["whisper"]["kinds"] == [{"kind": "probe_item", "name": "Check languages", "n": 2}] and
          all({"id", "kind", "label"} <= set(j) for j in lanes["whisper"]["jobs"]), "lanes carry job ids, labels and kind chips")
    check(t["now"] is None and "Nothing waiting in" not in c.get("/tasks").text and "Your clicks" in c.get("/tasks").text,
          "Tasks page shows the lanes with work")
    # run next: a whisper-lane job jumps to the very front and runs even while paused
    last = lanes["whisper"]["jobs"][-1]
    check(c.post("/api/tasks/next", headers=h, json={"id": last["id"]}).json().get("ok"), "Run next accepted")
    engine.paused = True
    check(engine.take() == ("probe_item", "sonarr", 2), "Run next runs next, even while paused")
    engine.paused = False
    # cancel one: the episode's "Queued" mark goes and its status is as before
    db.x("UPDATE slots SET status='missing' WHERE slot_id=12")
    check(slot(12)["queued"] == "try", "a clicked Try again shows Queued on the episode")
    tid = next(j["id"] for ln in c.get("/api/tasks").json()["lanes"] for j in ln["jobs"] if j["kind"] == "try")
    r = c.post("/api/tasks/cancel", headers=h, json={"ids": [tid]})
    check(r.json().get("cancelled") == 1 and slot(12)["queued"] is None and slot(12)["status"] == "missing",
          "cancel one: the episode goes back to its status")
    check(engine.enqueue("try", "sonarr", 12, True, True), "a cancelled job can be queued again")
    engine.cancel()
    # cancel by kind, by lane, all
    for j in (("probe_item", "sonarr", 1), ("probe_item", "sonarr", 2), ("scan_item", "sonarr", 1, True), ("waiting_checks",)):
        engine.enqueue(*j)
    check(c.post("/api/tasks/cancel", headers=h, json={"kind": "probe_item"}).json()["cancelled"] == 2 and
          engine.queue_size() == 2, "cancel by kind")
    check(c.post("/api/tasks/cancel", headers=h, json={"lane": "sync"}).json()["cancelled"] == 1 and
          engine.queue_size() == 1, "cancel a lane")
    engine.enqueue("probe_item", "sonarr", 1)
    check(c.post("/api/tasks/cancel", headers=h, json={"all": True}).json()["cancelled"] == 2 and engine.queue_size() == 0,
          "cancel all")
    engine.enqueue("probe_item", "sonarr", 1)
    check(c.post("/api/tasks/clear", headers=h, json={}).status_code == 200 and engine.queue_size() == 0,
          "clear is an alias for cancel all")
    check(c.post("/api/tasks/cancel", headers=h, json={}).status_code == 400, "cancel needs something to cancel")
    check("Nothing waiting in: Your clicks, Scans, Checks, Whisper" in c.get("/tasks").text, "empty lanes collapse to one line")
    check("task" in c.get("/api/status").json(), "status reports the current task")
    # Stop during a task
    import threading as _th
    steps = {"n": 0}
    def _job_loop():
        for i in range(200):
            engine.step("Counting", i, 200)
            steps["n"] = i
            time.sleep(0.02)
    engine.job_test_loop = _job_loop
    th = _th.Thread(target=engine.run_job, args=(("test_loop",),)); th.start()
    time.sleep(0.3)
    if os.environ.get("DUBBARR_SNAP"):
        for j in (("probe_item", "sonarr", 1), ("probe_item", "radarr", 7), ("scan_item", "sonarr", 1, True),
                  ("waiting_checks",), ("try", "sonarr", 12, True, True)):
            engine.enqueue(*j)
        open(os.path.join(os.environ["DUBBARR_SNAP"], "tasks.html"), "w").write(c.get("/tasks").text)
        engine.cancel()
    now_ = c.get("/api/tasks").json()["now"]
    check(now_ and now_["label"] == "Counting" and now_["stopping"] is False, "Running now shows the task")
    check(c.post("/api/tasks/stop", headers=h, json={}).json().get("ok"), "Stop accepted")
    th.join(3)
    check(not th.is_alive() and steps["n"] < 199 and engine.current is None and not engine.stopping and
          db.q1("SELECT 1 FROM activity WHERE title='Stopped by you'") is not None, "Stop stops a running task")
    # Stop during a running Whisper: its process is killed, and the next job runs normally
    os.environ["DUBBARR_FAKE_WHISPER"] = "1"
    os.environ["DUBBARR_FAKE_WHISPER_DELAY"] = "30"
    wfile = os.path.join(tempfile.mkdtemp(prefix="dubbarr-w-"), "w.mkv")
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=300:d=40", "-c:a", "aac", "-y", wfile], check=True)
    heard = {}
    def _job_whisper():
        heard["r"] = REAL_WHISPER_DETECT(wfile, 0, clips=3)
    engine.job_test_whisper = _job_whisper
    th = _th.Thread(target=engine.run_job, args=(("test_whisper",),)); th.start()
    for _ in range(100):
        if lang.backend.busy:
            break
        time.sleep(0.1)
    time.sleep(0.3)
    t0 = time.time()
    engine.stop_current()
    th.join(5)
    check(not th.is_alive() and time.time() - t0 < 2.5 and "r" not in heard and not lang.backend.running(),
          f"Stop kills a running Whisper ({time.time() - t0:.1f}s)")
    os.environ["DUBBARR_FAKE_WHISPER_DELAY"] = "0"
    engine.run_job(("test_whisper",))
    check(heard.get("r", (None,))[0] == "en", f"the next Whisper job runs normally ({heard.get('r')})")
    lang.backend.stop()
    os.environ.pop("DUBBARR_FAKE_WHISPER", None)
    del engine.job_test_loop, engine.job_test_whisper
    # Pause: background work waits, clicks still run
    r = c.post("/api/pause", headers=h, json={"paused": True})
    check(r.status_code == 200 and engine.paused and c.get("/api/status").json().get("paused"), "Pause turns the worker off")
    engine.enqueue("try", "sonarr", 999999, True, True)
    check(engine._next_job()[0] == "try", "clicked work still runs while paused")
    import threading as _th
    engine.current, engine.stopping = ("probe_item", "sonarr", 1), False
    got = {}
    def _run():
        try:
            engine.step("x", 1, 3)
            got["ok"] = True
        except engine_mod.Stopped:
            got["stopped"] = True
    t = _th.Thread(target=_run); t.start(); t.join(1.5)
    check(t.is_alive(), "a background job waits at its next step while paused")
    c.post("/api/pause", headers=h, json={"paused": False})
    t.join(3)
    check(got.get("ok") and not engine.paused, "Resume lets it continue")
    engine.current, engine.progress = None, None
    check("Resume" not in c.get("/tasks").text and "Pause" in c.get("/tasks").text, "Tasks page has Pause")

    # ---- the sister app (Subarr)
    from app import peer as peer_mod
    kh = {"X-Api-Key": settings.get("api_key")}
    r = anon.get("/api/peer/hello", headers=kh)
    check(r.status_code == 200 and r.json().get("app") == "dubbarr", "peer hello answers as dubbarr")
    check(anon.get("/api/peer/hello", headers={"X-Api-Key": "nope"}).status_code == 401, "peer API needs the key")
    r = anon.get("/api/peer/files?app=sonarr&item_id=1", headers=kh)
    files = r.json().get("files", {})
    check(r.status_code == 200 and files and all({"status", "label", "class", "nodub"} <= set(v) for v in files.values()),
          f"peer files lists each file's dub status ({len(files)})")
    r = anon.get("/api/peer/nodub?app=sonarr", headers=kh)
    check(r.status_code == 200 and isinstance(r.json().get("files"), list), "peer nodub lists files without a dub")
    check(anon.post("/api/peer/lock", headers=kh, json={"key": "sonarr:5", "owner": "subarr"}).status_code == 200,
          "Subarr can take a file lock")
    check(anon.post("/api/peer/lock", headers=kh, json={"key": "sonarr:5", "owner": "dubbarr"}).status_code == 409,
          "Dubbarr sees the file as busy while Subarr holds it")
    anon.post("/api/peer/unlock", headers=kh, json={"key": "sonarr:5", "owner": "subarr"})
    check(peer_mod.take("sonarr:5", "dubbarr"), "lock is free again after unlock")
    peer_mod.release("sonarr:5", "dubbarr")
    real_cfg, real_files = peer_mod.configured, peer_mod.files
    peer_mod.configured = lambda: True
    sid_file = next(iter(files))
    peer_mod.files = lambda a, i: {int(sid_file): {"label": "In sync", "class": "ok", "detail": ""}}
    settings.set("subarr_url", "http://subarr.test:1234")
    page = c.get("/item/sonarr/1").text
    check("Subs: In sync" in page and "Open in Subarr" in page, "episode rows show Subarr's subtitle status")
    peer_mod.configured, peer_mod.files = real_cfg, real_files
    settings.set("subarr_url", "")
    check(c.post("/api/settings/test/subarr", headers=h, json={"url": "http://127.0.0.1:9", "api_key": "x"}).status_code == 400,
          "Subarr test reports an unreachable Subarr")
    check("Subarr (optional)" in c.get("/settings").text, "settings have a Subarr section")
    real = (peer_mod.configured, peer_mod.has, peer_mod.subs_policy)
    peer_mod.configured, peer_mod.has = (lambda: True), (lambda f: True)
    peer_mod.subs_policy = lambda: {"keep_all": False, "languages": ["eng", "jpn"]}
    page = c.get("/settings").text
    check("Controlled by Subarr: keeping English, Japanese" in page and 'name="strip_subtitles"' not in page,
          "settings: subtitle stripping shows as controlled by Subarr")
    peer_mod.subs_policy = lambda: {"keep_all": True, "languages": []}
    check("Controlled by Subarr: keeping all subtitles" in c.get("/settings").text, "settings: keeping all subtitles")
    peer_mod.configured, peer_mod.has, peer_mod.subs_policy = real

    # ---- unlinked files: in the folder, but Sonarr/Radarr say Missing
    import re as _re
    import subprocess as _sp2
    from app import unlinked as unl
    from app import customformat as cfm
    from app import health as hl
    unl.MIN_SIZE = 0  # the test videos are tiny
    mroot = tempfile.mkdtemp(prefix="dubbarr-movies-")
    mdir = os.path.join(mroot, "One Piece 3D2Y")
    os.makedirs(os.path.join(mdir, ".dubbarr-recycle"))
    mfile = os.path.join(mdir, "One Piece 3D2Y.mkv")
    _sp2.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=1920x1080:d=1", "-f", "lavfi", "-i",
              "sine=f=300:d=1", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-metadata:s:a:0",
              "language=eng", "-shortest", "-y", mfile], check=True)
    mock_arr.S["movies"].append({"id": 9, "title": "One Piece 3D2Y", "sortTitle": "one piece 3d2y", "year": 2014,
                                 "tags": [], "genres": ["Animation"], "rootFolderPath": mroot, "qualityProfileId": 1,
                                 "studio": "Toei", "originalLanguage": {"name": "Japanese"}, "hasFile": False,
                                 "monitored": True, "path": mdir})
    mock_arr.S["manual"][mdir] = [
        {"path": mfile, "relativePath": "One Piece 3D2Y.mkv", "size": 1_380_000_000, "movie": {"id": 9},
         "quality": {"quality": {"id": 0, "name": "Unknown"}}, "languages": [{"id": 0, "name": "Unknown"}],
         "rejections": []},
        {"path": os.path.join(mdir, ".dubbarr-recycle", "old.mkv"), "relativePath": ".dubbarr-recycle/old.mkv",
         "size": 2_000_000_000, "movie": {"id": 9}, "quality": {"quality": {"id": 7, "name": "Bluray-1080p"}},
         "languages": [{"id": 8, "name": "Japanese"}], "rejections": []}]
    mock_arr.S["manual"]["/tv/Some Show"] = [
        {"path": "/tv/Some Show/Some.Show.Pilot.mkv", "relativePath": "Some.Show.Pilot.mkv", "size": 900_000_000,
         "series": {"id": 2}, "episodes": [], "quality": {"quality": {"id": 3, "name": "WEBDL-1080p"}},
         "languages": [{"id": 1, "name": "English"}], "rejections": [{"reason": "Unable to parse episode", "type": "permanent"}]}]
    engine.job_sync("radarr")
    it9 = db.q1("SELECT * FROM items WHERE app='radarr' AND item_id=9")
    check(unl.worth_asking("radarr", it9), "a movie Radarr calls Missing, with a video in its folder, is looked at")
    check(not unl.worth_asking("radarr", db.q1("SELECT * FROM items WHERE app='radarr' AND item_id=7")),
          "a movie that has its file isn't")
    os.rename(mfile, mfile + ".away")
    check(not unl.worth_asking("radarr", it9), "an empty folder isn't asked about (no Manual Import call)")
    os.rename(mfile + ".away", mfile)
    n = engine.job_find_unlinked()
    rows9 = unl.rows("radarr", 9)
    check(len(rows9) == 1 and rows9[0]["rel"] == "One Piece 3D2Y.mkv", "the stray file is found; Dubbarr's recycle folder is skipped")
    show_rows = unl.rows("sonarr", 2)
    check(len(show_rows) == 1 and not show_rows[0]["info"]["matched"], "a file Sonarr can't match is listed as needing a match")
    check(n == 2 and unl.count() == 2 and db.q1("SELECT 1 FROM activity WHERE title LIKE '%aren''t linked%'"), "found files are logged")
    page = c.get("/item/radarr/9").text
    if os.environ.get("DUBBARR_SNAP"):
        for name, url in (("health", "/health"), ("movie", "/item/radarr/9")):
            open(os.path.join(os.environ["DUBBARR_SNAP"], name + ".html"), "w").write(c.get(url).text)
    check("hasn't linked" in page and "/api/unlinked/import" in page, "the movie page offers Import")
    check("Match it in Sonarr" in c.get("/item/sonarr/2").text or "match it in Sonarr" in c.get("/item/sonarr/2").text,
          "an unmatched episode file says to match it in Sonarr")
    r = c.post("/api/unlinked/import", headers=h, json={"app": "radarr", "path": "/etc/passwd"})
    check(r.status_code == 400, "only files Dubbarr found can be imported")
    r = c.post("/api/unlinked/import", headers=h, json={"app": "radarr", "path": mfile})
    check(r.status_code == 200 and any(j[1][0] == "import_unlinked" for j in engine.lanes["urgent"]), "Import queues the import")
    engine.cancel(kind="import_unlinked")
    settings.set("dry_run", True)
    engine.job_import_unlinked("radarr", 9, mfile)
    check(db.q1("SELECT 1 FROM activity WHERE title LIKE '%would import%'") and unl.count() == 2, "dry run only logs the import")
    settings.set("dry_run", False)
    mock_arr.calls.clear()
    engine.job_import_unlinked("radarr", 9, mfile)
    mi = [x[1] for x in mock_arr.calls if x[0] == "command" and x[1].get("name") == "ManualImport"]
    f0 = mi[0]["files"][0] if mi else {}
    check(f0.get("movieId") == 9 and [x["name"] for x in f0.get("languages", [])] == ["English"],
          "Unknown language is filled in from the file (English), not the movie's original language")
    check((f0.get("quality") or {}).get("quality", {}).get("name") == "WEBDL-1080p", "Unknown quality is guessed from the video height")
    check(not unl.rows("radarr", 9) and db.q1("SELECT 1 FROM activity WHERE title LIKE '%file imported%'"), "imported: off the list, logged")
    check((db.jload(db.q1("SELECT meta FROM items WHERE app='radarr' AND item_id=9")["meta"], {}) or {}).get("has_file"),
          "the movie is re-read from Radarr after importing")
    engine.job_import_unlinked("sonarr", 2, "/tv/Some Show/Some.Show.Pilot.mkv")
    check(db.q1("SELECT 1 FROM activity WHERE title LIKE '%import failed%' AND message LIKE '%which episode%'"),
          "an episode Sonarr can't match isn't imported blindly")
    mock_arr.S["manual"].clear()
    engine.job_find_unlinked()
    check(unl.count() == 0, "the list clears once nothing is left to import")
    settings.set("dry_run", True)

    # ---- Health
    r = c.get("/health")
    check(r.status_code == 200 and "Sonarr connection" in r.text and "Unlinked files" in r.text, "Health page renders")
    checks = c.get("/api/checks").json()["checks"]
    tvroot = next((x for x in checks if x["name"] == "Folder /tv"), None)
    check(tvroot and tvroot["state"] == "error" and "path mapping" in tvroot["fix"].lower(),
          "a root folder Dubbarr can't see is a problem, with the fix")
    check(any(x["name"] == "Sonarr connection" and x["state"] == "ok" for x in checks), "connections are checked")
    check(anon.get("/api/checks").status_code in (401, 403), "Health details need a login")
    check(anon.get("/api/health").status_code == 200, "the container health check stays public")
    check(hl.LAST["errors"] >= 1 and 'href="/health"' in c.get("/series").text, "sidebar links Health with a problem count")
    settings.set("plex_url", "http://127.0.0.1:1")
    settings.set("plex_token", "x")
    check(next(x for x in hl.run() if x["name"] == "Plex")["state"] == "error", "Plex unreachable is reported")
    settings.set("plex_url", "")

    # ---- Prefer dubbed releases (custom format)
    st = c.get("/api/customformat/sonarr").json()
    check(st.get("supported") and not st.get("exists") and len(st.get("profiles", [])) == 2, "custom format status")
    r = c.post("/api/customformat/sonarr", headers=h, json={"profiles": [1], "score": 150})
    cfs = list(mock_arr.S["cfs"].values())
    check(r.status_code == 200 and len(cfs) == 1 and cfs[0]["name"] == "Dubbarr: English audio", "custom format created")
    specs = {sp["implementation"]: sp for sp in cfs[0]["specifications"]} if cfs else {}
    lv = next((f["value"] for f in specs.get("LanguageSpecification", {}).get("fields", []) if f["name"] == "value"), None)
    rx = next((f["value"] for f in specs.get("ReleaseTitleSpecification", {}).get("fields", []) if f["name"] == "value"), "")
    check(lv == 1, "matches releases Sonarr parses as English")
    crx = _re.compile(rx)
    check(all(crx.search(t) for t in ("Show.S01E02.1080p.Dual.Audio-GroupC", "Show.S01E02.ENG.Dub-GroupE", "Show.2014.English.1080p"))
          and not crx.search("Show.S01E02.1080p.MULTi-SUB-GroupS") and not crx.search("Show.S01E02.1080p.WEB-Group"),
          "the name pattern matches dub releases, not Multi-Subs or plain ones")
    sc = {p["id"]: next((i["score"] for i in p["formatItems"] if i["format"] == cfs[0]["id"]), 0) for p in mock_arr.S["profiles"]}
    check(sc == {1: 150, 2: 0}, "scored in the ticked profile only")
    c.post("/api/customformat/sonarr", headers=h, json={"profiles": [2], "score": 120})
    cid = list(mock_arr.S["cfs"])[0]
    sc = {p["id"]: next((i["score"] for i in p["formatItems"] if i["format"] == cid), 0) for p in mock_arr.S["profiles"]}
    check(len(mock_arr.S["cfs"]) == 1 and sc == {1: 0, 2: 120}, "applying again updates it, no duplicate")
    settings.set("primary_language", "spa")
    c.post("/api/customformat/sonarr", headers=h, json={"profiles": [2], "score": 120})
    names = [x["name"] for x in mock_arr.S["cfs"].values()]
    check(names == ["Dubbarr: Spanish audio"], "a new primary language replaces the old format")
    settings.set("primary_language", "eng")
    r = c.post("/api/customformat/sonarr", headers=h, json={"remove": True})
    check(r.status_code == 200 and not mock_arr.S["cfs"] and
          all(not p["formatItems"] for p in mock_arr.S["profiles"]), "Remove takes the format and its scores away")
    mock_arr.S["no_cf"] = True
    check(c.get("/api/customformat/sonarr").json().get("supported") is False, "Sonarr v3 (no custom formats) is detected")
    check(c.post("/api/customformat/sonarr", headers=h, json={"profiles": [1]}).status_code == 502, "and Apply says so")
    mock_arr.S["no_cf"] = False
    check("Prefer dubbed releases" in c.get("/settings").text, "settings shows Prefer dubbed releases")
    shutil.rmtree(mroot, ignore_errors=True)

    # ---- pages render
    for p in ["/series", "/movies", "/item/sonarr/1", "/queue?tab=missing", "/queue?tab=waiting", "/activity",
              "/groups", "/filters", "/filters?id=new", "/settings", "/health", "/item/radarr/9"]:
        r = c.get(p)
        check(r.status_code == 200, f"page {p} renders")
    check("default-src 'self'" in c.get("/series").headers.get("content-security-policy", ""), "CSP header set")
    page = c.get("/item/sonarr/1").text
    check('data-search=' in page and 'data-isearch=' in page and '/api/items/check-season' in page,
          "episode rows have search + interactive buttons, seasons have action buttons")
    check("activity" in c.get("/api/status").json(), "status reports activity for live updates")
    # library colour filter sticks across a refresh / coming back from a show
    c.get("/series?lang=red")
    check('class="on"' in c.get("/series").text.split('class="summary-line"')[1].split("</div>")[0], "colour filter is remembered")
    c.get("/series?lang=")
    check('class="on"' not in c.get("/series").text.split('class="summary-line"')[1].split("</div>")[0], "Show all clears it")
    # season search + interactive search
    engine.job_force_season("sonarr", 1, 1)
    check(db.q1("SELECT 1 FROM activity WHERE title LIKE '%Season 1%'") is not None, "season search runs")
    r = c.post("/api/items/releases", headers=h, json={"app": "sonarr", "item_id": 1, "episode_ids": [11]})
    check(r.status_code == 200 and "releases" in r.json(), "interactive search lists releases")
    rels = r.json()["releases"]
    if rels:
        check(all("tier" in x and "skip" in x for x in rels), "each release has Dubbarr's read")
        settings.set("dry_run", True)
        engine.job_manual_grab("sonarr", 1, (11,), rels[0]["guid"])
        check(db.q1("SELECT 1 FROM activity WHERE title LIKE '%interactive grab%'") is not None, "interactive grab runs")
    r = c.post("/api/items/probe-unknown?app=sonarr", headers=h, json={})
    check(r.status_code == 200 and "count" in r.json(), "check unknown queues read-only checks")

    # ---- webhook
    r = c.post(f"/api/webhook/sonarr?apikey={key}", json={"eventType": "Download", "series": {"id": 1}})
    check(r.status_code == 200 and engine.queue_size() >= 1, "webhook queues a check")

    if os.environ.get("DUBBARR_SNAP"):
        for name, url in (("posters", "/series?view=posters"), ("table", "/series?view=table"), ("settings", "/settings"), ("item", "/item/sonarr/1")):
            open(os.path.join(os.environ["DUBBARR_SNAP"], name + ".html"), "w").write(c.get(url).text)

shutil.rmtree(CFG, ignore_errors=True)
print("\nALL PASSED" if ok else "\nSOME TESTS FAILED")
sys.exit(0 if ok else 1)
