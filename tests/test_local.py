"""Kirinuki as a program of one's own: getting in without a password, letting others in with a code, and quitting."""
import json
import os
import socket
import subprocess
import sys
import time

import httpx
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
H = {"x-kirinuki": "1"}


def free():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def mine(tmp_path_factory):
    d = tmp_path_factory.mktemp("own")
    env = {**os.environ, "KIRINUKI_DATA": str(d), "KIRINUKI_WARM": "0", "KIRINUKI_HOSTS": ""}
    p = subprocess.Popen([sys.executable, "-m", "kirinuki", "open", "--background", "--port", str(free())], cwd=ROOT, env=env)
    for _ in range(100):
        time.sleep(.2)
        try:
            r = json.loads((d / "running.json").read_text())
            httpx.get(f"http://127.0.0.1:{r['port']}/api/health")
            break
        except (OSError, ValueError, httpx.HTTPError):
            pass
    yield dict(r, process=p, env=env, folder=d, base=f"http://127.0.0.1:{r['port']}")
    p.kill()


def owner(mine):
    c = httpx.Client(base_url=mine["base"], headers=H, timeout=20)
    token = c.post("/api/local/door", headers={"x-kirinuki-door": mine["key"]}).json()["token"]
    assert c.post("/api/local/enter", json=dict(token=token)).json()["admin"]
    assert httpx.post(mine["base"] + "/api/local/enter", headers=H, json=dict(token=token)).status_code == 400  # it works once
    return c


def test_only_the_owner_gets_in(mine):
    assert httpx.post(mine["base"] + "/api/local/door", headers={**H, "x-kirinuki-door": "guess"}).status_code == 403
    assert httpx.get(mine["base"] + "/api/local").status_code == 401
    assert httpx.get(mine["base"] + "/api/health", headers={"host": "evil.example"}).status_code == 400
    if os.name != "nt":
        assert (mine["folder"] / "running.json").stat().st_mode & 0o77 == 0
    s = owner(mine).get("/api/local").json()
    assert s["open"] and not s["share"]
    me = owner(mine).get("/api/me").json()
    assert me["compress_uploads"] and me["may_compress"]


def test_starting_it_again_only_opens_a_window(mine):
    r = subprocess.run([sys.executable, "-m", "kirinuki", "open", "--background"], cwd=ROOT, env=mine["env"], timeout=30)
    assert r.returncode == 0 and mine["process"].poll() is None


def test_sharing_with_a_code(mine):
    c = owner(mine)
    assert c.post("/api/local/share", json=dict(on=True, name="Ada", password="short")).status_code == 400
    assert c.post("/api/local/share", json=dict(on=True, name="Ada", password="a good long one")).status_code == 200
    s = c.get("/api/local").json()
    assert s["share"] and not s["open"]
    if not s["addresses"]:
        pytest.skip("this computer has no network")
    there = "http://" + s["addresses"][0]
    made = c.post("/api/invites", json=dict(note="Bo")).json()
    address, code = made["code"].split("/")
    assert "http://" + address == there and made["url"] == f"{there}/#/join/{code.replace('-', '')}"
    g = httpx.Client(base_url=there, headers=H, timeout=20)
    assert g.get("/api/local").status_code == 404 and g.post("/api/local/door", headers={"x-kirinuki-door": mine["key"]}).status_code == 404
    assert g.get("/api/health", headers={"host": "evil.example"}).status_code == 400
    who = dict(name="Bo", password="another long one")
    assert g.post("/api/signup", json=who).status_code == 403
    assert g.post("/api/signup", json=dict(who, invite="BCDF-GHJK-LM")).status_code == 400
    assert g.get(f"/api/invite/{code.lower()}").status_code == 200
    assert g.post("/api/signup", json=dict(who, invite=code)).json()["admin"] is False
    me = g.get("/api/me").json()
    assert me["agreed"] and not me["waiting"]
    assert httpx.post(there + "/api/signup", headers=H, json=dict(who, name="Cy", invite=code)).status_code == 400  # used
    assert httpx.post(there + "/api/login", headers=H, json=dict(name="Ada", password="a good long one")).status_code == 200
    assert c.post("/api/local/share", json=dict(on=False)).status_code == 200
    with pytest.raises(httpx.HTTPError):
        httpx.get(there + "/api/health", timeout=3)
    assert owner(mine).get("/api/me").json()["name"] == "Ada"


def test_instances(mine):
    c = owner(mine)
    assert c.put("/api/local/instances", json=dict(all=[dict(name="", url="https://clips.example.com/")])).status_code == 200
    assert c.get("/api/local").json()["instances"] == [dict(name="clips.example.com", url="https://clips.example.com")]
    assert c.put("/api/local/instances", json=dict(all=[dict(name="x", url="javascript:alert(1)")])).status_code == 400


def test_quitting(mine):
    assert owner(mine).post("/api/local/quit").status_code == 200
    assert mine["process"].wait(30) == 0
    assert not (mine["folder"] / "running.json").exists()
