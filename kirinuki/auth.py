"""Who is asking: passwords, sessions, one-time links, and keys for programs that act for a person."""
import hashlib
import ipaddress
import json
import re
import secrets
import threading
import time

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from fastapi import Cookie, Depends, Header, HTTPException, Request

from . import config
from .db import one, rows, run, tx
from .ops import Limiter

_ph = PasswordHasher()
_dummy = _ph.hash("x")
_hashing = threading.Semaphore(4)  # each takes 64 MB, so a flood of attempts must not run all at once
TTL = 30 * 86400
COOKIE = "kirinuki_session"
# Guessing is slowed per person and address. The third limit stops one address trying many names, and the second one a name
# being tried from many addresses; it is high, so strangers cannot easily lock a person out.
_pair, _name, _address = Limiter(10, 300), Limiter(100, 300), Limiter(50, 300)


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def address(request: Request):
    return request.client.host if request.client else ""


def _gateway():
    """The router, or in Docker and WSL the computer around us. Visitors from anywhere can seem to come from there."""
    try:
        with open("/proc/net/route") as f:
            return {str(ipaddress.ip_address(int(x[2], 16).to_bytes(4, "little"))) for x in map(str.split, list(f)[1:]) if x[1] == "00000000"}
    except (OSError, ValueError, IndexError):
        return set()


def near(request: Request):
    """Whether a visitor is certainly on the server's own network: every address the request came through is a private one. When in
    doubt they are not: a tunnel or web server on this computer hides where people really are, unless it says so."""
    came = [address(request), *(x for h in ("x-forwarded-for", "x-real-ip", "cf-connecting-ip", "true-client-ip") for v in request.headers.getlist(h) for x in v.split(","))]
    if any(h in request.headers for h in ("forwarded", "via")) and len(came) == 1:
        return False
    try:
        at = [ipaddress.ip_address(x.strip().split("%")[0]) for x in came]
    except ValueError:
        return False
    at = [getattr(a, "ipv4_mapped", None) or a for a in at]
    return all(home(a) for a in at) and not {str(a) for a in at} & _gateway()


def home(a):
    """An address of a home or office network, and not this computer itself or one with a special meaning"""
    return a.is_private and not (a.is_loopback or a.is_link_local or a.is_multicast or a.is_unspecified or a.is_reserved)


# ---- people
def _good_password(password, name=""):
    if len(password) < 8:
        raise HTTPException(400, "Password must be at least 8 characters")
    if len(password) > 200:
        raise HTTPException(400, "Password can be up to 200 characters")
    if password.lower() in {"password", "12345678", "123456789", "qwertyuiop", "kirinuki", name.lower()}:
        raise HTTPException(400, "This password is too common")
    with _hashing:
        return _ph.hash(password)


def hashed(password):
    with _hashing:
        return _ph.hash(password)


def matches(kept, password):
    try:
        with _hashing:
            return _ph.verify(kept, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def clean_email(email):
    email = (email or "").strip()
    if email and (len(email) > 200 or not re.fullmatch(r"[^\s@<>,;]+@[^\s@<>,;]+\.[^\s@<>,;]+", email)):
        raise HTTPException(400, "Invalid email address")
    return email or None


def clean_name(name):
    name = name.strip()
    if not 1 <= len(name) <= 40 or re.search(r"[\x00-\x1f\x7f]", name):
        raise HTTPException(400, "Name must be 1-40 characters")
    if "@" in name:  # people can sign in with their email, so a name must not look like somebody else's
        raise HTTPException(400, "A name cannot contain @")
    return name


def create_user(name, password, admin=False, email=None, first=False, waiting=False):
    """`first`: only if there is nobody yet. `waiting`: cannot do anything until the email is confirmed."""
    name, email = clean_name(name), clean_email(email)
    pw = _good_password(password, name)
    with tx():
        if first and one("SELECT 1 FROM users"):
            raise HTTPException(409, "This app has already been set up. Sign in instead.")
        if one("SELECT 1 FROM users WHERE name=?", name):
            raise HTTPException(409, "This name is already in use")
        return run("INSERT INTO users(name,pw,admin,email,waiting) VALUES(?,?,?,?,?)", name, pw, int(admin), email, int(waiting)).lastrowid


def check(name, password, ip=""):
    """`name` can also be the person's confirmed email address."""
    key = name.lower().strip()[:200]
    if "@" in key:
        r = one("SELECT name FROM users WHERE lower(email)=? AND email_ok=1", key)
        key = r["name"].lower() if r else key
    if _pair.full((key, ip)) or _name.full(key) or _address.full(ip):
        raise HTTPException(429, "Too many attempts. Try again in a few minutes.")
    u = one("SELECT * FROM users WHERE name=?", key)
    try:
        with _hashing:
            _ph.verify(u["pw"] if u else _dummy, password[:1000])
    except (VerifyMismatchError, InvalidHashError):
        u = None
    if u is None:
        for limit, k in ((_pair, (key, ip)), (_name, key), (_address, ip)):
            limit.add(k)
        raise HTTPException(401, "Incorrect user name, email address or password")
    if not u["active"]:
        raise HTTPException(403, "This account is suspended. Contact an administrator.")
    _pair.clear((key, ip))
    return u


def set_password(uid, password):
    """Also signs the person out everywhere and disconnects every linked program."""
    pw = _good_password(password)
    with tx():
        run("UPDATE users SET pw=? WHERE id=?", pw, uid)
        run("DELETE FROM sessions WHERE user_id=?", uid)
        run("DELETE FROM tokens WHERE user_id=?", uid)
        run("DELETE FROM links WHERE user_id=? AND kind='reset'", uid)


# ---- sessions
def open_session(uid, agent="", ip=""):
    token, now = secrets.token_urlsafe(32), time.time()
    run("INSERT INTO sessions(token,user_id,expires,created,seen,agent,ip) VALUES(?,?,?,?,?,?,?)", digest(token), uid, now + TTL,
        now, now, agent[:300], ip)
    run("UPDATE users SET seen=? WHERE id=?", now, uid)
    return token


def logout(token):
    run("DELETE FROM sessions WHERE token=?", digest(token))


def _touch(table, r):
    if time.time() - (r["seen_at"] or 0) > 300:
        run(f"UPDATE {table} SET seen=? WHERE token=?", time.time(), r["token"])
        run("UPDATE users SET seen=? WHERE id=?", time.time(), r["id"])


def _user(r):
    if not r["active"]:
        raise HTTPException(403, "This account is suspended. Contact an administrator.")
    return dict(r)


def arriving(kirinuki_session: str | None = Cookie(None)):
    """Somebody signed in who may not have confirmed their email yet. Only for seeing, correcting and confirming that."""
    r = kirinuki_session and one("SELECT u.*,s.token,s.seen seen_at FROM sessions s JOIN users u ON u.id=s.user_id "
                                 "WHERE token=? AND expires>?", digest(kirinuki_session), time.time())
    if not r:
        raise HTTPException(401, "Sign in first")
    _touch("sessions", r)
    return _user(r)


def current(u=Depends(arriving)):
    if u["waiting"]:
        raise HTTPException(403, "Verify your email address first")
    return u


def admin(u=Depends(current)):
    if not u["admin"]:
        raise HTTPException(403, "Administrator rights are required")
    return u


# ---- keys for programs
def new_token(uid, kind, detail=""):
    """A key for a program: "premiere", "resolve" or "assistant". It replaces the key that program had on the same computer."""
    token = "kn_" + secrets.token_urlsafe(32)
    with tx():
        run("DELETE FROM tokens WHERE user_id=? AND name=? AND detail=?", uid, kind, detail[:80])
        run("INSERT INTO tokens(token,user_id,name,detail) VALUES(?,?,?,?)", digest(token), uid, kind, detail[:80])
    return token


def by_key(key):
    """The person a key belongs to, with `device`, the key's fingerprint, and `kind`. None if it is not valid."""
    r = one("SELECT u.*,t.token,t.seen seen_at,t.token device,t.name kind FROM tokens t JOIN users u ON u.id=t.user_id WHERE token=?",
            digest(key))
    if r:
        _touch("tokens", r)
        return _user(r)


def helper(authorization: str | None = Header(None), kirinuki_session: str | None = Cookie(None)):
    """A signed-in person or a program's key. Only routes that search, look, collect and export accept keys;
    accounts, folders, uploads, deleting videos and compressing never do."""
    if authorization and authorization.startswith("Bearer "):
        u = by_key(authorization[7:])
        if not u:
            raise HTTPException(401, "This key is no longer valid. Connect again from Kirinuki's settings.")
        return u
    return current(arriving(kirinuki_session))


def panel(u=Depends(helper)):
    if u.get("kind") not in ("premiere", "resolve"):
        raise HTTPException(403, "This request is only available to editing application panels")
    return u


# ---- one-time links: kind is invite, reset, verify or device
ALPHABET = "BCDFGHJKLMNPQRSTVWXZ23456789"  # no vowels, so no words, and nothing easily misread


def short(n):
    return "".join(secrets.choice(ALPHABET) for _ in range(n))


def make_link(kind, hours, user_id=None, token=None, **data):
    token = token or secrets.token_urlsafe(24)
    run("INSERT INTO links(token,kind,user_id,data,expires) VALUES(?,?,?,?,?)", digest(token), kind, user_id, json.dumps(data),
        time.time() + hours * 3600)
    return token


def read_link(kind, token):
    r = one("SELECT * FROM links WHERE token=? AND kind=? AND expires>?", digest(token or ""), kind, time.time())
    if not r:
        raise HTTPException(400, "This link has expired or has already been used. Request a new one.")
    return dict(r, data=json.loads(r["data"]))


def use_link(kind, token):
    """Read it and make sure nobody can use it again, even at the same moment."""
    r = read_link(kind, token)
    if not run("DELETE FROM links WHERE token=?", r["token"]).rowcount:
        raise HTTPException(400, "This link has already been used. Request a new one.")
    return r


def base_url(request: Request):
    return config.URL or str(request.base_url).rstrip("/")


def admins():
    return rows("SELECT id FROM users WHERE admin=1 AND active=1 AND waiting=0")
