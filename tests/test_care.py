"""Looking after a library: missing files, archives that bring one back, archives that lie, and watched folders."""
import io
import json
import shutil
import time
import zipfile

import numpy as np
import pytest
from conftest import put_video
from fastapi.testclient import TestClient

from kirinuki import auth, jobs, library, people
from kirinuki.db import one, rows, run
from kirinuki.main import app

H = {"x-kirinuki": "1"}


@pytest.fixture(scope="module")
def two(sample):
    if not one("SELECT 1 FROM users"):
        auth.create_user("root", "long enough", True)
    auth.create_user("kit", "long enough", True)
    auth.create_user("liv", "long enough")
    with TestClient(app, headers=H) as a, TestClient(app, headers=H) as b:
        a.post("/api/login", json=dict(name="kit", password="long enough"))
        b.post("/api/login", json=dict(name="liv", password="long enough"))
        jobs.pause(True)
        a.vid = put_video(a, sample.read_bytes(), "Snow & ice.mkv", "Winter/Day 1").json()["id"]
        run("DELETE FROM jobs WHERE video_id=?", a.vid)
        known(a.vid)
        yield a, b, sample
        jobs.pause(False)


def known(vid):
    """What indexing would have found"""
    from kirinuki import faces, models, quant
    x = np.random.default_rng(1).standard_normal((4, models.BYTES * 2)).astype(np.float32)
    x /= np.linalg.norm(x, axis=1, keepdims=True)
    library.save_visual(vid, dict(shots=np.array([[0, 3], [3, 6]], np.float32), times=np.array([.5, 1.5, 3.5, 5], np.float32), shot_id=np.array([0, 0, 1, 1], np.uint32), codes=quant.pack(x)))
    library.save_lines(vid, "subtitles", [(1, 2, "The ice is thin", "en")])
    v = np.random.default_rng(2).standard_normal(faces.LONG["real"]).astype(np.float32)
    webp = io.BytesIO()
    from PIL import Image
    Image.new("RGB", (160, 160), "red").save(webp, "WEBP")
    people.save(vid, [(t, "real", (.2, .2, .5, .6), .9, v / np.linalg.norm(v), webp.getvalue()) for t in (1., 4.)])
    run("UPDATE people SET name='Ada' WHERE user_id=(SELECT user_id FROM videos WHERE id=?)", vid)


def packed(c, **k):
    r = c.post("/api/library/pack", json=k)
    assert r.status_code == 200, r.text
    return c.get(f"/api/library/pack/{r.json()['id']}").content


def test_statistics(two):
    a, b, _ = two
    s = a.get("/api/library/stats").json()
    assert (s["videos"], s["ready"], s["shots"], s["pictures"], s["faces"]) == (1, 1, 2, 4, 2) and s["lines"]["subtitles"]["n"] == 1
    assert s["collections"][0]["name"] == "Uploads / Winter" and s["database_bytes"] > 0 and "database_bytes" not in b.get("/api/library/stats").json()


def test_an_archive_works_without_the_videos_and_finds_them_again(two):
    a, b, sample = two
    a.post("/api/videos/tags", json=dict(videos=[a.vid], add=["cold"]))
    bid = a.post("/api/bins", json=dict(name="Best")).json()["id"]
    a.post(f"/api/bins/{bid}/clips", json=dict(clips=[dict(video_id=a.vid, start=1, end=2, note="this one")]))
    data = packed(a)
    r = b.post("/api/library/unpack", content=data).json()
    assert (r["videos"], r["added"], r["bins"], r["failed"]) == (1, 1, 1, [])
    v, = b.get("/api/videos").json()
    assert v["missing"] and v["visual"] and v["people"] and v["tags"] == ["cold"] and v["subtitles"] == 1 and v["collection"] == "Winter/Day 1"
    assert str(sample) not in str(one("SELECT path FROM videos WHERE id=?", v["id"])["path"])
    assert b.post("/api/search", json=dict(query="thin ice", options=dict(visual=False))).json()[0]["video_id"] == v["id"]
    assert [p["name"] for p in b.get("/api/people").json()["people"]] == ["Ada"]
    t = b.get(f"/api/videos/{v['id']}/thumb?t=4")
    assert t.status_code == 200 and t.content[8:12] == b"WEBP"
    assert b.get(f"/api/videos/{v['id']}/clip?start=1&end=2").status_code == 409
    again = b.post("/api/library/unpack", content=data).json()
    assert (again["added"], again["filled"], again["bins"]) == (0, 0, 0) and len(b.get("/api/videos").json()) == 1
    assert library.usage(one("SELECT * FROM users WHERE name='liv'"))[0] == 0  # it takes no space until its file is here
    b.post("/api/folders/0/scan")
    assert len(b.get("/api/videos").json()) == 1  # looking through the uploads does not mistake it for a deleted one
    assert put_video(b, sample.read_bytes(), "Called differently now.mkv").json()["id"] == v["id"]
    w, = b.get("/api/videos").json()
    assert not w["missing"] and w["visual"] and w["jobs"].keys() <= {"compress", "speech"} and b.get(f"/api/videos/{v['id']}/clip?start=1&end=2").status_code == 200


def rebuilt(data, change):
    """The same archive with something altered"""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as z, zipfile.ZipFile(out, "w") as w:
        for i in z.infolist():
            w.writestr(i.filename, change(i.filename, z.read(i)))
    return out.getvalue()


def test_an_archive_that_lies_does_no_harm(two):
    a, b, _ = two
    data, before = packed(a), len(rows("SELECT id FROM videos"))
    b.post("/api/library/forget", json=dict(ids=[]))

    def facts(**k):
        return lambda n, x: json.dumps({**json.loads(x), "mark": None, "name": "New", "size": 5, **k}).encode() if n == "videos/0.json" else x

    def arrays(**k):
        def f(n, x):
            if n != "videos/0.npz":
                return facts()(n, x)
            o = io.BytesIO()
            np.savez(o, **{**dict(np.load(io.BytesIO(x))), **k})
            return o.getvalue()
        return f
    r = b.post("/api/library/unpack", content=rebuilt(data, facts(file="../../../../etc/passwd", collection="../../x/..//y"))).json()
    v = one("SELECT * FROM videos WHERE name='New'")
    assert r["added"] == 1 and library.nowhere(v["user_id"]) in __import__("pathlib").Path(v["path"]).parents and ".." not in v["path"].split("/") and v["collection"] == "x/y"
    b.post("/api/library/forget", json=dict(ids=[v["id"]]))
    for bad in (arrays(codes=np.zeros((4, 3), np.uint8)), arrays(shot_id=np.array([0, 0, 1, 99], np.uint32)), arrays(times=np.array([np.nan] * 4, np.float32)), arrays(preview_ends=np.array([0, 1 << 40])),
                arrays(real_codes=np.zeros((2, 128), np.uint8)), arrays(codes=np.array([{"a": 1}], object)), facts(info=5), facts(names={}), facts(size="x"), lambda n, x: x[:50] if n.endswith("npz") else facts()(n, x)):
        r = b.post("/api/library/unpack", content=rebuilt(data, bad))
        assert r.status_code == 200 and len(r.json()["failed"]) == 1 and r.json()["added"] == 0, r.text
    for junk in (b"", b"not a zip", rebuilt(data, lambda n, x: b"[]" if n == "kirinuki.json" else x), rebuilt(data, lambda n, x: b'{"format":9}' if n == "kirinuki.json" else x)):
        assert b.post("/api/library/unpack", content=junk).status_code == 400
    assert len(rows("SELECT id FROM videos")) == before


def test_packs_belong_to_whoever_asked(two):
    a, b, _ = two
    key = a.post("/api/library/pack", json={}).json()["id"]
    assert b.get(f"/api/library/pack/{key}").status_code == 404
    other = b.get("/api/videos").json()[0]["id"]
    assert a.post("/api/library/pack", json=dict(videos=[other])).status_code == 400


def test_missing_files_are_noticed_and_kept_until_told(two, tmp_path):
    a, _, sample = two
    shutil.copy(sample, tmp_path / "One.mkv")
    f = a.post("/api/folders", json=dict(path=str(tmp_path))).json()
    vid = one("SELECT id FROM videos WHERE folder_id=?", f["id"])["id"]
    run("DELETE FROM jobs WHERE video_id=?", vid)
    assert [p["kind"] for p in a.post("/api/library/verify", json=dict(deep=True)).json()["problems"] if p["id"] == vid] == ["unread"]
    assert a.post("/api/library/repair", json=dict(ids=[vid])).json()["queued"] == 1
    assert not [p for p in a.post("/api/library/verify", json={}).json()["problems"] if p["id"] == vid]
    run("DELETE FROM jobs WHERE video_id=?", vid)
    known(vid)
    away = tmp_path.parent / "elsewhere"
    away.mkdir()
    (tmp_path / "One.mkv").rename(away / "One.mkv")
    (tmp_path / "Two.mkv").write_bytes(b"x")
    assert [p["kind"] for p in a.post("/api/library/verify", json={}).json()["problems"]] == ["missing"]
    assert a.post("/api/library/forget", json=dict(ids=[a.vid])).json()["forgotten"] == 0  # its file is there
    g = a.post("/api/folders", json=dict(path=str(away))).json()  # linking the folder it is in now brings it back
    assert g["added"] == 1 and one("SELECT folder_id f, missing m, visual_at v FROM videos WHERE id=?", vid)["f"] == g["id"]
    (away / "One.mkv").write_bytes(b"cut short")
    assert [p["kind"] for p in a.post("/api/library/verify", json={}).json()["problems"]] == ["changed"]
    (away / "One.mkv").unlink()
    a.post("/api/library/verify", json={})
    assert a.post("/api/library/forget", json=dict(ids=[vid])).json()["forgotten"] == 1
    for x in (f, g):
        a.delete(f"/api/folders/{x['id']}")


def test_a_watched_folder_notices_new_files(two, tmp_path):
    a, _, sample = two
    f = a.post("/api/folders", json=dict(path=str(tmp_path))).json()

    def until(want):
        for _ in range(150):
            r = rows("SELECT name,missing FROM videos WHERE folder_id=?", f["id"])
            if [tuple(x.values()) if isinstance(x, dict) else tuple(x) for x in r] == want:
                return True
            time.sleep(.2)
        raise AssertionError(r)
    time.sleep(6)  # it finds out about the folder first
    (tmp_path / "Day 2").mkdir()
    shutil.copyfile(sample, tmp_path / "Day 2" / "Fresh.mkv")
    until([("Fresh", 0)])
    run("DELETE FROM jobs WHERE video_id IN(SELECT id FROM videos WHERE folder_id=?)", f["id"])
    (tmp_path / "Keep.mkv").write_bytes(b"x")
    (tmp_path / "Day 2" / "Fresh.mkv").unlink()
    until([("Fresh", 1)])  # marked, never forgotten by itself
    assert a.patch(f"/api/folders/{f['id']}", json=dict(watch=False)).status_code == 200 and not a.get("/api/folders").json()[0]["watch"]
    a.delete(f"/api/folders/{f['id']}")




def test_newer_versions(monkeypatch):
    from kirinuki import config, news, settings
    if not one("SELECT 1 FROM users WHERE name='nia'"):
        auth.create_user("nia", "long enough", True)
    ida = TestClient(app, headers=H)
    ida.post("/api/login", json=dict(name="nia", password="long enough"))
    said = [dict(tag_name=t, body=f"about {t}", published_at="2027-01-02T00:00:00Z", prerelease=p, draft=False) for t, p in (("v99.1.0", False), ("v99.0", False), ("v100.0.0", True), ("v1.0.0", False), ("models-1", False))]

    class R:
        status_code = 200
        json = staticmethod(lambda: said)
    asked = []
    monkeypatch.setattr(news.httpx, "get", lambda *a, **k: asked.append(k) or R)
    r = ida.post("/api/admin/news").json()
    assert [x["version"] for x in r["newer"]] == ["99.1.0", "99.0.0"] and r["newer"][0]["notes"] == "about v99.1.0"
    news.daily()
    assert len(asked) == 1  # only when asked to
    settings.put("updates", True)
    news.daily()
    assert len(asked) == 1  # and not twice a day
    monkeypatch.setattr(config, "VERSION", "99.1.0")
    assert ida.get("/api/admin/news").json()["newer"] == []
    settings.put("updates", False)
