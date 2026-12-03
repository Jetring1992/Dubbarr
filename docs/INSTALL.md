# Installing Dubbarr

Dubbarr is one container. It needs:

- **a `/config` folder** for its database and settings, kept between updates
- **your media**, read-only is enough for checking; read/write only if you turn on track stripping or Restore
- **port 6363** for the web interface (keep it on your LAN or VPN)

**One thing matters everywhere: paths.** Sonarr and Radarr tell Dubbarr where each file is, using *their* paths, e.g. `/tv/Show/Season 1/ep.mkv`. The easiest setup mounts your media in Dubbarr at the **same path** Sonarr/Radarr use. If you can't, Dubbarr usually works out the mapping itself on the first library sync. If it doesn't, add one in Settings → *Path mappings* (`path in Sonarr=path in Dubbarr`).

Jump to: [Unraid](#unraid) · [Docker Compose](#docker-compose) · [docker run](#docker-run) · [TrueNAS SCALE](#truenas-scale) · [Synology](#synology) · [Kubernetes](#kubernetes)

---

## Unraid

Install **Dubbarr** from Community Apps. Before it's listed there, you can load the template from the terminal:

```
wget -O /boot/config/plugins/dockerMan/templates-user/my-Dubbarr.xml https://raw.githubusercontent.com/Jetring1992/Dubbarr/main/unraid/dubbarr.xml
```

Then Docker → Add Container → Template → **Dubbarr** under *User templates*.

## Docker Compose

```yaml
services:
  dubbarr:
    image: ghcr.io/jetring1992/dubbarr:latest
    container_name: Dubbarr
    restart: unless-stopped
    ports:
      - "6363:6363"
    environment:
      - TZ=America/New_York
      - PUID=1000         # the user that owns your media
      - PGID=1000
    volumes:
      - ./dubbarr-config:/config
      - /path/to/media:/media:ro     # ideally the same path Sonarr/Radarr use
    read_only: true
    tmpfs:
      - /tmp:size=1g         # temporary files while checking audio
    security_opt:
      - no-new-privileges:true
    cap_drop: [ALL]
    cap_add: [CHOWN, SETUID, SETGID]   # only to fix /config ownership and switch to PUID/PGID at start
```

`docker compose up -d`, then open `http://<server>:6363`.

## docker run

```
docker run -d --name Dubbarr --restart unless-stopped -p 6363:6363 \
  -e TZ=America/New_York -e PUID=1000 -e PGID=1000 \
  -v /path/to/dubbarr-config:/config -v /path/to/media:/media:ro \
  --read-only --tmpfs /tmp:size=1g --security-opt no-new-privileges:true \
  --cap-drop ALL --cap-add CHOWN --cap-add SETUID --cap-add SETGID \
  ghcr.io/jetring1992/dubbarr:latest
```

## TrueNAS SCALE

TrueNAS SCALE 24.10 (Electric Eel) and later run apps with Docker, and **Install via YAML** takes a Docker Compose file.

1. **Make a dataset for the config**, e.g. `apps/dubbarr`. Give the `apps` user (UID/GID 568) read/write on it (dataset → Permissions).
2. **Media:** the `apps` user needs read access to your media dataset. Most TrueNAS media setups already grant this, because Sonarr and Radarr run as `apps` too.
3. Apps → **Discover Apps** → **⋮** (next to *Custom App*) → **Install via YAML**. Name it `dubbarr` and paste:

```yaml
services:
  dubbarr:
    image: ghcr.io/jetring1992/dubbarr:latest
    restart: unless-stopped
    ports:
      - "6363:6363"
    environment:
      - TZ=America/New_York
      - PUID=568
      - PGID=568
    volumes:
      - /mnt/tank/apps/dubbarr:/config
      - /mnt/tank/media:/media:ro     # use the same path your Sonarr/Radarr app uses for media
    tmpfs:
      - /tmp
```

Change `tank/...` to your pool and datasets. Keep `restart: unless-stopped`: TrueNAS doesn't restart YAML apps after a reboot without it.

4. Open `http://<truenas-ip>:6363`.

**Updating:** TrueNAS can be slow to notice new `:latest` images for YAML apps. Use the app's **Update** button if it offers one; otherwise **Edit** → **Save** pulls the newest image.

## Synology

Container Manager (DSM 7.2+) → **Project** → **Create**. Pick a folder for the project, choose *Create docker-compose.yml*, and paste the [Docker Compose](#docker-compose) file above with:

- `PUID` / `PGID`: the user and group that own your media. Find them over SSH with `id <username>`.
- volumes: e.g. `/volume1/docker/dubbarr:/config` and `/volume1/media:/media:ro`.

Then **Next** → **Done**. Open `http://<nas-ip>:6363`.

## Kubernetes

Ready-made manifests are in [`deploy/kubernetes/`](../deploy/kubernetes/): a Deployment, a Service and a PersistentVolumeClaim for `/config`.

```
kubectl create namespace media            # or use your own
kubectl -n media apply -f https://raw.githubusercontent.com/Jetring1992/Dubbarr/main/deploy/kubernetes/dubbarr.yaml
```

Before applying, edit the **media volume** at the bottom of the Deployment. It's a `hostPath` placeholder: point it at the same storage Sonarr/Radarr use (an existing PVC, NFS, or hostPath), ideally mounted at the same path as in Sonarr/Radarr. Then:

- **Web UI:** `kubectl -n media port-forward svc/dubbarr 6363:6363` and open `http://localhost:6363`, or add an Ingress or LoadBalancer in front of the Service.
- **User:** the pod runs as UID/GID 1000 with a read-only root filesystem and no extra privileges. Change `runAsUser`, `runAsGroup` and `fsGroup` to the user that owns your media.
- **One replica only:** Dubbarr keeps its database in SQLite on `/config`, so don't scale it beyond 1. The Deployment uses `strategy: Recreate` for this reason.
- **Sonarr/Radarr URLs** inside the cluster are usually `http://sonarr.media.svc.cluster.local:8989`. Use the same form for Subarr if you run it.

---

Something not working? Settings → **Diagnostics** checks ffmpeg and Whisper, and whether Dubbarr can see your media. Bugs and questions: [GitHub issues](https://github.com/Jetring1992/Dubbarr/issues).
