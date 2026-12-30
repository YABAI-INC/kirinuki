"""What is in a user's library, and which work each video still needs."""
import errno
import json
import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import config, media, models, photos, settings
from .db import db, one, rows, run, tx

DEFAULTS = dict(visual=True, subtitles=True, speech="auto", every=1.0, sensitivity=0.8, dedupe=True,
                sub_langs=["eng", "en"], speech_model="small", speech_task="both", speech_lang="", audio_track=None,
                compress=False, compress_modern=False, compress_quality=26, compress_speed="fast", people="off", screen=False, photos=False)
SOURCES = ("subtitles", "speech", "screen")  # where a line of text comes from
KINDS = ("glance", "visual", "subtitles", "speech", "people", "screen", "compress")
MODERN = ("hevc", "av1")  # video that is small already. Compressing it again saves less and costs quality
PEOPLE = ("auto", "real", "drawn", "both")  # "both" is what older versions stored; it is decided for each shot now, as with "auto"


def options(given=None):
    given = given or {}
    o = {**DEFAULTS, **{k: v for k, v in given.items() if k in DEFAULTS}}
    o["every"] = min(10.0, max(0.25, float(o["every"])))
    o["sensitivity"] = min(1.0, max(0.0, float(o["sensitivity"])))
    o["compress_quality"] = min(40, max(16, int(o["compress_quality"])))
    o["compress_modern"] = bool(o["compress_modern"])
    if o["compress_speed"] not in ("fast", "best"):
        o["compress_speed"] = "fast"
    if o["speech"] not in ("off", "auto", "always"):
        o["speech"] = "always" if o["speech"] else "off"
    if o["speech_model"] not in ("tiny", "base", "small", "medium", "large-v3"):
        o["speech_model"] = "small"
    if o["speech_task"] not in ("transcribe", "translate", "both"):
        o["speech_task"] = "both"
    if o["people"] not in PEOPLE:
        o["people"] = "off"
    return o


def may_compress(u):
    """Who can choose whether their uploads are compressed: admins, and everybody if an admin has allowed it"""
    return bool(u["admin"]) or settings.get("user_compress")


def may_encode(u):
    """Who can choose the quality and speed of the encoder"""
    return bool(u["admin"]) or settings.get("user_encoder")


def as_allowed(o, given, u):
    """How videos are compressed: as the server is set, except for what this person can choose and has chosen."""
    for k, may in (("compress_modern", may_compress), ("compress_quality", may_encode), ("compress_speed", may_encode)):
        if k not in given or not may(u):
            o[k] = settings.get(k)
    return o


def for_uploads(o, given, u):
    """Uploads are compressed as the server is set, unless somebody who can choose has asked for something else."""
    o["compress"] = bool(o["compress"] if "compress" in given and may_compress(u) else settings.get("compress_uploads"))
    return as_allowed(o, given, u)


def enqueue(video_id, opts, kinds=KINDS):
    info = json.loads(one("SELECT info FROM videos WHERE id=?", video_id)["info"])
    still = info["codec"] == "photo"
    has_text = any(s["codec"] in media.TEXT_SUBS for s in info["subs"])
    # Compressing replaces the file, which over a network means sending all of it back
    near = not one("SELECT 1 FROM videos v JOIN folders f ON f.id=v.folder_id WHERE v.id=? AND f.connection_id IS NOT NULL", video_id)
    # A graphics card reads a whole video almost as fast as a glance at it, so the quick first pass is for computers without one
    first = opts["visual"] and not still and settings.get("quick_first") and models.reader()[1] == "cpu" and not one("SELECT 1 FROM videos WHERE id=? AND visual_at IS NOT NULL", video_id)
    want = dict(glance=first, visual=opts["visual"], subtitles=opts["subtitles"] and has_text, compress=opts["compress"] and near and not still and (opts.get("compress_modern") or info["codec"] not in MODERN), people=opts.get("people", "off") != "off", screen=bool(opts.get("screen")),
                speech=bool(info["audio"]) and (opts["speech"] == "always" or opts["speech"] == "auto" and not has_text))
    for k in kinds:
        if want[k] and not one("SELECT 1 FROM jobs WHERE video_id=? AND kind=? AND status IN('queued','running')",
                               video_id, k):
            run("DELETE FROM jobs WHERE video_id=? AND kind=?", video_id, k)
            run("INSERT INTO jobs(video_id,kind,opts) VALUES(?,?,?)", video_id, k, json.dumps(opts))


def add_video(user_id, path, opts, folder_id=None, collection="", name=None, info=None):
    path, info = str(path), info or media.probe(path)
    st = os.stat(path)
    back = _returned(user_id, path, st, info)
    with tx():
        if r := one("SELECT id FROM videos WHERE path=? AND user_id=?", path, user_id):
            return r["id"]  # a scan came across it first
        if back:
            run("UPDATE videos SET folder_id=?,path=?,collection=?,mtime=?,duration=?,width=?,height=?,codec=?,info=?,missing=0 WHERE id=?",
                folder_id, path, collection, st.st_mtime, info["duration"], info["width"], info["height"], info["codec"], json.dumps(info), back["id"])
            run("DELETE FROM previews WHERE video_id=?", back["id"])
            enqueue(back["id"], {**opts, "visual": opts["visual"] and not back["visual_at"], "people": "off" if back["faces_at"] else opts["people"],
                                 **{k: opts[k] if not one("SELECT 1 FROM lines WHERE video_id=? AND source=?", back["id"], k) else "off" if k == "speech" else False for k in ("subtitles", "speech", "screen")}})
            return back["id"]
        vid = run("INSERT INTO videos(user_id,folder_id,path,name,collection,size,mtime,duration,width,height,codec,info)"
                  " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", user_id, folder_id, path, name or Path(path).stem, collection,
                  st.st_size, st.st_mtime, info["duration"], info["width"], info["height"], info["codec"],
                  json.dumps(info)).lastrowid
        enqueue(vid, opts)
    return vid


def nowhere(user_id):
    """Videos known only from an archive lie here, in name: this folder is never made."""
    return config.DATA.resolve() / "missing" / str(user_id)


def _returned(user_id, path, st, info):
    """The video this file belongs to, if its file was missing. Everything known about it still holds then."""
    from .uploads import fingerprint
    for v in rows("SELECT * FROM videos WHERE user_id=? AND missing=1 AND size=? AND abs(duration-?)<.2", user_id, st.st_size, info["duration"]):
        if fingerprint(path) == v["mark"] if v["mark"] else Path(v["path"]).name == Path(path).name:
            return v


def usage(u):
    """(bytes uploaded, most allowed or None)"""
    used = one("SELECT coalesce(sum(size),0) n FROM videos WHERE user_id=? AND folder_id IS NULL AND missing=0", u["id"])["n"]
    if u["quota"] is not None or u["admin"]:
        return used, u["quota"]
    return used, settings.get("quota_gb") * 1e9


def BUCKET():
    """Where cloud storage for uploads appears, if there is any. See bucket.py."""
    return config.DATA.resolve() / "mounts" / "0"


def in_bucket():
    return bool(one("SELECT 1 FROM settings WHERE key='bucket'"))


ROOT_MARK = ".kirinuki-user-folders"  # holds a word that only this server's database knows


def _root():
    r = one("SELECT value FROM settings WHERE key='upload_root'")
    return json.loads(r["value"]) if r else None


def disk_root():
    """The folder on this server that holds one folder for each user. An admin can choose it, see bucket.py."""
    r = _root()
    return Path(r["path"]) if r else config.DATA / "uploads"


def uploads(user_id):
    return (BUCKET() if in_bucket() else disk_root()) / str(user_id)


def uploads_ready():
    """False while uploads live in a bucket or on a drive that is not connected. Nothing may be written then: it would land beneath the mount."""
    if in_bucket():
        return os.path.ismount(BUCKET())
    r = _root()
    try:
        return not r or (Path(r["path"]) / ROOT_MARK).read_text() == r["mark"]
    except OSError:
        return False


def gone(path):
    """Call before a file or folder in the bucket is deleted or renamed. If it was still on its way there, the copy that was being
    sent can appear after all, so bucket.sweep looks again later."""
    path = Path(path)
    if BUCKET() in path.parents:
        files = [path] if not path.is_dir() else [Path(d) / f for d, _, names in os.walk(path) for f in names]
        with tx():
            db().executemany("INSERT OR REPLACE INTO gone(path,at) VALUES(?,unixepoch())", [(str(f),) for f in files])


def find_files(root, unread=None, pictures=False):
    """Videos below a folder, and photos if they are wanted. Folders that could not be listed are added to `unread`."""
    wanted = config.MEDIA_EXT if pictures else config.VIDEO_EXT
    for d, dirs, files in os.walk(root, onerror=lambda e: unread is not None and unread.append(e.filename)):
        dirs[:] = sorted(x for x in dirs if not x.startswith("."))
        names = set(files)
        for f in sorted(files):
            stem, ext = os.path.splitext(f)
            if ext.lower() not in wanted or f.startswith("."):
                continue
            # leftovers of the old pipeline: the original next to them is what we index
            if stem.endswith("_reencoded") and any(stem[:-10] + e in names for e in config.VIDEO_EXT):
                continue
            yield Path(d) / f


def scan(folder_id, forget=True, user_id=None, calm=0):
    """Add new files, forget missing ones, and follow files that were moved or renamed outside the app. Without a folder this
    looks through a person's own uploads. Without `forget`, missing files are only marked. Files changed in the last `calm` seconds
    may still be arriving, so they are left for the next time. Returns counts."""
    if folder_id is None:
        f = dict(path=str(uploads(user_id)), opts="{}", user_id=user_id, connection_id=None)
    else:
        f = one("SELECT * FROM folders WHERE id=?", folder_id)
    root, opts = Path(f["path"]), options(json.loads(f["opts"]))
    if f["connection_id"] and not os.path.ismount(root):
        raise FileNotFoundError("This network folder is not connected")
    if not root.is_dir():
        raise FileNotFoundError(f"{root} is not available")
    known = {r["path"]: r for r in rows("SELECT id,path,size,mtime,name,missing FROM videos WHERE folder_id IS ? AND user_id=?", folder_id, f["user_id"]) if nowhere(f["user_id"]) not in Path(r["path"]).parents}
    unread = []
    files, added, failed = list(find_files(root, unread, folder_id is None or opts["photos"])), 0, []
    found = {str(p) for p in files}
    if folder_id and known and not found:
        raise FileNotFoundError(f"{root} is empty. If it is on a drive that is not connected, connect it and scan again. "
                                "To stop using this folder, unlink it.")
    new = [p for p in files if str(p) not in known and not one("SELECT 1 FROM videos WHERE path=?", str(p))]
    gone = {p: r for p, r in known.items() if p not in found and not any(p.startswith(str(d) + os.sep) for d in unread)}
    followed = _follow(root, new, gone)
    new = [p for p in new if p not in followed]
    fresh = [p for p in new if calm and abs(time.time() - os.stat(p).st_mtime) < calm]
    new = [p for p in new if p not in fresh]
    with ThreadPoolExecutor(8) as pool:
        probes = [(p, pool.submit(media.probe, p)) for p in new]
        for p, info in probes:
            try:
                add_video(f["user_id"], p, opts, folder_id, collection_of(root, p), info=info.result())
                added += 1
            except Exception as e:
                failed.append(f"{p.name}: {e}")
    for r in gone.values():
        run("DELETE FROM videos WHERE id=?" if forget or photos.is_photo(r["path"]) and os.path.exists(r["path"]) else "UPDATE videos SET missing=1 WHERE id=?", r["id"])
    if any(r["missing"] and p not in gone for p, r in known.items()):
        run("UPDATE videos SET missing=0 WHERE missing=1 AND id IN(SELECT value FROM json_each(?))", json.dumps([r["id"] for p, r in known.items() if p not in gone]))
    return dict(added=added, removed=len(gone) if forget else 0, moved=len(followed), failed=failed, total=len(found), **(dict(fresh=len(fresh)) if calm else {}))


def collection_of(root, path):
    rel = Path(path).relative_to(root).parent.as_posix()
    return "" if rel == "." else rel


def _follow(root, new, gone):
    """A new file with the exact size and time of one that has gone is that file somewhere else: keep its index and its clips.
    Takes what it finds out of `gone`."""
    if not new or not gone:
        return set()
    size, mark = {}, lambda s, t: (s, round(t))
    for p in new:
        st = os.stat(p)
        size.setdefault(mark(st.st_size, st.st_mtime), []).append(p)
    lost = {}
    for p, r in gone.items():
        lost.setdefault(mark(r["size"], r["mtime"]), []).append((p, r))
    done = set()
    for k, olds in lost.items():
        if len(olds) == 1 and len(size.get(k, ())) == 1:  # anything less certain is treated as a new file
            (old, r), p = olds[0], size[k][0]
            run("UPDATE videos SET path=?,collection=?,name=? WHERE id=?", str(p), collection_of(root, p),
                p.stem if r["name"] == Path(old).stem else r["name"], r["id"])
            gone.pop(old)
            done.add(p)
    return done


def second_copy(src):
    """Raise if the compressed file could not take this one's place. Windows drives ignore case, so a differently capitalised name
    can still be the same file."""
    dst = Path(src).with_suffix(".mkv")
    if dst != src and any(x.name.lower() == dst.name.lower() for x in dst.parent.iterdir()):
        raise RuntimeError(f"{dst.name} already exists beside it, so this is probably a second copy; left as it is")


def swap(v, tmp):
    """Put a compressed copy in the place of a video, and update what is known about it."""
    src = Path(v["path"])
    dst, new = src.with_suffix(".mkv"), media.probe(tmp)
    second_copy(src)
    if os.stat(src).st_size != v["size"]:
        raise RuntimeError("The file was modified during processing and has not been replaced")
    try:
        os.replace(tmp, dst)
    except OSError as e:
        if e.errno != errno.EXDEV:
            raise
        near = dst.with_name(f".{src.stem}.{os.urandom(4).hex()}.kirinuki-tmp.mkv")
        try:
            with open(tmp, "rb") as a, open(near, "wb") as b:
                shutil.copyfileobj(a, b, 4 << 20)
                b.flush()
                os.fsync(b.fileno())
            if near.stat().st_size != new["size"]:
                raise RuntimeError("The copy differs in size, so the original was kept")
            os.replace(near, dst)
        finally:
            near.unlink(missing_ok=True)
    if dst != src:
        gone(src)
        src.unlink()
    st = os.stat(dst)
    run("UPDATE videos SET path=?,size=?,mtime=?,codec=?,info=? WHERE id=?", str(dst), st.st_size, st.st_mtime, new["codec"], json.dumps(new), v["id"])


def save_visual(video_id, r, quick=False):
    with tx():
        run("INSERT OR REPLACE INTO visual VALUES(?,?,?,?,?,?)", video_id, r["shots"].tobytes(), r["times"].tobytes(),
            r["shot_id"].tobytes(), r["codes"].tobytes(), models.space() + " quick" * quick)
        run("UPDATE videos SET visual_at=? WHERE id=?", time.time(), video_id)  # tells search to read it again


def renew():
    """Index again what was made with a network this version does not use. Its vectors cannot be compared with new ones."""
    old = rows("SELECT v.id,f.opts FROM visual x JOIN videos v ON v.id=x.video_id LEFT JOIN folders f ON f.id=v.folder_id "
               "WHERE v.visual_at IS NOT NULL AND x.model NOT LIKE ?", models.space() + "%")
    for r in old:
        run("UPDATE videos SET visual_at=NULL WHERE id=?", r["id"])
        enqueue(r["id"], {**options(json.loads(r["opts"] or "{}")), "visual": True}, ("glance", "visual"))
    return len(old)


def save_lines(video_id, source, lines):
    with tx():
        run("DELETE FROM lines WHERE video_id=? AND source=?", video_id, source)
        db().executemany("INSERT INTO lines(video_id,start,end,text,source,lang) VALUES(?,?,?,?,?,?)",
                         [(video_id, a, b, t, source, lang) for a, b, t, lang in lines])
