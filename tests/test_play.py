"""Watching whole videos, their details, and downloading them. Nothing here needs the worker."""
import io
import json
import subprocess
import time
import xml.etree.ElementTree as ET
import zipfile
from urllib.parse import unquote

import av
import pytest
from fastapi.testclient import TestClient

from kirinuki import agent, auth, config, jobs, library, play, settings
from kirinuki.db import run
from kirinuki.main import app
from conftest import put_video

H = {"x-kirinuki": "1"}


def client(name):
    c = TestClient(app, headers=H)
    assert c.post("/api/login", json=dict(name=name, password="password123")).status_code == 200
    return c


@pytest.fixture(scope="module")
def two(sample, tmp_path_factory):
    """Ann has a 20 s HEVC file with two pictures, two languages of sound and subtitles, and an MP4 every browser can open."""
    d = tmp_path_factory.mktemp("play")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=640x360:r=24000/1001:d=20", "-f", "lavfi", "-i", "color=green:s=320x180:r=24:d=20",
                    "-f", "lavfi", "-i", "sine=440:d=20", "-f", "lavfi", "-i", "sine=880:d=20", "-i", str(sample), "-map", "0", "-map", "1", "-map", "2", "-map", "3", "-map", "4:s",
                    "-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=error", "-c:a", "ac3", "-c:s", "copy", "-metadata:s:a:0", "language=jpn",
                    "-metadata:s:a:1", "language=eng", str(d / "two.mkv")], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=320x180:r=25:d=3", "-f", "lavfi", "-i", "sine=d=3", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-c:a", "aac",
                    str(d / "easy.mp4")], check=True)
    with TestClient(app, headers=H):
        jobs.pause(True)
        for n, admin in (("ann", True), ("bob", False)):
            auth.create_user(n, "password123", admin)
        ann, bob = client("ann"), client("bob")
        ids = [put_video(ann, (d / f).read_bytes(), f, c).json()["id"] for f, c in (("two.mkv", "Show/One"), ("easy.mp4", ""))]
        yield ann, bob, ids, d
        jobs.pause(False)


def probe(data, tmp_path):
    f = tmp_path / "x.ts"
    f.write_bytes(data)
    return json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(f)], capture_output=True, text=True, check=True).stdout)["streams"]


def test_details(two):
    ann, bob, (a, b), _ = two
    d = ann.get(f"/api/videos/{a}/details").json()
    assert [(v["width"], v["fps"]) for v in d["video"]] == [(640, 23.976), (320, 24.0)] and [t["lang"] for t in d["audio"]] == ["jpn", "eng"]
    assert d["subs"][0]["kind"] == "text" and not d["direct"] and d["file"] == "two.mkv"
    assert ann.get(f"/api/videos/{b}/details").json()["direct"]
    assert bob.get(f"/api/videos/{a}/details").status_code == 404


def test_pieces_join_up_from_any_place(two, tmp_path):
    ann, _, (a, _), _ = two
    lines = [x for x in ann.get(f"/api/videos/{a}/play.m3u8?tab=t1&audio=1&height=240").text.splitlines() if x and not x.startswith("#")]
    assert len(lines) == 4
    starts = {}
    for n in (2, 0, 1, 3):  # a jump forward, back again, and on past what was already made
        r = ann.get(f"/api/videos/{a}/{lines[n]}")
        assert r.status_code == 200, r.text
        v, s = sorted(probe(r.content, tmp_path), key=lambda x: x["codec_type"] != "video")
        assert (v["codec_name"], v["height"], s["codec_name"]) == ("h264", 240, "aac")
        starts[n] = float(v["start_time"])
    assert all(abs(starts[n] - 6 * n) < 0.06 for n in starts), starts


def test_other_picture_and_closing(two, tmp_path):
    ann, _, (a, _), _ = two
    r = ann.get(f"/api/videos/{a}/play/0.ts?tab=t2&track=1&height=0")
    assert next(s for s in probe(r.content, tmp_path) if s["codec_type"] == "video")["width"] == 320
    p = next(p for (_, tab), p in play.players.open.items() if tab == "t2")
    assert ann.delete("/api/players/t2").status_code == 204
    assert not p.dir.exists() and not p.running()
    assert ann.get(f"/api/videos/{a}/play/0.ts?tab=../x").status_code == 400 and ann.get(f"/api/videos/{a}/play/9.ts?tab=t2").status_code == 404


def test_one_person_has_two_players_at_most_and_idle_ones_go(two):
    ann, bob, (a, _), _ = two
    for t in ("p1", "p2", "p3"):
        assert ann.get(f"/api/videos/{a}/play/0.ts?tab={t}&height=240").status_code == 200
    assert {t for _, t in play.players.open} == {"p2", "p3"}
    assert bob.get(f"/api/videos/{a}/play/0.ts?tab=p1").status_code == 404
    play.players.tidy(time.monotonic() + 700)
    assert not play.players.open and not list(play.FOLDER.glob("*/*.ts"))


def test_captions(two):
    ann, bob, (a, b), _ = two
    t = ann.get(f"/api/videos/{a}/captions?track=0")
    assert t.text.startswith("WEBVTT") and "The dragons are flying" in t.text and t.headers["content-type"].startswith("text/vtt")
    run("INSERT INTO lines(video_id,start,end,text,source,lang) VALUES(?,1.5,2.5,'a <b> & c','speech','ja')", b)
    assert "00:00:01.500 --> 00:00:02.500\na &lt;b> &amp; c" in ann.get(f"/api/videos/{b}/captions?speech=ja").text
    assert ann.get(f"/api/videos/{b}/captions?track=0").status_code == 404 and bob.get(f"/api/videos/{a}/captions?track=0").status_code == 404


def test_download_one_or_many(two):
    ann, bob, (a, b), d = two
    r = ann.get(f"/api/videos/{a}/file?download=true")
    assert r.content == (d / "two.mkv").read_bytes() and "two.mkv" in r.headers["content-disposition"]
    part = ann.get(f"/api/videos/{b}/file", headers={"range": "bytes=10-19"})
    assert part.status_code == 206 and part.content == (d / "easy.mp4").read_bytes()[10:20]
    t = ann.post("/api/downloads", json=dict(videos=[a, b, 999999])).json()
    assert (t["videos"], t["missing"]) == (2, 1)
    z = zipfile.ZipFile(io.BytesIO(ann.get(f"/api/downloads/{t['id']}").content))
    assert z.testzip() is None and sorted(z.namelist()) == ["Show/One/two.mkv", "easy.mp4"] and z.read("easy.mp4") == (d / "easy.mp4").read_bytes()
    assert bob.get(f"/api/downloads/{t['id']}").status_code == 404 and bob.post("/api/downloads", json=dict(videos=[a])).status_code == 409
    assert bob.get(f"/api/videos/{a}/file").status_code == 404


def test_an_assistants_key_cannot_take_files(two):
    ann, _, (a, _), _ = two
    key = ann.post("/api/me/assistant", json=dict(name="helper")).json()["key"]
    c = TestClient(app, headers={**H, "authorization": f"Bearer {key}"})
    assert c.get("/api/videos").status_code == 200
    assert c.get(f"/api/videos/{a}/file").status_code == 401 and c.post("/api/downloads", json=dict(videos=[a])).status_code == 401


def test_pausing_needs_something_to_pause(two):
    ann, bob, _, _ = two
    q = ann.get("/api/jobs").json()
    assert q["paused"] and q["pausable"] and not bob.get("/api/jobs").json()["pausable"]
    run("UPDATE jobs SET status='done'")
    assert ann.post("/api/jobs/resume").status_code == 200
    assert not ann.get("/api/jobs").json()["pausable"] and ann.post("/api/jobs/pause").status_code == 409
    settings.put("paused", True)


def test_clips_for_an_admin_stay_off_a_public_server(two, monkeypatch):
    u = dict(admin=True, id=1)
    assert agent._beside(u)
    monkeypatch.setattr(config, "URL", "https://clips.example.com")
    assert not agent._beside(u)


def test_uploads_start_with_the_admins_choice(two):
    ann, *_ = two
    assert ann.get("/api/me").json()["compress_uploads"] is True and library.DEFAULTS["compress"] is False
    settings.put("compress_uploads", False)
    assert ann.get("/api/me").json()["compress_uploads"] is False


def test_a_bin_becomes_a_timeline(two):
    """The timeline has to describe the files beside it exactly: names, lengths, and where the chosen part lies in each."""
    ann, bob, ids, _ = two
    b = ann.post("/api/bins", json=dict(name="Cut & run")).json()["id"]
    ann.post(f"/api/bins/{b}/clips", json=dict(clips=[dict(video_id=ids[0], start=2, end=4), dict(video_id=ids[0], start=0.2, end=1.2, note="Opening <1>")]))
    r = ann.get(f"/api/bins/{b}/zip?format=timeline&handles=1")
    assert r.status_code == 200, r.text
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = z.namelist()
    assert len(names) == 5 and names[2:4] == ["Cut & run.xml", "Cut & run.otio"] and names[4].endswith(".txt")
    seq = ET.fromstring(z.read(names[2])).find("sequence")
    assert seq.findtext("name") == "Cut & run"
    items = seq.findall("media/video/track/clipitem")
    assert [unquote(x.findtext("file/pathurl")) for x in items] == names[:2] and items[1].findtext("name") == "Opening <1>"
    fps, at = int(seq.findtext("rate/timebase")) / (1.001 if seq.findtext("rate/ntsc") == "TRUE" else 1), 0
    for x, n, lead, length in zip(items, names, (1, 0.2), (2, 1)):
        a, e, i, o, d = (int(x.findtext(k)) for k in ("start", "end", "in", "out", "file/duration"))
        assert a == at and e - a == o - i == round(length * fps) and i == round(lead * fps)
        at = e
        with av.open(io.BytesIO(z.read(n))) as c:
            assert abs(sum(1 for _ in c.decode(video=0)) - d) <= 1 and d >= o
    assert len(seq.findall("media/audio/track")) == 2
    assert bob.get(f"/api/bins/{b}/zip?format=timeline").status_code == 404 and ann.get(f"/api/bins/{b}/zip?format=nonsense").status_code == 400
