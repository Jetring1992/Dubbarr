"""Thin clients for the Sonarr and Radarr v3 APIs."""
import httpx

from . import settings


class ArrError(Exception):
    pass


class ArrClient:
    app = ""

    def __init__(self, url=None, api_key=None):
        self.url = (url if url is not None else settings.get(f"{self.app}_url") or "").rstrip("/")
        self.api_key = api_key if api_key is not None else settings.get(f"{self.app}_api_key") or ""

    @property
    def configured(self):
        return bool(self.url and self.api_key)

    def _req(self, method, path, **kw):
        if not self.configured:
            raise ArrError(f"{self.app.title()} is not configured")
        try:
            r = httpx.request(method, f"{self.url}/api/v3{path}",
                              headers={"X-Api-Key": self.api_key}, timeout=kw.pop("timeout", 60), **kw)
        except httpx.HTTPError as e:
            raise ArrError(f"{self.app.title()} unreachable: {e.__class__.__name__}") from None
        if r.status_code >= 400:
            raise ArrError(f"{self.app.title()} {method} {path} returned HTTP {r.status_code}")
        if not r.content:
            return None
        try:
            return r.json()
        except ValueError:
            return None

    def get(self, path, timeout=60, **params):
        return self._req("GET", path, params=params or None, timeout=timeout)

    def post(self, path, body=None, timeout=60):
        return self._req("POST", path, json=body, timeout=timeout)

    def put(self, path, body=None, **params):
        return self._req("PUT", path, json=body, params=params or None)

    def delete(self, path):
        return self._req("DELETE", path)

    # shared endpoints
    def status(self):
        return self.get("/system/status")

    def tags(self):
        return {t["id"]: t["label"] for t in self.get("/tag") or []}

    def quality_profiles(self):
        return {p["id"]: p["name"] for p in self.get("/qualityprofile") or []}

    def auto_redownload_failed(self):
        try:
            return bool((self.get("/config/downloadclient") or {}).get("autoRedownloadFailed"))
        except ArrError:
            return False

    def mark_failed(self, history_id):
        return self.post(f"/history/failed/{history_id}")

    def releases(self, **params):
        # interactive search hits the indexers and can be slow
        return self._req("GET", "/release", params=params, timeout=180) or []

    def grab(self, release):
        return self.post("/release", {"guid": release["guid"], "indexerId": release["indexerId"]}, timeout=120)

    def command(self, name, **body):
        return self.post("/command", {"name": name, **body})

    def command_status(self, cid):
        return self.get(f"/command/{int(cid)}") or {}

    def root_folders(self):
        return self.get("/rootfolder") or []

    def languages(self):
        """[{id, name}] as Sonarr/Radarr name them (English = 1 in both)."""
        return self.get("/language") or []

    def quality_definitions(self):
        return self.get("/qualitydefinition") or []

    def manual_import_scan(self, folder, item_id):
        """What Manual Import would show for a folder: files not yet linked, with Sonarr/Radarr's match and reasons."""
        key = "seriesId" if self.app == "sonarr" else "movieId"
        return self._req("GET", "/manualimport", params={"folder": folder, key: item_id,
                                                        "filterExistingFiles": "true"}, timeout=120) or []

    # custom formats (Sonarr v4+, Radarr v3+)
    def custom_formats(self):
        return self.get("/customformat") or []

    def custom_format_schema(self):
        return self.get("/customformat/schema") or []

    def profiles_full(self):
        return self.get("/qualityprofile") or []

    def queue(self):
        data = self.get("/queue", page=1, pageSize=500, includeUnknownSeriesItems="false",
                        includeUnknownMovieItems="false") or {}
        return data.get("records", []) if isinstance(data, dict) else data

    def remove_from_queue(self, qid, blocklist=False):
        """Remove from the download client (optionally blocklisting it) without Sonarr/Radarr searching again."""
        return self._req("DELETE", f"/queue/{qid}", params={"removeFromClient": "true",
                                                              "blocklist": "true" if blocklist else "false",
                                                              "skipRedownload": "true"})


class Sonarr(ArrClient):
    app = "sonarr"

    def items(self):
        return self.get("/series") or []

    def item(self, sid):
        return self.get(f"/series/{sid}")

    def files(self, sid):
        return self.get("/episodefile", seriesId=sid) or []

    def episodes(self, sid):
        return self.get("/episode", seriesId=sid) or []

    def history(self, sid):
        return self.get("/history/series", seriesId=sid) or []

    def file(self, file_id):
        return self.get(f"/episodefile/{int(file_id)}")

    def delete_file(self, file_id):
        return self.delete(f"/episodefile/{file_id}")

    def monitor(self, episode_ids, monitored=True):
        return self.put("/episode/monitor", {"episodeIds": list(episode_ids), "monitored": monitored})

    def search(self, episode_ids):
        return self.command("EpisodeSearch", episodeIds=list(episode_ids))

    def rescan(self, sid):
        return self.command("RescanSeries", seriesId=sid)


class Radarr(ArrClient):
    app = "radarr"

    def items(self):
        return self.get("/movie") or []

    def item(self, mid):
        return self.get(f"/movie/{mid}")

    def files(self, mid):
        return self.get("/moviefile", movieId=mid) or []

    def history(self, mid):
        return self.get("/history/movie", movieId=mid) or []

    def file(self, file_id):
        return self.get(f"/moviefile/{int(file_id)}")

    def delete_file(self, file_id):
        return self.delete(f"/moviefile/{file_id}")

    def monitor(self, movie_ids, monitored=True):
        return self.put("/movie/editor", {"movieIds": list(movie_ids), "monitored": monitored})

    def search(self, movie_ids):
        return self.command("MoviesSearch", movieIds=list(movie_ids))

    def rescan(self, mid):
        return self.command("RescanMovie", movieId=mid)


def client(app, url=None, api_key=None):
    return {"sonarr": Sonarr, "radarr": Radarr}[app](url, api_key)


def configured_apps():
    return [a for a in ("sonarr", "radarr") if client(a).configured]
