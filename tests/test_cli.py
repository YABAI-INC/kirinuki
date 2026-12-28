"""The command line, against a Kirinuki it starts by itself."""
import json
import os
import subprocess
import sys
import time

import pytest

from kirinuki import cli, config


@pytest.fixture(scope="module")
def k(sample, tmp_path_factory):
    d = tmp_path_factory.mktemp("cli")
    (d / "films" / "Trip").mkdir(parents=True)
    (d / "films" / "Trip" / "Beach day.mkv").write_bytes(sample.read_bytes())
    env = {**os.environ, "KIRINUKI_DATA": str(d / "data"), "KIRINUKI_PORT": "18931", "KIRINUKI_WARM": "0", "KIRINUKI_CLIPS": str(d / "clips")}
    for x in ("KIRINUKI_SERVER", "KIRINUKI_KEY", "KIRINUKI_LOCAL"):
        env.pop(x, None)

    def run(*a, code=0, say=None):
        r = subprocess.run([sys.executable, "-m", "kirinuki", *map(str, a)], env=env, cwd=config.ROOT, input=say, capture_output=True, text=True, timeout=200)
        assert r.returncode == code, (a, r.returncode, r.stdout[-1500:], r.stderr[-1500:])
        return r.stdout
    run.dir, run.env = d, env
    yield run
    c = cli.Client.__new__(cli.Client)
    s = json.loads((d / "data" / "command-line.json").read_text())["sessions"]
    at, cookies = next(iter(s.items()))
    c.server, c.key, c.near = at, "", True
    c.open(at, cookies).http.post("/local/quit")
    for _ in range(40):
        if not (d / "data" / "running.json").exists():
            break
        time.sleep(.25)
    assert not (d / "data" / "running.json").exists()


def test_from_nothing_to_files(k):
    assert "1 files, 1 new" in k("add", k.dir / "films", "--speech", "off", "--wait")
    v = json.loads(k("list", "beach", "--json"))[0]
    assert v["visual"] and v["collection"] == "Trip" and k("list", "nothing like it", code=3) == ""
    hits = json.loads(k("search", "a plain red picture", "--json", "--limit", "3"))
    assert hits[0]["video_id"] == v["id"] and hits[0]["start"] < 1
    first = k("search", "a plain red picture", "--limit", "1", "--sheet", k.dir / "s.jpg")
    assert cli.parse(first.split()[0]) and (k.dir / "s.jpg").read_bytes()[:2] == b"\xff\xd8"
    k("search", "red", "--in", "no such folder", code=3)
    # what one prints, the other takes
    out = k("export", "-", "--to", k.dir / "out", "--height", "180", "--name", "{n} {name}", say=first).split("\n")[0]
    assert out.endswith("001 Beach day.mp4") and os.path.getsize(out) > 1000
    assert "001 Beach day (2).mp4" in k("export", first.split()[0], "--to", k.dir / "out", "--height", "180", "--name", "{n} {name}")
    assert k("timeline", first.split()[0], "--to", "resolve", "--out", k.dir / "t.zip").strip().endswith("t.zip")
    k("frame", f"{v['id']}@5", k.dir / "f.png")
    assert (k.dir / "f.png").read_bytes()[:4] == b"\x89PNG"
    assert "dragons are flying" in k("text", v["id"]) and "00:00:01,0" in k("text", v["id"], "--srt")
    assert "dragons" in k("search", "dragons flying", "--dialogue")
    k("tag", v["id"], "--add", "sea")
    assert json.loads(k("list", "--tag", "sea", "--json"))[0]["tags"] == ["sea"]


def test_looking_after_it(k):
    k("add", k.dir / "films", "--wait", code=1)  # it is linked already
    assert "1 files, 0.0 hours" in k("stats") and "0 with a problem" in k("verify", "--deep")
    a = k("pack", k.dir / "all.kirinuki")
    assert "1 files" in a and "1 files in the archive: 0 new" in k("unpack", k.dir / "all.kirinuki")
    os.rename(k.dir / "films", k.dir / "moved")
    assert "folder not reachable" in k("verify", code=1)
    n = json.loads(k("folders", "--json"))[-1]["id"]
    assert "Found 1 of 1" in k("relink", n, k.dir / "moved") and "0 with a problem" in k("verify")
    (k.dir / "one.mkv").write_bytes((k.dir / "moved" / "Trip" / "Beach day.mkv").read_bytes()[:-1])
    assert "video" in k("upload", k.dir / "one.mkv") and "already here" in k("upload", k.dir / "one.mkv")
    k("wait")
    assert "done" in k("queue")


def test_shell_and_mistakes(k):
    said = k("shell", say="a plain red picture\nstats\nexport nonsense\nhelp search\nquit\n")
    assert "Beach day" in said and "searchable by picture" in said and "is not a clip" in said and "--per-video" in said
    k("search", code=2)
    k("nonsense", code=2)
    k("frame", "x", "y.png", code=2)
    k("list", "--server", "http://127.0.0.1:1", code=4)


def test_what_is_kept_is_private(k):
    f = k.dir / "data" / "command-line.json"
    assert os.name == "nt" or f.stat().st_mode & 0o77 == 0
