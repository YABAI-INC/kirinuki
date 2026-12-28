"""Who appears where. Faces are found by a job for each video (faces.py) and sorted into people here; a person then narrows a search.

Everything stays in this database. Faces are personal data, so nothing is looked for unless somebody turns it on, and it can all be
deleted at once."""
import io
import json
import threading
import time

import numpy as np
from fastapi import APIRouter, Body, Depends, HTTPException, Response

from . import auth, clips, faces, gops, jobs, library, models
from .db import db, one, rows, run, tx

api = APIRouter(prefix="/api")
User, Helper = Depends(auth.current), Depends(auth.helper)
_sorting = threading.Lock()


# ---- the job
def look(path, info, spans, kind, progress=lambda f: None, cancelled=lambda: False):
    """Faces of one video, each person once per shot: [(seconds, kind, box, how sure, unit vector, small picture)]"""
    from PIL import Image
    found, held, at = [], [], -1

    def settle():
        for k in ("real", "drawn"):
            some = [f for f in held if f[1] == k]
            for g in faces.group([f[4] for f in some], np.ones(len(some)), faces.SAME[k]) if some else ():
                f = max((some[i] for i in g), key=lambda f: f[3] * (f[2][3] - f[2][1]) ** .5)
                out = io.BytesIO()
                _cut(Image.fromarray(f[5]), f[2], 160).save(out, "WEBP", quality=72)
                found.append((*f[:5], out.getvalue()))
        held.clear()
    for t, x in gops.pictures(path, spans):
        if cancelled():
            raise InterruptedError
        shot = int(np.searchsorted(spans[:, 0], t + .02, side="right")) - 1
        if shot != at:
            settle()
            at = shot
        for k in ("real", "drawn") if kind == "both" else (kind,):
            held += [(t, k, *f, x) for f in faces.find(x, k)]
        progress(min(1, t / max(1, info["duration"])))
    settle()
    return found


def _cut(im, box, size):
    """A square around a face, with some room on every side"""
    w, h = im.size
    side = max((box[2] - box[0]) * w, (box[3] - box[1]) * h) * .8
    side = max(8, min(side, w / 2, h / 2))
    x, y = min(max((box[0] + box[2]) / 2 * w, side), w - side), min(max((box[1] + box[3]) / 2 * h, side), h - side)
    return im.convert("RGB").crop((round(x - side), round(y - side), round(x + side), round(y + side))).resize((size, size), 3)


def drawn(codes):
    """Whether a video is drawn, going by its index: which of two descriptions most of its pictures are closer to."""
    from . import quant
    a, b = (sum(models.embed_text(t) for t in some) for some in (("a cartoon drawing", "animation"), ("a photograph of real life", "a film still of real people")))
    x = quant.unpack(codes[::max(1, len(codes) // 400)])
    return bool(np.mean(x @ (a - b) > models.DRAWN) > .5)


# ---- sorting faces into people
def save(video_id, found):
    """`found` as look() returns it, or the same from another machine"""
    v = one("SELECT user_id FROM videos WHERE id=?", video_id)
    if not v:
        return
    with _sorting, tx():
        for r in rows("SELECT person_id p, code FROM faces WHERE video_id=? AND person_id IS NOT NULL", video_id):
            _add(r["p"], -faces.unpack([r["code"]])[0], -1)
        run("DELETE FROM faces WHERE video_id=?", video_id)
        for k in ("real", "drawn"):
            some = [f for f in found if f[1] == k]
            if some:
                _place(v["user_id"], video_id, k, some)
        run("UPDATE videos SET faces_at=? WHERE id=?", time.time(), video_id)
        run("DELETE FROM people WHERE user_id=? AND name='' AND count<=0", v["user_id"])


def _add(person, total, n):
    r = one("SELECT total FROM people WHERE id=?", person)
    if r:
        run("UPDATE people SET total=?, count=count+? WHERE id=?", (np.frombuffer(r["total"], np.float32) + total).astype(np.float32).tobytes(), n, person)


def _everybody(user_id, kind):
    r = rows("SELECT id,name,total,count FROM people WHERE user_id=? AND kind=? AND count>0 ORDER BY id", user_id, kind)
    return r, np.stack([np.frombuffer(x["total"], np.float32) / x["count"] for x in r]) if r else None


def _place(user_id, video_id, kind, some):
    x = faces.unpack([faces.pack(f[4]) for f in some])
    have, mean = _everybody(user_id, kind)
    for g in sorted(faces.group(x, np.ones(len(x)), faces.SAME[kind]), key=len, reverse=True):
        total, person = x[g].sum(0), None
        if have:
            like = mean @ (total / len(g))
            if like.max() >= faces.JOIN[kind]:
                person = have[int(like.argmax())]["id"]
        if person is None:
            person = run("INSERT INTO people(user_id,kind,total,count) VALUES(?,?,?,0)", user_id, kind, np.zeros_like(total).tobytes()).lastrowid
        _add(person, total, len(g))
        db().executemany("INSERT INTO faces(video_id,person_id,time,kind,x,y,w,h,sure,code,picture) VALUES(?,?,?,?,?,?,?,?,?,?,?)", [
            (video_id, person, float(some[i][0]), kind, *(float(v) for v in (*some[i][2][:2], some[i][2][2] - some[i][2][0], some[i][2][3] - some[i][2][1])),
             float(some[i][3]), faces.pack(some[i][4]), some[i][5] if len(some[i]) > 5 else None) for i in g])


def _join(into, ids):
    for i in ids:
        r = one("SELECT total,count FROM people WHERE id=?", i)
        _add(into, np.frombuffer(r["total"], np.float32), r["count"])
        run("UPDATE faces SET person_id=? WHERE person_id=?", into, i)
        run("DELETE FROM people WHERE id=?", i)


def again(user_id):
    """Compare everybody with everybody. People who were split between videos come together; two that have names never do."""
    joined = 0
    with _sorting, tx():
        for kind in ("real", "drawn"):
            have, mean = _everybody(user_id, kind)
            for g in faces.group(mean, [r["count"] for r in have], faces.JOIN[kind]) if have else ():
                named = [have[i] for i in g if have[i]["name"]]
                if len(g) > 1 and len(named) < 2:
                    into = (named or [max((have[i] for i in g), key=lambda r: r["count"])])[0]["id"]
                    _join(into, [have[i]["id"] for i in g if have[i]["id"] != into])
                    joined += len(g) - 1
    return joined


# ---- for search
def shots(user_id, people, every=True):
    """[(video, seconds, how large the face is)] of moments with these people, and per person if all of them have to be there"""
    ids = json.dumps(people)
    return [rows("SELECT f.video_id v, f.time t, f.h size, f.person_id p FROM faces f JOIN people p ON p.id=f.person_id WHERE p.user_id=? AND p.id IN(SELECT value FROM json_each(?))",
                 user_id, json.dumps([p]) if every else ids) for p in (people if every else [0])]


def like(user_id, vector, kind, most=600):
    """Moments with a face like this one, the most alike first: [(video, seconds, likeness)]"""
    r = rows("SELECT f.video_id v,f.time t,f.code FROM faces f JOIN videos v ON v.id=f.video_id WHERE v.user_id=? AND f.kind=?", user_id, kind)
    if not r:
        return []
    s = faces.unpack([x["code"] for x in r]) @ vector
    return [(r[i]["v"], r[i]["t"], float(s[i])) for i in np.argsort(-s)[:most] if s[i] >= faces.LOOK[kind]]


def among(hits):
    """Adds to each search result who is in it, people with names first."""
    if not hits:
        return
    by = {}
    for r in rows("SELECT f.video_id v,f.time t,f.id face,p.id,p.name FROM faces f JOIN people p ON p.id=f.person_id WHERE f.video_id IN(SELECT value FROM json_each(?)) "
                  "AND p.hidden=0 AND (p.name<>'' OR p.count>=3) ORDER BY p.name='', p.count DESC", json.dumps(list({h["video_id"] for h in hits}))):
        by.setdefault(r["v"], []).append(r)
    for h in hits:
        seen = {}
        for r in by.get(h["video_id"], ()):
            if h["start"] - .05 <= r["t"] < h["end"]:
                seen.setdefault(r["id"], dict(id=r["id"], name=r["name"], face=r["face"]))
        h["people"] = list(seen.values())[:6]


# ---- the People page
LIST = ("SELECT p.id,p.name,p.kind,p.hidden,p.count faces,(SELECT count(DISTINCT video_id) FROM faces WHERE person_id=p.id) videos,"
        "(SELECT id FROM faces WHERE person_id=p.id ORDER BY sure*sqrt(min(h,.6)) DESC LIMIT 1) face FROM people p ")


@api.get("/people")
def everybody(all: bool = False, u=Helper):
    """Without `all`, those with a name and those seen a few times. A stranger in the background is nobody to look for."""
    n = one("SELECT count(*) n, sum(faces_at IS NOT NULL) done FROM videos WHERE user_id=?", u["id"])
    return dict(videos=n["n"], looked=n["done"] or 0, people=rows(
        LIST + "WHERE p.user_id=? AND p.count>0 AND (? OR p.hidden=0 AND (p.name<>'' OR p.count>=3)) ORDER BY p.name='', p.name COLLATE NOCASE, p.count DESC LIMIT 1000", u["id"], all))


def _mine(pid, u):
    r = one("SELECT * FROM people WHERE id=? AND user_id=?", pid, u["id"])
    if not r:
        raise HTTPException(404, "No such person")
    return r


@api.get("/people/{pid}")
def person(pid: int, u=Helper):
    _mine(pid, u)
    return dict(one(LIST + "WHERE p.id=?", pid), seen=rows("SELECT f.id,f.video_id,f.time,v.name FROM faces f JOIN videos v ON v.id=f.video_id WHERE person_id=? ORDER BY v.collection,v.name,f.time LIMIT 2000", pid))


@api.patch("/people/{pid}")
def edit(pid: int, name: str | None = Body(None, max_length=80), hidden: bool | None = Body(None), u=User):
    """Giving somebody a name another person already has joins the two."""
    _mine(pid, u)
    if name is not None:
        name = " ".join(name.split())
        same = name and one("SELECT id FROM people WHERE user_id=? AND name=? COLLATE NOCASE AND kind=? AND id<>?", u["id"], name, _mine(pid, u)["kind"], pid)
        with _sorting, tx():
            run("UPDATE people SET name=? WHERE id=?", name, pid)
            if same:
                _join(pid, [same["id"]])
    if hidden is not None:
        run("UPDATE people SET hidden=? WHERE id=?", hidden, pid)


@api.post("/people/join")
def join(into: int = Body(), ids: list[int] = Body(), u=User):
    for i in (into, *ids):
        _mine(i, u)
    kinds = {_mine(i, u)["kind"] for i in (into, *ids)}
    if len(kinds) > 1:
        raise HTTPException(400, "A drawn and a real face cannot be the same person. Give both the same name instead.")
    with _sorting, tx():
        _join(into, [i for i in dict.fromkeys(ids) if i != into])


@api.post("/people/faces")
def move(ids: list[int] = Body(max_length=2000), to: int | None = Body(None), u=User):
    """Faces that were sorted wrongly go to somebody else, or without `to` to a new person."""
    some = rows("SELECT f.* FROM faces f JOIN videos v ON v.id=f.video_id WHERE v.user_id=? AND f.id IN(SELECT value FROM json_each(?))", u["id"], json.dumps(ids))
    if not some:
        raise HTTPException(404, "No such faces")
    x = faces.unpack([f["code"] for f in some])
    if to is not None and _mine(to, u)["kind"] != some[0]["kind"] or len({f["kind"] for f in some}) > 1:
        raise HTTPException(400, "A drawn and a real face cannot be the same person")
    with _sorting, tx():
        to = to or run("INSERT INTO people(user_id,kind,total,count) VALUES(?,?,?,0)", u["id"], some[0]["kind"], np.zeros(x.shape[1], np.float32).tobytes()).lastrowid
        for f, v in zip(some, x):
            _add(f["person_id"], -v, -1)
            _add(to, v, 1)
            run("UPDATE faces SET person_id=? WHERE id=?", to, f["id"])
        run("DELETE FROM people WHERE user_id=? AND count<=0", u["id"])
    return dict(id=to)


@api.post("/people/sort")
def sort(u=User):
    return dict(joined=again(u["id"]))


@api.post("/people/find")
def find(kind: str = Body("auto"), videos: list[int] = Body([]), new: bool = Body(True), u=User):
    """Look for people in these videos, or in all of them. `new`: only where nobody has looked yet."""
    if kind not in library.PEOPLE:
        raise HTTPException(400, "Unknown kind")
    n = 0
    for v in rows("SELECT id FROM videos WHERE user_id=? AND visual_at IS NOT NULL AND (? OR faces_at IS NULL) AND (? OR id IN(SELECT value FROM json_each(?)))",
                  u["id"], not new, not videos, json.dumps(videos)):
        library.enqueue(v["id"], {**library.options(), "people": kind}, ("people",))
        n += 1
    jobs.wake()
    return dict(videos=n)


@api.delete("/people")
def forget(u=User):
    """All faces and people, with their names."""
    with _sorting, tx():
        run("DELETE FROM jobs WHERE kind='people' AND status<>'running' AND video_id IN(SELECT id FROM videos WHERE user_id=?)", u["id"])
        run("DELETE FROM faces WHERE video_id IN(SELECT id FROM videos WHERE user_id=?)", u["id"])
        run("DELETE FROM people WHERE user_id=?", u["id"])
        run("UPDATE videos SET faces_at=NULL WHERE user_id=?", u["id"])


@api.get("/faces/{fid}")
def picture(fid: int, u=Helper):
    from PIL import Image
    f = one("SELECT f.*,v.path,v.mtime,v.duration,v.width,v.height FROM faces f JOIN videos v ON v.id=f.video_id WHERE f.id=? AND v.user_id=?", fid, u["id"])
    if not f:
        raise HTTPException(404)
    f, data = dict(f), f["picture"]
    if not data:  # from a machine that sent none
        def cut(out):
            with Image.open(clips.thumb(f, f["time"], 1280)) as im:
                _cut(im, (f["x"], f["y"], f["x"] + f["w"], f["y"] + f["h"]), 160).save(out, "WEBP", quality=72)
        try:
            data = clips.made(("face", fid, f["path"], f["mtime"]), ".webp", cut).read_bytes()
        except RuntimeError as e:
            raise HTTPException(500, str(e))
    return Response(data, media_type="image/webp", headers={"Cache-Control": "private, max-age=86400"})


def in_picture(data):
    """Faces in a picture somebody gives: [(kind, box, vector)], the largest first"""
    x = open_picture(data, faces.WIDE)
    out = [(k, f[0], f[2]) for k in ("real", "drawn") for f in faces.find(x, k)]
    return sorted(out, key=lambda f: -(f[1][3] - f[1][1]))


def open_picture(data, wide):
    from PIL import Image, ImageOps
    try:
        im = Image.open(io.BytesIO(data))
        if im.width * im.height > 60e6:
            raise ValueError
        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((wide, wide), Image.LANCZOS)
        return np.asarray(im)
    except Exception:
        raise HTTPException(400, "That picture could not be read")
