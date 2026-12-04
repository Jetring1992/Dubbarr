"""Work out whether a file has audio in a wanted language (English by default).

Order of evidence:
  1. Sonarr/Radarr's mediaInfo.audioLanguages (no disk access).
  2. ffprobe on the file, when the media folder is mounted, before any file is failed.
  3. Whisper language detection on audio tracks that have no language tag.
"""
import json
import logging
import os
import subprocess
import tempfile
import threading
import time

from . import languages, settings

log = logging.getLogger("dubbarr.lang")

def classify(code, wanted):
    c = languages.canonical(code)
    if not c:
        return "unknown"
    return "want" if c in wanted else "other"


def label(code):
    return languages.short(languages.canonical(code))


def parse_api_languages(raw):
    """'Japanese/English' or 'jpn/eng' or 'jpn, eng' -> list of codes."""
    if not raw:
        return []
    for sep in ("|", ",", ";", " / "):
        raw = raw.replace(sep, "/")
    return [p.strip() for p in raw.split("/") if p.strip()]


def tracks_from_codes(codes, wanted):
    return [{"label": label(c), "kind": classify(c, wanted), "code": languages.canonical(c)} for c in codes]


def summarize(tracks):
    return " · ".join(t["label"] for t in tracks) if tracks else "—"


# ---------------------------------------------------------------- ffprobe

def probe(path):
    """Return audio streams as [{'index': n, 'lang': 'jpn', 'title': '...'}] or None."""
    if not path or not os.path.isfile(path):
        return None
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a",
             "-show_entries", "stream=index,channels:stream_tags",
             "-of", "json", path],
            capture_output=True, text=True, timeout=60, check=False)
        data = json.loads(out.stdout or "{}")
    except (OSError, subprocess.TimeoutExpired, ValueError) as e:
        log.warning("ffprobe failed for %s: %s", path, e)
        return None
    streams = []
    for i, s in enumerate(data.get("streams", [])):
        tags = {str(k).lower(): v for k, v in (s.get("tags") or {}).items()}
        lang = tags.get("language") or ""
        if not languages.canonical(lang):
            # newer MKVs can carry the language only as an IETF/BCP-47 tag ("en", "en-US"), which Plex reads
            for k, v in tags.items():
                if "language" in k and languages.canonical(v):
                    lang = v
                    break
        title = tags.get("title") or ""
        # some groups leave language empty but say it in the title ("English 5.1")
        if not languages.canonical(lang) and title:
            for word in title.lower().replace("-", " ").replace("(", " ").split():
                if languages.canonical(word) in languages.LANGS:
                    lang = word
                    break
        streams.append({"index": i, "lang": lang, "title": title, "channels": s.get("channels") or 0})
    return streams


def duration(path):
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                              "-of", "default=nw=1:nk=1", path],
                             capture_output=True, text=True, timeout=60, check=False)
        return float(out.stdout.strip())
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return 0.0


# ---------------------------------------------------------------- whisper

MODEL_DIR = os.environ.get("WHISPER_MODEL_DIR", "/opt/whisper")


class Cancelled(BaseException):
    """Stop was pressed on the running task. A BaseException so the many "never fail on this" handlers
    (except Exception) don't swallow it."""


# Set by the engine: raises Cancelled once Stop is pressed. Called before each clip.
CHECKPOINT = lambda: None  # noqa: E731


class _Backend:
    """Whisper runs in its own process (app.whisper_worker) so Stop can kill it mid-detection.
    It's started on first use and kept for the next request; after a crash it's started again once."""

    def __init__(self):
        self._proc = None
        self._lock = threading.Lock()
        self._cancel = False
        self.busy = False

    def running(self):
        return self._proc is not None and self._proc.poll() is None

    def _start(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self._proc = subprocess.Popen([os.environ.get("PYTHON") or __import__("sys").executable, "-m", "app.whisper_worker"],
                                      cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                      text=True, bufsize=1)
        log.info("Whisper process started (pid %s)", self._proc.pid)

    def _stop(self):
        p, self._proc = self._proc, None
        if p and p.poll() is None:
            try:
                p.kill()
                p.wait(5)
            except (OSError, subprocess.TimeoutExpired):
                pass

    def stop(self):
        with self._lock:
            self._stop()

    def cancel(self):
        """Stop what Whisper is doing right now. The process is killed (a running detection doesn't read
        messages); it starts again on the next request."""
        p = self._proc
        if self.busy and p is not None and p.poll() is None:
            self._cancel = True
            try:
                p.kill()
            except OSError:
                pass

    def call(self, req):
        with self._lock:
            self.busy, self._cancel = True, False
            try:
                for attempt in (1, 2):
                    if not self.running():
                        self._start()
                    try:
                        self._proc.stdin.write(json.dumps(req) + "\n")
                        self._proc.stdin.flush()
                        line = self._proc.stdout.readline()
                    except (OSError, ValueError):
                        line = ""
                    if line:
                        res = json.loads(line)
                        if not res.get("ok"):
                            raise RuntimeError(res.get("error") or "Whisper failed")
                        return res
                    if self._cancel:  # killed by Stop: don't retry
                        self._stop()
                        raise Cancelled()
                    self._stop()  # crashed (out of memory?): start fresh once
                    if attempt == 2:
                        raise RuntimeError("the Whisper process stopped unexpectedly (out of memory?)")
            finally:
                self.busy = False

    def detect(self, wav):
        return self.call({"cmd": "detect", "wav": wav, "model": settings.get("whisper_model") or "base",
                          "model_dir": MODEL_DIR})


backend = _Backend()


def _load_wav(path):
    """16 kHz mono PCM wav -> float32 samples. Done here so faster-whisper never needs PyAV to decode
    (newer PyAV releases broke faster-whisper's decoder: "open() got an unexpected keyword argument 'metadata_errors'")."""
    import wave

    import numpy as np
    with wave.open(path, "rb") as w:
        frames = w.readframes(w.getnframes())
    return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0


def whisper_available():
    if os.environ.get("DUBBARR_FAKE_WHISPER") == "1":
        return True
    import importlib.util
    return importlib.util.find_spec("faster_whisper") is not None


def _channels(path, audio_index):
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", f"a:{audio_index}",
                              "-show_entries", "stream=channels", "-of", "csv=p=0", path],
                             capture_output=True, text=True, timeout=30, check=False)
        return int((out.stdout or "0").strip().splitlines()[0] or 0)
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
        return 0


def whisper_detect(path, audio_index, clips=None):
    """Listen to a few 30s clips of one audio track.

    Surround tracks are judged on the centre channel, where the dialogue is, instead of a downmix full of music and
    explosions. Clips Whisper can barely hear speech in (music, action scenes) don't count against the result.
    Returns (lang_code, confidence, votes) or (None, 0, []) if it can't tell.
    """
    total = duration(path)
    if total <= 0:
        return None, 0.0, []
    n = max(1, int(clips or settings.get("whisper_clips") or 3))
    surround = _channels(path, audio_index) >= 3
    mono = ["-af", "pan=mono|c0=FC,highpass=f=120,lowpass=f=6000"] if surround else ["-ac", "1"]
    # skip the first ~10% (openings/cold opens) and the end credits
    points = [total * (0.15 + 0.7 * (i + 0.5) / n) for i in range(n)]
    votes, dists = [], []
    with tempfile.TemporaryDirectory() as tmp:
        for k, start in enumerate(points):
            CHECKPOINT()  # Stop pressed: stop before the next clip
            wav = os.path.join(tmp, f"clip{k}.wav")
            try:
                cmd = ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{start:.1f}", "-t", "30",
                       "-i", path, "-map", f"0:a:{audio_index}", *mono, "-ar", "16000", "-y", wav]
                try:
                    subprocess.run(cmd, timeout=120, check=True, capture_output=True)
                except subprocess.CalledProcessError:
                    if mono[0] != "-af":
                        raise
                    mono = ["-ac", "1"]  # surround layout without a centre channel: plain downmix
                    cmd = cmd[:cmd.index("-af")] + mono + cmd[cmd.index("-af") + 2:]
                    subprocess.run(cmd, timeout=120, check=True, capture_output=True)
                if os.path.getsize(wav) < 32044:  # under a second of 16 kHz audio: nothing to judge
                    continue
                res = backend.detect(wav)
                votes.append((res["language"], float(res["prob"])))
                if res.get("all"):
                    dists.append({str(k): float(v) for k, v in res["all"]})
            except Exception as e:  # noqa: BLE001 - a broken clip shouldn't kill the scan
                log.warning("whisper clip failed (%s @%.0fs): %s", path, start, e)
    if len(dists) >= 2 and len(dists) == len(votes):
        return _combine(dists, votes)
    return _score(votes)


def _combine(dists, votes):
    """Each clip gives a probability for every language. Treat the clips as separate pieces of evidence and multiply
    them: five clips that each think "probably English (70%)" add up to a confident English, while a music clip that
    is unsure about everything barely moves the result."""
    import math
    langs = set().union(*dists)
    floor = 1e-3
    score = {l: sum(math.log(max(d.get(l, 0.0), floor)) for d in dists) for l in langs}
    top = max(score.values())
    total = sum(math.exp(v - top) for v in score.values())
    best = max(score, key=score.get)
    conf = min(0.99, 1.0 / total)
    return best, conf, votes


def _score(votes):
    """Turn per-clip (language, probability) votes into one answer.
    Unsure clips (< 0.5: music, effects, silence) are set aside when other clips heard speech clearly.
    The answer is the language with the most probability; confidence is its average over the clips that count,
    halved if those clips mostly disagree."""
    if not votes:
        return None, 0.0, []
    clear = [v for v in votes if v[1] >= 0.5] or votes
    tally = {}
    for lang, p in clear:
        tally.setdefault(lang, []).append(p)
    best = max(tally, key=lambda k: (sum(tally[k]), len(tally[k])))
    agree = len(tally[best]) / len(clear)
    conf = sum(tally[best]) / len(clear)  # clear clips that heard another language pull confidence down
    if agree == 1.0 and len(clear) >= 3:
        # three or more separate parts of the film all heard the same language: that agreement is evidence in
        # itself, even when each clip alone was only moderately sure (dialogue under music, a weaker model)
        miss = 1.0
        for p in tally[best]:
            miss *= 1.0 - p
        conf = max(conf, min(0.9, 1.0 - miss))
    return best, conf * (1.0 if agree > 0.5 else 0.5), votes


# ---------------------------------------------------------------- verdict

def verify_mislabeled(path, wanted):
    """Before a file is replaced: listen to every audio track that is NOT tagged with a wanted language.
    Some releases tag an English dub track as Japanese. Returns (code, confidence, track#) if Whisper confidently
    hears a wanted language, else None. Needs the file reachable and Whisper on."""
    if not (settings.get("whisper_enabled") and settings.get("verify_before_replace") and whisper_available()):
        return None
    local = settings.map_path(path) if path else None
    streams = probe(local) if local else None
    if not streams:
        return None
    wanted = set(wanted or languages.default_codes())
    threshold = float(settings.get("whisper_threshold") or 0.7)
    for st in streams:
        if languages.canonical(st["lang"]) in wanted:
            continue
        try:
            wl, conf, _ = whisper_detect(local, st["index"])
        except Exception:  # noqa: BLE001 - can't verify: don't block the normal flow
            log.exception("verify failed on %s", local)
            return None
        code = languages.whisper_to_code(wl) if wl else ""
        if code in wanted and conf >= threshold:
            return code, conf, st["index"], languages.canonical(st["lang"])
    return None


def listen_all(path, wanted=None):
    """"Check with Whisper" button: listen to EVERY audio track, whatever its tag says.
    Returns dict(status, detail, tracks) like evaluate(), or raises WhisperUnavailable / FileNotFoundError."""
    if not (settings.get("whisper_enabled") and whisper_available()):
        raise WhisperUnavailable("Whisper is off or not installed (Settings → Detection)")
    wanted = set(wanted or languages.default_codes())
    local = settings.map_path(path) if path else None
    streams = probe(local) if local else None
    if streams is None:
        raise FileNotFoundError(f"can't reach the file at {local}. Check the media mount / path mapping.")
    if not streams:
        return {"status": "review", "detail": "No audio tracks found in file", "tracks": []}
    threshold = float(settings.get("whisper_threshold") or 0.7)
    tracks, heard, unsure = [], [], False
    for st in streams:
        tag = languages.canonical(st["lang"])
        t = {"label": label(st["lang"]), "kind": classify(st["lang"], wanted), "index": st["index"], "code": tag}
        wl, conf, _ = whisper_detect(local, st["index"], clips=max(5, int(settings.get("whisper_clips") or 3)))
        code = languages.whisper_to_code(wl) if wl else ""
        if code:
            t["whisper"] = {"lang": code, "conf": round(conf, 2)}
        if code and conf >= threshold:
            if code != tag:
                t["label"] = f"{languages.short(tag) or 'UND'} → {languages.short(code)}"
            t["code"] = code
            t["kind"] = ("want" if tag == code else "whisper_want") if code in wanted else \
                ("other" if tag == code else "whisper_other")
            heard.append(f"track {len(tracks) + 1}: {languages.name(code)} ({conf:.0%})"
                         + (f", tagged {languages.name(tag)}" if tag and tag != code else ""))
        else:
            unsure = True
            t["label"] = f"{languages.short(tag) or 'UND'} → ?"
            heard.append(f"track {len(tracks) + 1}: not sure" + (f" (maybe {languages.name(code)} {int(conf * 100)}%,"
                                                                    f" needs {int(threshold * 100)}%)" if code else ""))
        tracks.append(t)
    said = "Whisper heard " + "; ".join(heard)
    if any(t["kind"] in ("want", "whisper_want") for t in tracks):
        return {"status": "ok", "detail": said, "tracks": tracks}
    return {"status": "review" if unsure else "missing", "detail": said, "tracks": tracks}


class WhisperUnavailable(Exception):
    pass


def evaluate(langs_raw, path=None, use_whisper=True, wanted=None):
    """Decide a file's status.

    wanted: canonical language codes, any one of which is enough (default from Settings).
    Returns dict(status, detail, tracks) where status is:
      ok      - a wanted-language track is present
      missing - every track has a language and none is wanted
      review  - can't tell (untagged tracks and Whisper unavailable/unsure)
    """
    wanted = set(wanted or languages.default_codes())
    want_name = languages.names(sorted(wanted, key=lambda c: c != "eng"))
    codes = parse_api_languages(langs_raw)
    tracks = tracks_from_codes(codes, wanted)
    if any(t["kind"] == "want" for t in tracks):
        return {"status": "ok", "detail": f"{want_name} track found", "tracks": tracks}

    local = settings.map_path(path) if path else None
    streams = probe(local) if local else None
    if streams is not None:
        tracks = [{"label": label(s["lang"]), "kind": classify(s["lang"], wanted), "index": s["index"],
                   "code": languages.canonical(s["lang"])}
                  for s in streams]
        if not tracks:
            return {"status": "review", "detail": "No audio tracks found in file", "tracks": []}

    if any(t["kind"] == "want" for t in tracks):
        return {"status": "ok", "detail": f"{want_name} track found", "tracks": tracks}

    unknown = [t for t in tracks if t["kind"] == "unknown"]
    if not tracks:
        if local and streams is None:
            return {"status": "review", "tracks": [],
                    "detail": f"Sonarr/Radarr have no language info, and Dubbarr can't reach the file at {local} to check it "
                              "itself. Mount your media at the same path Sonarr uses, or add a path mapping in Settings."}
        return {"status": "review", "detail": "Sonarr/Radarr reported no audio languages", "tracks": []}
    if not unknown:
        return {"status": "missing", "detail": f"No {want_name} audio ({summarize(tracks)})", "tracks": tracks}

    # untagged tracks: only Whisper can settle it
    if streams is None:
        return {"status": "review",
                "detail": f"Untagged audio track, and Dubbarr can't reach the file at {local} for Whisper. "
                          "Mount your media at the same path Sonarr uses, or add a path mapping in Settings.",
                "tracks": tracks}
    if not (use_whisper and settings.get("whisper_enabled") and whisper_available()):
        return {"status": "review", "detail": "Untagged audio track (Whisper is off)", "tracks": tracks}

    threshold = float(settings.get("whisper_threshold") or 0.7)
    unsure = False
    for t in unknown:
        try:
            wlang, conf, _ = whisper_detect(local, t["index"])
        except Exception as e:  # noqa: BLE001 - e.g. the model can't load: say so instead of failing silently
            log.exception("whisper failed on %s", local)
            return {"status": "review", "tracks": tracks,
                    "detail": f"Whisper couldn't run ({e.__class__.__name__}: {str(e)[:160]}). See Settings → Diagnostics."}
        if wlang is None:
            unsure = True
            continue
        code = languages.whisper_to_code(wlang)
        t["whisper"] = {"lang": code, "conf": round(conf, 2)}
        if conf >= threshold:
            t["kind"] = "whisper_want" if code in wanted else "whisper_other"
            t["label"] = f"UND → {languages.short(code)}"
            t["code"] = code
            if code in wanted:
                return {"status": "ok", "detail": f"Whisper: {languages.name(code)} ({conf:.0%})", "tracks": tracks}
        else:
            unsure = True
            t["label"] = f"UND → {languages.short(code)}?"
    if unsure:
        return {"status": "review", "detail": "Whisper wasn't confident about an untagged track", "tracks": tracks}
    return {"status": "missing", "detail": f"No {want_name} audio ({summarize(tracks)})", "tracks": tracks}


def selftest():
    """Load the model and run it on a short generated clip. Returns (ok, message)."""
    t0 = time.time()
    with tempfile.TemporaryDirectory() as tmp:
        wav = os.path.join(tmp, "t.wav")
        try:
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=f=440:d=3",
                            "-ac", "1", "-ar", "16000", "-y", wav], check=True, timeout=60, capture_output=True)
            backend.detect(wav)
        except Exception as e:  # noqa: BLE001
            return False, f"Whisper couldn't run: {e.__class__.__name__}: {str(e)[:200]}"
    return True, f"model '{settings.get('whisper_model')}' loaded and ran a test clip in {time.time() - t0:.1f}s"
