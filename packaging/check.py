"""Tries a finished package the way a new user would: starts it with an empty home, uploads a video, searches it, cuts a clip, makes
timelines and quits. Run it with the Python inside the package:

    python/bin/python3 check.py FOLDER_OF_THE_PACKAGE [--models FOLDER]

Uses nothing but Python itself, so it runs on every platform."""
import argparse
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

a = argparse.ArgumentParser()
a.add_argument("package", type=Path)
a.add_argument("--models", type=Path)
a = a.parse_args()
top = a.package.resolve()
WIN = sys.platform == "win32"
if (top / "Kirinuki.app").exists():
    app, start = top / "Kirinuki.app/Contents/Resources/app", [str(top / "Kirinuki.app/Contents/MacOS/kirinuki-cli")]
else:
    app, start = top / "app", [str(top / ("kirinuki-cli.exe" if WIN else "kirinuki"))]
home = Path(tempfile.mkdtemp(prefix="kirinuki-check-"))
env = dict(HOME=str(home), KIRINUKI_DATA=str(home / "data"), KIRINUKI_CLIPS=str(home / "clips"), PATH=os.environ["PATH"] if WIN else "/usr/bin:/bin")
env.update({k: v for k, v in os.environ.items() if WIN or k in ("LANG", "TMPDIR")} if WIN else {})
env.update(KIRINUKI_DATA=str(home / "data"), KIRINUKI_CLIPS=str(home / "clips"), KIRINUKI_ENGINE="small")
if a.models:
    env["KIRINUKI_MODELS"] = str(a.models.resolve())
t0 = time.time()


def step(what):
    print(f"{time.time() - t0:6.1f} s  {what}", flush=True)


cookies = urllib.request.HTTPCookieProcessor()
web = urllib.request.build_opener(cookies, urllib.request.ProxyHandler({}))
base = ""


def ask(method, url, body=None, raw=None, head={}, whole=False):
    r = urllib.request.Request(base + url, raw if raw is not None else None if body is None else json.dumps(body).encode(), method=method,
                               headers={"x-kirinuki": "1", "content-type": "application/json" if raw is None else "application/octet-stream", **head})
    try:
        with web.open(r, timeout=300) as x:
            data = x.read()
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{method} {url} answered {e.code}: {e.read()[:500]}")
    return data if whole else json.loads(data or b"null")


def until(f, what, seconds=300):
    end = time.time() + seconds
    while time.time() < end:
        if x := f():
            return x
        time.sleep(.5)
    raise SystemExit("Waited too long for " + what)


ext = ".exe" if WIN else ""
film = home / "Two pictures.mkv"
subprocess.run([str(app / "bin" / ("ffmpeg" + ext)), "-v", "error", "-y", "-f", "lavfi", "-i", "color=red:s=640x360:r=24:d=5", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=24:d=5",
                "-f", "lavfi", "-i", "sine=440:d=10", "-filter_complex", "[0][1]concat=n=2:v=1[v]", "-map", "[v]", "-map", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(film)],
               check=True, env=env)
step("The ffmpeg inside made a video")
log = open(home / "out.log", "w+")
p = subprocess.Popen([*start, "open", "--background"], env=env, cwd=home, stdout=log, stderr=log)
try:
    run = home / "data" / "running.json"

    def up():
        if p.poll() is not None:
            raise SystemExit("It ended by itself")
        try:
            r = json.loads(run.read_text())
            urllib.request.urlopen(f"http://127.0.0.1:{r['port']}/api/health", timeout=5)
            return r
        except (OSError, ValueError):
            return None
    r = until(up, "the start", 90)
    base = f"http://127.0.0.1:{r['port']}/api"
    ask("POST", "/local/enter", dict(token=ask("POST", "/local/door", head={"x-kirinuki-door": r["key"]})["token"]))
    me = ask("GET", "/me")
    if not me["agreed"]:
        ask("POST", "/me/agree")
    step("Started and signed in")
    assert b"<div id=" in urllib.request.urlopen(base[:-4] + "/").read()
    data = film.read_bytes()
    u = ask("POST", "/uploads", dict(name=film.name, size=len(data), collection="", folder=0, opts=dict(me["defaults"], people="auto", screen=True), mark="n:check"))
    ask("PATCH", f"/uploads/{u['id']}?at=0", raw=data)
    vid = ask("POST", f"/uploads/{u['id']}/finish")["id"]
    step("Uploaded")

    def done():
        jobs = ask("GET", "/videos")[0]["jobs"]
        if bad := [j for j in jobs.values() if j["status"] == "error"]:
            raise SystemExit(f"Work failed: {bad}")
        return jobs and all(j["status"] == "done" for j in jobs.values())
    until(done, "indexing", 600)
    step("Indexed: " + ", ".join(f"{k} {j['seconds'] or 0:.1f} s" for k, j in ask("GET", "/videos")[0]["jobs"].items()))
    hits = ask("POST", "/search", dict(query="a plain red screen"))
    assert hits and hits[0]["start"] < 1 and hits[0]["end"] < 6, hits
    step("Searched, and the best result is the right one")
    (home / "here").mkdir()
    r = subprocess.run([*start, "export", f"{vid}@1-2", "--to", "here", "--json"], env=env, cwd=home, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0 and list((home / "here").iterdir()), (r.stdout, r.stderr)  # a folder is meant from where the user is
    step("The command line saved a clip")
    assert len(ask("GET", f"/videos/{vid}/clip?start=1&end=3", whole=True)) > 1000
    z = zipfile.ZipFile(io.BytesIO(ask("POST", "/editors/zip", dict(picks=[dict(video_id=vid, start=1, end=3)], to="avid"), whole=True)))
    assert {n.rsplit(".", 1)[1] for n in z.namelist()} == {"mov", "aaf", "ale", "edl", "txt"}
    step("Cut a clip, and made a timeline for Avid")
    subprocess.run([*start, "quit"], env=env, cwd=home, check=True, timeout=60)
    p.wait(30)
    step("Quit by itself. Everything works.")
except BaseException:
    log.seek(0)
    print(log.read()[-6000:])
    for f in (home / "data").rglob("*.log"):
        print(f, f.read_text(errors="replace")[-4000:])
    raise
finally:
    if p.poll() is None:
        p.kill()
    log.close()
