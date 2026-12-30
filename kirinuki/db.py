import os
import sqlite3
import threading
import time
from contextlib import closing

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT UNIQUE COLLATE NOCASE NOT NULL, pw TEXT NOT NULL,
  admin INTEGER NOT NULL DEFAULT 0, created REAL DEFAULT (unixepoch()));
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE,
  expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS tokens(token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE,
  name TEXT NOT NULL, created REAL DEFAULT (unixepoch()));
CREATE TABLE IF NOT EXISTS folders(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE,
  path TEXT UNIQUE NOT NULL, opts TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS videos(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE,
  folder_id INTEGER REFERENCES folders ON DELETE CASCADE, path TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
  collection TEXT NOT NULL DEFAULT '', size INTEGER, mtime REAL, duration REAL, width INTEGER, height INTEGER,
  codec TEXT, info TEXT, added REAL DEFAULT (unixepoch()));
CREATE INDEX IF NOT EXISTS videos_user ON videos(user_id);
CREATE TABLE IF NOT EXISTS visual(video_id INTEGER PRIMARY KEY REFERENCES videos ON DELETE CASCADE,
  shots BLOB, times BLOB, shot_id BLOB, codes BLOB, model TEXT);
CREATE TABLE IF NOT EXISTS lines(id INTEGER PRIMARY KEY, video_id INTEGER NOT NULL REFERENCES videos ON DELETE CASCADE,
  start REAL, end REAL, text TEXT, source TEXT, lang TEXT);
CREATE INDEX IF NOT EXISTS lines_video ON lines(video_id, source);
CREATE VIRTUAL TABLE IF NOT EXISTS lines_fts USING fts5(text, content='lines', content_rowid='id',
  tokenize='porter unicode61 remove_diacritics 2');
CREATE TRIGGER IF NOT EXISTS lines_ai AFTER INSERT ON lines BEGIN
  INSERT INTO lines_fts(rowid, text) VALUES (new.id, new.text); END;
CREATE TRIGGER IF NOT EXISTS lines_ad AFTER DELETE ON lines BEGIN
  INSERT INTO lines_fts(lines_fts, rowid, text) VALUES ('delete', old.id, old.text); END;
CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY, video_id INTEGER NOT NULL REFERENCES videos ON DELETE CASCADE,
  kind TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'queued', progress REAL DEFAULT 0, message TEXT DEFAULT '',
  opts TEXT NOT NULL DEFAULT '{}', created REAL DEFAULT (unixepoch()), seconds REAL);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status, id);
CREATE INDEX IF NOT EXISTS jobs_video ON jobs(video_id);
"""
# Each step runs once, in order, and is never edited afterwards. PRAGMA user_version counts the steps already taken.
MIGRATIONS = ["""
ALTER TABLE users ADD COLUMN email TEXT;
ALTER TABLE users ADD COLUMN email_ok INTEGER NOT NULL DEFAULT 0;
ALTER TABLE users ADD COLUMN active INTEGER NOT NULL DEFAULT 1;
ALTER TABLE users ADD COLUMN quota REAL;
ALTER TABLE users ADD COLUMN seen REAL;
ALTER TABLE sessions ADD COLUMN created REAL;
ALTER TABLE sessions ADD COLUMN seen REAL;
ALTER TABLE sessions ADD COLUMN agent TEXT NOT NULL DEFAULT '';
ALTER TABLE sessions ADD COLUMN ip TEXT NOT NULL DEFAULT '';
ALTER TABLE tokens ADD COLUMN detail TEXT NOT NULL DEFAULT '';
ALTER TABLE tokens ADD COLUMN seen REAL;
ALTER TABLE videos ADD COLUMN visual_at REAL;
UPDATE videos SET visual_at=1 WHERE id IN(SELECT video_id FROM visual);
ALTER TABLE jobs ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0;
ALTER TABLE jobs ADD COLUMN stop INTEGER NOT NULL DEFAULT 0;
CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE links(token TEXT PRIMARY KEY, kind TEXT NOT NULL, user_id INTEGER REFERENCES users ON DELETE CASCADE,
  data TEXT NOT NULL DEFAULT '{}', created REAL DEFAULT (unixepoch()), expires REAL NOT NULL);
CREATE TABLE activity(id INTEGER PRIMARY KEY, at REAL DEFAULT (unixepoch()), user_id INTEGER, who TEXT NOT NULL DEFAULT '',
  action TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '', ip TEXT NOT NULL DEFAULT '');
CREATE TABLE bins(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE, name TEXT NOT NULL,
  created REAL DEFAULT (unixepoch()));
CREATE INDEX bins_user ON bins(user_id);
CREATE TABLE bin_clips(id INTEGER PRIMARY KEY, bin_id INTEGER NOT NULL REFERENCES bins ON DELETE CASCADE,
  video_id INTEGER NOT NULL REFERENCES videos ON DELETE CASCADE, start REAL NOT NULL, end REAL NOT NULL, time REAL,
  note TEXT NOT NULL DEFAULT '', place REAL NOT NULL, added REAL DEFAULT (unixepoch()));
CREATE INDEX bin_clips_bin ON bin_clips(bin_id);
CREATE INDEX bin_clips_video ON bin_clips(video_id);
""", """
ALTER TABLE users ADD COLUMN waiting INTEGER NOT NULL DEFAULT 0;
UPDATE users SET email_ok=0 WHERE email_ok=1 AND EXISTS(SELECT 1 FROM users o WHERE lower(o.email)=lower(users.email) AND o.email_ok=1 AND o.id<users.id);
CREATE UNIQUE INDEX users_email ON users(lower(email)) WHERE email_ok=1;
""", """
CREATE TABLE connections(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE, kind TEXT NOT NULL,
  name TEXT NOT NULL, host TEXT NOT NULL DEFAULT '', account TEXT NOT NULL DEFAULT '', created REAL DEFAULT (unixepoch()));
ALTER TABLE folders ADD COLUMN name TEXT NOT NULL DEFAULT '';
ALTER TABLE folders ADD COLUMN connection_id INTEGER REFERENCES connections ON DELETE CASCADE;
ALTER TABLE folders ADD COLUMN remote TEXT NOT NULL DEFAULT '';
ALTER TABLE folders ADD COLUMN read_only INTEGER NOT NULL DEFAULT 0;
ALTER TABLE folders ADD COLUMN online INTEGER NOT NULL DEFAULT 0;
CREATE TABLE syncs(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE,
  folder_id INTEGER REFERENCES folders ON DELETE CASCADE, path TEXT NOT NULL DEFAULT '',
  connection_id INTEGER NOT NULL REFERENCES connections ON DELETE CASCADE, remote TEXT NOT NULL DEFAULT '', mode TEXT NOT NULL,
  deletes INTEGER NOT NULL DEFAULT 0, videos_only INTEGER NOT NULL DEFAULT 1, every INTEGER NOT NULL DEFAULT 0,
  primed INTEGER NOT NULL DEFAULT 0, last_at REAL, ok INTEGER, message TEXT NOT NULL DEFAULT '');
CREATE INDEX syncs_user ON syncs(user_id);
""", """
CREATE TABLE uploads(id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE, name TEXT NOT NULL,
  size INTEGER NOT NULL, folder_id INTEGER REFERENCES folders ON DELETE CASCADE, collection TEXT NOT NULL DEFAULT '',
  opts TEXT NOT NULL DEFAULT '{}', mark TEXT NOT NULL DEFAULT '', created REAL DEFAULT (unixepoch()), seen REAL DEFAULT (unixepoch()));
CREATE INDEX uploads_user ON uploads(user_id);
ALTER TABLE videos ADD COLUMN mark TEXT;
CREATE INDEX videos_mark ON videos(user_id, mark);
CREATE TABLE workers(id INTEGER PRIMARY KEY, name TEXT NOT NULL, token TEXT UNIQUE NOT NULL, created REAL DEFAULT (unixepoch()),
  seen REAL, detail TEXT NOT NULL DEFAULT '', active INTEGER NOT NULL DEFAULT 1);
ALTER TABLE jobs ADD COLUMN worker INTEGER;
ALTER TABLE jobs ADD COLUMN lease REAL;
CREATE TABLE gone(path TEXT PRIMARY KEY, at REAL DEFAULT (unixepoch()));
CREATE TABLE plans(id INTEGER PRIMARY KEY, name TEXT NOT NULL, gb REAL NOT NULL, price TEXT UNIQUE NOT NULL, amount INTEGER NOT NULL,
  currency TEXT NOT NULL, every TEXT NOT NULL, on_sale INTEGER NOT NULL DEFAULT 1);
ALTER TABLE users ADD COLUMN customer TEXT;
ALTER TABLE users ADD COLUMN subscription TEXT;
ALTER TABLE users ADD COLUMN plan_id INTEGER REFERENCES plans;
ALTER TABLE users ADD COLUMN plan_state TEXT NOT NULL DEFAULT '';
ALTER TABLE users ADD COLUMN plan_until REAL;
ALTER TABLE users ADD COLUMN terms TEXT NOT NULL DEFAULT '';
ALTER TABLE users ADD COLUMN terms_at REAL;
ALTER TABLE users ADD COLUMN altered_at REAL;
""", """
CREATE TABLE plans_new(id INTEGER PRIMARY KEY, name TEXT NOT NULL, gb REAL NOT NULL, price TEXT UNIQUE, paypal TEXT UNIQUE, amount INTEGER NOT NULL,
  currency TEXT NOT NULL, every TEXT NOT NULL, on_sale INTEGER NOT NULL DEFAULT 1, CHECK(price IS NOT NULL OR paypal IS NOT NULL));
INSERT INTO plans_new(id,name,gb,price,amount,currency,every,on_sale) SELECT id,name,gb,price,amount,currency,every,on_sale FROM plans;
DROP TABLE plans;
ALTER TABLE plans_new RENAME TO plans;
""", """
CREATE TABLE people(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE, kind TEXT NOT NULL,
  name TEXT NOT NULL DEFAULT '', hidden INTEGER NOT NULL DEFAULT 0, total BLOB NOT NULL, count INTEGER NOT NULL, created REAL DEFAULT (unixepoch()));
CREATE INDEX people_user ON people(user_id, kind);
CREATE TABLE faces(id INTEGER PRIMARY KEY, video_id INTEGER NOT NULL REFERENCES videos ON DELETE CASCADE,
  person_id INTEGER REFERENCES people ON DELETE SET NULL, time REAL NOT NULL, kind TEXT NOT NULL, x REAL, y REAL, w REAL, h REAL, sure REAL, code BLOB NOT NULL, picture BLOB);
CREATE INDEX faces_video ON faces(video_id);
CREATE INDEX faces_person ON faces(person_id);
ALTER TABLE videos ADD COLUMN faces_at REAL;
CREATE TABLE tags(video_id INTEGER NOT NULL REFERENCES videos ON DELETE CASCADE, name TEXT NOT NULL COLLATE NOCASE, PRIMARY KEY(video_id, name)) WITHOUT ROWID;
CREATE INDEX tags_name ON tags(name);
ALTER TABLE videos ADD COLUMN missing INTEGER NOT NULL DEFAULT 0;
ALTER TABLE folders ADD COLUMN watch INTEGER NOT NULL DEFAULT 1;
CREATE TABLE previews(video_id INTEGER NOT NULL REFERENCES videos ON DELETE CASCADE, time REAL NOT NULL, picture BLOB NOT NULL);
CREATE INDEX previews_video ON previews(video_id, time);
CREATE TABLE reviews(id INTEGER PRIMARY KEY, bin_id INTEGER NOT NULL REFERENCES bins ON DELETE CASCADE, token TEXT UNIQUE NOT NULL, title TEXT NOT NULL DEFAULT '',
  pw TEXT NOT NULL DEFAULT '', expires REAL, download INTEGER NOT NULL DEFAULT 0, comments INTEGER NOT NULL DEFAULT 1, details INTEGER NOT NULL DEFAULT 1,
  created REAL DEFAULT (unixepoch()), seen REAL);
CREATE INDEX reviews_bin ON reviews(bin_id);
CREATE TABLE review_notes(id INTEGER PRIMARY KEY, review_id INTEGER NOT NULL REFERENCES reviews ON DELETE CASCADE, clip_id INTEGER NOT NULL REFERENCES bin_clips ON DELETE CASCADE,
  visitor TEXT NOT NULL, name TEXT NOT NULL, at REAL, text TEXT NOT NULL DEFAULT '', verdict TEXT NOT NULL DEFAULT '', created REAL DEFAULT (unixepoch()));
CREATE INDEX review_notes_review ON review_notes(review_id);
CREATE INDEX review_notes_clip ON review_notes(clip_id);
""", """
ALTER TABLE users DROP COLUMN customer;
ALTER TABLE users DROP COLUMN subscription;
ALTER TABLE users DROP COLUMN plan_id;
ALTER TABLE users DROP COLUMN plan_state;
ALTER TABLE users DROP COLUMN plan_until;
DROP TABLE plans;
""", """
CREATE TABLE people_folders(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE, name TEXT NOT NULL);
CREATE INDEX people_folders_user ON people_folders(user_id);
ALTER TABLE people ADD COLUMN folder_id INTEGER REFERENCES people_folders ON DELETE SET NULL;
ALTER TABLE people ADD COLUMN place INTEGER;
CREATE TABLE people_apart(a INTEGER NOT NULL REFERENCES people ON DELETE CASCADE, b INTEGER NOT NULL REFERENCES people ON DELETE CASCADE, PRIMARY KEY(a, b)) WITHOUT ROWID;
CREATE INDEX people_apart_b ON people_apart(b);
ALTER TABLE videos ADD COLUMN faces_twice INTEGER NOT NULL DEFAULT 0;
UPDATE videos SET faces_twice=1 WHERE (SELECT count(DISTINCT kind) FROM faces WHERE video_id=videos.id)>1;
""", """
ALTER TABLE connections ADD COLUMN near INTEGER NOT NULL DEFAULT 0;
CREATE TABLE people_log(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE, at REAL NOT NULL DEFAULT (unixepoch()), kind TEXT NOT NULL, batch TEXT, undone REAL, data TEXT NOT NULL);
CREATE INDEX people_log_user ON people_log(user_id, id);
CREATE INDEX people_log_batch ON people_log(batch);
UPDATE videos SET faces_twice=faces_twice|2 WHERE EXISTS(SELECT 1 FROM faces WHERE video_id=videos.id AND kind='real' AND sure<.87);
""", """
ALTER TABLE jobs ADD COLUMN started REAL;
CREATE TABLE paces(kind TEXT NOT NULL, how TEXT NOT NULL, worker INTEGER NOT NULL, seconds REAL NOT NULL, work REAL NOT NULL, PRIMARY KEY(kind, how, worker)) WITHOUT ROWID;
INSERT INTO paces SELECT kind, CASE kind WHEN 'speech' THEN json_extract(opts,'$.speech_model')||' '||json_extract(opts,'$.speech_task') ELSE '' END, 0, sum(seconds),
  sum(max(duration,1)*CASE kind WHEN 'compress' THEN width*height/1e6 ELSE 1 END) FROM jobs JOIN videos v ON v.id=video_id
  WHERE status='done' AND seconds>0 AND codec<>'photo' AND duration>0 AND width>0 AND (kind<>'speech' OR json_extract(opts,'$.speech_model')||json_extract(opts,'$.speech_task') IS NOT NULL) GROUP BY 1,2;
""", """
DELETE FROM paces WHERE kind='visual' AND how='';
INSERT INTO paces SELECT kind, CASE codec WHEN 'av1' THEN 'av1' ELSE '' END, 0, sum(seconds), sum(max(duration,1)) FROM jobs JOIN videos v ON v.id=video_id
  WHERE status='done' AND kind='visual' AND seconds>0 AND codec<>'photo' AND duration>0 GROUP BY 2;
""", """
UPDATE paces SET how='best' WHERE kind='compress' AND how='';
"""]
_local, _once, _ready = threading.local(), threading.Lock(), False


def _prepare(c):
    """Create or upgrade the database. An existing one is copied first, so an upgrade can always be undone."""
    c.executescript(SCHEMA)
    if c.execute("PRAGMA user_version").fetchone()[0] >= len(MIGRATIONS):
        return
    if c.execute("SELECT EXISTS(SELECT 1 FROM users)").fetchone()[0]:
        folder = config.DATA / "backups"
        folder.mkdir(exist_ok=True)
        f = folder / f"before-upgrade-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}.db"
        c.execute("VACUUM INTO ?", (str(f),))
        f.chmod(0o600)
        with closing(sqlite3.connect(f)) as copy:
            late = copy.execute("PRAGMA user_version").fetchone()[0] >= len(MIGRATIONS)
        if late:  # another process upgraded it in the meantime, and has the copy from before
            f.unlink()
    c.execute("BEGIN IMMEDIATE")  # all steps or none, so that nobody ever sees or copies a half-upgraded database
    try:
        for n in range(c.execute("PRAGMA user_version").fetchone()[0], len(MIGRATIONS)):  # asked again now that it is our turn
            for statement in MIGRATIONS[n].split(";\n"):
                c.execute(statement)
        c.execute(f"PRAGMA user_version={len(MIGRATIONS)}")
        c.execute("COMMIT")
    except BaseException:
        c.execute("ROLLBACK")
        raise


def db():
    """One autocommit connection per thread."""
    global _ready
    c = getattr(_local, "c", None)
    if c is None:
        config.DATA.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(config.DATA / "kirinuki.db", timeout=30, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.executescript("PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA foreign_keys=ON;")
        with _once:
            if not _ready:
                config.DATA.chmod(0o700)  # accounts and search data are nobody else's business on a shared computer
                _prepare(c)
                _ready = True
        _local.c = c
    return c


class tx:
    def __enter__(self):
        db().execute("BEGIN IMMEDIATE")
        return db()

    def __exit__(self, exc, *_):
        db().execute("ROLLBACK" if exc else "COMMIT")


def one(sql, *a):
    return db().execute(sql, a).fetchone()


def rows(sql, *a):
    return [dict(r) for r in db().execute(sql, a)]


def run(sql, *a):
    return db().execute(sql, a)
