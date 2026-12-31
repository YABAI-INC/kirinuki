"""The process that does the queued work: python -m kirinuki worker. jobs.py starts it and restarts it.

Each lane of jobs.lanes() is a thread that does one job at a time. It exits once there has been nothing to do for a while.
The same process can work for a server elsewhere (python -m kirinuki worker --server URL): it then fetches the videos and sends
back what it made. `Here` and `There` are those two places, and nothing else in this file knows which one it has."""
import base64
import io
import json
import logging
import os
import queue
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import numpy as np

from . import config, faces, gops, hw, jobs, library, media, models, people, settings, signs, system, text, visual
from .db import one, run
from .ops import log, start_log

IDLE = float(os.environ.get("KIRINUKI_IDLE", "60"))
CACHE_GB = float(os.environ.get("KIRINUKI_WORK_CACHE_GB", "20"))  # videos a remote machine keeps for the next task on them
ROOM = 3e9  # bytes of memory that have to be free before a further heavy job starts beside another
_making = set()  # names of the files compression is writing now
_stop = threading.Event()  # the app is closing: put work back in the queue


def _sound(path):
    """Copy the sound as it is, except for lossless formats. As Opus those sound the same and take about a fifth of the space."""
    out = []
    for t in media.describe(path)["audio"]:
        i, n, c = t["index"], t["channels"], t["codec"]
        if (c in ("flac", "alac", "truehd", "mlp") or c.startswith("pcm_") or c == "dts" and "HD MA" in t["profile"]) and 1 <= n <= 8:
            out += [f"-c:a:{i}", "libopus", f"-b:a:{i}", f"{ {1: 96, 2: 160}.get(n, 64 * n)}k",
                    f"-filter:a:{i}", "aformat=channel_layouts=mono|stereo|3.0|quad|5.0|5.1|6.1|7.1"]
    return out


def _encode(src, tmp, info, quality, progress, cancelled, fast=True):
    name = hw.encoders("hevc", ten_bit=True)[0]
    pre, vf, enc = hw.encode_args(name, "hevc", quality, best=True, ten_bit=True, fast=fast)
    tmp.touch()  # a Windows ffmpeg needs an existing file to translate its path
    cmd = [hw.exe(name), "-v", "error", "-nostdin", "-y", *pre, *media.SAFE, "-i", hw.path_for(name, src), "-map", "0:v:0",
           "-map", "0:a?", "-map", "0:s?", "-map", "0:t?", "-c", "copy", *_sound(src), "-vf", vf, *enc,
           # Every picture at its own time. Else those of a file that gives its rate wrongly (23.81 for 23.976) are fitted to it, and some dropped
           "-fps_mode", "passthrough", "-enc_time_base", "-1", "-progress", "pipe:1", hw.path_for(name, tmp)]
    with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                          **system.tied(gently=False), env=hw.vaapi_env() if name == "vaapi" else None) as p:
        for line in p.stdout:
            if cancelled():
                p.kill()
                raise InterruptedError
            # Pictures and not time: ffmpeg gives the time of the track that is furthest behind, and none at all while a subtitle
            # track has not had its first line
            if line.startswith("frame=") and line[6:].strip().isdigit():
                progress(min(0.95, int(line[6:]) / max(1, info["duration"] * (info.get("fps") or 24))))
        err = p.stderr.read()
    if p.returncode:
        raise RuntimeError(err[-300:])


def _why_keep(src, tmp, info, new):
    """The reason not to replace the original, or None. Raises if the copy is broken."""
    if abs(new["duration"] - info["duration"]) > 1 or any(len(new[k]) != len(info[k]) for k in ("audio", "subs")):
        raise RuntimeError("Compressed copy did not match the original's length or tracks")
    if new["size"] > info["size"] * 0.85:
        return "Already efficiently encoded; original kept"
    ts = np.linspace(0.03, 0.97, 24) * info["duration"]
    was = _embed_at(src, ts, info)
    there = was.any(1)  # subtitles or sound can go on after the last picture
    if there.sum() < len(ts) / 2:
        raise RuntimeError("Too few pictures of the original could be read to check the copy")
    ts, was = ts[there], was[there]
    sim = (was * _embed_at(tmp, ts, info)).sum(1)
    # A time rounded differently gives the neighbouring picture of the copy. At a cut that is another shot, so low ones are looked at
    # again up to one picture either side; the half steps are for a flash of a single picture, which whole ones can jump over
    step = 1 / (info.get("fps") or 24)
    for i in np.flatnonzero(sim < 0.90):
        sim[i] = max(sim[i], (_embed_at(tmp, np.maximum(0, ts[i] + step * np.array([-1, -.5, .5, 1])), info) @ was[i]).max())
    if np.median(sim) < 0.97 or sim.min() < 0.90:
        return f"Compression would alter search results (similarity {sim.min():.2f}); original kept"


def compress(path, info, quality, progress, cancelled, into=None, fast=True):
    """Re-encode the video to HEVC and lossless sound to Opus, copy everything else, and keep it only if it is provably fine.
    Returns (new file or None, what to tell). The caller puts it in place with library.swap."""
    src = Path(path)
    if into is None:
        library.second_copy(src)
    tmp = (into or src.parent) / f".{src.stem}.{os.urandom(4).hex()}.kirinuki-tmp.mkv"  # never shared with another run
    _making.add(tmp.name)
    try:
        _encode(src, tmp, info, quality, progress, cancelled, fast)
        new = media.probe(tmp)
        if why := _why_keep(src, tmp, info, new):
            tmp.unlink()
            return None, why
        return tmp, f"{info['size'] / 1e6:.0f} MB to {new['size'] / 1e6:.0f} MB"
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    finally:
        _making.discard(tmp.name)


def _embed_at(path, ts, info):
    """What the search model sees at each time; zeros where the file has no picture."""
    out = []
    for t in ts:
        raw = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{t:.3f}", *media.SAFE, "-i", str(path), "-map", "0:v:0",
                              "-frames:v", "1", "-vf", hw.CPU_CHAIN, "-f", "rawvideo", "pipe:1"],
                             capture_output=True, check=True).stdout
        out.append(np.frombuffer(raw, np.uint8))
    has = np.array([len(x) > 0 for x in out])
    seen = models.embed_images([x for x in out if len(x)], media.SIZE, info) if has.any() else np.zeros((0, 1), np.float32)
    all_ = np.zeros((len(out), seen.shape[1]), np.float32)
    all_[has] = seen
    return all_


def _work():
    d = config.DATA / "cache" / "work"
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---- where the work comes from
class Here:
    """The queue and files of the app on this computer."""

    def lanes(self):
        return settings.get("lanes")

    def claim(self, kinds):
        job = jobs.claim(kinds)
        return job and (job, dict(one("SELECT * FROM videos WHERE id=?", job["video_id"])))

    def path(self, job, v):
        return v["path"]

    def start(self, job, v):
        self._sweep(v)
        last, asked = [0.0], [0.0, False]

        def progress(f):
            if time.monotonic() - last[0] > 0.5:
                last[0] = time.monotonic()
                run("UPDATE jobs SET progress=? WHERE id=?", f, job["id"])

        def cancelled():
            if _stop.is_set():
                return True
            if time.monotonic() - asked[0] > 0.5:  # a job whose video was deleted has no row left, and should stop as well
                r = one("SELECT stop FROM jobs WHERE id=?", job["id"])
                asked[:] = time.monotonic(), r is None or bool(r["stop"])
            return asked[1]
        return progress, cancelled

    def _sweep(self, v):
        """Remove what an interrupted compression of this video left behind."""
        src = Path(v["path"])
        for d in (src.parent, _work()):
            for f in d.iterdir() if d.is_dir() else ():
                if f.name.startswith(f".{src.stem}.") and f.name.endswith(".kirinuki-tmp.mkv") and f.name not in _making:
                    f.unlink(missing_ok=True)

    def waiting_subtitles(self, job, v):
        """The options of a subtitle job on the same video, which can be served from the same read."""
        r = one("SELECT opts FROM jobs WHERE video_id=? AND kind='subtitles' AND status='queued'", v["id"])
        return r and json.loads(r["opts"])

    def visual(self, job, v, r):
        library.save_visual(v["id"], r, job["kind"] == "glance")

    def shots(self, job, v):
        """What the picture index knows: (when each shot starts and ends, the vectors, the shot each of them is from)"""
        r = one("SELECT shots,codes,shot_id FROM visual WHERE video_id=?", v["id"])
        if not r:
            raise RuntimeError("The visuals of this video must be indexed first")
        return np.frombuffer(r["shots"], np.float32).reshape(-1, 2).astype(float), np.frombuffer(r["codes"], np.uint8).reshape(len(r["shot_id"]) // 4, -1), np.frombuffer(r["shot_id"], np.uint32)

    def people(self, job, v, found):
        people.save(v["id"], found)

    def lines(self, job, v, source, lines, extra=False):
        jobs.save_lines(job, source, lines, extra)

    def workplace(self, v):
        return _work() if (config.DATA.resolve() / "mounts") in Path(v["path"]).parents else None  # encoding over a network is slow

    def swap(self, job, v, tmp):
        library.swap(v, tmp)

    def finish(self, job, status, message, seconds):
        jobs.finish(job["id"], status, message, seconds)


class There:
    """A server somewhere else, over HTTPS. See machines.py for its side."""

    def __init__(self, server, key):
        import httpx
        self.net, self.http = httpx, httpx.Client(base_url=server.rstrip("/") + "/api/work", timeout=httpx.Timeout(60, connect=15),
                                                  headers={"authorization": f"Bearer {key}", "x-kirinuki": "1"})
        self.beats, self.most, self.used = {}, 1, {}  # how many lanes the server wants comes with the first job

    def lanes(self):
        return self.most

    def ask(self, method, path, patience=600, **kw):
        """Try again for a while when the connection is the problem, and never when the server says no."""
        ends, wait = time.monotonic() + patience, 1
        while True:
            try:
                r = self.http.request(method, path, **kw)
                if r.status_code < 500 or r.status_code == 507:
                    break
                why = f"the server answered {r.status_code}"
            except self.net.HTTPError as e:
                why = str(e) or type(e).__name__
            if time.monotonic() > ends or _stop.is_set():
                raise ConnectionError(f"Connection to the server lost: {why}")
            _stop.wait(wait)
            wait = min(30, wait * 2)
        if r.status_code >= 400:
            try:
                why = r.json()["detail"]
            except (ValueError, KeyError, TypeError):
                why = f"The server answered {r.status_code}"
            raise (InterruptedError if r.status_code == 410 else PermissionError if r.status_code in (401, 403, 426) else RuntimeError)(why)
        return r.content if r.headers.get("content-type") == "application/octet-stream" else r.json() if r.content else None

    def about(self):
        import platform
        return dict(version=config.VERSION, about=f"{platform.node()}, {'; '.join(hw.gpus()) or 'no graphics card'}"[:200])

    def claim(self, kinds):
        got = self.ask("POST", "/claim", patience=30, json=dict(kinds=kinds, **self.about()))
        if got:
            models.told, self.most = got["job"]["engine"], got["job"].get("lanes", 1)
        return got and (got["job"], got["video"])

    def path(self, job, v):
        """Fetch the video, or use it again if the last task on this machine needed it too."""
        d = _work()
        f, part = d / f"{v['id']}-{v['size']}-{int(v['mtime'])}{v['ext']}", d / f"{job['id']}.fetch"
        self.used[job["id"]] = f
        if not f.exists():
            kept = sorted((x for x in d.iterdir() if x.is_file() and not x.name.startswith(".") and x.suffix != ".fetch" and x not in self.used.values()), key=lambda x: x.stat().st_mtime)
            while kept and sum(x.stat().st_size for x in kept) + v["size"] > CACHE_GB * 1e9:
                kept.pop(0).unlink(missing_ok=True)
            if shutil.disk_usage(d).free < v["size"] * 2 + 2e9:
                raise RuntimeError("This worker does not have enough free disk space")
            ends = time.monotonic() + 600
            while (have := part.stat().st_size if part.exists() else 0) < v["size"]:
                try:
                    with self.http.stream("GET", f"/{job['id']}/file", headers={"range": f"bytes={have}-"}) as r, open(part, "ab") as out:
                        if r.status_code == 410:
                            raise InterruptedError
                        if r.status_code != 206:
                            raise RuntimeError(f"The video could not be downloaded ({r.status_code})")
                        for chunk in r.iter_bytes(1 << 20):
                            if self.beats[job["id"]]["stop"]:
                                raise InterruptedError
                            out.write(chunk)
                            ends = time.monotonic() + 600
                except self.net.HTTPError as e:
                    if time.monotonic() > ends:
                        raise ConnectionError(f"Connection to the server lost: {e}")
                    _stop.wait(3)
                if _stop.is_set():
                    raise InterruptedError
            part.replace(f)
        os.utime(f)
        return f

    def start(self, job, v):
        b = self.beats[job["id"]] = dict(progress=0.0, stop=False, over=threading.Event())

        def beat():
            while not b["over"].wait(10):
                try:
                    b["stop"] |= self.ask("POST", f"/{job['id']}/beat", patience=60, json=dict(progress=b["progress"]))["stop"]
                except (InterruptedError, PermissionError, RuntimeError):
                    b["stop"] = True  # the server gave this task to somebody else, or it is gone
                except ConnectionError:
                    pass
        threading.Thread(target=beat, daemon=True).start()
        return lambda f: b.update(progress=f), lambda: _stop.is_set() or b["stop"]

    def waiting_subtitles(self, job, v):
        return job.get("subtitles")

    def visual(self, job, v, r):
        out = io.BytesIO()
        np.savez(out, **{k: r[k] for k in ("shots", "times", "shot_id", "codes")})
        self.ask("POST", f"/{job['id']}/visual", content=out.getvalue())

    def shots(self, job, v):
        with np.load(io.BytesIO(self.ask("GET", f"/{job['id']}/shots")), allow_pickle=False) as z:
            return z["shots"].astype(float), z["codes"], z["shot_id"]

    def people(self, job, v, found):
        self.ask("POST", f"/{job['id']}/people", json=dict(found=[(float(t), k, [float(b) for b in box], float(sure), [round(float(x), 5) for x in vec], base64.b64encode(p).decode()) for t, k, box, sure, vec, p in found]))

    def lines(self, job, v, source, lines, extra=False):
        self.ask("POST", f"/{job['id']}/lines", json=dict(source=source, extra=extra, lines=[(float(a), float(b), t, lang) for a, b, t, lang in lines]))

    def workplace(self, v):
        return _work()

    def swap(self, job, v, tmp):
        size, at = tmp.stat().st_size, 0
        with open(tmp, "rb") as f:
            while at < size:
                f.seek(at)
                at = self.ask("PATCH", f"/{job['id']}/video?at={at}", content=f.read(16 << 20))["at"]
        self.ask("POST", f"/{job['id']}/swap", json=dict(size=size))
        tmp.unlink()

    def finish(self, job, status, message, seconds):
        if b := self.beats.pop(job["id"], None):
            b["over"].set()
        self.used.pop(job["id"], None)
        (_work() / f"{job['id']}.fetch").unlink(missing_ok=True)
        try:
            self.ask("POST", f"/{job['id']}/done", json=dict(status=status, message=message, seconds=seconds))
        except (InterruptedError, ConnectionError, RuntimeError) as e:
            log.warning("The server did not take the result of job %s: %s", job["id"], e)


# ---- the work itself
def _do(place, job, v, progress, cancelled):
    info, o = json.loads(v["info"]), json.loads(job["opts"])
    path = place.path(job, v)
    if job["kind"] == "glance":
        r = visual.glance(path, info, o["sensitivity"], progress=progress, cancelled=cancelled)
        place.visual(job, v, r)
        return f"{len(r['shots'])} shots at first sight"
    if job["kind"] == "visual":
        # A waiting subtitle job is served from the same read: on a slow drive, reading is the bottleneck.
        sub = place.waiting_subtitles(job, v)
        tracks = text.pick_tracks(info, sub["sub_langs"]) if sub else []
        raw = {t["index"]: [] for t in tracks}
        r = visual.index_video(path, info, o["every"], o["sensitivity"], dedupe=0.97 if o["dedupe"] else 0,
                               progress=progress, cancelled=cancelled, subs=raw)
        place.visual(job, v, r)
        if raw:
            place.lines(job, v, "subtitles", text.tidy(raw, info), extra=True)
        return "1 shot" if len(r["shots"]) == 1 else f"{len(r['shots'])} shots"
    if job["kind"] == "subtitles":
        lines = text.subtitles(path, info, o["sub_langs"])
        place.lines(job, v, "subtitles", lines)
        return f"{len(lines)} lines"
    if job["kind"] == "speech":
        lines = text.speech(path, info, o["speech_model"], o["speech_lang"], o["speech_task"], o["audio_track"],
                            progress, cancelled)
        place.lines(job, v, "speech", lines)
        return f"{len(lines)} lines"
    tmp, msg = compress(path, info, o["compress_quality"], progress, cancelled, place.workplace(v),
                        o.get("compress_speed", "fast") != "best")
    if tmp:
        try:
            place.swap(job, v, tmp)
        finally:
            tmp.unlink(missing_ok=True)
    return msg


def _watch(place, all_, v):
    """Faces and text on screen, or one of them: {job id: (status, message)}. `all_`: [(job, progress, cancelled)]. The pictures are read
    once, each task looks at them on a thread of its own, and one that fails or is cancelled leaves the other alone."""
    info, path, first = json.loads(v["info"]), place.path(all_[0][0], v), all_[0][0]
    spans, codes, shot = place.shots(first, v)
    long, todo, out = max(1, info["duration"]), [], {}

    def work(job, progress, cancelled, waiting):
        try:
            o = json.loads(job["opts"])
            if job["kind"] == "screen":
                take, end = signs.looker(info, spans)
            else:
                take, end = people.looker(info, spans, o["people"] if o["people"] in ("real", "drawn") else people.kinds(codes, shot, len(spans)))
            while (x := waiting.get()) is not None:
                if isinstance(x, BaseException):
                    raise x
                if cancelled():
                    raise InterruptedError
                take(*x)
                progress(min(1, x[0] / long))
            found = end()
            if job["kind"] == "screen":
                place.lines(job, v, "screen", found)
                out[job["id"]] = "done", "1 text" if len(found) == 1 else f"{len(found)} texts"
            else:
                place.people(job, v, found)
                out[job["id"]] = "done", f"{len(found)} faces"
        except BaseException as e:
            out[job["id"]] = _failed(job, e)

    for job, progress, cancelled in all_:
        waiting = queue.Queue(8)
        todo.append((threading.Thread(target=work, args=(job, progress, cancelled, waiting), daemon=True), waiting))
        todo[-1][0].start()

    def give(n, x):
        """False once nobody takes it any more"""
        th, waiting = todo[n]
        while th.is_alive():
            try:
                waiting.put(x, timeout=.5)
                return True
            except queue.Full:
                pass
        return False
    end, wide = None, tuple(signs.WIDE if job["kind"] == "screen" else faces.WIDE for job, *_ in all_)
    try:
        for t, xs in gops.pictures(path, spans, wide):
            if not sum(give(n, (t, x)) for n, x in enumerate(xs)):
                break
    except Exception as e:
        end = e
    for n in range(len(todo)):
        give(n, end)
    for th, _ in todo:
        th.join()
    return out


def _failed(job, e):
    if isinstance(e, InterruptedError):
        return ("queued", "") if _stop.is_set() else ("cancelled", "")
    log.error("Job %s (%s) of video %s failed", job["id"], job["kind"], job["video_id"], exc_info=e)
    return "error", str(e)[:300] or type(e).__name__


def _loop(place, lane, last):
    """`last`: when each lane last had work, and infinity while it has some"""
    while not _stop.is_set():
        try:
            most = place.lanes()
            beside = most > 1 and lane != "io" and any(last[x] == float("inf") for x in jobs.LANES if x not in (lane, "io"))
            free = system.free_memory() if beside else None
            kinds = jobs.lanes(most)[lane]
            got = place.claim(kinds) if kinds and (free is None or free > ROOM) else None
        except PermissionError as e:  # the key was withdrawn, or this machine needs an update
            log.error("%s", e)
            _stop.set()
            return
        except ConnectionError as e:
            log.warning("%s", e)
            got = None
        if not got:
            _stop.wait(0.5 if isinstance(place, Here) else 3)
            continue
        last[lane] = float("inf")
        (job, v), t = got, time.monotonic()
        both = [(j, *place.start(j, v)) for j in (job, *job.get("mates", ()))]
        try:
            ended = _watch(place, both, v) if job["kind"] in jobs.TOGETHER else {job["id"]: ("done", _do(place, *both[0][:1], v, *both[0][1:]))}
        except BaseException as e:
            ended = {j["id"]: _failed(j, e) for j, *_ in both}
        for j, *_ in both:
            place.finish(j, *ended[j["id"]], (time.monotonic() - t) * (jobs.SHARE[j["kind"]] if len(both) > 1 else 1))
        last[lane] = time.monotonic()


def main(server="", key="", attached=False):
    start_log("worker")
    signal.signal(signal.SIGTERM, lambda *_: _stop.set())
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # Ctrl+C reaches the app too, which then asks us to stop
    place = There(server, key) if server else Here()
    if attached:  # the app holds the other end of this pipe. It closes when the app asks us to stop, and when the app is gone
        threading.Thread(target=lambda: (sys.stdin.buffer.read(), _stop.set()), daemon=True).start()
    last = dict.fromkeys(jobs.LANES, time.monotonic())
    lanes = [threading.Thread(target=_loop, args=(place, lane, last), name=lane, daemon=True) for lane in jobs.LANES]
    for t in lanes:
        t.start()
    while not _stop.wait(0.5):
        if time.monotonic() - max(last.values()) > IDLE:
            _stop.set()
    for t in lanes:
        t.join(15)
    log.info("Nothing left to do; the worker is closing")
    logging.shutdown()
    os._exit(0)  # graphics drivers can hang while unloading, and everything is already saved


def serve(server, key, plain=False):
    """Work for a server elsewhere for as long as this runs. The graphics card is only held while there is something to do."""
    u = urlsplit(server)
    if u.scheme != "https" and not plain and u.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise SystemExit("Videos and the key would travel unencrypted. Use an https address, or add --plain on a network you trust.")
    start_log("worker")
    signal.signal(signal.SIGTERM, lambda *_: _stop.set())
    signal.signal(signal.SIGINT, lambda *_: _stop.set())
    there, child, crashes, told = There(server, key), None, 0, None
    log.info("Working for %s", server)
    while not _stop.is_set():
        if child and child.poll() is not None:
            crashes = crashes + 1 if child.returncode else 0
            child = None
            _stop.wait(min(60, 2 ** crashes) if crashes else 0)
        if not child:
            try:
                waiting, told = there.ask("POST", "/waiting", patience=0, json=there.about())["waiting"], None
                if waiting:
                    child = subprocess.Popen([sys.executable, "-m", "kirinuki", "worker", "--child"], cwd=config.ROOT, stdin=subprocess.DEVNULL,
                                             env={**os.environ, "KIRINUKI_SERVER": server, "KIRINUKI_KEY": key}, **system.tied())
            except (OSError, RuntimeError) as e:  # PermissionError and ConnectionError are kinds of OSError
                if str(e) != told:
                    log.warning("%s", e)
                told = str(e)
                _stop.wait(25)
        _stop.wait(5)
    if child and child.poll() is None:
        child.terminate()
        try:
            child.wait(20)
        except subprocess.TimeoutExpired:
            child.kill()
