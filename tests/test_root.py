"""Where users' folders are, and who may use other folders on the server."""
import shutil
import time
from pathlib import Path

import pytest
from conftest import put_video
from fastapi.testclient import TestClient

from kirinuki import auth, bucket, config, files, jobs, library
from kirinuki.db import one, run
from kirinuki.main import app

H = {"x-kirinuki": "1"}


@pytest.fixture(scope="module")
def world(sample):
    with TestClient(app, headers=H):
        out = []
        for name, admin in (("rae", True), ("rob", False), ("roz", True)):
            uid = auth.create_user(name, "password123", admin)
            c = TestClient(app, headers=H)
            c.post("/api/login", json=dict(name=name, password="password123"))
            out += [c, uid]
        jobs.pause(True)
        yield (*out, sample.read_bytes())
        jobs.pause(False)


def move(c, path):
    r = c.post("/api/bucket/root", json=dict(path=str(path)))
    assert r.status_code == 200, r.text
    for _ in range(400):
        t = next(t for t in c.get("/api/tree").json()["tasks"] if t["id"] == r.json()["task"])
        if t["status"] != "running":
            return t
        time.sleep(.05)
    raise AssertionError("still moving")


def test_the_root_can_be_chosen_before_anything_was_uploaded(world, tmp_path):
    shutil.rmtree(config.DATA / "uploads", ignore_errors=True)
    assert move(world[0], tmp_path / "Users")["status"] == move(world[0], "")["status"] == "done"


@pytest.mark.parametrize("near", [True, False])
def test_the_root_moves_with_everything_in_it(world, tmp_path, monkeypatch, near):
    rae, _, rob, uid, *_, data = world
    data += bytes(8 + near)  # the same file twice would be stored once
    if not near:
        monkeypatch.setattr(bucket, "_one_drive", lambda a, b: False)
    vid = put_video(rob, data, f"Film {near}.mkv", "Trip").json()["id"]
    at = lambda: Path(one("SELECT path FROM videos WHERE id=?", vid)["path"])  # noqa: E731
    first, new = at(), tmp_path / "Users"
    assert rob.post("/api/bucket/root", json=dict(path=str(new))).status_code == 403

    full = tmp_path / "full"
    full.mkdir()
    (full / "1").mkdir()  # must never become somebody's folder
    assert rae.post("/api/bucket/root", json=dict(path=str(full))).status_code == 400
    assert rae.post("/api/bucket/root", json=dict(path=str(config.DATA / "x"))).status_code == 400

    assert move(rae, new)["status"] == "done"
    assert at() == new / str(uid) / "Trip" / f"Film {near}.mkv" and at().read_bytes() == data and not first.exists()
    assert rae.get("/api/bucket").json()["root"] == str(new)
    assert rae.post("/api/folders", json=dict(path=str(new))).status_code == 409  # not even an admin sees users' files that way
    assert rae.post("/api/folders", json=dict(path=str(new / str(uid)))).status_code == 409

    away = tmp_path / "unplugged"
    new.rename(away)  # nothing may be written while the drive is away
    assert not rob.get("/api/tree").json()["roots"][0]["online"] and not new.exists()
    new.mkdir()
    assert not rob.get("/api/tree").json()["roots"][0]["online"] and not any(new.iterdir())
    new.rmdir()
    away.rename(new)
    assert rob.get("/api/tree").json()["roots"][0]["online"]

    (new / "notes.txt").write_text("the admin's own")
    assert move(rae, "")["status"] == "done"
    assert at() == first.resolve() and at().read_bytes() == data and [p.name for p in new.iterdir()] == ["notes.txt"]


def test_a_move_that_fails_changes_nothing(world, tmp_path, monkeypatch):
    rae, _, rob, _, *_, data = world
    data += bytes(20)
    vid = put_video(rob, data, "Stays.mkv").json()["id"]
    before = one("SELECT path FROM videos WHERE id=?", vid)["path"]
    for near in (True, False):
        monkeypatch.setattr(bucket, "_one_drive", lambda a, b: near)  # noqa: B023
        monkeypatch.setattr(bucket, "_record", lambda places: 1 / 0)
        assert move(rae, tmp_path / "New")["status"] == "error"
        assert Path(before).read_bytes() == data and one("SELECT path FROM videos WHERE id=?", vid)["path"] == before
        assert not (tmp_path / "New").exists() and library.disk_root() == config.DATA / "uploads"


def test_server_folders_are_out_of_reach_without_admin_rights(world, tmp_path, sample):
    rae, _, rob, _, roz, uid, _ = world
    shutil.copy(sample, tmp_path / "Private.mkv")
    fid = roz.post("/api/folders", json=dict(path=str(tmp_path))).json()["id"]
    vid = one("SELECT id FROM videos WHERE folder_id=?", fid)["id"]
    play = lambda c: c.get(f"/api/videos/{vid}/file").status_code  # noqa: E731
    works = play(roz)
    assert rob.post("/api/folders", json=dict(path=str(tmp_path))).status_code == rob.get("/api/storage/browse?path=/").status_code == 403

    assert rae.patch(f"/api/users/{uid}", json=dict(admin=False)).status_code == 200
    (tmp_path / "Later.mkv").write_bytes(b"x")
    root = next(r for r in roz.get("/api/tree").json()["roots"] if r["id"] == fid)
    assert not root["online"] and "administrator" in root["error"] and root["dirs"] == []
    assert roz.post(f"/api/folders/{fid}/scan").status_code == 400 and play(roz) >= 400
    assert roz.patch(f"/api/folders/{fid}", json=dict(path=str(tmp_path))).status_code == 403
    assert not Path(one("SELECT path FROM videos WHERE id=?", vid)["path"]).exists()

    assert rae.patch(f"/api/users/{uid}", json=dict(admin=True)).status_code == 200
    v = one("SELECT path,missing FROM videos WHERE id=?", vid)
    assert dict(v) == dict(path=str(tmp_path / "Private.mkv"), missing=0) and play(roz) == works
    run("DELETE FROM folders WHERE id=?", fid)
    files._dirs.clear()
