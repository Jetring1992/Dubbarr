"""The Subarr link (peer API).  Run:  python -m tests.test_peer

If SUBARR_DIR points at a Subarr checkout, a real Subarr is started next to this Dubbarr and the two talk to each
other (hello both ways, each other's status, the shared lock). Otherwise only Dubbarr's side is tested.
"""
import os
import secrets
import subprocess
import sys
import tempfile
import time

CFG = tempfile.mkdtemp(prefix="dubbarr-peer-test-")
os.environ["DUBBARR_CONFIG"] = CFG
os.environ["DUBBARR_NO_WORKER"] = "1"

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import db, peer, settings  # noqa: E402
from app.main import app  # noqa: E402

ok = True


def check(cond, msg):
    global ok
    print(("PASS " if cond else "FAIL ") + msg)
    ok = ok and bool(cond)


with TestClient(app, base_url="http://localhost") as c:
    settings.ensure_bootstrap()
    key = settings.get("api_key")
    K = {"X-Api-Key": key}
    db.x("INSERT INTO items (app, item_id, title, sort_title, meta, monitored) VALUES ('sonarr', 7, 'Test Show', "
         "'test show', '{}', 1)")
    for sid, fid, status in ((70, 501, "missing"), (71, 502, "ok"), (72, 503, "waiting")):
        db.x("INSERT INTO slots (app, slot_id, item_id, label, season, file_id, path, status, tracks, detail) "
             "VALUES ('sonarr',?,?,?,1,?,?,?,'[]','')", (sid, 7, f"S01E0{sid - 69}", fid, f"/tv/x{sid}.mkv", status))
    db.x("INSERT INTO probes (app, file_id, audio, detail, ts) VALUES ('sonarr', 502, '[\"eng\",\"jpn\"]', '', 0)")

    r = c.get("/api/peer/hello", headers=K)
    check(r.json() == {"app": "dubbarr", "version": r.json().get("version")}, "hello answers as dubbarr")
    check(TestClient(app).get("/api/peer/hello").status_code in (401, 303), "...only with the API key")
    f = c.get("/api/peer/files?app=sonarr&item_id=7", headers=K).json()["files"]
    check(f["502"]["status"] == "ok" and f["502"]["audio"] == ["eng", "jpn"], "files: status and what each track is")
    check(f["501"]["nodub"] and not f["502"]["nodub"], "files: no-dub flagged")
    nd = c.get("/api/peer/nodub?app=sonarr", headers=K).json()["files"]
    check(sorted(x["file_id"] for x in nd) == [501, 503], f"nodub lists missing + waiting: {nd}")
    k = peer.key("sonarr", 502)
    check(c.post("/api/peer/lock", headers=K, json={"key": k, "owner": "subarr"}).status_code == 200, "Subarr can lock")
    check(not peer.take(k, "dubbarr"), "...then Dubbarr can't strip that file")
    check(c.post("/api/peer/lock", headers=K, json={"key": k, "owner": "x"}).status_code == 409, "...nor anyone else")
    c.post("/api/peer/unlock", headers=K, json={"key": k, "owner": "subarr"})
    check(peer.take(k, "dubbarr"), "unlocked: Dubbarr can")
    peer.release(k, "dubbarr")

    sub_dir = os.environ.get("SUBARR_DIR")
    if sub_dir and os.path.isdir(os.path.join(sub_dir, "app")):
        # ---- a real Subarr next door
        scfg = tempfile.mkdtemp(prefix="subarr-peer-")
        skey = secrets.token_hex(16)
        env = dict(os.environ, SUBARR_CONFIG=scfg, SUBARR_NO_WORKER="1", SUBARR_API_KEY=skey,
                   DUBBARR_URL="http://127.0.0.1:18777", DUBBARR_API_KEY=key)
        env.pop("DUBBARR_CONFIG", None)
        proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", "18766"], cwd=sub_dir,
                                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        # and this Dubbarr on a real port, so Subarr can call it back
        dproc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", "18777"],
                                 cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                 env=dict(os.environ, DUBBARR_API_KEY=key), stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
        try:
            for _ in range(60):
                try:
                    httpx.get("http://127.0.0.1:18766/api/health", timeout=1)
                    httpx.get("http://127.0.0.1:18777/api/health", timeout=1)
                    break
                except httpx.HTTPError:
                    time.sleep(0.5)
            r = c.post("/api/settings/test/subarr", headers=K, json={"url": "http://127.0.0.1:18766", "api_key": skey})
            check(r.status_code == 200, f"Dubbarr → real Subarr: Test connection ({r.json()})")
            settings.set("subarr_url", "http://127.0.0.1:18766")
            settings.set("subarr_api_key", skey)
            sh = httpx.post("http://127.0.0.1:18766/api/settings/test/dubbarr", headers={"X-Api-Key": skey},
                            json={}, timeout=10)
            check(sh.status_code == 200, f"real Subarr → Dubbarr: Test connection ({sh.json()})")
            check(peer.files("sonarr", 7) == {}, "Subarr has no files for this show yet: empty, no error")
            # the lock across both apps
            with peer.file_lock("sonarr", 502, wait=0):
                r = httpx.post("http://127.0.0.1:18766/api/peer/lock", headers={"X-Api-Key": skey},
                               json={"key": peer.key("sonarr", 502), "owner": "someone"}, timeout=5)
                check(r.status_code == 409, "while Dubbarr strips a file, Subarr holds it for Dubbarr")
            r = httpx.post("http://127.0.0.1:18766/api/peer/lock", headers={"X-Api-Key": skey},
                           json={"key": peer.key("sonarr", 502), "owner": "subarr"}, timeout=5)
            check(r.status_code == 200, "after Dubbarr is done, Subarr can take it")
            try:
                with peer.file_lock("sonarr", 502, wait=0):
                    got = True
            except peer.Busy:
                got = False
            check(not got, "while Subarr holds it, Dubbarr waits")
        finally:
            proc.terminate()
            dproc.terminate()
    else:
        print("(SUBARR_DIR not set: skipped the test against a real Subarr)")

print("ALL PASSED" if ok else "SOME TESTS FAILED")
sys.exit(0 if ok else 1)
