# Contributing to Dubbarr

Thanks for helping! Bug reports, ideas, docs and code are all welcome.

- **Questions and ideas:** [Discussions](https://github.com/Jetring1992/dubbarr/discussions)
- **Bugs:** [Issues](https://github.com/Jetring1992/dubbarr/issues/new/choose) (use the template)
- **Security problems:** report privately, see [SECURITY.md](SECURITY.md)

## Running it locally

Needs Python 3.12 and `ffmpeg`.

```bash
pip install -r requirements.txt
python -m tests.smoke_test          # runs against a fake Sonarr/Radarr; should end with "ALL PASSED"
DUBBARR_CONFIG=./dev-config uvicorn app.main:app --port 6363 --reload
```

Or build the image: `docker build -t dubbarr .`

## Layout

| Path | What's there |
|---|---|
| `app/main.py` | Web pages and API |
| `app/engine.py` | Background jobs: scans, checks, replacements, waiting for dubs |
| `app/lang.py` | ffprobe and Whisper language detection |
| `app/languages.py` | The 30 languages, codes and release-name patterns |
| `app/strip.py` | Track stripping (remux) and the recycle folder |
| `app/arr.py` | Sonarr/Radarr API client |
| `app/peer.py` | The connection to Subarr |
| `app/templates/`, `app/static/` | UI (Jinja2, plain JS and CSS) |
| `tests/` | Smoke test and the fake Sonarr/Radarr |
| `wiki/` | The wiki — published automatically to the GitHub wiki |

## Pull requests

- Keep changes focused; one feature or fix per PR.
- Add or update a check in `tests/smoke_test.py` for what you changed.
- Never make a change that could delete or rewrite media without going through dry run, the attempt limits and the kept original.
- Update the `wiki/` pages if behaviour or settings change.

By contributing you agree your work is licensed under the project's [GPL-3.0 license](LICENSE).
