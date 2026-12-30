"""Settings an admin can change while the app runs, kept in the database."""
import json

from .db import one, run

# name: (default, check). The check returns the cleaned value or raises ValueError.
def _among(*names):
    def check(v):
        if v not in names:
            raise ValueError(f"Choose one of: {', '.join(names)}")
        return v
    return check


def _number(lo, hi, kind=float):
    def check(v):
        v = kind(v)
        if not lo <= v <= hi:
            raise ValueError(f"Must be between {lo} and {hi}")
        return v
    return check


def _text(v):
    v = str(v).strip()
    if len(v) > 200 or any(ord(c) < 32 for c in v):
        raise ValueError("Up to 200 characters on one line")
    return v


def _instances(v):
    out = []
    for x in list(v)[:100]:
        url = _text(x["url"])
        if not url.startswith(("http://", "https://")):
            raise ValueError("Invalid address")
        out.append(dict(name=_text(x.get("name") or url.split("://")[1].rstrip("/")), url=url.rstrip("/")))
    return out


KNOWN = dict(
    signup=("open", _among("open", "invite", "off")),
    quota_gb=(20.0, _number(0, 1e6)),        # uploads per person; admins have no limit
    backups=(True, bool),                    # one a day; before an upgrade there is always one
    keep_backups=(7, _number(1, 90, int)),
    scan_hours=(0, _number(0, 168, int)),    # look for new files in linked folders; 0 is never
    quick_first=(True, bool),                # without a graphics card: a rough index at once, the full one after
    engine=("", _among("", "large", "small")),  # which networks search, see models.py; empty until the hardware is known
    paused=(False, bool),
    work_here=(True, bool),                  # off when other machines do all the work
    compress_uploads=(True, bool),           # unless somebody who can choose says otherwise
    user_compress=(False, bool),             # people who are not admins can choose too; otherwise they are only told
    compress_modern=(False, bool),           # also videos that are HEVC or AV1 already
    compress_quality=(26, _number(16, 40, int)),
    compress_speed=("fast", _among("fast", "best")),
    user_encoder=(False, bool),              # people who are not admins can choose the quality and speed of the encoder
    lanes=(1, _number(1, 3, int)),           # heavy tasks a machine with a graphics card does at the same time, see jobs.lanes()
    operator=("", _text),                    # who runs this service, for the terms and the privacy notice
    contact=("", _text),
    country=("", _text),
    open=(False, bool),                      # the owner of a copy on their own computer has not chosen a password yet
    share=(False, bool),                     # that copy can be reached from the network
    stay=(False, bool),                      # and keeps running when its window is closed
    updates=(False, bool),                   # ask GitHub once a day for newer versions, see news.py
    news=({}, dict),                         # and what it said
    instances=([], _instances),              # other computers' Kirinuki that its owner uses
    need_email=(True, bool),                 # to make an account. Without one, only an admin can reset a password
    storage=("near", _among("off", "cloud", "public", "near", "any")),  # what people who are not admins may connect to, see storage.near()
)


def get(name):
    r = one("SELECT value FROM settings WHERE key=?", name)
    return json.loads(r["value"]) if r else KNOWN[name][0]


def put(name, value):
    if name not in KNOWN:
        raise ValueError(f"There is no setting called {name}")
    run("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", name,
        json.dumps(KNOWN[name][1](value)))


def everything():
    return {k: get(k) for k in KNOWN}
