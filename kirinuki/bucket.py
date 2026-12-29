"""Where uploads are kept: in a folder of the admin's choice on this server, with one folder in it for each user, or in cloud storage (Amazon S3, Cloudflare R2, Backblaze B2, Wasabi, MinIO and the like).

The bucket is connected at data/mounts/0, after which it is a folder like any other. Contents and names are encrypted here, before
they leave, so whoever runs the storage sees neither. The keys are in data/storage/0.conf and in the recovery key an admin is shown
once: without either of them the videos cannot be read by anybody."""
import json
import os
import re
import secrets
import shutil
import subprocess
import time
from pathlib import Path

from fastapi import APIRouter, Body, Depends, HTTPException, Request

from . import auth, config, files, jobs, library, storage, sync, system
from .db import one, rows, run, tx
from .ops import log, record

api = APIRouter(prefix="/api/bucket")
Admin = Depends(auth.admin)


def _known():
    try:
        return json.loads((storage.folder() / "bucket.json").read_text())
    except (OSError, ValueError):
        return None


def _obscure(text):
    return subprocess.run([storage.tool(), "obscure", "-"], input=text, capture_output=True, text=True, timeout=20, check=True).stdout.strip()


def _private(name, text):
    f = storage.folder() / name
    tmp = f.with_name(name + ".new")
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as h:
        h.write(text)
    tmp.replace(f)


@api.get("")
def show(u=Admin):
    k, at = _known(), library.disk_root()
    disk = dict(root=str(at), own_root=library._root() is not None, root_ready=library.in_bucket() or library.uploads_ready())
    if not k:
        return dict(ready=False, used=False, tool=bool(storage.tool()), **disk)
    return dict(ready=True, **disk, tool=True, used=library.in_bucket(), online=os.path.ismount(library.BUCKET()), error=storage.manager.error.get(0, ""),
                **{x: k.get(x, "") for x in ("provider", "endpoint", "region", "bucket", "prefix")})


@api.put("")
def setup(request: Request, provider: str = Body("AWS"), endpoint: str = Body(""), region: str = Body(""), bucket: str = Body(), prefix: str = Body(""),
          access_key_id: str = Body(""), secret_access_key: str = Body(""), recovery: str = Body(""), u=Admin):
    """Check that the bucket takes, returns and deletes a file, then remember it. `recovery` is only needed on a new server."""
    storage._have_tool()
    old = _known()
    if old and not access_key_id:
        access_key_id, secret_access_key = old["access_key_id"], old["secret_access_key"]
    where = dict(provider=provider.strip() or "AWS", endpoint=endpoint.strip(), region=region.strip(), bucket=bucket.strip().strip("/"), prefix=storage.clean_remote(prefix.strip()))
    if not re.fullmatch(r"[\w.-]{3,63}", where["bucket"]):
        raise HTTPException(400, "Enter the name of the bucket")
    if not access_key_id or not secret_access_key:
        raise HTTPException(400, "Enter the access key and its secret")
    if any(re.search(r"[\x00-\x1f]", x) for x in (*where.values(), access_key_id, secret_access_key)):
        raise HTTPException(400, "One of the values contains unsupported characters")
    if where["endpoint"] and not re.match(r"https://|http://(localhost|127\.0\.0\.1)[:/]", where["endpoint"] if "//" in where["endpoint"] else "https://" + where["endpoint"]):
        raise HTTPException(400, "The address must start with https://")
    if old and library.in_bucket() and any(old[k] != where[k] for k in ("endpoint", "bucket", "prefix")):
        raise HTTPException(409, "Uploads are in the current bucket. Move them back to this server before choosing another.")
    if recovery:
        m = re.fullmatch(r"\s*kr_([\w-]{40,60})\.([\w-]{40,60})\s*", recovery)
        if not m:
            raise HTTPException(400, "Invalid recovery key")
        locks = list(m.groups())
        if old and library.in_bucket() and locks != old["locks"]:
            raise HTTPException(409, "Uploads are encrypted with a different key")
    else:
        locks = old["locks"] if old else [secrets.token_urlsafe(32), secrets.token_urlsafe(32)]
    at = "/".join(x for x in (where["bucket"], where["prefix"]) if x)
    text = "[b]\n" + "".join(f"{k} = {v}\n" for k, v in dict(type="s3", provider=where["provider"], endpoint=where["endpoint"], region=where["region"], access_key_id=access_key_id,
                                                            secret_access_key=secret_access_key, no_check_bucket="true").items() if v)
    text += f"\n[s]\ntype = crypt\nremote = b:{at}\npassword = {_obscure(locks[0])}\npassword2 = {_obscure(locks[1])}\nfilename_encryption = standard\nfilename_encoding = base64\n"
    before = storage.conf(0).read_text() if storage.conf(0).exists() else None
    _private("0.conf", text)
    try:
        name, word = f"s:.kirinuki-check-{secrets.token_hex(4)}", secrets.token_hex(8)
        storage.call(0, "rcat", name, data=word)
        if storage.call(0, "cat", name) != word:
            raise HTTPException(502, "Verification failed: the bucket returned different data than was written")
        storage.call(0, "deletefile", name)
    except BaseException:
        if before is None:
            storage.conf(0).unlink(missing_ok=True)
        else:
            _private("0.conf", before)
        raise
    _private("bucket.json", json.dumps(dict(where, access_key_id=access_key_id, secret_access_key=secret_access_key, locks=locks)))
    record(u, "Set up cloud storage", f"{where['provider']} {where['bucket']}", auth.address(request))
    storage.manager.again(0)
    return dict(recovery=None if old and old["locks"] == locks else "kr_" + ".".join(locks))


@api.post("/recovery")
def recovery(request: Request, password: str = Body(embed=True), u=Admin):
    auth.check(u["name"], password, auth.address(request))
    k = _known()
    if not k:
        raise HTTPException(404, "No cloud storage is configured")
    record(u, "Viewed the recovery key", "", auth.address(request))
    return dict(recovery="kr_" + ".".join(k["locks"]))


@api.delete("")
def forget(request: Request, u=Admin):
    if library.in_bucket():
        raise HTTPException(409, "Uploads are in the bucket. Move them back to this server first.")
    for n in ("bucket.json", "0.conf"):
        (storage.folder() / n).unlink(missing_ok=True)
    storage.manager.wake.set()
    record(u, "Removed cloud storage", "", auth.address(request))


def sweep(after=120):
    """Upkeep: make sure that what was deleted or renamed did not reach the bucket under its old name after all."""
    if not library.in_bucket() or not os.path.ismount(library.BUCKET()):
        return
    left = rows("SELECT path FROM gone WHERE at<=? AND NOT EXISTS(SELECT 1 FROM videos WHERE videos.path=gone.path)", time.time() - after)
    if left:
        there = set(storage.call(0, "lsf", "s:", "-R", "--files-only", timeout=600).splitlines())
        for r in left:
            rel = Path(r["path"]).relative_to(library.BUCKET()).as_posix()
            if rel in there:
                storage.call(0, "deletefile", f"s:{rel}")
                log.info("Removed a leftover copy from the bucket")
    run("DELETE FROM gone WHERE at<=?", time.time() - after)


# ---- moving everybody's uploads there or back
@api.post("/move")
def move(request: Request, there: bool = Body(embed=True), u=Admin):
    """Copies while people go on working, then holds changes for a moment to copy what is new, compare, and switch over."""
    if there == library.in_bucket():
        raise HTTPException(409, "Uploads are already in this location")
    if not os.path.ismount(library.BUCKET()):
        raise HTTPException(409, storage.manager.error.get(0) or "The bucket is not connected yet")
    _one_move()
    if not _disk_ready():
        raise HTTPException(503, "The user folder root is not connected")
    if not there:
        need = one("SELECT coalesce(sum(size),0) n FROM videos WHERE folder_id IS NULL")["n"]
        if shutil.disk_usage(library.disk_root()).free < need + 5e9:
            raise HTTPException(507, "There is not enough free space on this server")
    record(u, "Moved uploads to the bucket" if there else "Moved uploads back to the server", "", auth.address(request))
    return dict(task=files.start(u["id"], f"Moving all uploads to {'the bucket' if there else 'this server'}", lambda t: _move(t, there)).id)


def _move(t, there):
    """New work waits as soon as a running task is in the way, or a long queue would never leave a quiet moment."""
    paused = jobs.paused()
    try:
        return _carry(t, there)
    finally:
        jobs.pause(paused)


def _one_move():
    if any(t.status == "running" and t.label.startswith("Moving all uploads") for t in list(files._tasks.values())):
        raise HTTPException(409, "This operation is already running")


def _disk_ready():
    r = library._root()
    try:
        if r:
            return (Path(r["path"]) / library.ROOT_MARK).read_text() == r["mark"]
        library.disk_root().mkdir(exist_ok=True)
        return True
    except OSError:
        return False


def _when_quiet(t, work):
    """Run work(videos) while nobody changes uploads and none of them is being processed."""
    everybody = [files.Root(0, x) for x in rows("SELECT * FROM users")]
    ends = time.time() + 1800
    while True:
        videos = rows("SELECT id,path FROM videos WHERE folder_id IS NULL")
        try:
            with files.alone(*everybody, wait=60), files.settled(videos):
                if any(sync.busy(s["id"]) for s in rows("SELECT id FROM syncs WHERE folder_id IS NULL")):
                    raise HTTPException(409, "A sync with a user folder is in progress")
                return work(videos)
        except HTTPException as e:
            if e.status_code != 409 or t.stop or time.time() > ends:
                raise
            jobs.pause(True)
            time.sleep(5)  # somebody's video is being processed: wait for a quieter moment


def _places(videos, old, new):
    """[(id, path before, path after)]. Videos known only from an archive have no file to move."""
    out = []
    for v in videos:
        p = Path(v["path"])
        for top in (old, old.resolve()):
            if p.is_relative_to(top):
                out.append((v["id"], p, new / p.relative_to(top)))
                break
    return out


def _check(places):
    if lost := [p for _, was, p in places if not p.is_file() and was.is_file()]:
        raise HTTPException(502, f"{len(lost)} videos did not arrive, such as {lost[0].name}. Nothing was changed.")


def _record(places):
    """Inside a transaction: the videos are there now."""
    for i, _, p in places:
        run("UPDATE videos SET path=?, mtime=coalesce(?,mtime) WHERE id=?", str(p), p.stat().st_mtime if p.is_file() else None, i)
    run("UPDATE syncs SET primed=0 WHERE folder_id IS NULL")


def _users_in(top):
    """Only the users' folders. Whatever else an admin put there is not ours to move or delete."""
    return [d for d in Path(top).iterdir() if d.is_dir() and not d.is_symlink() and re.fullmatch(r"[1-9][0-9]*", d.name)] if Path(top).is_dir() else []


def _carry(t, there):
    disk = library.disk_root().resolve()
    a, b = (str(disk), "s:") if there else ("s:", str(disk))
    _copy(t, a, b)

    def work(videos):
        _copy(t, a, b)
        storage.call(0, "check", a, b, "--one-way", "--size-only", *ONLY, timeout=1800)
        old, new = (disk, library.BUCKET()) if there else (library.BUCKET(), disk)
        if there:  # connect again, so that it sees what was put there behind its back
            storage.manager.again(0)
            until = time.time() + 90
            time.sleep(1)
            while not os.path.ismount(new) and time.time() < until:
                time.sleep(0.5)
        places = _places(videos, old, new)
        _check(places)
        with tx():
            _record(places)
            run("DELETE FROM settings WHERE key='bucket'")
            run("DELETE FROM gone")
            if there:
                run("INSERT INTO settings VALUES('bucket','1')")
    _when_quiet(t, work)
    files._dirs.clear()
    if there:
        for d in _users_in(disk):
            shutil.rmtree(d)
    else:
        storage.call(0, "delete", "s:", "--rmdirs", timeout=1800)
    log.info("Uploads now live %s", "in the bucket" if there else "on this server")
    return "All uploads have been moved to the bucket" if there else "All uploads have been moved to this server"


ONLY = ("--filter", "+ /{{[1-9][0-9]*}}/**", "--filter", "- *")  # the users' folders


def _copy(t, a, b):
    cmd = storage.command(0, "copy", a, b, *ONLY, "--transfers", "4", "--create-empty-src-dirs", "--use-json-log", "--stats", "1s", "--stats-log-level", "NOTICE")
    last = ""
    with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, env=storage.environment(), **system.tied()) as p:
        for line in p.stderr:
            try:
                x = json.loads(line)
            except ValueError:
                continue
            if s := x.get("stats"):
                t.done, t.total = s.get("bytes", 0), s.get("totalBytes", 0)
            elif x.get("level") in ("error", "critical"):
                last = x.get("msg", "")
            if t.stop:
                p.kill()
                raise InterruptedError
    if p.returncode:
        raise HTTPException(502, storage.plain(last))


# ---- another folder on this server
def _new_root(text):
    """The chosen folder, which may not exist yet if the one around it does."""
    t = text.strip().strip('"').rstrip("/\\")
    m = re.fullmatch(r"(.*)[/\\]([^/\\]+)", t)
    try:
        return files.local_path(text)
    except HTTPException:
        if not m:
            raise
    return files.local_path(m[1] + ("/" if "/" in t else "\\")) / files.good_name(m[2])


@api.post("/root")
def choose_root(request: Request, path: str = Body(embed=True), u=Admin):
    """Where the users' folders are. Empty: back into the app's own data folder. What is in them moves along."""
    if library.in_bucket():
        raise HTTPException(409, "Uploads are in the bucket. Move them back to this server first.")
    _one_move()
    if not _disk_ready():
        raise HTTPException(503, "The current user folder root is not connected")
    old, mark, made = library.disk_root().resolve(), None, False
    if path.strip():
        new = _new_root(path)
        if new == old:
            raise HTTPException(409, "Uploads are already in this location")
        files.may_link(new)
        mark = secrets.token_hex(16)
        try:
            made = not new.exists()
            new.mkdir(exist_ok=True)
            if any(new.iterdir()):
                raise HTTPException(400, "The folder must be empty. Select an empty folder or enter the name of a new one.")
            (new / library.ROOT_MARK).write_text(mark)
        except OSError as e:
            raise HTTPException(400, f"Kirinuki cannot write to this folder: {e.strerror or e}")
    else:
        new = (config.DATA / "uploads").resolve()
        if new == old:
            raise HTTPException(409, "Uploads are already in this location")
        new.mkdir(exist_ok=True)

    near = _one_drive(old, new)

    def undo():
        for d in [] if near else _users_in(new):  # copies; renamed folders are back in their old place
            shutil.rmtree(d, ignore_errors=True)
        (new / library.ROOT_MARK).unlink(missing_ok=True)
        if made and not any(new.iterdir()):
            new.rmdir()
    need = sum(f.stat().st_size for d in _users_in(old) for f in d.rglob("*") if f.is_file())
    if not near and shutil.disk_usage(new).free < need + 2e9:
        undo()
        raise HTTPException(507, "There is not enough free space in this location")
    record(u, "Changed the user folder root", str(new), auth.address(request))

    def work(t):
        paused = jobs.paused()
        try:
            return _shift(t, old, new, mark, near, need, undo)
        finally:
            jobs.pause(paused)
    return dict(task=files.start(u["id"], f"Moving all uploads to {new}", work).id)


def _one_drive(old, new):
    """Whether folders can simply be renamed. Two mounts of one drive, as in a container, look alike but refuse it."""
    f = f".kirinuki-check-{secrets.token_hex(4)}"
    (old / f).touch()
    try:
        os.rename(old / f, new / f)
        (new / f).unlink()
        return True
    except OSError:
        (old / f).unlink()
        return False


def _shift(t, old, new, mark, near, need, undo):
    """On one drive the folders are renamed. To another they are copied while people go on working, then what changed since is
    copied, and the old ones are deleted only after the switch."""
    renamed = []

    def back():
        for a, b in reversed(renamed):
            os.rename(b, a)

    def work(videos):
        if near:
            for d in _users_in(old):
                to = new / d.name
                if to.exists():
                    to.rmdir()  # left empty by an earlier move; anything else stops here
                os.rename(d, to)
                renamed.append((d, to))
        else:
            _mirror(t, old, new, need)
        places = _places(videos, old, new)
        if not near:
            _check(places)
        with tx():
            _record(places)
            run("DELETE FROM settings WHERE key='upload_root'")
            if mark:
                run("INSERT INTO settings VALUES('upload_root',?)", json.dumps(dict(path=str(new), mark=mark)))
    try:
        if not near:
            _mirror(t, old, new, need)
        _when_quiet(t, work)
    except BaseException as e:
        back()
        undo()
        if isinstance(e, InterruptedError):
            raise HTTPException(409, "Cancelled. The uploads are still in their previous location.")
        raise
    files._dirs.clear()
    for d in _users_in(old):
        shutil.rmtree(d, ignore_errors=True)
    (old / library.ROOT_MARK).unlink(missing_ok=True)
    log.info("Uploads now live in %s", new)
    return f"All uploads have been moved to {new}"


def _mirror(t, old, new, need):
    """Make the users' folders in `new` the same as in `old`. Files that are already there are not copied again."""
    t.done, t.total = 0, need
    same = lambda a, b: a.st_size == b.st_size and abs(a.st_mtime - b.st_mtime) < 2.1  # noqa: E731  some drives keep only even seconds
    names = {d.name for d in _users_in(old)}
    for d in _users_in(new):
        if d.name not in names:
            shutil.rmtree(d)
    for d in _users_in(old):
        for at, dirs, found in os.walk(d):
            to = new / Path(at).relative_to(old)
            to.mkdir(exist_ok=True)
            for x in list(to.iterdir()):
                if x.name not in dirs and x.name not in found:
                    shutil.rmtree(x) if x.is_dir() else x.unlink()
            for n in found:
                if t.stop:
                    raise InterruptedError
                src, dst = Path(at) / n, to / n
                try:
                    if dst.exists() and same(src.stat(), dst.stat()):
                        t.done += dst.stat().st_size
                        continue
                    dst.unlink(missing_ok=True)
                    files.copy_file(src, dst, t)
                except FileNotFoundError:
                    pass  # deleted or renamed meanwhile; the second round sees that
