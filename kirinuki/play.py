"""Watching whole videos in a browser, their details, and getting the files back.

Browsers cannot open most MKV, HEVC or AC-3 files. Such a video is converted while it plays: one ffmpeg per open player writes
short pieces (HLS), starting where the person is watching and staying only a few minutes ahead."""
import json
import logging
import math
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
import zipfile
from pathlib import Path
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response
from fastapi.responses import FileResponse, StreamingResponse

from . import auth, clips, config, hw, media, photos
from .agent import video
from .db import one, rows

api = APIRouter(prefix="/api")
User = Depends(auth.current)
log = logging.getLogger("kirinuki")
PIECE = 6                  # seconds
AHEAD, BEHIND = 50, 100    # pieces kept either side of where somebody is watching
MOST = int(os.environ.get("KIRINUKI_PLAYERS", "6"))  # conversions at the same time, for everybody
FOLDER = config.DATA / "cache" / "play"
MIME = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm", ".mkv": "video/x-matroska",
        ".avi": "video/x-msvideo", ".ts": "video/mp2t", ".m2ts": "video/mp2t",
        ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".avif": "image/avif"}
PICTURES = {"hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle"}  # subtitles that are images, and have to be drawn into the picture


class Playing:
    """One open player: its ffmpeg, and the pieces made so far."""

    def __init__(self, uid, key, v, video_track, audio, burn, height):
        self.uid, self.key, self.v = uid, key, v
        self.track, self.audio, self.burn, self.height = video_track, audio, burn, height
        self.dir = FOLDER / secrets.token_hex(8)
        self.dir.mkdir(parents=True)
        self.paths = hw.encoders("h264")  # ways that failed for this file are dropped
        self.lock, self.proc, self.first, self.run, self.want, self.seen = threading.Lock(), None, 0, 0, 0, time.monotonic()

    def file(self, n):
        return self.dir / f"{n}.ts"

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def newest(self):
        n = self.first - 1
        while self.file(n + 1).exists():
            n += 1
        return n

    def start(self, n):
        self.halt()
        name, at = self.paths[0], n * PIECE
        pre, vf, enc = hw.encode_args(name, "h264", 22)
        size = f"scale=-2:'min({self.height},ih)'" if self.height else "scale=trunc(iw/2)*2:trunc(ih/2)*2"
        if self.burn is None:
            picture = ["-map", f"0:V:{self.track}", "-vf", f"{size},{vf}"]
        else:
            w, h = self.v["width"], self.v["height"]
            picture = ["-filter_complex", f"[0:s:{self.burn}]scale={w}:{h}[s];[0:V:{self.track}][s]overlay=eof_action=pass,{size},{vf}[v]", "-map", "[v]"]
        forced = {"amf": ["-forced_idr", "1"], "cuda": ["-forced-idr", "1"]}.get(name, [])
        folder = hw.path_for(name, self.dir) + ("\\" if hw.is_windows(name) else "/")
        cmd = [hw.exe(name), "-v", "error", "-nostdin", "-y", *pre, "-readrate", "4", "-readrate_initial_burst", "30", "-ss", str(at),
               *media.SAFE, "-i", hw.path_for(name, self.v["path"]), *picture, "-map", f"0:a:{self.audio}?", *enc, *forced,
               "-force_key_frames", f"expr:gte(t,n_forced*{PIECE})", "-c:a", "aac", "-ac", "2", "-ar", "48000", "-b:a", "192k", "-sn", "-dn",
               "-map_metadata", "-1", "-map_chapters", "-1", "-output_ts_offset", str(at), "-muxdelay", "0", "-muxpreload", "0",
               "-f", "hls", "-hls_time", str(PIECE), "-hls_list_size", "0", "-hls_segment_type", "mpegts", "-hls_flags", "temp_file",
               "-start_number", str(n), "-hls_segment_filename", folder + "%d.ts", folder + "list.m3u8"]
        self.err = open(self.dir / "problem.txt", "wb")
        self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=self.err,
                                     env=hw.vaapi_env() if name == "vaapi" else None)
        self.first, self.run = n, self.run + 1

    def halt(self):
        if self.proc is not None:
            if self.proc.poll() is None:
                self.proc.kill()
            self.proc.wait()
            self.err.close()
            self.proc = None

    def close(self):
        with self.lock:
            self.halt()
            shutil.rmtree(self.dir, ignore_errors=True)

    def piece(self, n):
        """The file with piece `n`, once it is complete. None if the video ends before it."""
        with self.lock:
            self.seen, self.want = time.monotonic(), n
            if not self.dir.is_dir():
                raise HTTPException(410, "This player was closed")
            if self.file(n).exists():
                return self.file(n)
            if not self.running() or not self.first <= n <= self.newest() + 4:
                self.start(n)
            mine = self.run
        ends = time.monotonic() + 60
        while time.monotonic() < ends:
            if not self.dir.is_dir():
                raise HTTPException(410, "This player was closed")
            over = not self.running()  # asked first: the last piece can appear just before the end
            if self.file(n).exists():
                return self.file(n)
            if self.run != mine:
                if self.want != n:
                    raise HTTPException(410, "Skipped")
                mine = self.run
            elif over:
                with self.lock:
                    if self.run != mine or self.proc is None:
                        continue
                    if self.proc.returncode == 0:
                        return None
                    said = (self.dir / "problem.txt").read_text("utf-8", "replace")[-300:]
                    if len(self.paths) == 1 or self.newest() >= self.first:
                        log.warning("Playing video %s stopped: %s", self.v["id"], said)
                        raise HTTPException(500, "This video could not be converted for playing")
                    self.paths = self.paths[1:]
                    self.start(n)
                    mine = self.run
            time.sleep(0.05)
        raise HTTPException(504, "The server is too busy to play this right now")


class Players:
    def __init__(self):
        self.open, self.lock, self.stop = {}, threading.Lock(), threading.Event()

    def get(self, uid, tab, v, *how):
        """The conversion for one browser tab. Another track, size or video replaces the one it had."""
        key = v["path"], v["mtime"], *how
        drop = []
        try:
            with self.lock:
                p = self.open.get((uid, tab))
                if p and p.key == key:
                    return p
                if p:
                    drop.append(self.open.pop((uid, tab)))
                mine = sorted((k for k in self.open if k[0] == uid), key=lambda k: self.open[k].seen)
                drop += [self.open.pop(k) for k in mine[:-1]]  # two at a time each
                if sum(x.running() for x in self.open.values()) >= MOST:
                    raise HTTPException(503, "Too many people are watching at the moment. Try again in a few minutes.")
                p = self.open[uid, tab] = Playing(uid, key, v, *how)
                return p
        finally:
            for x in drop:
                x.close()

    def close(self, uid, tab):
        with self.lock:
            p = self.open.pop((uid, tab), None)
        if p:
            p.close()

    def tidy(self, now=None):
        now = now or time.monotonic()
        with self.lock:
            left = [self.open.pop(k) for k, p in list(self.open.items()) if now - p.seen > 600]
            here = list(self.open.values())
        for p in left:
            p.close()
        for p in here:
            with p.lock:
                if p.running() and (now - p.seen > 120 or p.newest() > p.want + AHEAD):
                    p.halt()  # starts again when it is needed
                for f in p.dir.glob("*.ts"):
                    if f.stem.isdigit() and int(f.stem) < p.want - BEHIND:
                        f.unlink(missing_ok=True)

    def look(self):
        shutil.rmtree(FOLDER, ignore_errors=True)  # from before a restart
        while not self.stop.wait(2):
            try:
                self.tidy()
            except Exception:
                log.exception("Tidying up after players failed; carrying on")
        for k in list(self.open):
            self.close(*k)


players = Players()


def _count(v):
    return max(1, math.ceil(v["duration"] / PIECE - 0.02))


def _how(vid, u, track, audio, burn, height):
    return video(vid, u), track, audio, burn, min(height, 2160)


Track, Tab = Query(0, ge=0, le=99), Query(pattern=r"^[\w-]{1,40}$")


@api.get("/videos/{vid}/play.m3u8")
def playlist(vid: int, tab: str = Tab, track: int = Track, audio: int = Track, burn: int | None = Query(None, ge=0, le=99),
             height: int = Query(1080, ge=0), u=User):
    v = video(vid, u)
    if photos.is_one(v):
        raise HTTPException(409, "This is a photo")
    q = urlencode({k: x for k, x in dict(tab=tab, track=track, audio=audio, burn=burn, height=height).items() if x is not None})
    out = ["#EXTM3U", "#EXT-X-VERSION:3", f"#EXT-X-TARGETDURATION:{PIECE + 1}", "#EXT-X-MEDIA-SEQUENCE:0", "#EXT-X-PLAYLIST-TYPE:VOD"]
    for n in range(_count(v)):
        out += [f"#EXTINF:{max(0.1, min(PIECE, v['duration'] - n * PIECE)):.3f},", f"play/{n}.ts?{q}"]
    return Response("\n".join([*out, "#EXT-X-ENDLIST", ""]), media_type="application/vnd.apple.mpegurl")


@api.get("/videos/{vid}/play/{n}.ts")
def piece(vid: int, n: int, tab: str = Tab, track: int = Track, audio: int = Track, burn: int | None = Query(None, ge=0, le=99),
          height: int = Query(1080, ge=0), u=User):
    v, *how = _how(vid, u, track, audio, burn, height)
    if not 0 <= n < _count(v):
        raise HTTPException(404)
    f = players.get(u["id"], tab, v, *how).piece(n)
    if f is None:
        raise HTTPException(404, "The video ends before this")
    return FileResponse(f, media_type="video/mp2t")


@api.delete("/players/{tab}", status_code=204)
def close(tab: str, u=User):
    players.close(u["id"], tab)


@api.get("/videos/{vid}/picture")
def picture(vid: int, u=User):
    """A photo, upright and in a format every browser shows"""
    v = video(vid, u)
    if not photos.is_one(v):
        raise HTTPException(404)
    try:
        return FileResponse(photos.plain(v), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})
    except RuntimeError as e:
        raise HTTPException(409, f"The photo cannot be shown: {e}")


# ---- what is in a file
@api.get("/videos/{vid}/details")
def details(vid: int, u=User):
    v = video(vid, u)
    try:
        d = media.describe(v["path"])
    except (OSError, ValueError, subprocess.TimeoutExpired):
        raise HTTPException(409, "The file cannot be read at the moment. Its drive or network folder may be disconnected.")
    f = Path(v["path"])
    main = next(iter(d["video"]), {})
    sound = {t["codec"] for t in d["audio"][:1]}
    box = f.suffix.lower()
    # What every browser opens by itself. Anything else is converted while it plays.
    direct = (box in (".mp4", ".m4v") and main.get("codec") == "h264" and main.get("pix_fmt") in ("yuv420p", "yuvj420p") and sound <= {"aac", "mp3"}
              or box == ".webm" and main.get("codec") in ("vp8", "vp9") and main.get("pix_fmt") == "yuv420p" and sound <= {"opus", "vorbis"})
    for t in d["subs"]:
        t["kind"] = "text" if t["codec"] in media.TEXT_SUBS else "picture" if t["codec"] in PICTURES else "other"
    shots = one("SELECT length(shots)/8 n FROM visual WHERE video_id=?", vid)
    said = rows("SELECT source,lang,count(*) lines FROM lines WHERE video_id=? GROUP BY source,lang ORDER BY source,lang", vid)
    return dict(d, id=vid, title=v["name"], file=f.name, size=v["size"], modified=v["mtime"], added=v["added"], direct=direct,
                shots=shots["n"] if shots else 0, lines=said)


def _stamp(t):
    ms = round(max(0, t) * 1000)
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}.{ms % 1000:03d}"


@api.get("/videos/{vid}/captions")
def captions(vid: int, track: int | None = Query(None, ge=0, le=99), speech: str | None = Query(None, max_length=20), u=User):
    """Subtitles for the player: a text track of the file, or the speech Kirinuki wrote down in one language."""
    v = video(vid, u)
    if speech is not None:
        said = rows("SELECT start,end,text FROM lines WHERE video_id=? AND source='speech' AND lang=? ORDER BY start", vid, speech)
        text = "\n\n".join(["WEBVTT", *(f"{_stamp(x['start'])} --> {_stamp(max(x['end'], x['start'] + 0.5))}\n" + re.sub(r"\s*\n\s*", "\n", x["text"].strip())
                            .replace("&", "&amp;").replace("<", "&lt;") for x in said), ""])
        return Response(text, media_type="text/vtt")
    subs = json.loads(v["info"])["subs"]
    if track is None or track >= len(subs) or subs[track]["codec"] not in media.TEXT_SUBS:
        raise HTTPException(404, "This video has no such text subtitles")
    try:
        f = clips._cached((v["path"], v["mtime"], "captions", track), ".vtt", [[*media.SAFE, "-i", v["path"], "-map", f"0:s:{track}", "-c:s", "webvtt", "-f", "webvtt"]], clips._clips)
    except RuntimeError:
        raise HTTPException(500, "These subtitles could not be read")
    return FileResponse(f, media_type="text/vtt")


# ---- getting files back
@api.get("/videos/{vid}/file")
def original(vid: int, download: bool = False, u=User):
    """The file as it is stored, in parts if the browser asks for parts."""
    f = Path(video(vid, u)["path"])
    if not f.is_file():
        raise HTTPException(409, "The file is not available at the moment")
    head = {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(f.name)}"} if download else None
    return FileResponse(f, media_type=MIME.get(f.suffix.lower(), "application/octet-stream"), headers=head)


_tickets, _guard = {}, threading.Lock()


@api.post("/downloads")
def ask(videos: list[int] = Body(embed=True, min_length=1, max_length=10000), u=User):
    """Check a set of videos before the browser is sent to fetch them as one zip file."""
    mine = {r["id"]: r for r in rows("SELECT id,path,collection,size FROM videos WHERE user_id=?", u["id"])}
    picks = [mine[i] for i in dict.fromkeys(videos) if i in mine]
    here = [r for r in picks if os.path.isfile(r["path"])]
    if not here:
        raise HTTPException(409, "None of these files is available at the moment")
    with _guard:
        for k in [k for k, t in _tickets.items() if t[2] < time.time()]:
            del _tickets[k]
        key = secrets.token_urlsafe(18)
        _tickets[key] = u["id"], [(r["path"], r["collection"]) for r in here], time.time() + 3600
    return dict(id=key, videos=len(here), missing=len(set(videos)) - len(here), bytes=sum(r["size"] or 0 for r in here))


@api.get("/downloads/{key}")
def fetch(key: str, u=User):
    t = _tickets.get(key)
    if not t or t[0] != u["id"] or t[2] < time.time():
        raise HTTPException(404, "This download has expired. Start it again.")
    return StreamingResponse(_zip(t[1]), media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="Kirinuki {time.strftime("%Y-%m-%d")}.zip"'})


class _Out:
    """Collects what zipfile writes, so it can be sent on straight away instead of being saved first."""

    def __init__(self):
        self.parts = []

    def write(self, b):
        self.parts.append(bytes(b))
        return len(b)

    def flush(self):
        pass

    def take(self):
        b, self.parts = b"".join(self.parts), []
        return b


def _zip(files):
    out, used = _Out(), set()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:  # video does not get smaller
        for path, folder in files:
            p, n = Path(path), 1
            name = first = f"{folder}/{p.name}" if folder else p.name
            while name.lower() in used:
                n += 1
                name = first[:-len(p.suffix)] + f" ({n}){p.suffix}"
            used.add(name.lower())
            with open(p, "rb") as src, z.open(zipfile.ZipInfo(name, time.localtime(max(p.stat().st_mtime, 315619200))[:6]), "w", force_zip64=True) as dst:
                while b := src.read(2 << 20):
                    dst.write(b)
                    yield out.take()
    yield out.take()
