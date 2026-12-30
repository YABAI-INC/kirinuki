"""A worker on another machine: a real second process with its own data folder, talking to a real server."""
import os
import socket
import subprocess
import sys
import threading
import time

import httpx
import pytest
import uvicorn
from conftest import put_video
from fastapi.testclient import TestClient

from kirinuki import auth, config, jobs, settings
from kirinuki.db import one, rows, run
from kirinuki.main import app

H = {"x-kirinuki": "1"}


@pytest.fixture(scope="module")
def world(sample):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    settings.put("work_here", False)
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    while not server.started:
        time.sleep(0.05)
    for n, admin in (("max", True), ("mia", False)):
        auth.create_user(n, "password123", admin)
    out = []
    for n in ("max", "mia"):
        c = TestClient(app, headers=H)
        c.post("/api/login", json=dict(name=n, password="password123"))
        out.append(c)
    yield *out, port
    settings.put("work_here", True)
    server.should_exit = True
    t.join(30)


def ask(port, key, path, method="POST", **kw):
    return httpx.request(method, f"http://127.0.0.1:{port}/api/work{path}", headers={"authorization": f"Bearer {key}", **H}, **kw)


ME = dict(version=config.VERSION, about="test")


def test_everything_can_be_done_elsewhere(world, sample, tmp_path):
    big = tmp_path / "big.mkv"  # large enough that compressing pays
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(sample), "-map", "0", "-c", "copy", "-c:v", "libx264", "-qp", "1", "-vf", "noise=alls=8", str(big)], check=True)
    boss, mia, port = world
    r = boss.post("/api/workers", json=dict(name="Box")).json()
    vid = put_video(mia, big.read_bytes(), "film.mkv", "Show", opts=dict(people="auto", screen=True)).json()["id"]
    time.sleep(1.5)
    assert {j["status"] for j in rows("SELECT status FROM jobs WHERE video_id=?", vid)} == {"queued"}  # nobody works here
    env = {**os.environ, "KIRINUKI_DATA": str(tmp_path / "there"), "KIRINUKI_SERVER": f"http://127.0.0.1:{port}", "KIRINUKI_KEY": r["key"], "KIRINUKI_IDLE": "3"}
    (tmp_path / "there").mkdir()
    if (config.DATA / "hardware.json").exists():
        (tmp_path / "there" / "hardware.json").write_bytes((config.DATA / "hardware.json").read_bytes())
    p = subprocess.Popen([sys.executable, "-m", "kirinuki", "worker"], env=env, cwd=config.ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        for _ in range(600):
            j = {x["kind"]: x for x in rows("SELECT * FROM jobs WHERE video_id=?", vid)}
            if all(x["status"] in ("done", "error") for x in j.values()):
                break
            time.sleep(0.2)
        online = boss.get("/api/workers").json()[0]
    finally:
        p.terminate()
        said = p.communicate(timeout=40)[0]
    assert {k: x["status"] for k, x in j.items() if k != "glance"} == {"visual": "done", "subtitles": "done", "people": "done", "screen": "done", "compress": "done"}, (j, said)
    assert " MB to " in j["compress"]["message"] and online["online"] and online["detail"]
    v = one("SELECT * FROM videos WHERE id=?", vid)
    assert v["codec"] == "hevc" and v["size"] < big.stat().st_size * 0.85 and os.path.getsize(v["path"]) == v["size"]
    hit = mia.post("/api/search", json=dict(query="a plain red screen", options=dict(subtitles=False, speech=False))).json()[0]
    assert hit["video_id"] == vid and hit["start"] < 4
    assert mia.post("/api/search", json=dict(query="dragons", options=dict(visual=False))).json()
    assert not list((config.DATA / "arriving").glob("work-*")) and not (tmp_path / "there" / "kirinuki.db").exists()  # no copy of anybody's data there


def test_what_a_key_can_do(world, sample):
    boss, mia, port = world
    assert mia.post("/api/workers", json=dict(name="x")).status_code == 403 and mia.get("/api/workers").status_code == 403
    a, b = (boss.post("/api/workers", json=dict(name=n)).json()["key"] for n in "ab")
    vid = put_video(mia, sample.read_bytes(), "k.mkv").json()["id"]
    assert ask(port, "kw_wrong", "/claim", json=dict(kinds=["visual"], **ME)).status_code == 401
    assert ask(port, a, "/claim", json=dict(kinds=["visual"], **{**ME, "version": "1.0"})).status_code == 426
    assert httpx.get(f"http://127.0.0.1:{port}/api/videos", headers={"authorization": f"Bearer {a}", **H}).status_code == 401  # not a person's key
    j = ask(port, a, "/claim", json=dict(kinds=["visual"], **ME)).json()["job"]
    assert j["video_id"] == vid
    for r in (ask(port, b, f"/{j['id']}/file", "GET"), ask(port, b, f"/{j['id']}/done", json=dict(status="done")), ask(port, b, f"/{j['id']}/beat", json=dict(progress=0.5))):
        assert r.status_code == 410  # another machine's task
    assert ask(port, a, f"/{j['id']}/file", "GET", ).content == sample.read_bytes()
    assert ask(port, a, f"/{j['id']}/visual", content=b"\x80\x04junk").status_code == 400
    assert ask(port, a, f"/{j['id']}/lines", json=dict(source="speech", lines=[])).status_code == 400
    assert ask(port, a, f"/{j['id']}/video?at=0", "PATCH", content=b"x").status_code == 400
    # a machine that falls silent loses its work, and a late answer changes nothing
    run("UPDATE jobs SET lease=1 WHERE id=?", j["id"])
    jobs.recover(elsewhere=True)
    assert one("SELECT status FROM jobs WHERE id=?", j["id"])["status"] == "queued"
    assert ask(port, a, f"/{j['id']}/done", json=dict(status="done")).status_code == 410
    # stopping reaches it with the next sign of life; removing the machine ends its key
    j = ask(port, a, "/claim", json=dict(kinds=["visual"], **ME)).json()["job"]
    jobs.cancel(j["id"])
    assert ask(port, a, f"/{j['id']}/beat", json=dict(progress=0.5)).json() == dict(stop=True)
    wid = next(w["id"] for w in boss.get("/api/workers").json() if w["name"] == "a")
    boss.delete(f"/api/workers/{wid}")
    assert ask(port, a, "/claim", json=dict(kinds=["visual"], **ME)).status_code == 401


def test_compression_and_other_work_never_meet(world, sample):
    _, mia, _ = world
    vid = put_video(mia, sample.read_bytes() + b"\0\0", "m.mkv").json()["id"]
    run("UPDATE jobs SET status='done' WHERE video_id<>?", vid)
    first = jobs.claim(("visual",))
    assert first["video_id"] == vid and jobs.claim(("compress",)) is None
    jobs.finish(first["id"], "done", "", 1)
    assert jobs.claim(("compress",))["video_id"] == vid and jobs.claim(("subtitles",)) is None


def test_compression_waits_for_everything_else_of_its_video(world, sample):
    _, mia, _ = world
    vid = put_video(mia, sample.read_bytes() + b"\0\0\0", "n.mkv", opts=dict(people="auto", screen=True)).json()["id"]
    run("UPDATE jobs SET status='done' WHERE video_id<>?", vid)
    assert jobs.claim(("compress",)) is None and jobs.claim(("people", "screen")) is None and jobs.claim(()) is None
    jobs.finish(jobs.claim(("visual",))["id"], "done", "", 1)
    assert jobs.claim(("compress",)) is None
    a = jobs.claim(("people", "screen", "compress"))
    assert [m["kind"] for m in a["mates"]] == ["screen"] and jobs.claim(("people", "screen")) is None  # both were taken at once
    f = jobs.forecast()
    assert a["id"] in f and a["mates"][0]["id"] in f
    jobs.finish(a["id"], "done", "", 1)
    assert jobs.claim(("compress",)) is None
    jobs.finish(a["mates"][0]["id"], "done", "", 1)
    assert jobs.claim(("compress",))["video_id"] == vid


def test_lanes_follow_the_hardware(monkeypatch):
    every = {"glance", "visual", "speech", "people", "screen", "compress", "subtitles"}
    for ai, encoder in (("cpu", "amf"), ("rocm", "amf"), ("rocm", "cpu")):
        monkeypatch.setattr(jobs.hw, "ai", lambda ai=ai: ("", ai))
        monkeypatch.setattr(jobs.hw, "encoders", lambda *a, e=encoder, **k: [e])
        for n in (1, 2, 3):
            got = jobs.lanes(n)
            assert set(got) == set(jobs.LANES) and sorted(k for ks in got.values() for k in ks) == sorted(every)
            heavy = sum(bool(v) for k, v in got.items() if k != "io")
            assert heavy == (1 if ai == "cpu" else min(n, 2) if encoder == "cpu" else n)


def test_unencrypted_servers_are_refused():
    r = subprocess.run([sys.executable, "-m", "kirinuki", "worker", "--server", "http://clips.example.com", "--key", "kw_x"], capture_output=True, text=True, cwd=config.ROOT, timeout=60)
    assert r.returncode and "unencrypted" in r.stderr
