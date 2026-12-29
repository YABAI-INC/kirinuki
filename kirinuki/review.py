"""Showing a bin to people without an account: a link to watch its clips, comment on them, and approve or reject them."""
import hashlib
import hmac
import secrets
import time
from urllib.parse import quote

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse

from . import auth, clips, config, exports, local, ops
from .bins import _bin
from .db import one, rows, run, tx

api = APIRouter(prefix="/api")
User = Depends(auth.current)
MOST = 2000  # comments and verdicts per link
_writes, _guesses = ops.Limiter(60, 600), ops.Limiter(10, 300)


# ---- for the owner
def _base(request):
    """An address that others can open, if there is one: with `local`, only the network address does."""
    if config.URL or not local.ON:
        return auth.base_url(request), True
    where = local.addresses() if local.second.port else []
    return (f"http://{where[0]}:{local.second.port}", True) if where else (auth.base_url(request), False)


@api.get("/bins/{bid}/reviews")
def every(bid: int, request: Request, u=User):
    _bin(bid, u)
    base, reachable = _base(request)
    return dict(reachable=reachable, local=local.ON, links=[dict(r, url=f"{base}/#/review/{r.pop('token')}", password=bool(r.pop("pw")), over=bool(r["expires"] and r["expires"] < time.time())) for r in rows(
        "SELECT r.*,(SELECT count(*) FROM review_notes n WHERE n.review_id=r.id) said FROM reviews r WHERE bin_id=? ORDER BY id DESC", bid)])


@api.post("/bins/{bid}/reviews")
def make(bid: int, days: float | None = Body(14, gt=0, le=3650), password: str = Body("", max_length=200), download: bool = Body(False), comments: bool = Body(True),
         details: bool = Body(True), title: str = Body("", max_length=80), u=User):
    """`days`: None never ends. `details`: also show the names of the videos and the notes in the bin."""
    b = _bin(bid, u)
    if one("SELECT count(*) n FROM reviews WHERE bin_id=?", bid)["n"] >= 50:
        raise HTTPException(400, "A bin can have up to 50 links")
    run("INSERT INTO reviews(bin_id,token,title,pw,expires,download,comments,details) VALUES(?,?,?,?,?,?,?,?)", bid, secrets.token_urlsafe(24), title.strip(),
        auth.hashed(password) if password else "", time.time() + days * 86400 if days else None, download, comments, details)
    ops.record(u, "Shared a bin for review", b["name"])


@api.delete("/bins/{bid}/reviews/{rid}")
def end(bid: int, rid: int, u=User):
    _bin(bid, u)
    run("DELETE FROM reviews WHERE id=? AND bin_id=?", rid, bid)


@api.delete("/bins/{bid}/feedback/{nid}")
def forget(bid: int, nid: int, u=User):
    _bin(bid, u)
    run("DELETE FROM review_notes WHERE id=? AND review_id IN(SELECT id FROM reviews WHERE bin_id=?)", nid, bid)


# ---- for whoever has the link
def _pass(r):
    """What the browser keeps once the password was right. It cannot be worked out from the link alone, and ends when the password changes."""
    return hashlib.sha256(f"{r['token']}|{r['pw']}".encode()).hexdigest()


def _open(token):
    r = one("SELECT r.*,b.name,b.user_id FROM reviews r JOIN bins b ON b.id=r.bin_id JOIN users u ON u.id=b.user_id WHERE r.token=? AND u.active=1 AND u.waiting=0", token)
    if not r or r["expires"] and r["expires"] < time.time():
        raise HTTPException(404, "This link has expired. Request a new one.")
    return r


def _in(token: str, request: Request):
    r = _open(token)
    if r["pw"] and not hmac.compare_digest(request.cookies.get(f"kirinuki_review_{r['id']}", ""), _pass(r)):
        raise HTTPException(401, "This link is password-protected")
    return r


In = Depends(_in)


def _clip(r, cid):
    c = one("SELECT c.*,coalesce(c.time,(c.start+c.end)/2) at FROM bin_clips c WHERE c.id=? AND c.bin_id=?", cid, r["bin_id"])
    if not c:
        raise HTTPException(404, "This clip has been removed from the bin")
    return c, one("SELECT * FROM videos WHERE id=? AND user_id=?", c["video_id"], r["user_id"])


@api.post("/review/{token}/unlock")
def unlock(token: str, request: Request, response: Response, password: str = Body(embed=True, max_length=200)):
    r, key = _open(token), (token, auth.address(request))
    if _guesses.full(key):
        raise HTTPException(429, "Too many attempts. Try again in a few minutes.")
    if r["pw"] and not auth.matches(r["pw"], password):
        _guesses.add(key)
        raise HTTPException(403, "Incorrect password")
    response.set_cookie(f"kirinuki_review_{r['id']}", _pass(r), max_age=30 * 86400, httponly=True, samesite="lax", secure=auth.base_url(request).startswith("https:"), path="/api/review")


@api.get("/review/{token}")
def look(token: str, visitor: str = "", r=In):
    if time.time() - (r["seen"] or 0) > 60:
        run("UPDATE reviews SET seen=? WHERE id=?", time.time(), r["id"])
    me = auth.digest(visitor)
    every = rows("SELECT c.id,c.end-c.start seconds,c.note,v.name,v.codec='photo' photo FROM bin_clips c JOIN videos v ON v.id=c.video_id WHERE c.bin_id=? ORDER BY place,c.id", r["bin_id"])
    if not r["details"]:
        every = [dict(c, name="", note="") for c in every]
    return dict(title=r["title"] or r["name"], download=bool(r["download"]), comments=bool(r["comments"]), expires=r["expires"], clips=every, notes=[
        dict(n, mine=n.pop("visitor") == me) for n in rows("SELECT id,clip_id,visitor,name,at,text,verdict,created FROM review_notes WHERE review_id=? ORDER BY created,id", r["id"])])


@api.get("/review/{token}/thumb/{cid}")
def thumb(cid: int, r=In):
    c, v = _clip(r, cid)
    try:
        return FileResponse(clips.thumb(v, c["at"], 480), headers={"Cache-Control": "private, max-age=3600"})
    except RuntimeError:
        raise HTTPException(409, "The source file of this clip is not available")


@api.get("/review/{token}/clip/{cid}")
def watch(cid: int, download: bool = False, r=In):
    """Always the same two sizes, so that a link cannot be used to keep the server busy."""
    c, v = _clip(r, cid)
    if download and not r["download"]:
        raise HTTPException(403, "Downloading is turned off for this link")
    try:
        f = clips.clip(v, c["start"], c["end"], "mp4", 1080 if download else 720)
    except RuntimeError:
        raise HTTPException(409, "The source file of this clip is not available")
    head = {"Cache-Control": "private, max-age=3600"}
    if download:
        n = one("SELECT count(*) n FROM bin_clips WHERE bin_id=? AND (place,id)<=(?,?)", r["bin_id"], c["place"], c["id"])["n"]
        head["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(f'{n:02d} ' + (exports.named('{name}', v, c['start'], c['end']) if r['details'] else 'clip'))}.mp4"
    return FileResponse(f, media_type="video/mp4", headers=head)


@api.post("/review/{token}/notes")
def say(request: Request, clip: int = Body(), name: str = Body(max_length=40), visitor: str = Body(min_length=16, max_length=80), text: str = Body("", max_length=1000),
        at: float | None = Body(None, ge=0, le=600, allow_inf_nan=False), verdict: str = Body("", pattern="^(yes|no|)$"), clear: bool = Body(False), r=In):
    """A comment, or a verdict. Each visitor has one verdict per clip; `clear` takes it back."""
    if not r["comments"]:
        raise HTTPException(403, "Comments are turned off for this link")
    key, me, name, text = auth.address(request), auth.digest(visitor), name.strip(), text.strip()
    if _writes.full(key):
        raise HTTPException(429, "Too many comments in a short time. Try again in a few minutes.")
    if not name:
        raise HTTPException(400, "Enter your name first")
    if not (text or verdict or clear):
        raise HTTPException(400, "Enter a comment")
    _clip(r, clip)
    _writes.add(key)
    with tx():
        if verdict or clear:
            run("DELETE FROM review_notes WHERE review_id=? AND clip_id=? AND visitor=? AND verdict<>''", r["id"], clip, me)
        if one("SELECT count(*) n FROM review_notes WHERE review_id=?", r["id"])["n"] >= MOST:
            raise HTTPException(400, "This link has reached its comment limit")
        if not clear:
            run("INSERT INTO review_notes(review_id,clip_id,visitor,name,at,text,verdict) VALUES(?,?,?,?,?,?,?)", r["id"], clip, me, name, None if verdict else at, text, verdict)


@api.delete("/review/{token}/notes/{nid}")
def unsay(nid: int, visitor: str = "", r=In):
    if not run("DELETE FROM review_notes WHERE id=? AND review_id=? AND visitor=?", nid, r["id"], auth.digest(visitor)).rowcount:
        raise HTTPException(404, "Only the author can delete this comment")
