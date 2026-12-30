"""Kirinuki from the command line: kirinuki search "a red car at night"

Every command talks to a running Kirinuki, so nothing is loaded twice. On your own computer it finds the one that is running, or starts it
without a window. `kirinuki login https://clips.example.com` uses one elsewhere from then on.

A clip is written VIDEO@START-END, for example 41@357.2-361.9. What one command prints, another one takes, also through a pipe:
    kirinuki search "a red car" --limit 5 | kirinuki export - --to ./clips

Ends with 0 when all is well, 1 when something failed, 2 when the command was not understood, 3 when nothing was found and 4 when Kirinuki
cannot be reached."""
import argparse
import base64
import getpass
import json
import math
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import unquote, urlencode, urlsplit

import httpx

from . import config, system

NOTHING, UNREACHED = 3, 4
PROGRAMS = ("premiere", "resolve", "finalcut", "avid", "other")


class Trouble(Exception):
    def __init__(self, text, code=1):
        super().__init__(text)
        self.code = code


# ---- writing things down
def tidy(s):
    """Release names carry tags in brackets that bury the title."""
    if not re.search(r"\s", s):
        s = re.sub(r"\s(1080p|720p|2160p|BDRip|WEB)\b.*$", "", re.sub(r"[._]", " ", s), flags=re.I)
    return re.sub(r"\s+", " ", re.sub(r"\[[^\]]*\]|\((?:BD|WEB|1080p|720p)[^)]*\)", " ", s, flags=re.I)).strip() or s


def clock(t):
    h, m, s = int(t // 3600), int(t // 60 % 60), t % 60
    return f"{h}:{m:02d}:{s:04.1f}" if h else f"{m}:{s:04.1f}"


def parse(ref):
    m = re.fullmatch(r"\s*(\d+)@([\d.]+)-([\d.]+)\s*", ref)
    if not m or float(m[3]) <= float(m[2]):
        raise ValueError(f"'{ref}' is not a clip. Write VIDEO@START-END in seconds, for example 41@357.2-361.9")
    return int(m[1]), float(m[2]), float(m[3])


def size(b):
    return f"{b / 1e9:.1f} GB" if b > 1e9 else f"{b / 1e6:.0f} MB" if b > 1e6 else f"{b / 1e3:.0f} KB"


# ---- which Kirinuki, and as whom
class Client:
    def __init__(self, server=""):
        self.kept = config.DATA / "command-line.json"
        self.all = {}
        try:
            self.all = json.loads(self.kept.read_text())
        except (OSError, ValueError):
            pass
        self.server = (server or os.environ.get("KIRINUKI_SERVER") or self.all.get("server") or "").rstrip("/")
        self.key, self.near = os.environ.get("KIRINUKI_KEY", ""), not self.server
        self.http = None

    def keep(self, server, cookies, stay=False):
        self.all.setdefault("sessions", {})[server] = cookies
        if stay:
            self.all["server"] = server
        config.DATA.mkdir(parents=True, exist_ok=True)
        with os.fdopen(os.open(self.kept, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            json.dump(self.all, f)

    def open(self, server, cookies=None):
        what = "Windows" if system.WINDOWS else "Mac OS" if system.MAC else "Linux"
        self.http = httpx.Client(base_url=server + "/api", timeout=httpx.Timeout(600, connect=10), trust_env=not self.near,
                                 headers={"x-kirinuki": "1", "user-agent": f"Kirinuki command line ({what})", **({"authorization": f"Bearer {self.key}"} if self.key else {}),
                                          **({"cookie": "; ".join(f"{k}={v}" for k, v in cookies.items())} if cookies else {})})
        return self

    def door(self):
        """Into the Kirinuki of whoever sits here, by the file only they can read"""
        try:
            r = json.loads((config.DATA / "running.json").read_text())
            at = f"http://127.0.0.1:{r['port']}"
            with httpx.Client(base_url=at + "/api", timeout=5, trust_env=False, headers={"x-kirinuki": "1", "user-agent": "Kirinuki command line"}) as c:
                token = c.post("/local/door", headers={"x-kirinuki-door": r["key"]}).raise_for_status().json()["token"]
                got = c.post("/local/enter", json=dict(token=token)).raise_for_status()
                self.keep(at, dict(got.cookies))
                return at
        except (OSError, ValueError, KeyError, httpx.HTTPError):
            return None

    def connect(self):
        if self.http:
            return self
        if self.near:
            server = self.here()
        else:
            server = self.server
        self.server = server
        return self.open(server, self.all.get("sessions", {}).get(server))

    def works(self, server, cookies=None):
        try:
            head = {"cookie": "; ".join(f"{k}={v}" for k, v in cookies.items())} if cookies else {}
            return httpx.get(server + ("/api/me" if cookies else "/api/health"), timeout=5, headers=head, trust_env=False).status_code == 200
        except httpx.HTTPError:
            return False

    def here(self):
        try:
            at = f"http://127.0.0.1:{json.loads((config.DATA / 'running.json').read_text())['port']}"
        except (OSError, ValueError, KeyError):
            at = ""
        if at and (c := self.all.get("sessions", {}).get(at)) and self.works(at, c):
            return at
        if at := self.door():
            return at
        served = f"http://127.0.0.1:{config.PORT}"  # one that people sign in to
        if self.works(served) and (served in self.all.get("sessions", {}) or not (config.ROOT / "installed").exists()):  # an installed one starts its own instead
            return served
        print("Starting Kirinuki", file=sys.stderr)
        with open(os.devnull, "r+b") as none:
            how = dict(creationflags=system.ALONE | 0x00000200) if system.WINDOWS else dict(start_new_session=True)  # it goes on when this command and this window are gone
            subprocess.Popen([sys.executable, "-m", "kirinuki", "open", "--background"], cwd=config.ROOT, stdin=none, stdout=none, stderr=none, **how)
        for _ in range(120):
            time.sleep(.5)
            if at := self.door():
                return at
        raise Trouble("Kirinuki did not start. Open it once and try again.", UNREACHED)

    def ask(self, method, path, raw=False, **kw):
        self.connect()
        try:
            r = self.http.request(method, path, **kw)
        except httpx.TimeoutException:
            raise Trouble("Kirinuki took too long to answer", UNREACHED)
        except httpx.HTTPError as e:
            raise Trouble(f"{self.server} cannot be reached: {e}", UNREACHED)
        if r.status_code == 401:
            raise Trouble(f"Sign in first: kirinuki login {self.server}")
        if r.status_code >= 400:
            raise Trouble(_why(r))
        return r if raw else r.json() if r.content else None

    def fetch(self, method, path, to, **kw):
        """An answer straight into a file: `to`, or the name it comes with if that is a folder."""
        self.connect()
        try:
            with self.http.stream(method, path, **kw) as r:
                if r.status_code >= 400:
                    r.read()
                    raise Trouble(_why(r))
                name = re.search(r"filename\*=[\w-]*''([^;]+)|filename=\"([^\"]+)\"", r.headers.get("content-disposition", ""))
                name = _plain(unquote(name[1] or name[2])) if name else "clip"
                to, k = to / name if to.is_dir() else to, 1
                first = to
                while to.exists():
                    to, k = first.with_name(f"{first.stem} ({k + 1}){first.suffix}"), k + 1
                part = to.with_name(f".{to.name}.part")
                with open(part, "wb") as f:
                    for b in r.iter_bytes(1 << 20):
                        f.write(b)
                part.replace(to)
                return to
        except httpx.HTTPError as e:
            raise Trouble(f"The connection was lost: {e}", UNREACHED)


def _why(r):
    try:
        said = r.json()["detail"]
        return said if isinstance(said, str) else "; ".join(f"{x['loc'][-1]}: {x['msg']}" for x in said)
    except (ValueError, KeyError, TypeError):
        return f"Kirinuki answered with error {r.status_code}"


def _plain(name):
    return re.sub(r'[\x00-\x1f/\\:*?"<>|]', " ", name).strip(" .") or "clip"


# ---- the commands
def _show(a, data, lines):
    """One thing for programs, another for people"""
    if a.json:
        print(json.dumps(data, ensure_ascii=False, indent=None if isinstance(data, list) and len(data) > 50 else 1))
    else:
        for x in lines:
            print(x)


def _videos(c, words="", tag=()):
    w = words.lower().split()
    return [v for v in c.ask("GET", "/videos") if all(x in f"{v['name']} {v['collection']} {v['file']}".lower() for x in w) and set(tag) <= set(v["tags"])]


def _clips(given):
    """From the command, or from what another command printed"""
    out = []
    for g in given:
        text = sys.stdin.read() if g == "-" else None
        if text is not None and text.lstrip()[:1] in "[{" and text.strip():
            out += [(h["video_id"], h["start"], h["end"]) for h in json.loads(text)]
        else:
            out += [parse(x) for x in (re.findall(r"\d+@[\d.]+-[\d.]+", text) if text is not None else [g])]
    if not out:
        raise Trouble("There are no clips to work with", NOTHING)
    return out


def _picks(c, given):
    name = {v["id"]: tidy(v["name"]) for v in c.ask("GET", "/videos")}
    clips = _clips(given)
    if gone := next((v for v, *_ in clips if v not in name), None):
        raise Trouble(f"There is no video {gone}")
    return [dict(video_id=v, start=s, end=e, label=name[v]) for v, s, e in clips]


def search(c, a):
    o = dict(limit=a.limit, visual=not (a.dialogue or a.screen), subtitles=a.dialogue or a.both, speech=a.dialogue or a.both, screen=a.screen or a.both, avoid=a.avoid, per_video=a.per_video, min_len=a.min, max_len=a.max or None, min_score=a.score / 100,
             merge=a.join, mode="phrase" if a.phrase else "smart", sort="time" if a.story else "score", tags=a.tag, kind="photo" if a.photos else "video" if a.videos else "", people_mode="any" if a.any else "all")
    if a.where:
        o["videos"] = [v["id"] for v in _videos(c, a.where)]
        if not o["videos"]:
            raise Trouble(f"No video is called or filed under '{a.where}'", NOTHING)
    if a.person:
        known = c.ask("GET", "/people")
        known = known if isinstance(known, list) else known["people"]
        for n in a.person:
            hit = [p for p in known if p["name"].lower() == n.lower()] or [p for p in known if p["name"] and n.lower() in p["name"].lower()]
            if not hit:
                raise Trouble(f"Nobody is called {n}", NOTHING)
            o.setdefault("people", []).append(hit[0]["id"])
    body = dict(query=" ".join(a.words), options=o)
    if a.like:
        m = re.fullmatch(r"(\d+)@([\d.]+)(?:-([\d.]+))?", a.like)
        if not m:
            raise Trouble("Write --like VIDEO@SECONDS, or a clip", 2)
        body["like"] = dict(video_id=int(m[1]), time=(float(m[2]) + float(m[3] or m[2])) / 2)
    if a.picture:
        try:
            body["picture"] = base64.b64encode(Path(a.picture).read_bytes()).decode()
        except OSError as e:
            raise Trouble(f"{a.picture}: {e.strerror}")
    if not (body["query"] or a.like or a.picture or a.person):
        raise Trouble("Say what to look for", 2)
    hits = c.ask("POST", "/search", json=body)
    _show(a, hits, (f"{h['video_id']}@{h['start']:.1f}-{h['end']:.1f}  {'' if h['match'] is None else format(h['match'], '4.0%')}  {clock(h['start'])}  {tidy(h['name'])}"
                    + ("  \"" + " / ".join(x["text"] for x in h["lines"][:2])[:120].replace("\n", " ") + '"' if h["lines"] else "") for h in hits))
    if a.sheet and hits:
        tiles = [dict(video_id=h["video_id"], time=h["time"], label=str(n)) for n, h in enumerate(hits[:48], 1)]
        Path(a.sheet).write_bytes(c.ask("POST", "/sheet", raw=True, json=dict(tiles=tiles, columns=4 if len(tiles) <= 16 else 6)).content)
        print(f"Pictures of the first {len(tiles)}: {a.sheet}", file=sys.stderr)
    return 0 if hits else NOTHING


def videos(c, a):
    v = _videos(c, " ".join(a.words), a.tag)
    state = lambda x: "missing" if x["missing"] else "ready" if x["visual"] else next((j["status"] for j in x["jobs"].values()), "not indexed")  # noqa: E731
    _show(a, v, (f"{x['id']:>6}  {'photo' if x['codec'] == 'photo' else clock(x['duration']):>9}  {size(x['size'] or 0):>8}  {state(x):<11}  {x['collection'] + '/' if x['collection'] else ''}{tidy(x['name'])}" for x in v))
    return 0 if v else NOTHING


def folders(c, a):
    f = c.ask("GET", "/tree")["roots"]
    _show(a, f, (f"{r['id']:>4}  {r['name']}  {r['path']}{'' if r['online'] else '  (not connected)'}" for r in f))


def add(c, a):
    opts = dict(c.ask("GET", "/me")["defaults"], photos=a.photos, screen=a.screen)
    if a.people:
        opts["people"] = a.people
    if a.speech:
        opts["speech"] = a.speech
    if a.every:
        opts["every"] = a.every
    for p in a.paths:
        p = str(Path(p).expanduser().resolve()) if c.near else p
        if c.near and os.path.isfile(p):
            raise Trouble(f"{p} is a file. Add the folder it is in, or send the file with: kirinuki upload")
        r = c.ask("POST", "/folders", json=dict(path=p, opts=opts))
        print(f"{p}: {r['total']} files, {r['added']} new" + (f", {len(r['failed'])} unreadable" if r["failed"] else ""))
        for x in r["failed"]:
            print(f"  {x}", file=sys.stderr)
    return wait(c, a) if a.wait else 0


def scan(c, a):
    roots = [r for r in c.ask("GET", "/tree")["roots"] if not a.folder or a.folder in (str(r["id"]), r["name"], r["path"])]
    if not roots:
        raise Trouble(f"There is no folder {a.folder}", NOTHING)
    for r in roots:
        if r["online"]:
            x = c.ask("POST", f"/folders/{r['id']}/scan")
            print(f"{r['name']}: " + ("looking" if x.get("task") else f"{x['added']} new, {x['moved']} moved, {x['removed']} gone"))
        else:
            print(f"{r['name']}: not connected")


def upload(c, a):
    opts, sent = {k: v for k, v in c.ask("GET", "/me")["defaults"].items() if not k.startswith("compress")}, 0  # as the server is set
    files = [(f, f.parent.relative_to(p.parent).as_posix() if p.is_dir() else "") for p in map(Path, a.files) for f in (sorted(p.rglob("*")) if p.is_dir() else [p])
             if f.is_file() and (not p.is_dir() or f.suffix.lower() in config.MEDIA_EXT)]
    if not files:
        raise Trouble("There are no videos or photos there", NOTHING)
    from .uploads import fingerprint
    for f, sub in files:
        n = f.stat().st_size
        r = c.ask("POST", "/uploads", json=dict(name=f.name, size=n, collection="/".join(x for x in (a.to, sub) if x), folder=0, opts=opts, mark=fingerprint(f)))
        if r.get("have"):
            print(f"{f.name}: already here")
            continue
        at = r["at"]
        with open(f, "rb") as b:
            while at < n:
                b.seek(at)
                at = c.ask("PATCH", f"/uploads/{r['id']}?at={at}", content=b.read(16 << 20))["at"]
                _progress(f.name, at / n)
        got = c.ask("POST", f"/uploads/{r['id']}/finish")
        _progress()
        print(f"{f.name}: " + ("already here" if got.get("have") else f"video {got['id']}"))
        sent += not got.get("have")
    return wait(c, a) if a.wait and sent else 0


def _progress(what="", part=0.):
    if sys.stderr.isatty():
        print(f"\r\033[K{what[:50]} {part:.0%}" if what else "\r\033[K", end="", file=sys.stderr, flush=True)


def _left(q):
    """How long the queue still needs, in words"""
    m = math.ceil((q.get("left") or 0) / 60)
    return "" if not m else f"{('at least', 'roughly', 'about')[q['known']]} {f'{m // 60} h {m % 60} min' if m >= 60 else f'{m} min'} left"


def wait(c, a):
    while True:
        q = c.ask("GET", "/jobs")
        left, all_ = q["counts"].get("queued", 0) + q["counts"].get("running", 0), sum(q["counts"].values())
        if not left or q["paused"] and not q["counts"].get("running"):
            _progress()
            if left:
                raise Trouble("The queue is paused")
            bad = [j for j in q["jobs"] if j["status"] == "error"]
            for j in bad:
                print(f"{j['name']}: {j['kind']} failed: {j['message']}", file=sys.stderr)
            return 1 if bad else 0
        now = next((j for j in q["jobs"] if j["status"] == "running"), None)
        _progress(f"{all_ - left} of {all_} done" + (f", {_left(q)}" if _left(q) else "") + (f", {tidy(now['name'])}" if now else ""), now["progress"] if now else 0)
        time.sleep(1)


def queue(c, a):
    if a.do:
        c.ask("POST", f"/jobs/{a.do}", json=dict(ids=[]))
    q = c.ask("GET", "/jobs")
    n = q["counts"]
    _show(a, q, [", ".join(f"{n[k]} {t}" for k, t in (("running", "running"), ("queued", "waiting"), ("error", "failed"), ("cancelled", "stopped"), ("done", "done")) if n.get(k)) or "Nothing has been processed yet", *(["Paused"] if q["paused"] else []), *([_left(q).capitalize()] if _left(q) else []),
                 *(f"  {j['status']:<8} {j['kind']:<9} {tidy(j['name'])}{format(j['progress'], ' .0%') if j['status'] == 'running' else ''}{': ' + j['message'] if j['status'] == 'error' else ''}" for j in q["jobs"] if j["status"] in ("running", "queued", "error"))][:40])


def export(c, a):
    to = Path(a.to)
    to.mkdir(parents=True, exist_ok=True)
    known = {v["id"]: v for v in c.ask("GET", "/videos")}
    clips = _clips(a.clips)
    for n, (v, s, e) in enumerate(clips, 1):
        if v not in known:
            raise Trouble(f"There is no video {v}")
        s, e = max(0, s - a.pad), min(known[v]["duration"], e + a.pad)
        main = next((t["index"] for t in known[v]["audio"] if t["default"]), 0)
        how = dict(start=f"{s:.3f}", end=f"{e:.3f}", format=a.format, height=a.height, quality=a.quality, fps=a.fps, loud=a.loud, audio=-1 if a.silent else main if a.audio is None else a.audio - 1, download=True, pattern=a.name.replace("{n}", f"{n:03d}"))
        print(c.fetch("GET", f"/videos/{v}/clip?{urlencode(how)}", to), flush=True)


def timeline(c, a):
    f = c.fetch("POST", "/editors/zip", Path(a.out), json=dict(picks=_picks(c, a.clips), to=a.to, name=a.name, handles=a.handles, format=a.format))
    print(f)


def place(c, a):
    r = c.ask("POST", "/premiere/place", json=dict(picks=_picks(c, a.clips), at=a.at, mode=a.mode, handles=a.handles, format=a.format or "h264", **({"editor": a.to} if a.to else {})))
    print(f"Placed {len(r['placed'])} clips on {r['track']}" if r["placed"] else "Added to the Kirinuki bin in your project")


def frame(c, a):
    m = re.fullmatch(r"(\d+)@([\d.]+)(?:-([\d.]+))?", a.at)
    if not m:
        raise Trouble("Write VIDEO@SECONDS, for example 41@357.2", 2)
    t = (float(m[2]) + float(m[3] or m[2])) / 2
    out = Path(a.out)
    fmt = "jpg" if out.suffix.lower() in (".jpg", ".jpeg") else "png"
    out.write_bytes(c.ask("GET", f"/videos/{m[1]}/clip?{urlencode(dict(start=t, end=t + .1, format=fmt, height=a.height))}", raw=True).content)
    print(out)


def text(c, a):
    said = c.ask("GET", f"/videos/{a.video}/lines")
    if a.srt:
        at = lambda t: f"{int(t // 3600):02d}:{int(t // 60 % 60):02d}:{int(t % 60):02d},{int(round(t % 1 * 1000)) % 1000:03d}"  # noqa: E731
        print("\n".join(f"{n}\n{at(x['start'])} --> {at(x['end'])}\n{x['text']}\n" for n, x in enumerate(said, 1)))
    else:
        _show(a, said, (f"{a.video}@{x['start']:.1f}-{x['end']:.1f}  {x['text']}" for x in said))
    return 0 if said else NOTHING


def tag(c, a):
    ids = [int(x) for x in a.videos]
    c.ask("POST", "/videos/tags", json=dict(videos=ids, add=a.add, remove=a.remove))


def stats(c, a):
    s = c.ask("GET", "/library/stats")
    _show(a, s, [f"{s['videos']} files, {s['seconds'] / 3600:.1f} hours, {size(s['bytes'])}" + (f", {s['missing']} missing" if s["missing"] else ""), f"{s['ready']} searchable by picture: {s['shots']} shots",
                 *(f"{n['n']} lines of {k}" for k, n in s["lines"].items()), f"{s['people']} people, {s['faces']} faces", f"{size(s['index_bytes'] + s['face_bytes'])} of search data"])


def verify(c, a):
    r = c.ask("POST", "/library/verify", json=dict(deep=a.deep))
    said = dict(missing="file missing", folder="folder not reachable", changed="changed since it was read", damaged="damaged", unread="not indexed")
    _show(a, r, [f"{r['checked']} files checked, {len(r['problems'])} with a problem", *(f"{p['id']:>6}  {said[p['kind']]}: {p['file']}" for p in r["problems"])])
    ids = lambda *k: [p["id"] for p in r["problems"] if p["kind"] in k]  # noqa: E731
    if a.repair and ids("changed", "unread"):
        print(f"{c.ask('POST', '/library/repair', json=dict(ids=ids('changed', 'unread')))['queued']} added to the queue", file=sys.stderr)
    if a.forget and ids("missing"):
        print(f"Forgot {c.ask('POST', '/library/forget', json=dict(ids=ids('missing')))['forgotten']}", file=sys.stderr)
    return 1 if r["problems"] else 0


def pack(c, a):
    r = c.ask("POST", "/library/pack", json=dict(videos=[v["id"] for v in _videos(c, a.where)] if a.where else [], pictures=not a.small))
    f = c.fetch("GET", f"/library/pack/{r['id']}", Path(a.out))
    print(f"{f}: {r['videos']} files, {size(f.stat().st_size)}")


def unpack(c, a):
    with open(a.file, "rb") as f:
        r = c.ask("POST", "/library/unpack", content=iter(lambda: f.read(1 << 20), b""))
    _show(a, r, [f"{r['videos']} files in the archive: {r['added']} new, {r['filled']} completed, {r['unread']} to be indexed again" + (f", {len(r['failed'])} unreadable" if r["failed"] else "")])


def relink(c, a):
    f = next((r for r in c.ask("GET", "/tree")["roots"] if a.folder in (str(r["id"]), r["name"], r["path"])), None)
    if not f or not f["id"]:
        raise Trouble(f"There is no folder {a.folder}. See: kirinuki folders", NOTHING)
    r = c.ask("PATCH", f"/folders/{f['id']}", json=dict(path=str(Path(a.path).expanduser().resolve()) if c.near else a.path))
    print(f"Found {r['found']} of {r['videos']} files there")


def login(c, a):
    server = a.address.rstrip("/")
    server = server if "://" in server else f"{'http' if re.match(r'(localhost|127\.|192\.168\.|10\.)', server) else 'https'}://{server}"
    if urlsplit(server).scheme == "http" and not re.match(r"localhost$|127\.", urlsplit(server).hostname or ""):
        print("Warning: this address is not encrypted, so your password can be read on the way.", file=sys.stderr)
    name = a.name or input("Name or email: ")
    c.near, c.http, c.key = False, None, ""
    c.server = server
    c.open(server)
    r = c.ask("POST", "/login", raw=True, json=dict(name=name, password=os.environ.get("KIRINUKI_PASSWORD") or getpass.getpass("Password: ")))
    c.keep(server, dict(r.cookies), stay=True)
    print(f"Signed in to {server} as {r.json()['name']}. Commands go there until you run: kirinuki logout")


def logout(c, a):
    if c.all.get("server"):
        try:
            c.connect().ask("POST", "/logout")
        except Trouble:
            pass
        c.all.get("sessions", {}).pop(c.server, None)
        c.all.pop("server")
        c.keep("", {})
    print("Commands go to the Kirinuki on this computer again.")


def shell(c, a):
    """Plain words search; everything else works as after `kirinuki`."""
    c.connect()
    print(f"Connected to {c.server}. Type what to look for, or a command. 'help' lists them, 'quit' leaves.")
    p = parser()
    try:
        import readline  # noqa: F401  arrow keys and history, where there are such things
    except ImportError:
        pass
    while True:
        try:
            line = input("kirinuki> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if line in ("quit", "exit"):
            return 0
        if not line:
            continue
        try:
            words = shlex.split(line, posix=not system.WINDOWS)
        except ValueError:
            words = line.split()
        if words[0] == "help":
            words = [*words[1:], "--help"]
        elif words[0] not in COMMANDS:
            words = ["search", *words]
        if words[0] in ("shell", "login", "logout", "quit"):
            print("Not in here")
            continue
        try:
            x = p.parse_args(words)
            if x.go(c, x) == NOTHING:
                print("Nothing found")
        except SystemExit:
            pass
        except (Trouble, ValueError, OSError) as e:
            print(e)
        except KeyboardInterrupt:
            print()


def leave(c, a):
    """Only the Kirinuki of whoever sits here, and only if it runs"""
    at = None if c.server else c.door()
    if not at:
        print("It is not running")
        return
    c.open(at, c.all["sessions"][at]).ask("POST", "/local/quit")
    for _ in range(120):  # until its files can be replaced
        if not (config.DATA / "running.json").exists() and not c.works(at):
            time.sleep(1)
            return
        time.sleep(.25)
    raise Trouble("Kirinuki did not close")


def parser():
    p = argparse.ArgumentParser(prog="kirinuki", description=__doc__.split("\n\n", 1)[1], formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(required=True, metavar="command")

    def cmd(f, about, *args, name=None):
        x = s.add_parser(name or f.__name__, help=about, description=about)
        x.set_defaults(go=f)
        x.add_argument("--json", action="store_true", help="for programs to read")
        x.add_argument("--server", default="", help="use the Kirinuki at this address once")
        for a, k in args:
            x.add_argument(*a, **k)
        return x
    o = lambda *a, **k: (a, k)  # noqa: E731
    yes = lambda *a, h: (a, dict(action="store_true", help=h))  # noqa: E731
    clips, waits = o("clips", nargs="+", help="such as 41@357.2-361.9, or - to read them from another command"), yes("--wait", h="come back once everything is indexed")
    ways = lambda d: o("--format", default=d, choices=("h264", "prores", "dnxhr") + (("",) if not d else ()), help="for the clips")  # noqa: E731
    cmd(search, "find clips", o("words", nargs="*", help="what is on screen"), o("--picture", metavar="FILE", help="look for something like this picture"), o("--like", metavar="VIDEO@SECONDS", help="look for something like this moment"),
        o("--person", action="append", default=[], help="with this person; may be repeated"), yes("--any", h="any of these people, not all of them"), yes("--dialogue", h="search what is said"), yes("--screen", h="search what is written in the picture"), yes("--both", h="search pictures, dialogue and text on screen"),
        yes("--phrase", h="dialogue with exactly these words"), o("--in", dest="where", default="", metavar="WORDS", help="only videos called or filed under this"), o("--tag", action="append", default=[], help="only videos with this tag"),
        yes("--photos", h="only photos"), yes("--videos", h="only videos"), o("--avoid", default="", help="leave out what looks like this"), o("--limit", type=int, default=24), o("--per-video", type=int, default=0, help="at most this many from each"),
        o("--min", type=float, default=0, help="shortest clip, in seconds"), o("--max", type=float, default=0, help="longest clip"), o("--score", type=float, default=0, metavar="PERCENT", help="leave out weaker matches than this share of the best"),
        o("--join", type=float, default=0, metavar="SECONDS", help="make one clip of those closer together than this"), yes("--story", h="in the order of the videos, not best first"), o("--sheet", metavar="FILE.jpg", help="also save one picture that shows the results"))
    cmd(videos, "list what is in the library", o("words", nargs="*"), o("--tag", action="append", default=[]), name="list")
    cmd(add, "index folders; files stay where they are", o("paths", nargs="+"), yes("--photos", h="index photos as well"), yes("--screen", h="read text in the picture"), o("--people", choices=("auto", "real", "drawn", "both"), help="find faces"),
        o("--speech", choices=("off", "auto", "always"), help="write down what is said"), o("--every", type=float, help="seconds between looks"), waits)
    cmd(upload, "send files or folders to Kirinuki", o("files", nargs="+"), o("--to", default="", metavar="FOLDER"), waits)
    cmd(folders, "list the folders it watches")
    cmd(scan, "look for new, moved and removed files", o("folder", nargs="?", default="", help="its number, name or path"))
    cmd(relink, "tell it where a folder has moved to", o("folder", help="its number, name or old path"), o("path"))
    cmd(queue, "what it is working on", o("do", nargs="?", choices=("pause", "resume", "cancel", "retry")))
    cmd(wait, "come back once everything is done")
    cmd(export, "save clips as files", clips, o("--to", default=".", metavar="FOLDER"), o("--format", default="mp4", choices=("mp4", "hevc", "av1", "vp9", "mkv", "prores", "dnxhr", "gif", "webp", "mp3", "wav", "png", "jpg")),
        o("--height", type=int, default=1080, help="0 keeps the size"), o("--quality", type=int, default=21, help="10 is best, 45 smallest"), o("--fps", type=float, default=0), o("--audio", type=int, metavar="TRACK", help="1 is the first"), yes("--silent", h="without sound"),
        yes("--loud", h="even out the volume"), o("--pad", type=float, default=0, help="more seconds on both sides"), o("--name", default="{n} {name} {start}", help="also {folder} {end} {seconds} {length} {date} {size}"))
    cmd(timeline, "make a timeline with its clips, as a zip file", clips, o("--to", default="other", choices=PROGRAMS), o("--name", default="Kirinuki selects"), o("--out", default=".", help="a folder or file name"), o("--handles", type=float, default=1, help="spare seconds on both sides"), ways(""))
    cmd(place, "put clips on the timeline that is open in Premiere Pro or Resolve", clips, o("--to", default="", choices=("", "premiere", "resolve")), o("--at", default="playhead", choices=("playhead", "end", "bin")), o("--mode", default="empty", choices=("empty", "insert", "overwrite")),
        o("--handles", type=float, default=1), ways("h264"))
    cmd(frame, "save one picture", o("at", metavar="VIDEO@SECONDS"), o("out", metavar="FILE", help=".png or .jpg"), o("--height", type=int, default=0))
    cmd(text, "what is said in a video", o("video", type=int), yes("--srt", h="as a subtitle file"))
    cmd(tag, "add and remove tags", o("videos", nargs="+"), o("--add", action="append", default=[]), o("--remove", action="append", default=[]))
    cmd(stats, "what is in the library, in numbers")
    cmd(verify, "check whether every file is there and unchanged", yes("--deep", h="also read a picture from each"), yes("--repair", h="index changed files again"), yes("--forget", h="drop files that are gone, with their search data"))
    cmd(pack, "save the search data, to take it to another Kirinuki", o("out", nargs="?", default="."), yes("--small", h="without pictures"), o("--in", dest="where", default="", metavar="WORDS"))
    cmd(unpack, "open such an archive", o("file"))
    cmd(login, "use the Kirinuki at this address from now on", o("address"), o("--name", default=""))
    cmd(logout, "go back to the one on this computer")
    cmd(leave, "close the Kirinuki that runs on this computer", name="quit")
    cmd(shell, "type one command after the other")
    return p


COMMANDS = ("search", "list", "add", "upload", "folders", "scan", "relink", "queue", "wait", "export", "timeline", "place", "frame", "text", "tag", "stats", "verify", "pack", "unpack", "login", "logout", "quit", "shell")


def main(args):
    for f in (sys.stdout, sys.stderr):
        f.reconfigure(encoding="utf-8", errors="replace")
    a = parser().parse_args(args)
    c = Client(a.server)
    try:
        r = a.go(c, a) or 0
        sys.stdout.flush()
        return r
    except Trouble as e:
        print(e, file=sys.stderr)
        return e.code
    except (ValueError, OSError) as e:
        if isinstance(e, BrokenPipeError):  # whoever was reading has seen enough
            os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
            return 0
        print(e, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
