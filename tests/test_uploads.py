"""Uploads that break off and carry on, duplicates, and who can choose compression."""
import json
import os
import subprocess
import threading

import httpx
import numpy as np
import pytest
from conftest import put_video
from fastapi.testclient import TestClient

from kirinuki import auth, config, jobs, library, media, settings, uploads, worker
from kirinuki.db import one, rows, run
from kirinuki.main import app

H = {"x-kirinuki": "1"}


@pytest.fixture(scope="module")
def two(sample):
    with TestClient(app, headers=H):
        out = []
        for n, admin in (("uma", False), ("ugo", False), ("una", True)):
            auth.create_user(n, "password123", admin)
            c = TestClient(app, headers=H)
            c.post("/api/login", json=dict(name=n, password="password123"))
            out.append(c)
        jobs.pause(True)
        yield (*out, sample.read_bytes())
        jobs.pause(False)


@pytest.fixture()
def begin(two):
    made = []

    def go(c=two[0], name="film.mkv", size=len(two[3]), **k):
        r = c.post("/api/uploads", json=dict(name=name, size=size, **k))
        if r.status_code == 200 and "id" in r.json():
            made.append(r.json()["id"])
        return r
    yield go
    for i in made:
        uploads.drop(i)


def test_carries_on_after_a_break_and_a_reload(two, begin, tmp_path):
    uma, _, _, data = two
    f = tmp_path / "f"
    f.write_bytes(data)
    mark = uploads.fingerprint(f)
    r = begin(collection="Show", mark=mark).json()
    uid, half = r["id"], len(data) // 2
    assert uma.patch(f"/api/uploads/{uid}?at=0", content=data[:half]).json() == dict(at=half)
    assert uma.patch(f"/api/uploads/{uid}?at=0", content=data[:half]).status_code == 409  # sent twice: refused, not doubled
    assert uma.post(f"/api/uploads/{uid}/finish").status_code == 409
    assert uma.get(f"/api/uploads/{uid}").json()["at"] == half
    assert [(x["name"], x["at"]) for x in uma.get("/api/tree").json()["unfinished"]] == [("film.mkv", half)]
    again = begin(name="renamed.mkv", collection="Other", mark=mark).json()  # after a reload, to another folder
    assert again == dict(id=uid, at=half)
    assert uma.patch(f"/api/uploads/{uid}?at={half}", content=data[half:]).json() == dict(at=len(data))
    vid = uma.post(f"/api/uploads/{uid}/finish").json()["id"]
    v = one("SELECT * FROM videos WHERE id=?", vid)
    assert (v["collection"], v["mark"]) == ("Other", mark) and v["path"].endswith("/renamed.mkv") and open(v["path"], "rb").read() == data
    assert not uploads.part(uid).exists() and uma.get("/api/uploads").json() == []
    # the same file once more: known before a byte is sent, and also when the browser could not say
    assert begin(mark=mark).json()["have"]["id"] == vid
    assert put_video(uma, data, "x.mkv").json()["have"]["id"] == vid
    assert len(rows("SELECT 1 FROM videos WHERE user_id=(SELECT id FROM users WHERE name='uma')")) == 1
    # but somebody else is told nothing about it
    assert "have" not in begin(two[1], mark=mark).json()


def test_a_connection_that_really_breaks(two, sample):
    """Over a real socket: whatever arrived before the line was cut counts."""
    import socket
    import time

    import uvicorn
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error", lifespan="off"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    ugo, data = two[1], two[3] + os.urandom(3 << 20)
    cookie = {"cookie": f"kirinuki_session={ugo.cookies['kirinuki_session']}", **H, "host": "localhost"}
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", headers=cookie) as c:
            uid = c.post("/api/uploads", json=dict(name="cut.mkv", size=len(data))).json()["id"]
            with socket.create_connection(("127.0.0.1", port)) as s:
                head = "".join(f"{k}: {v}\r\n" for k, v in cookie.items())
                s.sendall(f"PATCH /api/uploads/{uid}?at=0 HTTP/1.1\r\n{head}content-length: {len(data)}\r\n\r\n".encode() + data[:2 << 20])
                time.sleep(0.5)
            for _ in range(50):
                at = c.get(f"/api/uploads/{uid}").json()["at"]
                if at >= 2 << 20:
                    break
                time.sleep(0.1)
            assert at == 2 << 20
            assert c.patch(f"/api/uploads/{uid}?at={at}", content=data[at:]).json()["at"] == len(data)
            assert uploads.part(uid).read_bytes() == data
            assert c.delete(f"/api/uploads/{uid}").status_code == 200 and not uploads.part(uid).exists()
    finally:
        server.should_exit = True


def test_limits_and_strangers(two, begin):
    uma, ugo, _, data = two
    uid = begin().json()["id"]
    for r in (ugo.get(f"/api/uploads/{uid}"), ugo.patch(f"/api/uploads/{uid}?at=0", content=b"x"), ugo.post(f"/api/uploads/{uid}/finish"), ugo.delete(f"/api/uploads/{uid}")):
        assert r.status_code == 404
    assert TestClient(app, headers=H).post("/api/uploads", json=dict(name="a.mkv", size=1)).status_code == 401
    assert uma.patch(f"/api/uploads/{uid}?at=0", content=data + b"more").status_code == 400
    assert uma.patch(f"/api/uploads/{uid}?at=5", content=b"x").status_code == 409  # a gap
    assert begin(name="a.exe").status_code == begin(size=0).status_code == begin(size=-1).status_code == 400
    assert begin(folder=999).status_code == 404
    # what is on its way counts, so several at once cannot pass the limit together
    run("UPDATE users SET quota=? WHERE name='ugo'", len(data) * 1.5)
    assert begin(ugo).status_code == 200 and begin(ugo, name="b.mkv").status_code == 413
    assert put_video(uma, b"not a video", "fake.mkv").status_code == 400
    other = begin(name="swap.mkv", mark="s:" + "0" * 64).json()["id"]  # another file than the one announced
    uma.patch(f"/api/uploads/{other}?at=0", content=data)
    assert "not the same file" in uma.post(f"/api/uploads/{other}/finish").json()["detail"]
    assert not uploads.part(other).exists()


def test_old_uploads_are_cleared(two, begin):
    uid = begin(name="old.mkv").json()["id"]
    two[0].patch(f"/api/uploads/{uid}?at=0", content=b"abc")
    uploads.tidy()
    assert uploads.part(uid).exists()
    run("UPDATE uploads SET seen=seen-8*86400 WHERE id=?", uid)
    uploads.tidy()
    assert not uploads.part(uid).exists() and not one("SELECT 1 FROM uploads WHERE id=?", uid)


def test_a_disguised_playlist_opens_nothing(two, tmp_path):
    """ffmpeg goes by content. A playlist called film.mkv must not be able to read other people's files."""
    secret = tmp_path / "secret.ts"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=d=1", str(secret)], check=True)
    for text in (f"#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\n{secret}\n#EXT-X-ENDLIST\n", f"ffconcat version 1.0\nfile '{secret}'\n"):
        assert put_video(two[0], text.encode(), "film.mkv").status_code == 400
        trap = tmp_path / "trap.mkv"  # and the same if a linked file is exchanged after it was accepted
        trap.write_text(text)
        assert subprocess.run(["ffmpeg", "-v", "error", *media.SAFE, "-i", str(trap), "-f", "null", "-"], capture_output=True).returncode


def test_compression_is_the_default_and_only_some_can_refuse_it(two):
    uma, ugo, una, data = two
    job = lambda vid: one("SELECT * FROM jobs WHERE video_id=? AND kind='compress'", vid)  # noqa: E731
    vid = put_video(una, data, "c.mkv", opts=dict(visual=True)).json()["id"]
    j = job(vid)
    assert j and json.loads(j["opts"])["compress_quality"] == settings.get("compress_quality")
    refuse = dict(compress=False, compress_quality=40)
    assert una.get("/api/me").json()["may_compress"] and not job(put_video(una, data + b"1", "d.mkv", opts=refuse).json()["id"])
    run("UPDATE users SET admin=0 WHERE name='una'")
    try:
        assert not una.get("/api/me").json()["may_compress"]
        k = job(put_video(una, data + b"2", "e.mkv", opts=refuse).json()["id"])
        assert k and json.loads(k["opts"])["compress_quality"] == settings.get("compress_quality")
        assert una.post("/api/reindex", json=dict(videos=[vid], kinds=["compress"])).status_code == 403
        settings.put("user_compress", True)
        assert not job(put_video(una, data + b"3", "f.mkv", opts=refuse).json()["id"])
        assert una.post("/api/jobs/cancel", json=dict(ids=[k["id"]])).status_code == 200 and job(k["video_id"])["status"] == "cancelled"
        assert una.post("/api/reindex", json=dict(videos=[k["video_id"]], kinds=["compress"])).status_code == 200 and job(k["video_id"])["status"] == "queued"
        slow = dict(compress_quality=40, compress_speed="best", compress_modern=True)
        o = json.loads(job(put_video(una, data + b"4", "g.mkv", opts=slow).json()["id"])["opts"])
        assert (o["compress_quality"], o["compress_speed"], o["compress_modern"]) == (26, "fast", True)  # the encoder is not theirs to choose
        settings.put("user_encoder", True)
        settings.put("user_compress", False)
        o = json.loads(job(put_video(una, data + b"5", "h.mkv", opts=slow | dict(compress=False)).json()["id"])["opts"])
        assert (o["compress_quality"], o["compress_speed"], o["compress_modern"]) == (40, "best", False)  # and now only that is
        settings.put("user_encoder", False)
        assert una.post("/api/jobs/cancel", json=dict(ids=[j["id"]])).status_code == 403
        una.post("/api/jobs/cancel", json=dict(ids=[]))
        left = {x["kind"]: x["status"] for x in rows("SELECT kind,status FROM jobs WHERE video_id=?", vid)}
        assert left["compress"] == "queued" and left["visual"] == "cancelled"
    finally:
        run("UPDATE users SET admin=1 WHERE name='una'")
    assert ugo.get("/api/me").json()["told"] is False
    ugo.post("/api/me/agree", json=dict(to="altered"))
    assert ugo.get("/api/me").json()["told"] is True


def test_efficient_formats_are_left_alone_unless_asked(two):
    una = two[2]
    vid = put_video(una, two[3] + b"6", "i.mkv", opts=dict(compress=False)).json()["id"]
    n = lambda: len(rows("SELECT 1 FROM jobs WHERE video_id=? AND kind='compress'", vid))  # noqa: E731
    for codec in ("hevc", "av1"):
        run("UPDATE videos SET info=json_set(info,'$.codec',?) WHERE id=?", codec, vid)
        una.post("/api/reindex", json=dict(videos=[vid], kinds=["compress"]))
        assert not n()
    una.post("/api/reindex", json=dict(videos=[vid], kinds=["compress"], opts=dict(compress_modern=True)))
    assert n() == 1


def test_a_neighbouring_picture_at_a_cut_is_no_reason_to_keep_the_original(monkeypatch):
    info = dict(duration=100, fps=25, size=100, audio=[], subs=[])
    new = dict(info, size=50)
    cut = np.linspace(0.03, 0.97, 24)[5] * 100
    picture = np.eye(3)[:, :2]  # the third is no picture at all

    def check(copy, original=lambda t: int(t >= cut)):
        monkeypatch.setattr(worker, "_embed_at", lambda path, ts, info: np.array([picture[(copy if path == "copy" else original)(t)] for t in ts]))
        return worker._why_keep("original", "copy", info, new)

    assert check(lambda t: int(t >= cut + 0.02)) is None  # the copy is one picture late
    assert "similarity 0.00" in check(lambda t: int(t >= cut + 0.06))  # further off than that
    assert "similarity 0.00" in check(lambda t: int(t >= cut and abs(t - cut) > 1))  # that moment is damaged
    ends = lambda t: 2 if t > 95 else int(t >= cut)  # noqa: E731
    assert check(ends, ends) is None  # subtitles go on after the last picture
    assert "similarity 0.00" in check(ends)  # the copy ends early
    with pytest.raises(RuntimeError, match="Too few"):
        check(lambda t: 2, lambda t: 2)


def test_no_picture_is_dropped_when_the_file_gives_its_rate_wrongly(tmp_path):
    src, made = tmp_path / "rounded.mkv", tmp_path / "made.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=24000/1001:d=20", "-c:v", "libx264", "-preset", "ultrafast",
                    str(tmp_path / "exact.mkv")], check=True)
    # Matroska keeps the rate as a duration per picture: write 42 ms there, as the affected files have
    data = (tmp_path / "exact.mkv").read_bytes()
    at = data.index(b"\x23\xe3\x83\x84") + 4
    src.write_bytes(data[:at] + (42_000_000).to_bytes(4, "big") + data[at + 4:])
    info = media.probe(src)
    assert round(info["fps"], 2) == 23.81
    worker._encode(src, made, info, 26, lambda f: None, lambda: False)
    count = lambda p: subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts", "-of", "csv=p=0", str(p)],  # noqa: E731
                                     capture_output=True, text=True, check=True).stdout.count("\n")
    assert count(src) == count(made) == 480


def test_no_picture_after_the_end_is_not_an_error(tmp_path):
    src = tmp_path / "short.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:d=2", "-c:v", "libx264", str(src)], check=True)
    got = worker._embed_at(src, [1, 5], media.probe(src))
    assert got[0].any() and not got[1].any()
    assert not worker._embed_at(src, [5], media.probe(src)).any()


def test_lossless_sound_becomes_opus(tmp_path):
    src = tmp_path / "loud.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:d=4", "-f", "lavfi", "-i", "anoisesrc=d=4:r=48000", "-map", "0", "-map", "1", "-map", "1", "-map", "1",
                    "-c:v", "libx264", "-qp", "0", "-c:a:0", "flac", "-ac:a:0", "6", "-c:a:1", "aac", "-c:a:2", "pcm_s16le", "-ac:a:2", "2", str(src)], check=True)
    info = media.probe(src)
    seen = []
    tmp, said = worker.compress(src, info, 26, seen.append, lambda: False)
    assert seen and 0 < seen[-1] <= .95
    assert tmp, said
    assert [(a["codec"], a["channels"]) for a in media.describe(tmp)["audio"]] == [("opus", 6), ("aac", 1), ("opus", 2)]
    v = dict(id=0, path=str(src), size=info["size"])
    library.swap(v, tmp)
    assert src.stat().st_size < info["size"] and not tmp.exists() and config.DATA.exists()
