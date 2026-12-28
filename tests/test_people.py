"""People: found by a job, sorted, named, corrected, searched for, forgotten."""
import base64
import io

import numpy as np
import pytest
from conftest import put_video
from fastapi.testclient import TestClient

from kirinuki import auth, faces, library, people
from kirinuki.db import one, rows, run
from kirinuki.main import app

H = {"x-kirinuki": "1"}
r = np.random.default_rng(5)


def face(who, noise=.4):
    v = who + r.normal(size=len(who)) * noise
    return v / np.linalg.norm(v)


def found(*seen):
    return [(t, kind, np.array([.4, .3, .5, .5]), .9, v) for t, kind, v in seen]


@pytest.fixture(scope="module")
def eve(sample):
    if not one("SELECT 1 FROM users"):
        auth.create_user("root", "long enough", True)
    auth.create_user("eve", "long enough")
    auth.create_user("mal", "long enough")
    out = []
    with TestClient(app, headers=H) as c:
        c.post("/api/login", json=dict(name="eve", password="long enough"))
        c.vids = []
        for n in ("a", "b"):
            vid = put_video(c, sample.read_bytes() + n.encode(), f"{n}.mkv").json()["id"]
            run("DELETE FROM jobs WHERE video_id=?", vid)
            t = np.arange(12, dtype=np.float32) + .5
            library.save_visual(vid, dict(shots=np.array([[0, 4], [4, 8], [8, 12]], np.float32), times=t, shot_id=(t // 4).astype(np.uint32),
                                          codes=r.integers(0, 256, (12, 512), np.uint8).astype(np.uint8)))
            c.vids.append(vid)
        yield c


def test_sorting_naming_and_searching(eve):
    ann, bob, zoe = (r.normal(size=n) for n in (128, 128, 768))
    a, b = eve.vids
    people.save(a, found((1, "real", face(ann)), (5, "real", face(ann)), (5, "real", face(bob)), (9, "drawn", face(zoe))))
    people.save(b, found((1, "real", face(bob)), (9, "real", face(ann)), (9, "drawn", face(zoe))))
    assert len(rows("SELECT 1 FROM people WHERE user_id=?", eve.get("/api/me").json()["id"])) == 3
    assert [p["faces"] for p in eve.get("/api/people").json()["people"]] == [3]  # the others were seen only twice
    every = eve.get("/api/people?all=true").json()
    assert every["looked"] == 2 and sorted(p["faces"] for p in every["people"]) == [2, 2, 3]
    pa = next(p for p in every["people"] if p["faces"] == 3)["id"]
    pb = next(p for p in every["people"] if p["faces"] == 2 and p["kind"] == "real")["id"]
    assert eve.patch(f"/api/people/{pa}", json=dict(name=" Ann  Lee ")).status_code == 200
    eve.patch(f"/api/people/{pb}", json=dict(name="Bob"))
    find = lambda **o: {(h["video_id"], int(h["start"])) for h in eve.post("/api/search", json=dict(options=o)).json()}  # noqa: E731
    assert find(people=[pa]) == {(a, 0), (a, 4), (b, 8)}
    assert find(people=[pa, pb]) == {(a, 4)}
    assert find(people=[pa, pb], people_mode="any") == {(a, 0), (a, 4), (b, 8), (b, 0)}
    assert find(people=[pa], videos=[b]) == {(b, 8)}
    assert find(people=[pa], within=[[a, 4.5, 6]]) == {(a, 4)}
    hits = eve.post("/api/search", json=dict(query="red", options=dict(people=[pb], subtitles=False, speech=False))).json()
    assert {(h["video_id"], int(h["start"])) for h in hits} == {(a, 4), (b, 0)}
    assert {p["name"] for h in hits for p in h["people"]} == {"Ann Lee", "Bob"}
    assert eve.get(f"/api/faces/{hits[0]['people'][0]['face']}").headers["content-type"] == "image/webp"


def test_correcting(eve):
    p = {x["name"]: x for x in eve.get("/api/people?all=true").json()["people"]}
    ann = p["Ann Lee"]["id"]
    seen = eve.get(f"/api/people/{ann}").json()["seen"]
    new = eve.post("/api/people/faces", json=dict(ids=[seen[0]["id"]])).json()["id"]
    assert eve.get(f"/api/people/{ann}").json()["faces"] == 2 and eve.get(f"/api/people/{new}").json()["faces"] == 1
    assert eve.post("/api/people/sort").json()["joined"] == 1  # it still looks like Ann
    assert eve.get(f"/api/people/{ann}").json()["faces"] == 3
    eve.patch(f"/api/people/{p['Bob']['id']}", json=dict(name="ann lee"))  # the same name joins
    q = eve.get("/api/people?all=true").json()["people"]
    assert [x["faces"] for x in q if x["name"].lower() == "ann lee"] == [5]
    drawn = next(x["id"] for x in q if x["kind"] == "drawn")
    assert eve.post("/api/people/join", json=dict(into=q[0]["id"], ids=[drawn])).status_code == 400
    people.save(eve.vids[0], [])  # looked at again: nobody there now
    assert [x["faces"] for x in eve.get("/api/people?all=true").json()["people"] if x["name"]] == [2]


def test_others_see_nothing(eve):
    p = eve.get("/api/people?all=true").json()["people"][0]
    with TestClient(app, headers=H) as c:
        c.post("/api/login", json=dict(name="mal", password="long enough"))
        assert c.get("/api/people").json()["people"] == []
        for m, url, body in (("GET", f"/people/{p['id']}", None), ("PATCH", f"/people/{p['id']}", dict(name="x")), ("GET", f"/faces/{p['face']}", None),
                             ("POST", "/people/faces", dict(ids=[p["face"]])), ("POST", "/people/join", dict(into=p["id"], ids=[]))):
            assert c.request(m, "/api" + url, json=body).status_code == 404, url
        assert c.post("/api/search", json=dict(options=dict(people=[p["id"]]))).json() == []


def test_searching_with_a_picture(eve):
    from PIL import Image
    f = io.BytesIO()
    Image.new("RGB", (320, 180), "red").save(f, "PNG")
    pic = "data:image/png;base64," + base64.b64encode(f.getvalue()).decode()
    assert len(eve.post("/api/search", json=dict(picture=pic)).json()) == 6
    assert len(eve.post("/api/search", json=dict(picture=pic, query="a red wall", options=dict(w_picture=.3))).json()) == 6
    assert eve.post("/api/search/faces", json=dict(picture=pic)).json() == []
    for bad in ("nonsense!", base64.b64encode(b"not a picture").decode()):
        assert eve.post("/api/search", json=dict(picture=bad)).status_code == 400
    assert eve.post("/api/search", json=dict(picture=pic, face=0)).status_code == 400


def test_finding_is_queued_and_all_can_be_forgotten(eve):
    assert eve.post("/api/people/find", json=dict(kind="evil")).status_code == 400
    assert eve.post("/api/people/find", json=dict(kind="real", new=False)).json()["videos"] == 2
    assert eve.delete("/api/people").status_code == 200
    assert not rows("SELECT 1 FROM faces") and not rows("SELECT 1 FROM people") and eve.get("/api/people").json()["looked"] == 0


def test_real_faces(tmp_path):
    x = np.zeros((360, 640, 3), np.uint8)
    assert faces.find(x, "real") == [] and faces.find(x, "drawn") == []
