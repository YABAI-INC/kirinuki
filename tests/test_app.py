import time

import pytest
from fastapi.testclient import TestClient

from kirinuki import auth, jobs, settings
from kirinuki.db import one, rows, run
from kirinuki.main import app
from conftest import put_video

H = {"x-kirinuki": "1"}


def client(name, pw="password123"):
    c = TestClient(app, headers=H)
    assert c.post("/api/login", json=dict(name=name, password=pw)).status_code == 200
    return c


@pytest.fixture(scope="module")
def live(sample):
    with TestClient(app, headers=H):
        auth.create_user("ann", "password123", True)
        auth.create_user("bob", "password123")
        ann, bob = client("ann"), client("bob")
        r = put_video(ann, sample.read_bytes(), "../../evil/sample.mkv", "Show")
        assert r.status_code == 200, r.text
        for _ in range(600):
            j = ann.get("/api/jobs").json()
            if not j["counts"].get("queued") and not j["counts"].get("running"):
                break
            time.sleep(0.2)
        assert set(j["counts"]) == {"done"}, j
        yield ann, bob, r.json()["id"]


def test_needs_login_and_header():
    c = TestClient(app)
    assert c.get("/api/videos").status_code == 401
    assert c.post("/api/login", json=dict(name="x", password="y")).status_code == 403
    assert TestClient(app, base_url="http://evil.example", headers=H).get("/api/me").status_code == 400


def test_visual_search(live):
    ann, _, vid = live
    for q, lo, hi in (("a plain red screen", 0, 4), ("a plain blue screen", 4, 8), ("tv color bars test pattern", 8, 12)):
        h = ann.post("/api/search", json=dict(query=q, options=dict(subtitles=False, speech=False))).json()[0]
        assert h["video_id"] == vid and lo - 0.1 <= h["start"] and h["end"] <= hi + 0.1, (q, h)


def test_dialogue_search_modes_and_toggles(live):
    ann, _, _ = live

    def go(q, **o):
        return ann.post("/api/search", json=dict(query=q, options=dict(visual=False, **o))).json()
    assert go("dragon fly")[0]["lines"][0]["text"] == "The dragons are flying"  # stemming
    assert go("travel time", mode="phrase") == [] and len(go("time travel", mode="phrase")) == 1
    assert go("dragon", subtitles=False) == []
    for nasty in ('"', "a OR", "NEAR(", "*", "'; DROP TABLE lines;--", ""):
        assert isinstance(go(nasty), list)


def test_similar_excludes_itself(live):
    ann, _, vid = live
    r = ann.post("/api/search", json=dict(like=dict(video_id=vid, time=1))).json()
    assert r and all(h["start"] > 3 for h in r)


def test_users_cannot_reach_each_other(live):
    ann, bob, vid = live
    assert bob.get("/api/videos").json() == []
    assert bob.post("/api/search", json=dict(query="red dragons flying")).json() == []
    assert bob.post("/api/search", json=dict(query="red", options=dict(videos=[vid]))).json() == []
    assert bob.get("/api/jobs").json()["jobs"] == []
    for method, url, body in (("GET", f"/api/videos/{vid}/thumb", None), ("GET", f"/api/videos/{vid}/clip?start=0&end=1", None),
                              ("GET", f"/api/videos/{vid}/lines", None), ("DELETE", f"/api/videos/{vid}", None),
                              ("PATCH", f"/api/videos/{vid}", dict(name="x")),
                              ("POST", "/api/reindex", dict(videos=[vid], kinds=["visual"])),
                              ("POST", "/api/search", dict(like=dict(video_id=vid, time=1)))):
        assert bob.request(method, url, json=body).status_code == 404, url
    assert bob.post("/api/folders", json=dict(path="/")).status_code == 403
    assert bob.get("/api/users").status_code == 403
    assert len(ann.get("/api/videos").json()) == 1


def test_clips_and_exports(live):
    ann, _, vid = live
    for f, sig in (("mp4", b"ftyp"), ("hevc", b"ftyp"), ("mkv", b"\x1aE\xdf\xa3"), ("gif", b"GIF8"), ("png", b"PNG"), ("mp3", b"")):
        r = ann.get(f"/api/videos/{vid}/clip?start=1&end=3&format={f}&height=240&download=1")
        assert r.status_code == 200 and sig in r.content[:16], (f, r.text[:200])
    assert ann.get(f"/api/videos/{vid}/thumb?t=2&w=160").headers["content-type"] == "image/webp"
    assert ann.get(f"/api/videos/{vid}/clip?start=5&end=2").status_code == 400


def test_bad_upload_leaves_nothing(live):
    ann, _, _ = live
    from kirinuki import config
    assert put_video(ann, b"not a video", "fake.mkv").status_code == 400
    assert put_video(ann, b"MZ", "x.exe").status_code == 400
    assert [f.name for f in (config.DATA / "uploads").rglob("*") if f.is_file()] == ["sample.mkv"]


def test_folder_link_scan_and_removal_keeps_files(live, sample, tmp_path):
    ann, _, _ = live
    jobs.pause(True)
    try:
        (tmp_path / "S1").mkdir()
        f = tmp_path / "S1" / "ep.mkv"
        f.write_bytes(sample.read_bytes())
        r = ann.post("/api/folders", json=dict(path=str(tmp_path))).json()
        assert r["added"] == 1
        assert ann.post("/api/folders", json=dict(path=str(tmp_path / "S1"))).status_code == 409
        v = next(v for v in ann.get("/api/videos").json() if v["name"] == "ep")
        assert v["collection"] == "S1"
        ann.delete(f"/api/folders/{r['id']}")
        assert f.exists() and len(ann.get("/api/videos").json()) == 1
    finally:
        jobs.pause(False)


def test_password_change_ends_sessions_and_lockout(live):
    auth.create_user("cat", "password123")
    c = client("cat")
    assert c.post("/api/password", json=dict(old="password123", new="another-pass")).status_code == 200
    assert c.get("/api/me").status_code == 401
    codes = [TestClient(app, headers=H).post("/api/login", json=dict(name="cat", password="nope")).status_code for _ in range(11)]
    assert codes[0] == 401 and codes[-1] == 429


def test_move_to_front_is_scoped_to_owner(live, tmp_path, sample):
    ann, bob, vid = live
    jobs.pause(True)
    try:
        for k in ("visual", "subtitles"):
            ann.post("/api/reindex", json=dict(videos=[vid], kinds=[k]))
        ids = [j["id"] for j in ann.get("/api/jobs").json()["jobs"] if j["status"] == "queued"]
        bob.post("/api/jobs/front", json=dict(ids=ids[-1:]))
        assert [j["id"] for j in ann.get("/api/jobs").json()["jobs"] if j["status"] == "queued"] == ids
        ann.post("/api/jobs/front", json=dict(ids=ids[-1:]))
        assert ann.get("/api/jobs").json()["jobs"][0]["id"] == ids[-1]
        ann.post("/api/jobs/cancel", json=dict(ids=ids))
    finally:
        jobs.pause(False)


def test_cancelling_some_tasks_leaves_the_rest(live):
    ann, bob, vid = live
    state = lambda: {j["id"]: j["status"] for j in ann.get("/api/jobs").json()["jobs"]}
    jobs.pause(True)
    try:
        ann.post("/api/reindex", json=dict(videos=[vid], kinds=["visual", "subtitles", "speech"]))
        a, b, c = [i for i, s in state().items() if s == "queued"]
        bob.post("/api/jobs/cancel", json=dict(ids=[a, b]))
        assert [state()[i] for i in (a, b, c)] == ["queued"] * 3
        ann.post("/api/jobs/cancel", json=dict(ids=[a, b]))
        assert [state()[i] for i in (a, b, c)] == ["cancelled", "cancelled", "queued"]
        ann.post("/api/jobs/retry", json=dict(ids=[a]))  # what Undo does
        assert [state()[i] for i in (a, b, c)] == ["queued", "cancelled", "queued"]
        ann.post("/api/jobs/cancel", json=dict(ids=[a, c]))
    finally:
        jobs.pause(False)


def test_a_running_search_says_how_far_it_is(live, monkeypatch):
    from kirinuki import quant, search
    ann, bob, _ = live
    seen, scores = [], quant.scores
    monkeypatch.setattr(quant, "scores", lambda *a: (seen.append((ann.get("/api/search/progress").json(), bob.get("/api/search/progress").json())), scores(*a))[1])
    search._cache.clear()
    assert ann.post("/api/search", json=dict(query="a plain red screen")).json()
    assert seen[0] == (dict(what="load", done=0, total=1), None)
    assert ann.get("/api/search/progress").json() is None and not search.progress


def test_hardware_is_visible_but_only_admins_change_it(live):
    ann, bob, _ = live
    r = bob.get("/api/hardware").json()
    assert all(names[-1] == "cpu" for m in (r["decode"], r["encode"]) for names in m.values())
    assert bob.post("/api/hardware", json=dict(prefer="cpu")).status_code == 403
    assert ann.post("/api/hardware", json=dict(prefer="nonsense")).status_code == 400
    assert ann.post("/api/hardware", json=dict(prefer="cpu")).json()["decode"]["hevc/10"] == ["cpu"]
    assert ann.post("/api/hardware", json=dict(prefer="auto")).json()["prefer"] == "auto"


def test_only_admins_change_the_search_model(live, monkeypatch):
    ann, bob, _ = live
    monkeypatch.delenv("KIRINUKI_ENGINE", raising=False)
    was = ann.get("/api/hardware").json()["engine"]
    other = "small" if was == "large" else "large"
    renewed = []
    monkeypatch.setattr("kirinuki.library.renew", lambda: renewed.append(1) or 0)
    assert bob.post("/api/hardware", json=dict(engine=other)).status_code == 403
    assert ann.post("/api/hardware", json=dict(engine="nonsense")).status_code == 400
    try:
        assert ann.post("/api/hardware", json=dict(engine=other)).json()["engine"] == other and len(renewed) == 1
        ann.post("/api/hardware", json=dict(engine=other))
        assert len(renewed) == 1, "choosing the model in use reads nothing again"
        monkeypatch.setenv("KIRINUKI_ENGINE", other)
        assert ann.post("/api/hardware", json=dict(engine=was)).status_code == 400
    finally:
        monkeypatch.delenv("KIRINUKI_ENGINE", raising=False)
        ann.post("/api/hardware", json=dict(engine=was))


def test_prepared_clip_is_made_once(live, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from kirinuki import clips
    ann, _, vid = live
    made, real = [], clips._make
    monkeypatch.setattr(clips, "_make", lambda *a: made.append(1) or time.sleep(0.2) or real(*a))
    url = f"/api/videos/{vid}/clip?start=2.5&end=4.5&height=200"
    with ThreadPoolExecutor(4) as pool:
        got = [f.result() for f in [pool.submit(ann.get, url + x) for x in ("&prepare=true", "", "", "&download=true")]]
    assert sorted(r.status_code for r in got) == [200, 200, 200, 204] and made == [1] and not clips._busy
    assert got[3].headers["content-disposition"].startswith("attachment")
    part = ann.get(url, headers={"range": "bytes=0-99"})
    assert part.status_code == 206 and len(part.content) == 100  # seeking in the player needs this


def test_clips_close_together_become_one():
    """Each is joined with everything near it, also when it is what closes the gap between two better ones"""
    from kirinuki import search

    def joined(*clips, **o):
        out, count, o = [], {}, dict(merge=5, max_len=1e4, **o) if "max_len" not in o else dict(merge=5, **o)
        for n, (v, a, b) in enumerate(clips):
            h = dict(video_id=v, start=a, end=b, score=-n, lines=[n])
            if not search._joined(out, h, o, count):
                out.append(h)
                count[v] = count.get(v, 0) + 1
        assert count == {v: sum(x["video_id"] == v for x in out) for v in count}
        return [(x["video_id"], x["start"], x["end"], sorted(x["lines"])) for x in out]
    assert joined((1, 0, 2), (1, 10, 12), (2, 4, 6)) == [(1, 0, 2, [0]), (1, 10, 12, [1]), (2, 4, 6, [2])]
    assert joined((1, 10, 12), (1, 0, 2), (1, 5, 7)) == [(1, 0, 12, [0, 1, 2])]
    assert joined((1, 0, 2), (1, 5, 7), max_len=6) == [(1, 0, 2, [0]), (1, 5, 7, [1])]  # not longer than asked for


def test_estimates_follow_the_speed_of_earlier_tasks(live):
    ann, bob, vid = live
    before = rows("SELECT * FROM paces")
    seen = lambda: {j["kind"]: j for j in ann.get("/api/jobs").json()["jobs"] if j["status"] in ("queued", "running")}
    jobs.pause(True)
    try:
        run("DELETE FROM paces")
        run("UPDATE videos SET duration=100 WHERE id=?", vid)
        ann.post("/api/reindex", json=dict(videos=[vid], kinds=["visual", "subtitles", "speech"]))
        q = ann.get("/api/jobs").json()
        assert not q["known"] and seen()["visual"]["left"] is None and seen()["visual"]["ends"] is None
        now = seen()
        how = one(f"SELECT {jobs.WORK} FROM jobs JOIN videos v ON v.id=video_id WHERE jobs.id=?", now["speech"]["id"])["how"]
        run("INSERT INTO paces VALUES('visual','',0,20,1000)")
        guess, q = seen()["speech"]["left"], ann.get("/api/jobs").json()
        assert q["known"] == 1 and guess == pytest.approx(.0306 * 100 * 20 / 14.2, rel=.01)  # never timed here: scaled by what was
        run("INSERT INTO paces VALUES('speech',?,0,50,1000)", how)
        now, q = seen(), ann.get("/api/jobs").json()
        assert (now["visual"]["left"], now["speech"]["left"], now["subtitles"]["left"]) == (2, 5, 0)
        assert now["subtitles"]["ends"] == now["visual"]["ends"] and q["known"] == 2 and q["left"] == 7  # one after the other, subtitles alongside
        assert bob.get("/api/jobs").json()["left"] is None
        # Half done after 10 s: its own speed counts now, and what comes after it waits for that long
        run("UPDATE jobs SET status='running', progress=.5, started=? WHERE id=?", time.time() - 10, now["visual"]["id"])
        now = seen()
        assert now["visual"]["left"] == pytest.approx(10, abs=.5) and now["speech"]["ends"] == pytest.approx(15, abs=.5)
        jobs.finish(now["visual"]["id"], "done", "", 4)
        p = one("SELECT * FROM paces WHERE kind='visual'")
        assert (p["seconds"], p["work"]) == (23.6, 1080)
        settings.put("work_here", False)  # nobody to do it, so no end in sight
        assert seen()["speech"]["ends"] is None and seen()["speech"]["left"] == 5
    finally:
        settings.put("work_here", True)
        ann.post("/api/jobs/cancel", json=dict(ids=[]))
        run("DELETE FROM paces")
        for r in before:
            run("INSERT INTO paces VALUES(?,?,?,?,?)", *r.values())
        jobs.pause(False)
