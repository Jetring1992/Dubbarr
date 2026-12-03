# Getting Started

## 1. Create your login

The first visit asks for a username and password (at least 8 characters). Login works like Sonarr's: a login page, Basic auth, or an external proxy — see [Settings → Security](Settings#security).

## 2. Connect Sonarr and Radarr

**Settings → Sonarr / Radarr**: enter the URL (e.g. `http://192.168.1.10:8989`) and the API key (**Sonarr → Settings → General**). Click **Test connection**, then **Save settings**.

Dubbarr then syncs your library. Hundreds of shows take a few minutes; the top corner shows progress and **[Tasks](Tasks)** shows exactly what it's doing.

## 3. Add the webhooks (recommended)

So new downloads are checked as soon as they import, add a webhook in each app:

**Sonarr → Settings → Connect → + → Webhook**
- URL: the one shown under Sonarr in Dubbarr's Settings (`http://YOUR-SERVER:6363/api/webhook/sonarr?apikey=…`)
- Triggers: **On Import**, **On Upgrade**, **On Series Added**

Same in Radarr with the Radarr URL (**On Movie Added** instead of On Series Added).

Without webhooks, Dubbarr still checks everything on its regular scan (every 60 minutes by default).

## 4. Look before you act: dry run

Dubbarr starts in **Dry run**: it checks and reports, but never deletes, grabs or rewrites anything. The top corner says *Dry run*. Activity shows what it *would* have done.

When you're happy, turn it off in **Settings → Behaviour → Dry run**.

## 5. Choose what to monitor

Nothing is changed until you **monitor** something in Dubbarr (this is separate from Sonarr's monitoring). Before that, every show and movie is shown read-only, with its languages.

- Click the **bookmark** on a poster or show page to monitor it.
- Or use a **[Filter](Filters)** — e.g. the built-in **Anime** filter — to see a group and monitor it in bulk.
- Season and episode bookmarks let you skip parts (Japanese-only specials, for example).

## 6. What happens next

Monitored files are checked. Ones missing your language show red; click **Try again** (or turn on automatic replacement in a filter). See **[How It Works](How-It-Works)** and **[Replacing Files](Replacing-Files)**.
