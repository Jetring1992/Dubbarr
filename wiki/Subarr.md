# Subarr

[Subarr](https://github.com/Jetring1992/Subarr) is Dubbarr's sister app: it keeps subtitles in sync with the audio. Each works fine alone; connected, they help each other.

## What the connection does

- **Status on both sides** — Dubbarr's episode rows show *Subs: In sync / Out of sync…* with an **Open in Subarr ↗** link; Subarr shows *Dub: English ✓*.
- **Subarr uses what Dubbarr heard** — when Whisper finds that a track tagged Japanese is really English (or what an untagged track is), Subarr checks and generates subtitles against the right track.
- **No dub? Subtitles first** — files without audio in your language rely on their subtitles, so Subarr looks after them first.
- **Taking turns** — both can rewrite a video (Dubbarr strips tracks, Subarr removes a bad embedded subtitle); each asks the other first and waits if it's busy with that file.
- **Replacements are left alone** — Subarr skips files Dubbarr is in the middle of replacing.

## Setup

**In Dubbarr** — Settings → **Subarr (optional)**:
- URL: `http://YOUR-SERVER:6464`
- API key: from Subarr → Settings (*Subarr's API key, for Dubbarr*)
- **Test connection**, **Save settings**

**In Subarr** — Settings → **Dubbarr**:
- URL: `http://YOUR-SERVER:6363`
- API key: Dubbarr → Settings → Subarr section (copy button) or Security

When both are set, Subarr's sidebar shows *Dubbarr ● Connected*.
