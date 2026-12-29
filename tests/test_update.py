"""Installing a newer version: what is accepted, how it is put in place, and that a failure changes nothing."""
import hashlib
import io
import os
import subprocess
import tarfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from kirinuki import auth, config, news, settings, swap, update
from kirinuki.main import app

H = {"x-kirinuki": "1"}


def tree(at):
    return {str(p.relative_to(at)): p.read_text() for p in sorted(at.rglob("*")) if p.is_file()}


def fill(at, **files):
    for k, v in files.items():
        f = at / k.replace("__", "/")
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(v)


def test_swap_keeps_a_portable_library(tmp_path):
    base, new, old = tmp_path / "Kirinuki", tmp_path / "new", tmp_path / "old"
    fill(base, app__code="1", app__gone="1", app__data__library="mine", app__portable="", python__exe="1", start="1", mine="note")
    fill(new, app__code="2", app__installed="", python__exe="2", start="2")
    swap.swap(base, new, old, ["app", "python", "start"], "app")
    assert tree(base) == {"app/code": "2", "app/data/library": "mine", "app/portable": "", "python/exe": "2", "start": "2", "mine": "note"}


def test_swap_puts_everything_back_when_it_fails(tmp_path, monkeypatch):
    base, new, old = tmp_path / "Kirinuki", tmp_path / "new", tmp_path / "old"
    fill(base, app__code="1", app__installed="", app__data__library="mine", python__exe="1")
    fill(new, app__code="2", app__installed="")
    before = tree(base)
    with pytest.raises(OSError):
        swap.swap(base, new, old, ["app", "python"], "app")  # the new one has no python
    assert tree(base) == before


def package(version, target):
    b = io.BytesIO()
    with tarfile.open(fileobj=b, mode="w:gz") as t:
        for name, text in (("app/kirinuki/code", version), ("app/installed", ""), ("python/bin/python3", version), ("kirinuki", version)):
            i = tarfile.TarInfo("Kirinuki/" + name)
            i.size, i.mode = len(text), 0o755
            t.addfile(i, io.BytesIO(text.encode()))
    return b.getvalue()


@pytest.fixture
def copy(tmp_path, monkeypatch):
    """A packaged version 3.0.0, and a release of 9.1.0 that can be fetched."""
    if update.system.WINDOWS or update.system.MAC:
        pytest.skip("laid out as on Linux")
    top = tmp_path / "Kirinuki"
    fill(top, app__kirinuki__code="old", app__installed="", python__bin__python3="old", kirinuki="old")
    name = f"Kirinuki-9.1.0-{update.target()}.tar.gz"
    data = package("9.1.0", update.target())
    web = {name: data, "SHA256SUMS": f"{hashlib.sha256(data).hexdigest()}  {name}\n".encode()}
    start = f"{update.REPO}/releases/download/v9.1.0/"

    class Answer:
        status_code = 200

        def __init__(self, data):
            self.data, self.headers = data, {"content-length": str(len(data))}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def read(self):
            return self.data

        def iter_bytes(self, n):
            yield self.data
    monkeypatch.setattr(update.httpx, "stream", lambda method, url, **k: Answer(web[url.removeprefix(start)]))
    monkeypatch.setattr(update, "ROOT", top / "app")
    monkeypatch.setattr(update, "_try", lambda *a: None)
    return top, web, {k: start + k for k in web}, name


def test_a_package_is_put_in_place(copy):
    top, web, files, name = copy
    then = update.prepare("9.1.0", files)
    assert (top / "app" / "kirinuki" / "code").read_text() == "old"  # nothing has changed yet
    then()
    assert (top / "app" / "kirinuki" / "code").read_text() == "9.1.0" and (top / "kirinuki").stat().st_mode & 0o100
    update._clear()
    assert sorted(p.name for p in top.iterdir()) == ["app", "kirinuki", "python"]


def test_a_changed_or_foreign_file_is_refused(copy):
    top, web, files, name = copy
    before = tree(top)
    with pytest.raises(ValueError, match="somewhere else"):
        update.prepare("9.1.0", {**files, name: "https://evil.example/" + name})
    with pytest.raises(ValueError, match="no package"):
        update.prepare("9.1.0", {name: files[name]})  # without checksums there is nothing to compare it with
    web[name] += b"x"
    with pytest.raises(ValueError, match="damaged"):
        update.prepare("9.1.0", files)
    update._clear()
    assert tree(top) == before
    assert not update.allowed(f"{update.REPO}/releases/download/../../../x")


def test_a_copy_made_with_git(tmp_path, monkeypatch):
    env = {"GIT_AUTHOR_NAME": "a", "GIT_AUTHOR_EMAIL": "a@example.com", "GIT_COMMITTER_NAME": "a", "GIT_COMMITTER_EMAIL": "a@example.com"}
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    git = lambda at, *a: subprocess.run(["git", *a], cwd=at, check=True, capture_output=True, text=True).stdout.strip()
    far, near = tmp_path / "kirinuki.git", tmp_path / "near"
    far.mkdir()
    git(far, "init", "-q", "-b", "main")
    fill(far, code="1")
    git(far, "add", "."), git(far, "commit", "-qm", "1")
    git(tmp_path, "clone", "-q", str(far), str(near))
    fill(far, code="2")
    git(far, "commit", "-qam", "2"), git(far, "tag", "v9.1.0")
    monkeypatch.setattr(update, "ROOT", near)
    monkeypatch.setattr(update, "SOURCE", str(tmp_path))

    def bad(*a):
        raise ValueError("does not run")
    monkeypatch.setattr(update, "_try", bad)
    with pytest.raises(ValueError, match="does not run"):
        update.prepare("9.1.0", {})
    assert (near / "code").read_text() == "1"
    (near / "code").write_text("my own")
    assert "changed by hand" in update.why_not()
    with pytest.raises(ValueError, match="changed by hand"):
        update.prepare("9.1.0", {})
    git(near, "checkout", "code")
    monkeypatch.setattr(update, "_try", lambda *a: None)
    update.prepare("9.1.0", {})()
    assert (near / "code").read_text() == "2" and git(near, "symbolic-ref", "--short", "HEAD") == "main"


def test_only_admins_and_only_listed_versions(monkeypatch):
    with TestClient(app, headers=H) as c:
        auth.create_user("boss", "password123", True)
        auth.create_user("ann", "password123")
        boss, ann = TestClient(app, headers=H), TestClient(app, headers=H)
        assert boss.post("/api/login", json=dict(name="boss", password="password123")).status_code == 200
        assert ann.post("/api/login", json=dict(name="ann", password="password123")).status_code == 200
        for x in (boss, ann):
            x.post("/api/me/agree")
        settings.put("news", dict(at=1, newer=[dict(version="9.1.0", at="", notes="", files={"a": "b"}), dict(version="2.0.0", at="", notes="", files={})]))
        assert ann.post("/api/admin/news/install", json=dict(version="9.1.0")).status_code == 403
        assert c.post("/api/admin/news/install", json=dict(version="9.1.0")).status_code == 401
        assert boss.post("/api/admin/news/install", json=dict(version="9.2.0")).status_code == 404
        assert boss.post("/api/admin/news/install", json=dict(version="2.0.0")).status_code == 404  # never back
        began = []
        monkeypatch.setitem(update.now, "step", "")
        monkeypatch.setattr(update, "why_not", lambda: "")
        monkeypatch.setattr(update, "begin", lambda *a: began.append(a))
        assert boss.post("/api/admin/news/install", json=dict(version="9.1.0")).status_code == 409  # nothing here could start it again
        monkeypatch.setattr(update, "server", object())
        assert boss.post("/api/admin/news/install", json=dict(version="9.1.0")).status_code == 200 and began == [("9.1.0", {"a": "b"})]
        n = boss.get("/api/admin/news").json()
        assert [x["version"] for x in n["newer"]] == ["9.1.0"] and "files" not in n["newer"][0]


def test_the_new_version_has_to_open_a_copy_of_the_library(tmp_path):
    import sys
    if not (config.ROOT / "web" / "dist" / "index.html").exists():
        pytest.skip("the page has not been built")
    update._try(config.VERSION, config.ROOT, Path(sys.executable), tmp_path / "trial")
    with pytest.raises(ValueError, match="does not run"):
        update._try("9.1.0", config.ROOT, Path(sys.executable), tmp_path / "trial")
    assert not (tmp_path / "trial").exists() and os.path.exists(config.DATA / "kirinuki.db")
