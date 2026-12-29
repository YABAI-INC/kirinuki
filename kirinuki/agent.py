"""What an assistant needs: many results in one picture, edit-ready files, and a relay to the panels inside editing programs."""
import asyncio
import base64
import io
import json
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response
from fastapi.responses import FileResponse
from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from . import auth, clips, config, hw, media, system
from .db import one, rows as select

api = APIRouter(prefix="/api")
Helper, Panel = Depends(auth.helper), Depends(auth.panel)
_ff = threading.Semaphore(6)


def video(vid, u):
    v = one("SELECT * FROM videos WHERE id=? AND user_id=?", vid, u["id"])
    if not v:
        raise HTTPException(404, "No such video")
    return v


def main_audio(v, lang=""):
    tracks = json.loads(v["info"])["audio"]
    return next((t["index"] for t in tracks if lang and t["lang"] == lang), next((t["index"] for t in tracks if t["default"]), 0))


class Tile(BaseModel):
    video_id: int
    time: float = Field(ge=0, allow_inf_nan=False)
    label: str | int = ""


class Pick(BaseModel):
    video_id: int
    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(gt=0, allow_inf_nan=False)
    label: str | int = ""
    note: str = Field("", max_length=500)


# ---- pictures
def _grab(args):
    with _ff:
        r = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", *args, "-f", "image2pipe", "-c:v", "png", "pipe:1"],
                           capture_output=True, timeout=60)
    return Image.open(io.BytesIO(r.stdout)).convert("RGB") if r.stdout else None


def _fit(w, h):
    return f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:-1:-1"


def _still(path, t, w, h):
    return _grab(["-ss", f"{max(0, t):.3f}", *media.SAFE, "-i", path, "-map", "0:v:0", "-frames:v", "1", "-vf", _fit(w, h)])


def _strip(path, times, w, h):
    """Frames at `times` as one wide picture."""
    if times[-1] - times[0] > 20:  # far apart: seeking to each beats decoding everything between
        out = Image.new("RGB", (w * len(times), h))
        with ThreadPoolExecutor(4) as pool:
            for i, im in enumerate(pool.map(lambda t: _still(path, t, w, h), times)):
                if im:
                    out.paste(im, (i * w, 0))
        return out
    base = max(0, times[0] - 0.1)
    pick = "+".join(rf"gte(t\,{t - base:.3f})*(isnan(prev_t)+lt(prev_t\,{t - base:.3f}))" for t in times)
    return _grab(["-ss", f"{base:.3f}", "-t", f"{times[-1] - base + 0.5:.3f}", *media.SAFE, "-i", path, "-map", "0:v:0", "-vf",
                  f"select='{pick}',{_fit(w, h)},tile={len(times)}x1", "-frames:v", "1", "-fps_mode", "passthrough"])


def _label(draw, x, y, text, size=19):
    font = ImageFont.load_default(size)
    a, b, c, d = draw.textbbox((x + 5, y + 2), text, font=font)
    draw.rectangle((x, y, c + 5, d + 4), fill="black")
    draw.text((x + 5, y + 2), text, font=font, fill="white")


def clock(t):
    h, m, s = int(t // 3600), int(t // 60 % 60), t % 60
    return f"{h}:{m:02d}:{s:04.1f}" if h else f"{m}:{s:04.1f}"


def _jpeg(im):
    b = io.BytesIO()
    im.save(b, "JPEG", quality=82)
    return Response(b.getvalue(), media_type="image/jpeg")


@api.post("/sheet")
def sheet(tiles: list[Tile] = Body(embed=True), columns: int = Body(4), u=Helper):
    """One picture of many moments: tiles of {video_id, time, label}."""
    tiles, columns = tiles[:48], min(8, max(1, columns))
    if not tiles:
        raise HTTPException(400, "No clips to display")
    w = 1536 // columns // 2 * 2
    h = w * 9 // 16 // 2 * 2
    paths = [video(t.video_id, u)["path"] for t in tiles]
    out = Image.new("RGB", (w * min(columns, len(tiles)), h * -(-len(tiles) // columns)))
    draw = ImageDraw.Draw(out)
    with ThreadPoolExecutor(6) as pool:
        for i, im in enumerate(pool.map(lambda x: _still(x[0], x[1].time, w, h), zip(paths, tiles))):
            x, y = i % columns * w, i // columns * h
            if im:
                out.paste(im, (x, y))
            _label(draw, x, y, str(tiles[i].label or i + 1)[:24])
    return _jpeg(out)


@api.post("/strips")
def strips(rows: list[Pick] = Body(embed=True), frames: int = Body(6), u=Helper):
    """One picture with a row per clip {video_id, start, end, label}, showing how each develops."""
    rows, frames = rows[:8], min(12, max(2, frames))
    if not rows:
        raise HTTPException(400, "No clips to display")
    w = 1536 // frames // 2 * 2
    h = w * 9 // 16 // 2 * 2
    jobs = []
    for r in rows:
        v, a, b = video(r.video_id, u), r.start, r.end
        if not 0 <= a < b <= v["duration"] + 1:
            raise HTTPException(400, f"That range is outside {v['name']}")
        jobs.append((v["path"], [a + (b - a) * (i + 0.5) / frames for i in range(frames)]))
    out = Image.new("RGB", (w * frames, h * len(rows)))
    draw = ImageDraw.Draw(out)
    with ThreadPoolExecutor(4) as pool:
        for y, (im, (_, ts), r) in enumerate(zip(pool.map(lambda j: _strip(*j, w, h), jobs), jobs, rows)):
            if im:
                out.paste(im, (0, y * h))
            for i, t in enumerate(ts):
                _label(draw, i * w, y * h, (f"{r.label or y + 1}  " if i == 0 else "") + clock(t), 15)
    return _jpeg(out)


# ---- files for the editor
def _beside(u):
    """Whether this person's editing program runs on this very computer. On a server with a public address it does not."""
    return u["admin"] and not config.URL


def _cut(v, start, end, handles, format, track, label, u):
    """On a private install, an admin's files go where Premiere on the same computer sees them. Everybody else's panels fetch theirs."""
    folder = None if _beside(u) else clips.CACHE / "edit" / str(u["id"])
    return clips.edit_file(v, start, end, handles, format, track, label, folder)


def _work(p, handles, format, lang, u):
    v = video(p.video_id, u)
    end = min(p.end, v["duration"])
    if not p.start < end or end - p.start > 600:
        raise HTTPException(400, f"Invalid range for {v['name']}: clips must be inside the video and up to 10 minutes long")
    return v, p.start, end, min(30, max(0, handles)), format, main_audio(v, lang), str(p.label)[:200], u


@api.post("/edit-files")
def edit_files(picks: list[Pick] = Body(embed=True), handles: float = Body(1.0), format: str = Body("h264"),
               audio_lang: str = Body(""), u=Helper):
    """Cut picks into files an editing program can open. `path` is null where the file has to be fetched from `url`."""
    if format not in clips.EDIT:
        raise HTTPException(400, "Format must be h264, prores or dnxhr")
    if not 1 <= len(picks) <= 40:
        raise HTTPException(400, "Send between 1 and 40 clips")
    work = [_work(p, handles, format, audio_lang, u) for p in picks]
    try:
        with ThreadPoolExecutor(3) as pool:
            made = list(pool.map(lambda w: _cut(*w), work))
    except RuntimeError as e:
        raise HTTPException(500, str(e))
    out = []
    for (f, i, o), (v, a, b, pad, fmt, track, label, _) in zip(made, work):
        info = json.loads(v["info"])
        out.append(dict(path=hw.editor_path(f) if _beside(u) else None, local=str(f), file=f.name, name=f.stem, **{"in": i, "out": o},
                        url="/edit-file?" + urlencode(dict(video_id=v["id"], start=a, end=b, handles=pad, format=fmt, track=track, label=label)),
                        fps=float(clips.frame_rate(info["fps"])), width=v["width"], height=v["height"],
                        language=next((t["lang"] for t in info["audio"] if t["index"] == track), "")))
    return out


@api.get("/edit-file")
def edit_file(video_id: int, start: float = Query(ge=0, allow_inf_nan=False), end: float = Query(gt=0, allow_inf_nan=False),
              handles: float = Query(1, ge=0, le=30), format: str = "h264", track: int = Query(0, ge=0), label: str = "", u=Helper):
    """The same file again, for a panel on another computer. It is made anew if it has been cleared away."""
    if format not in clips.EDIT:
        raise HTTPException(400, "Format must be h264, prores or dnxhr")
    v, a, b, pad, *_ = _work(Pick(video_id=video_id, start=start, end=end), handles, format, "", u)
    try:
        return FileResponse(_cut(v, a, b, pad, format, track, label[:200], u)[0])
    except RuntimeError as e:
        raise HTTPException(500, str(e))


# ---- relay to the panel inside Premiere
ACTIONS = {"status", "timeline", "frame", "place", "mark"}


class Relay:
    """Commands wait here until a panel collects them, each panel (device) having its own queue. One nobody collected is
    dropped, never run late."""

    def __init__(self):
        self.seen, self.since, self.version, self.todo, self.answers, self.wake = {}, {}, {}, {}, {}, {}

    def online(self, device):
        return time.time() - self.seen.get(device, 0) < 35

    def pick(self, devices):
        """Of several open panels, the one opened last."""
        return max(filter(self.online, devices), key=lambda d: self.since.get(d, 0), default=None)

    def signal(self, device):
        return self.wake.setdefault(device, asyncio.Event())

    async def run(self, device, action, args, timeout, name="Premiere"):
        key, answer = uuid.uuid4().hex, asyncio.get_running_loop().create_future()
        self.answers[key] = device, answer
        self.todo.setdefault(device, []).append(dict(id=key, action=action, args=args))
        self.signal(device).set()
        try:
            return await asyncio.wait_for(answer, timeout)
        except TimeoutError:
            left = [c for c in self.todo.get(device, []) if c["id"] != key]
            started = len(left) == len(self.todo.get(device, []))
            self.todo[device] = left
            raise HTTPException(504, f"{name} did not answer in time. " + (
                "It had already received the command, so check the timeline before trying again." if started
                else "Nothing was changed."))
        finally:
            self.answers.pop(key, None)

    async def take(self, device, wait):
        if not self.online(device):
            self.since[device] = time.time()
        self.seen[device] = time.time()
        if not self.todo.get(device):
            self.signal(device).clear()
            try:
                await asyncio.wait_for(self.signal(device).wait(), wait)
            except TimeoutError:
                pass
        self.seen[device] = time.time()
        return self.todo[device].pop(0) if self.todo.get(device) else None

    def finish(self, device, key, ok, result):
        owner, answer = self.answers.get(key, (None, None))
        if owner == device and not answer.done():
            answer.set_result(dict(ok=ok, result=result))


relay = Relay()


EDITORS = {"premiere": "Premiere", "resolve": "DaVinci Resolve"}  # programs with a panel or script of ours; `name` of their keys
OPEN = {"premiere": "Open Premiere, then Window > Extensions > Kirinuki.", "resolve": "Open DaVinci Resolve, then Workspace > Scripts > Kirinuki."}


def _panel(u, editor=""):
    """The open panel: of this editor, or of whichever was opened last"""
    return relay.pick([r["d"] for r in select("SELECT token d,name FROM tokens WHERE user_id=?", u["id"]) if r["name"] == editor or not editor and r["name"] in EDITORS])


def _editor(device):
    return (one("SELECT name FROM tokens WHERE token=?", device) or {"name": "premiere"})["name"]


@api.get("/editors")
async def editors_online(u=Helper):
    out = {}
    for k in EDITORS:
        d = _panel(u, k)
        out[k] = dict(connected=d is not None, version=relay.version.get(d), linked=bool(one("SELECT 1 FROM tokens WHERE user_id=? AND name=?", u["id"], k)))
    return dict(editors=out, latest=config.VERSION, beside=bool(_beside(u)), system="mac" if system.MAC else "windows" if system.WINDOWS or hw.WSL else "linux")


@api.get("/premiere")
async def premiere_online(u=Helper):
    r = await editors_online(u)
    return dict(r["editors"]["premiere"], latest=r["latest"])


async def _run(u, action, args, timeout, editor=""):
    d = _panel(u, editor)
    if d is None:
        raise HTTPException(409, f"{EDITORS.get(editor, 'No editing program')} is not connected. {OPEN.get(editor) or ' '.join(OPEN.values())}")
    name = EDITORS[_editor(d)]
    r = await relay.run(d, action, args, timeout, name)
    if not r["ok"]:
        raise HTTPException(422, f"{name}: {r['result']}")
    return r["result"]


@api.post("/premiere/run")
async def premiere_run(action: str = Body(), args: dict = Body({}), timeout: float = Body(30), editor: str = Body(""), u=Helper):
    if action not in ACTIONS:
        raise HTTPException(400, "Unknown action")
    r = await _run(u, action, args, min(120, max(1, timeout)), editor)
    if action != "frame":
        return r
    try:
        im = await run_in_threadpool(lambda: Image.open(io.BytesIO(base64.b64decode(r["png"]))).convert("RGB"))
    except (KeyError, TypeError, ValueError, OSError):
        raise HTTPException(502, "The frame could not be read. The panel may be outdated; reinstall it.")
    im.thumbnail((1280, 1280))
    return _jpeg(im)


@api.post("/premiere/place")
async def premiere_place(picks: list[Pick] = Body(), at: str | float = Body("playhead"), mode: str = Body("empty"),
                         track: int = Body(0, ge=0, le=99), gap: float = Body(0, ge=0, le=600), handles: float = Body(1.0),
                         format: str = Body("h264"), audio_lang: str = Body(""), editor: str = Body(""), u=Helper):
    """Cut clips and put them in the open project."""
    if mode not in ("empty", "insert", "overwrite"):
        raise HTTPException(400, 'mode must be "empty", "insert" or "overwrite"')
    if at not in ("playhead", "end", "bin"):
        try:
            at = max(0.0, float(at))
        except ValueError:
            raise HTTPException(400, 'at must be "playhead", "end", "bin" or a time in seconds')
    if _panel(u, editor) is None:  # before cutting anything
        return await _run(u, "place", {}, 1, editor)
    made = await run_in_threadpool(edit_files, picks, handles, format, audio_lang, u)
    files = [{k: m[k] for k in ("path", "url", "file", "name", "in", "out")} for m in made]
    return await _run(u, "place", dict(files=files, at=at, mode=mode, track=track, gap=gap), 300, editor)


@api.get("/premiere/next")
async def premiere_next(wait: float = 25, version: str = "", u=Panel):
    relay.version[u["device"]] = version[:20]
    c = await relay.take(u["device"], min(30, max(0, wait)))
    return c or Response(status_code=204)


@api.post("/premiere/done")
async def premiere_done(id: str = Body(), ok: bool = Body(), result: object = Body(None), u=Panel):
    relay.finish(u["device"], id, ok, result)
