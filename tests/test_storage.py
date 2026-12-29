"""Network folders and syncs, against real servers that run on this computer for the test."""
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from kirinuki import auth, config, jobs, library, settings, storage, sync
from kirinuki.db import one, run
from kirinuki.main import app
from conftest import put_video

H = {"x-kirinuki": "1"}
_known = Path(__file__).parent.parent / "data" / "bin" / "rclone"
EXE = str(_known) if _known.exists() else shutil.which("rclone")
pytestmark = pytest.mark.skipif(not EXE, reason="needs rclone")


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Server:
    def __init__(self, kind, folder):
        self.kind, self.folder, self.port = kind, folder, port()
        self.start()

    def start(self):
        self.p = subprocess.Popen([EXE, "serve", self.kind, str(self.folder), "--addr", f"127.0.0.1:{self.port}", "--user", "nas", "--pass", "p%s ü=1", "--dir-cache-time", "0s"],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", self.port)) == 0:
                    return
            time.sleep(0.05)
        raise AssertionError("The test server did not start")

    def stop(self):
        self.p.terminate()
        self.p.wait()


@pytest.fixture(scope="module")
def world(tmp_path_factory, sample):
    (config.DATA / "bin").mkdir(exist_ok=True)
    if not (config.DATA / "bin" / "rclone").exists():
        os.symlink(EXE, config.DATA / "bin" / "rclone")
    far = tmp_path_factory.mktemp("nas")
    (far / "Films" / "Show").mkdir(parents=True)
    shutil.copy(sample, far / "Films" / "Show" / "ep1.mkv")
    s = Server("sftp", far)
    with TestClient(app, headers=H):
        out = []
        for n, admin in (("hal", True), ("ivy", False)):
            auth.create_user(n, "password123", admin)
            c = TestClient(app, headers=H)
            c.post("/api/login", json=dict(name=n, password="password123"))
            out.append(c)
        jobs.pause(True)
        r = out[0].post("/api/storage/connections", json=dict(kind="sftp", name="NAS", fields=dict(host="127.0.0.1", port=str(s.port), user="nas", **{"pass": "p%s ü=1"})))
        assert r.status_code == 200, r.text
        yield *out, far, s, r.json()["id"]
        jobs.pause(False)
    s.stop()
    assert str(config.DATA) not in Path("/proc/mounts").read_text() if Path("/proc/mounts").exists() else True


def until(f, seconds=25):
    end = time.time() + seconds
    while time.time() < end:
        if x := f():
            return x
        time.sleep(0.1)
    raise AssertionError("It did not happen in time")


def test_secrets_stay_secret(world):
    hal, ivy, _, _, cid = world
    f = storage.conf(cid)
    assert f.stat().st_mode & 0o77 == 0 and "p%s" not in f.read_text() and "host_keys" in f.read_text()
    assert "p%s" not in hal.get("/api/storage").text and storage._read(cid)["pass"] not in hal.get("/api/storage").text
    assert ivy.get(f"/api/storage/browse?connection={cid}").status_code == 404
    assert ivy.delete(f"/api/storage/connections/{cid}").status_code == 404
    assert ivy.post(f"/api/storage/connections/{cid}/folders", json=dict(path="Films")).status_code == 404
    # a new address must not be sent the saved password
    assert hal.patch(f"/api/storage/connections/{cid}", json=dict(name=None, fields=dict(host="localhost", port="1", user="nas"))).status_code == 400
    assert storage._read(cid)["host"] == "127.0.0.1"


def test_bad_connections_explain_themselves(world):
    hal, _, _, s, _ = world
    go = lambda kind="sftp", **f: hal.post("/api/storage/connections", json=dict(kind=kind, fields=f))  # noqa: E731
    assert "password" in go(host="127.0.0.1", port=str(s.port), user="nas", **{"pass": "no"}).json()["detail"]
    assert "does not offer" in go(host="127.0.0.1", port=str(port()), user="nas", **{"pass": "x"}).json()["detail"]
    for bad in (dict(host="a", user="b", ssh="touch /tmp/x"), dict(host="a", user="b", key_file="/etc/passwd"), dict(host="a\nssh = x", user="b"), dict(host="a"), dict(host="a", user="b"), dict(host="a", user="b\nssh = x")):
        assert go(**bad).status_code == 400, bad
    assert len(hal.get("/api/storage").json()["connections"]) == 1 and len(list(storage.folder().glob("*.conf"))) == 1


def test_people_cannot_reach_the_servers_own_network(world, monkeypatch):
    _, ivy, _, s, _ = world
    for host in ("127.0.0.1", "localhost", "192.168.1.1", "10.0.0.1", "169.254.169.254", "::1"):
        r = ivy.post("/api/storage/connections", json=dict(kind="smb", fields=dict(host=host)))
        assert r.status_code == 403 and "private address" in r.json()["detail"], host
    assert ivy.post("/api/storage/connections", json=dict(kind="webdav", fields=dict(url="http://127.0.0.1"))).status_code == 403
    u = one("SELECT * FROM users WHERE name='ivy'")
    monkeypatch.setattr(storage.socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", ("8.8.8.8", 0)), (0, 0, 0, "", ("10.0.0.1", 0))])
    with pytest.raises(HTTPException):
        storage._address("mixed.example", u)
    monkeypatch.undo()
    # On the server's network themselves they may add its devices, but not the server's own insides, and not from outside later
    monkeypatch.setattr(storage.auth, "near", lambda q: True)
    monkeypatch.setattr(storage, "_try", lambda *a: None)
    at = lambda host: ivy.post("/api/storage/connections", json=dict(kind="smb", fields=dict(host=host)))  # noqa: E731
    for host in ("127.0.0.1", "localhost", "169.254.169.254", "::1", "::ffff:127.0.0.1", "0.0.0.0"):
        assert at(host).status_code == 403, host
    cid = at("192.168.1.20").json()["id"]
    monkeypatch.setattr(storage.auth, "near", lambda q: False)
    assert storage.ready(cid)["near"] and at("192.168.1.20").status_code == 403
    assert ivy.patch(f"/api/storage/connections/{cid}", json=dict(fields=dict(host="192.168.1.20", port="22"))).status_code == 403
    run("UPDATE connections SET host='nas.example' WHERE id=?", cid)
    monkeypatch.setattr(storage.socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", ("192.168.1.99", 0))])
    with pytest.raises(HTTPException, match="new address"):  # its name now leads to another device
        storage.ready(cid)
    settings.put("storage", "public")
    with pytest.raises(HTTPException, match="private"):  # an admin has forbidden it since
        storage.ready(cid)
    ivy.delete(f"/api/storage/connections/{cid}")
    settings.put("storage", "off")
    try:
        assert ivy.get("/api/storage").json()["allowed"] == []
    finally:
        settings.put("storage", "public")


def test_who_is_on_the_servers_network(monkeypatch):
    from starlette.requests import Request
    monkeypatch.setattr(storage.auth, "_gateway", lambda: {"172.17.0.1"})
    near = lambda at, **h: storage.auth.near(Request(dict(type="http", client=(at, 1), headers=[(k.replace("_", "-").encode(), v.encode()) for k, v in h.items()])))  # noqa: E731
    assert near("192.168.1.5") and near("10.1.2.3") and near("::ffff:192.168.1.5") and near("192.168.1.5", x_forwarded_for="192.168.1.5")
    for at in ("8.8.8.8", "127.0.0.1", "::1", "172.17.0.1", "100.100.1.1", "169.254.1.1", "testclient", ""):
        assert not near(at), at
    for h in (dict(x_forwarded_for="8.8.8.8"), dict(x_forwarded_for="192.168.1.5, 8.8.8.8"), dict(x_forwarded_for="unknown"), dict(cf_connecting_ip="8.8.8.8"), dict(via="1.1 proxy"), dict(forwarded="for=8.8.8.8")):
        assert not near("192.168.1.2", **h), h


def test_a_network_folder_lives_in_the_tree(world, sample):
    hal, _, far, s, cid = world
    assert hal.get(f"/api/storage/browse?connection={cid}&path=Films").json()["dirs"] == ["Show"]
    r = hal.post(f"/api/storage/connections/{cid}/folders", json=dict(path="Films", name="Films on the NAS", read_only=False, opts={}))
    assert r.status_code == 200, r.text
    fid = r.json()["id"]
    v = until(lambda: next((v for v in hal.get("/api/videos").json() if v["folder_id"] == fid), None))
    assert (v["collection"], v["file"]) == ("Show", "ep1.mkv") and "compress" not in v["jobs"]
    root = until(lambda: next(r for r in hal.get("/api/tree").json()["roots"] if r["id"] == fid and r["dirs"]))
    assert root["online"] and root["kind"] == "sftp" and root["path"] == "NAS: Films" and root["dirs"] == ["Show"]
    assert hal.get(f"/api/videos/{v['id']}/thumb?t=2&w=160").status_code == 200  # played over the network
    assert hal.post(f"/api/storage/connections/{cid}/folders", json=dict(path="Films/Show")).status_code == 409
    assert hal.post("/api/files/folder", json=dict(root=fid, path="", name="New")).status_code == 200
    assert hal.post("/api/files/move", json=dict(root=fid, path="New", items=[dict(root=fid, path="Show/ep1.mkv")])).status_code == 200
    assert (far / "Films/New/ep1.mkv").exists() and not (far / "Films/Show/ep1.mkv").exists()
    # From this computer to the server and what is known goes along
    up = put_video(hal, sample.read_bytes(), "mine.mkv", "New").json()["id"]
    assert hal.post("/api/files/move", json=dict(root=fid, path="New", items=[dict(root=0, path="New/mine.mkv")])).json()["task"]
    until(lambda: (far / "Films/New/mine.mkv").exists() and (far / "Films/New/mine.mkv").stat().st_size == sample.stat().st_size)
    until(lambda: next(v for v in hal.get("/api/videos").json() if v["id"] == up)["folder_id"] == fid)

    # The server goes away: work waits, nothing is forgotten, and it comes back by itself
    s.stop()
    storage.manager.live[fid]["checked"] = 0
    until(lambda: not one("SELECT online FROM folders WHERE id=?", fid)["online"])
    assert not one(f"SELECT 1 FROM jobs WHERE status='queued' AND video_id=? AND {jobs.REACHABLE}", v["id"])
    state = next(r for r in hal.get("/api/tree").json()["roots"] if r["id"] == fid)
    assert not state["online"] and state["error"]
    try:
        library.scan(fid)
    except OSError:
        pass
    assert len([v for v in hal.get("/api/videos").json() if v["folder_id"] == fid]) == 2
    s.start()
    storage.manager.live.get(fid, {})["checked"] = 0
    storage.manager.wait.clear()
    until(lambda: one("SELECT online FROM folders WHERE id=?", fid)["online"], 40)

    assert hal.patch(f"/api/folders/{fid}", json=dict(read_only=True)).status_code == 200
    assert hal.post("/api/files/folder", json=dict(root=fid, path="", name="No")).status_code == 403
    mp = storage.mount_point(fid)
    assert hal.delete(f"/api/folders/{fid}").status_code == 200
    until(lambda: not os.path.ismount(mp) and not mp.exists())
    assert (far / "Films/New/ep1.mkv").exists()


def synced(c, sid):
    until(lambda: not sync.busy(sid), 40)
    return next(s for s in c.get("/api/tree").json()["syncs"] if s["id"] == sid)


@pytest.fixture
def near(world, sample, tmp_path):
    hal = world[0]
    root = tmp_path / "near"
    for n in ("a.mkv", "sub/b.mkv", "sub/c.mkv"):
        (root / n).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(sample, root / n)
    (root / "notes.txt").write_text("x")
    fid = hal.post("/api/folders", json=dict(path=str(root))).json()["id"]
    yield root, fid
    hal.delete(f"/api/folders/{fid}")


def test_backup_never_deletes_and_never_wipes(world, near):
    hal, _, far, _, cid = world
    root, fid = near
    (far / "up").mkdir()
    sid = hal.post("/api/syncs", json=dict(root=fid, path="", connection=cid, remote="up", mode="up")).json()["id"]
    s = synced(hal, sid)
    assert s["ok"] == 1 and s["message"] == "Copied 3 files", s
    assert (far / "up/sub/b.mkv").exists() and not (far / "up/notes.txt").exists()
    (root / "a.mkv").unlink()
    hal.post(f"/api/syncs/{sid}/run")
    assert synced(hal, sid)["message"] == "No changes" and (far / "up/a.mkv").exists()
    hal.patch(f"/api/syncs/{sid}", json=dict(deletes=True))
    hal.post(f"/api/syncs/{sid}/run")
    assert synced(hal, sid)["ok"] == 1 and not (far / "up/a.mkv").exists()
    assert list((far / files_trash()).rglob("a.mkv"))  # kept on the service
    shutil.move(root / "sub", root.parent / "elsewhere")  # as if the drive had been unplugged
    hal.post(f"/api/syncs/{sid}/run")
    s = synced(hal, sid)
    assert s["ok"] == 0 and "No changes were made" in s["message"] and (far / "up/sub/b.mkv").exists()


def files_trash():
    from kirinuki import files
    return files.TRASH


def test_two_way(world, near, sample):
    hal, _, far, _, cid = world
    root, fid = near
    (far / "both").mkdir()
    shutil.copy(sample, far / "both/theirs.mkv")
    sid = hal.post("/api/syncs", json=dict(root=fid, path="", connection=cid, remote="both", mode="both")).json()["id"]
    s = synced(hal, sid)
    assert s["ok"] == 1 and (root / "theirs.mkv").exists() and (far / "both/sub/c.mkv").exists(), s
    names = lambda: {v["file"] for v in hal.get("/api/videos").json() if v["folder_id"] == fid}  # noqa: E731
    assert names() == {"a.mkv", "b.mkv", "c.mkv", "theirs.mkv"}
    (far / "both/a.mkv").unlink()
    (root / "sub/c.mkv").rename(root / "sub/d.mkv")
    hal.post(f"/api/syncs/{sid}/run")
    s = synced(hal, sid)
    assert s["ok"] == 1, s
    assert not (root / "a.mkv").exists() and (far / "both/sub/d.mkv").exists() and not (far / "both/sub/c.mkv").exists()
    assert list((root / files_trash()).rglob("a.mkv")) and names() == {"b.mkv", "d.mkv", "theirs.mkv"}
    for f in (far / "both").rglob("*.mkv"):
        f.unlink()
    hal.post(f"/api/syncs/{sid}/run")
    s = synced(hal, sid)
    assert s["ok"] == 0 and (root / "theirs.mkv").exists() and len(names()) == 3, s
    # moving the folder takes its sync along
    assert hal.post("/api/syncs", json=dict(root=fid, path="sub", connection=cid, remote="x", mode="up")).status_code == 409


def test_bringing_videos_in_respects_the_limit(world, sample):
    hal, ivy, far, s, cid = world
    ivy_id = one("SELECT id FROM users WHERE name='ivy'")["id"]
    settings.put("storage", "any")
    try:
        c2 = ivy.post("/api/storage/connections", json=dict(kind="sftp", fields=dict(host="127.0.0.1", port=str(s.port), user="nas", **{"pass": "p%s ü=1"}))).json()["id"]
        (far / "in").mkdir()
        shutil.copy(sample, far / "in/x.mkv")
        run("UPDATE users SET quota=10 WHERE id=?", ivy_id)
        ivy.post("/api/files/folder", json=dict(root=0, path="", name="In"))
        assert ivy.post("/api/syncs", json=dict(root=0, path="In", connection=cid, remote="in", mode="down")).status_code == 404
        assert ivy.post("/api/syncs", json=dict(root=0, path="In", connection=c2, remote="in", mode="down", videos_only=False)).status_code == 403
        sid = ivy.post("/api/syncs", json=dict(root=0, path="In", connection=c2, remote="in", mode="down")).json()["id"]
        assert "exceeds your quota" in synced(ivy, sid)["message"] and ivy.get("/api/videos").json() == []
        run("UPDATE users SET quota=NULL WHERE id=?", ivy_id)
        ivy.post(f"/api/syncs/{sid}/run")
        assert synced(ivy, sid)["message"] == "Copied 1 file, 1 new video" and ivy.get("/api/videos").json()[0]["collection"] == "In"
        ivy.post("/api/files/rename", json=dict(root=0, path="In", name="Renamed"))
        assert synced(ivy, sid)["path"] == "Renamed"
        assert ivy.post("/api/me/delete", json=dict(password="password123")).status_code == 200
        assert not storage.conf(c2).exists()
    finally:
        settings.put("storage", "public")


def test_cloud_sign_in(world, monkeypatch):
    hal, _, _, _, _ = world
    assert hal.post("/api/storage/signin", json=dict(kind="drive")).status_code == 409
    assert hal.put("/api/storage/apps/drive", json=dict(client_id="id.apps.googleusercontent.com", client_secret="shh")).status_code == 200
    assert "shh" not in hal.get("/api/storage").text
    from urllib.parse import parse_qs, urlsplit
    q = parse_qs(urlsplit(hal.post("/api/storage/signin", json=dict(kind="drive")).json()["url"]).query)
    assert q["redirect_uri"] == ["http://testserver/connected"] and q["access_type"] == ["offline"] and "shh" not in str(q)
    asked = {}

    class Answer:
        status_code = 200

        def __init__(self, d):
            self.d = d

        def json(self):
            return self.d

        def raise_for_status(self):
            return self
    monkeypatch.setattr(storage.httpx, "post", lambda url, data=None, **k: asked.update(data) or Answer(dict(access_token="AT", refresh_token="RT", expires_in=3599)))
    monkeypatch.setattr(storage.httpx, "get", lambda url, **k: Answer(dict(user=dict(emailAddress="me@example.com"))))
    assert hal.post("/api/storage/signedin", json=dict(state="wrong", code="c")).status_code == 400
    cid = hal.post("/api/storage/signedin", json=dict(state=q["state"][0], code="CODE")).json()["id"]
    assert asked["code"] == "CODE" and asked["code_verifier"] and asked["client_secret"] == "shh"
    assert hal.post("/api/storage/signedin", json=dict(state=q["state"][0], code="CODE")).status_code == 400  # once only
    c = next(c for c in hal.get("/api/storage").json()["connections"] if c["id"] == cid)
    assert (c["name"], c["account"]) == ("Google Drive", "me@example.com") and "RT" not in hal.get("/api/storage").text
    assert '"refresh_token": "RT"' in storage._read(cid)["token"]
    hal.delete(f"/api/storage/connections/{cid}")
    assert not storage.conf(cid).exists()
