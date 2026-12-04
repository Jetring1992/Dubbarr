# Subarr

[Subarr](https://github.com/Jetring1992/Subarr) is Dubbarr's sister app: it keeps subtitles in sync with the audio. Each works fine alone; connected, they help each other.

## What the connection does

- **Status on both sides** — Dubbarr's episode rows show *Subs: In sync / Out of sync…* with an **Open in Subarr ↗** link; Subarr shows *Dub: English ✓*.
- **Subarr uses what Dubbarr heard** — when Whisper finds that a track tagged Japanese is really English (or what an untagged track is), Subarr checks and generates subtitles against the right track.
- **No dub? Subtitles first** — files without audio in your language rely on their subtitles, so Subarr looks after them first.
- **Subarr decides which subtitles stay** — When Subarr is connected, Subarr decides which subtitles are kept; Dubbarr does the remux for both. With Subarr's *subtitle clean-up* on, Dubbarr keeps the subtitle languages Subarr chose when it strips tracks (Settings shows *Controlled by Subarr: keeping English…*), and Subarr hands Dubbarr the subtitle tracks it wants removed, so each file is remuxed **once**. Activity shows *Removed subtitles for Subarr: …*. If Subarr can't be reached, Dubbarr's own settings apply; if Dubbarr can't do it (dry run, a seeding file), Subarr does the remux itself.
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
