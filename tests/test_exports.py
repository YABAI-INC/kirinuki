"""Clips as files: every format can be opened again, and names follow the pattern."""
import io
import json
import subprocess
import zipfile

import pytest
from conftest import put_video
from fastapi.testclient import TestClient

from kirinuki import auth, clips, exports
from kirinuki.db import one, run
from kirinuki.main import app

H = {"x-kirinuki": "1"}


@pytest.fixture(scope="module")
def ola(sample):
    auth.create_user("ola", "long enough", True)
    with TestClient(app, headers=H) as c:
        c.post("/api/login", json=dict(name="ola", password="long enough"))
        c.vid = put_video(c, sample.read_bytes(), "A: B.mkv", "Trip/Day 1").json()["id"]
        run("DELETE FROM jobs WHERE video_id=?", c.vid)
        yield c


def seen(f):
    r = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(f)], capture_output=True, text=True, check=True).stdout)
    return {s["codec_name"]: s for s in r["streams"]}, float(r["format"].get("duration", 0))


@pytest.mark.parametrize("fmt,codec,sound", [("mp4", "h264", "aac"), ("hevc", "hevc", "aac"), ("av1", "av1", "aac"), ("vp9", "vp9", "opus"), ("prores", "prores", "pcm_s16le"), ("dnxhr", "dnxhd", "pcm_s16le"),
                                             ("mkv", None, None), ("gif", "gif", None), ("mp3", "mp3", None), ("wav", "pcm_s16le", None), ("png", "png", None), ("jpg", "mjpeg", None)])
def test_every_format(ola, fmt, codec, sound):
    v = one("SELECT * FROM videos WHERE id=?", ola.vid)
    s, long = seen(clips.clip(v, 1, 3, fmt, 120, 0, 24))
    if codec:
        assert codec in s and (sound is None or sound in s) and (sound is None or s[codec]["height"] <= 160)
    assert fmt in ("png", "jpg") or fmt == "mkv" or abs(long - 2) < .15, long


def test_animated_webp_silence_rate_and_loudness(ola):
    from PIL import Image
    v = one("SELECT * FROM videos WHERE id=?", ola.vid)
    assert Image.open(clips.clip(v, 0, 6, "webp", 90)).n_frames > 1
    s, _ = seen(clips.clip(v, 1, 3, "mp4", 0, -1, 24, 12))
    assert list(s) == ["h264"] and s["h264"]["r_frame_rate"] == "12/1"
    assert "aac" in seen(clips.clip(v, 1, 3, "mp4", 0, 0, 24, 0, True))[0]


def test_names_follow_the_pattern():
    v = dict(name="A/B: c", collection="Trip/Day 1", width=640, height=360)
    n = lambda p, **k: exports.named(p, v, 3661.5, 3664, 7, **k)  # noqa: E731
    assert n("{n} {name} {start}") == "007 A B c 01h01m01s" and n("{folder}_{length}_{size}") == "Day 1_2.5s_640x360"
    assert n("{note}", note="../../x") == ".. x" or "/" not in n("{note}", note="../../x")
    assert n("{nope} {search}", search="red car") == "{nope} red car" and n("") == n("{note}") == "007" and n("con") == "con_"


def test_many_at_once(ola):
    picks = [dict(video_id=ola.vid, start=1, end=2), dict(video_id=ola.vid, start=1, end=2.5), dict(video_id=ola.vid, start=4, end=5)]
    r = ola.post("/api/exports/zip", json=dict(picks=picks, how=dict(format="mp4", height=120, pad=.5), pattern="{folder} {start}"))
    assert r.status_code == 200, r.text
    assert zipfile.ZipFile(io.BytesIO(r.content)).namelist() == ["Day 1 00m01s.mp4", "Day 1 00m01s (2).mp4", "Day 1 00m04s.mp4"]
    for _ in range(2):
        r = ola.post("/api/exports/here", json=dict(picks=picks[:1], how=dict(format="jpg"), name="Stills"))
        assert r.status_code == 200, r.text
    assert sorted(f.name for f in (clips.edit_folder() / "Exports" / "Stills").iterdir()) == ["001 A_ B 00m01s (2).jpg", "001 A_ B 00m01s.jpg"], r.json()
    assert ola.post("/api/exports/zip", json=dict(picks=picks, how=dict(format="exe"))).status_code == 400
    assert ola.post("/api/exports/zip", json=dict(picks=[dict(video_id=ola.vid, start=5, end=2)])).status_code == 400
    assert not list(clips.CACHE.glob("tmp-*"))
