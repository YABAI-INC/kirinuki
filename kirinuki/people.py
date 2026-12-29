"""Who appears where. Faces are found by a job for each video (faces.py) and sorted into people here; a person then narrows a search.

Everything stays in this database. Faces are personal data, so nothing is looked for unless somebody turns it on, and it can all be
deleted at once."""
import io
import itertools
import json
import secrets
import threading
import time
from collections import Counter

import numpy as np
from fastapi import APIRouter, Body, Depends, HTTPException, Response

from . import auth, clips, faces, gops, jobs, library, models
from .db import db, one, rows, run, tx

api = APIRouter(prefix="/api")
User, Helper = Depends(auth.current), Depends(auth.helper)
_sorting = threading.Lock()


# ---- the job
def look(path, info, spans, kind, progress=lambda f: None, cancelled=lambda: False):
    """Faces of one video, each person once per shot: [(seconds, kind, box, how sure, unit vector, small picture)]. `kind`: real, drawn, or a list with one for each shot"""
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
        k = kind if isinstance(kind, str) else kind[max(0, shot)]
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


def kinds(codes, shot, n):
    """"real" or "drawn" for each of n shots, going by the index: which of two descriptions the pictures are closer to. A shot differs from
    the rest of its video only if it is clear about it. Looking for both kinds in every shot would find most people twice."""
    from . import quant
    a, b = (sum(models.embed_text(t) for t in some) for some in (("a cartoon drawing", "animation"), ("a photograph of real life", "a film still of real people")))
    s = quant.unpack(codes) @ (a - b) - models.DRAWN
    most = bool(np.mean(s > 0) > .5)
    per = np.bincount(shot, s, n) / np.maximum(1, np.bincount(shot, minlength=n))
    clear = min(2 * per.std(), models.CLEAR.get(models.engine(), 9))
    return ["drawn" if (p > -clear if most else p > clear) else "real" for p in per]


# ---- sorting faces into people
def save(video_id, found, sort=True):
    """`found` as look() returns it, or the same from another machine. `sort`: compare everybody when this was the last video to look at."""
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
        run("UPDATE videos SET faces_at=?, faces_twice=0 WHERE id=?", time.time(), video_id)
        run("DELETE FROM people WHERE user_id=? AND name='' AND count<=0", v["user_id"])
    if sort and not one("SELECT 1 FROM jobs j JOIN videos v ON v.id=j.video_id WHERE v.user_id=? AND j.kind='people' AND j.status IN('queued','running') AND j.video_id<>?", v["user_id"], video_id):
        again(v["user_id"])  # that was the last one, and somebody split between videos can come together now


def _add(person, total, n):
    r = one("SELECT total FROM people WHERE id=?", person)
    if r:
        run("UPDATE people SET total=?, count=count+? WHERE id=?", (np.frombuffer(r["total"], np.float32) + total).astype(np.float32).tobytes(), n, person)


def _everybody(user_id, kind):
    """Everybody of that kind, and the middle of their faces. For real people only of the clear ones, which `count` then counts too, so
    that unclear faces given to somebody never decide who else is joined with them."""
    r = rows("SELECT id,name,total,count FROM people WHERE user_id=? AND kind=? AND count>0 ORDER BY id", user_id, kind)
    if not r:
        return r, None
    total = np.stack([np.frombuffer(x["total"], np.float32) for x in r])
    if kind == "real":
        at = {x["id"]: i for i, x in enumerate(r)}
        dim = rows("SELECT f.person_id p,f.code FROM faces f JOIN people p ON p.id=f.person_id WHERE p.user_id=? AND f.kind='real' AND f.sure<?", user_id, faces.CLEAR)
        dim = [f for f in dim if f["p"] in at]
        if dim:
            who, n = np.array([at[f["p"]] for f in dim]), np.array([x["count"] for x in r])
            less, clear = total.copy(), n - np.bincount(who, minlength=len(r))
            np.subtract.at(less, who, faces.unpack([f["code"] for f in dim]))
            for i in np.flatnonzero(clear > 0):  # somebody the user put together from unclear faces only keeps them
                total[i], r[i]["count"] = less[i], int(clear[i])
    return r, total / np.array([[x["count"]] for x in r], np.float32)


def _place(user_id, video_id, kind, some):
    db().executemany("INSERT INTO faces(video_id,time,kind,x,y,w,h,sure,code,picture) VALUES(?,?,?,?,?,?,?,?,?,?)", [
        (video_id, float(f[0]), kind, *(float(v) for v in (*f[2][:2], f[2][2] - f[2][0], f[2][3] - f[2][1])), float(f[3]), faces.pack(f[4]), f[5] if len(f) > 5 else None) for f in some])
    _sort(user_id, video_id, kind)
    if kind == "real":
        _attach(user_id, video_id)


def _sort(user_id, video_id, kind):
    """Give the clear faces of a video that belong to nobody to people, known or new"""
    some = rows("SELECT id,code FROM faces WHERE video_id=? AND kind=? AND person_id IS NULL AND (kind<>'real' OR sure>=?) ORDER BY id", video_id, kind, faces.CLEAR)
    if not some:
        return
    x = faces.unpack([f["code"] for f in some])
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
        run("UPDATE faces SET person_id=? WHERE id IN(SELECT value FROM json_each(?))", person, json.dumps([some[i]["id"] for i in g]))


def _attach(user_id, video_id=None):
    """Real faces that were not clear go to the person seen clearly whom they resemble most, if they do so enough. See faces.CLEAR."""
    loose = rows("SELECT f.id,f.video_id v,f.time t,f.code FROM faces f JOIN videos v ON v.id=f.video_id WHERE v.user_id=? AND f.kind='real' AND f.person_id IS NULL AND (? IS NULL OR f.video_id=?)", user_id, video_id, video_id)
    have, mean = _everybody(user_id, "real")
    often = [i for i, r in enumerate(have) if r["count"] >= 3]
    if not loose or not often:
        return
    mean = mean[often] / np.maximum(1e-9, np.linalg.norm(mean[often], axis=1, keepdims=True))
    there, found, new = {}, [], {}
    for r in rows("SELECT video_id v,time t,person_id p FROM faces WHERE kind='real' AND person_id IS NOT NULL AND video_id IN(SELECT value FROM json_each(?))", json.dumps(list({f["v"] for f in loose}))):
        there.setdefault((r["v"], r["t"]), set()).add(r["p"])
    for n in range(0, len(loose), 4000):
        x = faces.unpack([f["code"] for f in loose[n:n + 4000]])
        s = x @ mean.T
        found += [(float(s[i, j]), n + i, x[i], have[often[j]]["id"]) for i, j in enumerate(s.argmax(1)) if s[i, j] >= faces.NEAR]
    for _, i, x, person in sorted(found, key=lambda f: -f[0]):
        f = loose[i]
        seen = there.setdefault((f["v"], f["t"]), set())
        if person not in seen:  # nobody is twice in one picture
            seen.add(person)
            new.setdefault(person, []).append((f["id"], x))
    for person, some in new.items():
        _add(person, np.sum([x for _, x in some], 0), len(some))
        run("UPDATE faces SET person_id=? WHERE id IN(SELECT value FROM json_each(?))", person, json.dumps([i for i, _ in some]))


def _sort_again(user_id):
    """Before unclear faces were set apart they mixed people up. Real faces of people whom the user has not touched are sorted anew, once."""
    if not one("SELECT 1 FROM videos WHERE user_id=? AND faces_twice&2", user_id):
        return
    ids = json.dumps([r["id"] for r in rows("SELECT id FROM people p WHERE user_id=? AND kind='real' AND name='' AND hidden=0 AND folder_id IS NULL AND NOT EXISTS(SELECT 1 FROM people_apart WHERE a=p.id OR b=p.id)", user_id)])
    videos = rows("SELECT DISTINCT video_id v FROM faces WHERE person_id IN(SELECT value FROM json_each(?)) ORDER BY video_id", ids)
    run("DELETE FROM people WHERE id IN(SELECT value FROM json_each(?))", ids)  # their faces stay, and belong to nobody
    for r in videos:
        _sort(user_id, r["v"], "real")
    run("UPDATE videos SET faces_twice=faces_twice&1 WHERE user_id=?", user_id)


# ---- what was decided about people, so that it can be looked at and undone
KEPT = 5000  # decisions for each user


def _marks(person, most=-1):
    """[[number, seconds]] of somebody's faces, the clearest first. A number can be used again after a video was scanned again, but not with the same time."""
    return [[r["id"], round(r["time"], 2)] for r in rows("SELECT id,time FROM faces WHERE person_id=? ORDER BY sure*sqrt(min(h,.6)) DESC LIMIT ?", person, most)]


def _still(user_id, marks):
    """Those of the faces that are still there, as [{id, p: whose they are now, code}]"""
    at = {int(i): t for i, t in marks}
    got = {f["id"]: f for f in rows("SELECT f.id,f.time,f.person_id p,f.code FROM faces f JOIN videos v ON v.id=f.video_id WHERE v.user_id=? AND f.id IN(SELECT value FROM json_each(?))", user_id, json.dumps(list(at)))
           if abs(f["time"] - at[f["id"]]) < .02}
    return [got[i] for i in at if i in got]


def _whose(some):
    """The person who has most of these faces now"""
    n = Counter(f["p"] for f in some if f["p"])
    return n.most_common(1)[0][0] if n else None


def _log(user_id, kind, data, batch=None):
    i = run("INSERT INTO people_log(user_id,kind,batch,data,at) VALUES(?,?,?,?,?)", user_id, kind, batch, json.dumps(data), time.time()).lastrowid
    run("DELETE FROM people_log WHERE user_id=? AND id<=(SELECT id FROM people_log WHERE user_id=? ORDER BY id DESC LIMIT 1 OFFSET ?)", user_id, user_id, KEPT)
    return i


def _others(person):
    return [r["o"] for r in rows("SELECT CASE a WHEN ? THEN b ELSE a END o FROM people_apart WHERE a=? OR b=?", person, person, person)]


def _join(into, ids, kind="merge", batch=None):
    """The name and folder of somebody who has them are kept. Returns the number under which this can be undone."""
    was, old = [], one("SELECT user_id,name,folder_id,count FROM people WHERE id=?", into)
    if not ids:
        return None
    data = dict(name=old["name"], folder_id=old["folder_id"], count=old["count"], faces=_marks(into, 200), apart=_others(into))
    for i in ids:
        r = one("SELECT * FROM people WHERE id=?", i)
        was.append(dict(name=r["name"], hidden=r["hidden"], folder_id=r["folder_id"], place=r["place"], count=r["count"], faces=_marks(i), apart=_others(i)))
        for x in was[-1]["apart"]:
            _apart(into, [x])
        _add(into, np.frombuffer(r["total"], np.float32), r["count"])
        run("UPDATE faces SET person_id=? WHERE person_id=?", into, i)
        run("DELETE FROM people WHERE id=?", i)
    first = lambda k: next((w[k] for w in (old, *was) if w[k]), old[k])  # noqa: E731
    run("UPDATE people SET name=?, folder_id=? WHERE id=?", first("name"), first("folder_id"), into)
    return dict(log=_log(old["user_id"], kind, dict(data, after=first("name"), after_folder=first("folder_id"), was=was), batch))


def _merge(user_id, groups, kind):
    """Join groups of people worked out a moment ago. In that time the user can have joined, named or told apart some of them in the
    other process. Returns how many were joined to another, and the batch under which this can be undone."""
    joined, batch = 0, secrets.token_hex(8)
    with tx():
        for ids in map(json.dumps, groups):
            now = rows("SELECT id FROM people WHERE user_id=? AND id IN(SELECT value FROM json_each(?)) ORDER BY name='', count DESC", user_id, ids)
            if len(now) > 1 and one("SELECT count(*) n FROM people WHERE name<>'' AND id IN(SELECT value FROM json_each(?))", ids)["n"] < 2 and not one(
                    "SELECT 1 FROM people_apart WHERE a IN(SELECT value FROM json_each(?)) AND b IN(SELECT value FROM json_each(?))", ids, ids):
                _join(now[0]["id"], [r["id"] for r in now[1:]], kind, batch)
                joined += len(now) - 1
    return joined, batch


def _undo(r):
    """Take back one decision, going by where its faces are now. Returns how many people it was about, and how many of them are gone."""
    d, uid, lost = json.loads(r["data"]), r["user_id"], 0
    main = _whose(_still(uid, d["faces"]))
    for w in d["was"]:
        some = _still(uid, w["faces"])
        now = _whose(some)
        if now is None or main is None and r["kind"] == "apart":
            lost += 1
        elif r["kind"] == "apart":
            run("DELETE FROM people_apart WHERE a=? AND b=?", min(main, now), max(main, now))
        elif now == main or main is None:
            some = [f for f in some if f["p"] == now]
            p = one("SELECT kind,count FROM people WHERE id=?", now)
            if p["count"] <= len(some):
                continue  # nobody else is left there
            total = faces.unpack([f["code"] for f in some]).sum(0)
            name = "" if one("SELECT 1 FROM people WHERE user_id=? AND kind=? AND name=? COLLATE NOCASE AND id<>?", uid, p["kind"], w["name"], now) else w["name"]
            folder = one("SELECT id FROM people_folders WHERE id=? AND user_id=?", w["folder_id"], uid)
            new = run("INSERT INTO people(user_id,kind,name,hidden,folder_id,place,total,count) VALUES(?,?,?,?,?,?,?,?)", uid, p["kind"], name, w["hidden"],
                      folder and folder["id"], w["place"], total.astype(np.float32).tobytes(), len(some)).lastrowid
            _add(now, -total, -len(some))
            run("UPDATE faces SET person_id=? WHERE id IN(SELECT value FROM json_each(?))", new, json.dumps([f["id"] for f in some]))
            for x in set(_others(now)) & set(w["apart"]):
                _apart(new, [x])
                if x not in d["apart"]:
                    run("DELETE FROM people_apart WHERE a=? AND b=?", min(now, x), max(now, x))
            if r["kind"] != "all":  # after "Merge all" nobody has looked at each of them, so they are offered again
                _apart(now, [new])
    if r["kind"] != "apart" and main:
        run("UPDATE people SET name=? WHERE id=? AND name=?", d["name"], main, d["after"])
        run("UPDATE people SET folder_id=? WHERE id=? AND folder_id IS ?", d["folder_id"], main, d["after_folder"])
    if lost < len(d["was"]):
        run("UPDATE people_log SET undone=? WHERE id=?", time.time(), r["id"])
    return len(d["was"]), lost


def _apart(one_id, ids):
    """Somebody said that these are not the same person"""
    for i in ids:
        if i != one_id:
            run("INSERT OR IGNORE INTO people_apart VALUES(?,?)", min(i, one_id), max(i, one_id))


MOST = 6000  # people compared with each other, those seen most; more would take too much memory


def _compare(user_id, kind, least=1):
    """Everybody of that kind with what tells them apart: (rows, their middles, how they are spread over series, how often two were in one picture)"""
    have, mean = _everybody(user_id, kind)
    keep = sorted(sorted((i for i, r in enumerate(have) if r["count"] >= least), key=lambda i: -have[i]["count"])[:MOST])
    if not keep:
        return [], None, None, None
    have, mean = [have[i] for i in keep], mean[keep]
    at, series, never = {r["id"]: i for i, r in enumerate(have)}, {}, np.zeros((len(have), len(have)), np.float32)
    seen = rows("SELECT f.person_id p,f.video_id v,f.time t,v.folder_id f,v.collection c FROM faces f JOIN videos v ON v.id=f.video_id WHERE v.user_id=? AND f.kind=? ORDER BY f.video_id,f.time", user_id, kind)
    where = [(at[r["p"]], series.setdefault((r["f"], r["c"].split("/")[0]) if r["c"] else r["v"], len(series))) for r in seen if r["p"] in at]
    share = np.zeros((len(have), len(series)), np.float32)
    np.add.at(share, tuple(np.array(where).T), 1)
    for _, some in itertools.groupby(seen, key=lambda r: (r["v"], r["t"])):
        for a, b in itertools.combinations({at[r["p"]] for r in some if r["p"] in at}, 2):
            never[a, b] += 1
            never[b, a] += 1
    ids = json.dumps(list(at))
    for r in rows("SELECT a,b FROM people_apart WHERE a IN(SELECT value FROM json_each(?)) AND b IN(SELECT value FROM json_each(?))", ids, ids):
        never[at[r["a"]], at[r["b"]]] = never[at[r["b"]], at[r["a"]]] = 1e9
    named = [i for i, r in enumerate(have) if r["name"]]
    never[np.ix_(named, named)] = 1e9
    return have, mean, share / share.sum(1, keepdims=True), never


def _one_kind(user_id):
    """Version 3.0 looked for both kinds in every shot when asked for both. What the wrong network found is forgotten, once."""
    for v in rows("SELECT id FROM videos WHERE user_id=? AND faces_twice&1", user_id):
        v = one("SELECT video_id id,shots,shot_id,codes,model FROM visual WHERE video_id=?", v["id"])
        if not v or not models.fits(v["model"]):
            continue
        starts, shot = np.frombuffer(v["shots"], np.float32).reshape(-1, 2)[:, 0], np.frombuffer(v["shot_id"], np.uint32)
        kind = kinds(np.frombuffer(v["codes"], np.uint8).reshape(len(shot), -1), shot, len(starts))
        for f in rows("SELECT id,person_id,time,kind,code FROM faces WHERE video_id=?", v["id"]):
            if f["kind"] != kind[max(0, int(np.searchsorted(starts, f["time"] + .02, side="right")) - 1)]:
                _add(f["person_id"], -faces.unpack([f["code"]])[0], -1)
                run("DELETE FROM faces WHERE id=?", f["id"])
        run("UPDATE videos SET faces_twice=faces_twice&2 WHERE id=?", v["id"])
    run("DELETE FROM people WHERE user_id=? AND count<=0", user_id)


def again(user_id, stricter=0):
    """Compare everybody with everybody. People who were split between videos come together; two that have names never do, nor two that
    were in the same picture or that somebody said are different."""
    joined = 0
    with _sorting:
        with tx():
            _one_kind(user_id)
            _sort_again(user_id)
        for kind in ("real", "drawn"):
            have, mean, series, never = _compare(user_id, kind)
            if have:  # comparing takes a while, so nothing is locked meanwhile
                joined += _merge(user_id, [[have[i]["id"] for i in g] for g in faces.gather(mean, [r["count"] for r in have], series, never, kind, stricter) if len(g) > 1], "auto")[0]
        with tx():
            _attach(user_id)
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
LIST = ("SELECT p.id,p.name,p.kind,p.hidden,p.folder_id folder,p.place,p.count faces,(SELECT count(DISTINCT video_id) FROM faces WHERE person_id=p.id) videos,"
        "(SELECT id FROM faces WHERE person_id=p.id ORDER BY sure*sqrt(min(h,.6)) DESC LIMIT 1) face FROM people p ")


@api.get("/people")
def everybody(all: bool = False, least: int = 3, u=Helper):
    """Without `all`, those with a name and those seen at least so often. A stranger in the background is nobody to look for."""
    n = one("SELECT count(*) n, sum(faces_at IS NOT NULL) done FROM videos WHERE user_id=?", u["id"])
    return dict(videos=n["n"], looked=n["done"] or 0, folders=rows("SELECT id,name FROM people_folders WHERE user_id=? ORDER BY name COLLATE NOCASE", u["id"]), people=rows(
        LIST + "WHERE p.user_id=? AND p.count>0 AND (? OR p.hidden=0 AND (p.name<>'' OR p.count>=?)) ORDER BY p.name='', p.name COLLATE NOCASE, p.count DESC LIMIT 5000", u["id"], all, least))


def _samples(pid):
    return [r["id"] for r in rows("SELECT id FROM faces WHERE person_id=? ORDER BY sure*sqrt(min(h,.6)) DESC LIMIT 4", pid)]


def _suggest(user_id, levels=(0,), together=False):
    """For each level, from 0 for all to 1 for the most alike: [(rank, person, [(person, likeness)])] of people who could be the same as
    somebody seen more often, the likeliest, clearest and most seen first. `together`: leave out who cannot be one with the others of a group."""
    out = [[] for _ in levels]
    for kind in ("real", "drawn"):
        have, mean, series, never = _compare(user_id, kind, 3)
        if not have:
            continue
        (least, floor), most = faces.MAYBE[kind], faces.ALIKE[kind][0]
        n = np.array([r["count"] for r in have], np.float32)
        s = faces.likeness(mean, series, kind, floor)(np.arange(len(have)))
        no = never > .02 * np.minimum.outer(n, n)
        s[no] = -9
        np.fill_diagonal(s, -9)
        clear = np.linalg.norm(mean, axis=1)  # blurred, dark and half hidden faces differ more among themselves, so theirs is shorter
        clear /= np.median(clear)
        hidden = {r["id"] for r in rows("SELECT id FROM people WHERE user_id=? AND hidden=1", user_id)}
        for level, into in zip(levels, out):
            same, shown = least + (most - least) * level, np.array([r["id"] in hidden for r in have])
            for i in np.argsort(-n):
                if shown[i]:
                    continue
                near = np.flatnonzero((s[i] >= same) & ~shown)
                near = near[np.argsort(-s[i, near])].tolist()
                if together:
                    ok = []
                    for j in near:
                        if not no[j, ok].any():
                            ok.append(j)
                    near = ok
                if near:
                    shown[[i, *near]] = True
                    into.append((float((s[i, near[0]] - same) / (1 - same) * np.log1p(n[near[0]]) * (clear[i] * clear[near[0]]) ** 2), have[i]["id"], [(have[j]["id"], float(s[i, j])) for j in near]))
    return [sorted(x, key=lambda g: -g[0]) for x in out]


@api.get("/people/alike")
def alike(most: int = 20, u=Helper):
    """People who could be one, for the user to decide: [{person, maybe: [...]}]"""
    out = _suggest(u["id"])[0]
    who = lambda i, like=None: dict(one(LIST + "WHERE p.id=?", i), samples=_samples(i), like=like and round(like, 3))  # noqa: E731
    return dict(groups=[dict(person=who(i), maybe=[who(*j) for j in near]) for _, i, near in out[:max(1, min(50, most))]], all=len(out))


LEVELS = (0, .25, .5, .75, 1)


@api.get("/people/alike/levels")
def levels(u=Helper):
    """What merging all suggestions would do, by how alike they have to be"""
    return [dict(least=v, groups=len(g), people=sum(len(x[2]) for x in g)) for v, g in zip(LEVELS, _suggest(u["id"], LEVELS, True))]


@api.post("/people/alike/merge")
def merge_all(least: float = Body(.5, embed=True, ge=0, le=1), u=User):
    """All suggestions at once. Can be undone as a whole or one by one."""
    with _sorting:
        joined, batch = _merge(u["id"], [[i, *(j for j, _ in near)] for _, i, near in _suggest(u["id"], (least,), True)[0]], "all")
    return dict(joined=joined, batch=batch)


@api.post("/people/apart")
def apart(id: int = Body(), ids: list[int] = Body(max_length=5000), u=User):
    """They are not the same person, so this is not asked again and they are never joined by themselves"""
    for i in (id, *ids):
        _mine(i, u)
    with _sorting, tx():
        ids = [i for i in dict.fromkeys(ids) if i != id and i not in _others(id)]
        if not ids:
            return None
        _apart(id, ids)
        about = lambda i: dict(name=_mine(i, u)["name"], count=_mine(i, u)["count"], faces=_marks(i, 200))  # noqa: E731
        return dict(log=_log(u["id"], "apart", dict(about(id), was=[about(i) for i in ids])))


@api.get("/people/log")
def decisions(before: int = 0, most: int = 30, kind: str = "", u=Helper):
    """What was joined or told apart, the latest first. `kind`: merge and apart by the user, all by "Merge all", auto by sorting again."""
    out = rows("SELECT id,at,kind,batch,undone,data FROM people_log WHERE user_id=? AND (?=0 OR id<?) AND (?='' OR kind=?) ORDER BY id DESC LIMIT ?", u["id"], before, before, kind, kind, max(1, min(100, most)))
    size = {r["batch"]: r for r in rows("SELECT batch,count(*) n,sum(undone IS NULL) open FROM people_log WHERE user_id=? AND batch IN(SELECT value FROM json_each(?)) GROUP BY batch", u["id"], json.dumps([r["batch"] for r in out if r["batch"]]))}
    for r in out:
        d = json.loads(r.pop("data"))
        some = lambda w: dict(name=w["name"], faces=w["count"], samples=[f["id"] for f in _still(u["id"], w["faces"][:4])])  # noqa: E731
        r.update(of=size[r["batch"]]["n"] if r["batch"] else 1, left=size[r["batch"]]["open"] if r["batch"] else 1, person=dict(some(d), id=_whose(_still(u["id"], d["faces"]))), others=[some(w) for w in d["was"][:12]], more=max(0, len(d["was"]) - 12))
    return out


@api.post("/people/log/undo")
def undo(id: int = Body(0), batch: str = Body("", max_length=40), u=User):
    """One decision, or all of a batch"""
    with _sorting, tx():
        some = rows("SELECT * FROM people_log WHERE user_id=? AND undone IS NULL AND CASE WHEN ?<>'' THEN batch=? ELSE id=? END ORDER BY id DESC", u["id"], batch, batch, id)
        if not some:
            raise HTTPException(404, "This decision was not found or has already been undone")
        done = [_undo(r) for r in some]
    n, lost = (sum(x) for x in zip(*done))
    if n == lost:
        raise HTTPException(409, "This cannot be undone. The videos have since been removed or scanned again.")
    return dict(restored=n - lost, lost=lost)


@api.post("/people/folders")
def new_folder(name: str = Body(embed=True, min_length=1, max_length=80), u=User):
    return dict(id=run("INSERT INTO people_folders(user_id,name) VALUES(?,?)", u["id"], " ".join(name.split()) or "Folder").lastrowid)


def _folder(fid, u):
    if not one("SELECT 1 FROM people_folders WHERE id=? AND user_id=?", fid, u["id"]):
        raise HTTPException(404, "Folder not found")


@api.patch("/people/folders/{fid}")
def rename_folder(fid: int, name: str = Body(embed=True, min_length=1, max_length=80), u=User):
    _folder(fid, u)
    run("UPDATE people_folders SET name=? WHERE id=?", " ".join(name.split()) or "Folder", fid)


@api.delete("/people/folders/{fid}")
def drop_folder(fid: int, u=User):
    """The people in it stay"""
    _folder(fid, u)
    run("DELETE FROM people_folders WHERE id=?", fid)


@api.post("/people/put")
def put(ids: list[int] = Body(max_length=5000), folder: int | None = Body(None), u=User):
    """Into a folder, or without one out of it"""
    if folder is not None:
        _folder(folder, u)
    run("UPDATE people SET folder_id=? WHERE user_id=? AND id IN(SELECT value FROM json_each(?))", folder, u["id"], json.dumps(ids))


@api.post("/people/order")
def order(ids: list[int] = Body(embed=True, max_length=5000), u=User):
    """The user's own order"""
    with tx():
        db().executemany("UPDATE people SET place=? WHERE id=? AND user_id=?", [(n, i, u["id"]) for n, i in enumerate(ids)])


def _mine(pid, u):
    r = one("SELECT * FROM people WHERE id=? AND user_id=?", pid, u["id"])
    if not r:
        raise HTTPException(404, "Person not found")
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
                return _join(pid, [same["id"]])
    if hidden is not None:
        run("UPDATE people SET hidden=? WHERE id=?", hidden, pid)


@api.post("/people/join")
def join(into: int = Body(), ids: list[int] = Body(), u=User):
    for i in (into, *ids):
        _mine(i, u)
    kinds = {_mine(i, u)["kind"] for i in (into, *ids)}
    if len(kinds) > 1:
        raise HTTPException(400, "Animated and live-action faces cannot be merged. Assign the same name to both instead.")
    with _sorting, tx():
        return _join(into, [i for i in dict.fromkeys(ids) if i != into])


@api.post("/people/faces")
def move(ids: list[int] = Body(max_length=2000), to: int | None = Body(None), u=User):
    """Faces that were sorted wrongly go to somebody else, or without `to` to a new person."""
    some = rows("SELECT f.* FROM faces f JOIN videos v ON v.id=f.video_id WHERE v.user_id=? AND f.id IN(SELECT value FROM json_each(?))", u["id"], json.dumps(ids))
    if not some:
        raise HTTPException(404, "Faces not found")
    x = faces.unpack([f["code"] for f in some])
    if to is not None and _mine(to, u)["kind"] != some[0]["kind"] or len({f["kind"] for f in some}) > 1:
        raise HTTPException(400, "Animated and live-action faces cannot be merged")
    with _sorting, tx():
        old, to = {f["person_id"] for f in some}, to or run("INSERT INTO people(user_id,kind,total,count) VALUES(?,?,?,0)", u["id"], some[0]["kind"], np.zeros(x.shape[1], np.float32).tobytes()).lastrowid
        for f, v in zip(some, x):
            _add(f["person_id"], -v, -1)
            _add(to, v, 1)
            run("UPDATE faces SET person_id=? WHERE id=?", to, f["id"])
        _apart(to, [i for i in old if i])
        run("DELETE FROM people WHERE user_id=? AND count<=0", u["id"])
    return dict(id=to)


@api.post("/people/sort")
def sort(stricter: float = Body(0, embed=True, ge=-.15, le=.3), u=User):
    """`stricter`: how much more alike than usual two people have to be"""
    return dict(joined=again(u["id"], stricter))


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
        run("DELETE FROM people_folders WHERE user_id=?", u["id"])
        run("DELETE FROM people_log WHERE user_id=?", u["id"])
        run("UPDATE videos SET faces_twice=0, faces_at=NULL WHERE user_id=?", u["id"])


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
        raise HTTPException(400, "The image could not be read")
