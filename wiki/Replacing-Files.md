# Replacing Files

## Try again

On an episode or movie missing your language, **Try again**:

1. **Searches first** for a release whose name says your language, *Dual Audio* or *MULTi*. Ranking: language named > Dual Audio > MULTi. Skipped: French MULTi (rarely has English), releases Sonarr matched to a different episode, groups that keep mislabelling, and anything already tried for this episode.
2. **Nothing found** → **Waiting for dub** (the file stays).
3. **Found** → Whisper double-checks the current file (in case it's a mislabeled dub), then the original is kept (see below), Sonarr/Radarr remove the file, the old release is blocklisted, the episode is re-monitored and the new release is grabbed.

**Limits** (Settings → Behaviour): 3 attempts per episode, 5 replacements per hour, 48 hours for a download to arrive. The magnifying glass, season search and interactive search skip the attempt limit and hourly cap — you asked for them.

**Automatic replacement** can be turned on per [filter](Filters).

## Downloads that can't import

If Sonarr links a grabbed release to the wrong episode, or it fails to import, Dubbarr removes it from the queue, skips that release *for this episode only*, and tries the next. Only genuinely broken downloads are blocklisted in Sonarr/Radarr — a release that's fine but was matched to the wrong episode might be right for another one.

## Waiting for dub

When no release with your language exists yet (the dub isn't out), the episode waits:

- checked **weekly** for 8 weeks, then **monthly**
- no cut-off by default (Settings → Waiting for dub)
- **Stop waiting** on the episode ends it

When a dub turns up, it's replaced (and a *Dub found* notification is sent).

## Keeping the original

With media mounted **read/write**, the file being replaced is moved into a hidden **`.dubbarr-recycle`** folder next to it — a rename on the same disk, nothing is copied — before Sonarr/Radarr remove it.

- **New file arrives with your language** → the original is deleted for good.
- **Replacement doesn't work out** (out of tries, nothing else to grab, never arrives) → the original is **restored automatically**: any leftover download is cancelled, the new file removed, the original put back and Sonarr/Radarr rescan. An episode that was waiting for its dub keeps waiting, with the original in place.
- **Restore original** button on the episode does the same by hand.
- Originals that never resolve are deleted after **14 days**.

All in **Settings → Replaced files**. With media read-only, Sonarr/Radarr delete the file as usual (their own Recycle Bin applies if you turned it on).

On Unraid the recycle folder follows the share's cache/mover settings like any other file.
