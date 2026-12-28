"""Probing and decoding. Everything that shells out to ffmpeg for reading lives here."""
import json
import queue
import re
import subprocess
import tempfile
import threading
from fractions import Fraction
from pathlib import Path

import av
import numpy as np

from . import av1, gops, hw, photos
from .hw import CONTAINERS, SIZE

TEXT_SUBS = {"ass", "ssa", "subrip", "srt", "webvtt", "mov_text", "text"}


SAFE = ["-format_whitelist", CONTAINERS, "-protocol_whitelist", "file,pipe"]  # goes before every -i that opens somebody's file


def probe(path, name=None):
    """`name`: what the file is called, where the one on the disk says nothing"""
    if photos.is_photo(name or path):
        return photos.probe(path)
    r = subprocess.run(["ffprobe", "-v", "error", *SAFE, "-show_streams", "-show_format", "-of", "json", str(path)],
                       capture_output=True, text=True, timeout=120)
    if r.returncode:
        raise ValueError(f"Not a readable video: {r.stderr.strip()[:200]}")
    d = json.loads(r.stdout)
    video = next((s for s in d["streams"] if s["codec_type"] == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    if video is None:
        raise ValueError("No video stream")

    def tracks(kind):
        out = []
        for s in d["streams"]:
            if s["codec_type"] == kind:
                tags = {k.lower(): v for k, v in s.get("tags", {}).items()}
                out.append(dict(index=len(out), codec=s.get("codec_name", "?"), lang=tags.get("language", "und"),
                                title=tags.get("title", ""), default=bool(s.get("disposition", {}).get("default"))))
        return out

    return dict(duration=float(d["format"].get("duration") or 0), size=int(d["format"]["size"]),
                codec=video["codec_name"], pix_fmt=video.get("pix_fmt", ""), width=video["width"],
                height=video["height"], fps=float(Fraction(video.get("avg_frame_rate", "0/1") if
                video.get("avg_frame_rate") not in (None, "0/0") else "24/1")),
                audio=tracks("audio"), subs=tracks("subtitle"))


def describe(path):
    """Everything worth showing about a file, for its details and the player."""
    if photos.is_photo(path):
        return photos.about(path)
    r = subprocess.run(["ffprobe", "-v", "error", *SAFE, "-show_streams", "-show_format",
                        "-show_chapters", "-of", "json", str(path)], capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise ValueError(r.stderr.strip()[:200])
    d = json.loads(r.stdout)
    out = dict(container=d["format"].get("format_long_name", ""), duration=float(d["format"].get("duration") or 0),
               bitrate=int(d["format"].get("bit_rate") or 0), video=[], audio=[], subs=[],
               chapters=[dict(start=float(c["start_time"]), title=c.get("tags", {}).get("title", "")) for c in d.get("chapters", [])])
    where = dict(video="video", audio="audio", subtitle="subs")
    for s in d["streams"]:
        flags = s.get("disposition", {})
        if s["codec_type"] not in where or flags.get("attached_pic"):
            continue
        tags, into = {k.lower(): v for k, v in s.get("tags", {}).items()}, out[where[s["codec_type"]]]
        t = dict(index=len(into), codec=s.get("codec_name", "?"), profile=str(s.get("profile", "")), lang=tags.get("language", "und"), title=tags.get("title", ""),
                 default=bool(flags.get("default")), forced=bool(flags.get("forced")), bitrate=int(s.get("bit_rate") or tags.get("bps") or tags.get("bps-eng") or 0))
        if s["codec_type"] == "video":
            rate = s.get("avg_frame_rate", "0/0")
            t.update(width=s.get("width"), height=s.get("height"), pix_fmt=s.get("pix_fmt", ""), fps=round(float(Fraction(rate)), 3) if not rate.endswith("/0") else 0,
                     hdr=s.get("color_transfer") in ("smpte2084", "arib-std-b67"))
        elif s["codec_type"] == "audio":
            t.update(channels=s.get("channels", 0), layout=s.get("channel_layout", ""), rate=int(s.get("sample_rate") or 0))
        into.append(t)
    return out


def _readahead(path, block=4 << 20, depth=6):
    """File contents in large blocks, read on another thread. Network-like mounts (WSL's /mnt/*)
    deliver roughly twice the throughput this way compared with ffmpeg's own small reads."""
    q, stop = queue.Queue(depth), threading.Event()

    def put(x):
        while not stop.is_set():
            try:
                return q.put(x, timeout=0.5)
            except queue.Full:
                pass

    def read():
        try:
            with open(path, "rb", buffering=0) as f:
                while (b := f.read(block)) and not stop.is_set():
                    put(b)
            put(None)
        except OSError as e:
            put(e)

    threading.Thread(target=read, daemon=True).start()
    try:
        while (b := q.get()) is not None:
            if isinstance(b, OSError):
                raise b
            yield b
    finally:
        stop.set()


def _feed_file(path, pipe, subs):
    for block in _readahead(path):
        pipe.write(block)


def _feed_av1(path, pipe, subs):
    """Write only the packets worth decoding, as IVF. Collects subtitle packets on the way past."""
    with open(path, "rb", buffering=4 << 20) as f, av.open(f) as c:
        s = c.streams.video[0]
        text = {c.streams.subtitles[i].index: i for i in subs or ()}
        extra = bytes(s.codec_context.extradata or b"")[4:]
        seq = next(av1.parse_sequence(p) for k, p in av1.obus(extra) if k == 1)
        pipe.write(av1.ivf_header(s.codec_context.width, s.codec_context.height))

        def packets():
            for p in c.demux([s, *(c.streams[i] for i in text)]):
                if not p.size or p.pts is None:
                    continue
                t = float(p.pts * p.time_base) - (c.start_time or 0) / av.time_base
                if p.stream.index == s.index:
                    yield t, bytes(p), p.is_keyframe
                else:
                    line = bytes(p).decode("utf-8", "replace")
                    if p.stream.codec_context.name in ("ass", "ssa"):
                        line = line.split(",", 8)[-1]  # ReadOrder,Layer,Style,Name,margins x3,Effect,Text
                    subs[text[p.stream.index]].append((t, t + float((p.duration or 0) * p.time_base), line))

        for i, (t, data) in enumerate(av1.prune(packets(), seq)):
            if i == 0:
                data = data[:2] + extra + data[2:] if data[:2] == b"\x12\x00" else extra + data
            pipe.write(av1.ivf_packet(max(0, round(t * 1000)), data))


def parse_srt(data):
    out = []
    for block in re.split(r"\r?\n\r?\n", data):
        m = re.search(r"(\d+):(\d+):(\d+)[,.](\d+) --> (\d+):(\d+):(\d+)[,.](\d+)[^\n]*\n(.*)", block, re.S)
        if m:
            g = [int(x) for x in m.groups()[:8]]
            a, b = (h * 3600 + mi * 60 + s + ms / 1000 for h, mi, s, ms in (g[:4], g[4:]))
            out.append((a, b, m.group(9)))
    return out


def _run(name, args, path, feed=None, subs=None):
    """Yield (seconds, planar 4:4:4 bytes) from one hardware path; fills `subs` {track: lines} if given."""
    tmp = tempfile.TemporaryDirectory(prefix="kirinuki-") if subs and feed is not _feed_av1 else None
    folder = hw.path_for(name, tmp.name) + ("\\" if hw.is_windows(name) else "/") if tmp else ""
    extra = [x for i in subs for x in ("-map", f"0:s:{i}", "-f", "srt", f"{folder}{i}.srt")] if tmp else []
    cmd = [hw.exe(name), "-v", "error", "-y", *args, "-fps_mode", "passthrough", "-an", "-sn", "-c:v", "rawvideo",
           "-enc_time_base", "1:90000",  # otherwise times are rounded to a guessed frame rate
           "-f", "nut", "pipe:1", *extra]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         stdin=subprocess.PIPE if feed else subprocess.DEVNULL, bufsize=1 << 20,
                         env=hw.vaapi_env() if name == "vaapi" else None)
    err, box = [], []

    def feeder():
        try:
            feed(path, p.stdin, subs)
        except BrokenPipeError:
            pass
        except Exception as e:
            box.append(e)
        finally:
            try:
                p.stdin.close()
            except OSError:
                pass

    drain = threading.Thread(target=lambda: err.append(p.stderr.read()), daemon=True)
    drain.start()
    th = threading.Thread(target=feeder, daemon=True) if feed else None
    if th:
        th.start()
    n, ended = 0, False
    try:
        with av.open(p.stdout, format="nut") as c:
            s = c.streams.video[0]
            for pkt in c.demux(s):
                if pkt.size:
                    n += 1
                    yield float(pkt.pts * s.time_base), np.frombuffer(pkt, np.uint8)
        ended = True
        p.wait(60)
        if tmp:
            for i in subs:
                f = Path(tmp.name, f"{i}.srt")
                subs[i] = parse_srt(f.read_text("utf-8", "replace")) if f.exists() else []
    except av.error.FFmpegError:
        pass
    finally:
        if not ended:
            p.kill()
        p.wait()
        if th:
            th.join(5)
        if tmp:
            tmp.cleanup()
    drain.join(2)
    if box:
        raise RuntimeError(f"Reading the file failed: {box[0]}")
    if n == 0:
        raise RuntimeError("decoder produced no frames: " + (err[0].decode(errors="replace")[-300:] if err else ""))


def _run_windows(name, args, vf, path, info, fast, subs):
    """The same through a Windows ffmpeg. It cannot read a WSL pipe reliably, so it is given files."""
    if info["codec"] == "av1" and fast:
        with tempfile.TemporaryDirectory(prefix="kirinuki-") as d:
            f = Path(d, "video.ivf")
            with open(f, "wb", buffering=4 << 20) as out:
                _feed_av1(path, out, subs)
            yield from _run(name, [*args, "-f", "ivf", "-i", hw.path_for(name, f), "-vf", vf], path)
    else:
        skip = ["-skip_frame", "noref"] if fast else []
        yield from _run(name, [*skip, *args, *SAFE, "-i", hw.path_for(name, path), "-map", "0:v:0", "-vf", vf], path, None, subs)


def _plans(path, info, fast, subs):
    piped = Path(path).suffix.lower() in (".mkv", ".webm")  # other containers may need seeking
    feed = _feed_file if piped else None
    src = [*SAFE, "-i", "pipe:0" if piped else str(path), "-map", "0:v:0"]
    av1_codec = info["codec"] == "av1"
    for name in hw.decoders(info["codec"], info["pix_fmt"]):
        args, vf = hw.decode_args(name, info["codec"], info["pix_fmt"])
        if hw.is_windows(name):
            yield _run_windows(name, args, vf, path, info, fast, subs)
            continue
        if name == "cpu" and fast:
            yield gops.everything(path, subs)
        if av1_codec and fast:
            yield _run(name, [*args, "-f", "ivf", "-i", "pipe:0", "-vf", vf], path, _feed_av1, subs)
        skip = ["-skip_frame", "noref"] if fast and not av1_codec else []
        yield _run(name, [*skip, *args, *src, "-vf", vf], path, feed, subs)


def decode(path, info, fast=True, subs=None):
    """Yield (seconds, yuv444 planes) for the frames worth looking at, on the best hardware path that works.

    `subs` maps wanted subtitle track numbers to lists, filled from the same read of the file.
    """
    last = None
    for frames in _plans(path, info, fast, subs):
        got = False
        for lines in (subs or {}).values():
            lines.clear()
        try:
            for item in frames:
                got = True
                yield item
            return
        except (RuntimeError, OSError, ValueError, subprocess.CalledProcessError) as e:  # PyAV's errors are among these
            if got:
                raise
            last = e
        finally:
            frames.close()
    raise last
