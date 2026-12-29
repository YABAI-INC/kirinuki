"""Keeping a folder in the tree and a folder on a connection alike.

up: copy to the service.  down: copy from it.  both: two-way, where changes, new names and deletions go in both directions.
Nothing is ever simply overwritten or deleted: the older version goes to the trash folder on its own side."""
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from fastapi import APIRouter, Body, Depends, HTTPException

from . import auth, config, files, jobs, library, storage, system
from .db import one, rows, run
from .ops import log

api = APIRouter(prefix="/api/syncs")
User = Depends(auth.current)
MODES = ("up", "down", "both")
AT_ONCE = 2
_running, _lock = {}, threading.Lock()  # sync id: what it is doing


def busy(sid):
    return sid in _running


def of_user(uid):
    out = rows("SELECT s.*,c.name service,c.kind FROM syncs s JOIN connections c ON c.id=s.connection_id WHERE s.user_id=? ORDER BY s.id", uid)
    for s in out:
        s["folder_id"] = s["folder_id"] or 0
        r = _running.get(s["id"])
        s["running"] = r and {k: r[k] for k in ("done", "total", "files", "state")}
    return out


def _filters(videos_only):
    """In the order rclone tries them. Hidden files, unfinished copies and our own trash never travel."""
    out = ["- .*", "- .*/**", "- *.partial", "- *.part"]
    if videos_only:
        out += [f"+ *{e}" for e in sorted(config.MEDIA_EXT | files.SIDE)] + ["- *"]
    return [x for f in out for x in ("--filter", f)] + ["--ignore-case"]


def _here(top, videos_only):
    ext = config.MEDIA_EXT | files.SIDE
    out = {}
    for d, dirs, names in os.walk(top):
        dirs[:] = [x for x in dirs if not x.startswith(".")]
        for n in names:
            if not n.startswith(".") and (not videos_only or os.path.splitext(n)[1].lower() in ext):
                p = os.path.join(d, n)
                out[os.path.relpath(p, top)] = os.path.getsize(p)
    return out


def _there(s, flt):
    text = storage.call(s["connection_id"], "lsjson", f"s:{s['remote']}", "-R", "--files-only", "--no-modtime", "--no-mimetype", *flt, timeout=900)
    return {f["Path"]: f["Size"] for f in json.loads(text or "[]")}


def _plan(s, u, top):
    """The rclone arguments, after checks that catch an unplugged drive or a full disk before anything is touched."""
    flt, here = _filters(s["videos_only"]), None
    quota = library.usage(u)[1] if not s["folder_id"] else None
    if s["mode"] != "up" and not u["admin"] and not s["videos_only"]:
        raise HTTPException(403, "Only videos can be imported into your uploads")
    known = one("SELECT count(*) n FROM videos WHERE user_id=? AND folder_id IS ? AND substr(path,1,?)=?", u["id"], s["folder_id"], len(str(top)) + 1, f"{top}/")["n"]
    here = _here(top, s["videos_only"])
    if known and not here:
        raise HTTPException(409, "This folder appears empty although it should contain videos. Check that its drive is connected. No changes were made.")
    there = _there(s, flt) if s["deletes"] or quota is not None or s["mode"] == "both" else None
    if s["mode"] != "up" and there is not None:
        new = sum(max(0, n - here.get(p, 0)) for p, n in there.items())
        used = library.usage(u)[0]
        if quota is not None and used + new > quota:
            raise HTTPException(413, f"This exceeds your quota of {quota / 1e9:.0f} GB")
        if _free(top) < new + 2e9:
            raise HTTPException(507, "There is not enough free space for this on the server")
    stamp = f"{time.strftime('%Y%m%d-%H%M%S')}-sync"
    root = one("SELECT path FROM folders WHERE id=?", s["folder_id"])["path"] if s["folder_id"] else str(library.uploads(u["id"]))
    bin_here = str(Path(root) / files.TRASH / stamp / Path(top).relative_to(root))
    share, _, rest = s["remote"].partition("/")  # on a Windows share, moving between shares is copying, so stay in this one
    kind = one("SELECT kind FROM connections WHERE id=?", s["connection_id"])["kind"]
    base, below = (share, rest) if kind in ("smb", "s3") else ("", s["remote"])
    bin_there = "s:" + "/".join(x for x in (base, files.TRASH, stamp, below) if x)
    far, near = f"s:{s['remote']}", str(top)
    common = ["--modify-window", "2s", "--transfers", "3", "--checkers", "6", "--drive-skip-gdocs", "--create-empty-src-dirs", *flt]
    if kind in ("webdav", "ftp"):  # these cannot be relied on to keep a file's time
        common += ["--size-only"] if s["mode"] != "both" else ["--compare", "size"]
    if s["mode"] == "both":
        work = storage.folder() / "bisync" / str(s["id"])
        work.mkdir(parents=True, exist_ok=True)
        if s["primed"] and (not here or not there):
            raise HTTPException(409, "One location is unexpectedly empty. No changes were made. If this is intended, remove this sync and create it again.")
        return ["bisync", near, far, "--workdir", str(work), "--resilient", "--recover", "--max-lock", "10m", "--conflict-resolve", "newer", "--conflict-loser", "num",
                "--max-delete", "25", "--backup-dir1", bin_here, "--backup-dir2", bin_there, *([] if s["primed"] else ["--resync", "--resync-mode", "newer"]), *common]
    src, dst, keep = (near, far, bin_there) if s["mode"] == "up" else (far, near, bin_here)
    if not s["deletes"]:
        return ["copy", src, dst, "--update", "--backup-dir", keep, *common]
    a, b = (here, there) if s["mode"] == "up" else (there, here)
    if b and not a:
        raise HTTPException(409, "The source location is empty. No changes were made.")
    gone = len(set(b) - set(a))
    if gone > max(10, len(b) // 4) and s["ok"] is not None:
        raise HTTPException(409, f"{gone} of {len(b)} files would be deleted, which looks like a mistake. Nothing was changed. If it is right, delete this sync and make it again.")
    return ["sync", src, dst, "--backup-dir", keep, *common]


def _free(top):
    return shutil.disk_usage(top).free


def _go(sid):
    me = _running[sid]
    s = one("SELECT * FROM syncs WHERE id=?", sid)
    u = one("SELECT * FROM users WHERE id=?", s["user_id"])
    top, ok, said = None, 0, ""
    try:
        root = files.Root(s["folder_id"] or 0, u)
        if s["mode"] != "up":
            root.writable()
        top = root.at(s["path"])
        if not top.is_dir():
            raise HTTPException(409, "The folder was not found. Check that its drive is connected.")
        storage.ready(s["connection_id"])
        if s["last_at"] is None and s["mode"] != "down":
            storage.call(s["connection_id"], "mkdir", f"s:{s['remote']}")
        args = _plan(s, u, top)
        me["state"] = "Comparing"
        said = _run(s, args, me)
        ok = 1
        if s["mode"] == "both":
            run("UPDATE syncs SET primed=1 WHERE id=?", sid)
        if s["mode"] != "up":
            me["state"] = "Scanning for new videos"
            files._dirs.pop((u["id"], root.id), None)
            r = library.scan(root.key, forget=s["mode"] == "both" or bool(s["deletes"]), user_id=u["id"])
            if r["added"]:
                said += f", {r['added']} new {'video' if r['added'] == 1 else 'videos'}"
            jobs.wake()
    except InterruptedError:
        ok, said = None, "Stopped"
        run("UPDATE syncs SET primed=0 WHERE id=?", sid)
    except HTTPException as e:
        said = e.detail
    except Exception as e:
        log.exception("Sync %d failed", sid)
        said = str(e)[:200] or type(e).__name__
    finally:
        run("UPDATE syncs SET last_at=?, ok=?, message=? WHERE id=?", time.time(), ok, said, sid)
        _running.pop(sid, None)


def _run(s, args, me):
    p = subprocess.Popen(storage.command(s["connection_id"], *args, "--use-json-log", "--stats", "1s", "--stats-log-level", "NOTICE"),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, env=storage.environment(), **system.tied())
    me["process"], tail, last = p, [], {}
    for line in p.stderr:
        try:
            x = json.loads(line)
        except ValueError:
            continue
        if "stats" in x:
            last = x["stats"]
            me.update(done=last.get("bytes", 0), total=last.get("totalBytes", 0), files=last.get("transfers", 0),
                      state="Copying" if last.get("totalBytes") else "Comparing")
        elif x.get("level") in ("error", "critical", "fatal"):
            tail = [*tail[-20:], x.get("msg", "")]
    p.wait()
    if me["stop"]:
        raise InterruptedError
    if p.returncode:
        if s["mode"] == "both" and re.search(r"resync", " ".join(tail), re.I):
            run("UPDATE syncs SET primed=0 WHERE id=?", s["id"])  # the next run compares both sides from scratch, which deletes nothing
        log.warning("Sync %d ended with code %d: %s", s["id"], p.returncode, " | ".join(tail[-5:]))
        raise HTTPException(502, storage.plain("\n".join(tail)))
    n, d = last.get("transfers", 0), last.get("deletes", 0)
    return (f"Copied {n} {'file' if n == 1 else 'files'}" if n else "No changes") + (f", removed {d}" if d else "")


def begin(sid):
    with _lock:
        if sid in _running:
            return
        _running[sid] = dict(done=0, total=0, files=0, state="Starting", stop=False, process=None)
    threading.Thread(target=_go, args=(sid,), daemon=True).start()


def stop(sid, wait=False):
    r = _running.get(sid)
    if r:
        r["stop"] = True
        if r["process"]:
            r["process"].terminate()
        until = time.time() + 20
        while wait and sid in _running and time.time() < until:
            time.sleep(0.1)


def due():
    """Called every couple of seconds."""
    for s in rows("SELECT s.id,s.every,s.last_at,s.ok FROM syncs s JOIN users u ON u.id=s.user_id WHERE s.every>0 AND u.active=1"):
        if len(_running) >= AT_ONCE:
            return
        if time.time() - (s["last_at"] or 0) >= s["every"] * 60 and not busy(s["id"]):
            begin(s["id"])


def _mine(sid, u):
    s = one("SELECT * FROM syncs WHERE id=? AND user_id=?", sid, u["id"])
    if not s:
        raise HTTPException(404, "Sync not found")
    return s


def _checked(mode, every, videos_only, u):
    if mode not in MODES:
        raise HTTPException(400, "Unknown direction")
    if every and not 5 <= every <= 10080:
        raise HTTPException(400, "Choose between 5 minutes and a week")
    if not u["admin"] and mode != "up" and not videos_only:
        raise HTTPException(403, "Only videos can be imported into your uploads")


@api.post("")
def make(root: int = Body(), path: str = Body(""), connection: int = Body(), remote: str = Body(""), mode: str = Body(), deletes: bool = Body(False),
         videos_only: bool = Body(True), every: int = Body(0), u=User):
    r, c = files.Root(root, u), storage.mine(connection, u)
    _checked(mode, every, videos_only, u)
    if r.remote:
        raise HTTPException(400, "This folder is already on a network or cloud service. Sync a folder on the server or your uploads.")
    if mode != "up":
        r.writable()
    top, far = r.at(path), storage.clean_remote(remote)
    if not top.is_dir():
        raise HTTPException(404, "Folder not found")
    if c["kind"] in ("smb", "s3") and not far:
        raise HTTPException(400, "Select a remote folder")
    rel = r.rel(top)
    for s in rows("SELECT path FROM syncs WHERE user_id=? AND folder_id IS ? AND connection_id=?", u["id"], r.key, connection):
        a, b = s["path"] + "/" if s["path"] else "", rel + "/" if rel else ""
        if a.startswith(b) or b.startswith(a):
            raise HTTPException(409, "This folder, or a parent or subfolder of it, is already synced with this connection")
    sid = run("INSERT INTO syncs(user_id,folder_id,path,connection_id,remote,mode,deletes,videos_only,every) VALUES(?,?,?,?,?,?,?,?,?)", u["id"], r.key, rel,
              connection, far, mode, int(deletes and mode != "both"), int(videos_only), every).lastrowid
    begin(sid)
    return dict(id=sid)


@api.patch("/{sid}")
def change(sid: int, mode: str | None = Body(None), deletes: bool | None = Body(None), videos_only: bool | None = Body(None), every: int | None = Body(None), u=User):
    s = _mine(sid, u)
    new = dict(mode=mode or s["mode"], deletes=int(s["deletes"] if deletes is None else deletes), every=s["every"] if every is None else every,
               videos_only=int(s["videos_only"] if videos_only is None else videos_only))
    _checked(new["mode"], new["every"], new["videos_only"], u)
    if busy(sid):
        raise HTTPException(409, "A sync is in progress. Stop it first.")
    if new["mode"] != "up":
        files.Root(s["folder_id"] or 0, u).writable()
    same = (new["mode"], new["videos_only"]) == (s["mode"], s["videos_only"])
    run("UPDATE syncs SET mode=?,deletes=?,every=?,videos_only=?,primed=? WHERE id=?", new["mode"], new["deletes"] if new["mode"] != "both" else 0, new["every"],
        new["videos_only"], s["primed"] if same else 0, sid)


@api.post("/{sid}/{action}")
def act(sid: int, action: str, u=User):
    _mine(sid, u)
    if action == "run":
        begin(sid)
    elif action == "stop":
        stop(sid)
    else:
        raise HTTPException(404)


@api.delete("/{sid}")
def remove(sid: int, u=User):
    _mine(sid, u)
    stop(sid, wait=True)
    run("DELETE FROM syncs WHERE id=?", sid)
