# Whisper

Dubbarr includes [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (the **base** model is built into the image) to identify the spoken language of an audio track. It runs on the CPU — no GPU needed.

## When it runs

- **Automatically** on tracks with **no language tag** (or a value like `undefined`, `Original`, `Stereo`).
- **Automatically** when the tags don't add up: the release name says English but no track is tagged English, or the show's original language is your primary language but the track says something else.
- **Before replacing anything** (Settings → Detection → *Double-check with Whisper before replacing*): catches English dubs labelled Japanese.
- **On demand** with **Check with Whisper** — on one episode (sound-wave icon) or every unconfirmed file in a show (button at the top). This ignores the tags completely.

What Whisper hears replaces the tags for that file and sticks across later scans (until the file changes).

## How it listens

- Takes several 30-second clips from across the file (3 by default, 5 for *Check with Whisper*).
- On **surround** tracks (5.1/7.1) it listens to the **centre channel**, where the dialogue is — not a downmix full of music and explosions.
- Each clip gives a probability for every language; the clips are combined as separate pieces of evidence. Five clips that each say "probably English" add up to a confident English; clips that genuinely disagree stay unsure.

## Confidence

**Settings → Detection → Confidence needed** (default **0.7**). Below it, Dubbarr reports *not sure (maybe English 64%, needs 70%)* and leaves the file for review instead of guessing.

## Speed

About **10–30 seconds per file**. A long show with untagged tracks can take an hour; *Check unknown* across a big library can run for many hours in the background. Watch it on **[Tasks](Tasks)**.

## Models

| Model | Accuracy | Speed | Notes |
|---|---|---|---|
| tiny | lower | fastest | |
| **base** | good | fast | built into the image (default) |
| small | better | ~3× slower | downloaded on first use |
| medium | best | much slower | downloaded on first use |

Change it in **Settings → Detection → Whisper model**.
