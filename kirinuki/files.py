"""The file tree: what is where, and renaming, moving and deleting real files without losing what is known about them.

A place is a root and a path below it. Root 0 is a person's own uploads; the others are rows of `folders`."""
import errno
import json
import os
import re
import shutil
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from fastapi import APIRouter, Body, Depends, HTTPException, Request

from . import auth, config, jobs, library, system
from .db import one, rows, run, tx
from .ops import log, record

api = APIRouter(prefix="/api")
User, Admin = Depends(auth.current), Depends(auth.admin)
TRASH, KEEP_DAYS = ".kirinuki-trash", 30
SIDE = {".srt", ".ass", ".ssa", ".vtt", ".sub", ".idx", ".sup", ".nfo"}  # travel with the video they are named after
RESERVED = {"con", "prn", "aux", "nul", *(f"{n}{i}" for n in ("com", "lpt") for i in range(1, 10))}


# ---- places
class Root:
    def __init__(self, fid, u):
        self.id, self.user = fid, u
        if fid == 0:
            self.path, self.name, self.remote, self.read_only = library.uploads(u["id"]), "Uploads", False, False
            if library.uploads_ready():
                self.path.mkdir(parents=True, exist_ok=True)
            return
        f = one("SELECT * FROM folders WHERE id=? AND user_id=?", fid, u["id"])
        if not f:
            raise HTTPException(404, "Folder not found")
        self.path, self.remote, self.read_only = Path(f["path"]), bool(f["connection_id"]), bool(f["read_only"])
        self.name = f["name"] or self.path.name or str(self.path)

    @property
    def key(self):
        """As videos and syncs store it."""
        return self.id or None

    def at(self, rel):
        """The real path of something in this root. Refuses anything that would lead outside it."""
        parts = [p for p in str(rel).split("/") if p]
        if any(p.startswith(".") and (p in (".", "..") or p == TRASH) or "\0" in p for p in parts):
            raise HTTPException(400, "Invalid path for this folder")
        p = self.path.joinpath(*parts)
        try:
            inside = not parts or self.path.resolve() in p.resolve().parents
        except (OSError, RuntimeError):
            inside = False
        if not inside:
            raise HTTPException(400, "Invalid path for this folder")
        return p

    def rel(self, path):
        r = Path(path).relative_to(self.path).as_posix()
        return "" if r == "." else r

    def writable(self):
        if self.read_only:
            raise HTTPException(403, f"{self.name} was added for reading only")
        if self.id and not self.remote and not self.user["admin"]:
            raise HTTPException(403, "Only administrators can change files on the server")
        if self.remote and not os.path.ismount(self.path):
            raise HTTPException(409, f"{self.name} is not connected right now")
        if not self.id and not library.uploads_ready():
            raise HTTPException(503, "The upload storage is not connected. Try again in a minute.")
        if not self.path.is_dir():
            raise HTTPException(409, f"{self.name} is not available. Is its drive connected?")
        return self


def good_name(name):
    """A name that every system people sync with will accept."""
    n = str(name).strip()
    if not n or n.startswith(".") or n.endswith("."):
        raise HTTPException(400, "Enter a name that does not start or end with a dot")
    if bad := re.search(r'[\x00-\x1f<>:"/\\|?*]', n):
        raise HTTPException(400, f"Names cannot contain {bad.group()!r}" if bad.group().isprintable() else "The name contains unsupported characters")
    if n.split(".")[0].lower() in RESERVED:
        raise HTTPException(400, "This name is reserved by Windows. Choose another.")
    if len(n.encode()) > 240:
        raise HTTPException(400, "The name is too long")
    return n


def clean_rel(text):
    """Turn a typed collection, such as Show/Season 1, into folders that can exist."""
    parts = (re.sub(r'[\x00-\x1f<>:"|?*]', "_", p).strip().strip(".")[:80].strip() for p in re.split(r"[/\\]", text))
    return "/".join(p for p in parts if p)[:240].strip("/ ")


@contextmanager
def polite():
    """Turn what the disk says into something to read."""
    try:
        yield
    except FileNotFoundError:
        raise HTTPException(404, "The item no longer exists. Refresh to update the list.")
    except PermissionError:
        raise HTTPException(409, "Access denied. The file may be open in another application, or permissions may be missing.")
    except OSError as e:
        raise HTTPException(409, f"The operation failed: {e.strerror or e}")


# ---- one change at a time in each root
_locks, _guard = {}, threading.Lock()


@contextmanager
def alone(*roots, wait=3):
    keys = sorted({(r.user["id"] if r.id == 0 else 0, r.id) for r in roots})
    with _guard:
        locks = [_locks.setdefault(k, threading.Lock()) for k in keys]
    held = []
    try:
        for x in locks:
            if not x.acquire(timeout=wait):
                raise HTTPException(409, "Another operation on this folder is in progress. Try again when it has finished.")
            held.append(x)
        yield
    finally:
        for x in held:
            x.release()


def _inside(root, rel):
    """Videos at or below a place."""
    p = str(root.at(rel))
    return [r for r in rows("SELECT id,path,name,size FROM videos WHERE user_id=? AND folder_id IS ?", root.user["id"], root.key)
            if r["path"] == p or not rel or r["path"].startswith(p + "/")]


def _not_syncing(root, rel):
    from . import sync
    for s in rows("SELECT id,path FROM syncs WHERE user_id=? AND folder_id IS ?", root.user["id"], root.key):
        a, b = s["path"] + "/", rel + "/"
        if sync.busy(s["id"]) and (not s["path"] or not rel or a.startswith(b) or b.startswith(a)):
            raise HTTPException(409, "This folder is being synced. Wait until the sync has finished, or stop it.")


@contextmanager
def settled(videos):
    """Queued work on these videos waits meanwhile. If one is being worked on, nothing is changed."""
    ids = json.dumps([v["id"] for v in videos])
    with tx():
        r = one("SELECT v.name FROM jobs j JOIN videos v ON v.id=j.video_id WHERE j.status='running' AND j.video_id IN(SELECT value FROM json_each(?))", ids)
        if r:
            raise HTTPException(409, f"“{r['name']}” is being processed right now. Wait for it, or stop it under Queue.")
        run("UPDATE jobs SET status='held' WHERE status='queued' AND video_id IN(SELECT value FROM json_each(?))", ids)
    try:
        yield
    finally:
        run("UPDATE jobs SET status='queued' WHERE status='held' AND video_id IN(SELECT value FROM json_each(?))", ids)
        jobs.wake()


# ---- the folders in each root, including empty ones
_dirs = {}  # (user, root): [when, folders, somebody is looking]


def _walk(root):
    out = []
    for d, names, _ in os.walk(root.path):
        names[:] = [n for n in names if not n.startswith(".")]
        out += [root.rel(os.path.join(d, n)) for n in names]
    return sorted(out)


def folders_of(root):
    """What was last seen, looked up again in the background when that is more than half a minute old."""
    k = root.user["id"], root.id
    e = _dirs.setdefault(k, [0, [], False])
    if time.time() - e[0] > 30 and not e[2]:
        e[2] = True
        since = e[0]

        def look():
            try:
                got = _walk(root)
                if e[0] == since:  # nobody changed anything meanwhile
                    e[0], e[1] = time.time(), got
            except OSError as x:
                log.warning("Could not list a folder: %s", x)
                e[0] = time.time()
            finally:
                e[2] = False
        t = threading.Thread(target=look, daemon=True)
        t.start()
        t.join(0.4)  # a local folder is ready at once; a slow one arrives with the next look
    return e[1], e[2] and not e[0]


def _seen(root, drop=None, add=()):
    """Keep the list of folders right after a change of our own."""
    k = root.user["id"], root.id
    if k in _dirs and _dirs[k][0]:
        keep = [d for d in _dirs[k][1] if drop is None or d != drop and not d.startswith(drop + "/")]
        _dirs[k] = [time.time(), sorted({*keep, *add}), False]


# ---- long work, such as moving between drives
_tasks, _count = {}, [0]


class Task:
    def __init__(self, user_id, label):
        _count[0] += 1
        self.id, self.user, self.label, self.done, self.total = _count[0], user_id, label, 0, 0
        self.status, self.message, self.ended, self.stop = "running", "", None, False

    def show(self):
        return dict(id=self.id, label=self.label, done=self.done, total=self.total, status=self.status, message=self.message)


def start(user_id, label, work):
    """Run work(task) in the background. Its result becomes the closing message."""
    t = Task(user_id, label)
    _tasks[t.id] = t

    def go():
        try:
            t.message, t.status = work(t) or "", "done"
        except InterruptedError:
            t.status, t.message = "stopped", "Stopped. What had already arrived stays there."
        except HTTPException as e:
            t.status, t.message = "error", e.detail
        except OSError as e:
            t.status, t.message = "error", f"The operation failed: {e.strerror or e}"
        except Exception as e:
            log.exception("%s failed", label)
            t.status, t.message = "error", str(e)[:200]
        t.ended = time.time()
    threading.Thread(target=go, daemon=True).start()
    return t


def tasks_of(uid):
    for k, t in list(_tasks.items()):
        if t.ended and time.time() - t.ended > 60:
            _tasks.pop(k, None)
    return [t.show() for t in list(_tasks.values()) if t.user == uid]


# ---- moving things
def _group(p):
    """A video and the subtitle files named after it."""
    if p.is_dir():
        return [p]
    return [p, *(f for f in p.parent.iterdir() if f != p and f.name.startswith(p.stem + ".") and f.suffix.lower() in SIDE)]


def _taken(dst, src=None):
    """Whether something else is already there. On Windows drives a name with other capitals is the same file."""
    return os.path.lexists(dst) and not (src is not None and src.exists() and os.path.samefile(src, dst))


def _repoint(a, b, old, new):
    """The database follows files that went from path `old` in root a to `new` in root b."""
    old, new = str(old), str(new)
    with tx():
        for v in rows("SELECT id,path,name FROM videos WHERE user_id=? AND folder_id IS ?", a.user["id"], a.key):
            if v["path"] != old and not v["path"].startswith(old + "/"):
                continue
            p = Path(new + v["path"][len(old):])
            run("DELETE FROM videos WHERE path=? AND id!=?", str(p), v["id"])  # nothing was there, so such a row is left over
            run("UPDATE videos SET path=?,folder_id=?,collection=?,name=? WHERE id=?", str(p), b.key, library.collection_of(b.path, p),
                p.stem if v["name"] == Path(v["path"]).stem else v["name"], v["id"])
        was, now = a.rel(old), b.rel(new)
        for s in rows("SELECT id,path FROM syncs WHERE user_id=? AND folder_id IS ?", a.user["id"], a.key):
            if s["path"] == was or s["path"].startswith(was + "/"):  # a two-way sync has to compare both sides afresh
                run("UPDATE syncs SET folder_id=?, path=?, primed=0 WHERE id=?", b.key, now + s["path"][len(was):], s["id"])


def copy_file(src, dst, task=None):
    """Copy under a hidden name, check the size, and only then let it appear."""
    tmp = dst.with_name(f".{os.urandom(6).hex()}.part")
    try:
        with open(src, "rb") as a, open(tmp, "wb") as b:
            while chunk := a.read(4 << 20):
                if task and task.stop:
                    raise InterruptedError
                b.write(chunk)
                if task:
                    task.done += len(chunk)
            b.flush()
            os.fsync(b.fileno())
        shutil.copystat(src, tmp)
        if tmp.stat().st_size != src.stat().st_size:
            raise OSError(errno.EIO, "the copy came out a different size, so the original was kept")
        if _taken(dst):
            raise FileExistsError(errno.EEXIST, f"{dst.name} already exists there")
        os.rename(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)


def _carry(a, b, src, dst, task):
    """Move across drives: file by file, and the original goes only once its copy is complete and recorded."""
    files = [src] if src.is_file() else [Path(d) / f for d, _, names in os.walk(src) for f in names]
    for f in files:
        to = dst if f == src else dst / f.relative_to(src)
        to.parent.mkdir(parents=True, exist_ok=True)
        copy_file(f, to, task)
        _repoint(a, b, f, to)
        library.gone(f)
        f.unlink()
    if src.is_dir():
        for d, _, _ in os.walk(src, topdown=False):
            (dst / Path(d).relative_to(src)).mkdir(parents=True, exist_ok=True)  # empty folders come along too
            os.rmdir(d)
        _repoint(a, b, src, dst)  # syncs that belong to the folder itself


def _size(p):
    return p.stat().st_size if p.is_file() else sum(os.path.getsize(os.path.join(d, f)) for d, _, names in os.walk(p) for f in names)


def _shift(a, b, src, dst):
    """Rename when both places are on one drive. Returns False when the bytes have to be copied instead."""
    library.gone(src)
    try:
        os.rename(src, dst)
    except OSError as e:
        if e.errno in (errno.EXDEV, errno.ENOTSUP, errno.ENOSYS):
            return False
        raise
    try:
        _repoint(a, b, src, dst)
    except BaseException:
        os.rename(dst, src)  # the files and what is known about them must never disagree
        raise
    return True


def _outermost(items):
    """Without anything that lies inside something else on the list."""
    seen = sorted({(int(i["root"]), "/".join(p for p in str(i["path"]).split("/") if p)) for i in items})
    return [(r, p) for r, p in seen if p and not any(r == s and p.startswith(q + "/") for s, q in seen)]


@api.get("/tree")
def tree(u=User):
    from . import storage, sync, uploads
    out = []
    links = rows("SELECT f.*,c.kind,c.name service FROM folders f LEFT JOIN connections c ON c.id=f.connection_id WHERE f.user_id=? ORDER BY f.id", u["id"])
    for f in [None, *links]:
        root = Root(f["id"] if f else 0, u)
        state = storage.state(f) if f and f["connection_id"] else dict(online=root.path.is_dir() and (bool(f) or library.uploads_ready()), error="Server folders require administrator rights" if f and f["path"].startswith(HELD) else "" if f or library.uploads_ready() else "The upload storage is not connected")
        dirs, looking = folders_of(root) if state["online"] else (_dirs.get((u["id"], root.id), [0, []])[1], False)
        out.append(dict(id=root.id, name=root.name, kind=f["kind"] if f and f["kind"] else "local" if f else "uploads",
                        path=(f"{f['service']}: {f['remote'] or '/'}" if f["connection_id"] else f["path"].removeprefix(HELD)) if f else "",
                        read_only=root.read_only or bool(f and not f["connection_id"] and not u["admin"]), dirs=dirs, looking=looking,
                        watch=bool(f and f["watch"]), photos=not f or bool(json.loads(f["opts"]).get("photos")), **state))
    return dict(roots=out, syncs=sync.of_user(u["id"]), tasks=tasks_of(u["id"]), unfinished=uploads.unfinished(u["id"]))


@api.post("/files/folder")
def make_folder(root: int = Body(), path: str = Body(), name: str = Body(), u=User):
    r = Root(root, u).writable()
    p = r.at(path) / good_name(name)
    with polite(), alone(r):
        if _taken(p):
            raise HTTPException(409, "An item with this name already exists")
        p.mkdir()
    _seen(r, add=[r.rel(p)])
    return dict(root=root, path=r.rel(p))


@api.post("/files/rename")
def rename(root: int = Body(), path: str = Body(), name: str = Body(), u=User):
    r = Root(root, u).writable()
    src = r.at(path)
    if src == r.path:
        raise HTTPException(400, "Use the folder settings to change the display name")
    name = good_name(name)
    with polite(), alone(r):
        if src.is_file() and Path(name).suffix.lower() != src.suffix.lower():
            name = good_name(name + src.suffix)
        elif not os.path.lexists(src):
            raise FileNotFoundError
        dst = src.with_name(name)
        if dst == src:
            return dict(root=root, path=path)
        _not_syncing(r, path)
        group = _group(src)
        pairs = [(f, dst.with_name(dst.stem + f.name[len(src.stem):]) if f != src else dst) for f in group]
        if any(_taken(b, a) for a, b in pairs):
            raise HTTPException(409, "An item with this name already exists")
        with settled(_inside(r, path)):
            folder = src.is_dir()
            for a, b in pairs:
                _shift(r, r, a, b)
    new = r.rel(dst)
    if folder:
        e = _dirs.get((u["id"], r.id), [0, []])[1]
        _seen(r, drop=r.rel(src), add=[new + d[len(r.rel(src)):] for d in e if d == r.rel(src) or d.startswith(r.rel(src) + "/")])
    return dict(root=root, path=new)


@api.post("/files/move")
def move(items: list[dict] = Body(), root: int = Body(), path: str = Body(""), u=User):
    """Move files and folders into a folder. Within a drive this is immediate; between drives it becomes a task."""
    b = Root(root, u).writable()
    into = b.at(path)
    try:
        todo = [(Root(r, u).writable(), p) for r, p in _outermost(items)]
    except (KeyError, TypeError, ValueError):
        raise HTTPException(400, "The list of files could not be read")
    moved, later = [], []
    with polite():
        if not into.is_dir():
            raise FileNotFoundError
        plan = []
        for a, p in todo:
            src = a.at(p)
            if not os.path.lexists(src):
                raise FileNotFoundError
            if src.parent == into:
                continue
            if into == src or src in into.parents:
                raise HTTPException(400, "A folder cannot be moved into itself")
            for f in _group(src):
                plan.append((a, p if f == src else None, f, into / f.name))
        names = [d.name.lower() for *_, d in plan]
        for *_, d in plan:
            if _taken(d) or names.count(d.name.lower()) > 1:
                raise HTTPException(409, f"“{d.name}” is already there. Rename one of them first.")
        _not_syncing(b, path)
        for a, p, src, dst in plan:
            if p is not None:
                _not_syncing(a, p)
        with alone(b, *(a for a, *_ in plan)):
            for a, p, src, dst in plan:
                near = os.stat(src).st_dev == os.stat(into).st_dev
                if near:
                    with settled(_inside(a, a.rel(src))):
                        folder, below = src.is_dir(), _dirs.get((u["id"], a.id), [0, []])[1]
                        near = _shift(a, b, src, dst)
                    if near and folder:
                        was, now = a.rel(src), b.rel(dst)
                        _seen(a, drop=was)
                        _seen(b, add=[now + d[len(was):] for d in below if d == was or d.startswith(was + "/")])
                if not near:
                    later.append((a, src, dst))
                if p is not None:
                    moved.append(dict(root=root, path=b.rel(dst), was=dict(root=a.id, path=a.rel(src.parent))))
    if not later:
        return dict(moved=moved, task=None)
    need = sum(_size(src) for _, src, _ in later)
    if shutil.disk_usage(into).free < need + 1e9:
        raise HTTPException(507, "There is not enough free space there")
    used, limit = library.usage(u)
    if b.id == 0 and limit is not None and used + need > limit:
        raise HTTPException(413, f"This exceeds your quota of {limit / 1e9:.0f} GB")

    def work(t):
        t.total = need
        with alone(b, *(a for a, *_ in later), wait=60):
            for a, src, dst in later:
                folder, was = src.is_dir(), a.rel(src)
                with settled(_inside(a, was)):
                    _carry(a, b, src, dst, t)
                if folder:
                    _seen(a, drop=was)
                    _dirs.pop((u["id"], b.id), None)
        return f"Moved to {into.name if path else b.name}"
    n = len(later)
    return dict(moved=moved, task=start(u["id"], f"Moving {later[0][1].name}" + (f" and {n - 1} more" if n > 1 else ""), work).id)


@api.post("/files/delete")
def delete(request: Request, items: list[dict] = Body(embed=True), u=User):
    """Files in linked folders go to a hidden folder beside them for 30 days. Uploads are deleted at once, which frees their space."""
    try:
        todo = [(Root(r, u).writable(), p) for r, p in _outermost(items)]
    except (KeyError, TypeError, ValueError):
        raise HTTPException(400, "The list of files could not be read")
    count, stamp = 0, f"{time.strftime('%Y%m%d-%H%M%S')}-{os.urandom(2).hex()}"
    with polite():
        for a, p in todo:
            _not_syncing(a, p)
            src = a.at(p)
            with alone(a):
                vids = _inside(a, p)
                if a.id == 0:
                    for v in vids:
                        for j in rows("SELECT id FROM jobs WHERE video_id=? AND status='running'", v["id"]):
                            jobs.cancel(j["id"])
                    for f in _group(src) if src.exists() else ():
                        library.gone(f)
                        shutil.rmtree(f) if f.is_dir() else f.unlink()
                else:
                    with settled(vids):
                        for f in _group(src) if src.exists() else ():
                            to = a.path / TRASH / stamp / a.rel(f)
                            to.parent.mkdir(parents=True, exist_ok=True)
                            os.rename(f, to)
                for v in vids:
                    run("DELETE FROM videos WHERE id=?", v["id"])
                run("DELETE FROM syncs WHERE user_id=? AND folder_id IS ? AND (path=? OR substr(path,1,?)=?)", u["id"], a.key, p, len(p) + 1, p + "/")
                _seen(a, drop=p)
                count += len(vids)
    record(u, "Deleted files", ", ".join(p for _, p in todo), auth.address(request))
    return dict(videos=count, trash=[dict(root=r, batch=stamp) for r in sorted({a.id for a, _ in todo if a.id})])


@api.get("/files/trash")
def trash(u=User):
    out = []
    for f in rows("SELECT id FROM folders WHERE user_id=?", u["id"]):
        r = Root(f["id"], u)
        if r.remote and not os.path.ismount(r.path):
            continue
        try:
            for d in sorted((r.path / TRASH).iterdir(), reverse=True):
                files = [Path(x, n) for x, _, names in os.walk(d) for n in names]
                if files:
                    at = time.mktime(time.strptime(d.name[:15], "%Y%m%d-%H%M%S"))
                    out.append(dict(root=r.id, folder=r.name, batch=d.name, at=at, files=len(files), size=sum(x.stat().st_size for x in files),
                                    names=[x.relative_to(d).as_posix() for x in files[:5]], until=at + KEEP_DAYS * 86400))
        except (OSError, ValueError):
            continue
    return sorted(out, key=lambda x: -x["at"])


def _batch(r, name):
    p = r.path / TRASH / name
    if not re.fullmatch(r"\d{8}-\d{6}-[0-9a-z-]{1,20}", name) or not p.is_dir():
        raise HTTPException(404, "The item is no longer in the trash")
    return p


@api.post("/files/restore")
def restore(root: int = Body(), batch: str = Body(), u=User):
    """Put things back where they were. Anything that is in the way stays, and the deleted file remains in the trash."""
    r = Root(root, u).writable()
    d, left = _batch(r, batch), 0
    with polite(), alone(r):
        for x, _, names in os.walk(d):
            for n in names:
                to = r.path / Path(x, n).relative_to(d)
                if _taken(to):
                    left += 1
                    continue
                to.parent.mkdir(parents=True, exist_ok=True)
                os.rename(Path(x, n), to)
        if not left:
            shutil.rmtree(d)
    _dirs.pop((u["id"], r.id), None)
    try:
        got = library.scan(r.key)
    except FileNotFoundError as e:
        raise HTTPException(409, str(e))
    jobs.wake()
    return dict(videos=got["added"], left=left)


@api.post("/files/trash/empty")
def empty(request: Request, root: int = Body(), batch: str = Body(), u=User):
    r = Root(root, u).writable()
    with polite():
        shutil.rmtree(_batch(r, batch))
    record(u, "Emptied trash", batch, auth.address(request))


def sweep():
    """Upkeep: what was deleted more than 30 days ago goes for good."""
    for f in rows("SELECT path,connection_id,read_only FROM folders"):
        t = Path(f["path"]) / TRASH
        if f["read_only"] or f["connection_id"] and not os.path.ismount(f["path"]):
            continue
        try:
            for d in t.iterdir() if t.is_dir() else ():
                if re.match(r"\d{8}-\d{6}-", d.name) and time.time() - time.mktime(time.strptime(d.name[:15], "%Y%m%d-%H%M%S")) > KEEP_DAYS * 86400:
                    shutil.rmtree(d)
        except (OSError, ValueError) as e:
            log.warning("Could not tidy the trash of a folder: %s", e)


@api.post("/tasks/{tid}/stop")
def stop_task(tid: int, u=User):
    t = _tasks.get(tid)
    if not t or t.user != u["id"]:
        raise HTTPException(404, "This operation has already finished")
    t.stop = True


@api.patch("/folders/{fid}")
def change_folder(fid: int, name: str | None = Body(None), path: str | None = Body(None), read_only: bool | None = Body(None), watch: bool | None = Body(None), photos: bool | None = Body(None), u=User):
    """`path`: the folder now lives somewhere else, for example because its drive got another letter."""
    r = Root(fid, u)
    if not fid:
        raise HTTPException(400, "The uploads folder cannot be changed")
    if name is not None:
        run("UPDATE folders SET name=? WHERE id=?", name.strip()[:80], fid)
    if read_only is not None:
        run("UPDATE folders SET read_only=? WHERE id=?", int(read_only), fid)
        if r.remote:
            from . import storage
            storage.manager.again(fid)
    if watch is not None:
        run("UPDATE folders SET watch=? WHERE id=?", int(watch), fid)
    if photos is not None:
        run("UPDATE folders SET opts=json_set(opts,'$.photos',json(?)) WHERE id=?", json.dumps(photos), fid)
    if path is None:
        return
    if r.remote or not u["admin"]:
        raise HTTPException(403, "Only administrators can change the location of a server folder")
    p = local_path(path)
    may_link(p, fid)
    with alone(r), settled(vids := _inside(r, "")):
        there = sum((p / Path(v["path"]).relative_to(r.path)).exists() for v in vids)
        if vids and not there:
            raise HTTPException(400, "None of the videos in this folder were found at that location. Select the folder that contains the same files.")
        with tx():
            for v in vids:
                run("UPDATE videos SET path=? WHERE id=?", str(p / Path(v["path"]).relative_to(r.path)), v["id"])
            run("UPDATE folders SET path=? WHERE id=?", str(p), fid)
            run("UPDATE syncs SET primed=0 WHERE folder_id=?", fid)
    _dirs.pop((u["id"], fid), None)
    return dict(found=there, videos=len(vids))


def local_path(text):
    """A typed path. In WSL, D:\\Videos is understood as /mnt/d/Videos."""
    t = text.strip().strip('"')
    if system.WINDOWS:
        t = t + "\\" if re.fullmatch(r"[A-Za-z]:", t) else t
    elif m := re.match(r"^([A-Za-z]):[\\/]?(.*)$", t):
        t = f"/mnt/{m[1].lower()}/" + m[2].replace("\\", "/")
    elif t.startswith("\\\\"):
        raise HTTPException(400, "This is a network address. Use Add, Network or cloud storage.")
    p = Path(t).expanduser()
    if not p.is_absolute() or not p.is_dir():
        raise HTTPException(400, "The folder does not exist")
    return p.resolve()


def may_link(p, but=None):
    for f in rows("SELECT id,path FROM folders WHERE connection_id IS NULL"):
        q = Path(f["path"])
        if f["id"] != but and (p == q or p in q.parents or q in p.parents):
            raise HTTPException(409, "The folder overlaps one that is already linked")
    data = config.DATA.resolve()
    if p == data or p in data.parents or data in p.parents:
        raise HTTPException(400, "The folder contains the application data of Kirinuki")
    top = library.disk_root().resolve()
    if p == top or p in top.parents or top in p.parents:
        raise HTTPException(409, "The folder overlaps the one that holds the user folders")


HELD = "held:"  # before the path of a server folder whose owner is not an admin (any more): nothing can be read there


def settle_rights():
    """Folders on the server are for admins. When somebody stops being one, theirs are put out of reach, with everything known about
    the videos kept, and they come back if the person is made an admin again."""
    from . import sync
    for f in rows("SELECT f.id,f.path,u.admin FROM folders f JOIN users u ON u.id=f.user_id WHERE f.connection_id IS NULL"):
        held = f["path"].startswith(HELD)
        if bool(f["admin"]) != held:
            continue
        if held:
            try:
                may_link(Path(f["path"][len(HELD):]), f["id"])
            except HTTPException:
                continue  # another admin has linked it since
            change = lambda p: p.removeprefix(HELD)  # noqa: E731
        else:
            change = lambda p: HELD + p  # noqa: E731
            for s in rows("SELECT id FROM syncs WHERE folder_id=?", f["id"]):
                sync.stop(s["id"], wait=True)
            run("UPDATE jobs SET status='cancelled' WHERE status='queued' AND video_id IN(SELECT id FROM videos WHERE folder_id=?)", f["id"])
        with tx():
            run("UPDATE folders SET path=? WHERE id=?", change(f["path"]), f["id"])
            for v in rows("SELECT id,path FROM videos WHERE folder_id=?", f["id"]):
                p = change(v["path"])
                run("UPDATE videos SET path=?,missing=? WHERE id=?", p, int(not os.path.exists(p)), v["id"])
    _dirs.clear()


def settle_uploads():
    """Uploads used to lie in one folder with a collection as a label. Give each collection a real folder."""
    for v in rows("SELECT id,user_id,path,collection FROM videos WHERE folder_id IS NULL AND collection!=''"):
        base, src = library.uploads(v["user_id"]), Path(v["path"])
        rel = clean_rel(v["collection"])
        if src.parent != base or not rel or not src.exists():
            continue
        dst = base / rel / src.name
        dst.parent.mkdir(parents=True, exist_ok=True)
        if not _taken(dst):
            os.rename(src, dst)
            run("UPDATE videos SET path=?,collection=? WHERE id=?", str(dst), rel, v["id"])
