"""Work done on other machines. An admin makes a key for each one; `python -m kirinuki worker --server URL` there asks for work,
fetches the video, and sends back what it made. A machine that falls silent loses its job to another after a minute and a half.

A key can fetch any video that has work waiting, whoever it belongs to, so it is for machines the operator controls."""
import base64
import io
import json
import secrets
import time
from pathlib import Path
from typing import Literal

import numpy as np
from fastapi import APIRouter, Body, Depends, Header, HTTPException, Request
from fastapi.responses import FileResponse, Response
from starlette.concurrency import run_in_threadpool

from . import auth, config, jobs, library, media, models, people, settings
from .db import one, rows, run
from .ops import record

api = APIRouter(prefix="/api")
Admin = Depends(auth.admin)
KINDS = ("glance", "visual", "speech", "people", "screen", "compress", "subtitles")


def _machine(authorization: str = Header("")):
    r = one("SELECT * FROM workers WHERE token=? AND active=1", auth.digest(authorization.removeprefix("Bearer ")))
    if not r:
        raise HTTPException(401, "The key of this worker is not valid. Create a new one under Admin, Hardware.")
    if time.time() - (r["seen"] or 0) > 5:
        run("UPDATE workers SET seen=? WHERE id=?", time.time(), r["id"])
    return dict(r)


Machine = Depends(_machine)


def _held(jid, w):
    j = one("SELECT * FROM jobs WHERE id=? AND worker=? AND status='running'", jid, w["id"])
    if not j:
        raise HTTPException(410, "This task has been reassigned")
    run("UPDATE jobs SET lease=? WHERE id=?", time.time() + jobs.LEASE, jid)
    return dict(j)


def _same(w, version, about):
    if version != config.VERSION:
        raise HTTPException(426, f"This machine has Kirinuki {version[:20]}, the server {config.VERSION}. Install the same version.")
    if about != w["detail"]:
        run("UPDATE workers SET detail=? WHERE id=?", about[:200], w["id"])


@api.post("/work/waiting")
def waiting(version: str = Body(), about: str = Body(""), w=Machine):
    _same(w, version, about)
    return dict(waiting=0 if jobs.paused() else one(f"SELECT count(*) n FROM jobs WHERE status='queued' AND {jobs.REACHABLE}")["n"])


@api.post("/work/claim")
def claim(kinds: list[str] = Body(), version: str = Body(), about: str = Body(""), w=Machine):
    _same(w, version, about)
    j = jobs.claim([k for k in kinds if k in KINDS] or ["none"], w["id"])
    if not j:
        return None
    v = one("SELECT * FROM videos WHERE id=?", j["video_id"])
    try:
        if j["kind"] == "compress":
            library.second_copy(Path(v["path"]))
        size = Path(v["path"]).stat()
    except (OSError, RuntimeError) as e:
        for x in (j, *j["mates"]):
            jobs.finish(x["id"], "error", str(e)[:300], 0)
        return None
    mates = [dict(id=m["id"], kind=m["kind"], opts=m["opts"], video_id=v["id"]) for m in j["mates"]]
    sub = one("SELECT opts FROM jobs WHERE video_id=? AND kind='subtitles' AND status='queued'", v["id"]) if j["kind"] == "visual" else None
    return dict(job=dict(id=j["id"], kind=j["kind"], opts=j["opts"], video_id=v["id"], engine=models.engine(), lanes=settings.get("lanes"), mates=mates, subtitles=sub and json.loads(sub["opts"])),
                video=dict(id=v["id"], info=v["info"], size=size.st_size, mtime=size.st_mtime, ext=Path(v["path"]).suffix.lower()))


@api.get("/work/{jid}/file")
def fetch(jid: int, w=Machine):
    v = one("SELECT path FROM videos WHERE id=?", _held(jid, w)["video_id"])
    if not Path(v["path"]).is_file():
        raise HTTPException(404, "File not found")
    return FileResponse(v["path"])


@api.post("/work/{jid}/beat")
def beat(jid: int, progress: float = Body(embed=True, ge=0, le=1), w=Machine):
    j = _held(jid, w)
    run("UPDATE jobs SET progress=? WHERE id=?", progress, jid)
    return dict(stop=bool(j["stop"]))


async def _body(request, most):
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > most:
            raise HTTPException(413, "The result is larger than expected")
    return bytes(data)


@api.post("/work/{jid}/visual")
async def visual(jid: int, request: Request, w=Machine):
    data = await _body(request, 256 << 20)

    def save():
        j = _held(jid, w)
        if j["kind"] not in ("visual", "glance"):
            raise HTTPException(400, "The result does not match the task type")
        try:
            with np.load(io.BytesIO(data), allow_pickle=False) as z:
                r = {k: z[k] for k in ("shots", "times", "shot_id", "codes")}
            n, m = len(r["shots"]), len(r["times"])
            good = r["shots"].shape == (n, 2) and r["shots"].dtype == r["times"].dtype == np.float32 and r["shot_id"].dtype == np.uint32 \
                and r["codes"].dtype == np.uint8 and r["times"].shape == r["shot_id"].shape == (m,) and r["codes"].ndim == 2 and len(r["codes"]) == m \
                and (m == 0 or r["shot_id"].max() < n)
        except (ValueError, KeyError, OSError, IndexError):
            good = False
        if not good:
            raise HTTPException(400, "The result could not be read")
        library.save_visual(j["video_id"], r, j["kind"] == "glance")
    await run_in_threadpool(save)


@api.get("/work/{jid}/shots")
def shots(jid: int, w=Machine):
    r = one("SELECT shots,codes,shot_id FROM visual WHERE video_id=?", _held(jid, w)["video_id"])
    if not r:
        raise HTTPException(409, "The visuals of this video must be indexed first")
    out = io.BytesIO()
    np.savez(out, shots=np.frombuffer(r["shots"], np.float32).reshape(-1, 2), codes=np.frombuffer(r["codes"], np.uint8).reshape(len(r["shot_id"]) // 4, -1), shot_id=np.frombuffer(r["shot_id"], np.uint32))
    return Response(out.getvalue(), media_type="application/octet-stream")


def _webp(text):
    """A small picture from another machine, made anew here, so that nothing but a picture can arrive this way"""
    from PIL import Image
    try:
        with Image.open(io.BytesIO(base64.b64decode(text[:100_000], validate=True)), formats=["WEBP"]) as im:
            if max(im.size) > 512:
                raise ValueError
            out = io.BytesIO()
            im.convert("RGB").save(out, "WEBP", quality=80)
            return out.getvalue()
    except (ValueError, OSError):
        return None


@api.post("/work/{jid}/people")
def faces(jid: int, found: list[tuple[float, Literal["real", "drawn"], list[float], float, list[float], str]] = Body(embed=True, max_length=50_000), w=Machine):
    j = _held(jid, w)
    if j["kind"] != "people" or any(len(f[2]) != 4 or len(f[4]) != {"real": 128, "drawn": 768}[f[1]] for f in found):
        raise HTTPException(400, "The result does not match the task type")
    people.save(j["video_id"], [(t, k, np.array(b), s, np.array(v, np.float32), _webp(p)) for t, k, b, s, v, p in found])


@api.post("/work/{jid}/lines")
def lines(jid: int, source: str = Body(), extra: bool = Body(False), lines: list[tuple[float, float, str, str | None]] = Body(max_length=200_000), w=Machine):
    j = _held(jid, w)
    if source != (j["kind"] if j["kind"] in ("speech", "screen") else "subtitles") or j["kind"] == "compress" or extra != (j["kind"] == "visual"):
        raise HTTPException(400, "The result does not match the task type")
    jobs.save_lines(j, source, lines, extra)


def _part(jid):
    return config.DATA / "arriving" / f"work-{jid}.part"


@api.patch("/work/{jid}/video")
async def piece(jid: int, at: int, request: Request, w=Machine):
    data = await _body(request, 32 << 20)

    def add():
        if _held(jid, w)["kind"] != "compress":
            raise HTTPException(400, "The result does not match the task type")
        p = _part(jid)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "wb" if at == 0 else "r+b") as f:  # a piece whose answer got lost is simply written again
            if f.seek(0, 2) < at:
                raise HTTPException(409, "Part of the result is missing")
            f.seek(at)
            f.write(data)
            f.truncate()
        return dict(at=at + len(data))
    return await run_in_threadpool(add)


@api.post("/work/{jid}/swap")
def swap(jid: int, size: int = Body(embed=True), w=Machine):
    j, p = _held(jid, w), _part(jid)
    v = one("SELECT * FROM videos WHERE id=?", j["video_id"])
    try:
        if j["kind"] != "compress" or not p.exists() or p.stat().st_size != size:
            raise HTTPException(409, "The compressed file was received incomplete")
        old, new = json.loads(v["info"]), media.probe(p)
        if abs(new["duration"] - old["duration"]) > 1 or any(len(new[k]) != len(old[k]) for k in ("audio", "subs")):
            raise HTTPException(400, "The compressed file does not match the original")
        library.swap(v, p)
    except (RuntimeError, ValueError, OSError) as e:
        raise HTTPException(409, str(e)[:300])
    finally:
        p.unlink(missing_ok=True)


@api.post("/work/{jid}/done")
def done(jid: int, status: str = Body(), message: str = Body("", max_length=1000), seconds: float = Body(0), w=Machine):
    _held(jid, w)
    if status not in ("done", "error", "cancelled", "queued"):
        raise HTTPException(400, "Unknown result")
    _part(jid).unlink(missing_ok=True)
    jobs.finish(jid, status, message[:300], seconds)
    jobs.wake()


# ---- for the admin
@api.get("/workers")
def machines(u=Admin):
    return [dict(r, online=time.time() - (r["seen"] or 0) < 45) for r in rows(
        "SELECT w.id,w.name,w.created,w.seen,w.detail,(SELECT count(*) FROM jobs WHERE worker=w.id AND status='running') busy FROM workers w WHERE active=1 ORDER BY w.id")]


@api.post("/workers")
def add(request: Request, name: str = Body(embed=True, min_length=1, max_length=60), u=Admin):
    """The key is shown once. Only its fingerprint is stored."""
    key = "kw_" + secrets.token_urlsafe(32)
    run("INSERT INTO workers(name,token) VALUES(?,?)", name.strip() or "Machine", auth.digest(key))
    record(u, "Added a worker", name.strip(), auth.address(request))
    return dict(key=key, server=auth.base_url(request))


@api.delete("/workers/{wid}")
def remove(wid: int, request: Request, u=Admin):
    r = one("SELECT name FROM workers WHERE id=?", wid)
    if r:
        run("UPDATE jobs SET lease=0 WHERE worker=? AND status='running'", wid)
        run("UPDATE workers SET active=0, token=token||id WHERE id=?", wid)
        record(u, "Removed a worker", r["name"], auth.address(request))
        jobs.wake()
