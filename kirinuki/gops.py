"""Reading video on the processor, one group of pictures per core.

A keyframe needs nothing before it, so every stretch from one keyframe to the next can be decoded by itself. Cores then never wait
for each other, which ffmpeg's own threads do. Two ways to read:

everything()  each picture other pictures depend on, in order: what shot detection needs
likely()      keyframes and probable cuts only, several times faster. A cut costs many bytes, so it shows in the packet sizes alone.
              Between a keyframe and the last probable cut after it only the pictures that cut depends on are decoded.
"""
import logging
import os
import threading
from collections import deque

import av
import numpy as np

from . import av1, photos
from .hw import CONTAINERS, SIZE

logging.getLogger("libav").setLevel(logging.CRITICAL)
CORES = max(1, int(os.environ.get("KIRINUKI_CORES") or min(16, len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 4)))
SMALL = 24         # packets one task has at least; formats with only keyframes would otherwise switch tasks at every picture
HOLD = 64 << 20    # bytes of one group read ahead of its decoder


class Unsuited(RuntimeError):
    """This file has to be read in the ordinary way."""


class Source:
    """The video packets of a file in groups, with the text subtitles that lie between them."""

    def __init__(self, path, subs=None):
        # Large reads: network-like drives (WSL's /mnt) are many times slower with ffmpeg's own small ones
        self.raw = open(path, "rb", buffering=4 << 20)
        self.file = av.open(self.raw, options=dict(format_whitelist=CONTAINERS, protocol_whitelist="file,pipe"))
        self.stream = s = next((v for v in self.file.streams.video if not v.disposition & av.stream.Disposition.attached_pic), None)
        if s is None:
            raise Unsuited("no video")
        c = s.codec_context
        self.codec, self.extra, self.subs = c.name, bytes(c.extradata or b""), subs
        self.text = {self.file.streams.subtitles[i].index: i for i in subs or ()}
        self.zero = (self.file.start_time or 0) / av.time_base  # where ffmpeg and players start counting; sound often begins a little early
        self.prefix = 0  # bytes that give the length of each part of an H.264 or HEVC packet
        if len(self.extra) > 22 and self.extra[0] == 1:
            self.prefix = {"hevc": (self.extra[21] & 3) + 1, "h264": (self.extra[4] & 3) + 1}.get(self.codec, 0)
        self.sequence = None
        if self.codec in ("libdav1d", "av1"):
            self.sequence = next((av1.parse_sequence(p) for k, p in av1.obus(self.extra[4:]) if k == 1), None)

    def packets(self):
        """(pts, seconds, data, is_key)"""
        s, started = self.stream, False
        for p in self._read([s, *(self.file.streams[i] for i in self.text)]):
            if not p.size or p.pts is None:
                continue
            t = float(p.pts * p.time_base) - self.zero
            if p.stream.index != s.index:
                self._line(p, t)
            elif started or p.is_keyframe:
                started = True
                yield p.pts, t, bytes(p), p.is_keyframe

    def _read(self, streams):
        n = 0
        try:
            for p in self.file.demux(streams):
                n += 1
                yield p
        except av.error.InvalidDataError:  # the end is missing or damaged: what came before is still good
            if n < 100:
                raise

    def close(self):
        self.file.close()
        self.raw.close()

    def _line(self, p, t):
        data, name = bytes(p), p.stream.codec_context.name
        if name == "mov_text":
            data = data[2:2 + int.from_bytes(data[:2], "big")]
        line = data.decode("utf-8", "replace")
        if name in ("ass", "ssa"):
            line = line.split(",", 8)[-1]  # ReadOrder,Layer,Style,Name,margins x3,Effect,Text
        if line.strip():
            self.subs[self.text[p.stream.index]].append((t, t + float((p.duration or 0) * p.time_base), line))

    def decoder(self, forgiving=False):
        c = av.CodecContext.create("libdav1d" if self.sequence else self.codec, "r")
        c.extradata, c.thread_count = self.extra or None, 1
        if self.sequence:
            c.options = {"filmgrain": "0"}  # noise that was taken out of the picture; adding it again costs half the time
        else:
            c.options = {"skip_loop_filter": "all", **({"flags": "+output_corrupt", "flags2": "+showall"} if forgiving else {})}
        return c

    def unused(self, data):
        """Whether an H.264 or HEVC picture says that no other picture depends on it."""
        i, n = 0, self.prefix
        while n and i + n < len(data):
            size, head = int.from_bytes(data[i:i + n], "big"), data[i + n]
            if self.codec == "hevc":
                kind = head >> 1 & 63
                if kind < 32:
                    return kind < 16 and kind % 2 == 0
            elif head & 31 in (1, 5):
                return not head >> 5 & 3
            i += n + size
        return False


def _small(frame):
    return frame.reformat(SIZE, SIZE, "yuv444p", interpolation="AREA").to_ndarray()


def _feed(c, packet):
    p = av.Packet(packet[2])
    p.pts = packet[0]
    try:
        return c.decode(p)
    except av.error.FFmpegError:
        return []


def _rest(c):
    try:
        return c.decode(None)
    except av.error.FFmpegError:
        return []


class _Pipe:
    """A queue bounded by weight that either end can close."""

    def __init__(self, limit, stop):
        self.items, self.limit, self.stop, self.weight, self.cond = deque(), limit, stop, 0, threading.Condition()

    def put(self, x, weight=1):
        with self.cond:
            while self.weight and self.weight + weight > self.limit:
                if self.stop.is_set():
                    raise InterruptedError
                self.cond.wait(0.5)
            self.items.append((x, weight))
            self.weight += weight
            self.cond.notify_all()

    def __iter__(self):
        """Until a None arrives. An exception that arrives is raised here."""
        while True:
            with self.cond:
                while not self.items:
                    if self.stop.is_set():
                        raise InterruptedError
                    self.cond.wait(0.5)
                x, weight = self.items.popleft()
                self.weight -= weight
                self.cond.notify_all()
            if x is None:
                return
            if isinstance(x, BaseException):
                raise x
            yield x


def _in_order(tasks, work, cores, stop):
    """Run work(item, context) for every item of `tasks` on several threads and yield what they put out, in the order of the tasks.
    `work` is a generator function; `tasks` is read on a thread of its own."""
    order, todo = _Pipe(cores + 2, stop), _Pipe(cores + 2, stop)

    def read():
        try:
            for item in tasks:
                out = _Pipe(48, stop)
                order.put(out)
                todo.put((item, out))
            end = None
        except InterruptedError:
            return
        except BaseException as e:
            end = e
        try:
            for _ in range(cores):
                todo.put(None, 0)
            order.put(end, 0)
            if end is not None:
                order.put(None, 0)
        except InterruptedError:
            pass

    def run():
        try:
            for item, out in todo:
                try:
                    for x in work(item):
                        out.put(x)
                    out.put(None, 0)
                except InterruptedError:
                    raise
                except BaseException as e:
                    out.put(e, 0)
        except InterruptedError:
            pass

    threads = [threading.Thread(target=f, daemon=True) for f in (read, *[run] * cores)]
    for t in threads:
        t.start()
    try:
        for out in order:
            yield from out
    finally:
        stop.set()
        for t in threads:
            t.join(10)


def everything(path, subs=None, cores=None):
    """Yield (seconds, planes) for each picture that others depend on. A group is decoded while it is still being read, so a file
    with a single keyframe works too, only no faster than one core."""
    source, stop, local = Source(path, subs), threading.Event(), threading.local()

    def groups():
        feed, n = None, 0
        for p in source.packets():
            if p[3] and n >= SMALL or feed is None:
                if feed:
                    feed.put(None, 0)
                feed, n = _Pipe(HOLD, stop), 0
                yield feed
            feed.put(p, len(p[2]))
            n += 1
        if feed:
            feed.put(None, 0)

    def useful(feed):
        if source.sequence:  # which pictures are never read again is known only once the group is complete
            when = {}

            def packets():
                for p in feed:
                    when[round(p[1] * 1000)] = p
                    yield round(p[1] * 1000), p[2], p[3]
            return (when.pop(ms) for ms, _ in av1.prune(packets(), source.sequence))
        return (p for p in feed if p[3] or not source.unused(p[2]))

    def work(feed):
        c = getattr(local, "c", None)
        if c is None:
            c = local.c = source.decoder()
        base = source.stream.time_base
        for p in useful(feed):
            for f in _feed(c, p):
                yield float(f.pts * base) - source.zero, _small(f)
        for f in _rest(c):
            yield float(f.pts * base) - source.zero, _small(f)
        c.flush_buffers()

    n = 0
    try:
        for t, a in _in_order(groups(), work, cores or CORES, stop):
            n += 1
            yield t, a.reshape(-1)
    finally:
        source.close()
    if not n:
        raise Unsuited("no pictures")


# ---- probable cuts only
NEAR, STAND_OUT, SHARE = 24, 1.35, 0.12  # looser values find a few more cuts and take three times as long: see docs/BENCHMARKS.md


def _probable(sizes):
    """Which packets of a group are larger than their neighbours and not tiny beside the keyframe."""
    z = np.array(sizes, float)
    key, z[0] = z[0], 0
    second = np.partition(np.lib.stride_tricks.sliding_window_view(np.pad(z, NEAR), 2 * NEAR + 1), -2, axis=1)[:, -2]
    return np.flatnonzero((z > STAND_OUT * second) & (z > SHARE * key))


def _needs(group, wanted, sequence):
    """The packets of an AV1 group that the wanted ones depend on, directly or not."""
    needs, slots, last = [], [None] * 8, max(wanted, default=0)
    for i in range(last + 1):
        d = set()
        for refresh, reads in av1.frames(group[i][2], sequence):
            d.update(slots[k] for k in reads if slots[k] is not None and slots[k] != i)
            for k in range(8):
                if refresh >> k & 1:
                    slots[k] = i
        needs.append(d)
    out, todo = set(), [0, *wanted]
    while todo:
        i = todo.pop()
        if i not in out:
            out.add(i)
            todo += needs[i]
    return sorted(out)


def _unfinished(a):
    """Grey areas are where a picture decoded by itself misses the ones it was built on."""
    return (np.abs(a.astype(np.int16) - 128).max(0) <= 2).mean() > 0.02


def likely(path, subs=None, cores=None):
    """Yield (seconds, planes) for keyframes and probable cuts, in order."""
    source, stop, local = Source(path, subs), threading.Event(), threading.local()

    def groups():
        g = []
        for p in source.packets():
            if p[3] and g:
                yield g
                g = []
            g.append(p)
        if g:
            yield g

    def work(g):
        if getattr(local, "c", None) is None:
            local.c, local.alone = source.decoder(), None if source.sequence else source.decoder(forgiving=True)
        c, out = local.c, {}
        wanted = [int(i) for i in _probable([len(p[2]) for p in g])] if len(g) > 2 else []
        if source.sequence:
            # Each AV1 picture may build on seven others, so late cuts cost nearly the whole group. Early ones are cheap.
            while wanted and len(chain := _needs(g, wanted, source.sequence)) > max(8, len(g) * 0.12):
                wanted.pop()
            chain, need = chain if wanted else [0], wanted
        else:
            need = []
            for i in wanted:  # a cut is often stored almost whole, and then decodes without the pictures before it
                f = _feed(local.alone, g[i]) or _rest(local.alone)
                a = _small(f[0]) if f else None
                local.alone.flush_buffers()
                if a is None or _unfinished(a):
                    need.append(i)
                else:
                    out[i] = a
            last = max(need, default=0)
            chain = [i for i in range(last + 1) if i in need or i == 0 or not source.unused(g[i][2])]
        at = {g[i][0]: i for i in (0, *need)}

        def take(frames):
            for f in frames:
                i = at.pop(f.pts, None)
                if i is not None:
                    out[i] = _small(f)
        for i in chain:
            take(_feed(c, g[i]))
        if at:
            take(_rest(c))
        c.flush_buffers()
        for i in sorted(out, key=lambda i: g[i][1]):
            yield g[i][1], out[i]

    n = 0
    try:
        for t, a in _in_order(groups(), work, cores or CORES, stop):
            n += 1
            yield t, a.reshape(-1)
    finally:
        source.close()
    if not n:
        raise Unsuited("no pictures")


# ---- a few larger pictures of each shot, for finding faces
def pictures(path, spans, wide=640, cores=None):
    """Yield (seconds, RGB picture up to `wide` pixels wide and high) for keyframes and for shots that begin between them.
    With several widths, a tuple of pictures."""
    if photos.is_photo(path):
        yield photos.SECONDS / 2, tuple(np.asarray(photos.upright(path, w)) for w in wide) if isinstance(wide, tuple) else np.asarray(photos.upright(path, wide))
        return

    def shrunk(f, w):
        k = w / max(f.width, f.height)
        return f.reformat(round(f.width * k / 2) * 2, round(f.height * k / 2) * 2, "rgb24", interpolation="AREA").to_ndarray()
    source, stop, local = Source(path), threading.Event(), threading.local()
    starts, last = spans[:, 0], [-9.0]

    def groups():
        g = []
        for p in source.packets():
            if p[3] and g:
                yield choose(g)
                g = []
            g.append(p)
        if g:
            yield choose(g)

    def choose(g):
        when = np.array([p[1] for p in g])
        want = {0} if when[0] - last[0] > 1 else set()  # some files hold nothing but keyframes
        if want:
            last[0] = when[0]
        for i in np.flatnonzero((starts > when[0] + .1) & (starts <= when.max())):
            want.add(int(np.abs(when - (starts[i] + min(1, .4 * (spans[i, 1] - starts[i])))).argmin()))
        return g, sorted(want)

    def work(job):
        g, want = job
        if not want:
            return
        c = local.c = getattr(local, "c", None) or source.decoder()
        at, out = {g[i][0]: g[i][1] for i in want}, []
        chain = _needs(g, want, source.sequence) if source.sequence else [i for i in range(want[-1] + 1) if i in want or not source.unused(g[i][2])]
        for i in [*chain, None]:
            for f in _rest(c) if i is None else _feed(c, g[i]):
                t = at.pop(f.pts, None)
                if t is not None:
                    out.append((t, tuple(shrunk(f, w) for w in wide) if isinstance(wide, tuple) else shrunk(f, wide)))
            if not at:
                break
        c.flush_buffers()
        yield from sorted(out, key=lambda x: x[0])

    try:
        yield from _in_order(groups(), work, cores or CORES, stop)
    finally:
        source.close()
