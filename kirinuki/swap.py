"""Puts a new version of the packaged app in the place of the old one. It only moves folders within one disk, so it is quick, and
when anything fails it moves everything back. Uses nothing but Python itself: on Windows, where a program that runs cannot be
replaced, a copy of this file does the work after the app has closed (see update.py)."""
import contextlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

KEPT = ("data", "portable", "models")  # inside the app folder of a portable copy: the user's own things
WAIT = 90 if sys.platform == "win32" else 0  # seconds for the app, or a virus scanner, to let go of the files


def swap(base, new, old, names, app):
    """`names` move from `new` to `base`, and what was there to `old`. `app` is where the app folder is, seen from either."""
    base, new, old = Path(base), Path(new), Path(old)
    moved, end = [], time.monotonic() + WAIT

    def move(a, b):
        b.parent.mkdir(parents=True, exist_ok=True)
        while True:
            try:
                os.rename(a, b)
                break
            except PermissionError:
                if time.monotonic() > end:
                    raise
                time.sleep(.5)
        moved.append((a, b))
    try:
        alone = not (base / app / "installed").exists()  # it keeps its library beside itself
        for n in KEPT:
            if (base / app / n).exists() and not (new / app / n).exists():
                move(base / app / n, new / app / n)
        if alone:
            (new / app / "installed").unlink(missing_ok=True)
        for n in names:
            if os.path.lexists(base / n):
                move(base / n, old / n)
            move(new / n, base / n)
    except OSError:
        end = time.monotonic() + WAIT
        for a, b in reversed(moved):
            while True:
                try:
                    os.rename(b, a)
                    break
                except PermissionError:
                    if time.monotonic() > end:
                        raise
                    time.sleep(.5)
        raise


def _tell_windows(base, version):
    """The setup program wrote the version into the list of installed apps."""
    import winreg
    with contextlib.suppress(OSError):
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Kirinuki") as k:
            if os.path.normcase(winreg.QueryValueEx(k, "Folder")[0]) != os.path.normcase(base):
                return
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Kirinuki", 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "DisplayVersion", 0, winreg.REG_SZ, version)


if __name__ == "__main__":
    plan = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    try:
        swap(*(plan[k] for k in ("base", "new", "old", "names", "app")))
        _tell_windows(plan["base"], plan["version"])
    except OSError as e:
        Path(plan["failed"]).write_text(str(e), encoding="utf-8")
    if plan["start"]:  # the new one, or the old one if that is still what is there
        subprocess.Popen(plan["start"], cwd=plan["base"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=0x01000000 | 0x08000000 if sys.platform == "win32" else 0)
