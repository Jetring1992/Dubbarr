"""Whisper in its own process, so a running detection can be stopped (the Stop button on Tasks kills it).

Started by lang.backend. One JSON request per line on stdin, one JSON reply per line on stdout:
  {"cmd": "detect", "wav": "/tmp/clip0.wav", "model": "base", "model_dir": "/opt/whisper"}
      -> {"ok": true, "language": "en", "prob": 0.97, "all": [["en", 0.97], ["ja", 0.01], ...]}
      |  {"ok": false, "error": "..."}
  {"cmd": "ping"} -> {"ok": true}
The model is loaded on first use and kept while the process lives.

Tests: DUBBARR_FAKE_WHISPER=1 answers English without a model, after DUBBARR_FAKE_WHISPER_DELAY seconds.
"""
import json
import os
import sys
import time


def _load_wav(path):
    import wave

    import numpy as np
    with wave.open(path, "rb") as w:
        frames = w.readframes(w.getnframes())
    return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0


def _model(name, model_dir, cache={}):  # noqa: B006 - deliberate per-process cache
    if cache.get("name") != name:
        from faster_whisper import WhisperModel
        cache.clear()
        try:  # the image ships the model, so normally no network is needed
            m = WhisperModel(name, device="cpu", compute_type="int8", download_root=model_dir, local_files_only=True)
        except Exception:  # noqa: BLE001 - a different model size was picked: fetch it once
            m = WhisperModel(name, device="cpu", compute_type="int8", download_root=model_dir)
        cache.update(name=name, model=m)
    return cache["model"]


def handle(req):
    if req.get("cmd") == "ping":
        return {"ok": True, "pid": os.getpid()}
    if req.get("cmd") != "detect":
        return {"ok": False, "error": "unknown command"}
    if os.environ.get("DUBBARR_FAKE_WHISPER") == "1":
        time.sleep(float(os.environ.get("DUBBARR_FAKE_WHISPER_DELAY") or 0))
        return {"ok": True, "language": "en", "prob": 0.99, "all": [["en", 0.99], ["ja", 0.01]], "pid": os.getpid()}
    model = _model(req.get("model") or "base", req.get("model_dir") or "/opt/whisper")
    _, info = model.transcribe(_load_wav(req["wav"]), language=None, beam_size=1, vad_filter=True)
    dist = getattr(info, "all_language_probs", None) or []
    return {"ok": True, "language": info.language, "prob": float(info.language_probability),
            "all": [[str(k), float(v)] for k, v in dist]}


def main():
    out = sys.stdout
    sys.stdout = sys.stderr  # anything else printed must not corrupt the replies
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            reply = handle(json.loads(line))
        except Exception as e:  # noqa: BLE001
            reply = {"ok": False, "error": f"{e.__class__.__name__}: {str(e)[:300]}"}
        out.write(json.dumps(reply) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
