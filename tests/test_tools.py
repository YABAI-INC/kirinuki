import asyncio
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import uvicorn

from kirinuki import agent, auth, clips, config, db, hw, media, tools
from kirinuki.main import app

ROOT = Path(__file__).parent.parent
NODE = next((str(p) for p in (ROOT / ".node/bin/node",) if p.exists()), shutil.which("node"))


@pytest.fixture(scope="module")
def desk(sample, tmp_path_factory):
    """The app on a real port, with one indexed video and an assistant key."""
    d = tmp_path_factory.mktemp("clips")
    mp = pytest.MonkeyPatch()
    mp.setenv("KIRINUKI_CLIPS", str(d / "made"))
    door = socket.create_server(("127.0.0.1", 0))  # a free port, so that nothing else can be in the way
    server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
    th = threading.Thread(target=server.run, kwargs=dict(sockets=[door]), daemon=True)
    th.start()
    mp.setattr(tools, "URL", f"http://127.0.0.1:{door.getsockname()[1]}")
    mp.setenv("KIRINUKI_CEP", str(d))
    while not server.started:
        assert th.is_alive(), "the server did not start"
        time.sleep(0.05)
    uid = auth.create_user("dana", "password123", True)
    mp.setenv("KIRINUKI_KEY", auth.new_token(uid, "assistant"))
    f = config.DATA / "uploads" / "dana.mkv"
    f.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(sample, f)
    from kirinuki import library, jobs
    vid = library.add_video(uid, f, library.options({}), None, "Test Show")
    jobs.wake()
    for _ in range(400):
        if tools.names()[vid]["visual"] and tools.names()[vid]["subtitles"]:
            break
        time.sleep(0.2)
    yield uid, vid, d
    server.should_exit = True
    th.join(10)
    mp.undo()


def size(image):
    import io
    from PIL import Image
    return Image.open(io.BytesIO(image.data)).convert("RGB")


def test_find_look_and_dialogue(desk):
    _, vid, _ = desk
    assert "Test Show" in tools.library() and f"{vid}  dana" in tools.library("dana")
    text, sheet = tools.find(["a plain blue picture", "a plain red picture", "window please"], per_search=3, by="both")
    blue = re.search(r"A1 (\d+@[\d.]+-[\d.]+)", text)[1]
    i, a, b = tools.parse(blue)
    assert i == vid and 3.5 < a < 4.5 and 7.5 < b < 8.5
    assert '"Open the window please"' in text
    r, g, bl = size(sheet).getpixel((300, 180))  # first tile shows what its label says
    assert bl > 150 and r < 80
    assert "at once" not in tools.find(["anything"], within="no such show")[0] and "No video" in tools.find(["x"], within="nope")[0]
    strip = size(tools.look([f"{vid}@3-5", f"{vid}@0.5-11.5"], frames=4)[1])
    assert strip.size == (1536, 2 * 216)
    assert [max(range(3), key=strip.getpixel((x, 150)).__getitem__) for x in (200, 600, 1000, 1400)] == [0, 0, 2, 2]  # cut at 4 s
    assert strip.getpixel((200, 360))[0] > 150
    said = tools.dialogue(f"{vid}@5-6", around=1)
    assert "* Open the window please" in said and "dragons" not in said
    with pytest.raises(ValueError, match="VIDEO@START-END"):
        tools.look(["the red one"])


def test_made_files_are_exact_and_sequence_imports(desk):
    _, vid, d = desk
    text = tools.make_files([f"{vid}@5-6.5", f"{vid}@0.5-2"], handles=1, sequence="My / selects")
    made = sorted(p for p in (d / "made").glob("*.mp4"))
    assert len(made) == 2 and "(clip runs 1.00 to 2.50" in text and "(clip runs 0.50 to 2.00" in text
    info = media.probe(made[0])
    assert info["codec"] == "h264" and info["pix_fmt"] == "yuv420p" and len(info["audio"]) == 1
    tree = ET.parse(next((d / "made" / "Timelines").glob("My selects *.xml")))
    items = tree.findall(".//video/track/clipitem")
    assert [(x.findtext("start"), x.findtext("end"), x.findtext("in"), x.findtext("out")) for x in items] == \
        [("0", "36", "24", "60"), ("36", "72", "12", "48")]
    assert all(x.findtext("file/pathurl").startswith("file://localhost/") for x in items)
    prores = tools.make_files([f"{vid}@5-6"], format="prores")
    assert media.probe(next((d / "made").glob("*.mov")))["codec"] == "prores" and ".mov" in prores
    before = {p: p.stat().st_mtime_ns for p in made}
    tools.make_files([f"{vid}@5-6.5"], handles=1)
    assert {p: p.stat().st_mtime_ns for p in made} == before  # an existing file is reused, not cut again
    assert not list((d / "made").glob(".*.mp4"))


def test_key_cannot_change_the_library(desk):
    uid, vid, _ = desk
    for method, path, body in (("DELETE", f"/videos/{vid}", None), ("POST", "/reindex", dict(videos=[vid], kinds=["compress"])),
                               ("GET", "/users", None), ("POST", "/password", dict(old="password123", new="password456")),
                               ("GET", "/folders", None), ("POST", "/jobs/cancel", dict(ids=[]))):
        with pytest.raises(RuntimeError, match="Sign in first"):
            tools.call(method, path, json=body)
    other = auth.create_user("erin", "password123")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("KIRINUKI_KEY", auth.new_token(other, "assistant"))
        assert tools.names() == {}
        for f in (lambda: tools.look([f"{vid}@1-2"]), lambda: tools.call("POST", "/sheet", json=dict(tiles=[dict(video_id=vid, time=1)])),
                  lambda: tools.call("POST", "/edit-files", json=dict(picks=[dict(video_id=vid, start=1, end=2)]))):
            with pytest.raises(RuntimeError, match="No such video"):
                f()
        auth.set_password(other, "password456")
        with pytest.raises(RuntimeError, match="no longer valid"):
            tools.names()


def test_command_nobody_collects_is_dropped():
    async def go():
        r = agent.Relay()
        with pytest.raises(agent.HTTPException, match="504"):
            await r.run(1, "place", {}, 0.05)
        assert await r.take(1, 0.05) is None  # a panel opened later must not act on it
        job = asyncio.create_task(r.run(1, "status", {}, 2))
        c = await r.take(1, 1)
        r.finish(2, c["id"], True, "someone else")
        r.finish(1, c["id"], True, "mine")
        assert (await job)["result"] == "mine" and not r.answers
    asyncio.run(go())


@pytest.mark.skipif(not NODE, reason="needs node")
@pytest.mark.parametrize("version", ["27", "12"])
def test_whole_chain_to_premiere(desk, tmp_path, version):
    uid, vid, d = desk
    with pytest.raises(RuntimeError, match="not connected"):  # a panel that was unlinked no longer counts
        tools.editor_status()
    (tmp_path / "config.json").write_text(json.dumps(dict(url=tools.URL, key=auth.new_token(uid, "premiere"))))
    png = tmp_path / "frame.png"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=0x00ff00:s=640x360", "-frames:v", "1", str(png)], check=True)
    p = subprocess.Popen([NODE, str(ROOT / "tests/fake_premiere.js"), str(tmp_path), str(png)], stdin=subprocess.PIPE, text=True,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env={**os.environ, "PREMIERE": version})
    try:
        for _ in range(100):
            if tools.call("GET", "/premiere")["connected"]:
                break
            time.sleep(0.05)
        s = tools.editor_status()
        assert "Vidéo.prproj" in s and "23.976 fps" in s and "Playhead: 10.00s" in s and "intro.mp4" in s
        assert "Gaps on V1: 10.00-14.00" in tools.editor_timeline()
        one, two = f"{vid}@5-6.5", f"{vid}@0.5-2"
        assert "Placed on V1 and A1" in tools.editor_place([one, two])  # three seconds fit the gap
        t = tools.editor_timeline()
        assert "10.00-   11.50" in t and "11.50-   13.00" in t and "14.00-   20.00  outro" in t and "0.00-   10.00  intro" in t
        assert "Placed on V2 and A2" in tools.editor_place([one], at="1")  # taken there, so the next track
        with pytest.raises(RuntimeError, match="No free (video track|pair of tracks)"):
            tools.editor_place([one], at="1")
        assert "outro" in tools.editor_timeline(14, 15)
        tools.editor_place([one], at="14", mode="insert")
        assert "15.50-   21.50  outro" in tools.editor_timeline()
        tools.editor_place([one], at="0", mode="overwrite", track=2)
        assert "Added 1 clips to the Kirinuki bin" in tools.editor_place([two], at="bin")
        assert size(tools.editor_frame()[0]).getpixel((100, 100))[1] > 200
        assert "Added 1 markers" in tools.editor_mark([dict(time=3, name="soup")], playhead=4.5) and "4.50s" in tools.editor_status()
        p.stdin.write("close\n")
        p.stdin.flush()
        time.sleep(0.3)
        assert "No sequence is open" in tools.editor_status()
        if version == "12":
            with pytest.raises(RuntimeError, match="Open or make a sequence"):
                tools.editor_place([one, two])
            return
        assert "in a new sequence, Kirinuki selects" in tools.editor_place([one, two])
        assert tools.editor_timeline().count("\n") == 1  # only the two picks
        p.stdin.write("lock\n")
        p.stdin.flush()
        time.sleep(0.3)
        with pytest.raises(RuntimeError, match="turned off"):
            tools.editor_place([one])
        assert "V1" in tools.editor_timeline()
    finally:
        p.kill()
        print(p.communicate()[0])
        db.run("DELETE FROM tokens WHERE user_id=? AND name='premiere'", uid)  # disconnected, as in Settings


def test_stdio_server_answers(desk):
    from mcp import ClientSession, StdioServerParameters, stdio_client

    async def go():
        at = StdioServerParameters(command=str(ROOT / "python.sh"), args=["-m", "kirinuki", "tools"], cwd=str(ROOT),
                                   env={**os.environ, "KIRINUKI_SERVER": tools.URL})
        async with stdio_client(at) as (r, w), ClientSession(r, w) as s:
            await s.initialize()
            assert {t.name for t in (await s.list_tools()).tools} >= {"find", "look", "editor_place"}
            out = await s.call_tool("find", dict(searches=["blue"], per_search=2))
            assert [c.type for c in out.content] == ["text", "image"]
            bad = await s.call_tool("look", dict(clips=["nonsense"]))
            assert "VIDEO@START-END" in bad.content[0].text
    asyncio.run(go())


@pytest.mark.skipif(not NODE, reason="needs node")
def test_panel_links_itself_with_a_code_and_fetches_files(desk, tmp_path, sample):
    """A panel on another computer: no key, and no access to the files the server made."""
    import httpx
    from kirinuki import library
    base, uid = tools.URL, auth.create_user("remy", "password123")
    f = config.DATA / "uploads" / "remy.mkv"
    shutil.copy(sample, f)
    vid = library.add_video(uid, f, library.options(dict(visual=False, subtitles=False, speech="off")), None, "")
    (tmp_path / "config.json").write_text(json.dumps(dict(url=base)))
    p = subprocess.Popen([NODE, str(ROOT / "tests/fake_premiere.js"), str(tmp_path), "none"], stdin=subprocess.PIPE, text=True,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env={**os.environ, "KIRINUKI_CLIPS": str(tmp_path / "there")})
    try:
        p.stdin.write("connect\n")
        p.stdin.flush()
        opened = next(line for line in p.stdout if line.startswith("OPEN "))
        code = re.search(rf"{base}/#/link/(\w+)", opened)[1]
        with httpx.Client(base_url=base + "/api", headers={"x-kirinuki": "1"}, timeout=60) as c:
            assert c.post("/login", json=dict(name="remy", password="password123")).status_code == 200
            assert c.post("/link/approve", json=dict(code=code)).status_code == 200
            for _ in range(100):
                if c.get("/premiere").json()["connected"]:
                    break
                time.sleep(0.1)
            r = c.post("/premiere/place", json=dict(picks=[dict(video_id=vid, start=1, end=2)], at=1))
            assert r.status_code == 200 and r.json()["track"] == "V2 and A2", r.text
        got = list((tmp_path / "there").iterdir())
        assert len(got) == 1 and media.probe(got[0])["codec"] == "h264"
    finally:
        p.kill()


def test_bins_from_the_assistant(desk):
    _, vid, _ = desk
    assert "Added 1 clips to Picks" in tools.save_to_bin([f"{vid}@1-2"], "Picks", note="red")
    assert "Added 1" in tools.save_to_bin([f"{vid}@5-6"], "picks")
    assert tools.bins() == "Picks: 2 clips, 0:02.0" and f"{vid}@1.00-2.00" in tools.bins("picks") and "(red)" in tools.bins("Picks")
