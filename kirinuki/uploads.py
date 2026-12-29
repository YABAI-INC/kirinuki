"""Uploads that survive a dropped connection. The browser says what is coming, sends it in pieces, and after any break asks how much
has arrived and carries on from there, also after a reload or a restart of the server.

Pieces are appended to data/arriving/<id>.part, whose size is the only record of how far an upload has come. Unfinished uploads
count towards a person's space and are dropped after a week without news."""
import asyncio
import errno
import hashlib
import json
import os
import re
import secrets
import shutil
import time
from pathlib import Path

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from . import auth, config, files, jobs, library, media
from .db import one, rows, run
from .ops import log

api = APIRouter(prefix="/api/uploads")
User = Depends(auth.current)
KEEP_DAYS, MOST, PIECE = 7, 200, 64 << 20
_turn, _locks = {}, {}  # who may write to an upload: always the newest request, as an older one may be a dead connection


def part(uid):
    return config.DATA / "arriving" / f"{uid}.part"


def _at(uid):
    try:
        return part(uid).stat().st_size
    except FileNotFoundError:
        return 0


def _mine(uid, u):
    r = one("SELECT * FROM uploads WHERE id=? AND user_id=?", uid, u["id"])
    if not r:
        raise HTTPException(404, "This upload no longer exists. Start it again.")
    return dict(r)


def drop(uid):
    run("DELETE FROM uploads WHERE id=?", uid)
    part(uid).unlink(missing_ok=True)
    _turn.pop(uid, None)
    _locks.pop(uid, None)


def fingerprint(path):
    """The size, and one megabyte each from the start, middle and end. The browser works out the same."""
    size, mb = os.path.getsize(path), 1 << 20
    h = hashlib.sha256(f"{size}\n".encode())
    with open(path, "rb") as f:
        for at in (0, size // 2, max(0, size - mb)) if size > 3 * mb else (None,):
            if at is not None:
                f.seek(at)
            h.update(f.read(mb if at is not None else -1))
    return "s:" + h.hexdigest()


def unfinished(uid):
    return [dict(r, at=_at(r["id"])) for r in rows("SELECT id,name,size,folder_id,collection,created FROM uploads WHERE user_id=? ORDER BY created", uid)]


def _room(u, need):
    used, limit = library.usage(u)
    coming = one("SELECT coalesce(sum(size),0) n FROM uploads WHERE user_id=?", u["id"])["n"]
    if limit is not None and used + coming + need > limit:
        raise HTTPException(413, f"This exceeds your quota of {limit / 1e9:.0f} GB. Remove videos, or ask an administrator for a larger quota.")
    left = sum(r["size"] - _at(r["id"]) for r in rows("SELECT id,size FROM uploads"))
    free = shutil.disk_usage(config.DATA).free if library.in_bucket() or not library.uploads_ready() else min(shutil.disk_usage(p).free for p in (config.DATA, library.disk_root()) if p.exists())
    if free < left + need + 2e9:
        raise HTTPException(507, "Not enough disk space on the server")


@api.get("")
def mine(u=User):
    return unfinished(u["id"])


@api.post("")
def begin(name: str = Body(), size: int = Body(gt=0, lt=1 << 50), collection: str = Body(""), folder: int = Body(0), opts: dict = Body({}),
          mark: str = Body("", max_length=400), u=User):
    """`folder` is one of the person's linked folders, or 0 for their own uploads; `collection` the folder below it. `mark` recognises
    the same file again. Returns where to carry on, or the video if they have this file already."""
    name = re.sub(r'[\x00-\x1f/\\:*?"<>|]', "_", Path(name).name)[-180:].lstrip(".")
    if Path(name).suffix.lower() not in config.MEDIA_EXT:
        raise HTTPException(400, "That file type is not supported")
    try:
        o = library.options(opts)
    except (ValueError, TypeError):
        raise HTTPException(400, "The upload's options could not be read")
    if not folder:
        o = library.for_uploads(o, opts, u)
    base = files.Root(folder, u).writable()
    rel = base.rel(base.at(collection)) if folder else files.clean_rel(collection)
    if not folder and mark.startswith("s:") and (v := one("SELECT id,name,collection FROM videos WHERE user_id=? AND mark=? AND folder_id IS NULL AND missing=0", u["id"], mark)):
        return dict(have=dict(v))
    old = mark and one("SELECT id FROM uploads WHERE user_id=? AND mark=? AND size=?", u["id"], mark, size)
    if old:  # possibly to another folder this time
        run("UPDATE uploads SET name=?,folder_id=?,collection=?,opts=?,seen=? WHERE id=?", name, folder or None, rel, json.dumps(o), time.time(), old["id"])
        return dict(id=old["id"], at=_at(old["id"]))
    if one("SELECT count(*) n FROM uploads WHERE user_id=?", u["id"])["n"] >= MOST:
        raise HTTPException(409, f"You have {MOST} unfinished uploads. Finish or discard some first.")
    _room(u, size)
    uid = secrets.token_hex(12)
    part(uid).parent.mkdir(parents=True, exist_ok=True)
    run("INSERT INTO uploads(id,user_id,name,size,folder_id,collection,opts,mark) VALUES(?,?,?,?,?,?,?,?)", uid, u["id"], name, size, folder or None, rel, json.dumps(o), mark)
    return dict(id=uid, at=0)


@api.get("/{uid}")
def state(uid: str, u=User):
    r = _mine(uid, u)
    return dict(id=uid, at=_at(uid), size=r["size"])


@api.patch("/{uid}")
async def piece(uid: str, request: Request, at: int, u=User):
    """Add the bytes from `at` on. Whatever arrives is kept, also when the connection breaks halfway."""
    r = await run_in_threadpool(_mine, uid, u)
    run_ = _turn[uid] = object()
    lock, got, held = _locks.setdefault(uid, asyncio.Lock()), at, bytearray()

    def add(data):
        with open(part(uid), "ab") as f:
            f.write(data)

    async def put():
        nonlocal got
        async with lock:
            if _turn.get(uid) is not run_:
                raise HTTPException(409, "This file is already being uploaded from another window")
            try:
                await run_in_threadpool(add, bytes(held))
            except OSError as e:
                raise HTTPException(507, f"The server could not store this: {e.strerror or e}")
            got += len(held)
            held.clear()

    async with lock:
        if _at(uid) != at:
            raise HTTPException(409, "Upload offset mismatch")
    try:
        async for chunk in request.stream():
            held += chunk
            if got + len(held) > r["size"] or got + len(held) - at > PIECE:
                raise HTTPException(400, "More data was received than announced")
            if len(held) >= 1 << 20:
                await put()
    except ClientDisconnect:
        pass
    if held:
        await put()
    await run_in_threadpool(run, "UPDATE uploads SET seen=? WHERE id=?", time.time(), uid)
    return dict(at=got)


@api.post("/{uid}/finish")
def finish(uid: str, u=User):
    """Check the whole file and give it its place. Can be asked again if, say, a network folder was away."""
    r = _mine(uid, u)
    if not run("UPDATE uploads SET seen=-1 WHERE id=? AND seen>=0", uid).rowcount:
        raise HTTPException(409, "This upload is already being finalized")
    done, p = False, part(uid)
    try:
        if _at(uid) != r["size"]:
            raise HTTPException(409, "The upload is not complete")
        base = files.Root(r["folder_id"] or 0, u).writable()
        mark = fingerprint(p)
        if r["mark"].startswith("s:") and r["mark"] != mark:
            done = True
            raise HTTPException(400, "This is not the same file as the one that was started. Upload it again.")
        if not base.id and (v := one("SELECT id,name,collection FROM videos WHERE user_id=? AND mark=? AND folder_id IS NULL AND missing=0", u["id"], mark)):
            done = True
            return dict(id=v["id"], have=dict(v))
        try:
            info = media.probe(p, r["name"])
        except ValueError as e:
            log.info("Refused an upload: %s", e)
            done = True
            raise HTTPException(400, "This file could not be read as a video or photo")
        with files.alone(base, wait=60):
            base = files.Root(r["folder_id"] or 0, u).writable()  # uploads may have moved to other storage meanwhile
            try:
                dst = _settle(p, base, r["collection"], r["name"])
            except OSError as e:
                raise HTTPException(409, f"The file could not be saved there: {e.strerror or e}")
            vid = library.add_video(u["id"], dst, json.loads(r["opts"]), base.key, r["collection"], info=info)
        if not base.id:
            run("UPDATE videos SET mark=? WHERE id=?", mark, vid)
        done = True
    finally:
        if done:
            drop(uid)
        else:
            run("UPDATE uploads SET seen=? WHERE id=?", time.time(), uid)
    jobs.wake()
    return dict(id=vid)


@api.delete("/{uid}")
def discard(uid: str, u=User):
    _mine(uid, u)
    drop(uid)


def _settle(p, base, rel, name):
    """Give a finished upload its name, or the next free one. Neither way of placing it replaces a file that exists."""
    first = dst = base.at(rel) / name
    dst.parent.mkdir(parents=True, exist_ok=True)
    n = 1
    while True:
        try:
            try:
                os.link(p, dst)
            except OSError as e:
                if e.errno not in (errno.EXDEV, errno.EPERM, errno.ENOTSUP, errno.ENOSYS, errno.EMLINK):
                    raise
                files.copy_file(p, dst)  # another drive, or a service without links
            return dst
        except FileExistsError:
            n += 1
            dst = first.with_name(f"{first.stem} ({n}){first.suffix}")


def tidy(starting=False):
    if starting:
        run("UPDATE uploads SET seen=? WHERE seen<0", time.time())  # the app stopped while finishing them
    for r in rows("SELECT id FROM uploads WHERE seen BETWEEN 0 AND ?", time.time() - KEEP_DAYS * 86400):
        drop(r["id"])
    known = {r["id"] for r in rows("SELECT id FROM uploads")}
    for f in (config.DATA / "arriving").glob("*.part"):
        if f.stem not in known and time.time() - f.stat().st_mtime > 3600:
            f.unlink(missing_ok=True)
