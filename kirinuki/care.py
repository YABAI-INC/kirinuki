"""Looking after a library: what is in it, which files have gone, and taking the search data to another computer.

An archive holds everything Kirinuki knows about some videos, but not the videos. After opening it somewhere else they can be searched
at once, with a small picture of every shot. Each video comes back to life when its file turns up: uploaded, or in a linked folder."""
import io
import json
import os
import re
import secrets
import tempfile
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse

from . import auth, config, faces, jobs, library, media, models, people, photos
from .db import db, one, rows, run, tx
from .ops import log, record
from .play import _Out
from .uploads import fingerprint

api = APIRouter(prefix="/api/library")
User = Depends(auth.current)
FORMAT = 1
ENTRY, ALL, GUEST = 1 << 30, 40 << 30, 2 << 30  # bytes: one part of an archive, all of it, and all of it from somebody who is not an admin
_packs, _guard = {}, threading.Lock()


# ---- what is in it
@api.get("/stats")
def stats(u=User):
    v = rows("SELECT v.id,collection,codec,height,duration,size,missing,visual_at IS NOT NULL ready,faces_at IS NOT NULL looked,coalesce(nullif(f.name,''),f.path,'Uploads') root FROM videos v LEFT JOIN folders f ON f.id=v.folder_id WHERE v.user_id=?", u["id"])
    mine = "video_id IN(SELECT id FROM videos WHERE user_id=?)"
    kept = one(f"SELECT count(*) videos,coalesce(sum(length(shots))/8,0) shots,coalesce(sum(length(times))/4,0) pictures,coalesce(sum(length(codes)+length(shots)+length(times)+length(shot_id)),0) bytes FROM visual WHERE {mine}", u["id"])
    lines = {r["source"]: dict(n=r["n"], bytes=r["b"]) for r in rows(f"SELECT source,count(*) n,coalesce(sum(length(text)),0) b FROM lines WHERE {mine} GROUP BY source", u["id"])}
    face = one(f"SELECT count(*) n,coalesce(sum(length(code)+coalesce(length(picture),0)),0) b FROM faces WHERE {mine}", u["id"])

    def by(key):
        out = {}
        for x in v:
            o = out.setdefault(key(x), dict(videos=0, seconds=0, bytes=0))
            o["videos"], o["seconds"], o["bytes"] = o["videos"] + 1, o["seconds"] + x["duration"], o["bytes"] + (x["size"] or 0)
        return [dict(name=k, **o) for k, o in sorted(out.items(), key=lambda kv: -kv[1]["seconds"])]
    size = lambda h: next((n for n, m in (("4K and above", 1600), ("1440p", 1200), ("1080p", 900), ("720p", 600)) if (h or 0) >= m), "Below 720p")  # noqa: E731
    out = dict(videos=len(v), seconds=sum(x["duration"] for x in v), bytes=sum(x["size"] or 0 for x in v), missing=sum(x["missing"] for x in v), ready=sum(x["ready"] for x in v),
               looked=sum(x["looked"] for x in v), shots=int(kept["shots"]), pictures=int(kept["pictures"]), index_bytes=kept["bytes"], lines=lines, faces=face["n"], face_bytes=face["b"],
               people=one("SELECT count(*) n FROM people WHERE user_id=? AND hidden=0 AND count>=3", u["id"])["n"], tags=rows(f"SELECT name,count(*) videos FROM tags WHERE {mine} GROUP BY name ORDER BY 2 DESC LIMIT 100", u["id"]),
               collections=by(lambda x: " / ".join(filter(None, (re.split(r"[/\\]", x["root"].rstrip("/\\"))[-1], x["collection"].split("/")[0]))))[:100], codecs=by(lambda x: x["codec"] or "Unknown"), sizes=by(lambda x: size(x["height"])))
    if u["admin"]:
        out["database_bytes"] = sum(f.stat().st_size for f in config.DATA.glob("kirinuki.db*"))
    return out


# ---- whether everything is still there
@api.post("/verify")
def verify(deep: bool = Body(False, embed=True), u=User):
    """Whether every file is there and unchanged; with `deep` also whether a picture can be read from its middle. Returns what is wrong."""
    away = {f["id"] for f in rows("SELECT id,path,connection_id FROM folders WHERE user_id=?", u["id"]) if (not os.path.ismount(f["path"]) if f["connection_id"] else not os.path.isdir(f["path"]))}
    videos = rows("SELECT id,name,path,size,mtime,duration,folder_id,missing,visual_at FROM videos WHERE user_id=?", u["id"])
    busy = {r["video_id"] for r in rows("SELECT DISTINCT video_id FROM jobs WHERE status IN('queued','running','held')")}

    def look(v):
        try:
            s = os.stat(v["path"])
        except FileNotFoundError:
            return "folder" if v["folder_id"] in away else "missing"
        except OSError:
            return "folder"
        if s.st_size != v["size"]:
            return "changed"
        if deep and photos.is_photo(v["path"]):
            try:
                photos.upright(v["path"], 256)
            except (ValueError, OSError):
                return "damaged"
        elif deep:
            import subprocess
            r = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{v['duration'] / 2:.2f}", *media.SAFE, "-i", v["path"], "-map", "0:v:0", "-frames:v", "1", "-f", "null", "-"], capture_output=True, timeout=120)
            if r.returncode or not v["duration"]:
                return "damaged"
        return "" if v["visual_at"] or v["id"] in busy else "unread"
    with ThreadPoolExecutor(8) as pool:
        said = list(pool.map(look, videos))
    with tx():
        db().executemany("UPDATE videos SET missing=? WHERE id=?", [(int(s in ("missing", "folder")), v["id"]) for v, s in zip(videos, said) if (s in ("missing", "folder")) != v["missing"]])
    return dict(checked=len(videos), problems=[dict(id=v["id"], name=v["name"], file=os.path.basename(v["path"]), kind=s) for v, s in zip(videos, said) if s])


@api.post("/repair")
def repair(ids: list[int] = Body(embed=True, max_length=100_000), u=User):
    """Read again what has changed or was never read."""
    n = 0
    for v in rows("SELECT id,path,folder_id FROM videos WHERE user_id=? AND id IN(SELECT value FROM json_each(?))", u["id"], json.dumps(ids)):
        try:
            info, s = media.probe(v["path"]), os.stat(v["path"])
        except (OSError, ValueError):
            continue
        run("UPDATE videos SET size=?,mtime=?,duration=?,width=?,height=?,codec=?,info=?,mark=NULL,missing=0 WHERE id=?", s.st_size, s.st_mtime, info["duration"], info["width"], info["height"], info["codec"], json.dumps(info), v["id"])
        f = one("SELECT opts FROM folders WHERE id=?", v["folder_id"]) if v["folder_id"] else None
        library.enqueue(v["id"], {**library.options(json.loads(f["opts"]) if f else {}), "compress": False})
        n += 1
    jobs.wake()
    return dict(queued=n)


@api.post("/forget")
def forget(ids: list[int] = Body(embed=True, max_length=100_000), u=User):
    """Drop videos whose files are gone, with everything known about them. Never touches a file."""
    n = 0
    for v in rows("SELECT id,path FROM videos WHERE user_id=? AND id IN(SELECT value FROM json_each(?))", u["id"], json.dumps(ids)):
        if not os.path.exists(v["path"]):
            n += run("DELETE FROM videos WHERE id=?", v["id"]).rowcount
    return dict(forgotten=n)


# ---- taking it along
def _blobs(parts):
    """Files of any length as two arrays"""
    return np.frombuffer(b"".join(parts), np.uint8), np.cumsum([0] + [len(p) for p in parts]).astype(np.int64)


def _shots(v, spans):
    """A small picture of every shot"""
    from PIL import Image

    from . import gops
    times, out, last = [], [], -1
    middle = np.stack([(spans[:, 0] + spans[:, 1]) / 2 - .05, (spans[:, 0] + spans[:, 1]) / 2 + .05], 1)
    for t, x in gops.pictures(v["path"], middle):
        n = int(np.searchsorted(spans[:, 0], t + .02, side="right")) - 1
        if n != last:
            last, b = n, io.BytesIO()
            im = Image.fromarray(x)
            im.thumbnail((320, 320))
            im.save(b, "WEBP", quality=60)
            times.append(t)
            out.append(b.getvalue())
    return times, out


def pack(u, ids, pictures=True):
    """Yields the parts of an archive."""
    out = _Out()
    put = lambda z, name, b: z.writestr(zipfile.ZipInfo(name, time.localtime()[:6]), b, zipfile.ZIP_DEFLATED if name.endswith(".json") else zipfile.ZIP_STORED)  # noqa: E731
    with zipfile.ZipFile(out, "w") as z:
        put(z, "kirinuki.json", json.dumps(dict(format=FORMAT, version=config.VERSION, made=time.time(), videos=len(ids))))
        number = {}
        for n, vid in enumerate(ids):
            v = one("SELECT * FROM videos WHERE id=? AND user_id=?", vid, u["id"])
            if not v:
                continue
            number[vid], here = n, os.path.isfile(v["path"])
            mark = v["mark"]
            if not mark and here:
                try:
                    mark = fingerprint(v["path"])
                    run("UPDATE videos SET mark=? WHERE id=?", mark, vid)
                except OSError:
                    pass
            arrays, x = {}, one("SELECT * FROM visual WHERE video_id=?", vid) if v["visual_at"] else None
            if x:
                arrays = dict(shots=np.frombuffer(x["shots"], np.float32).reshape(-1, 2), times=np.frombuffer(x["times"], np.float32), shot_id=np.frombuffer(x["shot_id"], np.uint32),
                              codes=np.frombuffer(x["codes"], np.uint8).reshape(len(x["times"]) // 4, -1))
            f = rows("SELECT f.*,p.name FROM faces f LEFT JOIN people p ON p.id=f.person_id WHERE video_id=? ORDER BY f.id", vid)
            for k in ("real", "drawn"):
                if some := [r for r in f if r["kind"] == k]:
                    arrays[k + "_codes"] = np.frombuffer(b"".join(r["code"] for r in some), np.uint8).reshape(len(some), -1)
                    arrays[k + "_facts"] = np.array([[r["time"], r["x"], r["y"], r["w"], r["h"], r["sure"]] for r in some], np.float32)
                    arrays[k + "_pictures"], arrays[k + "_ends"] = _blobs([r["picture"] or b"" for r in some])
            if pictures and x:
                p = rows("SELECT time,picture FROM previews WHERE video_id=? ORDER BY time", vid)
                times, parts = ([r["time"] for r in p], [r["picture"] for r in p]) if p or not here else _shots(v, arrays["shots"])
                arrays["preview_times"] = np.array(times, np.float32)
                arrays["previews"], arrays["preview_ends"] = _blobs(parts)
            facts = {k: v[k] for k in ("name", "collection", "size", "duration", "width", "height", "codec")}
            facts.update(file=os.path.basename(v["path"]), mark=mark, info=json.loads(v["info"]), space=x["model"] if x else None, looked=v["faces_at"] is not None,
                         tags=[r["name"] for r in rows("SELECT name FROM tags WHERE video_id=?", vid)], names={k: [r["name"] or "" for r in f if r["kind"] == k] for k in ("real", "drawn")},
                         lines=[[r["start"], r["end"], r["text"], r["source"], r["lang"]] for r in rows("SELECT * FROM lines WHERE video_id=? ORDER BY id", vid)])
            put(z, f"videos/{n}.json", json.dumps(facts, ensure_ascii=False))
            b = io.BytesIO()
            np.savez(b, **arrays)
            put(z, f"videos/{n}.npz", b.getvalue())
            yield out.take()
        bins = [dict(name=b["name"], clips=[[number[c["video_id"]], c["start"], c["end"], c["time"], c["note"]] for c in rows("SELECT * FROM bin_clips WHERE bin_id=? ORDER BY place", b["id"]) if c["video_id"] in number])
                for b in rows("SELECT * FROM bins WHERE user_id=?", u["id"])]
        put(z, "bins.json", json.dumps([b for b in bins if b["clips"]], ensure_ascii=False))
    yield out.take()


@api.post("/pack")
def ask_pack(videos: list[int] = Body([], max_length=100_000), pictures: bool = Body(True), u=User):
    """Prepares an archive, of all videos if none are named. Fetch it at the address in the answer."""
    ids = [r["id"] for r in rows("SELECT id FROM videos WHERE user_id=? AND (? OR id IN(SELECT value FROM json_each(?))) ORDER BY collection,name", u["id"], not videos, json.dumps(videos))]
    if not ids:
        raise HTTPException(400, "There are no videos to export")
    with _guard:
        for k in [k for k, p in _packs.items() if p[3] < time.time()]:
            del _packs[k]
        key = secrets.token_urlsafe(18)
        _packs[key] = u["id"], ids, pictures, time.time() + 3600
    return dict(id=key, videos=len(ids))


@api.get("/pack/{key}")
def fetch_pack(key: str, u=User):
    p = _packs.get(key)
    if not p or p[0] != u["id"] or p[3] < time.time():
        raise HTTPException(404, "This archive has expired. Create it again.")
    return StreamingResponse(pack(u, p[1], p[2]), media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="Library {time.strftime("%Y-%m-%d")}.kirinuki"'})


def _array(a, name, kind, width=None):
    """A part of an archive in the form it should have. Archives come from anywhere, so nothing about them is taken for granted."""
    x = a[name]
    if x.dtype != kind or x.ndim != (1 if width is None else 2) or width and x.shape[1] != width:
        raise ValueError(f"{name} has the wrong form")
    if x.dtype.kind == "f" and not np.isfinite(x).all():
        raise ValueError(f"{name} holds something that is not a number")
    return x


def _parts(a, name, ends):
    b, e = _array(a, name, np.uint8), _array(a, ends, np.int64)
    if len(e) < 1 or e[0] != 0 or e[-1] != len(b) or (np.diff(e) < 0).any() or (np.diff(e) > 1 << 20).any():
        raise ValueError(f"{name} has the wrong form")
    return [b[i:j].tobytes() for i, j in zip(e[:-1], e[1:])]


def _picture(b):
    return b if b[:4] == b"RIFF" and b[8:12] == b"WEBP" else None


def _text(s, most=300):
    return "".join(c for c in str(s) if c >= " ")[:most]


def _info(i):
    """Only what the pages show. The file itself is examined again when it turns up."""
    track = lambda t, n: dict(index=n, codec=_text(t.get("codec", ""), 40), lang=_text(t.get("lang", ""), 20), title=_text(t.get("title", ""), 100), default=bool(t.get("default")))  # noqa: E731
    fps = float(i.get("fps") or 24)
    return dict(duration=max(0., float(i["duration"])), width=int(i["width"]), height=int(i["height"]), codec=_text(i.get("codec", ""), 40), pix_fmt=_text(i.get("pix_fmt", ""), 40),
                fps=fps if 0 < fps < 1000 else 24., audio=[track(t, n) for n, t in enumerate(i.get("audio") or [])][:64], subs=[track(t, n) for n, t in enumerate(i.get("subs") or [])][:64])


def unpack(u, file):
    """Adds what an archive knows. A video that is here already only gets what it lacks, so opening the same archive twice changes nothing."""
    done = dict(videos=0, added=0, filled=0, unread=0, bins=0, failed=[])
    with zipfile.ZipFile(file) as z:
        names = {i.filename: i for i in z.infolist()}
        if sum(i.file_size for i in names.values()) > (ALL if u["admin"] else GUEST) or any(i.file_size > ENTRY for i in names.values()):
            raise ValueError("it is too large")
        head = json.loads(z.read("kirinuki.json"))
        if head.get("format") != FORMAT:
            raise ValueError("it was made by a newer version of Kirinuki. Update this one first")
        ids = {}
        for n in range(min(100_000, int(head["videos"]))):
            if f"videos/{n}.json" not in names:
                continue
            done["videos"] += 1
            f = {}
            try:
                f = json.loads(z.read(f"videos/{n}.json"))
                with np.load(io.BytesIO(z.read(f"videos/{n}.npz")), allow_pickle=False) as a:
                    ids[n] = _one(u, f, a, done)
            except (KeyError, TypeError, ValueError, AttributeError, OverflowError, zipfile.BadZipFile) as e:
                done["failed"].append(f"{_text(f.get('name', n) if isinstance(f, dict) else n, 80)}: {_text(e)}")
        for b in json.loads(z.read("bins.json"))[:10_000] if "bins.json" in names else ():
            done["bins"] += _bin(u, b, ids)
    return done


def _one(u, f, a, done):
    info, mark = _info(f["info"]), f.get("mark")
    mark = mark if isinstance(mark, str) and len(mark) == 66 and mark.startswith("s:") else None
    name, size = _text(f["name"]) or "Video", int(f["size"])
    v = mark and one("SELECT * FROM videos WHERE user_id=? AND mark=?", u["id"], mark) or \
        one("SELECT * FROM videos WHERE user_id=? AND size=? AND name=? AND abs(duration-?)<.1 AND (mark IS NULL OR ? IS NULL)", u["id"], size, name, info["duration"], mark)
    x = None
    if "codes" in a:
        shots, times, owner, codes = _array(a, "shots", np.float32, 2), _array(a, "times", np.float32), _array(a, "shot_id", np.uint32), _array(a, "codes", np.uint8, models.BYTES if models.fits(f.get("space")) else a["codes"].shape[-1])
        if not len(times) == len(owner) == len(codes) or len(owner) and owner.max() >= len(shots):
            raise ValueError("its parts do not fit together")
        x = shots, times, owner, codes
    found = []
    for k, long in (("real", None), ("drawn", None)):
        if k + "_codes" in a:
            c, m, p = _array(a, k + "_codes", np.uint8, faces.LONG[k]), _array(a, k + "_facts", np.float32, 6), _parts(a, k + "_pictures", k + "_ends")
            if not len(c) == len(m) == len(p) == len(f["names"][k]) or not c.any(1).all():
                raise ValueError("its faces do not fit together")
            found += [(float(m[i][0]), k, (float(m[i][1]), float(m[i][2]), float(m[i][1] + m[i][3]), float(m[i][2] + m[i][4])), float(m[i][5]), faces.unpack([c[i].tobytes()])[0], _picture(p[i]), _text(f["names"][k][i], 80)) for i in range(len(c))]
    shown = list(zip(_array(a, "preview_times", np.float32), _parts(a, "previews", "preview_ends"), strict=True)) if "previews" in a else []
    said = [(max(0., float(s)), max(0., float(e)), _text(t, 2000), src, _text(lang or "", 20)) for s, e, t, src, lang in f["lines"] if src in library.SOURCES]

    if v:
        vid, new = v["id"], False
    else:
        # The path in somebody else's archive says nothing here, and could name a file this person may not see. It gets one that does not exist.
        at = library.nowhere(u["id"]) / secrets.token_hex(8) / (_text(f["file"].replace("/", "_").replace("\\", "_"), 200) or "video")
        folder = "/".join(_text(p, 100) for p in str(f["collection"]).split("/") if p not in ("", ".", ".."))
        vid = run("INSERT INTO videos(user_id,path,name,collection,size,mtime,duration,width,height,codec,info,mark,missing) VALUES(?,?,?,?,?,0,?,?,?,?,?,?,1)", u["id"], str(at), name, folder[:500], size,
                  info["duration"], info["width"], info["height"], info["codec"], json.dumps(info), mark).lastrowid
        new = True
    filled = False
    if x and models.fits(f.get("space")) and not (v and v["visual_at"]):
        library.save_visual(vid, dict(zip(("shots", "times", "shot_id", "codes"), x)), quick=str(f["space"]).endswith(" quick"))
        filled = True
    elif x and not (v and v["visual_at"]):
        done["unread"] += 1
    for source in library.SOURCES:
        some = [(s, e, t, lang) for s, e, t, src, lang in said if src == source]
        if some and not one("SELECT 1 FROM lines WHERE video_id=? AND source=?", vid, source):
            library.save_lines(vid, source, some)
            filled = True
    if f.get("looked") and not (v and v["faces_at"]):
        people.save(vid, [r[:6] for r in found], sort=False)
        filled = True
        _names(vid, found)
    with tx():
        db().executemany("INSERT OR IGNORE INTO tags(video_id,name) VALUES(?,?)", [(vid, _text(t, 60)) for t in f["tags"][:200]])
        if shown and not one("SELECT 1 FROM previews WHERE video_id=?", vid):
            db().executemany("INSERT INTO previews(video_id,time,picture) VALUES(?,?,?)", [(vid, float(t), p) for t, p in shown if _picture(p)])
    done["added" if new else "filled"] += 1 if new or filled else 0
    return vid


def _names(vid, found):
    """Names travel with the faces: whoever most faces of a name were sorted to gets it, unless they have one."""
    votes = {}
    for t, k, _, _, _, _, name in found:
        if name and (r := one("SELECT p.id,p.name FROM faces f JOIN people p ON p.id=f.person_id WHERE f.video_id=? AND f.kind=? AND abs(f.time-?)<.001 ORDER BY f.id LIMIT 1", vid, k, t)):
            votes.setdefault((name, k), []).append(r["id"])
    for (name, _), ids in votes.items():
        run("UPDATE people SET name=? WHERE id=? AND name=''", name, max(set(ids), key=ids.count))


def _bin(u, b, ids):
    name = _text(b["name"], 80) or "Bin"
    clips = [(ids[c[0]], max(0., float(c[1])), float(c[2]), float(c[3]) if c[3] is not None else None, _text(c[4], 500)) for c in b["clips"][:500] if c[0] in ids]
    clips = [c for c in clips if c[2] > c[1]]
    if not clips:
        return 0
    with tx():
        old = one("SELECT id FROM bins WHERE user_id=? AND name=?", u["id"], name)
        bid = old["id"] if old else run("INSERT INTO bins(user_id,name) VALUES(?,?)", u["id"], name).lastrowid
        have = {(r["video_id"], round(r["start"], 2), round(r["end"], 2)) for r in rows("SELECT video_id,start,end FROM bin_clips WHERE bin_id=?", bid)}
        at = one("SELECT coalesce(max(place),0) p FROM bin_clips WHERE bin_id=?", bid)["p"]
        new = [c for c in clips if (c[0], round(c[1], 2), round(c[2], 2)) not in have]
        db().executemany("INSERT INTO bin_clips(bin_id,video_id,start,end,time,note,place) VALUES(?,?,?,?,?,?,?)", [(bid, *c, at + i + 1) for i, c in enumerate(new)])
    return int(bool(new))


@api.post("/unpack")
async def open_archive(request: Request, u=User):
    """The archive is the body of the request."""
    most, got = ALL if u["admin"] else GUEST, 0
    with tempfile.TemporaryFile(dir=config.DATA) as f:
        async for chunk in request.stream():
            got += len(chunk)
            if got > most:
                raise HTTPException(413, "This archive is too large")
            await run_in_threadpool(f.write, chunk)
        try:
            r = await run_in_threadpool(unpack, u, f)
        except (KeyError, TypeError, ValueError, AttributeError, zipfile.BadZipFile) as e:
            raise HTTPException(400, f"This archive cannot be opened: {e if isinstance(e, ValueError) else 'it was not created by Kirinuki, or it is damaged'}")
    log.info("Opened an archive with %d videos, %d of them new", r["videos"], r["added"])
    record(u, "Imported a library archive", f"{r['videos']} videos, {r['added']} new", auth.address(request))
    jobs.wake()
    return r
