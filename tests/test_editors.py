"""Editing programs: timeline files, and the script inside DaVinci Resolve against a stand-in for Resolve that keeps its documented rules."""
import importlib.util
import io
import json
import sys
import threading
import time
import xml.etree.ElementTree as ET
import zipfile

import pytest
from conftest import put_video
from fastapi.testclient import TestClient

from kirinuki import auth, clips, config, timeline
from kirinuki.db import one, run
from kirinuki.main import app

H = {"x-kirinuki": "1"}
spec = importlib.util.spec_from_file_location("resolve_script", config.ROOT / "resolve" / "Kirinuki.py")
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)


class Clip:
    def __init__(self, path):
        self.path = path

    def GetClipProperty(self, k):
        return {"File Path": self.path, "FPS": 24.0}[k]

    def GetName(self):
        return self.path.rsplit("/", 1)[-1]


class Item:
    def __init__(self, clip, start, end, first):
        self.clip, self.start, self.end, self.first = clip, start, end, first

    GetStart, GetEnd, GetName = (lambda s: s.start), (lambda s: s.end), lambda s: s.clip.GetName()


class Line:
    def __init__(self, fps="24", code="01:00:00:00"):
        self.fps, self.now, self.tracks, self.marks, self.first = fps, code, dict(video=[[]], audio=[[]]), {}, code

    def GetSetting(self, k):
        return dict(timelineFrameRate=self.fps, timelineDropFrameTimecode="1" if ";" in self.first else "0", timelineResolutionWidth="1920", timelineResolutionHeight="1080")[k]

    def GetStartFrame(self):
        return script.Editor.frames(self.first, float(self.fps), ";" in self.first)

    def GetEndFrame(self):
        return max([i.end for t in self.tracks.values() for x in t for i in x] or [self.GetStartFrame()])

    GetName, GetStartTimecode, GetCurrentTimecode = (lambda s: "Cut"), (lambda s: s.first), lambda s: s.now

    def SetCurrentTimecode(self, c):
        self.now = c

    def GetTrackCount(self, k):
        return len(self.tracks[k])

    def GetItemListInTrack(self, k, i):
        return self.tracks[k][i - 1]

    def AddTrack(self, k, sub=None):
        self.tracks[k].append([])
        return True

    def AddMarker(self, frame, colour, name, note, length):
        return self.marks.setdefault(frame, name) is name if frame not in self.marks else False


class Folder:
    def __init__(self, name):
        self.name, self.subs, self.clips = name, [], []

    GetName, GetSubFolderList, GetClipList = (lambda s: s.name), (lambda s: s.subs), lambda s: s.clips


class Resolve:
    """The project manager, the project and the media pool in one"""
    def __init__(self, line=None):
        self.root, self.line = Folder("Master"), line
        self.now = self.root

    GetProjectManager = GetCurrentProject = GetMediaPool = lambda s: s
    GetRootFolder, GetCurrentFolder, GetName, GetCurrentTimeline = (lambda s: s.root), (lambda s: s.now), (lambda s: "Film"), lambda s: s.line

    def AddSubFolder(self, up, name):
        up.subs.append(Folder(name))
        return up.subs[-1]

    def SetCurrentFolder(self, f):
        self.now = f

    def ImportMedia(self, paths):
        self.now.clips += [Clip(p) for p in paths]

    def CreateEmptyTimeline(self, name):
        self.line = Line()
        return self.line

    def SetCurrentTimeline(self, t):
        self.line = t

    def AppendToTimeline(self, infos):
        out = []
        for i in infos:
            n = i["endFrame"] - i["startFrame"] + 1
            for k in ("video", "audio"):
                t = self.line.tracks[k][i["trackIndex"] - 1]
                assert all(x.end <= i["recordFrame"] or x.start >= i["recordFrame"] + n for x in t), "something is there already"
                t.append(Item(i["mediaPoolItem"], i["recordFrame"], i["recordFrame"] + n, i["startFrame"]))
                out.append(t[-1])
        return out


@pytest.fixture(scope="module")
def ned(sample, tmp_path_factory):
    clips_at = tmp_path_factory.mktemp("clips")
    old = clips.edit_folder
    clips.edit_folder = lambda: clips_at
    if not one("SELECT 1 FROM users"):
        auth.create_user("root", "long enough", True)
    auth.create_user("ned", "long enough", True)
    auth.create_user("pam", "long enough")
    with TestClient(app, headers=H) as c:
        c.post("/api/login", json=dict(name="ned", password="long enough"))
        c.vid = put_video(c, sample.read_bytes(), "One & two.mkv").json()["id"]
        run("DELETE FROM jobs WHERE video_id=?", c.vid)
        yield c
    clips.edit_folder = old


def test_timecode_goes_both_ways():
    e = script.Editor
    assert e.frames("01:00:00:00", 24, False) == 86400 and e.frames("00:01:00;02", 29.97, True) == 1800 and e.frames("00:10:00;00", 29.97, True) == 17982
    for fps, drop in ((24, False), (29.97, True), (59.94, True), (25, False)):
        for f in (0, 1, 1799, 1800, 1801, 3596, 17981, 17982, 107892, 215784, 500001):
            assert e.frames(e.code(f, fps, drop), fps, drop) == f, (fps, drop, f)


def test_the_script_in_resolve_links_and_works(ned, request, monkeypatch, tmp_path):
    monkeypatch.setenv("KIRINUKI_CLIPS", str(tmp_path))
    class Server(script.Server):
        def __init__(self):
            self.url, self.key, self.c = "", "", ned  # one event loop for both sides, as in the real server

        def keep(self):
            pass

        def ask(self, method, where, body=None, timeout=40, file=None):
            r = self.c.request(method, "/api" + where.replace("wait=25", "wait=1"), json=body, headers={"authorization": "Bearer " + self.key} if self.key else {})
            if file and r.status_code == 200:
                return r.status_code, open(file, "wb").write(r.content) and None
            return r.status_code, r.json() if r.content else None
    opened, server, resolve = [], Server(), Resolve(Line(code="01:00:00:00"))
    monkeypatch.setattr(script.webbrowser, "open", opened.append)
    link, editor = script.Link(server), script.Editor(resolve, server)
    request.addfinalizer(link.stop.set)
    link.start()
    link.joining.set()

    def until(f):
        for _ in range(200):
            if x := f():
                return x
            time.sleep(.05)
        raise AssertionError("It did not happen")
    code = until(lambda: opened)[0].rsplit("/", 1)[-1]
    assert ned.get(f"/api/link/{code}").json()["program"] == "DaVinci Resolve"
    assert ned.post("/api/link/approve", json=dict(code=code)).status_code == 200
    e = until(lambda: (x := ned.get("/api/editors").json()) and x["editors"]["resolve"]["connected"] and x)
    assert not e["editors"]["premiere"]["connected"] and e["beside"]

    def ask(url, body):  # Resolve is used from this thread, as in the real script
        got = []
        t = threading.Thread(target=lambda: got.append(ned.post(url, json=body)), daemon=True)
        t.start()
        c = link.todo.get(timeout=20)
        link.answers.put(editor.run(c["action"], c["args"]))
        t.join(20)
        return got[0]
    s = ask("/api/premiere/run", dict(action="status")).json()
    assert s["project"] == "Film" and s["sequence"]["fps"] == 24 and s["sequence"]["playhead"] == 0
    picks = [dict(video_id=ned.vid, start=1, end=3, label="first"), dict(video_id=ned.vid, start=5, end=6, label="second")]
    r = ask("/api/premiere/place", dict(picks=picks, at="playhead", handles=1, editor="resolve")).json()
    assert r == dict(placed=[dict(start=0, end=2), dict(start=2, end=3)], track="V1 and A1", created=None)
    v = resolve.line.tracks["video"][0]
    assert [(i.start, i.end, i.first) for i in v] == [(86400, 86448, 24), (86448, 86472, 24)]
    resolve.line.now = "01:00:01:00"  # something is there, so a second pair of tracks is made
    assert ask("/api/premiere/place", dict(picks=picks[:1])).json()["track"] == "V2 and A2" and resolve.line.GetTrackCount("audio") == 2
    assert ask("/api/premiere/place", dict(picks=picks[:1], at="end")).json()["placed"] == [dict(start=3, end=5)]
    assert len(resolve.root.subs[0].clips) == 2 and resolve.now is resolve.root  # imported once, and the open bin stays open
    r = ask("/api/premiere/place", dict(picks=picks[:1], mode="insert"))
    assert r.status_code == 422 and "empty tracks" in r.text and r.json()["detail"].startswith("DaVinci Resolve")
    assert [c["track"] for c in ask("/api/premiere/run", dict(action="timeline", args=dict(start=0, end=2, audio=True))).json()["clips"]] == ["V1", "V2", "A1", "A2"]
    assert ask("/api/premiere/run", dict(action="mark", args=dict(markers=[dict(time=1, name="a"), dict(time=1, name="b")], playhead=2.5))).json() == dict(added=2)
    assert sorted(resolve.line.marks) == [24, 25] and resolve.line.now == "01:00:02:12"
    resolve.line = None
    assert ask("/api/premiere/place", dict(picks=picks[:1], at="end")).json()["placed"][0]["start"] == 0 and resolve.line
    assert ned.post("/api/premiere/place", json=dict(picks=picks, editor="premiere")).status_code == 409


def test_zip_for_every_program(ned):
    picks = [dict(video_id=ned.vid, start=1, end=3, label="A <b>", note="good"), dict(video_id=ned.vid, start=5, end=6)]
    for to, ends in dict(premiere=["xml"], resolve=["xml", "otio"], finalcut=["fcpxml"], avid=["aaf", "ale", "edl"], other=["otio", "xml", "fcpxml", "edl", "csv"]).items():
        r = ned.post("/api/editors/zip", json=dict(picks=picks, to=to, name='Cut: "1"', format="h264" if to != "avid" else ""))
        assert r.status_code == 200, r.text
        z = zipfile.ZipFile(io.BytesIO(r.content))
        names = z.namelist()
        assert [n for n in names if n[:3].isdigit()] == [f"00{i} One & two 00m0{s}s{'.mov' if to == 'avid' else '.mp4'}" for i, s in ((1, 1), (2, 5))]
        assert [n.rsplit(".", 1)[1] for n in names[2:-1]] == ends and all(n.startswith("Cut 1.") for n in names[2:-1]), names
    x = ET.fromstring(z.read("Cut 1.fcpxml"))
    assert [c.get("start") for c in x.iter("asset-clip")] == ["1s", "1s"] and [c.get("duration") for c in x.iter("asset-clip")] == ["2s", "1s"]
    assert x.find(".//asset/media-rep").get("src") == "./001%20One%20%26%20two%2000m01s.mp4"
    o = json.loads(z.read("Cut 1.otio"))["tracks"]["children"][0]["children"]
    assert [(c["source_range"]["start_time"]["value"], c["source_range"]["duration"]["value"]) for c in o] == [(24, 48), (24, 24)]
    assert "01:00:02:00 01:00:03:00" in z.read("Cut 1.edl").decode()
    assert ned.post("/api/editors/zip", json=dict(picks=picks, to="evil")).status_code == 400


def test_timelines_beside_the_editor_can_use_the_videos_themselves(ned):
    picks = [dict(video_id=ned.vid, start=1, end=3)]
    r = ned.post("/api/editors/here", json=dict(picks=picks, to="avid", originals=True)).json()
    assert len(r["files"]) == 3 and not r["opened"]
    from kirinuki.hw import editor_path
    path = one("SELECT path FROM videos WHERE id=?", ned.vid)["path"]
    ale = next(clips.edit_folder().glob("Timelines/*.ale")).read_text()
    assert editor_path(path) in ale and "00:00:01:00\t00:00:03:00" in ale
    with TestClient(app, headers=H) as c:
        c.post("/api/login", json=dict(name="pam", password="long enough"))
        assert c.post("/api/editors/here", json=dict(picks=picks)).status_code == 403
        assert c.post("/api/editors/zip", json=dict(picks=picks)).status_code == 404


def test_the_package_for_resolve(ned):
    z = zipfile.ZipFile(io.BytesIO(ned.get("/api/editors/resolve.zip").content))
    text = z.read("Kirinuki for Resolve/Kirinuki.py").decode()
    assert 'URL = "http://testserver"' in text and compile(text, "k", "exec")
    assert z.getinfo("Kirinuki for Resolve/Install on Mac.command").external_attr >> 16 == 0o755


def test_a_table_cannot_run_formulas():
    row = {"in": 0, "out": 1, "name": "=cmd()", "path": "a.mp4", "note": "+1"}
    assert "'=cmd()" in timeline.table("x", [row]) and "'+1" in timeline.table("x", [row])




def test_installing_with_one_button_needs_the_same_computer(ned, monkeypatch, tmp_path):
    from kirinuki import local, panel, system
    p = ned.get("/api/editors/programs").json()
    assert set(p["programs"]) == {"premiere", "resolve", "finalcut", "avid", "other"} and p["install"] == []
    assert ned.post("/api/editors/install", json=dict(to="resolve")).status_code == 404
    monkeypatch.setattr(local, "beside", lambda r: True)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert ned.get("/api/editors/programs").json()["install"] == ["resolve"]
    at = ned.post("/api/editors/install", json=dict(to="resolve")).json()["path"]
    assert at == str(tmp_path / "DaVinciResolve/Fusion/Scripts/Utility") and 'URL = "http://testserver"' in open(at + "/Kirinuki.py").read()
    monkeypatch.setattr(system, "MAC", True)
    monkeypatch.setattr(panel.Path, "home", lambda: tmp_path)
    said = []
    monkeypatch.setattr(panel.subprocess, "run", lambda c, **k: said.append(c))
    for _ in range(2):  # the second time replaces the first
        at = ned.post("/api/editors/install", json=dict(to="premiere")).json()["path"]
    assert sorted(str(f.relative_to(at)) for f in panel.Path(at).rglob("*") if f.is_file()) == sorted([*panel.FILES, "config.json"]) and said[0][:3] == ["defaults", "write", "com.adobe.CSXS.8"]
    with TestClient(app, headers=H) as c:
        c.post("/api/login", json=dict(name="pam", password="long enough"))
        assert c.post("/api/editors/install", json=dict(to="resolve")).status_code == 403 and c.get("/api/editors/programs").json()["install"] == []
