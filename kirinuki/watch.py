"""Notices what is added, moved or removed in linked folders on this computer, and looks there again by itself."""
import os
import re
import threading
import time
from pathlib import Path

from . import config, files, hw, jobs, library
from .db import one, rows
from .ops import log

CALM = float(os.environ.get("KIRINUKI_WATCH_CALM", "4"))  # seconds without a change before it looks, so a copy is finished first
ROUND = 600  # seconds between looks at folders that do not tell when something changes


def silent(path):
    """Windows drives in WSL and network drives never tell."""
    return hw.WSL and bool(re.match(r"/mnt/[a-z](/|$)", str(path))) or str(path).startswith("\\\\")


class Watcher(threading.Thread):
    def __init__(self, stop):
        super().__init__(daemon=True, name="watch")
        self.stop, self.due, self.seen, self.deaf = stop, {}, {}, set()

    def folders(self):
        return {r["path"]: r["id"] for r in rows("SELECT id,path FROM folders WHERE connection_id IS NULL AND watch=1") if os.path.isdir(r["path"])}

    def run(self):
        import watchfiles
        wanted = lambda _, p: Path(p).suffix.lower() in config.MEDIA_EXT | {""} and "/." not in p.replace(os.sep, "/")  # noqa: E731  a folder has no ending
        while not self.stop.is_set():
            try:
                plan = self.folders()
                loud = [p for p in plan if not silent(p) and p not in self.deaf]
                if not loud:
                    self.look(plan)
                    self.stop.wait(5)
                    continue
                for changes in watchfiles.watch(*loud, watch_filter=wanted, stop_event=self.stop, debounce=2000, step=200, rust_timeout=2000, yield_on_timeout=True, force_polling=False, raise_interrupt=False):
                    for _, p in changes:
                        if root := next((r for r in loud if p.startswith(r.rstrip(os.sep) + os.sep)), None):
                            self.due[plan[root]] = time.monotonic() + CALM
                    self.look(plan)
                    if self.folders() != plan:
                        break
            except OSError as e:  # usually the system's limit on watched folders
                log.warning("Folders cannot be watched, so they are looked at every %d minutes: %s", ROUND // 60, e)
                self.deaf |= set(self.folders())
            except Exception:
                log.exception("Watching folders failed; trying again")
                self.stop.wait(30)

    def look(self, plan):
        now = time.monotonic()
        for p, fid in plan.items():
            if silent(p) or p in self.deaf:
                if now - self.seen.setdefault(fid, now) > ROUND:
                    self.seen[fid], self.due[fid] = now, 0
        for fid in [f for f, t in self.due.items() if t <= now]:
            del self.due[fid]
            owner = one("SELECT u.* FROM folders f JOIN users u ON u.id=f.user_id WHERE f.id=?", fid)
            if not owner:
                continue
            try:
                with files.alone(files.Root(fid, owner)):
                    r = library.scan(fid, forget=False, calm=CALM)
            except (OSError, files.HTTPException):
                self.due[fid] = now + 60
                continue
            files._dirs.pop((owner["id"], fid), None)
            if r["fresh"]:
                self.due[fid] = time.monotonic() + CALM
            if r["added"] or r["moved"]:
                log.info("Noticed %d new and %d moved videos in folder %d", r["added"], r["moved"], fid)
                jobs.wake()
