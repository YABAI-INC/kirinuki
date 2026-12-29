"""Search: what is shown, what is said, or both. Always scoped to one user's videos."""
import base64
import binascii
import json
import re
import threading
from collections import OrderedDict

import numpy as np

from . import models, people, quant
from .db import one, rows

_cache, _lock = OrderedDict(), threading.Lock()
progress = {}  # user -> what their running search is doing, for the page to show
KEEP = 6  # people whose index stays in memory
STOP = set("a an and are as at be by for from has he her his in is it its of on or she that the their they this to was "
           "were will with who what where when how i you we me my your do does did s t".split())


def _index(user_id):
    """Everything needed to search one person's pictures. Only videos indexed since the last search are read."""
    now = {r["id"]: r["visual_at"] for r in rows("SELECT id,visual_at FROM videos WHERE user_id=? AND visual_at IS NOT NULL ORDER BY id", user_id)}
    with _lock:
        old = _cache.get(user_id)
        if old and old["have"] == now:
            _cache.move_to_end(user_id)
            return old if now else None
        parts = {}
        for n, (vid, at) in enumerate(now.items()):
            progress[user_id] = dict(what="load", done=n, total=len(now))
            if old and old["have"].get(vid) == at:
                parts[vid] = old["parts"][vid]
            elif r := one("SELECT * FROM visual WHERE video_id=?", vid):
                t = np.frombuffer(r["times"], np.float32)
                parts[vid] = dict(matrix=quant.expand(np.frombuffer(r["codes"], np.uint8).reshape(len(t), -1)), times=t,
                                  shot=np.frombuffer(r["shot_id"], np.uint32).astype(np.int64),
                                  spans=np.frombuffer(r["shots"], np.float32).reshape(-1, 2))
        ix = dict(have=now, parts=parts)
        if parts:
            count = [len(p["spans"]) for p in parts.values()]
            first = np.cumsum([0, *count[:-1]])  # shots are numbered through all videos
            ix.update(shot_vid=np.repeat(list(parts), count), shot=np.concatenate([p["shot"] + n for p, n in zip(parts.values(), first)]),
                      where={v: (int(a), int(a + n)) for v, a, n in zip(parts, first, count)},
                      times=np.concatenate([p["times"] for p in parts.values()]), spans=np.concatenate([p["spans"] for p in parts.values()]))
        _cache[user_id] = ix
        _cache.move_to_end(user_id)
        while len(_cache) > KEEP:
            _cache.popitem(last=False)
        return ix if parts else None


def warm():
    """Read the index of whoever was here last, so that their first search does not have to wait for it."""
    r = one("SELECT id FROM users WHERE seen IS NOT NULL ORDER BY seen DESC LIMIT 1")
    if r:
        _index(r["id"])


def _shot_at(ix, video, t):
    """The number of the shot on screen at that moment, or None"""
    a, b = ix["where"].get(video, (0, 0))
    return a + max(0, int(np.searchsorted(ix["spans"][a:b, 0], t + .02, side="right")) - 1) if b > a else None


def _likeness(ix, wanted, user_id):
    """How well every picture fits. `wanted` is [(vector, weight)]. Pictures are far more alike among themselves than any is to words, so
    before several wishes are added up, each is measured by how much it tells pictures apart."""
    all, n = [], len(ix["parts"])
    for k, (q, w) in enumerate(wanted):
        part = []
        for i, p in enumerate(ix["parts"].values(), 1):
            part.append(quant.scores(q, p["matrix"]))
            progress[user_id] = dict(what="search", done=(k * n + i) // len(wanted), total=n)
        all.append((np.concatenate(part), w))
    if len(all) == 1:
        return all[0][0]
    return sum(w * (s - s.mean()) / max(1e-6, s.std()) for s, w in all)


def _visual(ix, sim, allowed, o, only=None):
    """Per-shot scores -> [(video_id, start, end, best_time, score)]. `only`: which shots may be found"""
    best = np.full(len(ix["spans"]), -9.0, np.float32)
    np.maximum.at(best, ix["shot"], sim)
    length = ix["spans"][:, 1] - ix["spans"][:, 0]
    ok = np.isin(ix["shot_vid"], allowed) & (length >= o["min_len"]) & (length <= o["max_len"])
    if only is not None:
        ok &= only
    best[~ok] = -9
    order = np.argsort(-best)[:o["pool"]]
    order = order[best[order] > -9]
    where = np.full(len(best), -1)
    hit = sim >= best[ix["shot"]] - 1e-6
    where[ix["shot"][hit]] = np.flatnonzero(hit)
    return [dict(video_id=int(ix["shot_vid"][i]), start=float(ix["spans"][i, 0]), end=float(ix["spans"][i, 1]),
                 time=float(ix["times"][where[i]]), visual=float(best[i]), shot=int(i)) for i in order]


def _dialogue(user_id, query, allowed, sources, mode, limit):
    words = re.findall(r"\w+", query.lower())
    if not words or not sources:
        return []
    marks = ",".join("?" * len(sources))
    ids = json.dumps([int(i) for i in allowed])
    scope = f"l.source IN({marks}) AND l.video_id IN(SELECT value FROM json_each(?)) AND v.user_id=?"
    sel = "SELECT l.*, {} AS rank FROM lines l JOIN videos v ON v.id=l.video_id "
    if re.search(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]", query):  # no word breaks to tokenise on
        like = "%" + re.sub(r"([%_\\])", r"\\\1", query.strip()) + "%"
        return rows(sel.format("0") + rf"WHERE l.text LIKE ? ESCAPE '\' AND {scope} LIMIT ?", like, *sources, ids, user_id, limit)
    terms = [w for w in words if w not in STOP] or words
    if mode == "phrase":
        match = '"' + " ".join(words) + '"'
    else:
        match = (" AND " if mode == "all" else " OR ").join(f'"{t}"' for t in dict.fromkeys(terms))
    found = rows(sel.format("bm25(lines_fts)") + f"JOIN lines_fts ON lines_fts.rowid=l.id WHERE lines_fts MATCH ? AND {scope} "
                 "ORDER BY rank LIMIT ?", match, *sources, ids, user_id, limit * 4)
    if mode == "smart" and len(set(terms)) > 1:  # a line sharing one common word is not a match
        need = (len(set(terms)) + 1) // 2
        stem = {t[:max(4, len(t) - 3)] for t in terms}
        found = [r for r in found if sum(any(w.startswith(s) for w in re.findall(r"\w+", r["text"].lower()))
                                         for s in stem) >= need]
    return found[:limit]


def _joined(out, h, o, count):
    """Adds a clip to the better ones it is close to, if there are any. It can close the gap between two of them, which then become one."""
    def near(a, b):
        start, end = min(a["start"], b["start"]), max(a["end"], b["end"])
        return a["video_id"] == b["video_id"] and max(a["start"], b["start"]) - min(a["end"], b["end"]) <= o["merge"] and end - start <= o["max_len"]

    mine = h
    while other := next((x for x in out if x is not mine and near(x, mine)), None):
        keep, drop = (other, h) if mine is h else sorted((mine, other), key=lambda x: -x["score"])
        keep.update(start=min(keep["start"], drop["start"]), end=max(keep["end"], drop["end"]), lines=keep["lines"] + drop["lines"])
        if drop is not h:
            out[:] = [x for x in out if x is not drop]
            count[h["video_id"]] -= 1
        mine = keep
    return mine is not h


def options(o):
    def num(k, d, lo, hi):
        return min(hi, max(lo, float(o.get(k) if o.get(k) is not None else d)))
    return dict(visual=bool(o.get("visual", True)), subtitles=bool(o.get("subtitles", True)),
                speech=bool(o.get("speech", True)), screen=bool(o.get("screen", True)), limit=int(num("limit", 24, 1, 200)), pool=400,
                min_len=num("min_len", 0, 0, 1e4), max_len=num("max_len", 1e4, 0, 1e4),
                w_visual=num("w_visual", 1, 0, 1), w_dialogue=num("w_dialogue", 1, 0, 1),
                per_video=int(num("per_video", 0, 0, 100)), merge=num("merge", 0, 0, 600),
                people=[int(i) for i in o.get("people") or []][:50], everyone=o.get("people_mode") != "any", w_picture=num("w_picture", .5, 0, 1),
                within=[(int(v), float(a), float(b)) for v, a, b in (o.get("within") or [])[:2000]],
                folders=[int(i) for i in o.get("folders") or []], tags=[str(t) for t in o.get("tags") or []][:50],
                avoid=str(o.get("avoid") or "")[:300], min_score=num("min_score", 0, 0, 1),
                mode=o.get("mode") if o.get("mode") in ("smart", "all", "phrase") else "smart",
                kind=o.get("kind") if o.get("kind") in ("video", "photo") else "",
                sort=o.get("sort") if o.get("sort") in ("score", "time") else "score",
                videos=[int(i) for i in o.get("videos") or []], collections=list(o.get("collections") or []))


def _picture(data):
    try:
        raw = base64.b64decode(str(data).split(",")[-1][:30_000_000], validate=True)
    except binascii.Error:
        raise ValueError("the picture is damaged")
    return raw


def _only(ix, user_id, o, face):
    """Which shots are left by the people that have to be in them and by the results to search within, and how each fits a face"""
    n, only, fit = len(ix["spans"]), None, {}
    if o["people"]:
        sets = []
        for found in people.shots(user_id, o["people"], o["everyone"]):
            m = np.zeros(n, bool)
            for r in found:
                if (i := _shot_at(ix, r["v"], r["t"])) is not None:
                    m[i] = True
                    fit[i] = max(fit.get(i, (0, 0)), (r["size"], r["t"]))
            sets.append(m)
        only = np.logical_and.reduce(sets)
    if face:
        m = np.zeros(n, bool)
        for v, t, s in people.like(user_id, *face):
            if (i := _shot_at(ix, v, t)) is not None:
                m[i] = True
                fit[i] = max(fit.get(i, (0, 0)), (s, t))
        only = m if only is None else only & m
    if o["within"]:
        m = np.zeros(n, bool)
        for v, a, b in o["within"]:
            x, y = ix["where"].get(v, (0, 0))
            m[x:y] |= (ix["spans"][x:y, 0] < b - .05) & (ix["spans"][x:y, 1] > a + .05)
        only = m if only is None else only & m
    return only, fit


def search(user_id, query, o, like=None, picture=None, face=None):
    """What is wanted can be words, a moment that shots should look like (`like`, a video and seconds), a picture, or several of these
    together. `face`: only shots with the person whose face has this number in the picture; the picture itself then does not count."""
    o = options(o)
    videos = {r["id"]: r for r in rows("SELECT id,name,collection,duration,folder_id,codec FROM videos WHERE user_id=?", user_id)}
    tagged = {r["video_id"] for r in rows("SELECT video_id FROM tags WHERE name IN(SELECT value FROM json_each(?))", json.dumps(o["tags"]))}
    allowed = [i for i, v in videos.items() if (not o["videos"] or i in o["videos"])
               and (not o["collections"] or v["collection"] in o["collections"]) and (not o["tags"] or i in tagged)
               and (not o["kind"] or (v["codec"] == "photo") == (o["kind"] == "photo")) and (not o["folders"] or (v["folder_id"] or 0) in o["folders"])]
    ix, vis, dia, only, wanted, itself = _index(user_id), [], [], None, [], None
    raw = _picture(picture) if picture else None
    if face is not None and raw:
        found = people.in_picture(raw)
        if not 0 <= int(face) < len(found):
            raise ValueError("there is no such face in the picture")
        face = found[int(face)][2], found[int(face)][0]
    else:
        face = None
    if ix:
        only, fit = _only(ix, user_id, o, face)
        words = query.strip() and o["visual"]
        share = o["w_picture"] if words else 1
        if like and like[0] in ix["parts"]:
            p = ix["parts"][like[0]]
            n = int(np.abs(p["times"] - like[1]).argmin())
            itself = int(p["shot"][n]) + ix["where"][like[0]][0]
            wanted.append(((p["matrix"][0][n] + np.float32(0.5)) / float(p["matrix"][1][n]), share))
        elif raw and not face:
            wanted.append((models.embed_picture(people.open_picture(raw, 768)), share))
        if words:
            q = models.embed_text(query)
            if o["avoid"].strip():
                q = q - 0.5 * models.embed_text(o["avoid"])
                q /= np.linalg.norm(q)
            wanted.append((q, 1 - share if wanted else 1))
        if wanted:
            vis = [h for h in _visual(ix, _likeness(ix, wanted, user_id), allowed, o, only) if h["shot"] != itself]
        elif fit and not query.strip():  # nothing but people: where they are seen best
            order = sorted((i for i in fit if only[i] and ix["shot_vid"][i] in allowed and o["min_len"] <= ix["spans"][i, 1] - ix["spans"][i, 0] <= o["max_len"]), key=lambda i: -fit[i][0])
            vis = [dict(video_id=int(ix["shot_vid"][i]), start=float(ix["spans"][i, 0]), end=float(ix["spans"][i, 1]), time=float(fit[i][1]), visual=float(fit[i][0]), shot=int(i)) for i in order[:o["pool"]]]
    if not like and not raw and query.strip():
        src = [s for s in ("subtitles", "speech", "screen") if o[s]]
        dia = _dialogue(user_id, query, allowed, src, o["mode"], o["pool"])

    hits = {}
    top = vis[0]["visual"] if vis else 1
    low = vis[-1]["visual"] if vis else 0
    for rank, h in enumerate(vis):
        h["match"] = (h["visual"] - low) / max(1e-6, top - low)
        if h["match"] < o["min_score"]:
            break
        h.update(score=o["w_visual"] / (10 + rank), lines=[])
        hits[h["video_id"], h["shot"]] = h
    if dia and ix:
        starts = {}
    for rank, l in enumerate(dia):
        shown = l["source"] == "screen"  # may stand there for many shots; the first of them is the one to show
        mid, key, span = min(l["start"] + .2, l["end"]) if shown else (l["start"] + l["end"]) / 2, None, None
        if ix:
            if l["video_id"] not in starts:
                at = np.flatnonzero(ix["shot_vid"] == l["video_id"])
                starts[l["video_id"]] = at
            at = starts[l["video_id"]]
            if len(at):
                k = at[max(0, np.searchsorted(ix["spans"][at, 0], mid, side="right") - 1)]
                key, span = (l["video_id"], int(k)), ix["spans"][k]
        key = key or (l["video_id"], f"line{l['id']}")
        h = hits.get(key)
        if h is None:
            a, b = (l["start"], l["end"]) if span is None else map(float, span) if shown else (min(float(span[0]), l["start"]), max(float(span[1]), l["end"]))
            if not o["min_len"] <= b - a <= o["max_len"]:
                continue
            if only is not None and (span is None or not only[key[1]]):
                continue
            h = hits[key] = dict(video_id=l["video_id"], start=a, end=b, time=mid, visual=None, match=None, score=0, lines=[],
                                 shot=key[1])
        if not h["lines"]:
            h["score"] += o["w_dialogue"] / (10 + rank)
        if not shown:
            h["start"], h["end"] = min(h["start"], l["start"]), max(h["end"], l["end"])
        h["lines"].append(dict(text=l["text"], source=l["source"], start=l["start"], lang=l["lang"]))

    out, count = [], {}
    for h in sorted(hits.values(), key=lambda h: -h["score"]):
        if o["merge"] and _joined(out, h, o, count):
            continue
        if len(out) >= o["limit"]:
            break
        if o["per_video"] and count.get(h["video_id"], 0) >= o["per_video"]:
            continue
        count[h["video_id"]] = count.get(h["video_id"], 0) + 1
        v = videos[h["video_id"]]
        h.update(photo=v["codec"] == "photo", name=v["name"], collection=v["collection"], duration=v["duration"])
        h.pop("shot")
        out.append(h)
    people.among(out)
    if o["sort"] == "time":
        out.sort(key=lambda h: (h["collection"], h["name"], h["start"]))
    return out


def context(video_id, start, end, pad=0.0):
    return rows("SELECT start,end,text,source,lang FROM lines WHERE video_id=? AND end>=? AND start<=? ORDER BY start",
                video_id, start - pad, end + pad)


def stats(user_id):
    r = one("SELECT count(*) n, coalesce(sum(duration),0) secs, coalesce(sum(size),0) bytes FROM videos WHERE user_id=?", user_id)
    x = one("SELECT count(*) n, coalesce(sum(length(codes)+length(shots)+length(times)+length(shot_id)),0) b, "
            "coalesce(sum(length(shots)/8),0) s FROM visual x JOIN videos v ON v.id=x.video_id WHERE v.user_id=?", user_id)
    d = one("SELECT count(*) n FROM lines l JOIN videos v ON v.id=l.video_id WHERE v.user_id=?", user_id)
    return dict(videos=r["n"], seconds=r["secs"], bytes=r["bytes"], indexed=x["n"], index_bytes=x["b"], shots=x["s"], lines=d["n"])
