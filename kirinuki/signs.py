"""Reading what is written in the picture: signs, titles, letters, captions that are part of the video.

PP-OCRv6 by PaddlePaddle: one small network finds lines of text, another reads them, in 50 languages. Both run on the processor."""
import difflib
import functools
import threading

import numpy as np

from . import gops, models, weights

WIDE = 960          # pictures are given this wide or high: enough for subtitles and signs, not for small print
FOUND, SURE, LARGER = .2, .45, 1.4  # as published: what counts as text, how sure a whole line has to be, and how much larger than what was found it is
READ = .75          # how sure the reader has to be
MEAN, STD = np.float32([.485, .456, .406]), np.float32([.229, .224, .225])
_lock = threading.Lock()


@functools.lru_cache(2)
def _net(n):
    weights.get("text")
    how = {"PERFORMANCE_HINT": "LATENCY" if n == 0 else "THROUGHPUT", "INFERENCE_NUM_THREADS": models._threads()}
    return models._core().compile_model(str(weights.find(weights.PARTS["text"][n])), "CPU", how)


@functools.lru_cache(1)
def _letters():
    return ["", *weights.find(weights.PARTS["text"][2]).read_text("utf-8").split("\n"), " "]


def _patches(m):
    """Boxes [x0, y0, x1, y1) around the connected parts of a mask, row by row"""
    parent, runs, before = [], [], []

    def top(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    edge = np.diff(np.pad(m, ((0, 0), (1, 1))).astype(np.int8), axis=1)
    for y in np.flatnonzero(m.any(1)):
        here = []
        for a, b in zip(np.flatnonzero(edge[y] == 1).tolist(), np.flatnonzero(edge[y] == -1).tolist()):
            n = None
            for c, d, k in before if runs and runs[-1][1] >= y - 1 else ():
                if c <= b and a <= d:  # touching, corners included
                    k = top(k)
                    if n is None:
                        n = k
                    else:
                        parent[max(n, k)] = n = min(n, k)
            if n is None:
                n = len(parent)
                parent.append(n)
            here.append((a, b, n))
        for a, b, n in here:
            runs.append((n, int(y), a, b))
        before = here
    out = {}
    for n, y, a, b in runs:
        o = out.setdefault(top(n), [a, y, b, y + 1])
        o[:] = min(o[0], a), min(o[1], y), max(o[2], b), y + 1
    return list(out.values())


def find(x):
    """Boxes of lines of text in an RGB picture, in pixels"""
    h, w = x.shape[:2]
    room = np.zeros((-(-h // 32) * 32, -(-w // 32) * 32, 3), np.uint8)
    room[:h, :w] = x
    p = _net(0)((((room[:, :, ::-1].astype(np.float32) / 255 - MEAN) / STD).transpose(2, 0, 1))[None])[0][0, 0]
    out = []
    for a, b, c, d in _patches(p > FOUND):
        if min(c - a, d - b) < 4:
            continue
        s = p[b:d, a:c]
        if s[s > FOUND].mean() < SURE:
            continue
        r = (c - a) * (d - b) * LARGER / (2 * (c - a + d - b))
        out.append((max(0, int(a - r)), max(0, int(b - r)), min(w, int(c + r + .5)), min(h, int(d + r + .5))))
    return out


def read(cuts):
    """[(text, how sure)] for pictures of single lines"""
    from PIL import Image
    ready = []
    for c in cuts:
        if c.shape[0] > c.shape[1] * 1.5:  # written downwards
            c = np.rot90(c)
        k = 48 / c.shape[0]
        ready.append(np.asarray(Image.fromarray(np.ascontiguousarray(c)).resize((min(1600, max(48, round(c.shape[1] * k))), 48), Image.BILINEAR), np.float32)[:, :, ::-1] / 127.5 - 1)
    order, out, know = sorted(range(len(ready)), key=lambda i: ready[i].shape[1]), [("", 0.)] * len(ready), _letters()
    for at in range(0, len(order), 8):  # lines of about the same length together
        some = order[at:at + 8]
        wide = -(-max(ready[i].shape[1] for i in some) // 32) * 32
        x = np.zeros((len(some), 3, 48, wide), np.float32)
        for n, i in enumerate(some):
            x[n, :, :, :ready[i].shape[1]] = ready[i].transpose(2, 0, 1)
        p = _net(1)(x)[0]
        best, sure = p.argmax(2), p.max(2)
        for n, i in enumerate(some):
            keep = (best[n] != 0) & (np.r_[-1, best[n][:-1]] != best[n])
            if keep.any():
                out[i] = "".join(know[c] for c in best[n][keep]).strip(), float(sure[n][keep].mean())
    return out


def _wide(c):
    return "\u3040" <= c <= "\u30ff" or "\u3400" <= c <= "\u9fff" or "\uac00" <= c <= "\ud7af"


def _worth(t):
    """Not a stray mark: two characters of a script without letters, or a word of three"""
    return sum(map(_wide, t)) >= 2 or sum(c.isalnum() for c in t) >= 3


def look(x):
    """What is written in an RGB picture: [(text, box)], where lines that belong together are one text"""
    with _lock:
        boxes = find(x)
        said = read([x[b:d, a:c] for a, b, c, d in boxes])
    lines = sorted(((t, *b) for (t, s), b in zip(said, boxes) if s >= READ and t), key=lambda v: (v[2] + v[4]) / 2)
    rows = []
    for t, a, b, c, d in lines:
        for r in rows:  # on the same height, and no further apart than a wide space
            tall = min(d - b, r[4] - r[2])
            if min(d, r[4]) - max(b, r[2]) > .6 * max(d - b, r[4] - r[2]) and max(a, r[1]) - min(c, r[3]) < 1.5 * tall:
                r[0].append((a, t))
                r[1:] = min(a, r[1]), min(b, r[2]), max(c, r[3]), max(d, r[4])
                break
        else:
            rows.append([[(a, t)], a, b, c, d])
    blocks = []
    for r in sorted(rows, key=lambda r: r[2]):
        t = " ".join(x for _, x in sorted(r[0]))
        for k in blocks:  # right below, of about the same size
            tall = r[4] - r[2]
            if -.5 * tall < r[2] - k[4] < .7 * tall and .6 < tall / k[5] < 1.6 and min(r[3], k[3]) - max(r[1], k[1]) > .3 * min(r[3] - r[1], k[3] - k[1]):
                k[0] += ("" if _wide(k[0][-1]) and _wide(t[0]) else " ") + t
                k[1:] = min(r[1], k[1]), k[2], max(r[3], k[3]), r[4], tall
                break
        else:
            blocks.append([t, *r[1:], r[4] - r[2]])
    return [(k[0], tuple(k[1:5])) for k in blocks if _worth(k[0])]


def _same(a, b):
    a, b = ("".join(c for c in t.lower() if c.isalnum()) for t in (a, b))
    return a == b or min(len(a), len(b)) >= 4 and difflib.SequenceMatcher(None, a, b, False).ratio() > .8


def looker(info, spans):
    """(what to call with each picture of a video, what to call at the end). The end gives everything readable: [(start, end, text, "")].
    `spans`: when its shots start and end."""
    out, open_, last = [], [], None
    long = max(1, info["duration"])

    def until(t, gone):
        for o in gone:
            out.append((o["from"], max(t, o["from"] + .5), o["text"], ""))
            open_.remove(o)

    def take(t, x):
        nonlocal last
        small = x[::8, ::8].astype(np.int16)
        shot = max(0, int(np.searchsorted(spans[:, 0], t + .02, side="right")) - 1)
        if last and last[0].shape == small.shape and (np.abs(small - last[0]).max(2) > 24).mean() < .002:
            last = last[0], t, shot  # nothing has moved, not even a line of text
            return
        # A cut or halfway to the last look: about when what is written has changed
        edge = float(spans[shot, 0]) if last is None or shot != last[2] else (last[1] + t) / 2
        seen, stay = look(x), []
        for text, box in seen:
            o = next((o for o in open_ if o not in stay and _same(o["text"], text)), None)
            if not o:
                o = dict(text=text)
                o["from"] = edge
                open_.append(o)
            elif len(text) > len(o["text"]):
                o["text"] = text
            stay.append(o)
        until(edge, [o for o in open_ if o not in stay])
        last = small, t, shot

    def end():
        until(long, list(open_))
        return sorted(out)
    return take, end


def lines(path, info, spans):
    take, end = looker(info, spans)
    for t, x in gops.pictures(path, spans, WIDE):
        take(t, x)
    return end()
