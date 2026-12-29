"""Bins: clips somebody has set aside, to trim, download together or send to Premiere."""
from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from . import agent, auth, editors, exports
from .db import one, rows, run, tx

api = APIRouter(prefix="/api/bins")
Helper = Depends(auth.helper)
MOST = 500


class Clip(BaseModel):
    video_id: int
    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(gt=0, allow_inf_nan=False)
    time: float | None = Field(None, ge=0, allow_inf_nan=False)  # the picture that stands for it
    note: str = Field("", max_length=500)


def _bin(bid, u):
    b = one("SELECT * FROM bins WHERE id=? AND user_id=?", bid, u["id"])
    if not b:
        raise HTTPException(404, "Bin not found")
    return b


def _range(v, start, end):
    end = min(end, v["duration"])
    if not 0 <= start < end or end - start > 600:
        raise HTTPException(400, "A clip must be within the video and no longer than 10 minutes")
    return start, end


def _named(name):
    name = name.strip()[:80]
    if not name:
        raise HTTPException(400, "Enter a bin name")
    return name


def feedback(bid):
    """What reviewers have said about the clips of a bin, for its owner."""
    return rows("SELECT n.id,n.clip_id,n.name,n.at,n.text,n.verdict,n.created FROM review_notes n JOIN reviews r ON r.id=n.review_id WHERE r.bin_id=? ORDER BY n.created,n.id", bid)


@api.get("")
def every(u=Helper):
    return rows("SELECT b.id,b.name,b.created,count(c.id) clips,coalesce(sum(c.end-c.start),0) seconds,"
                "(SELECT video_id FROM bin_clips WHERE bin_id=b.id ORDER BY place LIMIT 1) cover,"
                "(SELECT coalesce(time,(start+end)/2) FROM bin_clips WHERE bin_id=b.id ORDER BY place LIMIT 1) cover_at "
                "FROM bins b LEFT JOIN bin_clips c ON c.bin_id=b.id WHERE b.user_id=? GROUP BY b.id ORDER BY b.created DESC, b.id DESC", u["id"])


@api.post("")
def make(name: str = Body(embed=True), u=Helper):
    if one("SELECT count(*) n FROM bins WHERE user_id=?", u["id"])["n"] >= 500:
        raise HTTPException(400, "You can have up to 500 bins")
    return dict(id=run("INSERT INTO bins(user_id,name) VALUES(?,?)", u["id"], _named(name)).lastrowid)


@api.patch("/{bid}")
def rename(bid: int, name: str = Body(embed=True), u=Helper):
    _bin(bid, u)
    run("UPDATE bins SET name=? WHERE id=?", _named(name), bid)


@api.delete("/{bid}")
def drop(bid: int, u=Helper):
    _bin(bid, u)
    run("DELETE FROM bins WHERE id=?", bid)


@api.get("/{bid}")
def contents(bid: int, u=Helper):
    b = _bin(bid, u)
    return dict(id=bid, name=b["name"], feedback=feedback(bid), clips=rows(
        "SELECT c.id,c.video_id,c.start,c.end,coalesce(c.time,(c.start+c.end)/2) time,c.note,v.name,v.collection,v.duration FROM bin_clips c JOIN videos v ON v.id=c.video_id "
        "WHERE bin_id=? ORDER BY place, c.id", bid))


@api.post("/{bid}/clips")
def add(bid: int, picks: list[Clip] = Body(embed=True, alias="clips", max_length=200), u=Helper):
    _bin(bid, u)
    new = [(p, *_range(agent.video(p.video_id, u), p.start, p.end)) for p in picks]
    added = 0
    with tx():
        n = one("SELECT count(*) n, coalesce(max(place),0) last FROM bin_clips WHERE bin_id=?", bid)
        if n["n"] + len(new) > MOST:
            raise HTTPException(400, f"A bin holds up to {MOST} clips")
        for p, a, b in new:
            if not one("SELECT 1 FROM bin_clips WHERE bin_id=? AND video_id=? AND abs(start-?)<0.05 AND abs(end-?)<0.05", bid, p.video_id, a, b):
                added += 1
                run("INSERT INTO bin_clips(bin_id,video_id,start,end,time,note,place) VALUES(?,?,?,?,?,?,?)", bid, p.video_id, a, b,
                    p.time if p.time is not None and a <= p.time <= b else None, p.note,
                    n["last"] + added)
    return dict(added=added)


@api.patch("/{bid}/clips/{cid}")
def change(bid: int, cid: int, start: float | None = Body(None), end: float | None = Body(None), note: str | None = Body(None), u=Helper):
    _bin(bid, u)
    c = one("SELECT * FROM bin_clips WHERE id=? AND bin_id=?", cid, bid)
    if not c:
        raise HTTPException(404, "Clip not found")
    a, b = _range(agent.video(c["video_id"], u), c["start"] if start is None else start, c["end"] if end is None else end)
    run("UPDATE bin_clips SET start=?,end=?,time=CASE WHEN time BETWEEN ? AND ? THEN time END,note=? WHERE id=?", a, b, a, b, c["note"] if note is None else note[:500], cid)


@api.put("/{bid}/order")
def order(bid: int, ids: list[int] = Body(embed=True), u=Helper):
    _bin(bid, u)
    with tx():
        for n, cid in enumerate(ids[:MOST], 1):
            run("UPDATE bin_clips SET place=? WHERE id=? AND bin_id=?", n, cid, bid)


@api.delete("/{bid}/clips/{cid}")
def take_out(bid: int, cid: int, u=Helper):
    _bin(bid, u)
    run("DELETE FROM bin_clips WHERE id=? AND bin_id=?", cid, bid)


@api.get("/{bid}/zip")
def download(bid: int, format: str = "mp4", height: int = 1080, quality: int = 21, handles: float = Query(1, ge=0, le=10), to: str = "", u=Helper):
    """Every clip in one file, in order. Clips are already compressed, so the archive only stores them. With `to`, an editing program, they
    are full size with spare seconds on both sides, and come with a file that lays them out there."""
    b = contents(bid, u)
    if to or format in ("timeline", "timeline-prores"):  # the second is how older versions asked
        picks = [agent.Pick(video_id=c["video_id"], start=c["start"], end=c["end"], note=c["note"]) for c in b["clips"]]
        return editors.bundle(u, picks, b["name"], to or "resolve", {"timeline": "h264", "timeline-prores": "prores"}.get(format, format), handles)
    picks = [agent.Pick(video_id=c["video_id"], start=c["start"], end=c["end"], note=c["note"]) for c in b["clips"]]
    how = exports.How(format=format, height=max(0, min(height, 2160)), quality=min(45, max(10, quality)))
    return exports.as_zip(picks, how, exports.PATTERN, "", b["name"], u)
