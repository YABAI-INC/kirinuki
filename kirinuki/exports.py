"""Saving clips as files: one or many at once, named after a pattern, as one zip file or straight into a folder on this computer."""
import re
import shutil
import time
import uuid
import zipfile
from pathlib import Path

from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from . import agent, auth, clips, hw

api = APIRouter(prefix="/api/exports")
Helper = Depends(auth.helper)
PATTERN = "{n} {name} {start}"
MOST, MINUTES = 200, 120
RATE = {"prores": 25e6, "dnxhr": 25e6, "mkv": 5e6}  # bytes a second, at most, for judging the space
SLOW = {"av1": 3, "vp9": 3, "prores": 2, "dnxhr": 2}  # how much less may be asked for at once


class How(BaseModel):
    format: str = "mp4"
    height: int = Field(1080, ge=0, le=4320)     # 0 is the size it has
    quality: int = Field(21, ge=10, le=45)       # as x264 counts it, lower is better
    fps: float = Field(0, ge=0, le=120)          # 0 is the rate it has
    audio: int | None = Field(None, ge=-1)       # a track, -1 for none, or the usual one
    loud: bool = False                           # even out the volume
    pad: float = Field(0, ge=0, le=30)           # seconds more on both sides


def plain(name, most=90):
    """A name every system accepts for a file"""
    s = re.sub(r'[\x00-\x1f/\\:*?"<>|\s]+', " ", str(name))[:most].strip(" .")
    return s + "_" if s.lower() in ("con", "prn", "aux", "nul") else s


def named(pattern, v, start, end, n=1, note="", search=""):
    """The name of a file, without its ending. Unknown words in curly brackets stay as they are."""
    s = lambda t: f"{int(t) // 3600:02d}h{int(t) // 60 % 60:02d}m{int(t) % 60:02d}s" if t >= 3600 else f"{int(t) // 60:02d}m{int(t) % 60:02d}s"  # noqa: E731
    know = dict(n=f"{n:03d}", name=v["name"], folder=v["collection"].rsplit("/", 1)[-1], start=s(start), end=s(end), seconds=f"{start:.2f}", length=f"{end - start:.1f}s", note=note, search=search,
                date=time.strftime("%Y-%m-%d"), size=f"{v['width']}x{v['height']}")
    return plain(re.sub(r"\{(\w+)\}", lambda m: plain(know.get(m[1], m[0])), pattern[:200]), 160) or f"{n:03d}"


def make(picks, how, pattern, search, u):
    """Yields (name, file) for each clip."""
    if how.format not in clips.EXPORTS:
        raise HTTPException(400, "Unknown format")
    if not 1 <= len(picks) <= MOST:
        raise HTTPException(400, f"Choose between 1 and {MOST} clips")
    length, most = sum(p.end - p.start + 2 * how.pad for p in picks), MINUTES // SLOW.get(how.format, 1)
    if length > most * 60:
        raise HTTPException(400, f"Export up to {most} minutes at a time in this format")
    clips.CACHE.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(clips.CACHE).free < length * RATE.get(how.format, 6e6) + 2e9:
        raise HTTPException(507, "Not enough disk space on the server")
    used = set()
    for n, p in enumerate(picks, 1):
        v = agent.video(p.video_id, u)
        a, b = max(0, p.start - how.pad), min(v["duration"], p.end + how.pad)
        if not 0 < b - a <= 600:
            raise HTTPException(400, f"Invalid range for {v['name']}: clips must be inside the video and up to 10 minutes long")
        try:
            f = clips.clip(v, a, b, how.format, how.height, agent.main_audio(v) if how.audio is None else how.audio, how.quality, how.fps, how.loud)
        except RuntimeError as e:
            raise HTTPException(500, f"A clip could not be created: {e}")
        first = name = named(pattern or PATTERN, v, p.start, p.end, n, p.note or p.label, search)
        k = 1
        while (name + f.suffix).lower() in used:
            name, k = f"{first} ({k + 1})", k + 1
        used.add((name + f.suffix).lower())
        yield name + f.suffix, f


@api.post("/zip")
def as_zip(picks: list[agent.Pick] = Body(), how: How = Body(How()), pattern: str = Body(PATTERN, max_length=200), search: str = Body("", max_length=200), name: str = Body("Kirinuki clips", max_length=80), u=Helper):
    """Clips are compressed already, so the archive only stores them."""
    tmp = clips.CACHE / f"tmp-{uuid.uuid4().hex}.zip"
    clips.CACHE.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:
            for n, f in make(picks, how, pattern, search, u):
                z.write(f, n)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return FileResponse(tmp, filename=f"{plain(name) or 'Clips'}.zip", background=BackgroundTask(lambda: Path(tmp).unlink(missing_ok=True)))


@api.post("/here")
def on_this_computer(picks: list[agent.Pick] = Body(), how: How = Body(How()), pattern: str = Body(PATTERN, max_length=200), search: str = Body("", max_length=200), name: str = Body("", max_length=80), u=Helper):
    """Into a folder of its own beside the files made for editing. Nothing that is there is replaced."""
    if not agent._beside(u):
        raise HTTPException(403, "Only available on the computer that runs Kirinuki")
    base = clips.edit_folder() / "Exports" / (plain(name) or time.strftime("%Y-%m-%d"))
    base.mkdir(parents=True, exist_ok=True)
    out = []
    for n, f in make(picks, how, pattern, search, u):
        to, k = base / n, 1
        while to.exists():
            to, k = base / f"{Path(n).stem} ({k + 1}){Path(n).suffix}", k + 1
        shutil.copyfile(f, to)
        out.append(to.name)
    return dict(folder=str(hw.editor_path(base)), files=out)
