"""Photos: turned the right way, found by searching, and usable wherever a clip is."""
import base64
import io
import json
import subprocess

import numpy as np
import pytest
from conftest import put_video
from fastapi.testclient import TestClient
from PIL import Image

from kirinuki import auth, clips, library, media, photos, visual
from kirinuki.db import one, rows, run
from kirinuki.main import app

H = {"x-kirinuki": "1"}


def shot(fmt="JPEG", turned=1, size=(800, 600), mode="RGB"):
    """Red on top and blue below when seen as the camera meant it"""
    im = Image.new("RGB", size, "blue")
    im.paste("red", (0, 0, size[0], size[1] // 2))
    if turned == 6:
        im = im.transpose(Image.ROTATE_90)
    e = Image.Exif()
    e[0x0112], e[0x010F], e[0x0110] = turned, "Acme", "Acme One"
    b = io.BytesIO()
    im.convert(mode).save(b, fmt, **(dict(exif=e) if fmt in ("JPEG", "WEBP", "PNG", "AVIF", "TIFF") else {}))
    return b.getvalue()


@pytest.fixture(scope="module")
def ina():
    auth.create_user("ina", "long enough", True)
    with TestClient(app, headers=H) as c:
        c.post("/api/login", json=dict(name="ina", password="long enough"))
        c.vid = put_video(c, shot(turned=6), "Beach.JPG", "Trip").json()["id"]
        run("DELETE FROM jobs WHERE video_id=?", c.vid)
        v = one("SELECT * FROM videos WHERE id=?", c.vid)
        library.save_visual(c.vid, visual.index_video(v["path"], json.loads(v["info"])))
        yield c


def red_over_blue(im):
    x = np.asarray(im.convert("RGB"), np.int32)
    h, w = x.shape[:2]
    return x[h // 4, w // 2, 0] > 180 and x[h // 4, w // 2, 2] < 90 and x[3 * h // 4, w // 2, 2] > 180 and x[3 * h // 4, w // 2, 0] < 90


@pytest.mark.parametrize("fmt,ext", [("JPEG", "jpg"), ("PNG", "png"), ("WEBP", "webp"), ("BMP", "bmp"), ("TIFF", "tif"), ("AVIF", "avif")])
def test_formats(tmp_path, fmt, ext):
    f = tmp_path / f"a.{ext}"
    f.write_bytes(shot(fmt))
    i = media.probe(f)
    assert (i["width"], i["height"], i["codec"], i["duration"]) == (800, 600, "photo", 5) and red_over_blue(photos.upright(f, 400))


def test_odd_pictures(tmp_path):
    for n, im in dict(see=Image.new("RGBA", (31, 7), (0, 0, 0, 0)), grey=Image.new("L", (1, 1), 9), many=Image.new("P", (90, 3000)), deep=Image.fromarray(np.full((40, 40), 40000, np.uint16))).items():
        im.save(tmp_path / f"{n}.png")
        assert photos.upright(tmp_path / f"{n}.png", 640).mode == "RGB"
    assert photos.upright(tmp_path / "see.png", 640).getpixel((3, 3)) == (255, 255, 255)
    assert 140 < photos.upright(tmp_path / "deep.png", 640).getpixel((3, 3))[0] < 170
    (tmp_path / "bad.jpg").write_bytes(shot()[:900])
    (tmp_path / "text.png").write_text("hello")
    for n in ("bad.jpg", "text.png"):
        with pytest.raises(ValueError):
            media.probe(tmp_path / n)
            photos.upright(tmp_path / n, 640)


def test_turned_and_described(ina):
    v = next(x for x in ina.get("/api/videos").json() if x["id"] == ina.vid)
    assert (v["codec"], v["width"], v["height"], v["name"]) == ("photo", 800, 600, "Beach")
    d = ina.get(f"/api/videos/{ina.vid}/details").json()
    assert d["photo"]["camera"] == "Acme One" and d["container"] == "JPEG" and not d["direct"]
    for where in ("picture", "thumb?w=320"):
        r = ina.get(f"/api/videos/{ina.vid}/{where}")
        assert r.status_code == 200 and red_over_blue(Image.open(io.BytesIO(r.content))), where
    assert ina.get(f"/api/videos/{ina.vid}/play.m3u8?tab=x").status_code == 409


def test_found_and_filtered(ina):
    like = "data:image/jpeg;base64," + base64.b64encode(shot()).decode()
    find = lambda **o: ina.post("/api/search", json=dict(picture=like, options=o)).json()  # noqa: E731
    h = find()[0]
    assert h["video_id"] == ina.vid and h["photo"] and (h["start"], h["end"]) == (0, 5)
    assert find(kind="photo") and not find(kind="video")


def test_becomes_clips(ina):
    v = one("SELECT * FROM videos WHERE id=?", ina.vid)
    for fmt in ("mp4", "mkv", "gif", "png", "prores"):
        r = ina.get(f"/api/videos/{ina.vid}/clip?start=1&end=3&format={fmt}&height=240")
        assert r.status_code == 200, (fmt, r.text)
    assert ina.get(f"/api/videos/{ina.vid}/clip?start=1&end=3&format=mp3").status_code == 500
    f, a, b = clips.edit_file(v, 1, 3, 1)
    p = subprocess.run(["ffmpeg", "-v", "error", "-ss", "1", "-i", str(f), "-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "-"], capture_output=True, check=True)
    assert red_over_blue(Image.open(io.BytesIO(p.stdout))) and (a, b) == (1, 3) and abs(media.probe(f)["duration"] - 4) < .1


def test_folders_take_photos_only_when_asked(ina, tmp_path):
    (tmp_path / "poster.jpg").write_bytes(shot())
    uid = one("SELECT id FROM users WHERE name='ina'")["id"]
    fid = run("INSERT INTO folders(user_id,path,opts) VALUES(?,?,'{}')", uid, str(tmp_path)).lastrowid
    assert library.scan(fid)["added"] == 0
    run("UPDATE folders SET opts=? WHERE id=?", json.dumps(dict(photos=True)), fid)
    assert library.scan(fid)["added"] == 1
    v = one("SELECT id FROM videos WHERE folder_id=?", fid)["id"]
    assert {r["kind"] for r in rows("SELECT kind FROM jobs WHERE video_id=?", v)} == {"visual"}
    run("UPDATE folders SET opts='{}' WHERE id=?", fid)
    (tmp_path / "x.mp4").write_bytes(b"not a video")
    library.scan(fid, forget=False)
    assert not one("SELECT 1 FROM videos WHERE id=?", v) and (tmp_path / "poster.jpg").exists()
