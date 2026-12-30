import json
import logging
import os
import secrets
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote, urlsplit

from fastapi import Body, Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from starlette.concurrency import run_in_threadpool
from starlette.routing import Route

from . import accounts, admin, agent, auth, bins, bucket, care, clips, config, editors, exports, files, hw, jobs, library, local, machines, models, news, ops, panel, people, play, remote, review, search, storage, sync, update, uploads, watch as watching
from .agent import video
from .db import db, one, rows, run, tx
from .ops import log, record

User, Admin, Helper = Depends(auth.current), Depends(auth.admin), Depends(auth.helper)


@asynccontextmanager
async def life(app):
    ops.start_log()
    log.info("Kirinuki %s is starting", config.VERSION)
    jobs.recover()
    run("UPDATE jobs SET status='queued' WHERE status='held'")  # the app stopped while files were being moved
    files.settle_uploads()
    files.settle_rights()
    if n := library.renew():
        log.info("%s videos are indexed again, for the network this version searches with", n)
    uploads.tidy(starting=True)
    storage.manager = storage.Manager()
    storage.manager.start()
    app.state.supervisor = jobs.Supervisor()
    app.state.supervisor.start()
    stop = threading.Event()
    play.players.stop = stop
    work = [lambda: ops.upkeep(stop)]
    if os.environ.get("KIRINUKI_WARM", "1") == "1":
        work += [lambda: (models.embed_text("warm up"), search.warm()), hw.state]  # a new driver is checked now, not on the first click
    for f in work:
        threading.Thread(target=f, daemon=True).start()
    threading.Thread(target=update.tidy, daemon=True).start()
    watching.Watcher(stop).start()
    watch = threading.Thread(target=play.players.look, daemon=True)
    watch.start()
    async with remote.running():
        await local.begin(app)
        yield
        await local.second.stop()
    stop.set()
    await run_in_threadpool(watch.join, 10)
    app.state.supervisor.stop.set()
    storage.manager.stop.set()
    storage.manager.wake.set()
    jobs.wake()
    await run_in_threadpool(app.state.supervisor.join, 25)
    await run_in_threadpool(storage.manager.join, 20)
    log.info("Kirinuki has stopped")


def _hosts():
    known = {"localhost", "127.0.0.1", *filter(None, os.environ.get("KIRINUKI_HOSTS", "").split(","))}
    return sorted(known | ({urlsplit(config.URL).hostname} if config.URL else set()))


HOSTS = _hosts()
app = FastAPI(title="Kirinuki", lifespan=life, docs_url=None, redoc_url=None, openapi_url=None)
SAFE = {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
        "Cross-Origin-Resource-Policy": "same-origin", "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
        "Content-Security-Policy": "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
                                   "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"}
if config.URL.startswith("https:"):
    SAFE["Strict-Transport-Security"] = "max-age=31536000"


@app.middleware("http")
async def around(request: Request, call_next):
    """Refuse requests other sites could send, note failures and slow answers, and set safe headers on every answer."""
    path, t = request.url.path, time.monotonic()
    local.touch()
    # A custom header cannot be sent cross-site without a CORS preflight, which we never approve. /mcp takes only keys.
    if (request.url.hostname or "").lower() not in HOSTS and not local.known_host((request.url.hostname or "").lower()):
        r = PlainTextResponse("Invalid host header", 400)  # another site whose name was pointed at this computer
    elif request.method not in ("GET", "HEAD") and path != "/mcp" and request.headers.get("x-kirinuki") != "1":
        r = JSONResponse({"detail": "Missing request header"}, 403)
    else:
        try:
            r = await call_next(request)
        except Exception:
            ref = secrets.token_hex(4)
            log.exception("%s %s failed, reference %s", request.method, path, ref)
            r = JSONResponse({"detail": f"Something went wrong. Reference {ref}, which an admin can find in the log."}, 500)
    took = time.monotonic() - t
    if r.status_code >= 500 or took > 10 and not path.startswith(("/api/premiere/next", "/api/uploads")):
        log.log(logging.WARNING, "%s %s answered %s in %.1f s", request.method, path, r.status_code, took)
    for k, v in SAFE.items():
        r.headers.setdefault(k, v)
    if path.startswith("/api/"):
        r.headers.setdefault("Cache-Control", "no-store")
    return r


@app.exception_handler(RequestValidationError)
async def unreadable(request, e):
    """One sentence people can read, in the same shape as every other error."""
    x = e.errors()[0]
    where = " ".join(str(p) for p in x["loc"][1:]) or "request"
    return JSONResponse({"detail": f"{where}: {x['msg'][:1].lower()}{x['msg'][1:]}"}, 400)


for part in (accounts, admin, agent, bins, editors, exports, bucket, care, files, local, machines, news, people, play, review, storage, sync, uploads):
    app.include_router(part.api)
app.router.routes.append(Route("/mcp", remote.Door()))


@app.get("/api/health")
def health(request: Request):
    """For a monitor: 200 while the database answers and the job supervisor runs."""
    one("SELECT 1")
    ok = request.app.state.supervisor.is_alive()
    return JSONResponse(dict(ok=ok, version=config.VERSION), 200 if ok else 503)


@app.get("/api/hardware")
def hardware(u=User):
    return hw.report()


@app.get("/api/premiere/panel.zip")
def premiere_panel(request: Request, u=User):
    return Response(panel.package(auth.base_url(request)), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="Kirinuki for Premiere.zip"'})


# ---- library
@app.get("/api/videos")
def videos(u=Helper):
    state = {}
    for j in rows("SELECT j.id,j.video_id,kind,status,progress,message,seconds FROM jobs j JOIN videos v ON v.id=j.video_id "
                  "WHERE v.user_id=?", u["id"]):
        state.setdefault(j["video_id"], {})[j["kind"]] = j
    out = rows("SELECT id,name,collection,path,duration,size,width,height,codec,added,folder_id,info,missing,"
               "visual_at IS NOT NULL visual, faces_at IS NOT NULL people,"
               "(SELECT count(*) FROM lines WHERE video_id=videos.id AND source='subtitles') subtitles,"
               "(SELECT count(*) FROM lines WHERE video_id=videos.id AND source='speech') speech,"
               "(SELECT count(*) FROM lines WHERE video_id=videos.id AND source='screen') screen "
               "FROM videos WHERE user_id=? ORDER BY collection, name", u["id"])
    tags = {}
    for t in rows("SELECT t.video_id,t.name FROM tags t JOIN videos v ON v.id=t.video_id WHERE v.user_id=? ORDER BY t.name", u["id"]):
        tags.setdefault(t["video_id"], []).append(t["name"])
    for v in out:
        info, v["file"] = json.loads(v.pop("info")), os.path.basename(v.pop("path"))
        v.update(jobs=state.get(v["id"], {}), audio=info["audio"], subs=info["subs"], tags=tags.get(v["id"], []))
    return out


@app.post("/api/videos/tags")
def tag(videos: list[int] = Body(max_length=100_000), add: list[str] = Body([], max_length=50), remove: list[str] = Body([], max_length=50), u=User):
    """Words of the user's own on videos, to narrow a search by"""
    mine = [r["id"] for r in rows("SELECT id FROM videos WHERE user_id=? AND id IN(SELECT value FROM json_each(?))", u["id"], json.dumps(videos))]
    new = [t for t in dict.fromkeys(" ".join(t.replace(",", " ").split())[:60] for t in add) if t]
    with tx():
        db().executemany("INSERT OR IGNORE INTO tags(video_id,name) VALUES(?,?)", [(v, t) for v in mine for t in new])
        db().executemany("DELETE FROM tags WHERE video_id=? AND name=?", [(v, t) for v in mine for t in remove])


@app.patch("/api/videos/{vid}")
def edit(vid: int, name: str | None = Body(None), collection: str | None = Body(None), u=User):
    """Change what a video is called in the app, or move it to another folder below the same root."""
    v = video(vid, u)
    if name and name.strip():
        run("UPDATE videos SET name=? WHERE id=?", name.strip()[:300], vid)
    if collection is not None and (rel := files.clean_rel(collection)) != v["collection"]:
        root = files.Root(v["folder_id"] or 0, u).writable()
        root.at(rel).mkdir(parents=True, exist_ok=True)
        files.move([dict(root=root.id, path=root.rel(v["path"]))], root.id, rel, u)


@app.delete("/api/videos/{vid}")
def remove(vid: int, u=User):
    v = video(vid, u)
    for j in rows("SELECT id FROM jobs WHERE video_id=? AND status='running'", vid):
        jobs.cancel(j["id"])
    run("DELETE FROM videos WHERE id=?", vid)
    if v["folder_id"] is None:  # uploads belong to the app; linked files are never deleted
        library.gone(v["path"])
        Path(v["path"]).unlink(missing_ok=True)


@app.post("/api/reindex")
def reindex(videos: list[int] = Body(), kinds: list[str] = Body(), opts: dict = Body({}), u=User):
    o = library.as_allowed(library.options(opts), opts, u)
    o.update({k: True for k in kinds if k in ("visual", "subtitles", "screen", "compress")})
    if "speech" in kinds:
        o["speech"] = "always"
    if "compress" in kinds and not u["admin"] and not (library.may_compress(u) and all(video(i, u)["folder_id"] is None for i in videos)):
        raise HTTPException(403, "Only administrators can compress linked files" if library.may_compress(u) else "Only administrators can change compression")
    for i in videos:
        video(i, u)
        library.enqueue(i, o, [k for k in kinds if k in library.KINDS])
    jobs.wake()


@app.get("/api/folders")
def folders(u=User):
    return rows("SELECT id,path,opts,watch,(SELECT count(*) FROM videos WHERE folder_id=folders.id) videos FROM folders WHERE user_id=? AND connection_id IS NULL", u["id"])


@app.post("/api/folders")
def link(path: str = Body(), opts: dict = Body({}), u=Admin):
    p = files.local_path(path)
    files.may_link(p)
    fid = run("INSERT INTO folders(user_id,path,opts) VALUES(?,?,?)", u["id"], str(p), json.dumps(library.as_allowed(library.options(opts), opts, u))).lastrowid
    return rescan(fid, u)


@app.post("/api/folders/{fid}/scan")
def rescan(fid: int, u=User):
    f = one("SELECT connection_id FROM folders WHERE id=? AND user_id=?", fid, u["id"])
    if fid and not f:
        raise HTTPException(404, "Folder not found")
    files._dirs.pop((u["id"], fid), None)
    if f and f["connection_id"]:
        return dict(id=fid, task=storage.look(fid, u))
    try:
        with files.alone(files.Root(fid, u)):
            r = library.scan(fid or None, user_id=u["id"])
    except FileNotFoundError as e:
        raise HTTPException(400, str(e))
    jobs.wake()
    return dict(id=fid, **r)


@app.delete("/api/folders/{fid}")
def unlink(fid: int, u=User):
    for s in rows("SELECT id FROM syncs WHERE folder_id=? AND user_id=?", fid, u["id"]):
        sync.stop(s["id"], wait=True)
    run("DELETE FROM folders WHERE id=? AND user_id=?", fid, u["id"])
    storage.manager.wake.set()


# ---- jobs
@app.get("/api/jobs")
def queue(u=User):
    count = {r["status"]: r["n"] for r in rows("SELECT status,count(*) n FROM jobs j JOIN videos v ON v.id=j.video_id "
                                              "WHERE v.user_id=? GROUP BY status", u["id"])}
    # The switch is for everybody's work, so an admin has to know whether anybody has any
    waiting = one("SELECT count(*) n FROM jobs WHERE status IN('queued','running')")["n"] if u["admin"] else 0
    listed = rows(
        "SELECT j.*,v.name FROM jobs j JOIN videos v ON v.id=j.video_id WHERE v.user_id=? "
        "ORDER BY CASE status WHEN 'running' THEN 0 WHEN 'queued' THEN 1 WHEN 'error' THEN 2 ELSE 3 END, "
        "status='queued' AND kind='compress', status='queued' AND kind IN('people','screen'), status='queued' AND kind<>'glance', "  # the order they are taken in
        "CASE WHEN status='queued' THEN j.created ELSE 0 END, CASE WHEN status='queued' THEN j.id ELSE -j.id END LIMIT 1000", u["id"])
    ahead = jobs.forecast() if count.get("queued") or count.get("running") else {}
    for j in listed:
        left, end, sure = ahead.get(j["id"], (None, 0, 0))
        j.update(left=left, ends=end if sure else None)
    mine = [ahead[r["id"]] for r in jobs.of_user(u["id"], "AND status IN('queued','running')") if r["id"] in ahead] if ahead else []
    # `known`: 2 from what was timed here, 1 partly from how kinds of work usually compare, 0 when some of it is unknown, so it takes at least this long
    return dict(paused=jobs.paused(), pausable=waiting > 0, counts=count, jobs=listed,
                left=max((m[1] for m in mine), default=None), known=min((m[2] for m in mine), default=2))


@app.post("/api/jobs/{action}")
def job_action(action: str, ids: list[int] = Body([], embed=True), u=User):
    if action in ("pause", "resume"):
        if not u["admin"]:
            raise HTTPException(403, "Only administrators can pause the queue")
        if action == "pause" and not one("SELECT 1 FROM jobs WHERE status IN('queued','running')"):
            raise HTTPException(409, "No tasks are running or queued")
        jobs.pause(action == "pause")
        record(u, "Paused the queue" if action == "pause" else "Resumed the queue")
    elif action == "front":
        first = one("SELECT min(created) c FROM jobs WHERE status='queued'")["c"] or 0
        for i in ids:
            run("UPDATE jobs SET created=? WHERE id=? AND status='queued' AND video_id IN(SELECT id FROM videos WHERE user_id=?)",
                first - 1, i, u["id"])
    elif action == "order":  # these jobs swap places among themselves, so nobody else's wait gets longer
        mine = rows("SELECT j.id,j.created FROM jobs j JOIN videos v ON v.id=j.video_id WHERE v.user_id=? AND status='queued' AND j.id IN(SELECT value FROM json_each(?)) ORDER BY j.created,j.id", u["id"], json.dumps(ids))
        have, at = {j["id"] for j in mine}, 0
        with tx():
            for i, j in zip([i for i in dict.fromkeys(ids) if i in have], mine):
                at = max(at + 1e-4, j["created"])
                run("UPDATE jobs SET created=? WHERE id=? AND status='queued'", at, i)
    elif action in ("cancel", "retry"):
        want = ("queued", "running") if action == "cancel" else ("error", "cancelled")
        # Compressing uploads is how the service affords their space, so only those who can choose it can call it off
        fixed = action == "cancel" and not library.may_compress(u)
        if fixed and ids and all(one("SELECT 1 FROM jobs j JOIN videos v ON v.id=j.video_id WHERE j.id=? AND kind='compress' AND folder_id IS NULL AND v.user_id=?", i, u["id"]) for i in ids):
            raise HTTPException(403, "Upload compression cannot be disabled")
        ids = set(ids)
        with tx():
            for j in rows("SELECT j.id,status,kind,folder_id FROM jobs j JOIN videos v ON v.id=j.video_id WHERE v.user_id=?", u["id"]):
                if j["status"] in want and (not ids or j["id"] in ids) and not (fixed and j["kind"] == "compress" and j["folder_id"] is None):
                    if action == "cancel":
                        jobs.cancel(j["id"])
                    else:
                        jobs.retry(j["id"])
    else:
        raise HTTPException(404)
    jobs.wake()


# ---- search and playback
@app.post("/api/search")
def do_search(query: str = Body(""), options: dict = Body({}), like: dict | None = Body(None), picture: str | None = Body(None), face: int | None = Body(None), u=Helper):
    try:
        if like:
            video(int(like["video_id"]), u)
            like = int(like["video_id"]), float(like["time"])
        return search.search(u["id"], query[:500], options, like, picture, face)
    except (KeyError, TypeError, ValueError) as e:
        raise HTTPException(400, f"The search options could not be read: {e}")
    finally:
        search.progress.pop(u["id"], None)


@app.get("/api/search/progress")
def search_progress(u=Helper):
    return search.progress.get(u["id"])


@app.post("/api/search/faces")
def faces_in(picture: str = Body(embed=True), u=Helper):
    """The faces in a picture somebody wants to search with, so that they can choose one"""
    try:
        return [dict(kind=k, box=[round(float(v), 4) for v in box]) for k, box, _ in people.in_picture(search._picture(picture))]
    except ValueError as e:
        raise HTTPException(400, f"The image could not be read: {e}")


@app.get("/api/videos/{vid}/lines")
def lines(vid: int, start: float = 0, end: float = 1e9, u=Helper):
    video(vid, u)
    return search.context(vid, start, end)


@app.get("/api/videos/{vid}/thumb")
def thumb(vid: int, t: float = 0, w: int = 480, u=Helper):
    try:
        return FileResponse(clips.thumb(video(vid, u), t, min(1920, max(64, w // 2 * 2))), headers={"Cache-Control": "private, max-age=86400"})
    except RuntimeError as e:
        if p := one("SELECT picture FROM previews WHERE video_id=? ORDER BY abs(time-?) LIMIT 1", vid, t):  # its file is not here, but a small picture is
            return Response(p["picture"], media_type="image/webp", headers={"Cache-Control": "private, max-age=600"})
        raise HTTPException(500, str(e))


@app.get("/api/videos/{vid}/clip")
def clip(vid: int, start: float, end: float, format: str = "mp4", height: int = 720, audio: int = 0, quality: int = 23,
         download: bool = False, prepare: bool = False, fps: float = 0, loud: bool = False, pattern: str = "", search: str = "", u=Helper):
    v = video(vid, u)
    if v["missing"] and not os.path.exists(v["path"]):
        raise HTTPException(409, "The source file of this video is not available. Upload it, or link the folder that contains it.")
    if format not in clips.EXPORTS:
        raise HTTPException(400, "Unknown format")
    if not 0 < end - start <= 600:
        raise HTTPException(400, "Clips can be up to 10 minutes long")
    args = v, start, end, format, max(0, min(height, 4320)), max(-1, audio), min(45, max(10, quality)), max(0, min(fps, 120)), loud
    if prepare:
        clips.prepare(*args)
        return Response(status_code=204)
    try:
        f = clips.clip(*args)
    except RuntimeError as e:
        raise HTTPException(500, str(e))
    head = {"Cache-Control": "private, max-age=3600"}
    if download:
        fname = exports.named(pattern or "{name} {start}", v, start, end, search=search[:200]) + f.suffix
        head["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(fname)}"
    return FileResponse(f, media_type=clips.EXPORTS[format], headers=head)


DIST = config.ROOT / "web" / "dist"


@app.get("/{path:path}")
def page(path: str):
    if path.startswith("api/"):
        raise HTTPException(404)
    f = (DIST / path).resolve()
    if path and f.is_file() and DIST.resolve() in f.parents:  # built files carry a fingerprint in their name
        return FileResponse(f, headers={"Cache-Control": "public, max-age=31536000, immutable"} if path.startswith("assets/") else None)
    if not (DIST / "index.html").exists():
        raise HTTPException(503, "The web page has not been built yet. Run ./run.sh")
    return FileResponse(DIST / "index.html", headers={"Cache-Control": "no-cache"})
