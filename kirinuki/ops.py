"""Keeping the app healthy: log file, backups, email, limits on repeated attempts, and hourly upkeep."""
import logging
import logging.handlers
import smtplib
import sqlite3
import ssl
import threading
import time
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from . import config, settings
from .db import db, rows, run

log = logging.getLogger("kirinuki")


def start_log(name="kirinuki"):
    """Write to data/logs, 5 MB at a time, and to the terminal."""
    if log.handlers:
        return
    folder = config.DATA / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    look = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    for h in (logging.handlers.RotatingFileHandler(folder / f"{name}.log", maxBytes=5_000_000, backupCount=4, encoding="utf-8"),
              logging.StreamHandler()):
        h.setFormatter(look)
        log.addHandler(h)
    log.setLevel(logging.INFO)
    log.propagate = False


def tail(name="kirinuki", lines=300):
    f = config.DATA / "logs" / f"{name}.log"
    if not f.exists():
        return []
    with open(f, "rb") as h:
        h.seek(max(0, f.stat().st_size - 200_000))
        return h.read().decode("utf-8", "replace").splitlines()[-lines:]


def record(u, action, detail="", ip=""):
    """A line in the activity list. `u` is a user row, or None before anybody has signed in."""
    run("INSERT INTO activity(user_id,who,action,detail,ip) VALUES(?,?,?,?,?)", u["id"] if u else None, u["name"] if u else "",
        action, str(detail)[:300], ip)


class Limiter:
    """At most `most` events per `seconds` for each key."""

    def __init__(self, most, seconds):
        self.most, self.seconds, self.seen, self.lock = most, seconds, {}, threading.Lock()

    def _recent(self, key):
        now = time.monotonic()
        return [t for t in self.seen.get(key, ()) if now - t < self.seconds]

    def full(self, key):
        with self.lock:
            return len(self._recent(key)) >= self.most

    def add(self, key):
        with self.lock:
            if len(self.seen) > 10_000:  # forget keys that have gone quiet, so guessing cannot fill memory
                self.seen = {k: r for k in self.seen if (r := self._recent(k))}
            self.seen[key] = self._recent(key) + [time.monotonic()]

    def clear(self, key):
        with self.lock:
            self.seen.pop(key, None)


# ---- email
def mail(to, subject, text):
    """Send in the background, trying again a little later if the mail server does not take it."""
    threading.Thread(target=_deliver, args=(to, subject, text), daemon=True).start()


def _deliver(to, subject, text, waits=(20, 120)):
    for wait in (*waits, None):
        try:
            return _send(to, subject, text)
        except (OSError, smtplib.SMTPException) as e:
            log.error("Email could not be sent%s: %s", "" if wait is None else f", trying again in {wait} s", e)
            if wait is None or isinstance(e, (smtplib.SMTPAuthenticationError, smtplib.SMTPRecipientsRefused)):
                return
            time.sleep(wait)


def _send(to, subject, text):
    u = urlsplit(config.SMTP)
    m = EmailMessage()
    m["To"], m["Subject"] = to, subject
    m["From"] = parse_qs(u.query).get("from", [unquote(u.username or "") or "kirinuki@localhost"])[0]
    m["Date"], m["Message-ID"] = formatdate(), make_msgid(domain=m["From"].rsplit("@", 1)[-1].strip("> "))
    m.set_content(text)
    secure = u.scheme == "smtps"
    kind = smtplib.SMTP_SSL if secure else smtplib.SMTP
    with kind(u.hostname, u.port or (465 if secure else 587), timeout=20,
              **(dict(context=ssl.create_default_context()) if secure else {})) as s:
        if u.username:
            if not secure:
                s.starttls(context=ssl.create_default_context())
            s.login(unquote(u.username), unquote(u.password or ""))
        s.send_message(m)


# ---- backups
def backups():
    folder = config.DATA / "backups"
    return [dict(name=f.name, size=f.stat().st_size, at=f.stat().st_mtime)
            for f in sorted(folder.glob("*.db"), key=lambda f: -f.stat().st_mtime)] if folder.exists() else []


def backup():
    """A checked copy of the database. Videos are not included."""
    folder = config.DATA / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"kirinuki-{time.strftime('%Y%m%d-%H%M%S')}.db"
    tmp = out.with_suffix(".part")
    tmp.unlink(missing_ok=True)
    try:
        db().execute("VACUUM INTO ?", (str(tmp),))
        tmp.chmod(0o600)
        check(tmp)
        tmp.replace(out)
    finally:
        tmp.unlink(missing_ok=True)
    for f in sorted(folder.glob("kirinuki-*.db"))[:-settings.get("keep_backups")]:
        f.unlink()
    log.info("Backed up the database to %s", out.name)
    return out


def check(path):
    """Raise ValueError unless the file is a sound Kirinuki database."""
    try:
        c = sqlite3.connect(f"file:{Path(path).resolve()}?mode=ro", uri=True)
        try:
            good = c.execute("PRAGMA quick_check").fetchone()[0] == "ok" and c.execute("SELECT count(*) FROM users").fetchone()
        finally:
            c.close()
    except sqlite3.Error as e:
        raise ValueError(f"Not a usable backup: {e}")
    if not good:
        raise ValueError("Not a usable backup: the file is damaged")


# ---- upkeep
def tidy():
    now = time.time()
    run("DELETE FROM sessions WHERE expires<?", now)
    run("DELETE FROM links WHERE expires<?", now)
    run("DELETE FROM activity WHERE at<?", now - 180 * 86400)
    if config.SMTP:  # somebody who never confirmed their email has nothing to lose, and frees the name; without email an admin decides
        run("DELETE FROM users WHERE waiting=1 AND created<?", now - 7 * 86400)
    for folder, pattern, age in ((config.DATA / "cache", "tmp-*", 86400),
                                 (config.DATA / "backups", "before-upgrade-*.db", 30 * 86400),  # these hold people's data too, so they do not stay for good
                                 (config.DATA / "cache" / "edit", "*/*", 7 * 86400)):
        for f in folder.glob(pattern) if folder.exists() else ():
            if f.is_file() and now - f.stat().st_mtime > age:
                f.unlink(missing_ok=True)


def upkeep(stop):
    """Runs on its own thread for as long as the app does."""
    import httpx

    from . import bucket, files, jobs, library, news, people, uploads
    scanned = time.time()
    while not stop.wait(60 if settings.get("backups") and not backups() else 600):
        try:
            tidy()
            uploads.tidy()
            files.sweep()
            bucket.sweep()
            for u in rows("SELECT DISTINCT user_id u FROM videos WHERE faces_twice=1"):
                people.again(u["u"])
            made = [b["at"] for b in backups() if b["name"].startswith("kirinuki-")]
            if settings.get("backups") and time.time() - max(made, default=0) > 86400:
                backup()
            try:
                news.daily()
            except (httpx.HTTPError, ValueError) as e:
                log.info("Could not look for a newer version: %s", e)
            hours = settings.get("scan_hours")
            if hours and time.time() - scanned > hours * 3600:
                scanned = time.time()
                for f in rows("SELECT id,path FROM folders"):
                    try:
                        r = library.scan(f["id"], forget=False)  # a drive that is briefly missing must not empty the library
                        if r["added"]:
                            log.info("Found %d new videos in linked folder %d", r["added"], f["id"])
                    except OSError as e:
                        log.warning("Could not look in linked folder %d: %s", f["id"], e)
                jobs.wake()
        except Exception:
            log.exception("Upkeep failed; trying again later")
