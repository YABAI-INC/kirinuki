"""Review links: people without an account see the clips of one bin and nothing else."""
import time

import pytest
from conftest import put_video
from fastapi.testclient import TestClient

from kirinuki import auth, jobs, review
from kirinuki.db import one, run
from kirinuki.main import app

H = {"x-kirinuki": "1"}
ANN, BOB = "a" * 20, "b" * 20


@pytest.fixture(scope="module")
def owner(sample):
    auth.create_user("rosa", "long enough", True)
    with TestClient(app, headers=H) as c:
        c.post("/api/login", json=dict(name="rosa", password="long enough"))
        jobs.pause(True)
        c.vid = put_video(c, sample.read_bytes(), "Secret client.mkv").json()["id"]
        c.bin = c.post("/api/bins", json=dict(name="Selects")).json()["id"]
        c.post(f"/api/bins/{c.bin}/clips", json=dict(clips=[dict(video_id=c.vid, start=1, end=2, note="mine"), dict(video_id=c.vid, start=3, end=5)]))
        other = c.post("/api/bins", json=dict(name="Private")).json()["id"]
        c.post(f"/api/bins/{other}/clips", json=dict(clips=[dict(video_id=c.vid, start=0, end=1)]))
        c.other = c.get(f"/api/bins/{other}").json()["clips"][0]["id"]
        yield c
        jobs.pause(False)


def link(owner, **how):
    assert owner.post(f"/api/bins/{owner.bin}/reviews", json=how).status_code == 200
    return "/api/review/" + owner.get(f"/api/bins/{owner.bin}/reviews").json()["links"][0]["url"].rsplit("/", 1)[1]


def test_a_visitor_watches_comments_and_decides(owner):
    at, guest = link(owner), TestClient(app, headers=H)
    r = guest.get(at, params=dict(visitor=ANN)).json()
    assert r["title"] == "Selects" and [c["name"] for c in r["clips"]] == ["Secret client"] * 2 and r["clips"][0]["note"] == "mine"
    a, b = (c["id"] for c in r["clips"])
    v = guest.get(f"{at}/clip/{a}")
    assert v.status_code == 200 and v.headers["content-type"] == "video/mp4" and guest.get(f"{at}/thumb/{b}").status_code == 200
    say = lambda who, **k: guest.post(f"{at}/notes", json=dict(dict(name="Ann" if who == ANN else "Bob", visitor=who, clip=a), **k)).status_code  # noqa: E731
    assert [say(ANN, text="Too dark", at=.5), say(ANN, verdict="yes"), say(ANN, verdict="no"), say(BOB, verdict="yes")] == [200] * 4
    assert say(ANN) == 400 and say(ANN, text=" ") == 400 and say(ANN, verdict="maybe") == 400
    notes = guest.get(at, params=dict(visitor=ANN)).json()["notes"]
    assert [(n["name"], n["text"], n["verdict"], n["mine"]) for n in notes] == [("Ann", "Too dark", "", True), ("Ann", "", "no", True), ("Bob", "", "yes", False)]
    assert guest.delete(f"{at}/notes/{notes[2]['id']}", params=dict(visitor=ANN)).status_code == 404  # Bob's
    assert say(ANN, clear=True) == 200 and guest.delete(f"{at}/notes/{notes[0]['id']}", params=dict(visitor=ANN)).status_code == 200
    f = owner.get(f"/api/bins/{owner.bin}").json()["feedback"]
    assert [(n["name"], n["verdict"]) for n in f] == [("Bob", "yes")] and "visitor" not in f[0]
    owner.delete(f"/api/bins/{owner.bin}/feedback/{f[0]['id']}")
    assert not owner.get(f"/api/bins/{owner.bin}").json()["feedback"]


def test_a_link_opens_nothing_else(owner):
    at, guest = link(owner, details=False), TestClient(app, headers=H)
    text = guest.get(at).text
    assert "Secret" not in text and "mine" not in text
    a = guest.get(at).json()["clips"][0]["id"]
    assert guest.get(f"{at}/clip/{owner.other}").status_code == guest.get(f"{at}/thumb/{owner.other}").status_code == 404
    assert guest.post(f"{at}/notes", json=dict(name="Ann", visitor=ANN, clip=owner.other, text="hi")).status_code == 404
    assert guest.get(f"{at}/clip/{a}", params=dict(download=True)).status_code == 403
    for path in ("/api/videos", f"/api/videos/{owner.vid}/thumb", f"/api/bins/{owner.bin}", f"/api/bins/{owner.bin}/reviews", f"/api/bins/{owner.bin}/zip"):
        assert guest.get(path).status_code == 401, path
    quiet = link(owner, comments=False, download=True)
    assert guest.post(f"{quiet}/notes", json=dict(name="Ann", visitor=ANN, clip=a, text="hi")).status_code == 403
    d = guest.get(f"{quiet}/clip/{a}", params=dict(download=True))
    assert d.status_code == 200 and "01%20Secret%20client.mp4" in d.headers["content-disposition"]


def test_passwords_ends_and_other_owners(owner):
    at, guest = link(owner, password="snow"), TestClient(app, headers=H)
    a = owner.get(f"/api/bins/{owner.bin}").json()["clips"][0]["id"]
    assert guest.get(at).status_code == guest.get(f"{at}/clip/{a}").status_code == 401
    assert guest.post(f"{at}/unlock", json=dict(password="rain")).status_code == 403
    assert guest.post(f"{at}/unlock", json=dict(password="snow")).status_code == 200 and guest.get(f"{at}/thumb/{a}").status_code == 200
    stranger = TestClient(app, headers=H)
    review._guesses.seen.clear()
    assert [stranger.post(f"{at}/unlock", json=dict(password="x")).status_code for _ in range(11)] == [403] * 10 + [429]
    assert "snow" not in str(dict(one("SELECT * FROM reviews ORDER BY id DESC"))) and "argon2" not in owner.get(f"/api/bins/{owner.bin}/reviews").text
    run("UPDATE reviews SET expires=? WHERE id=(SELECT max(id) FROM reviews)", time.time() - 1)
    assert guest.get(at).status_code == 404 and owner.get(f"/api/bins/{owner.bin}/reviews").json()["links"][0]["over"]
    auth.create_user("sam", "long enough")
    with TestClient(app, headers=H) as sam:
        sam.post("/api/login", json=dict(name="sam", password="long enough"))
        sam.post("/me/agree")
        rid = owner.get(f"/api/bins/{owner.bin}/reviews").json()["links"][0]["id"]
        assert sam.get(f"/api/bins/{owner.bin}/reviews").status_code == sam.delete(f"/api/bins/{owner.bin}/reviews/{rid}").status_code == 404
    at = link(owner)
    owner.delete(f"/api/bins/{owner.bin}/reviews/{owner.get(f'/api/bins/{owner.bin}/reviews').json()['links'][0]['id']}")
    assert guest.get(at).status_code == 404
