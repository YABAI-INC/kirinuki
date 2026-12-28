"""Text in the picture: read, kept once for as long as it stands there, and found by searching."""
import json
import subprocess

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from kirinuki import auth, library, media, search, signs, visual
from kirinuki.db import one, rows, run


def card(text, size=48, at=(60, 200), back="#345"):
    im = Image.new("RGB", (960, 540), back)
    ImageDraw.Draw(im).multiline_text(at, text, "white", ImageFont.load_default(size))
    return im


def test_lines_that_belong_together():
    assert [t for t, _ in signs.look(np.asarray(card("Welcome to\nSpringfield")))] == ["Welcome to Springfield"]
    im = card("Welcome", at=(40, 40))
    ImageDraw.Draw(im).text((500, 440), "Way out", "yellow", ImageFont.load_default(40))
    got = signs.look(np.asarray(im))
    assert [t for t, _ in got] == ["Welcome", "Way out"]
    a, b, c, d = got[1][1]
    assert abs(a - 500) < 20 and 430 < b < d < 500 and c > 600
    assert signs.look(np.asarray(Image.new("RGB", (960, 540), "grey"))) == []


def test_patches():
    m = np.zeros((12, 20), bool)
    m[1:3, 1:5] = m[5:9, 3] = m[8, 3:9] = m[5:9, 8] = True  # a bar, and a U whose arms meet only at the bottom
    assert sorted(signs._patches(m)) == [[1, 1, 5, 3], [3, 5, 9, 9]]


@pytest.fixture(scope="module")
def film(tmp_path_factory):
    d = tmp_path_factory.mktemp("signs")
    for n, t in enumerate(["The harbour", "The harbour", "", "Chapter seven"]):  # the second only has another background
        card(t, back=["#345", "#533", "#474", "#222"][n]).save(d / f"{n}.png")
    f = d / "film.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-y", *(x for n in range(4) for x in ("-loop", "1", "-t", "3", "-r", "24", "-i", str(d / f"{n}.png"))), "-filter_complex", "concat=n=4", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(f)], check=True)
    return f


def test_in_a_video(film):
    uid = auth.create_user("sig", "long enough", False)
    uid = uid if isinstance(uid, int) else one("SELECT id FROM users WHERE name='sig'")["id"]
    info = media.probe(film)
    vid = library.add_video(uid, film, library.options(dict(screen=True)), info=info)
    assert {r["kind"] for r in rows("SELECT kind FROM jobs WHERE video_id=?", vid)} >= {"visual", "screen"}
    run("DELETE FROM jobs WHERE video_id=?", vid)
    r = visual.index_video(film, info)
    library.save_visual(vid, r)
    got = signs.lines(film, info, r["shots"].astype(float))
    assert [t for _, _, t, _ in got] == ["The harbour", "Chapter seven"], got
    assert abs(got[0][0]) < .1 and abs(got[0][1] - 6) < .6 and abs(got[1][0] - 9) < .1 and abs(got[1][1] - 12) < .1, got
    library.save_lines(vid, "screen", got)
    hits = search.search(uid, "harbour", dict(visual=False))
    assert len(hits) == 1 and hits[0]["lines"][0]["source"] == "screen" and hits[0]["end"] <= 3.1  # the shot, not the whole time it stands there
    assert search.search(uid, "harbour", dict(visual=False, screen=False)) == []
    json.dumps(hits)
