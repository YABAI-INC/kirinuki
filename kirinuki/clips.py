"""Thumbnails, browser-playable previews and exports, made on demand and cached up to a size cap."""
import hashlib
import json
import os
import re
import subprocess
import threading
import uuid
from fractions import Fraction
from pathlib import Path

from . import config, hw, media, photos

_thumbs, _clips, _ahead = threading.Semaphore(3), threading.Semaphore(3), threading.Semaphore(2)
_trim, _guard, _busy = threading.Lock(), threading.Lock(), {}
CACHE = config.DATA / "cache"
EXPORTS = {"mp4": "video/mp4", "hevc": "video/mp4", "av1": "video/mp4", "vp9": "video/webm", "mkv": "video/x-matroska", "prores": "video/quicktime", "dnxhr": "video/quicktime",
           "gif": "image/gif", "webp": "image/webp", "mp3": "audio/mpeg", "wav": "audio/wav", "png": "image/png", "jpg": "image/jpeg"}


def _cached(key, ext, build, slots):
    CACHE.mkdir(parents=True, exist_ok=True)
    out = CACHE / (hashlib.sha1(repr(key).encode()).hexdigest() + ext)
    with _guard:
        lock, users = _busy.get(out, (threading.Lock(), 0))
        _busy[out] = lock, users + 1
    try:
        with lock:  # a click on a clip already being prepared waits for that one instead of starting over
            if out.exists():
                os.utime(out)
                return out
            return _make(out, ext, build, slots)
    finally:
        with _guard:
            lock, users = _busy.pop(out)
            if users > 1:
                _busy[out] = lock, users - 1


def made(key, ext, make):
    """A cached file that `make(path)` writes."""
    return _cached(key, ext, make, _thumbs)


def _write(out, tmp, build, slots):
    if callable(build):
        try:
            build(tmp)
            return os.replace(tmp, out)
        except (OSError, ValueError) as e:
            raise RuntimeError(str(e))
        finally:
            tmp.unlink(missing_ok=True)
    with slots:
        try:
            for args in build:
                name = "cpu"
                if isinstance(args, tuple):  # (hardware path, arguments)
                    name, args = args
                tmp.touch()  # a Windows ffmpeg needs an existing file to translate its path
                r = subprocess.run([hw.exe(name), "-v", "error", "-nostdin", "-y", *args, hw.path_for(name, tmp)],
                                   capture_output=True, timeout=600, env=hw.vaapi_env() if name == "vaapi" else None)
                if r.returncode == 0 and tmp.exists() and tmp.stat().st_size:
                    os.replace(tmp, out)
                    break
            else:
                raise RuntimeError(r.stderr.decode(errors="replace")[-300:])
        finally:
            tmp.unlink(missing_ok=True)


def _make(out, ext, build, slots):
    _write(out, CACHE / f"tmp-{uuid.uuid4().hex}{ext}", build, slots)
    with _trim:
        files = sorted(((f.stat().st_mtime, f.stat().st_size, f) for f in CACHE.iterdir()
                        if f.is_file() and not f.name.startswith("tmp-")),
                       reverse=True)
        total = 0
        for _, size, f in files:
            total += size
            if total > config.THUMB_CACHE_MB * 1e6 and f != out:
                f.unlink(missing_ok=True)
    return out


def _info(v):
    return json.loads(v["info"]) if "info" in v.keys() and v["info"] else {}


def _from(v, start, seconds):
    """What to tell ffmpeg for this part of a video. The file comes last."""
    return photos.as_input(v, seconds) if photos.is_one(v) else ["-ss", f"{start:.3f}", "-t", f"{seconds:.3f}", *media.SAFE, "-i", v["path"]]


def thumb(v, t, width):
    if photos.is_one(v):
        def small(out):
            im = photos.upright(v["path"], max(width, 1) * 4)  # a tall picture may be much higher than wide
            im.resize((width, max(2, round(im.height * width / im.width))), 3).save(out, "WEBP", quality=78)
        return made((v["path"], v["mtime"], "photo", width), ".webp", small)
    t = max(0, min(t, v["duration"] - 0.1))
    return _cached((v["path"], v["mtime"], round(t, 2), width), ".webp",
                   [["-ss", f"{t:.3f}", *media.SAFE, "-i", v["path"], "-map", "0:v:0", "-frames:v", "1", "-vf", f"scale={width}:-2",
                     "-c:v", "libwebp", "-quality", "72"]], _thumbs)


def _encoded(v, cut, codec, quality, height, sound, tail):
    """Ways to encode one cut, best first."""
    build, info = [], _info(v)
    if hw.encoders(codec)[0] == "cuda" and hw.decoders(info.get("codec", ""), info.get("pix_fmt", ""))[0] == "cuda":
        # Frames never leave the card, about twice as fast as scaling on the processor.
        _, _, enc = hw.encode_args("cuda", codec, quality)
        scale = f"scale_cuda=-2:'min({height},ih)':format=yuv420p" if height else "scale_cuda=format=yuv420p"
        build.append(["-hwaccel", "cuda", "-hwaccel_output_format", "cuda", *cut, "-map", "0:v:0", "-vf", scale, *sound,
                      *enc, *tail])
    size = f"scale=-2:'min({height},ih)'" if height else "null"
    for name in hw.encoders(codec):
        pre, vf, enc = hw.encode_args(name, codec, quality)
        build.append((name, [*pre, *cut[:-1], hw.path_for(name, cut[-1]), "-map", "0:v:0", "-vf", f"{size},{vf}", *sound,
                             *enc, *tail]))
    return build


def clip(v, start, end, fmt="mp4", height=720, audio=0, quality=23, fps=0, loud=False):
    """`audio`: a track, or -1 for a silent clip. `quality` is x264's scale, and is translated for the others. `fps` 0 keeps the rate."""
    start, end = max(0, start), min(end, v["duration"])
    still = photos.is_one(v)
    if still and fmt in ("mp3", "wav"):
        raise RuntimeError("A photo has no sound")
    cut = _from(v, start, end - start)
    level = ["-af", "loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000"] if loud else []
    sound = lambda codec, *a: ["-map", f"0:a:{audio}?", "-c:a", codec, *a, "-ac", "2", *level] if audio >= 0 else ["-an"]  # noqa: E731
    aac, pcm = sound("aac", "-b:a", "160k"), sound("pcm_s16le", "-ar", "48000")
    tail = ["-sn", "-map_metadata", "-1", *(["-r", f"{fps:g}"] if fps else [])]
    size = f"scale=-2:'min({height},ih)'" if height else "scale='trunc(iw/2)*2':'trunc(ih/2)*2'"
    deep = "10" in _info(v).get("pix_fmt", "")
    if fmt in ("gif", "webp"):
        moving = f"fps={min(fps, 30) if fps else 12:g},scale=-2:'min({height or 480},ih)':flags=lanczos"
        build = [[*cut, "-filter_complex", f"[0:v:0]{moving},split[a][b];[a]palettegen[p];[b][p]paletteuse"]] if fmt == "gif" else \
            [[*cut, "-map", "0:v:0", "-vf", moving, "-an", "-c:v", "libwebp_anim", "-quality", str(max(20, 100 - quality)), "-loop", "0"]]
    elif fmt in ("mp3", "wav"):
        build = [[*cut, "-map", f"0:a:{max(0, audio)}", *(["-c:a", "libmp3lame", "-q:a", "2"] if fmt == "mp3" else ["-c:a", "pcm_s16le"]), *level]]
    elif fmt in ("png", "jpg"):
        build = [[*cut, "-map", "0:v:0", "-frames:v", "1", "-vf", size, *(["-q:v", "2"] if fmt == "jpg" else [])]]
    elif fmt == "mkv" and not still:
        build = [[*cut, "-map", "0:v:0", *(["-map", "0:a?"] if audio >= 0 else []), "-map", "0:s?", "-c", "copy"]]
    elif fmt == "av1":
        build = [[*cut, "-map", "0:v:0", "-vf", size, "-c:v", "libsvtav1", "-preset", "8", "-crf", str(min(63, round(quality * 1.4))), "-pix_fmt", "yuv420p10le" if deep else "yuv420p", *aac, *tail, "-movflags", "+faststart"]]
    elif fmt == "vp9":
        build = [[*cut, "-map", "0:v:0", "-vf", size, "-c:v", "libvpx-vp9", "-crf", str(min(63, round(quality * 1.4))), "-b:v", "0", "-row-mt", "1", "-cpu-used", "4", "-deadline", "good", "-pix_fmt", "yuv420p",
                  *sound("libopus", "-b:a", "128k", "-ar", "48000"), *tail]]
    elif fmt == "prores":
        build = [[*cut, "-map", "0:v:0", "-vf", size, "-c:v", "prores_ks", "-profile:v", "hq", "-pix_fmt", "yuv422p10le", "-vendor", "apl0", *pcm, *tail]]
    elif fmt == "dnxhr":
        build = [[*cut, "-map", "0:v:0", "-vf", f"{size},scale='max(256,iw)':-2", "-c:v", "dnxhd", "-profile:v", "dnxhr_hqx" if deep else "dnxhr_hq", "-pix_fmt", "yuv422p10le" if deep else "yuv422p", *pcm, *tail]]
    else:
        codec, tag = ("hevc", ["-tag:v", "hvc1"]) if fmt == "hevc" else ("h264", [])
        build = _encoded(v, cut, codec, quality, height, aac, [*tag, *tail, "-movflags", "+faststart"])
    ext = {"hevc": ".mp4", "av1": ".mp4", "vp9": ".webm", "prores": ".mov", "dnxhr": ".mov"}.get(fmt, "." + fmt)
    return _cached((v["path"], v["mtime"], round(start, 2), round(end, 2), fmt, height, audio, quality, *((fps, loud) if fps or loud else ())), ext, build, _clips)


def prepare(*args):
    """Make a clip ahead of time, unless enough of that is going on already."""
    if _ahead.acquire(blocking=False):
        try:
            clip(*args)
        except RuntimeError:
            pass  # asking for it properly will report the problem
        finally:
            _ahead.release()


# ---- files for an editing program
EDIT = {"h264": ".mp4", "prores": ".mov", "dnxhr": ".mov"}


def edit_folder():
    """Where Premiere can reach the files: the Windows Videos folder in WSL, ~/Videos elsewhere."""
    if d := os.environ.get("KIRINUKI_CLIPS"):
        return Path(d)
    return Path(hw.windows_folder("MyVideos") or Path.home() / "Videos") / "Kirinuki"


RATES = [Fraction(n, d) for n, d in ((24000, 1001), (24, 1), (25, 1), (30000, 1001), (30, 1), (50, 1), (60000, 1001), (60, 1))]


def frame_rate(fps):
    """The exact rate meant by a measured one: files with rounded times report 23.976 as 23.81."""
    near = min(RATES, key=lambda r: abs(r - fps))
    return near if abs(near - fps) < 0.01 * fps else Fraction(fps).limit_denominator(1001)


def edit_file(v, start, end, handles=1.0, fmt="h264", audio=0, label="", folder=None):
    """A frame-accurate cut with spare footage either side, in a format Premiere opens. Returns (path, in, out)."""
    a, b = max(0, start - handles), min(v["duration"], end + handles)
    cut = _from(v, a, b - a)
    # One uneven frame makes Premiere take the file for 23.77 fps, so the rate is forced to be constant and exact.
    tail = ["-r", str(frame_rate(json.loads(v["info"])["fps"])), "-fps_mode", "cfr", "-sn", "-dn", "-map_chapters", "-1",
            "-map_metadata", "-1"]
    if fmt == "dnxhr":  # what Avid works with by itself
        deep = "10" in json.loads(v["info"]).get("pix_fmt", "")
        build = [[*cut, "-map", "0:v:0", "-map", f"0:a:{audio}?", "-c:v", "dnxhd", "-profile:v", "dnxhr_hqx" if deep else "dnxhr_hq",
                  "-pix_fmt", "yuv422p10le" if deep else "yuv422p", "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", *tail]]
    elif fmt == "prores":
        build = [[*cut, "-map", "0:v:0", "-map", f"0:a:{audio}?", "-c:v", "prores_ks", "-profile:v", "hq", "-pix_fmt", "yuv422p10le",
                  "-vendor", "apl0", "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", *tail]]
    else:  # a keyframe twice a second keeps scrubbing smooth
        build = _encoded(v, cut, "h264", 16, 0, ["-map", f"0:a:{audio}?", "-c:a", "aac", "-b:a", "320k", "-ar", "48000", "-ac", "2"],
                         ["-g", "12", *tail, "-movflags", "+faststart"])
    key = hashlib.sha1(repr((v["path"], v["mtime"], round(a, 3), round(b, 3), fmt, audio, "cfr")).encode()).hexdigest()[:5]
    name = re.sub(r'[\x00-\x1f/\\:*?"<>|#%]+', " ", label or v["name"])[:90].strip(" .") or "clip"
    kept = folder is None  # files in the owner's folder may be in a project, so they are never touched again
    folder = folder or edit_folder()
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"{name} {int(start) // 60:02d}m{int(start) % 60:02d}s {key}{EDIT[fmt]}"
    if out.exists():
        if not kept:
            os.utime(out)  # still wanted, so not cleared away yet
    else:
        _write(out, out.with_name(f".{uuid.uuid4().hex}{out.suffix}"), build, _clips)
    return out, start - a, end - a
