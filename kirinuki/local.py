"""Kirinuki as a program on somebody's own computer. It opens in a window of its own without a password, closes when it is no longer
used, and can be opened to other people, who connect with a code.

A code is an address and a one-time invitation, such as 192.168.1.20:8766/BCDF-GHJK-LM, so it works without any service in between."""
import asyncio
import contextlib
import json
import logging
import os
import plistlib
import secrets
import shutil
import socket
import subprocess
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Request, Response

from . import auth, config, settings, system, update
from .db import one, run

ON = os.environ.get("KIRINUKI_LOCAL") == "1"
LOOP = ("127.0.0.1", "::1")
LAUNCHER = os.environ.get("KIRINUKI_LAUNCHER", "")  # the program the user starts
QUIET = 15 * 60  # seconds without a word from any window before it closes
log = logging.getLogger("kirinuki")


def beside(request):
    """Whether this comes from the person at this computer, and Kirinuki runs as their own program"""
    return ON and auth.address(request) in LOOP


def here(request: Request):
    """Only for the person at this computer, and only when it runs as their own program."""
    if not beside(request):
        raise HTTPException(404)


api = APIRouter(prefix="/api/local", dependencies=[Depends(here)])
Owner = Depends(auth.admin)
_seen = time.monotonic()
_quit = threading.Event()


def touch():
    global _seen
    _seen = time.monotonic()


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        f.write(text)


# ---- getting in without a password: whoever can read the owner's files is the owner
def _running():
    return config.DATA / "running.json"


def _owner():
    u = one("SELECT * FROM users WHERE admin=1 AND active=1 ORDER BY id")
    if not u:
        auth.create_user("Me", secrets.token_urlsafe(24), True)
        settings.put("open", True)
        u = one("SELECT * FROM users WHERE admin=1 ORDER BY id")
    return u


@api.post("/door")
def door(key: str = Header(alias="x-kirinuki-door")):
    """For the launcher: a way in that works once, for a minute, so that nothing lasting is seen in the list of running programs."""
    if not secrets.compare_digest(key.encode(), json.loads(_running().read_text())["key"].encode()):
        raise HTTPException(403)
    return dict(token=auth.make_link("enter", 1 / 60, _owner()["id"]))


@api.post("/enter")
def enter(request: Request, response: Response, token: str = Body(embed=True)):
    from .accounts import _enter
    return _enter(one("SELECT * FROM users WHERE id=?", auth.use_link("enter", token)["user_id"]), request, response)


# ---- letting others in
class _Second:
    """The same app on the network beside the one only this computer can reach, in the same event loop."""

    def __init__(self):
        self.server = self.task = self.port = None

    async def start(self, app):
        import uvicorn

        class Quiet(uvicorn.Server):
            def capture_signals(self):  # the first server looks after those
                return contextlib.nullcontext()
        s = _listen("0.0.0.0", config.PORT + 1)
        self.port = s.getsockname()[1]
        self.server = Quiet(uvicorn.Config(app, lifespan="off", log_level="warning", timeout_graceful_shutdown=3))
        self.task = asyncio.create_task(self.server.serve([s]))

    async def stop(self):
        if self.task:
            self.server.should_exit = True
            await self.task
        self.server = self.task = self.port = None


second = _Second()


def _listen(host, port):
    for p in [*range(port, port + 20), 0]:
        s = socket.socket()
        if not system.WINDOWS:  # there this would let two programs share a port
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, p))
            return s
        except OSError:
            s.close()


def addresses():
    """This computer's addresses on its own network, the one it reaches the internet through first."""
    found = []
    with contextlib.suppress(OSError), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("192.0.2.1", 9))  # sends nothing; only asks which way it would go
        found.append(s.getsockname()[0])
    with contextlib.suppress(OSError):
        found += socket.gethostbyname_ex(socket.gethostname())[2]
    return [a for a in dict.fromkeys(found) if not a.startswith("127.")]


def known_host(name):
    """While shared: this computer's names on its network. Anything else could be another site posing as us."""
    if not second.port:
        return False
    me = socket.gethostname().lower()
    return name in addresses() or name in (me, me + ".local")


def code(request, token):
    """What people type or paste to join: an address and an invitation."""
    if config.URL:
        base = config.URL
    elif second.port:
        base = f"http://{(addresses() or ['127.0.0.1'])[0]}:{second.port}"
    else:
        base = auth.base_url(request)
    return dict(code=f"{base.split('://')[1]}/{'-'.join(token[i:i + 4] for i in range(0, len(token), 4))}", url=f"{base}/#/join/{token}")


async def begin(app):
    """Called when the app starts."""
    if not ON:
        return
    if settings.get("share") and not settings.get("open"):
        await second.start(app)
    threading.Thread(target=_watch, args=(app,), daemon=True).start()


def _watch(app):
    before = time.monotonic()
    while not _quit.wait(30):
        now = time.monotonic()
        if now - before > 90:  # the computer was asleep; give windows time to show that they are there
            touch()
        before = now
        if now - _seen > QUIET and not (settings.get("stay") or second.port or one("SELECT 1 FROM jobs WHERE status IN('queued','running')") and not settings.get("paused")):
            log.info("No window has been open for a while; closing")
            _server.should_exit = True
            return


# ---- what the page can see and change
@api.get("")
def state(u=Owner):
    return dict(open=settings.get("open"), share=second.port is not None, addresses=[f"{a}:{second.port}" for a in addresses()] if second.port else [], stay=settings.get("stay"),
                autostart=autostart(), can_autostart=bool(LAUNCHER), instances=settings.get("instances"), data=str(config.DATA.resolve()), version=config.VERSION)


@api.post("/share")
async def share(request: Request, on: bool = Body(), name: str = Body(""), password: str = Body(""), u=Owner):
    """Others can reach this computer over the network. Before the first time, the owner gets a name and a password."""
    if on and settings.get("open"):
        name = auth.clean_name(name)
        if one("SELECT 1 FROM users WHERE name=? AND id<>?", name, u["id"]):
            raise HTTPException(409, "This name is already in use")
        run("UPDATE users SET pw=?, name=? WHERE id=?", auth._good_password(password, name), name, u["id"])
        settings.put("open", False)
        settings.put("signup", "invite")
    settings.put("share", on)
    if on and not second.port:
        await second.start(request.app)
    elif not on:
        await second.stop()


@api.post("/options")
def options(stay: bool | None = Body(None), start: bool | None = Body(None), u=Owner):
    if stay is not None:
        settings.put("stay", stay)
    if start is not None:
        autostart(start)


@api.put("/instances")
def instances(all: list[dict] = Body(embed=True), u=Owner):
    """Kirinuki on other computers that this person uses."""
    try:
        settings.put("instances", all)
    except ValueError as e:
        raise HTTPException(400, str(e))


@api.post("/quit")
def leave(u=Owner):
    _quit.set()
    threading.Timer(.3, lambda: setattr(_server, "should_exit", True)).start()


# ---- starting with the computer
def autostart(on=None):
    """Whether it does; with `on`, change that."""
    if not LAUNCHER:
        return False
    if system.WINDOWS:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as k:
            if on:
                winreg.SetValueEx(k, "Kirinuki", 0, winreg.REG_SZ, f'"{LAUNCHER}" --background')
            elif on is False:
                with contextlib.suppress(OSError):
                    winreg.DeleteValue(k, "Kirinuki")
            try:
                return bool(winreg.QueryValueEx(k, "Kirinuki")[0])
            except OSError:
                return False
    if system.MAC:
        f = Path.home() / "Library" / "LaunchAgents" / "app.kirinuki.plist"
        text = plistlib.dumps(dict(Label="app.kirinuki", ProgramArguments=[LAUNCHER, "--background"], RunAtLoad=True)).decode()
    else:
        f = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "autostart" / "kirinuki.desktop"
        text = f'[Desktop Entry]\nType=Application\nName=Kirinuki\nExec="{LAUNCHER}" open --background\n'
    if on:
        _write(f, text)
    elif on is False:
        f.unlink(missing_ok=True)
    return f.exists()


# ---- the window, and starting
def _browser():
    """A browser that can show a page as a window of its own. Windows always has one."""
    if system.WINDOWS:
        places = [Path(os.environ.get(v, "?"), p) for p in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe", r"BraveSoftware\Brave-Browser\Application\brave.exe")
                  for v in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
    elif system.MAC:
        places = [Path(d, f"{n}.app/Contents/MacOS/{n}") for n in ("Google Chrome", "Microsoft Edge", "Brave Browser", "Chromium") for d in ("/Applications", Path.home() / "Applications")]
    else:
        places = [Path(p) for n in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge", "brave-browser") if (p := shutil.which(n))]
    return next((str(p) for p in places if p.is_file()), None)


def show(url, window=True):
    exe = window and _browser()
    if exe:
        with contextlib.suppress(OSError):
            how = dict(creationflags=system.ALONE) if system.WINDOWS else dict(start_new_session=True)  # it may outlive us
            subprocess.Popen([exe, f"--app={url}", "--window-size=1440,900"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **how)
            return
    webbrowser.open(url)


def _ask(port, key):
    """A one-time way into the Kirinuki that is running there, or None if there is none."""
    r = urllib.request.Request(f"http://127.0.0.1:{port}/api/local/door", b"", {"x-kirinuki": "1", "x-kirinuki-door": key}, method="POST")
    with contextlib.suppress(OSError, ValueError, KeyError):
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(r, timeout=5) as a:
            return f"http://localhost:{port}/#/enter/{json.load(a)['token']}"


def _go(port, key, window):
    for _ in range(240):
        if url := _ask(port, key):
            return show(url, window)
        time.sleep(.25)


_server = None


def main(port=None, background=False, window=True):
    global _server
    with contextlib.suppress(OSError, ValueError, KeyError):
        r = json.loads(_running().read_text())
        if url := _ask(r["port"], r["key"]):  # it is already running, so only a window is missing
            return None if background else show(url, window)
    import uvicorn
    s = _listen("127.0.0.1", port or config.PORT)
    port, key = s.getsockname()[1], secrets.token_urlsafe(32)
    os.environ["KIRINUKI_PORT"], config.PORT = str(port), port
    _write(_running(), json.dumps(dict(port=port, key=key)))
    if not background:
        threading.Thread(target=_go, args=(port, key, window), daemon=True).start()
    from .main import app
    _server = uvicorn.Server(uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=3))
    update.server, update.again = _server, update.command("open", "--background")  # the window that is open now finds it again
    try:
        _server.run([s])
    finally:
        _running().unlink(missing_ok=True)
        update.finish()
        logging.shutdown()
        os._exit(0)  # a thread that waits for a slow file must not keep a closed program alive
