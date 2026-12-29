"""Getting a cut into an editing program: through a panel or script inside it (agent.py), or as clips with a timeline file."""
import io
import json
import os
import re
import shutil
import subprocess
import time
import uuid
import zipfile
from pathlib import Path

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from . import agent, auth, clips, config, exports, hw, local, panel, photos, system, timeline

api = APIRouter(prefix="/api")
User, Helper = Depends(auth.current), Depends(auth.helper)
FCP = "/Applications/Final Cut Pro.app"
AFTER = "Extract this whole zip file first.\n\n"
# program: (name, timeline files, usual clips, what to do with them)
TO = {
    "premiere": ("Premiere Pro", ("xml",), "h264", "File > Import, and choose the .xml file. If it cannot find the clips, press Locate and choose the first one; it finds the rest beside it."),
    "resolve": ("DaVinci Resolve", ("xml", "otio"), "h264", "Open a project, then File > Import > Timeline, and choose the .xml file. If it asks where the clips are, choose the folder you extracted."),
    "finalcut": ("Final Cut Pro", ("fcpxml",), "prores", "File > Import > XML, and choose the .fcpxml file. If clips are missing, choose File > Relink Files > Original Media and choose the folder you extracted."),
    "avid": ("Avid Media Composer", ("aaf", "ale", "edl"), "dnxhr", "In the Source Browser, link the folder with the clips. Then drag the .aaf file into a bin, which adds the timeline. If its clips are offline, "
             "select it, right-click, and choose Relink > Managed or Linked Media. The .ale file adds the clips alone, with their names and notes, and the .edl file is for older versions."),
    "other": ("another program", ("otio", "xml", "fcpxml", "edl", "csv"), "h264", "Choose the file your program can import: .otio (OpenTimelineIO) and .xml (Final Cut Pro 7) keep the most, .edl works nearly everywhere, and .csv opens as a spreadsheet."),
}


def plain(name):
    return exports.plain(name) or "clip"


def _facts(v, path, a, b, name, note, length):
    info = json.loads(v["info"])
    w, h = photos.size(v["width"], v["height"]) if photos.is_one(v) else (v["width"], v["height"])
    return {"path": path, "name": name or plain(v["name"]), "note": note, "in": a, "out": b, "fps": float(clips.frame_rate(info["fps"])), "width": w, "height": h,
            "length": length, "audio": bool(info["audio"])}


def _files(folder, name, kinds, made, here):
    """The timeline files, written into `folder`"""
    out = []
    for k in kinds:
        f = folder / f"{name}.{k}"
        if k == "aaf":
            timeline.aaf(name, made, f, here)
        else:
            f.write_text(timeline.WRITE[k](name, made), "utf-8", newline="")
        out.append(f)
    return out


def _check(picks, handles, format):
    if not 1 <= len(picks) <= 200:
        raise HTTPException(400, "Choose between 1 and 200 clips")
    length = sum(p.end - p.start + 2 * handles for p in picks)
    most, rate = {"prores": (15, 60e6), "dnxhr": (15, 60e6)}.get(format, (120, 6e6))
    if length > most * 60:
        raise HTTPException(400, f"Send up to {most} minutes at a time in this format")
    clips.CACHE.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(clips.CACHE).free < length * rate + 2e9:
        raise HTTPException(507, "Not enough disk space on the server")


def bundle(u, picks, name, to, format, handles):
    """A zip file with numbered clips, timeline files and what to do with them"""
    if to not in TO or format not in clips.EDIT:
        raise HTTPException(400, "Unknown application or format")
    _check(picks, handles, format)
    tmp, made, here = clips.CACHE / f"tmp-{uuid.uuid4().hex}", [], []
    tmp.mkdir()
    out = tmp.with_suffix(".zip")
    try:
        with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:
            for n, p in enumerate(picks, 1):
                v, a, b, *_ = agent._work(p, handles, format, "", u)
                f, i, o = clips.edit_file(v, a, b, handles, format, agent.main_audio(v), folder=clips.CACHE / "edit" / str(u["id"]))
                file = f"{n:03d} {plain(v['name'])} {int(a) // 60:02d}m{int(a) % 60:02d}s{f.suffix}"
                made.append(_facts(v, file, i, o, p.note[:80] or plain(str(p.label or v["name"])), p.note, min(v["duration"], b + handles) - max(0, a - handles)))
                here.append(f)
                z.write(f, file)
            for f in _files(tmp, plain(name), TO[to][1], made, here):
                z.write(f, f.name)
            z.writestr("How to open this.txt", f"{TO[to][0]}\n\n{AFTER}{TO[to][3]}\n".replace("\n", "\r\n"))
    except BaseException as e:
        out.unlink(missing_ok=True)
        if isinstance(e, RuntimeError):
            raise HTTPException(500, f"A clip could not be created: {e}")
        raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return FileResponse(out, filename=f"{plain(name)}.zip", background=BackgroundTask(lambda: Path(out).unlink(missing_ok=True)))


@api.get("/editors/programs")
def programs(request: Request, u=Helper):
    """What can be chosen, and what this computer can do about it"""
    can = [k for k, ok in (("premiere", system.WINDOWS or system.MAC), ("resolve", True)) if ok] if u["admin"] and local.beside(request) else []
    return dict(programs={k: dict(name=n, files=f, format=x, how=how) for k, (n, f, x, how) in TO.items()}, install=can)


@api.post("/editors/zip")
def as_zip(picks: list[agent.Pick] = Body(), to: str = Body("other"), name: str = Body("Kirinuki selects", max_length=80), format: str = Body(""), handles: float = Body(1, ge=0, le=30), u=Helper):
    return bundle(u, picks, name, to, format or TO.get(to, TO["other"])[2], handles)


@api.post("/editors/here")
def on_this_computer(request: Request, picks: list[agent.Pick] = Body(), to: str = Body("other"), name: str = Body("Kirinuki selects", max_length=80), format: str = Body(""),
                     handles: float = Body(1, ge=0, le=30), originals: bool = Body(False), audio_lang: str = Body(""), u=Helper):
    """For somebody whose editing program runs beside Kirinuki: nothing to extract, and with `originals` no new clips either, as the timeline
    then points at the videos themselves."""
    if to not in TO or format and format not in clips.EDIT:
        raise HTTPException(400, "Unknown application or format")
    if not agent._beside(u):
        raise HTTPException(403, "Only available for applications on the computer that runs Kirinuki")
    format = format or TO[to][2]
    _check(picks, handles, "h264" if originals else format)
    made, here = [], []
    for p in picks:
        v, a, b, *_ = agent._work(p, handles, format, audio_lang, u)
        if originals and not photos.is_one(v):  # programs show a photo for as long as they like, so those become clips
            f, i, o, length = Path(v["path"]), a, b, v["duration"]
        else:
            try:
                f, i, o = clips.edit_file(v, a, b, handles, format, agent.main_audio(v, audio_lang), str(p.label)[:200])
            except RuntimeError as e:
                raise HTTPException(500, f"A clip could not be created: {e}")
            length = min(v["duration"], b + handles) - max(0, a - handles)
        made.append(_facts(v, str(hw.editor_path(f)), i, o, p.note[:80] or plain(str(p.label or v["name"])), p.note, length))
        here.append(f)
    folder = clips.edit_folder() / "Timelines"
    folder.mkdir(parents=True, exist_ok=True)
    files = _files(folder, f"{plain(name)} {time.strftime('%Y-%m-%d %H.%M.%S')}", TO[to][1], made, here)
    opened = ""
    if to == "finalcut" and system.MAC and Path(FCP).exists() and local.beside(request):  # the way Apple describes for sending data
        script = 'on run a\ntell application "Final Cut Pro"\nactivate\nopen POSIX file (item 1 of a)\nend tell\nend run'
        if subprocess.run(["osascript", "-e", script, str(files[0])], capture_output=True, timeout=60).returncode == 0:
            opened = TO[to][0]
    return dict(files=[str(hw.editor_path(f)) for f in files], folder=str(hw.editor_path(folder)), opened=opened, how=TO[to][3])


# ---- the script inside Resolve
PLACES = {"windows": r"%APPDATA%\Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Utility",
          "mac": "$HOME/Library/Application Support/Blackmagic Design/DaVinci Resolve/Fusion/Scripts/Utility", "linux": "${XDG_DATA_HOME:-$HOME/.local/share}/DaVinciResolve/Fusion/Scripts/Utility"}
CMD = r"""@echo off
title Kirinuki for DaVinci Resolve
set "TO={to}"
if not exist "%~dp0Kirinuki.py" (
  echo Extract the whole zip file first, then run this again from the extracted folder.
  pause & exit /b 1
)
if not exist "%TO%" mkdir "%TO%"
copy /y "%~dp0Kirinuki.py" "%TO%" >nul || (echo The script could not be copied to "%TO%". & pause & exit /b 1)
where py >nul 2>nul || where python >nul 2>nul || echo   Resolve needs Python 3 for this. Get it from https://www.python.org/downloads/ if the script does not show up.
echo.
echo   Installed. In DaVinci Resolve, open  Workspace ^> Scripts ^> Kirinuki  and press Connect.
echo.
pause
"""
SH = """#!/bin/sh
cd "$(dirname "$0")" || exit 1
if [ "$(uname)" = Darwin ]; then to="{mac}"; else to="{linux}"; fi
mkdir -p "$to" && cp Kirinuki.py "$to/" || {{ echo "The script could not be copied to $to"; exit 1; }}
echo "Installed. In DaVinci Resolve, open Workspace > Scripts > Kirinuki and press Connect."
"""
README = """Kirinuki for DaVinci Resolve {version}

For DaVinci Resolve Studio 18 or later, and for the free edition up to version 21.0. From 21.1 on, the free edition no longer
runs scripts like this one. There, use timeline files: in Kirinuki, choose DaVinci Resolve under Settings > Editor, and
"Send to" makes a file that Resolve opens with File > Import > Timeline.

1. Extract this zip file.
2. Windows: double-click "Install on Windows.cmd". If Windows warns about it, choose More info, then Run anyway.
   Mac: right-click "Install on Mac.command" and choose Open. Linux: run "sh install-on-linux.sh".
3. In Resolve, open Workspace > Scripts > Kirinuki, and press Connect. Your browser opens {url}, where you confirm the code.

Resolve needs Python 3 (python.org) for scripts. Leave the small Kirinuki window open while you work.
To remove it, delete Kirinuki.py from the Fusion/Scripts/Utility folder of DaVinci Resolve.
"""


def script(url):
    text = (config.ROOT / "resolve" / "Kirinuki.py").read_text("utf-8")
    return re.sub(r'(?m)^VERSION = .*$', lambda m: f"VERSION = {json.dumps(config.VERSION)}", re.sub(r'(?m)^URL = "[^"]*"', lambda m: f"URL = {json.dumps(url)}", text, count=1), count=1)


@api.post("/editors/install")
def install(request: Request, to: str = Body(embed=True), u=Depends(auth.admin)):
    """Puts the panel or script in its place, for Kirinuki as a program on the same computer"""
    if to not in programs(request, u)["install"]:
        raise HTTPException(404, "Installation is only possible on the computer that runs Kirinuki")
    url = auth.base_url(request)
    try:
        if to == "premiere":
            return dict(path=str(panel.install(url)))
        d = Path(os.path.expandvars(PLACES["windows"])) if system.WINDOWS else Path.home() / PLACES["mac"].removeprefix("$HOME/") if system.MAC else \
            Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / PLACES["linux"].split("}/", 1)[1]
        d.mkdir(parents=True, exist_ok=True)
        (d / "Kirinuki.py").write_text(script(url), "utf-8")
        return dict(path=str(d))
    except (OSError, subprocess.SubprocessError) as e:
        raise HTTPException(500, f"Installation failed: {e}")


@api.get("/editors/resolve.zip")
def resolve_package(request: Request, u=User):
    url, out = auth.base_url(request), io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("Kirinuki for Resolve/Kirinuki.py", script(url))
        z.writestr("Kirinuki for Resolve/Read me.txt", README.format(version=config.VERSION, url=url).replace("\n", "\r\n"))
        z.writestr("Kirinuki for Resolve/Install on Windows.cmd", CMD.format(to=PLACES["windows"]).replace("\n", "\r\n"))
        for name in ("Install on Mac.command", "install-on-linux.sh"):
            i = zipfile.ZipInfo(f"Kirinuki for Resolve/{name}")
            i.external_attr, i.create_system = 0o755 << 16, 3
            z.writestr(i, SH.format(**PLACES))
    return Response(out.getvalue(), media_type="application/zip", headers={"Content-Disposition": 'attachment; filename="Kirinuki for Resolve.zip"'})

