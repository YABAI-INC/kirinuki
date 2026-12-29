"""Cloud services and network folders, by way of rclone (https://rclone.org), a separate program.

A connection is one account or server. Its passwords and keys are in data/storage/<id>.conf, readable only by the app, and never in
the database, so they are not in backups either. A folder on a connection can appear in the tree: it is mounted at
data/mounts/<folder>, after which it is an ordinary path to the rest of the app. sync.py keeps folders alike."""
import base64
import hashlib
import io
import ipaddress
import json
import os
import platform
import re
import secrets
import shutil
import socket
import stat
import subprocess
import threading
import time
import zipfile
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import APIRouter, Body, Depends, HTTPException, Request

from . import auth, config, jobs, library, settings, system
from .db import one, rows, run
from .ops import Limiter, log, record

api = APIRouter(prefix="/api/storage")
User, Admin = Depends(auth.current), Depends(auth.admin)
VERSION = "1.76.1"
SUMS = {"linux-amd64": "76e009a1d5d9325eeec3f9e0f6140c48f7b06a8cc66cec4d8ce8f1024ffa6c31",
        "linux-arm64": "3eef4b7ed3f71f9d8c37ab63939caafb35f61441819bb91c53b4ce5c1181c698",
        "osx-amd64": "e87e6578a46f1f4fc6c47f06cc998b738c6ef4499ead8409f1a85fef63386213",
        "osx-arm64": "f8a11796fca19cf93e8f2ea9975c63ce976b48975af3f3ccf734441479eac292",
        "windows-amd64": "dd427474e0cdb8bf1461c742340c893f153ec7bede92e5c1c80659248ec1dfa8",
        "windows-arm64": "66b5f01604aa913284689a6b0c1111523c4d8317d47650232cf995a9fe50f805"}
EXE = "rclone.exe" if system.WINDOWS else "rclone"
CACHE_GB = int(os.environ.get("KIRINUKI_NETWORK_CACHE_GB", "10"))  # parts of remote files kept on this disk, per folder

# What a person may fill in. Anything else rclone knows, some of which runs commands or reads local files, is refused.
SERVERS = {
    "smb": dict(need=("host",), may=("port", "user", "pass", "domain", "share"), fixed={}),
    "sftp": dict(need=("host", "user"), may=("port", "pass", "key_pem", "key_file_pass"), fixed={"shell_type": "none", "disable_hashcheck": "true"}),
    "ftp": dict(need=("host",), may=("port", "user", "pass", "explicit_tls"), fixed={}),
    "webdav": dict(need=("url",), may=("vendor", "user", "pass"), fixed={}),
    "s3": dict(need=("access_key_id", "secret_access_key"), may=("provider", "endpoint", "region"), fixed={}),
}
SECRET = ("pass", "key_file_pass")  # besides key_pem; rclone wants these scrambled
CLOUDS = {
    "drive": dict(auth="https://accounts.google.com/o/oauth2/v2/auth", token="https://oauth2.googleapis.com/token",
                  scope="https://www.googleapis.com/auth/drive", extra=dict(access_type="offline", prompt="consent"), fixed={"scope": "drive"}),
    "onedrive": dict(auth="https://login.microsoftonline.com/common/oauth2/v2.0/authorize", token="https://login.microsoftonline.com/common/oauth2/v2.0/token",
                     scope="Files.ReadWrite.All offline_access User.Read", extra=dict(prompt="select_account"), fixed={}),
    "dropbox": dict(auth="https://www.dropbox.com/oauth2/authorize", token="https://api.dropboxapi.com/oauth2/token", scope="",
                    extra=dict(token_access_type="offline"), fixed={}),
}
_tries = Limiter(30, 600)


# ---- the program itself
def folder():
    d = config.DATA.resolve() / "storage"
    d.mkdir(parents=True, exist_ok=True)
    d.chmod(0o700)
    return d


def tool():
    """Our own copy, or one that is installed and new enough."""
    mine = config.DATA.resolve() / "bin" / EXE
    if mine.is_file():
        return str(mine)
    found = shutil.which("rclone")
    return found if found and _version(found) >= (1, 70) else None


_versions = {}


def _version(exe):
    if exe not in _versions:
        try:
            m = re.search(r"v(\d+)\.(\d+)", subprocess.run([exe, "version"], capture_output=True, text=True, timeout=20).stdout)
            _versions[exe] = tuple(map(int, m.groups())) if m else (0, 0)
        except (OSError, subprocess.SubprocessError):
            _versions[exe] = (0, 0)
    return _versions[exe]


@api.post("/tool")
def install(u=Admin):
    """Fetch the exact release this was tested with, and refuse it unless it is byte for byte the published one."""
    kind = f"{'osx' if system.MAC else 'windows' if system.WINDOWS else 'linux'}-{dict(x86_64='amd64', amd64='amd64', aarch64='arm64', arm64='arm64').get(platform.machine().lower())}"
    if kind not in SUMS:
        raise HTTPException(400, "No prebuilt rclone package exists for this system. Install rclone 1.70 or later manually.")
    try:
        r = httpx.get(f"https://downloads.rclone.org/v{VERSION}/rclone-v{VERSION}-{kind}.zip", timeout=120, follow_redirects=True).raise_for_status()
    except httpx.HTTPError as e:
        raise HTTPException(502, f"The download failed: {e}")
    if hashlib.sha256(r.content).hexdigest() != SUMS[kind]:
        raise HTTPException(502, "The download failed verification and was discarded")
    out = config.DATA.resolve() / "bin" / EXE
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        tmp = out.with_suffix(".new")
        tmp.write_bytes(z.read(next(n for n in z.namelist() if n.endswith("/" + EXE))))
    tmp.chmod(0o755)
    tmp.replace(out)
    record(u, "Installed rclone", VERSION)
    manager.wake.set()


def conf(cid):
    return folder() / f"{int(cid)}.conf"


def command(cid, *args):
    exe = tool()
    if not exe:
        raise HTTPException(409, "Storage connections are not configured on this server. An administrator can set them up under Connections.")
    return [exe, "--config", str(conf(cid)), "--contimeout", "15s", "--timeout", "60s", "--retries", "2", "--low-level-retries", "4", *args]


def environment():
    return {k: v for k, v in os.environ.items() if not k.startswith(("RCLONE_", "KIRINUKI_"))}


def call(cid, *args, timeout=45, data=None):
    """Run rclone to the end and return what it printed. Raises an HTTPException in plain words."""
    try:
        r = subprocess.run(command(cid, *args), capture_output=True, text=True, timeout=timeout, env=environment(),
                           **(dict(input=data) if data is not None else dict(stdin=subprocess.DEVNULL)))
    except subprocess.TimeoutExpired:
        raise HTTPException(504, "The service did not respond in time")
    if r.returncode:
        raise HTTPException(502, plain(r.stderr))
    return r.stdout


SAYS = ((r"LOGON_FAILURE|logon is invalid|unable to authenticate|530 |401 Unauthorized|SignatureDoesNotMatch|InvalidAccessKeyId|bad username", "The user name or password was rejected"),
        (r"invalid_grant|token expired|expired_access_token|empty token|invalid_client|oauth2:", "The sign-in has expired. Sign in to this service again."),
        (r"no such host|server misbehaving|name resolution", "The host name could not be resolved. Try its IP address, such as 192.168.1.20."),
        (r"connection refused", "The host responded, but does not offer this service on that port"),
        (r"i/o timeout|deadline exceeded|no route to host|network is unreachable|host is down", "No response from this address. Check that the device is on and that no firewall or router blocks the connection."),
        (r"BAD_NETWORK_NAME|directory not found|object not found|path_not_found|itemNotFound", "The remote folder does not exist"),
        (r"ACCESS_DENIED|permission denied|403 Forbidden|AccessDenied", "The service denied access to this folder"),
        (r"host key|knownhosts", "The server's identity has changed. If this is expected, remove the connection and add it again."),
        (r"storageQuotaExceeded|insufficient_space|quotaLimitReached", "The storage quota of the service is exhausted"),
        (r"max-delete|too many deletes", "Stopped because an unusually large number of files would have been deleted"))


def plain(text):
    for pattern, words in SAYS:
        if re.search(pattern, text, re.I):
            return words
    last = [x for x in text.strip().splitlines() if x.strip()]
    line = re.sub(r"^\S+ \S+ [A-Z]+ ?: ", "", last[-1]) if last else "no reason was given"
    return f"The service returned: {line[:200]}"


# ---- who may connect to what
def allowed(u):
    if u["admin"]:
        return [*CLOUDS, *SERVERS]
    return {"off": [], "cloud": [*CLOUDS], "public": [*CLOUDS, "smb", "sftp", "ftp"], "near": [*CLOUDS, "smb", "sftp", "ftp"], "any": [*CLOUDS, *SERVERS]}[settings.get("storage")]


def _address(host, u, near=False):
    """What to connect to. People who are not admins must not reach machines on the server's own network through the app from outside,
    so for them the name is looked up and checked here, and the address that was checked is the one that is used. `near`: they are on
    that network themselves, where they could reach the machine without us."""
    if u["admin"] or settings.get("storage") == "any":
        return host
    try:
        found = {x[4][0] for x in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)}
    except OSError:
        raise HTTPException(400, "The host name could not be resolved")
    at = {a: ipaddress.ip_address(a.split("%")[0]) for a in found}
    good = [a for a, ip in at.items() if ip.is_global or near and auth.home(getattr(ip, "ipv4_mapped", None) or ip)]
    if not good or len(good) != len(found):
        if settings.get("storage") == "near":
            raise HTTPException(403, "This is a private address. Devices on the network of this server can only be added from that network, using the local address of Kirinuki. For a device elsewhere, use its public address with the port forwarded.")
        raise HTTPException(403, "This is a private address on the network of this server. Use the public address of your router or server, with the port forwarded.")
    return sorted(good, key=lambda a: ":" in a)[0]


def _write(cid, values):
    for k, v in values.items():
        if re.search(r"[\x00-\x1f]", str(v)):
            raise HTTPException(400, f"{k} contains characters that cannot be used")
    f = conf(cid)
    tmp = f.with_suffix(".new")
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as h:
        h.write("[s]\n" + "".join(f"{k} = {v}\n" for k, v in values.items() if str(v) != ""))
    tmp.replace(f)


def _read(cid):
    try:
        return dict(line.split(" = ", 1) for line in conf(cid).read_text().splitlines() if " = " in line)
    except FileNotFoundError:
        raise HTTPException(409, "The credentials for this connection are missing. Remove the connection and add it again.")


def ready(cid):
    """Before each use: the address behind a home network's name changes, and must still be one its owner may reach."""
    if cid == 0:  # the server's own bucket
        return None
    c = one("SELECT * FROM connections WHERE id=?", cid)
    if not c:
        raise HTTPException(404, "Connection not found")
    u = one("SELECT * FROM users WHERE id=?", c["user_id"])
    if c["kind"] not in allowed(u):
        raise HTTPException(403, "An administrator has disabled this connection type")
    if c["host"] and c["kind"] in ("smb", "sftp", "ftp"):
        v = _read(cid)
        near = bool(c["near"]) and settings.get("storage") == "near"
        a = _address(c["host"], u, near)
        if near and a != v.get("host") and not ipaddress.ip_address(a.split("%")[0]).is_global:  # or a name could be pointed at another device later, from outside
            raise HTTPException(403, "The device has a new address. Edit the connection while you are on the same network as the server.")
        if v.get("host") != a:
            _write(cid, {**v, "host": a})
    return c


def mine(cid, u):
    c = one("SELECT * FROM connections WHERE id=? AND user_id=?", cid, u["id"])
    if not c:
        raise HTTPException(404, "Connection not found")
    return c


def clean_remote(path):
    parts = [p for p in str(path).split("/") if p]
    if any(p in (".", "..") or re.search(r"[\x00-\x1f]", p) for p in parts):
        raise HTTPException(400, "Invalid folder path")
    return "/".join(parts)


# ---- connections
def _values(kind, fields, u, old=None, near=False):
    k, given = SERVERS[kind], {a: str(b).strip() if a != "pass" else str(b) for a, b in fields.items() if b not in (None, "")}
    if bad := set(given) - set(k["need"]) - set(k["may"]):
        raise HTTPException(400, f"Unknown field: {sorted(bad)[0]}")
    if missing := [n for n in k["need"] if not given.get(n)]:
        raise HTTPException(400, f"Fill in {missing[0].replace('_', ' ')}")
    host = given.get("host", "")
    if host and not re.fullmatch(r"[\w.:%-]{1,253}", host):
        raise HTTPException(400, "Enter only the host name or IP address, such as 192.168.1.20")
    if given.get("port") and not (given["port"].isdigit() and 0 < int(given["port"]) < 65536):
        raise HTTPException(400, "The port must be a number up to 65535")
    if kind in ("webdav", "s3") and (url := given.get("url") or given.get("endpoint")):
        host = urlsplit(url if "//" in url else "https://" + url).hostname or ""
        if kind == "webdav" and not re.match(r"https?://", url):
            raise HTTPException(400, "The address must start with https:// or http://")
    if kind == "webdav" and given.setdefault("vendor", "other") not in ("other", "nextcloud", "owncloud", "infinitescale", "sharepoint", "fastmail", "rclone"):
        raise HTTPException(400, "Unknown WebDAV server type")
    if kind == "s3":
        given.setdefault("provider", "Other" if given.get("endpoint") else "AWS")
    if kind == "sftp" and not given.get("pass") and not given.get("key_pem") and not (old or {}).get("pass") and not (old or {}).get("key_pem"):
        raise HTTPException(400, "Enter a password or a private key")  # otherwise rclone would offer the server's own SSH keys
    if kind == "sftp" and "key_pem" in given:
        given["key_pem"] = given["key_pem"].replace("\r", "").strip().replace("\n", "\\n")
    if not given.get("user") and kind in ("smb", "ftp"):  # otherwise rclone sends the name of the account the app runs as
        given["user"] = dict(smb="guest", ftp="anonymous")[kind]
    if kind in ("smb", "sftp", "ftp"):
        given["host"] = _address(host, u, near)
    for s in SECRET:
        if given.get(s):
            given[s] = subprocess.run([tool(), "obscure", "-"], input=given[s], capture_output=True, text=True, timeout=20, check=True).stdout.strip()
        elif old and old.get(s):
            given[s] = old[s]
    if share := given.pop("share", ""):  # kept in a field rclone ignores; some servers do not list what they share
        given["description"] = clean_remote(share.replace("\\", "/"))
    for s in ("key_pem", "secret_access_key"):
        if old and old.get(s) and not given.get(s):
            given[s] = old[s]
    return dict(type=kind, **k["fixed"], **given), host


def _try(cid, kind):
    at = _read(cid).get("description", "") if kind == "smb" else ""
    if kind == "sftp":  # remember who the server is, and refuse an impostor from then on
        call(cid, "lsf", "s:", "--dirs-only", "--max-depth", "1", "--sftp-pin-host-key")
        return
    try:
        call(cid, "lsf", f"s:{at}", "--dirs-only", "--max-depth", "1")
    except HTTPException as e:
        if kind == "smb" and not at and "srvsvc" in e.detail:
            raise HTTPException(502, "Sign-in succeeded, but the server does not list its shares. Enter the share name.")
        raise


def _have_tool():
    if not tool():
        raise HTTPException(409, "Storage connections are not configured on this server. An administrator can set them up under Connections.")


@api.get("")
def overview(request: Request, u=User):
    apps = _apps()
    return dict(tool=bool(tool()), allowed=allowed(u), redirect=redirect(request),
                apps={k: dict(ready=bool(apps.get(k)), client_id=apps.get(k, {}).get("client_id", "") if u["admin"] else "") for k in CLOUDS},
                connections=rows("SELECT id,kind,name,host,account,(SELECT count(*) FROM folders WHERE connection_id=connections.id) folders,"
                                 "(SELECT count(*) FROM syncs WHERE connection_id=connections.id) syncs FROM connections WHERE user_id=? ORDER BY name", u["id"]))


def _near(request):
    return settings.get("storage") == "near" and auth.near(request)


@api.post("/connections")
def connect(request: Request, kind: str = Body(), name: str = Body(""), fields: dict = Body(), u=User):
    _have_tool()
    if kind not in SERVERS or kind not in allowed(u):
        raise HTTPException(403, "This connection type is not allowed on this server")
    if _tries.full(u["id"]):  # not a tool for guessing passwords or looking for open ports
        raise HTTPException(429, "Too many attempts. Try again in a few minutes.")
    _tries.add(u["id"])
    near = _near(request)
    values, host = _values(kind, fields, u, near=near)
    cid = run("INSERT INTO connections(user_id,kind,name,host,account,near) VALUES(?,?,?,?,?,?)", u["id"], kind,
              name.strip()[:60] or host or "S3", host, str(fields.get("user") or "")[:100], near).lastrowid
    try:
        _write(cid, values)
        _try(cid, kind)
    except BaseException:
        run("DELETE FROM connections WHERE id=?", cid)
        conf(cid).unlink(missing_ok=True)
        raise
    record(u, "Connected storage", f"{kind} {host}", auth.address(request))
    return dict(id=cid)


@api.patch("/connections/{cid}")
def change(cid: int, request: Request, name: str | None = Body(None), fields: dict | None = Body(None), u=User):
    c = mine(cid, u)
    if name is not None and name.strip():
        run("UPDATE connections SET name=? WHERE id=?", name.strip()[:60], cid)
    if fields and c["kind"] in SERVERS:
        old = _read(cid)
        same = str(fields.get("host") or urlsplit(str(fields.get("url") or "")).hostname or "") == c["host"]
        near = _near(request)
        values, host = _values(c["kind"], fields, u, old if same else None, near)  # a saved password is never sent to another computer
        if same and old.get("host_keys"):
            values["host_keys"] = old["host_keys"]
        _write(cid, values)
        try:
            _try(cid, c["kind"])
        except BaseException:
            _write(cid, old)
            raise
        run("UPDATE connections SET host=?, account=?, near=? WHERE id=?", host, str(fields.get("user") or "")[:100], near, cid)
    for f in rows("SELECT id FROM folders WHERE connection_id=?", cid):
        manager.again(f["id"])


@api.delete("/connections/{cid}")
def disconnect(cid: int, request: Request, u=User):
    c = mine(cid, u)
    _end(cid)
    record(u, "Removed storage", c["name"], auth.address(request))


def _end(cid):
    from . import sync
    for s in rows("SELECT id FROM syncs WHERE connection_id=?", cid):
        sync.stop(s["id"], wait=True)
    run("DELETE FROM connections WHERE id=?", cid)
    manager.wake.set()  # folders that are no longer listed are disconnected
    conf(cid).unlink(missing_ok=True)


def forget(user_id):
    """Before an account is deleted."""
    for c in rows("SELECT id FROM connections WHERE user_id=?", user_id):
        _end(c["id"])


@api.get("/browse")
def browse(connection: int | None = None, path: str = "", u=User):
    """Folders to choose from, on a connection or, for admins, on this computer."""
    if connection is not None:
        c = mine(connection, u)
        ready(connection)
        at = clean_remote(path)
        if not at and c["kind"] == "smb" and (share := _read(connection).get("description")):
            return dict(path="", up=None, dirs=[share.split("/")[0]], places=[])
        found = json.loads(call(connection, "lsjson", f"s:{at}", "--dirs-only", "--max-depth", "1", "--no-modtime", "--no-mimetype") or "[]")
        return dict(path=at, up=at.rpartition("/")[0] if at else None, dirs=sorted((d["Name"] for d in found if not d["Name"].startswith(".")), key=str.lower), places=[])
    if not u["admin"]:
        raise HTTPException(403, "Only administrators can browse folders on the server")
    from . import files, hw
    home = os.path.expanduser("~")
    places = [home, *(str(d) for d in sorted(os.scandir("/mnt") if hw.WSL else [], key=lambda d: d.name) for d in [d.path] if re.fullmatch(r"/mnt/[a-z]", d) and os.path.ismount(d))]
    if system.WINDOWS:
        places += [d for d in map("{}:\\".format, "ABCDEFGHIJKLMNOPQRSTUVWXYZ") if os.path.isdir(d)]
    places += [d for d in ("/Volumes", "/media", "/mnt") if not hw.WSL and os.path.isdir(d)]
    p = files.local_path(path) if path else files.local_path(home)
    try:
        dirs = sorted((d.name for d in os.scandir(p) if not d.name.startswith((".", "$")) and _is_dir(d)), key=str.lower)
    except OSError:
        raise HTTPException(403, "Access to this folder was denied by the operating system")
    return dict(path=str(p), up=str(p.parent) if p.parent != p else None, dirs=dirs, places=places)


def _is_dir(d):
    try:
        return d.is_dir()
    except OSError:
        return False


@api.post("/connections/{cid}/folders")
def add_folder(cid: int, path: str = Body(""), name: str = Body(""), read_only: bool = Body(False), opts: dict = Body({}), u=User):
    """Show a folder of this connection in the tree, and index what is in it."""
    c, at = mine(cid, u), clean_remote(path)
    ready(cid)
    if c["kind"] == "smb" and not at:
        raise HTTPException(400, "Select one of the shares")
    if not can_mount():
        raise HTTPException(409, "This server cannot show network folders, because FUSE is missing. On Linux install the package fuse3; on a Mac, macFUSE; on Windows, WinFsp.")
    for f in rows("SELECT remote FROM folders WHERE connection_id=?", cid):
        a, b = f["remote"] + "/" if f["remote"] else "", at + "/" if at else ""
        if a.startswith(b) or b.startswith(a):
            raise HTTPException(409, "The folder overlaps one that is already linked")
    call(cid, "lsf", f"s:{at}", "--dirs-only", "--max-depth", "1")
    fid = run("INSERT INTO folders(user_id,path,opts,name,connection_id,remote,read_only) VALUES(?,?,?,?,?,?,?)", u["id"], f"new:{secrets.token_hex(8)}",
              json.dumps(library.options(opts)), name.strip()[:80] or at.rsplit("/", 1)[-1] or c["name"], cid, at, int(read_only)).lastrowid
    run("UPDATE folders SET path=? WHERE id=?", str(mount_point(fid)), fid)
    manager.again(fid)
    return dict(id=fid, task=look(fid, u, wait=40))


def look(fid, u, wait=0):
    """Look for videos in a network folder. This can take minutes, so it is a task."""
    from . import files

    def work(t):
        until = time.time() + wait
        while not one("SELECT online FROM folders WHERE id=?", fid)["online"]:
            if time.time() > until or t.stop:
                raise HTTPException(409, manager.error.get(fid) or "This folder is not connected")
            time.sleep(0.5)
        r = library.scan(fid)
        jobs.wake()
        return describe(r)
    f = one("SELECT name FROM folders WHERE id=?", fid)
    return files.start(u["id"], f"Scanning for videos in {f['name']}", work).id


def describe(r):
    n = r["total"]
    more = [f"{r[k]} {w}" for k, w in (("added", "new"), ("moved", "moved"), ("removed", "gone")) if r[k]] + ([f"{len(r['failed'])} unreadable"] if r["failed"] else [])
    return f"Found {n} {'video' if n == 1 else 'videos'}" + (": " + ", ".join(more) if more else "")


# ---- signing in to cloud services
def redirect(request):
    return auth.base_url(request) + "/connected"


def _apps():
    try:
        return json.loads((folder() / "apps.json").read_text())
    except (OSError, ValueError):
        return {}


@api.put("/apps/{kind}")
def register(kind: str, client_id: str = Body(), client_secret: str = Body(""), u=Admin):
    """The app's own registration with Google, Microsoft or Dropbox, which their sign-in pages require."""
    if kind not in CLOUDS:
        raise HTTPException(404)
    apps, cid, sec = _apps(), client_id.strip(), client_secret.strip()
    if not cid:
        apps.pop(kind, None)
    elif not re.fullmatch(r"[\x21-\x7e]{5,300}", cid) or not re.fullmatch(r"[\x21-\x7e]{0,300}", sec):
        raise HTTPException(400, "Invalid app ID or secret")
    else:
        apps[kind] = dict(client_id=cid, client_secret=sec or (apps.get(kind) or {}).get("client_secret", ""))
    tmp = folder() / "apps.new"
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as h:
        json.dump(apps, h)
    tmp.replace(folder() / "apps.json")


_leaving = {}  # state: what we asked for, while somebody is on the service's own page


@api.post("/signin")
def signin(request: Request, kind: str = Body(), connection: int | None = Body(None), u=User):
    _have_tool()
    if kind not in CLOUDS or kind not in allowed(u):
        raise HTTPException(403, "This service is not allowed on this server")
    app = _apps().get(kind)
    if not app:
        raise HTTPException(409, "An administrator must register this service first")
    if connection is not None and mine(connection, u)["kind"] != kind:
        raise HTTPException(400, "The connection belongs to a different service")
    for k in [k for k, v in _leaving.items() if time.time() - v["at"] > 900]:
        _leaving.pop(k, None)
    state, proof, c = secrets.token_urlsafe(32), secrets.token_urlsafe(64), CLOUDS[kind]
    _leaving[state] = dict(at=time.time(), user=u["id"], kind=kind, connection=connection, proof=proof, redirect=redirect(request))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(proof.encode()).digest()).rstrip(b"=").decode()
    return dict(url=c["auth"] + "?" + urlencode({"client_id": app["client_id"], "redirect_uri": redirect(request), "response_type": "code", "state": state,
                                                 "code_challenge": challenge, "code_challenge_method": "S256", **({"scope": c["scope"]} if c["scope"] else {}), **c["extra"]}))


@api.post("/signedin")
def signedin(request: Request, state: str = Body(), code: str = Body(""), error: str = Body(""), u=User):
    s = _leaving.pop(state, None)
    if not s or s["user"] != u["id"] or time.time() - s["at"] > 900:
        raise HTTPException(400, "This sign-in has expired. Start again from Connections.")
    if error or not code:
        raise HTTPException(400, "The service denied access" + (f" ({error[:80]})" if error else ""))
    kind, app = s["kind"], _apps().get(s["kind"]) or {}
    try:
        r = httpx.post(CLOUDS[kind]["token"], timeout=30, data=dict(client_id=app.get("client_id", ""), client_secret=app.get("client_secret", ""),
                                                                    code=code, grant_type="authorization_code", redirect_uri=s["redirect"], code_verifier=s["proof"]))
        t = r.json()
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "The service could not be reached to complete the sign-in. Try again.")
    if r.status_code != 200 or not t.get("access_token"):
        raise HTTPException(502, f"The service rejected the sign-in: {str(t.get('error_description') or t.get('error') or r.status_code)[:200]}")
    if not t.get("refresh_token"):
        raise HTTPException(502, "The service granted access for one hour only. Remove Kirinuki from your account's connected apps, then sign in again.")
    ends = datetime.now(timezone.utc) + timedelta(seconds=int(t.get("expires_in", 3600)))
    values = dict(type=kind, client_id=app["client_id"], client_secret=app.get("client_secret", ""), **CLOUDS[kind]["fixed"], token=json.dumps(
        dict(access_token=t["access_token"], token_type="Bearer", refresh_token=t["refresh_token"], expiry=ends.isoformat())))
    who, more = _account(kind, t["access_token"])
    values.update(more)
    cid = s["connection"]
    if cid is None or not one("SELECT 1 FROM connections WHERE id=? AND user_id=?", cid, u["id"]):
        label = dict(drive="Google Drive", onedrive="OneDrive", dropbox="Dropbox")[kind]
        cid = run("INSERT INTO connections(user_id,kind,name,account) VALUES(?,?,?,?)", u["id"], kind, label, who).lastrowid
    else:
        run("UPDATE connections SET account=? WHERE id=?", who, cid)
    _write(cid, values)
    for f in rows("SELECT id FROM folders WHERE connection_id=?", cid):
        manager.again(f["id"])
    record(u, "Connected storage", kind, auth.address(request))
    return dict(id=cid, kind=kind)


def _account(kind, token):
    """Whose account this is, to tell two apart, and what OneDrive needs to know."""
    h = {"authorization": f"Bearer {token}"}
    try:
        if kind == "drive":
            r = httpx.get("https://www.googleapis.com/drive/v3/about?fields=user(emailAddress)", headers=h, timeout=20).raise_for_status().json()
            return r["user"]["emailAddress"], {}
        if kind == "dropbox":
            r = httpx.post("https://api.dropboxapi.com/2/users/get_current_account", headers=h, timeout=20).raise_for_status().json()
            return r["email"], {}
        r = httpx.get("https://graph.microsoft.com/v1.0/me/drive", headers=h, timeout=20).raise_for_status().json()
        owner = (r.get("owner") or {}).get("user") or {}
        return owner.get("email") or owner.get("displayName") or "", dict(drive_id=r["id"], drive_type=r["driveType"])
    except (httpx.HTTPError, KeyError, ValueError) as e:
        log.warning("Could not ask %s whose account it is: %s", kind, e)
        if kind == "onedrive":
            raise HTTPException(502, "Sign-in succeeded, but Microsoft did not return a OneDrive account. Try again.")
        return "", {}


# ---- network folders as ordinary folders
def mount_point(fid):
    return config.DATA.resolve() / "mounts" / str(int(fid))


def can_mount():
    if system.WINDOWS:
        return any(os.path.isdir(os.path.join(os.environ.get(v, "?"), "WinFsp")) for v in ("ProgramFiles(x86)", "ProgramFiles"))
    if system.MAC:
        return os.path.exists("/Library/Filesystems/macfuse.fs")
    try:
        return stat.S_ISCHR(os.stat("/dev/fuse").st_mode) and bool(shutil.which("fusermount3") or shutil.which("fusermount"))
    except OSError:
        return False


def state(f):
    return dict(online=bool(f["online"]), error="" if f["online"] else manager.error.get(f["id"], ""))


def _mounted(p):
    return os.path.isdir(p) if system.WINDOWS else os.path.ismount(p)  # on Windows the folder only exists while it is connected


def _unmount(p):
    if system.WINDOWS:
        return  # it goes away with the program behind it
    for c in (["fusermount3", "-uz"], ["fusermount", "-uz"], ["umount", "-f"]):
        if os.path.ismount(p) or _stale(p):
            try:
                subprocess.run([*c, str(p)], capture_output=True, timeout=20)
            except (OSError, subprocess.SubprocessError):
                pass


def _stale(p):
    """A mount whose program has died answers every question with an error."""
    try:
        os.stat(p)
        return False
    except FileNotFoundError:
        return False
    except OSError:
        return True


class Manager(threading.Thread):
    """Keeps every network folder connected, and starts syncs when they are due."""

    def __init__(self):
        super().__init__(name="storage", daemon=True)
        self.stop, self.wake = threading.Event(), threading.Event()
        self.live, self.error, self.wait, self.redo, self.checking = {}, {}, {}, set(), set()

    def again(self, fid):
        """Connect afresh, because something about it has changed."""
        self.redo.add(fid)
        self.wait.pop(fid, None)
        self.wake.set()

    def run(self):
        run("UPDATE folders SET online=0 WHERE online=1")
        self.mark(0, 0)
        for p in (config.DATA.resolve() / "mounts").glob("*"):
            _unmount(p)  # left behind by a crash
        while not self.stop.is_set():
            try:
                self.step()
                from . import sync
                sync.due()
            except Exception:
                log.exception("Looking after network folders failed; trying again")
            self.wake.wait(2)
            self.wake.clear()
        for fid in list(self.live):
            self.close(fid)

    def mark(self, fid, on):
        if fid:
            run("UPDATE folders SET online=? WHERE id=?", int(on), fid)
        else:  # does nothing unless uploads live there
            run("UPDATE settings SET value=? WHERE key='bucket'", str(int(on)))

    def close(self, fid):
        p = self.live.pop(fid, None)
        self.mark(fid, 0)
        if p and p["process"].poll() is None:
            p["process"].terminate()
            try:
                p["process"].wait(15)
            except subprocess.TimeoutExpired:
                p["process"].kill()
                p["process"].wait()
        _unmount(mount_point(fid))
        try:
            mount_point(fid).rmdir()
        except OSError:
            pass

    def step(self):
        want = {f["id"]: f for f in rows("SELECT * FROM folders WHERE connection_id IS NOT NULL")}
        if conf(0).exists():
            on = one("SELECT value FROM settings WHERE key='bucket'")
            want[0] = dict(id=0, connection_id=0, remote="", read_only=0, online=int(on["value"]) if on else int(not self.error.get(0, "?")))
        for fid in [i for i in self.live if i not in want or i in self.redo]:
            self.close(fid)
            if fid not in want:
                shutil.rmtree(folder() / "cache" / str(fid), ignore_errors=True)
        self.redo.clear()
        for fid, f in want.items():
            m = self.live.get(fid)
            if m is None:
                if time.time() >= self.wait.get(fid, (0, 0))[0]:
                    self.open(f)
            elif m["process"].poll() is not None:
                self.failed(fid, self.reason(fid))
            elif not m["up"] and _mounted(mount_point(fid)):
                m["up"] = True
                if not fid:  # people's uploads should not wait for the first check
                    self.mark(0, 1)
                    self.error[0] = ""
                    jobs.wake()
                self.check(f)
            elif not m["up"] and time.time() - m["at"] > 60:
                self.failed(fid, "The service did not respond in time")
            elif m["up"] and time.time() - m["checked"] > (120 if f["online"] else 20):
                self.check(f)

    def open(self, f):
        fid, p = f["id"], mount_point(f["id"])
        try:
            ready(f["connection_id"])
            (p.parent if system.WINDOWS else p).mkdir(parents=True, exist_ok=True)
            with open(folder() / f"mount-{fid}.log", "wb") as out:
                cmd = command(f["connection_id"], "mount", f"s:{f['remote']}", str(p), "--vfs-cache-mode", "full", "--cache-dir", str(folder() / "cache" / str(fid)),
                              "--vfs-cache-max-size", f"{CACHE_GB}G", "--vfs-cache-max-age", "72h", "--vfs-cache-min-free-space", "5G", "--vfs-write-back", "1s",
                              "--dir-cache-time", "60s", "--poll-interval", "30s", "--vfs-read-chunk-size", "16M", "--umask", "077", "--drive-skip-gdocs",
                              "--devname", f"kirinuki-{fid}", *(["--read-only"] if f["read_only"] else []))
                self.live[fid] = dict(process=subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=out, env=environment(), **system.tied()),
                                      at=time.time(), up=False, checked=0)
        except HTTPException as e:
            self.failed(fid, e.detail)
        except OSError as e:
            self.failed(fid, f"Could not connect: {e.strerror or e}")

    def reason(self, fid):
        try:
            return plain((folder() / f"mount-{fid}.log").read_text("utf-8", "replace")[-3000:])
        except OSError:
            return "Connection lost"

    def failed(self, fid, why):
        self.close(fid)
        tries = self.wait.get(fid, (0, 0))[1] + 1
        self.wait[fid] = time.time() + min(300, 5 * 2 ** tries), tries
        if self.error.get(fid) != why:
            log.warning("Network folder %d is not connected: %s", fid, why)
        self.error[fid] = why

    def check(self, f):
        """A mount can be up while the server behind it is not. Asked on the side, because the answer can take a while."""
        fid, m = f["id"], self.live[f["id"]]
        m["checked"] = time.time()
        if fid in self.checking:
            return
        self.checking.add(fid)

        def ask():
            try:
                call(f["connection_id"], "lsf", f"s:{f['remote']}", "--dirs-only", "--max-depth", "1", timeout=60)
                ok, why = 1, ""
            except HTTPException as e:
                ok, why = 0, e.detail
            finally:
                self.checking.discard(fid)
            if self.live.get(fid) is not m:
                return
            self.error[fid] = why
            if ok:
                self.wait.pop(fid, None)
            self.mark(fid, ok)
            if ok != f["online"]:
                log.info("Network folder %d is %s", fid, "connected" if ok else f"not answering: {why}")
                jobs.wake()
        threading.Thread(target=ask, daemon=True).start()


manager = Manager()
