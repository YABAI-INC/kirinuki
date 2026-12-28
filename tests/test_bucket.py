"""Uploads in cloud storage, against a real S3 server that runs on this computer for the test."""
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from conftest import put_video
from fastapi.testclient import TestClient
from test_storage import EXE, port, until

from kirinuki import auth, bucket, config, jobs, library, storage
from kirinuki.db import one, rows
from kirinuki.main import app

H = {"x-kirinuki": "1"}
pytestmark = pytest.mark.skipif(not EXE, reason="needs rclone")


@pytest.fixture(scope="module")
def world(tmp_path_factory, sample):
    (config.DATA / "bin").mkdir(exist_ok=True)
    if not (config.DATA / "bin" / "rclone").exists():
        os.symlink(EXE, config.DATA / "bin" / "rclone")
    far, n = tmp_path_factory.mktemp("cloud"), port()
    (far / "clips").mkdir()
    start = lambda: subprocess.Popen([EXE, "serve", "s3", str(far), "--addr", f"127.0.0.1:{n}", "--auth-key", "AKID,SECRET", "--dir-cache-time", "0s"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # noqa: E731
    server, command = [start()], storage.command  # the usual patience with a server that is away would take minutes here
    storage.command = lambda cid, *a: [x if x not in ("2", "4") else "1" for x in command(cid)] + list(a)
    time.sleep(1)
    with TestClient(app, headers=H):
        out = []
        for name, admin in (("bea", True), ("ben", False)):
            auth.create_user(name, "password123", admin)
            c = TestClient(app, headers=H)
            c.post("/api/login", json=dict(name=name, password="password123"))
            out.append(c)
        jobs.pause(True)
        yield *out, far, n, server, start, sample.read_bytes()
        jobs.pause(False)
    server[0].kill()
    storage.command = command


def files_in(d):
    return [p for p in Path(d).rglob("*") if p.is_file()]


def task(c, tid, seconds=150):  # a move waits for videos that are being processed, which is slow on a busy computer
    return until(lambda: next((t for t in c.get("/api/tree").json()["tasks"] if t["id"] == tid and t["status"] != "running"), None), seconds)


def test_the_whole_way(world):
    bea, ben, far, n, server, start, data = world
    here = put_video(ben, data, "Holiday film.mkv", "Summer/2024").json()["id"]
    where = dict(provider="Rclone", endpoint=f"http://127.0.0.1:{n}", bucket="clips", prefix="kirinuki", access_key_id="AKID", secret_access_key="SECRET")
    assert ben.put("/api/bucket", json=where).status_code == ben.get("/api/bucket").status_code == ben.post("/api/bucket/move", json=dict(there=True)).status_code == 403
    assert bea.put("/api/bucket", json={**where, "secret_access_key": "wrong"}).status_code == 502 and not storage.conf(0).exists()
    assert bea.put("/api/bucket", json={**where, "endpoint": "http://example.com"}).status_code == 400
    r = bea.put("/api/bucket", json=where)
    assert r.status_code == 200, r.text
    key = r.json()["recovery"]
    assert key.startswith("kr_") and bea.put("/api/bucket", json=where).json()["recovery"] is None  # shown once
    assert bea.post("/api/bucket/recovery", json=dict(password="nope")).status_code == 401 and bea.post("/api/bucket/recovery", json=dict(password="password123")).json()["recovery"] == key
    shown = bea.get("/api/bucket").text
    assert "SECRET" not in shown and "AKID" not in shown and key not in shown
    assert (storage.folder() / "bucket.json").stat().st_mode & 0o77 == storage.conf(0).stat().st_mode & 0o77 == 0
    until(lambda: bea.get("/api/bucket").json()["online"])

    # everybody's uploads go there, and the copies here are removed
    t = task(bea, bea.post("/api/bucket/move", json=dict(there=True)).json()["task"])
    assert t["status"] == "done", t
    v = one("SELECT * FROM videos WHERE id=?", here)
    assert Path(v["path"]).is_relative_to(library.BUCKET()) and Path(v["path"]).read_bytes() == data and not files_in(config.DATA / "uploads")
    assert ben.get(f"/api/videos/{here}/file").content == data and ben.get(f"/api/videos/{here}/thumb?t=1").status_code == 200
    # neither the contents nor the names can be read in the bucket
    kept = files_in(far)
    assert kept and all(b"matroska" not in p.read_bytes() and "oliday" not in str(p) and "ummer" not in str(p) for p in kept)

    # new uploads, renaming, moving and deleting work there too
    new = put_video(ben, data + b"\0", "second.mkv").json()["id"]
    assert Path(one("SELECT path FROM videos WHERE id=?", new)["path"]).is_relative_to(library.BUCKET())
    assert ben.post("/api/files/rename", json=dict(root=0, path="second.mkv", name="third")).status_code == 200
    assert ben.post("/api/files/move", json=dict(items=[dict(root=0, path="third.mkv")], root=0, path="Summer")).status_code == 200
    assert Path(one("SELECT path FROM videos WHERE id=?", new)["path"]).read_bytes() == data + b"\0"
    assert ben.post("/api/files/delete", json=dict(items=[dict(root=0, path="Summer/third.mkv")])).json()["videos"] == 1
    time.sleep(3)
    bucket.sweep(after=0)
    until(lambda: len(files_in(far)) == 1)
    # an account that goes takes its part of the bucket along, even what was still on its way
    auth.create_user("bix", "password123")
    c = TestClient(app, headers=H)
    c.post("/api/login", json=dict(name="bix", password="password123"))
    put_video(c, data, "mine.mkv", "A")
    home = library.uploads(c.get("/api/me").json()["id"])
    assert home.is_dir() and c.post("/api/me/delete", json=dict(password="password123")).status_code == 200 and not home.exists()
    time.sleep(3)
    bucket.sweep(after=0)
    until(lambda: len(files_in(far)) == 1)
    assert bea.delete("/api/bucket").status_code == 409  # still needed

    # while the bucket is away nothing is lost, nothing is written beside it, and work waits
    server[0].kill()
    server[0].wait()
    storage.manager.live[0]["checked"] = 0
    until(lambda: one("SELECT value FROM settings WHERE key='bucket'")["value"] == "0", 90)
    assert not one(f"SELECT 1 FROM jobs WHERE status='queued' AND {jobs.REACHABLE}")
    server[0] = start()
    storage.manager.live[0]["checked"] = 0
    until(lambda: one("SELECT value FROM settings WHERE key='bucket'")["value"] == "1", 60)
    storage.manager.close(0)
    shutil.rmtree(library.BUCKET(), ignore_errors=True)
    r = put_video(ben, data + b"\0\0", "late.mkv")
    assert r.status_code == 503 and not library.BUCKET().is_dir() or os.path.ismount(library.BUCKET()), r.text
    until(lambda: os.path.ismount(library.BUCKET()) and Path(v["path"]).exists())
    assert [x["name"] for x in rows("SELECT name FROM videos WHERE id=?", here)] == ["Holiday film"]

    # the recovery key is enough to read everything on a new server
    test = config.DATA / "elsewhere.conf"
    a, b = key[3:].split(".")
    test.write_text(storage.conf(0).read_text().split("[s]")[0] + f"[s]\ntype = crypt\nremote = b:clips/kirinuki\npassword = {bucket._obscure(a)}\npassword2 = {bucket._obscure(b)}\nfilename_encoding = base64\n")
    uid = one("SELECT id FROM users WHERE name='ben'")["id"]
    assert subprocess.run([EXE, "--config", str(test), "cat", f"s:{uid}/Summer/2024/Holiday film.mkv"], capture_output=True).stdout == data

    # and back again
    t = task(bea, bea.post("/api/bucket/move", json=dict(there=False)).json()["task"])
    assert t["status"] == "done", t
    p = one("SELECT path FROM videos WHERE id=?", here)["path"]
    assert p.startswith(str(config.DATA.resolve() / "uploads")) and Path(p).read_bytes() == data and not files_in(far)
    assert not library.in_bucket() and bea.delete("/api/bucket").status_code == 200
    until(lambda: not os.path.ismount(library.BUCKET()))


def test_deleting_an_account_empties_its_part(world):
    _, ben, *_ = world
    uid = one("SELECT id FROM users WHERE name='ben'")["id"]
    assert files_in(library.uploads(uid))
    assert ben.post("/api/me/delete", json=dict(password="password123")).status_code == 200
    assert not library.uploads(uid).exists()
