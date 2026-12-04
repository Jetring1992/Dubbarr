"""Strip audio and subtitle tracks in languages you don't keep. Remux only: nothing is re-encoded.

Rules:
  * Only runs on a file that already has primary-language audio.
  * Keeps primary + secondary audio and subtitles; video, chapters, fonts/attachments are always kept.
  * An untagged audio track is removed only when Whisper is confident it's a language you don't keep.
  * Untagged subtitles are kept. Forced subtitles are kept when their language is kept or unknown.
  * When Subarr is connected, Subarr decides which SUBTITLE languages are kept (its subtitle policy); Dubbarr
    does the remux for both. If Subarr can't be asked, Dubbarr's own settings apply.
  * Never removes the last audio track. The new file is verified before it replaces the original,
    and the original is moved to a .dubbarr-recycle folder next to it for N days.
"""
import json
import logging
import os
import shutil
import subprocess
import time

from . import lang, languages, peer, settings

log = logging.getLogger("dubbarr.strip")
RECYCLE = ".dubbarr-recycle"


class StripError(Exception):
    pass


def probe_all(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=index,codec_type,codec_name:stream_tags=language,title:stream_disposition=default,forced"
         ":format=duration,size", "-of", "json", path],
        capture_output=True, text=True, timeout=120, check=False)
    try:
        data = json.loads(out.stdout or "{}")
    except ValueError:
        raise StripError("ffprobe couldn't read the file") from None
    streams = []
    counters = {}
    for s in data.get("streams", []):
        t = s.get("codec_type")
        n = counters.get(t, 0)
        counters[t] = n + 1
        tags = s.get("tags") or {}
        streams.append({
            "index": s["index"], "type": t, "type_index": n, "codec": s.get("codec_name", ""),
            "lang": languages.canonical(tags.get("language") or tags.get("LANGUAGE") or ""),
            "title": tags.get("title") or tags.get("TITLE") or "",
            "default": bool((s.get("disposition") or {}).get("default")),
            "forced": bool((s.get("disposition") or {}).get("forced")),
        })
    fmt = data.get("format") or {}
    return streams, float(fmt.get("duration") or 0), int(fmt.get("size") or 0)


def subs_policy():
    """Subarr's subtitle policy, or None (not connected, unreachable, too old): then Dubbarr's settings apply.
    Never raises: a Subarr outage must not block or fail a strip."""
    try:
        pol = peer.subs_policy()
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(pol, dict) or "keep_all" not in pol:
        return None
    langs = {languages.canonical(x) for x in (pol.get("languages") or []) if languages.canonical(x)}
    return {"keep_all": bool(pol.get("keep_all")), "languages": langs}


def _keep_sub(s, keep, strip_subs, policy):
    """Is this subtitle track kept? Returns (kept, reason-if-dropped)."""
    code = s["lang"]
    if not code:
        return True, ""  # untagged subtitles: always kept
    if policy is not None:  # Subarr's choice wins for subtitles
        if policy["keep_all"] or code in policy["languages"]:
            return True, ""
        return False, f"{languages.name(code)} subtitles{' (forced)' if s['forced'] else ''} (Subarr)"
    if not strip_subs or code in keep:
        return True, ""
    return False, f"{languages.name(code)} subtitles{' (forced)' if s['forced'] else ''}"


def plan(path, primary, keep, use_whisper=True, requested=None):
    """Decide what to keep. Returns dict(keep, drop, tags, default_audio, changes, notes).
    requested: {stream index: why} subtitle tracks Subarr asked to remove (merged in, so it's one remux)."""
    streams, duration, size = probe_all(path)
    keep = set(keep)
    requested = requested or {}
    threshold = float(settings.get("whisper_threshold") or 0.7)
    whisper_ok = use_whisper and settings.get("whisper_enabled") and lang.whisper_available()
    strip_subs = bool(settings.get("strip_subtitles"))
    policy = subs_policy()
    kept, dropped, tags, notes = [], [], {}, []

    for s in streams:
        t = s["type"]
        if t == "audio":
            code = s["lang"]
            if not code:
                if whisper_ok:
                    wl, conf, _ = lang.whisper_detect(path, s["type_index"])
                    wc = languages.whisper_to_code(wl) if wl else ""
                    if wc and conf >= threshold:
                        if wc in keep:
                            tags[s["index"]] = wc  # write the tag we just learned
                            kept.append(s)
                        else:
                            dropped.append((s, f"untagged audio, Whisper: {languages.name(wc)} {conf:.0%}"))
                        continue
                    notes.append(f"kept untagged audio #{s['type_index'] + 1} (Whisper unsure)")
                else:
                    notes.append(f"kept untagged audio #{s['type_index'] + 1} (Whisper off)")
                kept.append(s)
            elif code in keep:
                kept.append(s)
            else:
                dropped.append((s, f"{languages.name(code)} audio"))
        elif t == "subtitle":
            if s["index"] in requested:
                dropped.append((s, requested[s["index"]]))
                continue
            ok, why = _keep_sub(s, keep, strip_subs, policy)
            if ok:
                kept.append(s)
            else:
                dropped.append((s, why))
        else:  # video, attachment (fonts), data
            kept.append(s)

    kept_audio = [s for s in kept if s["type"] == "audio"]
    if not kept_audio:
        raise StripError("would remove every audio track")
    primary_audio = [s for s in kept_audio if (tags.get(s["index"]) or s["lang"]) == primary]
    if not primary_audio:
        raise StripError(f"no {languages.name(primary)} audio track to keep")

    default_audio = None
    if settings.get("set_default_track"):
        current_default = next((s for s in kept_audio if s["default"]), None)
        if not current_default or (tags.get(current_default["index"]) or current_default["lang"]) != primary:
            default_audio = primary_audio[0]["index"]

    changes = bool(dropped or tags or default_audio is not None)
    return {"streams": streams, "keep": kept, "drop": dropped, "tags": tags, "default_audio": default_audio,
            "changes": changes, "notes": notes, "duration": duration, "size": size, "policy": policy}


def plan_subs_only(path, requested):
    """Only remove the subtitle tracks Subarr asked for (a file Dubbarr wouldn't otherwise touch)."""
    streams, duration, size = probe_all(path)
    kept, dropped = [], []
    for s in streams:
        if s["type"] == "subtitle" and s["index"] in requested:
            dropped.append((s, requested[s["index"]]))
        else:
            kept.append(s)
    return {"streams": streams, "keep": kept, "drop": dropped, "tags": {}, "default_audio": None,
            "changes": bool(dropped), "notes": [], "duration": duration, "size": size, "policy": None}


def match_requested(streams, tracks):
    """Line Subarr's requested tracks up with this file's subtitle streams: same subtitle index AND the same
    codec, title and language. Returns ({stream index: why}, [requests that no longer match])."""
    subs = [s for s in streams if s["type"] == "subtitle"]
    found, stale = {}, []
    for t in tracks or []:
        try:
            n = int(t.get("n"))
        except (TypeError, ValueError):
            stale.append(t)
            continue
        s = next((x for x in subs if x["type_index"] == n), None)
        want_lang = languages.canonical(t.get("lang") or "")
        if (s is None or (s["codec"] or "") != (t.get("codec") or "")
                or (s["title"] or "") != (t.get("title") or "")
                or (want_lang and s["lang"] and s["lang"] != want_lang)):
            stale.append(t)
            continue
        found[s["index"]] = (t.get("why") or f"{languages.name(s['lang']) or 'untagged'} subtitles").strip()
    return found, stale


def describe(p):
    parts = []
    if p["drop"]:
        parts.append("remove " + ", ".join(reason for _, reason in p["drop"]))
    if p["tags"]:
        parts.append("tag " + ", ".join(f"track as {languages.name(c)}" for c in p["tags"].values()))
    if p["default_audio"] is not None:
        parts.append("make the primary audio the default track")
    return "; ".join(parts) or "nothing to change"


def _tmp_path(path):
    d, name = os.path.split(path)
    stem, ext = os.path.splitext(name)
    return os.path.join(d, f".{stem}.dubbarr-tmp{ext}")


def remux(path, p):
    tmp = _tmp_path(path)
    is_mp4 = os.path.splitext(path)[1].lower() in (".mp4", ".m4v", ".mov")
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", path, "-map_metadata", "0", "-map_chapters", "0"]
    out_audio = 0
    for s in p["keep"]:
        if is_mp4 and s["type"] in ("data", "attachment"):
            continue
        cmd += ["-map", f"0:{s['index']}"]
    cmd += ["-c", "copy"]
    for s in p["keep"]:
        if s["type"] != "audio":
            continue
        if s["index"] in p["tags"]:
            cmd += [f"-metadata:s:a:{out_audio}", f"language={p['tags'][s['index']]}"]
        if p["default_audio"] is not None:
            cmd += [f"-disposition:a:{out_audio}", "default" if s["index"] == p["default_audio"] else "0"]
        out_audio += 1
    cmd += ["-max_muxing_queue_size", "9999", tmp]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=4 * 3600, check=False)
    except subprocess.TimeoutExpired:
        _rm(tmp)
        raise StripError("remux timed out") from None
    if r.returncode != 0 or not os.path.isfile(tmp):
        _rm(tmp)
        raise StripError("ffmpeg failed: " + (r.stderr or "").strip()[-300:])
    return tmp


def verify(tmp, p, tolerance=None):
    """tolerance: allowed change in length in seconds (default: 2 s or 0.5 %, whichever is more)."""
    streams, duration, size = probe_all(tmp)
    want = {}
    for s in p["keep"]:
        want[s["type"]] = want.get(s["type"], 0) + 1
    got = {}
    for s in streams:
        got[s["type"]] = got.get(s["type"], 0) + 1
    for t in ("video", "audio", "subtitle"):
        if got.get(t, 0) != want.get(t, 0):
            raise StripError(f"check failed: expected {want.get(t, 0)} {t} tracks, got {got.get(t, 0)}")
    tol = tolerance if tolerance is not None else max(2.0, p["duration"] * 0.005)
    if p["duration"] and abs(duration - p["duration"]) > tol:
        raise StripError(f"check failed: length changed ({p['duration']:.0f}s → {duration:.0f}s)")
    if size <= 0:
        raise StripError("check failed: empty file")
    return size


def _rm(path):
    try:
        os.remove(path)
    except OSError:
        pass


def swap(path, tmp):
    """Move the original into the recycle folder and put the new file in its place."""
    d, name = os.path.split(path)
    rdir = os.path.join(d, RECYCLE)
    os.makedirs(rdir, exist_ok=True)
    dest = os.path.join(rdir, f"{int(time.time())}-{name}")
    st = os.stat(path)
    os.replace(path, dest)
    try:
        os.replace(tmp, path)
    except OSError:
        os.replace(dest, path)  # put the original back
        raise
    try:
        os.chmod(path, st.st_mode & 0o7777)
    except OSError:
        pass
    return dest


def recycle(path):
    """Move a file into the .dubbarr-recycle folder next to it (a rename on the same disk). Returns the new path."""
    d, name = os.path.split(path)
    if not os.access(d, os.W_OK):
        raise StripError("media is mounted read-only")
    rdir = os.path.join(d, RECYCLE)
    os.makedirs(rdir, exist_ok=True)
    dest = os.path.join(rdir, f"{int(time.time())}-{name}")
    os.replace(path, dest)
    return dest


def restore(path, recycle_path):
    if not os.path.isfile(recycle_path):
        raise StripError("the original is no longer in the recycle folder")
    os.replace(recycle_path, path)


def check_writable(path):
    if not path or not os.path.isfile(path):
        raise StripError("file isn't reachable inside the container (check the media mount and path mappings)")
    if not os.access(os.path.dirname(path), os.W_OK):
        raise StripError("media is mounted read-only; mount it read/write to strip tracks")
    if settings.get("strip_skip_hardlinks") and os.stat(path).st_nlink > 1:
        raise StripError("file is hardlinked (still seeding?), skipped so it doesn't use double the space")
    free = shutil.disk_usage(os.path.dirname(path)).free
    if free < os.path.getsize(path) * 1.1:
        raise StripError("not enough free space for the temporary copy")


def cleanup_recycle(paths, days):
    """Delete originals older than `days` from the recycle folders that hold them."""
    cutoff = time.time() - days * 86400
    removed = []
    for p in paths:
        try:
            if os.path.isfile(p) and _age_ok(p, cutoff):
                os.remove(p)
                removed.append(p)
            d = os.path.dirname(p)
            if os.path.isdir(d) and not os.listdir(d):
                os.rmdir(d)
        except OSError as e:
            log.warning("recycle cleanup failed for %s: %s", p, e)
    return removed


def _age_ok(path, cutoff):
    # name starts with the time it was recycled
    try:
        ts = int(os.path.basename(path).split("-", 1)[0])
    except ValueError:
        ts = os.path.getmtime(path)
    return ts < cutoff
