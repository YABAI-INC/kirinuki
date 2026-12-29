"""The queue as the web server sees it: ask for work, stop it, and keep a worker process running while there is any.

Heavy work runs in its own process (worker.py). A graphics driver that crashes takes down the worker and not the app, and
all graphics memory is given back when the queue is empty. On AMD cards under WSL there is a third reason: the driver keeps
two processor cores busy for as long as a process that has touched the card is alive."""
import subprocess
import sys
import threading
import time

from . import config, library, settings
from .db import one, rows, run
from .ops import log
from .system import tied

LEASE = 90  # seconds a machine elsewhere may stay silent before its work goes to another
LANES = {"gpu": ("glance", "visual", "speech", "people", "screen", "compress"), "io": ("subtitles",)}  # a machine does one job of each at a time
ORDER = "kind='compress', kind IN('people','screen'), kind<>'glance', created, jobs.id"  # the order they are taken in
TRIES = 2  # how often a job may take the worker down with it before it counts as failed
_wake = threading.Event()
# Work on a network folder waits while that folder is not connected
REACHABLE = ("NOT EXISTS(SELECT 1 FROM videos rv JOIN folders rf ON rf.id=rv.folder_id "
             "WHERE rv.id=jobs.video_id AND rf.connection_id IS NOT NULL AND rf.online=0) "
             "AND NOT (EXISTS(SELECT 1 FROM settings WHERE key='bucket' AND value='0') "
             "AND EXISTS(SELECT 1 FROM videos bv WHERE bv.id=jobs.video_id AND bv.folder_id IS NULL))")


def wake():
    _wake.set()


def paused():
    return settings.get("paused")


def pause(on):
    settings.put("paused", on)
    wake()


def cancel(job_id):
    run("UPDATE jobs SET status='cancelled' WHERE id=? AND status='queued'", job_id)
    run("UPDATE jobs SET stop=1 WHERE id=? AND status='running'", job_id)


def retry(job_id):
    run("UPDATE jobs SET status='queued', message='', attempts=0, stop=0 WHERE id=? AND status IN('error','cancelled')", job_id)


def claim(kinds, worker=None):
    """The next job of these kinds, now marked as running, or None. `worker` is a row of `workers`, or None for this computer."""
    marks = ",".join("?" * len(kinds))
    while not paused():
        job = one(f"SELECT * FROM jobs WHERE status='queued' AND kind IN({marks}) AND {REACHABLE} "
                  "AND NOT (kind='subtitles' AND EXISTS(SELECT 1 FROM jobs w WHERE w.video_id=jobs.video_id "
                  "AND w.kind='visual' AND w.status IN('queued','running'))) "
                  "AND NOT (kind IN('people','screen') AND EXISTS(SELECT 1 FROM jobs w WHERE w.video_id=jobs.video_id "
                  "AND w.kind='visual' AND w.status IN('queued','running'))) "  # they go by the shots the other one finds
                  # never two machines on one video, as one of them may replace the file
                  "AND NOT EXISTS(SELECT 1 FROM jobs b WHERE b.video_id=jobs.video_id AND b.status='running' AND (b.kind='compress' OR jobs.kind='compress')) "
                  f"ORDER BY {ORDER} LIMIT 1", *kinds)
        if not job:
            return None
        # Claimed in one statement, so a job cancelled or taken a moment ago is not started
        if run("UPDATE jobs SET status='running', progress=0, stop=0, attempts=attempts+1, worker=?, lease=?, started=? WHERE id=? AND status='queued'",
               worker, time.time() + LEASE if worker else None, time.time(), job["id"]).rowcount:
            return dict(job)


# How much there is to do in a job, and what else its speed depends on. A photo counts as one, whatever it is.
WORK = ("CASE WHEN codec='photo' THEN 1 ELSE max(coalesce(duration,0),1)*CASE kind WHEN 'compress' THEN coalesce(width*height,0)/1e6 ELSE 1 END END work, "
        "CASE WHEN codec='photo' THEN 'photo' WHEN kind='speech' THEN json_extract(opts,'$.speech_model')||' '||json_extract(opts,'$.speech_task') ELSE '' END how")


def _learn(job_id, seconds):
    """Remember how fast this went. Older jobs count for less and less, so new hardware shows after a few."""
    j = one(f"SELECT kind,worker,{WORK} FROM jobs JOIN videos v ON v.id=video_id WHERE jobs.id=?", job_id)
    if j and j["work"] and j["how"] is not None:
        run("INSERT INTO paces VALUES(?,?,?,?,?) ON CONFLICT DO UPDATE SET seconds=seconds*.9+excluded.seconds, work=work*.9+excluded.work",
            j["kind"], j["how"], j["worker"] or 0, seconds, j["work"])


def _remaining(j, usual, now):
    """Seconds a running job still needs: at first by how long such jobs usually take, then more and more by its own speed."""
    p, spent = j["progress"] or 0, max(0, now - j["started"]) if j["started"] else 0
    if spent > 3 and p >= .03:
        own = spent / p
        trust = 1 if usual is None else min(1, 3 * p)
        return (trust * own + (1 - trust) * (usual or 0)) * (1 - p)
    return None if usual is None else max(0, usual - spent)


def forecast():
    """{job: (seconds of work, seconds until it is finished, whether that is certain enough to show)} for everything that runs or waits,
    by playing the queue through as the machines would take it. What was never timed counts as nothing, and makes all after it uncertain."""
    now, paces = time.time(), {}
    for r in rows("SELECT * FROM paces"):
        paces[r["kind"], r["how"], r["worker"]] = r["seconds"] / r["work"]
        paces.setdefault((r["kind"], r["how"]), r["seconds"] / r["work"])  # for a machine that has not done one yet
    todo = rows(f"SELECT jobs.id,video_id,kind,status,progress,started,worker,{WORK},{REACHABLE} open FROM jobs JOIN videos v ON v.id=video_id "
                f"WHERE status IN('queued','running') ORDER BY status='queued', kind='subtitles', {ORDER}")  # subtitles last, as they can depend on the rest
    at = [0] * bool(settings.get("work_here")) + [r["id"] for r in rows("SELECT id FROM workers WHERE active=1 AND seen>?", now - 45)]
    lane = {k: name for name, kinds in LANES.items() for k in kinds}
    free, ends, out = {(m, name): (0, True) for m in at for name in LANES}, {}, {}

    def usual(j, m):
        pace = paces.get((j["kind"], j["how"], m), paces.get((j["kind"], j["how"])))
        return None if pace is None else pace * j["work"]
    for j in todo:
        before = ends.setdefault(j["video_id"], {})
        if j["status"] == "running":
            m = j["worker"] or 0
            left = _remaining(j, usual(j, m), now)
            end = left or 0, left is not None
            free[m, lane[j["kind"]]] = end
        elif j["kind"] == "subtitles" and "visual" in before:  # read along with the pictures
            left, end = 0, before["visual"]
        else:
            spots = [k for k in free if k[1] == lane[j["kind"]]]
            spot = min(spots, key=lambda k: free[k][0], default=None)
            left = usual(j, spot[0] if spot else 0)
            if not spot or not j["open"]:  # nobody to do it, or its folder is away
                out[j["id"]] = left, 0, False
                continue
            wait = [free[spot]] + [e for k, e in before.items() if j["kind"] == "compress" or j["kind"] in ("people", "screen") and k == "visual"]
            end = max(w[0] for w in wait) + (left or 0), left is not None and all(w[1] for w in wait)
            free[spot] = end
        before[j["kind"]] = end
        out[j["id"]] = left, *end
    return out


def finish(job_id, status, message, seconds):
    if status == "done" and seconds:
        _learn(job_id, seconds)
    run("UPDATE jobs SET status=?, message=?, progress=?, seconds=?, worker=NULL, lease=NULL, attempts=CASE WHEN ?='queued' THEN 0 ELSE attempts END WHERE id=?",
        status, message, float(status == "done"), seconds, status, job_id)


def save_lines(job, source, lines, extra=False):
    """`extra`: subtitles that came along with a visual job. They also finish the job that was waiting for them, if it still is."""
    if extra:
        w = one("SELECT id FROM jobs WHERE video_id=? AND kind='subtitles' AND status='queued'", job["video_id"])
        if not w:
            return
        run("UPDATE jobs SET status='done', progress=1, message=? WHERE id=?", f"{len(lines)} lines", w["id"])
    library.save_lines(job["video_id"], source, lines)


def recover(why="", elsewhere=False):
    """Nobody is working on these now, so jobs marked as running were cut off. Try them again, but not for ever."""
    mine, args = ("worker IS NOT NULL AND lease<?", (time.time(),)) if elsewhere else ("worker IS NULL", ())
    run(f"UPDATE jobs SET status='cancelled' WHERE status='running' AND stop=1 AND {mine}", *args)
    run(f"UPDATE jobs SET status='error', message=? WHERE status='running' AND attempts>=? AND {mine}",
        why or "The worker stopped unexpectedly while doing this", TRIES, *args)
    run(f"UPDATE jobs SET status='queued', progress=0, worker=NULL, lease=NULL WHERE status='running' AND {mine}", *args)


class Supervisor(threading.Thread):
    def __init__(self):
        super().__init__(name="supervisor", daemon=True)
        self.stop, self.child, self.crashes = threading.Event(), None, 0

    def busy(self):
        return self.child is not None and self.child.poll() is None

    def run(self):
        while not self.stop.is_set():
            try:
                self.step()
            except Exception:
                log.exception("The job supervisor had a problem; carrying on")
                time.sleep(1)
            _wake.wait(1)
            _wake.clear()
        if self.busy():
            self.child.stdin.close()
            try:
                self.child.wait(20)
            except subprocess.TimeoutExpired:
                self.child.kill()
                self.child.wait()

    def step(self):
        recover("The machine doing this stopped answering", elsewhere=True)
        if self.busy():
            return
        if self.child is not None:
            code, self.child = self.child.returncode, None
            if code:
                self.crashes += 1
                log.error("The worker stopped unexpectedly (code %s)", code)
                recover()
                self.stop.wait(min(60, 2 ** self.crashes))
            else:
                self.crashes = 0
        if not self.stop.is_set() and not paused() and settings.get("work_here") and one(
                f"SELECT 1 FROM jobs WHERE (status='queued' OR status='running' AND worker IS NULL) AND {REACHABLE}"):
            recover()
            self.child = subprocess.Popen([sys.executable, "-m", "kirinuki", "worker", "--here"], cwd=config.ROOT,
                                          stdin=subprocess.PIPE, **tied())  # it stops when this pipe closes, also when we crash


def of_user(uid, where="", *args):
    return rows(f"SELECT j.*,v.name FROM jobs j JOIN videos v ON v.id=j.video_id WHERE v.user_id=? {where}", uid, *args)
