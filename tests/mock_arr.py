"""A tiny fake Sonarr + Radarr for testing Dubbarr without a real server."""
from fastapi import FastAPI, Request

calls = []


def fresh_state():
    return {
        "series": [
            {"id": 1, "title": "Dan Da Dan", "sortTitle": "dan da dan", "year": 2024, "seriesType": "anime",
             "tags": [1], "genres": ["Anime", "Action"], "rootFolderPath": "/tv/", "qualityProfileId": 1,
             "network": "MBS", "originalLanguage": {"name": "Japanese"}, "monitored": True, "path": "/tv/Dan Da Dan",
             "seasons": [{"seasonNumber": 1}], "statistics": {"episodeFileCount": 3, "episodeCount": 3}},
            {"id": 2, "title": "Some Show", "sortTitle": "some show", "year": 2020, "seriesType": "standard",
             "tags": [], "genres": ["Drama"], "rootFolderPath": "/tv/", "qualityProfileId": 1,
             "network": "HBO", "originalLanguage": {"name": "English"}, "monitored": True, "path": "/tv/Some Show",
             "seasons": [{"seasonNumber": 1}], "statistics": {"episodeFileCount": 0, "episodeCount": 1}},
        ],
        "episodes": [
            {"id": 11, "seriesId": 1, "seasonNumber": 1, "episodeNumber": 1, "episodeFileId": 101},
            {"id": 12, "seriesId": 1, "seasonNumber": 1, "episodeNumber": 2, "episodeFileId": 102},
            {"id": 13, "seriesId": 1, "seasonNumber": 1, "episodeNumber": 3, "episodeFileId": 103},
        ],
        "files": {
            101: {"id": 101, "seriesId": 1, "seasonNumber": 1, "path": "/tv/Dan Da Dan/S01E01.mkv",
                  "sceneName": "Dan.Da.Dan.S01E01.1080p.Dual.Audio-GroupA", "releaseGroup": "GroupA",
                  "mediaInfo": {"audioLanguages": "Japanese/English", "subtitles": "English/Portuguese"}},
            102: {"id": 102, "seriesId": 1, "seasonNumber": 1, "path": "/tv/Dan Da Dan/S01E02.mkv",
                  "sceneName": "Dan.Da.Dan.S01E02.1080p.Dual.Audio-GroupB", "releaseGroup": "GroupB",
                  "mediaInfo": {"audioLanguages": "jpn/por"}},
            103: {"id": 103, "seriesId": 1, "seasonNumber": 1, "path": "/tv/Dan Da Dan/S01E03.mkv",
                  "sceneName": "Dan.Da.Dan.S01E03.1080p-GroupD", "releaseGroup": "GroupD",
                  "mediaInfo": {"audioLanguages": ""}},
        },
        "history": [
            {"id": 501, "episodeId": 12, "eventType": "grabbed", "downloadId": "D1",
             "sourceTitle": "Dan.Da.Dan.S01E02.1080p.Dual.Audio-GroupB", "data": {}},
            {"id": 502, "episodeId": 12, "eventType": "downloadFolderImported", "downloadId": "D1",
             "sourceTitle": "Dan.Da.Dan.S01E02.1080p.Dual.Audio-GroupB",
             "data": {"importedPath": "/tv/Dan Da Dan/S01E02.mkv"}},
        ],
        "releases": {
            12: [
                {"guid": "g-noeng", "indexerId": 1, "title": "Dan.Da.Dan.S01E02.1080p-GroupX",
                 "rejected": True, "rejections": ["Existing file on disk is of equal or higher preference"]},
                {"guid": "g-blocked", "indexerId": 1, "title": "Dan.Da.Dan.S01E02.1080p.Dual.Audio-GroupB",
                 "rejected": True, "rejections": ["Release is blocklisted"]},
                {"guid": "g-dual", "indexerId": 1, "title": "Dan.Da.Dan.S01E02.1080p.Dual.Audio-GroupC",
                 "rejected": True, "rejections": ["Existing file on disk is of equal or higher preference"],
                 "customFormatScore": 10, "qualityWeight": 5},
                {"guid": "g-wrongep", "indexerId": 2, "title": "Dan.Da.Dan.S01E02.1080p.ENGLISH.Dub-GroupW",
                 "rejected": False, "rejections": [], "customFormatScore": 500, "qualityWeight": 9,
                 "mappedSeasonNumber": 1, "mappedEpisodeNumbers": [9]},
                {"guid": "g-engdub", "indexerId": 2, "title": "Dan.Da.Dan.S01E02.1080p.ENG.Dub-GroupE",
                 "rejected": False, "rejections": [], "customFormatScore": 0, "qualityWeight": 5},
                {"guid": "g-frmulti", "indexerId": 2, "title": "Dan.Da.Dan.S01E02.MULTi.1080p.WEB.x264-FW",
                 "rejected": False, "rejections": [], "customFormatScore": 99, "qualityWeight": 9},
                {"guid": "g-multisub", "indexerId": 2, "title": "Dan.Da.Dan.S01E02.1080p.MULTi-SUB-GroupS",
                 "rejected": False, "rejections": [], "customFormatScore": 99, "qualityWeight": 9},
                {"guid": "g-minscore", "indexerId": 2, "title": "Dan.Da.Dan.S01E02.2160p.Dual.Audio-GroupF",
                 "rejected": True, "rejections": ["Custom Formats score 0 is below minimum 50"]},
            ],
        },
        "movies": [
            {"id": 7, "title": "Some Anime Movie", "sortTitle": "some anime movie", "year": 2023, "tags": [1],
             "genres": ["Animation"], "rootFolderPath": "/movies", "qualityProfileId": 1, "studio": "Studio",
             "originalLanguage": {"name": "Japanese"}, "hasFile": True, "monitored": True, "path": "/movies/x"},
        ],
        "moviefiles": {7: [{"id": 700, "movieId": 7, "path": "/movies/x/x.mkv", "sceneName": "Some.Anime.Movie.2023-GroupZ",
                            "releaseGroup": "GroupZ", "mediaInfo": {"audioLanguages": "Japanese"}}]},
        "movie_releases": [],
        "movie_history": [],
    }


S = fresh_state()
app = FastAPI()


def rec(*a):
    calls.append(a)


@app.middleware("http")
async def key(request: Request, call_next):
    if request.headers.get("x-api-key") != "testkey":
        from fastapi.responses import JSONResponse
        return JSONResponse({"error": "unauthorized"}, 401)
    return await call_next(request)


@app.get("/api/v3/system/status")
def status():
    return {"version": "4.0.99"}


@app.get("/api/v3/tag")
def tags():
    return [{"id": 1, "label": "anime"}]


@app.get("/api/v3/qualityprofile")
def qp():
    return [{"id": 1, "name": "Anime 1080p"}]


@app.get("/api/v3/config/downloadclient")
def dc():
    return {"autoRedownloadFailed": True}


@app.get("/api/v3/series")
def series():
    return S["series"]


@app.get("/api/v3/episode")
def episodes(seriesId: int):
    return [e for e in S["episodes"] if e["seriesId"] == seriesId]


@app.get("/api/v3/episodefile")
def episodefiles(seriesId: int):
    return [f for f in S["files"].values() if f["seriesId"] == seriesId]


@app.get("/api/v3/episodefile/{fid}")
def episodefile(fid: int):
    if fid not in S["files"]:
        from fastapi.responses import JSONResponse
        return JSONResponse({"message": "not found"}, 404)
    return S["files"][fid]


@app.delete("/api/v3/episodefile/{fid}")
def del_ef(fid: int):
    rec("delete_episodefile", fid)
    S["files"].pop(fid, None)
    for e in S["episodes"]:
        if e["episodeFileId"] == fid:
            e["episodeFileId"] = 0
    return {}


@app.put("/api/v3/episode/monitor")
async def monitor(request: Request):
    rec("monitor", await request.json())
    return {}


@app.get("/api/v3/history/series")
def hist(seriesId: int):
    return S["history"]


@app.post("/api/v3/history/failed/{hid}")
def failed(hid: int):
    rec("mark_failed", hid)
    return {}


@app.get("/api/v3/release")
def releases(episodeId: int = 0, movieId: int = 0, seriesId: int = 0, seasonNumber: int = -1):
    rec("search", episodeId or movieId or (seriesId, seasonNumber))
    if movieId:
        return S["movie_releases"]
    return S["releases"].get(episodeId, [])


@app.post("/api/v3/release")
async def grab(request: Request):
    rec("grab", (await request.json())["guid"])
    return {}


@app.post("/api/v3/command")
async def command(request: Request):
    rec("command", await request.json())
    return {}


@app.get("/api/v3/mediacover/{iid}/{name}")
def cover(iid: int, name: str):
    from fastapi.responses import Response
    import base64
    # 1x1 grey JPEG
    jpg = base64.b64decode("/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP//////////////////////////////////////////////////////////////////////////////////////wgALCAABAAEBAREA/8QAFBABAAAAAAAAAAAAAAAAAAAAAP/aAAgBAQABPxA=")
    return Response(jpg, media_type="image/jpeg")


QUEUE = []


@app.get("/api/v3/queue")
def queue():
    return {"records": QUEUE}


@app.delete("/api/v3/queue/{qid}")
def dequeue(qid: int, removeFromClient: str = "", blocklist: str = "", skipRedownload: str = ""):
    rec("dequeue", qid, removeFromClient, blocklist, skipRedownload)
    QUEUE[:] = [q for q in QUEUE if q["id"] != qid]
    return {}


@app.get("/api/v3/movie")
def movies():
    return S["movies"]


@app.get("/api/v3/moviefile")
def moviefiles(movieId: int):
    return S["moviefiles"].get(movieId, [])


@app.get("/api/v3/history/movie")
def mhist(movieId: int):
    return S["movie_history"]


@app.put("/api/v3/movie/editor")
async def meditor(request: Request):
    rec("movie_monitor", await request.json())
    return {}
