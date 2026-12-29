"""Everything about people: joining, signing in, recovering, linking programs, limits, bins and administration."""
import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import zipfile

import pytest
from fastapi.testclient import TestClient

from kirinuki import accounts, auth, clips, config, db, jobs, library, media, ops, settings
from kirinuki.main import app
from conftest import put_video

H = {"x-kirinuki": "1"}
PW = "correct horse"


def fresh(ip="127.0.0.1"):
    return TestClient(app, headers=H, client=(ip, 5000))


def ok(r):
    assert r.status_code < 300, r.text
    return r.json() if r.content else None


@pytest.fixture(scope="module")
def boss():
    """The first person, who sets the app up. The queue is paused: nothing here needs a worker."""
    with fresh() as c:
        jobs.pause(True)
        db.run("DELETE FROM users")
        assert c.get("/api/hello").json()["setup"] is True
        stranger = fresh("203.0.113.9").post("/api/signup", json=dict(name="mallory", password=PW, agree=True, email="m@example.com"))
        assert stranger.status_code == 403  # a new server cannot be claimed from outside
        assert c.post("/api/signup", json=dict(name="boss", password=PW)).status_code == 400  # no email
        assert ok(c.post("/api/signup", json=dict(name="boss", password=PW, email="boss@example.com")))["admin"] is True
        assert c.get("/api/me").json()["waiting"] is False  # nobody else could let them in
        yield c
        jobs.pause(False)


@pytest.fixture(autouse=True)
def no_limits():
    for x in (accounts._signups, accounts._mails, accounts._codes, auth._pair, auth._name, auth._address):
        x.seen.clear()


def join(name, **k):
    """Somebody who signed up and was let in, as happens on a server that cannot send email."""
    c = fresh()
    uid = ok(c.post("/api/signup", json={"name": name, "password": PW, "agree": True, "email": f"{name}@example.com", **k}))["id"]
    db.run("UPDATE users SET waiting=0 WHERE id=?", uid)
    return c


@pytest.fixture(scope="module")
def film(boss, sample):
    """(client, video id) of a person with one video."""
    c = join("filmer")
    return c, ok(put_video(c, sample.read_bytes(), "film.mkv"))["id"]


# ---- joining
def test_signup_modes_and_invitations(boss):
    assert join("open1").get("/api/me").json()["admin"] is False
    ok(boss.post("/api/admin/settings", json=dict(values=dict(signup="invite"))))
    try:
        body = dict(name="guest", password=PW, agree=True, email="guest@example.com")
        assert fresh().post("/api/signup", json=body).status_code == 403
        token = ok(boss.post("/api/invites", json=dict(note="for guest")))["url"].split("/#/join/")[1]
        assert ok(fresh().get(f"/api/invite/{token}"))["ok"]
        assert fresh().post("/api/signup", json=dict(body, name="boss", invite=token)).status_code == 409  # does not use it up
        guest = fresh()
        ok(guest.post("/api/signup", json=dict(body, invite=token)))
        assert guest.get("/api/videos").status_code == 200  # invited, and there is no email to confirm with
        assert fresh().post("/api/signup", json=dict(body, name="guest2", invite=token)).status_code == 400
        boss.post("/api/admin/settings", json=dict(values=dict(signup="off")))
        assert fresh().post("/api/signup", json=dict(body, name="late")).status_code == 403
    finally:
        boss.post("/api/admin/settings", json=dict(values=dict(signup="open")))
    assert boss.post("/api/admin/settings", json=dict(values=dict(signup="whatever"))).status_code == 400


def test_weak_or_strange_details_are_refused(boss):
    for bad in (dict(password="short"), dict(password="password"), dict(password="NewName1", name="newname1"), dict(name=""), dict(name="x" * 41),
                dict(email="not an email"), dict(email=""), dict(name="a\nb"), dict(name="BOSS"), dict(name="boss@example.com")):
        assert fresh().post("/api/signup", json={"name": "newname", "password": PW, "agree": True, "email": "new@example.com", **bad}).status_code in (400, 409), bad


def test_repeated_attempts_are_slowed(boss):
    codes = [fresh("198.51.100.1").post("/api/login", json=dict(name="boss", password="nope")).status_code for _ in range(11)]
    assert codes[-2:] == [401, 429]
    assert fresh("198.51.100.2").post("/api/login", json=dict(name="boss", password=PW)).status_code == 200  # not locked out elsewhere
    many = [fresh("198.51.100.3").post("/api/login", json=dict(name=f"n{i}", password="nope")).status_code for i in range(51)]
    assert many[49] == 401 and many[50] == 429
    assert [fresh("198.51.100.4").post("/api/signup", json=dict(name=f"bulk{i}", password=PW, agree=True, email=f"b{i}@example.com")).status_code for i in range(11)][-1] == 429


# ---- recovering
def test_password_reset_by_email_and_by_admin(boss, monkeypatch):
    sent = []
    monkeypatch.setattr(ops, "mail", lambda *a: sent.append(a))
    assert fresh().post("/api/forgot", json=dict(email="a@example.com")).status_code == 400  # no email set up
    monkeypatch.setattr(config, "SMTP", "smtp://localhost")
    c = join("mia", email="Mia@example.com")
    token = re.search(r"/#/verify/(\S+)", sent.pop()[2])[1]
    ok(fresh().post("/api/forgot", json=dict(email="mia@example.com")))
    assert not sent  # an address nobody has confirmed cannot take over an account
    ok(fresh().post("/api/verify", json=dict(token=token)))
    assert c.get("/api/me").json()["email_ok"] is True
    ok(fresh().post("/api/forgot", json=dict(email="nobody@example.com")))
    assert not sent
    ok(fresh().post("/api/forgot", json=dict(email="mia@example.com")))
    link = re.search(r"/#/reset/(\S+)", sent.pop()[2])[1]
    assert fresh().post("/api/reset", json=dict(token=link, password="short")).status_code == 400
    ok(fresh().post("/api/reset", json=dict(token=link, password="new password 1")))
    assert fresh().post("/api/reset", json=dict(token=link, password="new password 2")).status_code == 400
    assert c.get("/api/me").status_code == 401  # signed out everywhere
    uid = next(p["id"] for p in boss.get("/api/users").json() if p["name"] == "mia")
    link = ok(boss.post(f"/api/users/{uid}/reset"))["url"].split("/#/reset/")[1]
    assert fresh().post("/api/verify", json=dict(token=link)).status_code == 400  # one kind of link is not another
    ok(fresh().post("/api/reset", json=dict(token=link, password="new password 3")))
    ok(fresh().post("/api/login", json=dict(name="mia", password="new password 3")))


def test_nothing_works_until_the_email_is_confirmed(boss, monkeypatch):
    sent = []
    monkeypatch.setattr(ops, "mail", lambda *a: sent.append(a))
    monkeypatch.setattr(config, "SMTP", "smtp://localhost")
    link = lambda: re.search(r"/#/verify/(\S+)", sent.pop()[2])[1]  # noqa: E731
    c = fresh()
    ok(c.post("/api/signup", json=dict(name="newt", password=PW, agree=True, email="typo@example.com")))
    wrong = link()
    me = c.get("/api/me").json()
    assert me["waiting"] and me["mail"] and me["email"] == "typo@example.com"
    code = ok(fresh().post("/api/link/start", json=dict(computer="PC")))["code"]
    for method, url, body in (("GET", "/videos", None), ("POST", "/search", {}), ("POST", "/uploads", dict(name="a.mkv", size=5)), ("POST", "/me/assistant", {}), ("GET", "/me/access", None),
                              ("POST", "/link/approve", dict(code=code)), ("GET", "/bins", None), ("GET", "/me/export", None), ("GET", "/premiere/panel.zip", None)):
        assert c.request(method, "/api" + url, json=body).status_code == 403, url
    assert fresh().post("/api/login", json=dict(name="typo@example.com", password=PW)).status_code == 401  # not theirs yet
    ok(c.patch("/api/me", json=dict(email="newt@example.com", password=PW)))
    assert sent[-1][0] == "newt@example.com"
    assert fresh().post("/api/verify", json=dict(token=wrong)).status_code == 400  # the mistyped address no longer counts
    right = link()
    ok(c.post("/api/me/confirm"))
    assert fresh().post("/api/verify", json=dict(token=right)).status_code == 400  # a newer one was sent
    ok(fresh().post("/api/verify", json=dict(token=link())))
    me = c.get("/api/me").json()
    assert not me["waiting"] and me["email_ok"] and c.get("/api/videos").status_code == 200
    ok(fresh().post("/api/login", json=dict(name="Newt@Example.com", password=PW)))

    # an address somebody already confirmed: the newcomer is told nothing, its owner is
    twin = fresh()
    ok(twin.post("/api/signup", json=dict(name="twin", password=PW, agree=True, email="NEWT@example.com")))
    assert twin.get("/api/me").json()["waiting"] and "existing account: newt" in sent.pop()[2]

    # changing it later: the old address keeps working until the new one is confirmed
    assert ok(c.patch("/api/me", json=dict(email="later@example.com", password=PW)))["confirm"] == "later@example.com"
    assert c.get("/api/me").json()["email"] == "newt@example.com"
    ok(fresh().post("/api/verify", json=dict(token=link())))
    assert c.get("/api/me").json()["email"] == "later@example.com"
    assert c.patch("/api/me", json=dict(email="", password=PW)).status_code == 400

    # two people waiting with the same address: only one can have it
    pair = [fresh(), fresh()]
    links = []
    for i, x in enumerate(pair):
        ok(x.post("/api/signup", json=dict(name=f"pair{i}", password=PW, agree=True, email="pair@example.com")))
        links.append(link())
    assert [fresh().post("/api/verify", json=dict(token=t)).status_code for t in links] == [200, 409]
    assert [x.get("/api/me").json()["waiting"] for x in pair] == [False, True]

    # nobody can use the app to flood a stranger, and accounts never confirmed are cleared away
    codes = [c.patch("/api/me", json=dict(email=f"s{i}@example.com", password=PW)).status_code for i in range(6)]
    assert codes[0] == 200 and codes[-1] == 429
    db.run("UPDATE users SET created=1 WHERE name IN('twin','newt')")
    ops.tidy()
    assert not db.one("SELECT 1 FROM users WHERE name='twin'") and db.one("SELECT 1 FROM users WHERE name='newt'")


def test_without_email_an_admin_lets_people_in(boss):
    c = fresh()
    uid = ok(c.post("/api/signup", json=dict(name="walkin", password=PW, agree=True, email="walkin@example.com")))["id"]
    assert c.get("/api/me").json()["waiting"] and c.get("/api/videos").status_code == 403
    assert next(p for p in boss.get("/api/users").json() if p["id"] == uid)["waiting"] == 1
    db.run("UPDATE users SET created=1 WHERE id=?", uid)
    ops.tidy()  # they are waiting for the admin, so they are not cleared away
    assert c.patch(f"/api/users/{uid}", json=dict(let_in=True)).status_code == 403
    ok(boss.patch(f"/api/users/{uid}", json=dict(let_in=True)))
    assert c.get("/api/videos").status_code == 200 and c.get("/api/me").json()["email_ok"] is False
    assert boss.post("/api/admin/mail", json=dict(to="a@example.com")).status_code == 400


def test_changing_email_needs_the_password(boss):
    c = join("eve", email="eve@example.com")
    assert c.patch("/api/me", json=dict(email="other@example.com")).status_code == 401
    ok(c.patch("/api/me", json=dict(email="other@example.com", password=PW)))
    ok(c.patch("/api/me", json=dict(name="Eve Two")))
    me = c.get("/api/me").json()
    assert (me["name"], me["email"], me["email_ok"]) == ("Eve Two", "other@example.com", False)


def test_email_is_sent_over_an_encrypted_connection(monkeypatch):
    log = []

    class Fake:
        def __init__(self, host, port, timeout): log.append((host, port))
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def starttls(self, context): log.append("tls")
        def login(self, *a): log.append(a)
        def send_message(self, m): log.append((m["From"], m["To"], m["Subject"]))
    monkeypatch.setattr(ops.smtplib, "SMTP", Fake)
    monkeypatch.setattr(config, "SMTP", "smtp://me%40x.org:p%3Aw@mail.x.org:2525?from=app@x.org")
    ops._send("you@y.org", "Hi", "text")
    assert log == [("mail.x.org", 2525), "tls", ("me@x.org", "p:w"), ("app@x.org", "you@y.org", "Hi")]
    tries = []
    monkeypatch.setattr(ops, "_send", lambda *a: tries.append(1) or (_ for _ in ()).throw(ConnectionError("down")) if len(tries) < 2 else tries.append("sent"))
    ops._deliver("you@y.org", "Hi", "text", waits=(0, 0))
    assert tries == [1, 1, "sent"]


# ---- sessions and programs
def test_sessions_can_be_seen_and_ended(boss):
    a, b = join("sam"), fresh()
    ok(b.post("/api/login", json=dict(name="sam", password=PW)))
    seen = a.get("/api/me/access").json()["sessions"]
    assert len(seen) == 2 and sum(s["here"] for s in seen) == 1 and all("token" not in s for s in seen)
    ok(a.post("/api/me/sessions/others"))
    assert b.get("/api/me").status_code == 401 and a.get("/api/me").status_code == 200


def test_linking_premiere_with_a_code(boss):
    c, other, premiere = join("ed"), join("nosy"), fresh()
    s = ok(premiere.post("/api/link/start", json=dict(computer="EDIT-PC")))
    assert re.fullmatch(r"[A-Z0-9]{4}-[A-Z0-9]{4}", s["code"]) and s["code"].replace("-", "") in s["url"]
    assert ok(premiere.post("/api/link/poll", json=dict(secret=s["secret"]))) == dict(ready=False)
    assert fresh().post("/api/link/approve", json=dict(code=s["code"])).status_code == 401
    assert ok(c.get(f"/api/link/{s['code'].lower()}"))["computer"] == "EDIT-PC"
    ok(c.post("/api/link/approve", json=dict(code=s["code"])))
    assert other.post("/api/link/approve", json=dict(code=s["code"])).status_code == 404
    r = ok(premiere.post("/api/link/poll", json=dict(secret=s["secret"])))
    assert r["name"] == "ed" and premiere.post("/api/link/poll", json=dict(secret=s["secret"])).status_code == 400
    k = {"authorization": "Bearer " + r["key"]}
    assert ok(premiere.get("/api/me", headers=k))["name"] == "ed"
    assert premiere.get("/api/premiere/next?wait=0&version=2.1.0", headers=k).status_code == 204
    p = c.get("/api/me/access").json()["programs"][0]
    assert (p["kind"], p["detail"], p["online"], p["version"]) == ("premiere", "EDIT-PC", True, "2.1.0")
    assert c.get("/api/premiere").json()["connected"] and not other.get("/api/premiere").json()["connected"]
    for method, url in (("GET", "/api/folders"), ("GET", "/api/users"), ("GET", "/api/me/access"), ("POST", "/api/me/assistant")):
        assert premiere.request(method, url, headers=k).status_code == 401  # a key does not manage the account
    other.delete(f"/api/me/programs/{p['id']}")
    assert premiere.get("/api/me", headers=k).status_code == 200
    ok(c.delete(f"/api/me/programs/{p['id']}"))
    assert premiere.get("/api/me", headers=k).status_code == 401


def test_codes_cannot_be_guessed_quickly(boss):
    c = join("guesser")
    assert [c.get(f"/api/link/AAAA{i:04d}").status_code for i in range(21)][-2:] == [404, 429]


def test_only_the_panel_collects_commands(boss):
    c = join("ana")
    key = ok(c.post("/api/me/assistant", json=dict(name="Claude")))["key"]
    assert c.get("/api/premiere/next?wait=0").status_code == 403
    assert fresh().get("/api/premiere/next?wait=0", headers={"authorization": f"Bearer {key}"}).status_code == 403


def test_assistant_over_http(boss):
    c = join("robot")
    ok(c.post("/api/bins", json=dict(name="Ideas")))
    key = ok(c.post("/api/me/assistant", json=dict(name="Claude")))["key"]
    ask = lambda k, method, **p: fresh().post("/mcp", json=dict(jsonrpc="2.0", id=1, method=method, params=p), headers={  # noqa: E731
        "accept": "application/json, text/event-stream", "authorization": f"Bearer {k}"})
    assert ask("kn_wrong", "tools/list").status_code == 401
    r = ask(key, "initialize", protocolVersion="2025-06-18", capabilities={}, clientInfo=dict(name="t", version="1"))
    assert r.status_code == 200 and r.json()["result"]["serverInfo"]["name"] == "kirinuki"
    assert {"find", "save_to_bin"} <= {t["name"] for t in ask(key, "tools/list").json()["result"]["tools"]}


# ---- storage
def test_uploads_respect_the_limit(boss, sample):
    c, size = join("small"), sample.stat().st_size
    uid = c.get("/api/me").json()["id"]
    ok(boss.patch(f"/api/users/{uid}", json=dict(quota=size * 1.5)))
    ok(put_video(c, sample.read_bytes(), "a.mkv"))
    r = put_video(c, sample.read_bytes(), "b.mkv")
    assert r.status_code == 413 and c.get("/api/me").json()["used"] == size
    ok(boss.patch(f"/api/users/{uid}", json=dict(quota=-1)))
    ok(put_video(c, sample.read_bytes() + b"\0", "a.mkv"))
    assert sorted(f.name for f in (config.DATA / "uploads" / str(uid)).iterdir()) == ["a (2).mkv", "a.mkv"]


def test_a_playlist_cannot_pose_as_a_video(tmp_path):
    secret = tmp_path / "secret.ts"
    secret.write_bytes(b"x" * 1000)
    for text in (f"#EXTM3U\n#EXTINF:1,\nfile://{secret}\n#EXT-X-ENDLIST\n", f"ffconcat version 1.0\nfile '{secret}'\n"):
        f = tmp_path / "a.mkv"
        f.write_text(text)
        with pytest.raises(ValueError, match="Not a readable video"):
            media.probe(f)


def test_an_unplugged_drive_does_not_empty_the_library(boss, sample, tmp_path):
    (tmp_path / "a.mkv").write_bytes(sample.read_bytes())
    fid = ok(boss.post("/api/folders", json=dict(path=str(tmp_path))))["id"]
    (tmp_path / "a.mkv").rename(tmp_path / "a.gone")
    assert boss.post(f"/api/folders/{fid}/scan").status_code == 400
    assert len([v for v in boss.get("/api/videos").json() if v["folder_id"] == fid]) == 1
    boss.delete(f"/api/folders/{fid}")


# ---- bins
def test_bins(film, boss):
    c, vid = film
    bid = ok(c.post("/api/bins", json=dict(name="Opening")))["id"]
    pick = lambda a, b, **k: dict(video_id=vid, start=a, end=b, **k)  # noqa: E731
    assert ok(c.post(f"/api/bins/{bid}/clips", json=dict(clips=[pick(1, 2), pick(5, 6, note="blue"), pick(1, 2)])))["added"] == 2
    assert c.post(f"/api/bins/{bid}/clips", json=dict(clips=[pick(5, 5)])).status_code == 400
    assert c.post(f"/api/bins/{bid}/clips", content='{"clips":[{"video_id":%d,"start":NaN,"end":3}]}' % vid).status_code == 400
    one, two = c.get(f"/api/bins/{bid}").json()["clips"]
    ok(c.put(f"/api/bins/{bid}/order", json=dict(ids=[two["id"], one["id"]])))
    ok(c.patch(f"/api/bins/{bid}/clips/{one['id']}", json=dict(end=2.5, note="longer")))
    got = c.get(f"/api/bins/{bid}").json()["clips"]
    assert [(x["start"], x["end"], x["note"]) for x in got] == [(5, 6, "blue"), (1, 2.5, "longer")]
    z = zipfile.ZipFile(io.BytesIO(c.get(f"/api/bins/{bid}/zip?height=240").content))
    assert z.namelist() == ["001 film 00m05s.mp4", "002 film 00m01s.mp4"] and z.testzip() is None
    assert not list(clips.CACHE.glob("tmp-*"))
    assert boss.get(f"/api/bins/{bid}").status_code == 404 and boss.get("/api/bins").json() == []
    mine = ok(boss.post("/api/bins", json=dict(name="B")))["id"]
    assert boss.post(f"/api/bins/{mine}/clips", json=dict(clips=[pick(1, 2)])).status_code == 404  # not their video
    assert boss.delete(f"/api/bins/{bid}").status_code == 404
    assert json.loads(c.get("/api/me/export").content)["bins"][0]["clips"][0]["note"] == "blue"


def test_files_for_a_panel_elsewhere(film, boss):
    c, vid = film
    f = ok(c.post("/api/edit-files", json=dict(picks=[dict(video_id=vid, start=1, end=2, label="Röd")])))[0]
    assert f["path"] is None and config.DATA.as_posix() in f["local"]  # a guest's files stay out of the owner's folders
    r = c.get("/api" + f["url"])
    assert r.status_code == 200 and b"ftyp" in r.content[:16]
    assert boss.get("/api" + f["url"]).status_code == 404


# ---- administration
def test_suspending_and_deleting(boss, sample):
    c = join("temp")
    uid = c.get("/api/me").json()["id"]
    key = ok(c.post("/api/me/assistant", json=dict(name="x")))["key"]
    ok(put_video(c, sample.read_bytes(), "a.mkv"))
    ok(boss.patch(f"/api/users/{uid}", json=dict(active=False)))
    assert c.get("/api/me").status_code == 401
    assert fresh().get("/api/me", headers={"authorization": f"Bearer {key}"}).status_code == 403
    assert fresh().post("/api/login", json=dict(name="temp", password=PW)).status_code == 403
    ok(boss.patch(f"/api/users/{uid}", json=dict(active=True)))
    ok(c.post("/api/login", json=dict(name="temp", password=PW)))
    assert c.post("/api/me/delete", json=dict(password="wrong")).status_code == 401
    ok(c.post("/api/me/delete", json=dict(password=PW)))
    assert not (config.DATA / "uploads" / str(uid)).exists() and c.get("/api/me").status_code == 401
    mine = boss.get("/api/me").json()["id"]
    assert boss.post("/api/me/delete", json=dict(password=PW)).status_code == 400  # the only admin
    assert boss.patch(f"/api/users/{mine}", json=dict(admin=False)).status_code == 400
    assert c.get("/api/admin").status_code == 401 and join("plain").get("/api/admin").status_code == 403
    done = [a["action"] for a in boss.get("/api/admin").json()["activity"]]
    assert {"Suspended a user", "Reactivated a user", "Account deleted", "Failed sign-in"} <= set(done)


def test_backup_and_restore(boss, tmp_path):
    folder = config.DATA / "backups"
    folder.mkdir(exist_ok=True)
    old, new = folder / "before-upgrade-1.db", folder / "before-upgrade-2.db"
    old.write_bytes(b"x"), new.write_bytes(b"x")
    os.utime(old, (1, 1))
    names = [b["name"] for b in ok(boss.post("/api/admin/backup")) if b["name"].startswith("kirinuki-")]
    ops.tidy()
    assert not old.exists() and new.exists()  # copies made before upgrades hold people's data too
    new.unlink()
    f = tmp_path / "b.db"
    f.write_bytes(boss.get(f"/api/admin/backups/{names[0]}").content)
    ops.check(f)
    assert boss.get("/api/admin/backups/..%2Fkirinuki.db").status_code == 404
    env = {**os.environ, "KIRINUKI_DATA": str(tmp_path / "new"), "KIRINUKI_PORT": "8797"}
    r = subprocess.run([sys.executable, "-m", "kirinuki", "restore", str(f)], env=env, capture_output=True, text=True)
    assert "Restored" in r.stdout, r.stderr
    assert sqlite3.connect(tmp_path / "new" / "kirinuki.db").execute("SELECT count(*) FROM users WHERE name='boss'").fetchone()[0] == 1
    f.write_bytes(b"nonsense" * 1000)
    assert "Not a usable backup" in subprocess.run([sys.executable, "-m", "kirinuki", "restore", str(f)], env=env, capture_output=True, text=True).stderr


def test_an_old_database_is_upgraded_and_copied_first(tmp_path):
    (tmp_path / "d").mkdir()
    old = sqlite3.connect(tmp_path / "d" / "kirinuki.db")
    old.executescript(db.SCHEMA + "INSERT INTO users(name,pw,admin) VALUES('ann','x',1); INSERT INTO tokens(token,user_id,name) VALUES('t',1,'premiere');"
                      "INSERT INTO videos(user_id,path,name) VALUES(1,'/a','a'),(1,'/b','b'); INSERT INTO visual(video_id) VALUES(1);")
    old.close()
    code = "from kirinuki.db import rows; print(rows('SELECT name,active,visual_at FROM users JOIN videos ON 1')); print(rows('PRAGMA user_version'))"
    env = {**os.environ, "KIRINUKI_DATA": str(tmp_path / "d")}
    both = [subprocess.Popen([sys.executable, "-c", code.replace("SELECT name,", "SELECT videos.name,")], env=env, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True) for _ in range(2)]  # the app and a worker starting together
    for p in both:
        out = p.communicate()[0]
        assert "{'name': 'a', 'active': 1, 'visual_at': 1.0}" in out and f"'user_version': {len(db.MIGRATIONS)}" in out, out
    kept = list((tmp_path / "d" / "backups").glob("before-upgrade-*.db"))
    assert kept and "active" not in [r[1] for r in sqlite3.connect(kept[0]).execute("PRAGMA table_info(users)")]


def test_answers_carry_safe_headers_and_errors_have_a_reference(boss, monkeypatch):
    r = fresh().get("/api/hello")
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"] and r.headers["x-content-type-options"] == "nosniff"
    assert fresh().get("/api/health").json()["ok"] is True
    monkeypatch.setattr(library, "usage", lambda u: 1 / 0)
    r = boss.get("/api/me")
    assert r.status_code == 500 and re.search(r"Reference [0-9a-f]{8}", r.json()["detail"])
    ref = re.search(r"Reference (\w+)", r.json()["detail"])[1]
    assert any(ref in line for line in ops.tail()) and "ZeroDivisionError" in "\n".join(ops.tail())


def test_panel_package(boss):
    z = zipfile.ZipFile(io.BytesIO(boss.get("/api/premiere/panel.zip").content))
    names = set(z.namelist())
    assert {"Kirinuki/Install on Windows.cmd", "Kirinuki/Install on Mac.command", "Kirinuki/com.kirinuki.panel/CSXS/manifest.xml",
            "Kirinuki/com.kirinuki.panel/panel.js", "Kirinuki/com.kirinuki.panel/roots.pem"} <= names
    c = json.loads(z.read("Kirinuki/com.kirinuki.panel/config.json"))
    assert c["url"] == "http://testserver" and "key" not in c
    assert f'ExtensionBundleVersion="{config.VERSION}"' in z.read("Kirinuki/com.kirinuki.panel/CSXS/manifest.xml").decode()
    assert f"VERSION = '{config.VERSION}'" in z.read("Kirinuki/com.kirinuki.panel/panel.js").decode()
    assert "{" not in z.read("Kirinuki/Install on Windows.cmd").decode().replace("%%", "")


# ---- the queue and its worker
def test_a_crashing_worker_is_restarted_but_not_for_ever(film, monkeypatch):
    c, vid = film
    db.run("DELETE FROM jobs")
    db.run("INSERT INTO jobs(video_id,kind,status,attempts) VALUES(?,'visual','running',1)", vid)
    jobs.recover()
    assert c.get("/api/jobs").json()["jobs"][0]["status"] == "queued"
    db.run("UPDATE jobs SET status='running', attempts=2")
    jobs.recover()
    j = c.get("/api/jobs").json()["jobs"][0]
    assert j["status"] == "error" and "stopped unexpectedly" in j["message"]
    ok(c.post("/api/jobs/retry", json=dict(ids=[j["id"]])))
    assert tuple(db.one("SELECT status,attempts FROM jobs")) == ("queued", 0)
    monkeypatch.setattr(jobs.subprocess, "Popen", lambda *a, **k: Dead())
    s = jobs.Supervisor()
    s.stop.wait = lambda t: waits.append(t)
    waits = []
    settings.put("paused", False)
    try:
        for _ in range(4):
            s.step()
    finally:
        settings.put("paused", True)
    assert waits == [2, 4, 8]  # longer and longer between tries


class Dead:
    returncode = -11

    def poll(self):
        return self.returncode


def test_daily_backups_can_be_turned_off(boss, monkeypatch):
    from kirinuki import bucket, files, news, uploads
    made = []
    monkeypatch.setattr(ops, "backups", lambda: [])
    monkeypatch.setattr(ops, "backup", lambda: made.append(1))
    for where, what in ((news, "daily"), (uploads, "tidy"), (files, "sweep"), (bucket, "sweep")):
        monkeypatch.setattr(where, what, lambda *a: None)

    class Once:
        n = 0

        def wait(self, seconds):
            self.n += 1
            return self.n > 1
    for on in (False, True):
        ok(boss.post("/api/admin/settings", json=dict(values=dict(backups=on))))
        assert boss.get("/api/hello").json()["backups"] is on
        ops.upkeep(Once())
        assert len(made) == on
