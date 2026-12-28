"""The file tree: real files move, and what is known about them follows."""
import os
import shutil
import time

import pytest
from fastapi.testclient import TestClient

from kirinuki import auth, config, files, jobs, library
from kirinuki.db import one, rows, run
from kirinuki.main import app
from conftest import put_video

H = {"x-kirinuki": "1"}


@pytest.fixture(scope="module")
def people():
    with TestClient(app, headers=H):
        out = []
        for n, admin in (("fay", True), ("gus", False)):
            auth.create_user(n, "password123", admin)
            c = TestClient(app, headers=H)
            assert c.post("/api/login", json=dict(name=n, password="password123")).status_code == 200
            out.append(c)
        jobs.pause(True)
        yield out
        jobs.pause(False)


@pytest.fixture
def lib(people, sample, tmp_path):
    """A linked folder: A/one.mkv with a subtitle file, A/deep/two.mkv, B (empty), three.mkv"""
    fay = people[0]
    root = tmp_path / "lib"
    for i, p in enumerate(("A/one.mkv", "A/deep/two.mkv", "three.mkv")):
        f = root / p
        f.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(sample, f)
        os.utime(f, (1e9 + i, 1e9 + i))
    (root / "A/one.en.srt").write_text("x")
    (root / "B").mkdir()
    fid = fay.post("/api/folders", json=dict(path=str(root))).json()["id"]
    yield fay, root, fid
    fay.delete(f"/api/folders/{fid}")


def vids(c, fid):
    return {(v["collection"] + "/" if v["collection"] else "") + v["file"]: v["id"] for v in c.get("/api/videos").json() if (v["folder_id"] or 0) == fid}


def dirs(c, fid):
    return next(r for r in c.get("/api/tree").json()["roots"] if r["id"] == fid)["dirs"]


def wait(c):
    for _ in range(100):
        t = c.get("/api/tree").json()["tasks"]
        if all(x["status"] != "running" for x in t):
            return t
        time.sleep(0.05)
    raise AssertionError(t)


def test_rename_and_move_keep_the_index(lib):
    c, root, fid = lib
    was = vids(c, fid)
    assert set(was) == {"A/one.mkv", "A/deep/two.mkv", "three.mkv"} and dirs(c, fid) == ["A", "A/deep", "B"]
    assert c.post("/api/files/rename", json=dict(root=fid, path="A/one.mkv", name="uno")).json()["path"] == "A/uno.mkv"  # keeps its kind
    assert (root / "A/uno.en.srt").exists() and not (root / "A/one.mkv").exists()
    assert c.post("/api/files/rename", json=dict(root=fid, path="A", name="Älpha 1")).status_code == 200
    r = c.post("/api/files/move", json=dict(root=fid, path="B", items=[dict(root=fid, path="Älpha 1/deep"), dict(root=fid, path="Älpha 1/deep/two.mkv"), dict(root=fid, path="three.mkv")]))
    assert r.status_code == 200 and r.json()["task"] is None and len(r.json()["moved"]) == 2
    now = vids(c, fid)
    assert now == {"Älpha 1/uno.mkv": was["A/one.mkv"], "B/deep/two.mkv": was["A/deep/two.mkv"], "B/three.mkv": was["three.mkv"]}
    assert all((root / p).exists() for p in now) and set(dirs(c, fid)) == {"Älpha 1", "B", "B/deep"}
    names = {v["name"] for v in c.get("/api/videos").json()}
    assert "uno" in names
    assert c.post(f"/api/folders/{fid}/scan").json() | dict(id=0) == dict(id=0, added=0, removed=0, moved=0, failed=[], total=3)
    assert c.post("/api/files/rename", json=dict(root=fid, path="B", name="b")).status_code == 200  # only the capitals change


def test_queued_work_waits_and_running_work_blocks(lib):
    c, root, fid = lib
    v = vids(c, fid)["three.mkv"]
    run("UPDATE jobs SET status='running' WHERE video_id=? AND kind='visual'", v)
    r = c.post("/api/files/rename", json=dict(root=fid, path="three.mkv", name="x.mkv"))
    assert r.status_code == 409 and "being processed" in r.json()["detail"] and (root / "three.mkv").exists()
    run("UPDATE jobs SET status='queued' WHERE video_id=?", v)
    assert c.post("/api/files/rename", json=dict(root=fid, path="three.mkv", name="x.mkv")).status_code == 200
    assert {j["status"] for j in rows("SELECT status FROM jobs WHERE video_id=?", v)} == {"queued"}


def test_nothing_is_replaced_or_escapes(lib):
    c, root, fid = lib
    (root.parent / "secret.mkv").write_text("s")
    os.symlink(root.parent, root / "way-out")
    go = lambda what, **k: c.post(f"/api/files/{what}", json=dict(root=fid, **k)).status_code  # noqa: E731
    for bad in ("../secret.mkv", "A/../../secret.mkv", "way-out/secret.mkv", "..", ".kirinuki-trash/x"):
        assert go("rename", path=bad, name="y.mkv") == 400, bad
        assert go("move", path="B", items=[dict(root=fid, path=bad)]) == 400, bad
        assert c.post("/api/files/delete", json=dict(items=[dict(root=fid, path=bad)])).status_code == 400, bad
    for bad in ("a/b", "..", ".x", "a:b", "con.mkv", "", "x\x00", "w" * 300):
        assert go("rename", path="three.mkv", name=bad) == 400, bad
        assert go("folder", path="", name=bad) == 400, bad
    shutil.copy(root / "three.mkv", root / "B/three.mkv")
    assert go("move", path="B", items=[dict(root=fid, path="three.mkv")]) == 409
    assert go("move", path="A/deep", items=[dict(root=fid, path="A")]) == 400
    assert go("rename", path="A", name="B") == 409 and go("folder", path="", name="A") == 409
    assert (root.parent / "secret.mkv").read_text() == "s" and (root / "three.mkv").exists()


def test_other_people_cannot_touch_it(lib, people):
    c, root, fid = lib
    gus = people[1]
    assert [r["id"] for r in gus.get("/api/tree").json()["roots"]] == [0]
    for what, k in (("rename", dict(path="three.mkv", name="y")), ("folder", dict(path="", name="y")), ("move", dict(path="", items=[])), ("restore", dict(batch="x"))):
        assert gus.post(f"/api/files/{what}", json=dict(root=fid, **k)).status_code == 404, what
    assert gus.post("/api/files/move", json=dict(root=0, path="", items=[dict(root=fid, path="three.mkv")])).status_code == 404
    assert gus.post("/api/files/delete", json=dict(items=[dict(root=fid, path="three.mkv")])).status_code == 404
    assert gus.patch(f"/api/folders/{fid}", json=dict(name="x", path=None)).status_code == 404
    assert gus.get("/api/storage/browse?path=/").status_code == 403
    run("UPDATE users SET admin=0 WHERE name='fay'")  # somebody who is no longer an admin has no business with this computer's files
    try:
        assert c.post("/api/files/rename", json=dict(root=fid, path="three.mkv", name="y")).status_code == 403
    finally:
        run("UPDATE users SET admin=1 WHERE name='fay'")
    assert (root / "three.mkv").exists()


def test_trash_and_restore(lib):
    c, root, fid = lib
    r = c.post("/api/files/delete", json=dict(items=[dict(root=fid, path="A"), dict(root=fid, path="A/one.mkv")])).json()
    assert r["videos"] == 2 and not (root / "A").exists() and set(vids(c, fid)) == {"three.mkv"} and dirs(c, fid) == ["B"]
    t = c.get("/api/files/trash").json()
    assert len(t) == 1 and t[0]["files"] == 3 and t[0]["batch"] == r["trash"][0]["batch"]
    files.sweep()
    assert c.post("/api/files/restore", json=r["trash"][0]).json() == dict(videos=2, left=0)
    assert (root / "A/one.en.srt").exists() and len(vids(c, fid)) == 3 and c.get("/api/files/trash").json() == []
    c.post("/api/files/delete", json=dict(items=[dict(root=fid, path="A")]))
    d = next((root / files.TRASH).iterdir())
    d.rename(d.with_name("20200101-000000-old"))
    files.sweep()
    assert not any((root / files.TRASH).iterdir())


def test_moving_between_drives_copies_then_removes(lib, monkeypatch):
    c, root, fid = lib
    real, ids = os.rename, vids(c, fid)

    def other_drive(a, b):
        if (config.DATA in files.Path(a).parents) != (config.DATA in files.Path(b).parents):
            raise OSError(files.errno.EXDEV, "other drive")
        real(a, b)
    monkeypatch.setattr(files.os, "rename", other_drive)
    r = c.post("/api/files/move", json=dict(root=0, path="", items=[dict(root=fid, path="A")])).json()
    assert r["task"] and wait(c)[-1]["status"] == "done"
    assert not (root / "A").exists() and vids(c, 0) == {"A/one.mkv": ids["A/one.mkv"], "A/deep/two.mkv": ids["A/deep/two.mkv"]}
    up = library.uploads(one("SELECT id FROM users WHERE name='fay'")["id"])
    assert (up / "A/one.en.srt").exists() and not [f for f in up.rglob(".*")]
    monkeypatch.setattr(files, "copy_file", lambda *a: (_ for _ in ()).throw(OSError(28, "No space left on device")))
    c.post("/api/files/move", json=dict(root=0, path="", items=[dict(root=fid, path="three.mkv")]))
    assert wait(c)[-1]["status"] == "error" and (root / "three.mkv").exists() and "three.mkv" in vids(c, fid)
    c.post("/api/files/delete", json=dict(items=[dict(root=0, path="A")]))
    assert not (up / "A").exists() and vids(c, 0) == {}


def test_changes_made_outside_are_followed(lib):
    c, root, fid = lib
    was = vids(c, fid)
    os.rename(root / "A", root / "Z")
    os.rename(root / "three.mkv", root / "Z" / "drei.mkv")
    r = c.post(f"/api/folders/{fid}/scan").json()
    assert (r["moved"], r["added"], r["removed"]) == (3, 0, 0)
    assert vids(c, fid) == {"Z/one.mkv": was["A/one.mkv"], "Z/deep/two.mkv": was["A/deep/two.mkv"], "Z/drei.mkv": was["three.mkv"]}


def test_a_folder_that_cannot_be_read_forgets_nothing(lib):
    c, root, fid = lib
    (root / "A").chmod(0)
    try:
        assert c.post(f"/api/folders/{fid}/scan").json()["removed"] == 0
    finally:
        (root / "A").chmod(0o755)
    assert len(vids(c, fid)) == 3


def test_a_linked_folder_can_move_house(lib, tmp_path):
    c, root, fid = lib
    was = vids(c, fid)
    new = tmp_path / "new"
    new.mkdir()
    assert c.patch(f"/api/folders/{fid}", json=dict(path=str(new), name=None)).status_code == 400  # none of the files are there
    new.rmdir()
    os.rename(root, new)
    assert c.patch(f"/api/folders/{fid}", json=dict(path=str(new), name="Films")).json() == dict(found=3, videos=3)
    assert vids(c, fid) == was and c.post(f"/api/folders/{fid}/scan").json()["added"] == 0
    assert next(r for r in c.get("/api/tree").json()["roots"] if r["id"] == fid)["name"] == "Films"


def test_uploads_are_real_folders(people, sample):
    gus = people[1]
    data = sample.read_bytes()
    for more in (b"", b"\0"):  # the very same file twice would be recognised
        assert put_video(gus, data + more, "a.mkv", "Show/../S: 1").status_code == 200
    assert set(vids(gus, 0)) == {"Show/S_ 1/a.mkv", "Show/S_ 1/a (2).mkv"}
    i = vids(gus, 0)["Show/S_ 1/a.mkv"]
    assert gus.patch(f"/api/videos/{i}", json=dict(name="Pretty", collection="Other")).status_code == 200
    assert vids(gus, 0)["Other/a.mkv"] == i and one("SELECT name FROM videos WHERE id=?", i)["name"] == "Pretty"
    p = files.Path(one("SELECT path FROM videos WHERE id=?", i)["path"])
    assert p.exists() and p.parent.name == "Other"
    os.rename(p, p.parent.parent / "a.mkv")  # as version 2.1 stored it
    run("UPDATE videos SET path=? WHERE id=?", str(p.parent.parent / "a.mkv"), i)
    files.settle_uploads()
    assert p.exists() and one("SELECT path FROM videos WHERE id=?", i)["path"] == str(p)
