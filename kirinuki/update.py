"""Installs a newer Kirinuki over this one and starts it again.

1. Fetch the package for this system from the release, and compare it with the list of checksums there.
2. Unpack it beside this version, and let it open a copy of the database. Up to here nothing has changed, and it can be called off.
3. Close, put it in the place of this version (swap.py), and start it.

A copy made with git moves to the version's tag instead, and only if nobody changed its files."""
import contextlib
import hashlib
import json
import logging
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import zipfile
from pathlib import Path

import httpx

from . import config, swap, system

log = logging.getLogger("kirinuki")
REPO = "https://github.com/YABAI-INC/kirinuki"
SOURCE = os.environ.get("KIRINUKI_UPDATES", "").rstrip("/")  # another place to get versions from, such as your own copy of the project; see docs/HOSTING.md
ROOT = system.ROOT
server = None  # what runs the app, so that it can be asked to stop. Set by whoever starts it.
again = []  # the command that starts it again
now = dict(step="", done=0, total=0, version="", error="")
_off, _lock, _then = threading.Event(), threading.Lock(), None


class CalledOff(Exception):
    pass


# ---- what kind of copy this is
def package():
    """The folder that gets replaced, and what is inside it, for a packaged app."""
    if ROOT.name != "app" or not (ROOT.parent / "python").is_dir():
        return None
    if system.MAC:
        bundle = ROOT.parents[2]
        return dict(base=bundle.parent, names=[bundle.name], app=str(ROOT.relative_to(bundle.parent)), stage=bundle.parent / f".{bundle.stem}-update") if bundle.suffix == ".app" else None
    return dict(base=ROOT.parent, names=None, app="app", stage=ROOT.parent / ".update")


def target():
    if system.WINDOWS:
        return "win"
    return "mac" if system.MAC else "linux-arm64" if platform.machine() in ("aarch64", "arm64") else "linux-x64"


def _git(*args, check=True):
    r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=600, env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"})
    if check and r.returncode:
        raise ValueError(f"git {args[0]}: {(r.stderr or r.stdout).strip()[-400:]}")
    return r.stdout.strip() if check else r


def why_not():
    """What keeps this copy from replacing itself, in words for its admin. Empty if nothing does."""
    if p := package():
        if not os.access(p["base"], os.W_OK):
            return f"Kirinuki does not have write access to its installation folder, {p['base']}." + (" Move it to Applications first." if system.MAC else "")
        return ""
    if (ROOT / ".git").exists() and not system.WINDOWS and shutil.which("git"):
        try:
            return "Files in this installation were changed by hand and would be overwritten. Update it with git." if _git("status", "--porcelain", "--untracked-files=no") else ""
        except (ValueError, OSError, subprocess.SubprocessError) as e:
            return str(e)
    return "This installation was not created from a package or a git clone and must be updated manually."


# ---- fetching
def _step(name, done=0, total=0):
    if _off.is_set():
        raise CalledOff
    now.update(step=name, done=done, total=total)


def allowed(url):
    start = SOURCE + "/" if SOURCE else f"{REPO}/releases/download/"
    return url.startswith(start) and "/../" not in url


def _get(url, to=None):
    if not allowed(url):
        raise ValueError("The release points to a file somewhere else")
    with httpx.stream("GET", url, headers={"user-agent": "kirinuki"}, timeout=60, follow_redirects=True) as r:
        if r.status_code != 200:
            raise ValueError(f"The download returned status {r.status_code}")
        if to is None:
            return r.read().decode()
        total, done, sha = int(r.headers.get("content-length") or 0), 0, hashlib.sha256()
        need = total * 5 + 200e6  # the package, unpacked, and the version so far
        if shutil.disk_usage(to.parent).free < need:
            raise ValueError(f"Not enough disk space; the update temporarily requires {need / 1e9:.1f} GB")
        with open(to, "wb") as f:
            for part in r.iter_bytes(1 << 20):
                f.write(part)
                sha.update(part)
                done += len(part)
                _step("download", done, total)
        return sha.hexdigest()


def _package(version, files, p):
    name = f"Kirinuki-{version}-{target()}{'.zip' if system.WINDOWS else '.tar.gz'}"
    if name not in files or "SHA256SUMS" not in files:
        raise ValueError(f"Version {version} has no package for this system")
    stage = p["stage"]
    if (stage / "old" / p["app"] / "data").exists():
        raise ValueError(f"An earlier update stopped halfway. Your library is in {stage / 'old' / p['app'] / 'data'}")
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True)
    _step("download")
    sums = {x[1].lstrip("*"): x[0].lower() for line in _get(files["SHA256SUMS"]).splitlines() if len(x := line.split()) == 2}
    file = stage / name
    if name not in sums or _get(files[name], file) != sums[name]:
        raise ValueError("The download is damaged or not authentic and was discarded")
    _step("unpack")
    if system.WINDOWS:
        with zipfile.ZipFile(file) as z:
            z.extractall(stage / "unpacked")
    else:
        with tarfile.open(file) as t:
            t.extractall(stage / "unpacked", filter="data")
    file.unlink()
    new = stage / "unpacked"
    if system.MAC:
        if p["names"] != ["Kirinuki.app"]:  # somebody gave it another name
            (new / "Kirinuki.app").rename(new / p["names"][0])
    else:
        new = new / "Kirinuki"
    _try(version, new / p["app"], python(new / p["app"]), stage / "trial")
    names = p["names"] or sorted(x.name for x in new.iterdir())
    plan = dict(base=str(p["base"]), new=str(new), old=str(stage / "old"), names=names, app=p["app"], version=version, failed=str(stage / "failed.txt"))
    if system.WINDOWS:  # something has to be left to do it when this program has closed, and it cannot be in a folder that moves
        shutil.copytree(new / "python", stage / "helper", ignore=shutil.ignore_patterns("site-packages", "__pycache__"))
        shutil.copy(ROOT / "kirinuki" / "swap.py", stage / "helper" / "swap.py")
    return lambda: _swap(plan, stage)


def python(app):
    return app.parent / ("python/python.exe" if system.WINDOWS else "python/bin/python3")


def _try(version, app, exe, folder):
    """The new version opens a copy of the database, which is where an update can go wrong. It starts nothing else."""
    from . import ops
    _step("try")
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    try:
        shutil.copyfile(ops.backup(), folder / "kirinuki.db")
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME", "KIRINUKI_LAUNCHER")}
        r = subprocess.run([str(exe), "-P", "-c", f"import sys; sys.path.insert(0, {str(app)!r}); from kirinuki import update; update.trial()"],
                           cwd=app, env={**env, "KIRINUKI_DATA": str(folder), "PYTHONDONTWRITEBYTECODE": "1"}, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
        if r.returncode or f"works {version}" not in r.stdout.splitlines():
            log.error("The new version did not pass its trial:\n%s\n%s", r.stdout[-2000:], r.stderr[-4000:])
            raise ValueError("The new version does not run on this computer, so the installed version was kept. See the log for details.")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def trial():
    from . import main  # noqa: F401  everything the app needs
    from .db import one
    one("SELECT count(*) FROM videos")
    assert (ROOT / "web" / "dist" / "index.html").exists(), "the web page is missing"
    print(f"works {config.VERSION}")


# ---- a copy made with git
def _source(version):
    tag, before = f"v{version}", _git("rev-parse", "HEAD")
    _step("download")
    _git("fetch", "--no-tags", SOURCE and f"{SOURCE}/kirinuki.git" or f"{REPO}.git", f"refs/tags/{tag}")
    to = _git("rev-parse", "FETCH_HEAD^{commit}")
    if _git("merge-base", "--is-ancestor", before, to, check=False).returncode:
        raise ValueError("This installation contains commits that are not in the new version. Update it with git.")
    changed = _git("diff", "--name-only", before, to).splitlines()
    _step("unpack")
    _git("merge", "--ff-only", to) if _git("symbolic-ref", "-q", "HEAD", check=False).returncode == 0 else _git("checkout", "--detach", to)
    try:
        def do(what, *cmd, cwd=ROOT):
            r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=3600, env={**os.environ, "PATH": f"{ROOT / '.node' / 'bin'}{os.pathsep}{os.environ['PATH']}"})
            if r.returncode:
                log.error("%s failed:\n%s\n%s", what, r.stdout[-2000:], r.stderr[-4000:])
                raise ValueError(f"{what} failed, so this version was kept. The log says why.")
        need = "requirements-amd.txt" if Path(sys.prefix).name == ".venv-amd" else "requirements.txt"
        if need in changed:
            do("Installing dependencies", sys.executable, "-m", "pip", "install", "-q", "-r", need)
        if any(f.startswith("web/") for f in changed):
            if "web/package-lock.json" in changed:
                do("Installing web dependencies", "npm", "install", "--no-audit", "--no-fund", cwd=ROOT / "web")
            do("Building the web interface", "npm", "run", "build", cwd=ROOT / "web")
        _try(version, ROOT, Path(sys.executable), config.DATA / "update-trial")
    except BaseException:
        _git("reset", "--keep", before)
        raise
    return lambda: None


# ---- the whole of it
def prepare(version, files):
    """Everything that can be done while the app still runs. Gives what is left to do afterwards."""
    if why := why_not():
        raise ValueError(why)
    p = package()
    return _package(version, files, p) if p else _source(version)


def begin(version, files):
    global _then
    if not _lock.acquire(blocking=False):
        raise ValueError("An update is already being installed")
    _off.clear()
    now.update(step="download", done=0, total=0, version=version, error="")

    def work():
        global _then
        try:
            _then = prepare(version, files)
            _step("restart")
            log.info("Closing to install version %s", version)
            server.should_exit = True  # finish() does the rest, once everything has stopped
            return  # still locked: there is no way back
        except CalledOff:
            now.update(step="")
        except Exception as e:
            log.exception("The update to %s failed", version)
            now.update(step="", error=str(e)[:500] or type(e).__name__)
        _clear()
        _lock.release()
    threading.Thread(target=work, name="update", daemon=True).start()


def stop():
    if now["step"] != "restart":
        _off.set()


def _clear():
    p = package()
    if p and not (p["stage"] / "old" / p["app"] / "data").exists():
        shutil.rmtree(p["stage"], ignore_errors=True)


def tidy():
    """After a start: say what went wrong, and take away the version before."""
    if (p := package()) and p["stage"].exists():
        with contextlib.suppress(OSError):
            now["error"] = f"The update could not be installed, so the current version was kept: {(p['stage'] / 'failed.txt').read_text(encoding='utf-8')}"
        for wait in (0, 20, 120):  # on Windows its helper may still be closing
            time.sleep(wait)
            _clear()
            if not p["stage"].exists():
                break


def _swap(plan, stage):
    """The last thing this program does."""
    plan["start"] = again
    if system.WINDOWS:
        (stage / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
        subprocess.Popen([str(stage / "helper" / "python.exe"), "-I", str(stage / "helper" / "swap.py"), str(stage / "plan.json")], cwd=stage,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=system.ALONE)
        return
    try:
        swap.swap(*(plan[k] for k in ("base", "new", "old", "names", "app")))
    except OSError as e:
        log.exception("The new version could not be put in place")
        Path(plan["failed"]).write_text(str(e))


def finish():
    """Called when the app has stopped. Does not return if there is an update: this process becomes the new version, so that whatever
    looks after it, such as systemd, notices nothing."""
    if not _then:
        return
    os.chdir(Path.home())
    _then()
    if not system.WINDOWS and again:
        logging.shutdown()
        os.execv(again[0], again)


def command(*args):
    """How to start this copy again, with these arguments to `kirinuki`."""
    if package():
        launcher = Path(os.environ.get("KIRINUKI_LAUNCHER") or ROOT.parent / "kirinuki")
        if system.WINDOWS or system.MAC:
            return [str(launcher), *args[1:]] if args[0] == "open" else [str(launcher.with_name("kirinuki-cli" + launcher.suffix)), *args]
        return [str(launcher), *args]
    if args[0] == "serve" and (ROOT / "run.sh").exists():
        return [str(ROOT / "run.sh"), *args[1:]]
    return [str(ROOT / "python.sh"), "-m", "kirinuki", *args]
