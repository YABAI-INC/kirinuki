"""Kirinuki for DaVinci Resolve. Start it from Workspace > Scripts > Kirinuki and leave its window open while you work: clips chosen in
Kirinuki then go onto the timeline. Uses nothing but Python 3.6 or later and Resolve's own scripting."""
import base64
import json
import os
import platform
import queue
import re
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import webbrowser

VERSION = "3.0.0"
URL = "http://localhost:8765"  # written by Kirinuki when it packs this file
KEPT = os.path.join(os.path.expanduser("~"), ".kirinuki", "resolve.json")
SAY = dict(status="Read the project", timeline="Read the timeline", frame="Captured the frame at the playhead", place="Placed clips", mark="Added markers")


class Problem(Exception):
    """Something the person should be told in these words"""


# ---- talking to Kirinuki
class Server:
    def __init__(self):
        self.url, self.key = URL, ""
        try:
            with open(KEPT, encoding="utf-8") as f:
                kept = json.load(f)
            self.url, self.key = kept.get("url") or URL, kept.get("key", "")
        except (OSError, ValueError):
            pass

    def keep(self):
        os.makedirs(os.path.dirname(KEPT), exist_ok=True)
        with os.fdopen(os.open(KEPT, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump(dict(url=self.url, key=self.key), f)

    def ask(self, method, where, body=None, timeout=40, file=None):
        """(status, answer)"""
        head = {"x-kirinuki": "1", "content-type": "application/json"}
        if self.key:
            head["authorization"] = "Bearer " + self.key
        at = re.sub(r"^(https?://)localhost(?=[:/]|$)", r"\g<1>127.0.0.1", self.url)
        head["host"] = re.sub(r"^https?://|/.*$", "", self.url)  # so that links in the answers are to the address the person uses
        r = urllib.request.Request(at + "/api" + where, None if body is None else json.dumps(body).encode(), head, method=method)
        try:
            with urllib.request.urlopen(r, timeout=timeout) as a:
                if file:
                    with open(file, "wb") as f:
                        while True:
                            b = a.read(1 << 20)
                            if not b:
                                return a.status, None
                            f.write(b)
                text = a.read().decode("utf-8")
                return a.status, json.loads(text) if text else None
        except urllib.error.HTTPError as e:
            try:
                why = json.loads(e.read().decode("utf-8")).get("detail")
            except (ValueError, AttributeError):
                why = None
            return e.code, why if isinstance(why, str) else "Request failed (%d)" % e.code


# ---- what Resolve can do
class Editor:
    def __init__(self, resolve, server=None):
        self.resolve, self.server = resolve, server

    def project(self):
        p = self.resolve.GetProjectManager().GetCurrentProject()
        if not p:
            raise Problem("No project is open")
        return p

    def line(self):
        t = self.project().GetCurrentTimeline()
        if not t:
            raise Problem("No timeline is open")
        return t

    @staticmethod
    def rate(t):
        return float(t.GetSetting("timelineFrameRate") or 24)

    @staticmethod
    def frames(code, fps, drop):
        """The number of a frame from its timecode"""
        h, m, s, f = (int(x) for x in re.split("[:;.]", code))
        n = int(round(fps))
        out = ((h * 60 + m) * 60 + s) * n + f
        if drop:  # the first numbers of every minute are left out, except of every tenth
            minutes = h * 60 + m
            out -= int(round(n / 15.0)) * (minutes - minutes // 10)
        return out

    @staticmethod
    def code(frame, fps, drop):
        n = int(round(fps))
        if drop:
            d = int(round(n / 15.0))
            tens, rest = divmod(frame, n * 600 - d * 9)
            frame += d * 9 * tens + (d * ((rest - d) // (n * 60 - d)) if rest > d else 0)
        return "%02d:%02d:%02d%s%02d" % (frame // (3600 * n), frame // (60 * n) % 60, frame // n % 60, ";" if drop else ":", frame % n)

    def drop(self, t):
        return str(t.GetSetting("timelineDropFrameTimecode") or "0") == "1"

    def playhead(self, t):
        """Frames from the start of the timeline"""
        fps, drop = self.rate(t), self.drop(t)
        return max(0, self.frames(t.GetCurrentTimecode(), fps, drop) - self.frames(t.GetStartTimecode(), fps, drop))

    def items(self, t, kind):
        zero = t.GetStartFrame()
        for i in range(1, t.GetTrackCount(kind) + 1):
            for c in t.GetItemListInTrack(kind, i) or ():
                yield i, c, c.GetStart() - zero, c.GetEnd() - zero

    def status(self, a):
        p = self.project()
        t, out = p.GetCurrentTimeline(), dict(project=p.GetName(), sequence=None, program="DaVinci Resolve")
        if t:
            fps = self.rate(t)
            out["sequence"] = dict(name=t.GetName(), end=(t.GetEndFrame() - t.GetStartFrame()) / fps, fps=fps, playhead=self.playhead(t) / fps,
                                   width=int(t.GetSetting("timelineResolutionWidth") or 0), height=int(t.GetSetting("timelineResolutionHeight") or 0),
                                   video_tracks=t.GetTrackCount("video"), audio_tracks=t.GetTrackCount("audio"), selected=[])
        return out

    def timeline(self, a):
        t, out = self.line(), []
        fps = self.rate(t)
        for kind in ("video", "audio") if a.get("audio") else ("video",):
            for i, c, x, y in self.items(t, kind):
                if y / fps > a.get("start", 0) and x / fps < a.get("end", 1e9):
                    on = c.GetClipEnabled() if hasattr(c, "GetClipEnabled") else True
                    out.append(dict(track="%s%d" % (kind[0].upper(), i), name=c.GetName(), start=x / fps, end=y / fps, on=on is not False))
        return dict(clips=out)

    def frame(self, a):
        self.line()
        folder = tempfile.mkdtemp(prefix="kirinuki-")
        file = os.path.join(folder, "frame.png")
        try:
            done = self.project().ExportCurrentFrameAsStill(file)
            for _ in range(50):
                if os.path.exists(file) and os.path.getsize(file):
                    break
                if done is False:
                    raise Problem("Resolve did not save the picture. Open the Edit or Color page and try again.")
                time.sleep(.1)
            else:
                raise Problem("Resolve did not save the picture")
            with open(file, "rb") as f:
                return dict(png=base64.b64encode(f.read()).decode())
        finally:
            for f in os.listdir(folder):
                os.unlink(os.path.join(folder, f))
            os.rmdir(folder)

    def fetch(self, files):
        """Clips made on this computer are used where they are. Others are downloaded, and kept, because the project uses them."""
        folder = os.environ.get("KIRINUKI_CLIPS") or os.path.join(os.path.expanduser("~"), "Movies" if sys.platform == "darwin" else "Videos", "Kirinuki")
        for f in files:
            if f.get("path") and os.path.exists(f["path"]):
                continue
            name = os.path.basename(f.get("file") or "")
            if not f.get("url") or not re.search(r"\.(mp4|mov)$", name, re.I):
                raise Problem("A clip has no downloadable file")
            f["path"] = os.path.join(folder, name)
            if not os.path.exists(f["path"]):
                os.makedirs(folder, exist_ok=True)
                part = f["path"] + ".part"
                status, why = self.server.ask("GET", f["url"], timeout=600, file=part)
                if status != 200:
                    raise Problem(why or "The clip could not be downloaded")
                os.replace(part, f["path"])

    def place(self, a):
        if a.get("mode", "empty") != "empty" and a.get("at") != "bin":
            raise Problem("Resolve only allows scripts to add clips to empty tracks. Under Existing clips, select Preserve.")
        self.fetch(a["files"])
        p = self.project()
        pool = p.GetMediaPool()
        root = pool.GetRootFolder()
        mine = next((f for f in root.GetSubFolderList() or () if f.GetName() == "Kirinuki"), None) or pool.AddSubFolder(root, "Kirinuki")
        was = pool.GetCurrentFolder()

        def known():
            return {os.path.normcase(os.path.normpath(c.GetClipProperty("File Path") or "")): c for c in mine.GetClipList() or ()}
        path = lambda f: os.path.normcase(os.path.normpath(f["path"]))  # noqa: E731
        have = known()
        need = [f["path"] for f in a["files"] if path(f) not in have]
        if need:
            pool.SetCurrentFolder(mine)
            pool.ImportMedia(need)
            have = known()
            if was:
                pool.SetCurrentFolder(was)
        work = []
        for f in a["files"]:
            c = have.get(path(f))
            if not c:
                raise Problem("Resolve could not import " + f["path"])
            own = float(c.GetClipProperty("FPS") or 24)
            work.append((c, int(round(f["in"] * own)), int(round(f["out"] * own)), f["out"] - f["in"], f.get("name", "")))
        if a["at"] == "bin":
            for c, x, y, _, _ in work:
                if hasattr(c, "SetMarkInOut"):
                    c.SetMarkInOut(x, y - 1)
            return dict(placed=[])
        t, created = p.GetCurrentTimeline(), None
        if not t:
            t = pool.CreateEmptyTimeline("Kirinuki selects")
            if not t:
                raise Problem("Resolve could not create a timeline. Create one and try again.")
            p.SetCurrentTimeline(t)
            created = t.GetName()
        fps, zero = self.rate(t), t.GetStartFrame()
        at = 0 if created else self.playhead(t) if a["at"] == "playhead" else self.last(t) if a["at"] == "end" else int(round(float(a["at"]) * fps))
        gap = int(round(a.get("gap", 0) * fps))
        long = [max(1, int(round(w[3] * fps))) for w in work]
        track = self.free(t, at, at + sum(long) + gap * (len(work) - 1), int(a.get("track") or 0))
        placed = []
        for (c, x, y, _, name), n in zip(work, long):
            got = pool.AppendToTimeline([dict(mediaPoolItem=c, startFrame=x, endFrame=y - 1, trackIndex=track, recordFrame=zero + at)])
            got = [g for g in got or () if g]
            if not got:
                raise Problem("Resolve did not place %s%s" % (name, ", after placing %d others" % len(placed) if placed else ""))
            x, y = min(g.GetStart() for g in got) - zero, max(g.GetEnd() for g in got) - zero
            placed.append(dict(start=x / fps, end=y / fps))
            at = max(at + n, y) + gap
        return dict(placed=placed, track="V%d and A%d" % (track, track), created=created)

    def last(self, t):
        return max([y for k in ("video", "audio") for _, _, _, y in self.items(t, k)] or [0])

    def free(self, t, a, b, wanted):
        """The lowest number whose video and audio track are both free there. Tracks are added if there is none."""
        busy = {i for k in ("video", "audio") for i, _, x, y in self.items(t, k) if y > a and x < b}
        locked = {i for k in ("video", "audio") for i in range(1, t.GetTrackCount(k) + 1) if hasattr(t, "GetIsTrackLocked") and t.GetIsTrackLocked(k, i)}
        if wanted and wanted in busy | locked:
            raise Problem("Track %d is not empty at that position" % wanted)
        i = wanted or next(i for i in range(1, 1000) if i not in busy | locked)
        for k in ("video", "audio"):
            while t.GetTrackCount(k) < i:
                if not (t.AddTrack(k, "stereo") if k == "audio" else t.AddTrack(k)):
                    raise Problem("Resolve could not add a track")
        return i

    def mark(self, a):
        t, added = self.line(), 0
        fps, drop = self.rate(t), self.drop(t)
        for m in a.get("markers", ()):
            at = int(round(float(m["time"]) * fps))
            added += any(t.AddMarker(at + k, "Red", str(m.get("name") or "Kirinuki"), str(m.get("note") or ""), 1) for k in range(3))  # one frame holds one marker
        if a.get("playhead", -1) >= 0:
            t.SetCurrentTimecode(self.code(self.frames(t.GetStartTimecode(), fps, drop) + int(round(a["playhead"] * fps)), fps, drop))
        return dict(added=added)

    def run(self, action, args):
        """(ok, result)"""
        try:
            if action not in SAY:
                raise Problem("This script does not support that command. Install the current version from Kirinuki.")
            return True, getattr(self, action)(args)
        except Problem as e:
            return False, str(e)
        except Exception as e:
            return False, "%s: %s" % (type(e).__name__, e)


# ---- the connection. It lives in a thread of its own; Resolve is only ever used from the first one.
class Link(threading.Thread):
    def __init__(self, server):
        super().__init__(daemon=True)
        self.server, self.todo, self.answers, self.news, self.stop = server, queue.Queue(), queue.Queue(), queue.Queue(), threading.Event()
        self.joining = threading.Event()

    def tell(self, state, text):
        self.news.put((state, text))

    def run(self):
        wait = 0
        while not self.stop.is_set():
            try:
                if not self.server.key:
                    self.tell("off", "Not connected. Select Connect.")
                    self.joining.wait()
                    self.joining.clear()
                    if not self.stop.is_set():
                        self.join_up()
                    continue
                status, c = self.server.ask("GET", "/premiere/next?version=%s&wait=%d" % (VERSION, wait))
                if status in (401, 403):
                    self.server.key = ""
                    self.server.keep()
                    continue
                if status >= 400:
                    raise OSError(c)
                self.tell("on", "Connected to " + self.server.url)
                wait = 25
                if status == 200 and c:
                    self.todo.put(c)
                    ok, result = self.answers.get()
                    self.tell("did", SAY.get(c["action"], c["action"]) if ok else "%s failed: %s" % (SAY.get(c["action"], c["action"]), result))
                    self.server.ask("POST", "/premiere/done", dict(id=c["id"], ok=ok, result=result))
            except (OSError, ValueError):
                self.tell("off", "Kirinuki is not running at " + self.server.url)
                wait = 0
                self.stop.wait(3)

    def join_up(self):
        try:
            status, v = self.server.ask("POST", "/link/start", dict(computer=platform.node(), program="resolve"))
        except (OSError, ValueError):
            status, v = 0, "Cannot connect to Kirinuki at " + self.server.url
        if status != 200:
            self.tell("did", v)
            return
        self.tell("code", "Kirinuki opens in your browser. Verify that it shows %s, then confirm.\nIf it does not open, go to %s" % (v["code"], v["url"]))
        webbrowser.open(v["url"])
        ends = time.time() + v["minutes"] * 60
        while time.time() < ends and not self.stop.is_set():
            try:
                status, r = self.server.ask("POST", "/link/poll", dict(secret=v["secret"]))
            except (OSError, ValueError):
                status, r = 0, None
            if status == 400:
                break
            if status == 200 and r["ready"]:
                self.server.key = r["key"]
                self.server.keep()
                return
            self.stop.wait(1.5)
        self.tell("did", "The code has expired. Select Connect to try again.")


def window(link, editor, ui, make):
    """A small window that says what is going on. Returns when it is closed."""
    disp = make(ui)
    w = disp.AddWindow({"ID": "Kirinuki", "WindowTitle": "Kirinuki", "Geometry": [200, 200, 420, 300]}, [ui.VGroup({"Spacing": 8}, [
        ui.Label({"ID": "State", "Text": "Connecting", "Weight": 0, "WordWrap": True}),
        ui.HGroup({"Weight": 0}, [ui.LineEdit({"ID": "Url", "Text": link.server.url, "ToolTip": "Address of the Kirinuki server"}), ui.Button({"ID": "Connect", "Text": "Connect", "Weight": 0})]),
        ui.CheckBox({"ID": "Edit", "Text": "Allow changes to the timeline", "Checked": True, "Weight": 0}),
        ui.TextEdit({"ID": "Done", "ReadOnly": True}),
        ui.HGroup({"Weight": 0}, [ui.Button({"ID": "Open", "Text": "Open Kirinuki"}), ui.Button({"ID": "Leave", "Text": "Disconnect"})])])])
    it = w.GetItems()

    def tick(ev=None):
        while not link.news.empty():
            state, text = link.news.get()
            if state != "did":
                it["State"].Text = text
            if state in ("did", "code"):
                it["Done"].PlainText = (time.strftime("%H:%M  ") + text + "\n" + (it["Done"].PlainText or ""))[:5000]
        if not link.todo.empty():
            c = link.todo.get()
            if c["action"] in ("place", "mark") and not it["Edit"].Checked:
                link.answers.put((False, "Changes are turned off in the Kirinuki window in Resolve."))
            else:
                link.answers.put(editor.run(c["action"], c["args"]))

    def connect(ev=None):
        url = it["Url"].Text.strip().rstrip("/")
        link.server.url = url if re.match("https?:", url) else "http://" + url
        link.server.key = ""
        link.joining.set()

    def leave(ev=None):
        link.server.key = ""
        link.server.keep()
    w.On.Kirinuki.Close = lambda ev: disp.ExitLoop()
    w.On.Connect.Clicked, w.On.Leave.Clicked, w.On.Open.Clicked = connect, leave, lambda ev: webbrowser.open(link.server.url)
    timer = ui.Timer({"ID": "Tick", "Interval": 200})
    disp.On.Tick.Timeout = tick
    timer.Start()
    w.Show()
    disp.RunLoop()
    timer.Stop()
    w.Hide()


def alone(link, editor):
    """Without windows, as in the free edition: links by itself and ends with Resolve."""
    if not link.server.key:
        link.joining.set()
    shown = None
    while True:
        while not link.news.empty():
            said = link.news.get()
            if said != shown:
                print(said[1])
                shown = said
        try:
            c = link.todo.get(timeout=1)
        except queue.Empty:
            try:
                if not editor.resolve.GetProductName():
                    return
            except Exception:
                return
            continue
        link.answers.put(editor.run(c["action"], c["args"]))


def main(names):
    app = names.get("resolve")
    if not app:
        try:
            app = names["bmd"].scriptapp("Resolve")
        except (KeyError, AttributeError):
            import DaVinciResolveScript
            app = DaVinciResolveScript.scriptapp("Resolve")
    if not app:
        print("Resolve does not allow external scripts. The free edition stopped doing so with version 21.1; use timeline files there.")
        return
    server = Server()
    link, editor = Link(server), Editor(app, server)
    link.start()
    try:
        fusion = names.get("fusion") or names.get("fu") or app.Fusion()
        ui = fusion.UIManager
        make = names["bmd"].UIDispatcher
    except (KeyError, AttributeError, TypeError):
        ui = None
    try:
        if ui:
            window(link, editor, ui, make)
        else:
            alone(link, editor)
    finally:
        link.stop.set()
        link.joining.set()


if __name__ == "__main__":
    main(globals())
