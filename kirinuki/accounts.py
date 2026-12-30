"""Signing up, signing in, looking after your own account, and linking programs to it."""
import json
import shutil
import sqlite3
import time
from typing import Literal

from fastapi import APIRouter, Body, Cookie, Depends, Header, HTTPException, Request, Response

from . import auth, config, jobs, library, local, ops, search, settings, storage, uploads
from .agent import EDITORS
from .db import one, rows, run
from .ops import Limiter, record

api = APIRouter(prefix="/api")
User, Arriving = Depends(auth.current), Depends(auth.arriving)
_signups, _mails, _codes = Limiter(10, 3600), Limiter(5, 3600), Limiter(20, 600)
LOCAL = ("127.0.0.1", "::1")


def _limit(limiter, key, why="Too many attempts. Try again later."):
    if limiter.full(key):
        raise HTTPException(429, why)
    limiter.add(key)


def _enter(u, request, response):
    token = auth.open_session(u["id"], request.headers.get("user-agent", ""), auth.address(request))
    response.set_cookie(auth.COOKIE, token, max_age=auth.TTL, httponly=True, samesite="strict",
                        secure=auth.base_url(request).startswith("https:"))
    return dict(id=u["id"], name=u["name"], admin=bool(u["admin"]))


def _needs_email():
    return settings.get("need_email") and not local.ON


@api.get("/hello")
def hello():
    """What the sign-in page needs to know."""
    return dict(version=config.VERSION, local=local.ON, need_email=_needs_email(), setup=not one("SELECT 1 FROM users"), signup=settings.get("signup"), mail=bool(config.SMTP),
                quota_gb=settings.get("quota_gb"), compress_uploads=settings.get("compress_uploads"), user_compress=settings.get("user_compress"), compress_modern=settings.get("compress_modern"), bucket=library.in_bucket(), terms=config.TERMS,
                **{k: settings.get(k) for k in ("operator", "contact", "country", "keep_backups", "backups")})


# ---- getting in
@api.post("/signup")
def signup(request: Request, response: Response, name: str = Body(), password: str = Body(), email: str = Body(""),
           invite: str = Body(""), agree: bool = Body(False)):
    """Everybody gives an email address and confirms it before they can do anything. Two people do not have to: the one setting
    up the app on its own computer, and one an admin invited while the app cannot send email."""
    ip, invite = auth.address(request), _plain(invite)
    if not auth.clean_email(email) and _needs_email():
        raise HTTPException(400, "Enter your email address")
    if not agree and not local.ON and one("SELECT 1 FROM users"):
        raise HTTPException(400, "You must accept the terms and the privacy notice")
    if not one("SELECT 1 FROM users"):
        # Otherwise whoever finds a new server first would own it
        if ip not in LOCAL:
            raise HTTPException(403, "This server has not been set up. Complete the setup on the computer that runs it.")
        uid = auth.create_user(name, password, True, email, first=True)
    else:
        mode = settings.get("signup")
        if not invite and mode != "open":
            raise HTTPException(403, "Registration requires an invitation" if mode == "invite" else "Registration is closed")
        _limit(_signups, ip, "Too many new accounts from your address. Try again in an hour.")
        extra = auth.read_link("invite", invite)["data"] if invite else {}
        uid = auth.create_user(name, password, bool(extra.get("admin")), email,
                               waiting=bool(config.SMTP) or not invite)
        if invite:
            try:
                auth.use_link("invite", invite)
            except HTTPException:  # somebody else used it in the same moment
                run("DELETE FROM users WHERE id=?", uid)
                raise
    if agree:
        run("UPDATE users SET terms=?, terms_at=? WHERE id=?", config.TERMS, time.time(), uid)
    u = one("SELECT * FROM users WHERE id=?", uid)
    record(u, "Registered", "with an invitation" if invite else "", ip)
    try:
        _send_check(u, request)
    except HTTPException:  # the account exists; the page that waits for them can send the message later
        pass
    return _enter(u, request, response)


def _plain(code):
    """An invitation as it was made, however it was typed."""
    return "".join(c for c in code.upper() if c.isalnum()) if len(code) < 20 else code


@api.get("/invite/{token}")
def invite(request: Request, token: str):
    _limit(_codes, ("invite", auth.address(request)))
    auth.read_link("invite", _plain(token))
    return dict(ok=True)


@api.post("/login")
def login(request: Request, response: Response, name: str = Body(), password: str = Body()):
    ip = auth.address(request)
    try:
        u = auth.check(name, password, ip)
    except HTTPException as e:
        if e.status_code != 429:
            record(one("SELECT id,name FROM users WHERE name=?", name.strip()), "Failed sign-in", "", ip)
        raise
    record(u, "Signed in", "", ip)
    return _enter(u, request, response)


@api.post("/logout")
def logout(response: Response, kirinuki_session: str | None = Cookie(None)):
    if kirinuki_session:
        auth.logout(kirinuki_session)
    response.delete_cookie(auth.COOKIE)


@api.post("/forgot")
def forgot(request: Request, email: str = Body(embed=True)):
    """Says the same whether or not the address is known, and so does signing up with it."""
    if not config.SMTP:
        raise HTTPException(400, "Email is not configured on this server. Request a reset link from an administrator.")
    ip, email = auth.address(request), auth.clean_email(email)
    _limit(_mails, ip, "Too many requests. Try again in an hour.")
    if email and not _mails.full(email.lower()):
        _mails.add(email.lower())
        for u in rows("SELECT * FROM users WHERE lower(email)=lower(?) AND email_ok=1 AND active=1", email):
            link = f"{auth.base_url(request)}/#/reset/{auth.make_link('reset', 1, u['id'])}"
            ops.mail(u["email"], "Reset your Kirinuki password",
                     f"Hello {u['name']},\n\nUse this link to set a new password. It can be used once and is valid for one hour:\n{link}\n\n"
                     "If you did not request this, ignore this message. Your password has not changed.\n")


@api.post("/reset")
def reset(request: Request, token: str = Body(), password: str = Body()):
    u = one("SELECT * FROM users WHERE id=?", auth.read_link("reset", token)["user_id"])
    auth._good_password(password, u["name"])  # a refused password must not use up the link
    auth.use_link("reset", token)
    auth.set_password(u["id"], password)
    record(u, "Reset password", "", auth.address(request))
    return dict(name=u["name"])


def _send_check(u, request, email=None):
    """Ask the owner of an address, by default the one on the account, to confirm it. Limited per address and per person."""
    email = email or u["email"]
    if not config.SMTP or not email:
        return
    for key in (email.lower(), ("person", u["id"])):
        _limit(_mails, key, "Too many messages. Try again in an hour.")
    other = one("SELECT name FROM users WHERE lower(email)=lower(?) AND email_ok=1 AND id<>?", email, u["id"])
    if other:  # told only to the owner of the address
        ops.mail(email, "You already have a Kirinuki account",
                 f"This email address was entered for a new Kirinuki account, but it already belongs to an existing account: "
                 f"{other['name']}. Sign in or reset your password here:\n{auth.base_url(request)}/#/signin\n\n"
                 "If this was not you, ignore this message.\n")
        return
    run("DELETE FROM links WHERE user_id=? AND kind='verify'", u["id"])  # only the newest link works
    link = f"{auth.base_url(request)}/#/verify/{auth.make_link('verify', 48, u['id'], email=email)}"
    ops.mail(email, "Verify your email address for Kirinuki",
             f"Hello {u['name']},\n\nUse this link to verify your email address. It can be used once and is valid for two days:\n{link}\n\n"
             "If you did not request this, ignore this message.\n")


@api.post("/verify")
def verify(request: Request, token: str = Body(embed=True)):
    r = auth.use_link("verify", token)
    try:
        run("UPDATE users SET email=?, email_ok=1, waiting=0 WHERE id=?", r["data"]["email"], r["user_id"])
    except sqlite3.IntegrityError:
        raise HTTPException(409, "This email address is already in use")
    record(one("SELECT id,name FROM users WHERE id=?", r["user_id"]), "Verified email address", "", auth.address(request))


# ---- your account
def _reader(authorization: str | None = Header(None), kirinuki_session: str | None = Cookie(None)):
    return auth.helper(authorization, None) if authorization else auth.arriving(kirinuki_session)


@api.get("/me")
def me(u=Depends(_reader)):
    used, limit = library.usage(u)
    return dict(id=u["id"], name=u["name"], admin=bool(u["admin"]), email=u["email"], email_ok=bool(u["email_ok"]),
                local=local.ON, waiting=bool(u["waiting"]), mail=bool(config.SMTP), created=u["created"], used=used, quota=limit, defaults=library.as_allowed(dict(library.DEFAULTS), {}, u),
                compress_uploads=settings.get("compress_uploads"), may_compress=library.may_compress(u), may_encode=library.may_encode(u),
                told=bool(u["altered_at"]), agreed=bool(u["admin"]) or local.ON or u["terms"] == config.TERMS, stats=search.stats(u["id"]))


@api.patch("/me")
def edit_me(request: Request, name: str | None = Body(None), email: str | None = Body(None), password: str = Body(""), u=Arriving):
    """The email address can reset the password, so changing it needs the password. The old address stays until the new one is
    confirmed. Returns the address that still has to be, if any."""
    if name is not None and name.strip() != u["name"]:
        name = auth.clean_name(name)
        if one("SELECT 1 FROM users WHERE name=? AND id<>?", name, u["id"]):
            raise HTTPException(409, "This name is already in use")
        run("UPDATE users SET name=? WHERE id=?", name, u["id"])
        u["name"] = name
    if email is not None and auth.clean_email(email) != u["email"]:
        email = auth.clean_email(email)
        if not email:
            raise HTTPException(400, "Enter your email address")
        auth.check(u["name"], password, auth.address(request))
        if config.SMTP:
            _send_check(u, request, email)
        if not config.SMTP or not u["email_ok"]:  # there is no confirmed address to keep
            run("UPDATE users SET email=?, email_ok=0 WHERE id=?", email, u["id"])
        run("DELETE FROM links WHERE user_id=? AND kind='reset'", u["id"])
        record(u, "Changed email address", "", auth.address(request))
        return dict(confirm=email if config.SMTP else None)
    return dict(confirm=None)


@api.post("/me/agree")
def agree(request: Request, to: str = Body(embed=True), u=Arriving):
    """`terms`: the current terms and privacy notice. `altered`: that uploads are compressed and the originals not kept."""
    if to == "terms":
        run("UPDATE users SET terms=?, terms_at=? WHERE id=?", config.TERMS, time.time(), u["id"])
        record(u, "Accepted the terms", config.TERMS, auth.address(request))
    elif to == "altered":
        run("UPDATE users SET altered_at=? WHERE id=?", time.time(), u["id"])
    else:
        raise HTTPException(404)


@api.post("/me/confirm")
def confirm_again(request: Request, u=Arriving):
    if not config.SMTP:
        raise HTTPException(400, "Email is not configured on this server")
    if not u["email_ok"]:
        _send_check(u, request)


@api.post("/password")
def password(request: Request, old: str = Body(), new: str = Body(), u=User):
    auth.check(u["name"], old, auth.address(request))
    auth.set_password(u["id"], new)
    record(u, "Changed password", "", auth.address(request))


@api.get("/me/export")
def export(u=User):
    """Everything stored about a person, except the videos and the picture index made from them."""
    out = dict(account={k: u[k] for k in ("name", "email", "created", "terms", "terms_at")},
               videos=rows("SELECT name,collection,path,duration,size,added FROM videos WHERE user_id=?", u["id"]),
               bins=[dict(name=b["name"], clips=rows("SELECT v.name video,c.start,c.end,c.note FROM bin_clips c JOIN videos v ON v.id=c.video_id "
                                                     "WHERE bin_id=? ORDER BY place", b["id"]))
                     for b in rows("SELECT id,name FROM bins WHERE user_id=?", u["id"])],
               activity=rows("SELECT at,action,detail,ip FROM activity WHERE user_id=?", u["id"]))
    return Response(json.dumps(out, indent=1, ensure_ascii=False), media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="kirinuki-account.json"'})


def delete_account(uid):
    """Everything goes except files in linked folders, which were never the app's."""
    if not library.uploads_ready():
        raise HTTPException(503, "The upload storage is not connected. Try again in a minute.")
    for j in jobs.of_user(uid, "AND status IN('queued','running')"):
        jobs.cancel(j["id"])
    home = library.uploads(uid)
    library.gone(home)
    for r in rows("SELECT id FROM uploads WHERE user_id=?", uid):
        uploads.drop(r["id"])
    storage.forget(uid)
    run("DELETE FROM users WHERE id=?", uid)
    run("UPDATE activity SET user_id=NULL WHERE user_id=?", uid)
    shutil.rmtree(home, ignore_errors=True)
    shutil.rmtree(config.DATA / "cache" / "edit" / str(uid), ignore_errors=True)


@api.post("/me/delete")
def delete_me(request: Request, response: Response, password: str = Body(embed=True), u=Arriving):
    auth.check(u["name"], password, auth.address(request))
    if u["admin"] and len(auth.admins()) == 1:
        raise HTTPException(400, "You are the only administrator. Grant another user administrator rights first.")
    delete_account(u["id"])
    record(None, "Account deleted", u["name"], auth.address(request))
    response.delete_cookie(auth.COOKIE)


# ---- where you are signed in, and what is linked
@api.get("/me/access")
def access(u=User):
    from .agent import relay
    return dict(
        sessions=[dict(s, here=s.pop("token") == u["token"]) for s in rows(
            "SELECT rowid id,token,agent,ip,created,seen FROM sessions WHERE user_id=? AND expires>? ORDER BY seen DESC", u["id"], time.time())],
        programs=[dict(p, online=relay.online(p["token"]), version=relay.version.get(p.pop("token"))) for p in rows(
            "SELECT rowid id,token,name kind,detail,created,seen FROM tokens WHERE user_id=? ORDER BY created DESC", u["id"])],
        activity=rows("SELECT at,action,detail,ip FROM activity WHERE user_id=? ORDER BY id DESC LIMIT 30", u["id"]))


@api.delete("/me/sessions/{sid}")
def end_session(sid: int, u=User):
    run("DELETE FROM sessions WHERE rowid=? AND user_id=?", sid, u["id"])


@api.post("/me/sessions/others")
def end_others(u=User):
    run("DELETE FROM sessions WHERE user_id=? AND token<>?", u["id"], u["token"])


@api.delete("/me/programs/{pid}")
def unlink_program(pid: int, request: Request, u=User):
    if run("DELETE FROM tokens WHERE rowid=? AND user_id=?", pid, u["id"]).rowcount:
        record(u, "Disconnected an application", "", auth.address(request))


@api.post("/me/assistant")
def assistant_key(request: Request, name: str = Body("Assistant", embed=True), u=User):
    """Shown once. Only its fingerprint is stored."""
    key = auth.new_token(u["id"], "assistant", name.strip()[:60] or "Assistant")
    record(u, "Created an API key", name.strip()[:60], auth.address(request))
    return dict(key=key, url=auth.base_url(request) + "/mcp")


# ---- linking a panel in Premiere or Resolve. It shows a short code, and the person confirms that code where they are signed in,
# so a password is never typed into another program.
@api.post("/link/start")
def link_start(request: Request, computer: str = Body("", embed=True), program: Literal["premiere", "resolve"] = Body("premiere", embed=True)):
    _limit(_codes, ("start", auth.address(request)))
    code = auth.short(8)
    return dict(code=f"{code[:4]}-{code[4:]}", secret=auth.make_link("device", 0.25, code=code, computer=computer.strip()[:60], program=program),
                url=f"{auth.base_url(request)}/#/link/{code}", minutes=15)


def _by_code(code, u):
    code = "".join(c for c in code.upper() if c.isalnum())
    _limit(_codes, ("code", u["id"]))
    r = one("SELECT * FROM links WHERE kind='device' AND expires>? AND json_extract(data,'$.code')=?", time.time(), code)
    if not r or r["user_id"]:
        raise HTTPException(404, "The code is invalid or has expired. Select Connect in your editing application to get a new one.")
    return r


@api.get("/link/{code}")
def link_look(code: str, u=User):
    d = json.loads(_by_code(code, u)["data"])
    return dict(computer=d["computer"], program=EDITORS[d.get("program", "premiere")])


@api.post("/link/approve")
def link_approve(request: Request, code: str = Body(embed=True), u=User):
    r = _by_code(code, u)
    if not run("UPDATE links SET user_id=? WHERE token=? AND user_id IS NULL", u["id"], r["token"]).rowcount:
        raise HTTPException(409, "This code has already been used")
    d = json.loads(r["data"])
    record(u, f"Connected {EDITORS[d.get('program', 'premiere')]}", d["computer"], auth.address(request))


@api.post("/link/poll")
def link_poll(secret: str = Body(embed=True)):
    r = auth.read_link("device", secret)
    if not r["user_id"]:
        return dict(ready=False)
    auth.use_link("device", secret)
    u = one("SELECT * FROM users WHERE id=?", r["user_id"])
    return dict(ready=True, name=u["name"], key=auth.new_token(u["id"], r["data"].get("program", "premiere"), r["data"]["computer"] or "Computer"))
