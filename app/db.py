"""SQLite storage. One connection shared across threads, guarded by a lock."""
import json
import os
import sqlite3
import threading
import time

CONFIG_DIR = os.environ.get("DUBBARR_CONFIG", "/config")
DB_PATH = os.path.join(CONFIG_DIR, "dubbarr.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, username TEXT UNIQUE, pw_hash TEXT);
CREATE TABLE IF NOT EXISTS items (
  app TEXT, item_id INTEGER, title TEXT, sort_title TEXT, year INTEGER,
  meta TEXT, monitored INTEGER DEFAULT 0, monitor_source TEXT,
  status TEXT DEFAULT 'unscanned', file_count INTEGER DEFAULT 0,
  audio_summary TEXT DEFAULT '', last_scan REAL, first_seen REAL,
  PRIMARY KEY (app, item_id));
CREATE TABLE IF NOT EXISTS slots (
  app TEXT, slot_id INTEGER, item_id INTEGER, label TEXT, season INTEGER,
  episode_ids TEXT, file_id INTEGER, path TEXT, release TEXT, release_group TEXT,
  langs_raw TEXT, tracks TEXT, status TEXT, detail TEXT,
  attempts INTEGER DEFAULT 0, waiting_since REAL, next_check REAL,
  replacing_since REAL, last_scan REAL, updated_at REAL,
  PRIMARY KEY (app, slot_id));
CREATE INDEX IF NOT EXISTS slots_item ON slots(app, item_id);
CREATE INDEX IF NOT EXISTS slots_status ON slots(status);
CREATE TABLE IF NOT EXISTS activity (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, app TEXT, item_id INTEGER,
  slot_id INTEGER, kind TEXT, title TEXT, message TEXT);
CREATE INDEX IF NOT EXISTS activity_item ON activity(app, item_id);
CREATE TABLE IF NOT EXISTS local_blocklist (app TEXT, slot_id INTEGER, release TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS groups (
  name TEXT PRIMARY KEY, failed INTEGER DEFAULT 0, passed INTEGER DEFAULT 0,
  claimed_failed INTEGER DEFAULT 0, last_seen REAL, last_release TEXT);
CREATE TABLE IF NOT EXISTS strips (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, app TEXT, item_id INTEGER, slot_id INTEGER,
  path TEXT, recycle_path TEXT, removed TEXT, saved_bytes INTEGER, status TEXT);
CREATE TABLE IF NOT EXISTS peer_strip (
  app TEXT, file_id INTEGER, item_id INTEGER, path TEXT, tracks TEXT, by TEXT, ts REAL,
  PRIMARY KEY (app, file_id));
CREATE TABLE IF NOT EXISTS replaced (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, app TEXT, item_id INTEGER, slot_id INTEGER,
  path TEXT, recycle_path TEXT, release TEXT, status TEXT);
CREATE TABLE IF NOT EXISTS unlinked (
  app TEXT, item_id INTEGER, path TEXT, rel TEXT, info TEXT, ts REAL, PRIMARY KEY (app, path));
CREATE TABLE IF NOT EXISTS probes (
  app TEXT, file_id INTEGER, audio TEXT, detail TEXT, ts REAL, PRIMARY KEY (app, file_id));
CREATE TABLE IF NOT EXISTS filters (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, app TEXT, match TEXT,
  conditions TEXT, auto_monitor INTEGER, auto_replace INTEGER,
  whisper INTEGER, pinned INTEGER, scan_on_save INTEGER);
"""

_lock = threading.RLock()
_conn = None


def conn():
    global _conn
    if _conn is None:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        _conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.executescript(SCHEMA)
        cols = {r[1] for r in _conn.execute("PRAGMA table_info(filters)")}
        for col, ddl in (("languages", "TEXT DEFAULT '[]'"), ("primary_language", "TEXT DEFAULT ''"),
                         ("secondary_languages", "TEXT"), ("strip", "INTEGER DEFAULT 0")):
            if col not in cols:
                _conn.execute(f"ALTER TABLE filters ADD COLUMN {col} {ddl}")
        icols = {r[1] for r in _conn.execute("PRAGMA table_info(items)")}
        for col, ddl in (("audio_langs", "TEXT"), ("sub_langs", "TEXT"), ("langs_at", "REAL"), ("lang_state", "TEXT"),
                         ("season_mon", "TEXT"), ("ep_mon", "TEXT")):
            if col not in icols:
                _conn.execute(f"ALTER TABLE items ADD COLUMN {col} {ddl}")
        scols = {r[1] for r in _conn.execute("PRAGMA table_info(slots)")}
        for col, ddl in (("strip_state", "TEXT"), ("strip_file_id", "INTEGER"), ("added_at", "REAL"), ("subs", "TEXT"),
                         ("grabbed", "TEXT"), ("queued", "TEXT")):
            if col not in scols:
                _conn.execute(f"ALTER TABLE slots ADD COLUMN {col} {ddl}")
        stcols = {r[1] for r in _conn.execute("PRAGMA table_info(strips)")}
        if "file_id" not in stcols:
            _conn.execute("ALTER TABLE strips ADD COLUMN file_id INTEGER")
        pcols = {r[1] for r in _conn.execute("PRAGMA table_info(probes)")}
        if "item_id" not in pcols:
            _conn.execute("ALTER TABLE probes ADD COLUMN item_id INTEGER")
        _conn.commit()
    return _conn


def q(sql, args=()):
    with _lock:
        return [dict(r) for r in conn().execute(sql, args).fetchall()]


def q1(sql, args=()):
    rows = q(sql, args)
    return rows[0] if rows else None


def x(sql, args=()):
    with _lock:
        c = conn()
        cur = c.execute(sql, args)
        c.commit()
        return cur.lastrowid


def log(kind, title, message="", app=None, item_id=None, slot_id=None):
    x("INSERT INTO activity (ts, app, item_id, slot_id, kind, title, message) VALUES (?,?,?,?,?,?,?)",
      (time.time(), app, item_id, slot_id, kind, title, message))
    # keep the log bounded
    x("DELETE FROM activity WHERE id < (SELECT COALESCE(MAX(id),0) - 20000 FROM activity)")


def jload(s, default=None):
    if not s:
        return default
    try:
        return json.loads(s)
    except (ValueError, TypeError):
        return default


def backup():
    """Nightly copy of the database next to it (keeps 7)."""
    with _lock:
        dest_dir = os.path.join(CONFIG_DIR, "backups")
        os.makedirs(dest_dir, exist_ok=True)
        dest = os.path.join(dest_dir, time.strftime("dubbarr-%Y%m%d.db"))
        b = sqlite3.connect(dest)
        conn().backup(b)
        b.close()
        files = sorted(f for f in os.listdir(dest_dir) if f.endswith(".db"))
        for old in files[:-7]:
            os.remove(os.path.join(dest_dir, old))
