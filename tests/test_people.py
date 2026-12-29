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
    assert eve.post("/api/people/sort", json={}).json()["joined"] == 0  # it still looks like Ann, but somebody said it is not
    j = eve.post("/api/people/join", json=dict(into=new, ids=[ann])).json()
    got = eve.get(f"/api/people/{new}").json()
    assert (got["faces"], got["name"]) == (3, "Ann Lee")  # the name is not lost, whichever way round they are joined
    log = eve.get("/api/people/log").json()
    assert (log[0]["id"], log[0]["kind"], log[0]["person"]["id"], log[0]["person"]["name"], [w["name"] for w in log[0]["others"]]) == (j["log"], "merge", new, "", ["Ann Lee"])
    assert eve.post("/api/people/log/undo", json=dict(id=j["log"])).json() == dict(restored=1, lost=0)
    assert eve.post("/api/people/log/undo", json=dict(id=j["log"])).status_code == 404 and eve.get("/api/people/log").json()[0]["undone"]
    back = {x["name"]: x["faces"] for x in eve.get("/api/people?all=true").json()["people"] if x["kind"] == "real"}
    assert back == {"": 1, "Ann Lee": 2, "Bob": 2}
    ann = next(x["id"] for x in eve.get("/api/people?all=true").json()["people"] if x["name"] == "Ann Lee")
    eve.post("/api/people/join", json=dict(into=ann, ids=[new]))
    eve.patch(f"/api/people/{p['Bob']['id']}", json=dict(name="ann lee"))  # the same name joins
    q = eve.get("/api/people?all=true").json()["people"]
    assert [x["faces"] for x in q if x["name"].lower() == "ann lee"] == [5]
    drawn = next(x["id"] for x in q if x["kind"] == "drawn")
    assert eve.post("/api/people/join", json=dict(into=q[0]["id"], ids=[drawn])).status_code == 400
    people.save(eve.vids[0], [])  # looked at again: nobody there now
    assert [x["faces"] for x in eve.get("/api/people?all=true").json()["people"] if x["name"]] == [2]


def test_split_people_come_together_or_are_offered(eve):
    """Two halves of one person, less alike than a new video's faces have to be"""
    a, b = eve.vids
    base, off = r.normal(size=128), r.normal(size=128)
    unit = lambda v: v / np.linalg.norm(v)  # noqa: E731
    base, off = unit(base), unit(off)
    other = lambda like: unit(base * like + unit(off - (off @ base) * base) * (1 - like ** 2) ** .5)  # noqa: E731
    uid = eve.get("/api/me").json()["id"]

    def put(vid, *who):
        run("DELETE FROM people WHERE user_id=?", uid)
        run("DELETE FROM faces")
        for w, at in who:
            some = found(*((t, "real", w) for t in at))
            pid = run("INSERT INTO people(user_id,kind,total,count) VALUES(?,?,?,0)", uid, "real", np.zeros(128, np.float32).tobytes()).lastrowid
            people._add(pid, w.astype(np.float32) * len(at), len(at))
            for f in some:
                run("INSERT INTO faces(video_id,person_id,time,kind,x,y,w,h,sure,code) VALUES(?,?,?,'real',.4,.3,.1,.2,.9,?)", vid, pid, f[0], faces.pack(f[4]))
    put(a, (base, (1, 2, 3)), (other(.7), (5, 6, 7)))
    assert people.again(uid, .3) == 0 and people.again(uid) == 1
    put(a, (base, (1, 2, 3)), (other(.7), (1, 2, 7)))  # both in one picture: two people, however alike
    assert people.again(uid) == 0 and eve.get("/api/people/alike").json()["groups"] == []
    put(a, (base, (1, 2, 3)), (other(.52), (5, 6, 7)))
    assert people.again(uid) == 0
    g = eve.get("/api/people/alike").json()["groups"]
    assert len(g) == 1 and len(g[0]["maybe"]) == 1 and len(g[0]["person"]["samples"]) == 3
    assert eve.post("/api/people/apart", json=dict(id=g[0]["person"]["id"], ids=[g[0]["maybe"][0]["id"]])).status_code == 200
    assert eve.get("/api/people/alike").json()["groups"] == []
    assert people.again(uid, -.15) == 0
    log = eve.get("/api/people/log").json()[0]  # dismissed by mistake: it is asked again
    assert log["kind"] == "apart" and eve.post("/api/people/log/undo", json=dict(id=log["id"])).status_code == 200
    assert len(eve.get("/api/people/alike").json()["groups"]) == 1


def test_folders_and_order(eve):
    ids = [p["id"] for p in eve.get("/api/people").json()["people"]]
    f = eve.post("/api/people/folders", json=dict(name=" Main  cast ")).json()["id"]
    eve.post("/api/people/put", json=dict(ids=ids[:1], folder=f))
    eve.post("/api/people/order", json=dict(ids=ids[::-1]))
    d = eve.get("/api/people").json()
    assert d["folders"] == [dict(id=f, name="Main cast")]
    assert {p["id"]: (p["folder"], p["place"]) for p in d["people"]} == {ids[0]: (f, 1), ids[1]: (None, 0)}
    assert eve.post("/api/people/put", json=dict(ids=ids, folder=f + 1)).status_code == 404
    assert eve.patch(f"/api/people/folders/{f}", json=dict(name="Extras")).status_code == 200
    assert eve.delete(f"/api/people/folders/{f}").status_code == 200
    d = eve.get("/api/people").json()
    assert d["folders"] == [] and [p["folder"] for p in d["people"]] == [None, None]


def test_faces_that_were_found_twice_are_cleaned_up_once(eve, monkeypatch):
    a, b = eve.vids
    people.save(a, found((1, "real", face(r.normal(size=128))), (1, "drawn", face(r.normal(size=768))), (5, "drawn", face(r.normal(size=768)))))
    monkeypatch.setattr(people, "kinds", lambda codes, shot, n: ["real", "drawn", "real"])
    uid, kept = eve.get("/api/me").json()["id"], lambda: [(f["time"], f["kind"]) for f in rows("SELECT time,kind FROM faces WHERE video_id=? ORDER BY time,kind", a)]
    people.again(uid)
    assert kept() == [(1, "drawn"), (1, "real"), (5, "drawn")]
    run("UPDATE videos SET faces_twice=1 WHERE id=?", a)
    people.again(uid)
    assert kept() == [(1, "real"), (5, "drawn")] and not one("SELECT 1 FROM videos WHERE faces_twice=1")
    assert not one("SELECT 1 FROM people WHERE count<=0")


def test_kind_of_each_shot(monkeypatch):
    """A shot differs from its video only when it is clear"""
    from kirinuki import models, quant
    say = np.array([.1, .1, .1, -.01, -.2])
    monkeypatch.setattr(models, "embed_text", lambda t: np.array([1.0 if "cartoon" in t else 0.0]))
    monkeypatch.setattr(models, "engine", lambda: "large")
    monkeypatch.setattr(quant, "unpack", lambda codes: codes)
    assert people.kinds(say[:, None], np.arange(5), 5) == ["drawn", "drawn", "drawn", "drawn", "real"]


def test_others_see_nothing(eve):
    people.save(eve.vids[0], found((1, "real", face(r.normal(size=128)))))
    p = eve.get("/api/people?all=true").json()["people"][0]
    with TestClient(app, headers=H) as c:
        c.post("/api/login", json=dict(name="mal", password="long enough"))
        assert c.get("/api/people").json()["people"] == []
        for m, url, body in (("GET", f"/people/{p['id']}", None), ("PATCH", f"/people/{p['id']}", dict(name="x")), ("GET", f"/faces/{p['face']}", None),
                             ("POST", "/people/faces", dict(ids=[p["face"]])), ("POST", "/people/join", dict(into=p["id"], ids=[])), ("POST", "/people/apart", dict(id=p["id"], ids=[])), ("POST", "/people/log/undo", dict(id=1))):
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


def test_all_suggestions_at_once_and_back(eve):
    uid = eve.get("/api/me").json()["id"]
    run("DELETE FROM people WHERE user_id=?", uid)
    run("DELETE FROM faces")
    q = np.linalg.qr(r.normal(size=(128, 24)))[0].T
    a, n = eve.vids[0], 0

    def put(v, at, name=""):
        pid = run("INSERT INTO people(user_id,kind,name,total,count) VALUES(?,'real',?,?,?)", uid, name, (v * len(at)).astype(np.float32).tobytes(), len(at)).lastrowid
        for t in at:
            run("INSERT INTO faces(video_id,person_id,time,kind,x,y,w,h,sure,code) VALUES(?,?,?,'real',.4,.3,.1,.2,.9,?)", a, pid, t, faces.pack(v))
        return pid
    main = put(q[0], [n + i for i in range(9)])
    near = [put(q[0] * .52 + q[k] * (1 - .52 ** 2) ** .5, [100 + 10 * k + i for i in range(3)], name) for k, name in zip(range(1, 11), ["Ann", "Bob"] + [""] * 8)]
    g = eve.get("/api/people/alike").json()["groups"]
    assert g[0]["person"]["id"] == main and len(g[0]["maybe"]) == 10 and g[0]["maybe"][0]["like"] == pytest.approx(.52, abs=.01)  # however many there are
    lv = eve.get("/api/people/alike/levels").json()
    assert lv[0] == dict(least=0, groups=1, people=9) and lv[-1]["people"] == 0  # Ann and Bob cannot both be the same person
    got = eve.post("/api/people/alike/merge", json=dict(least=0)).json()
    assert got["joined"] == 9 and len(eve.get("/api/people?least=1").json()["people"]) == 2
    log = eve.get("/api/people/log").json()[0]
    assert (log["kind"], log["batch"], log["of"], log["left"], len(log["others"])) == ("all", got["batch"], 1, 1, 9)
    assert eve.post("/api/people/log/undo", json=dict(batch=got["batch"])).json() == dict(restored=9, lost=0)
    assert sorted((p["name"], p["faces"]) for p in eve.get("/api/people?least=1").json()["people"]) == sorted([("", 9), ("Ann", 3), ("Bob", 3)] + [("", 3)] * 8)
    assert len(eve.get("/api/people/alike").json()["groups"][0]["maybe"]) == 10  # and they are offered again
    # What was joined and then joined again comes apart from wherever it is now, and nothing is invented when its faces are gone
    one_, two = (eve.post("/api/people/join", json=dict(into=x, ids=[y])).json()["log"] for x, y in ((near[4], near[5]), (near[6], near[4])))
    assert eve.post("/api/people/log/undo", json=dict(id=one_)).json()["restored"] == 1
    assert one("SELECT count FROM people WHERE id=?", near[6])["count"] == 6
    run("DELETE FROM faces")
    assert eve.post("/api/people/log/undo", json=dict(id=two)).status_code == 409


def test_unclear_real_faces_make_nobody_and_join_nobody(eve):
    uid = eve.get("/api/me").json()["id"]
    run("DELETE FROM people WHERE user_id=?", uid)
    run("DELETE FROM faces")
    q = np.linalg.qr(r.normal(size=(128, 4)))[0].T
    box, mixed = np.array([.4, .3, .5, .5]), q[0] * .7 + q[2] * .714
    people.save(eve.vids[0], [(t, "real", box, .9, q[0]) for t in (1, 2, 3)] + [(5, "real", box, .8, mixed), (6, "real", box, .8, q[3]), (3, "real", box, .8, mixed)])
    got = [(f["time"], bool(f["person_id"])) for f in rows("SELECT time,person_id FROM faces ORDER BY time,sure DESC")]
    assert got == [(1, True), (2, True), (3, True), (3, False), (5, True), (6, False)]  # not twice in one picture, and not a stranger
    assert [p["faces"] for p in eve.get("/api/people?all=true").json()["people"]] == [4]
    _, mean = people._everybody(uid, "real")
    assert mean[0] @ q[0] == pytest.approx(1, abs=.01)  # the unclear one did not move the middle
    # Sorted by an older version: done anew once, but not for people the user has named
    for name, sure in (("", .8), ("Ann", .8)):
        run("UPDATE people SET name=? WHERE user_id=?", name, uid)
        run("UPDATE faces SET person_id=(SELECT id FROM people WHERE user_id=?)", uid)
        run("UPDATE people SET count=6, total=? WHERE user_id=?", (q[0] * 3 + mixed * 2 + q[3]).astype(np.float32).tobytes(), uid)
        run("UPDATE videos SET faces_twice=2 WHERE id=?", eve.vids[0])
        people.again(uid)
        assert one("SELECT count(*) n FROM faces WHERE person_id IS NULL")["n"] == (0 if name else 2)
        assert one("SELECT count FROM people WHERE user_id=?", uid)["count"] == (6 if name else 4)


def test_finding_is_queued_and_all_can_be_forgotten(eve):
    assert eve.post("/api/people/find", json=dict(kind="evil")).status_code == 400
    assert eve.post("/api/people/find", json=dict(kind="real", new=False)).json()["videos"] == 2
    assert eve.delete("/api/people").status_code == 200
    assert not rows("SELECT 1 FROM faces") and not rows("SELECT 1 FROM people") and eve.get("/api/people").json()["looked"] == 0


def test_real_faces(tmp_path):
    x = np.zeros((360, 640, 3), np.uint8)
    assert faces.find(x, "real") == [] and faces.find(x, "drawn") == []
