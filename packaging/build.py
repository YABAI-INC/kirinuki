"""Put together the app for one platform, with its own Python and ffmpeg, so that nothing has to be installed first.

    python packaging/build.py win|mac|linux-x64|linux-arm64 [--models] [--out dist]

Any platform can be built from any other: nothing is compiled, only fetched and checked. The web page has to be built already.
`--models` brings the networks along (0.7 GB) for computers without internet; otherwise the app fetches them on first use."""
import argparse
import hashlib
import io
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CACHE = Path(os.environ.get("KIRINUKI_BUILD_CACHE") or HERE / "cache")
VERSION = re.search(r'VERSION = "(.+?)"', (ROOT / "kirinuki" / "config.py").read_text()).group(1)
PYTHON = "https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.12.16+20261215-{}-install_only_stripped.tar.gz"
BTBN = "https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-2026-11-30-12-45/ffmpeg-n8.1.3-1018-g945159fc5b-{}"
RIEDL = "https://ffmpeg.martin-riedl.de/download/macos/arm64/1795207104_9.1/{}.zip"
TARGETS = {
    "win": dict(python=("x86_64-pc-windows-msvc", "51ce1061f62891598a63d3adefd55d4e6381ac82f2d2dbc7fe352511789831da"), wheels=["win_amd64"],
                ffmpeg=[(BTBN.format("win64-gpl-shared-8.1.zip"), "c857d67074b27ebbe31f22aaffea840dbf471d199c141b7fa89f1f18c28c4022")]),
    "mac": dict(python=("aarch64-apple-darwin", "608715a9847420a9928bdf8d2fb8138b85fdd688880a5f957c25513160597255"),
                wheels=[f"macosx_{v}_{a}" for v in ("14_0", "13_0", "12_0", "11_0", "10_13", "10_12", "10_9") for a in ("arm64", "universal2")],
                ffmpeg=[(RIEDL.format("ffmpeg"), "1f66e9a690a7f1c9e60b012379f8869c11818d1797f45b21dbb2f2564ba61ae1"),
                        (RIEDL.format("ffprobe"), "6ef2df5f575042923a28537ab37adf936f28bf3e7b85de23a1447ed447ec1dbd")]),
    "linux-x64": dict(python=("x86_64-unknown-linux-gnu", "482ab7e324d42b0701f9ae88a8a86e9591b84a9a89d69e91d760796474609aad"),
                      wheels=[f"manylinux_2_{v}_x86_64" for v in (35, 34, 31, 28, 27, 26, 24, 17, 12, 5)] + ["manylinux2014_x86_64"],
                      ffmpeg=[(BTBN.format("linux64-gpl-shared-8.1.tar.xz"), "e74164b65c9ea1487ace76af2c1ff7b3b1476bd4d62bd584b0fd986e0a8f3222")]),
    "linux-arm64": dict(python=("aarch64-unknown-linux-gnu", "377068f63325422b75679c9c1b3f9a73d5630ea545b289cfe4bc6b969dfd1c20"),
                        wheels=[f"manylinux_2_{v}_aarch64" for v in (35, 34, 31, 28, 27, 26, 24, 17)] + ["manylinux2014_aarch64"],
                        ffmpeg=[(BTBN.format("linuxarm64-gpl-shared-8.1.tar.xz"), "3cf9679bd93da40c3c0baa18ad2ecff319e9a2ebca69633aa4b6095340bf1171")]),
}
DISTLIB = "distlib==0.4.0"  # its small Windows programs start a Python script that is attached to them


def fetch(url, sha256):
    f = CACHE / url.rsplit("/", 1)[1]
    f = f.with_name(sha256[:8] + "-" + f.name)
    if not f.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        print("Fetching", url, flush=True)
        part = f.with_name(f.name + ".part")
        for attempt in range(6):
            have = part.stat().st_size if part.exists() else 0
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers={"Range": f"bytes={have}-", "User-Agent": "kirinuki-build"}), timeout=60) as r:
                    with open(part, "ab" if r.status == 206 else "wb") as o:
                        shutil.copyfileobj(r, o, 1 << 20)
                break
            except OSError as e:
                if getattr(e, "code", 0) == 416 or attempt == 5:
                    break
        if hashlib.file_digest(open(part, "rb"), "sha256").hexdigest() != sha256:
            part.unlink()
            raise SystemExit(f"{url} is not the expected file")
        part.rename(f)
    return f


def unpack(f, to, keep):
    """Files of an archive for which `keep` gives a new relative path. Works for links too, on systems that have them."""
    links = []
    if f.suffix == ".zip":
        with zipfile.ZipFile(f) as z:
            for i in z.infolist():
                if not i.is_dir() and (p := keep(i.filename)):
                    (to / p).parent.mkdir(parents=True, exist_ok=True)
                    (to / p).write_bytes(z.read(i))
                    (to / p).chmod(0o755)
        return
    with tarfile.open(f) as t:
        for i in t:
            if not (p := keep(i.name)):
                continue
            (to / p).parent.mkdir(parents=True, exist_ok=True)
            if i.issym():
                links.append((to / p, i.linkname))
            elif i.isfile():
                with t.extractfile(i) as a, open(to / p, "wb") as b:
                    shutil.copyfileobj(a, b)
                (to / p).chmod(i.mode & 0o755 | 0o600)
    for p, target in links:
        p.unlink(missing_ok=True)
        os.symlink(target, p)


def lines(target):
    for x in (HERE / "lock.txt").read_text().splitlines():
        name, *rule = x.split("#")[0].split()[:2] or [""]
        if not name or rule and (target in rule[0].split(":")[1].split(",")) != rule[0].startswith("only:"):
            continue
        yield name


def pip(*args):
    subprocess.run([sys.executable, "-m", "pip", "--disable-pip-version-check", "-q", "--retries", "15", *args], check=True)


def packages(target, to):
    """Only ready-made wheels, and exactly the listed ones: nothing pulls in anything else."""
    pip("install", "--no-deps", "--only-binary=:all:", "--python-version", "3.12", "--implementation", "cp", "--no-compile", "--target", str(to),
        *(x for w in TARGETS[target]["wheels"] for x in ("--platform", w)), *lines(target))
    for junk in ("bin", "openvino/tools", "onnxruntime/transformers", "onnxruntime/quantization", "openvino/libs/openvino_intel_npu_compiler.dll",
                 "openvino/libs/openvino_intel_gpu_plugin.dll", "openvino/libs/libopenvino_intel_gpu_plugin.so"):
        p = to / junk
        shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
    for p in to.rglob("tests"):  # numpy and others bring their own tests
        if p.is_dir() and "site-packages" in str(p):
            shutil.rmtree(p, ignore_errors=True)


def program(to, models):
    shutil.copytree(ROOT / "kirinuki", to / "kirinuki", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "web" / "dist", to / "web" / "dist")
    for extra in ("premiere", "resolve", "docs"):
        if (ROOT / extra).is_dir():
            shutil.copytree(ROOT / extra, to / extra)
    for f in ("LICENSE", "THIRD-PARTY.md", "README.md"):
        if (ROOT / f).exists():
            shutil.copy(ROOT / f, to)
    if models:
        (to / "models").mkdir()
        for f in models.iterdir():
            if f.name.split("-")[0].split(".")[0] in ("small", "face", "who", "text"):  # Large is for computers with a graphics card, and those fetch it
                shutil.copy(f, to / "models")
    (to / "installed").write_text("The app keeps its data in the user's own folder. Delete this file, or put a file called portable next to it, to keep the data here.\n")


def stub(kind, script):
    """A Windows program that runs `script` with the Python beside it."""
    d = CACHE / "distlib"
    if not d.exists():
        pip("install", "--no-deps", "--target", str(d), DISTLIB)
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("__main__.py", script)
    exe = "pythonw.exe" if kind == "w64" else "python.exe"
    return (d / "distlib" / f"{kind}.exe").read_bytes() + f"#!<launcher_dir>\\python\\{exe}\r\n".encode() + z.getvalue()


START = """import os, runpy, sys
here = os.path.dirname(os.path.abspath(sys.argv[0]))
sys.path.insert(0, os.path.join(here, "app"))
os.environ["KIRINUKI_LAUNCHER"] = os.path.join(here, "Kirinuki.exe")
sys.argv = ["kirinuki", *{args}, *sys.argv[1:]]
runpy.run_module("kirinuki", run_name="__main__")
"""
SHELL = """#!/bin/sh
here="$(cd "$(dirname "$(readlink -f "$0" 2>/dev/null || echo "$0")")" && pwd)"
export KIRINUKI_LAUNCHER="$here/{me}"
export PYTHONPATH="$here/{up}app"
exec "$here/{up}python/bin/python3" -P -m kirinuki {args}
"""


def script(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, newline="\n")
    path.chmod(0o755)


def build(target, out, models=None):
    t = TARGETS[target]
    top = out / f"Kirinuki-{VERSION}-{target}"
    shutil.rmtree(top, ignore_errors=True)
    base = top / "Kirinuki.app" / "Contents" / "Resources" if target == "mac" else top
    base.mkdir(parents=True)
    unused = re.compile(r"python/(include|share|lib/(tcl|tk|itcl|thread|pkgconfig|python3\.12/(test|idlelib|tkinter|turtledemo|ensurepip|site-packages|config-))|Lib/(test|idlelib|tkinter|turtledemo|ensurepip|site-packages)|tcl|libs)\b")
    unpack(fetch(PYTHON.format(t["python"][0]), t["python"][1]), base, lambda n: None if unused.match(n) else n)
    site = base / ("python/Lib/site-packages" if target == "win" else "python/lib/python3.12/site-packages")
    packages(target, site)
    program(base / "app", models)
    ends = re.compile(r"(^|/)(bin/)?(ffmpeg|ffprobe)(\.exe)?$|\.dll$|/lib/.*\.so(\.\d+)*$|LICENSE")
    for url, sha in t["ffmpeg"]:  # the Linux programs look for their libraries in ../lib
        unpack(fetch(url, sha), base / "app", lambda n: None if not ends.search(n) else "lib/" + Path(n).name if "/lib/" in n else
               "bin/" + ("ffmpeg-LICENSE" if "LICENSE" in n else Path(n).name))
    if target == "win":
        (top / "Kirinuki.exe").write_bytes(stub("w64", START.format(args='["open"]')))
        (top / "kirinuki-cli.exe").write_bytes(stub("t64", START.format(args="[]")))
        shutil.copy(HERE / "kirinuki.ico", top)
    elif target == "mac":
        c = top / "Kirinuki.app" / "Contents"
        script(c / "MacOS" / "Kirinuki", SHELL.format(up="../Resources/", me="Kirinuki", args='open "$@"'))
        script(c / "MacOS" / "kirinuki-cli", SHELL.format(up="../Resources/", me="Kirinuki", args='"$@"'))
        (c / "Info.plist").write_bytes(plistlib.dumps(dict(CFBundleName="Kirinuki", CFBundleIdentifier="app.kirinuki", CFBundleVersion=VERSION, CFBundleShortVersionString=VERSION,
                                                           CFBundleExecutable="Kirinuki", CFBundleIconFile="kirinuki", CFBundlePackageType="APPL", LSMinimumSystemVersion="14.0", NSHighResolutionCapable=True)))
        shutil.copy(HERE / "kirinuki.icns", c / "Resources")
    else:
        script(top / "kirinuki", SHELL.format(up="", me="kirinuki", args='"${@:-open}"').replace("#!/bin/sh", "#!/bin/bash"))
        script(top / "install.sh", (HERE / "install.sh").read_text())
        shutil.copy(HERE / "kirinuki.png", top)
    size = sum(f.stat().st_size for f in top.rglob("*") if f.is_file() and not f.is_symlink())
    print(f"{top}  {size / 1e6:.0f} MB", flush=True)
    return top


def pack(top, target):
    """One file to download. Zip for Windows; elsewhere tar, which keeps links and what may be run."""
    if target == "win":
        with zipfile.ZipFile(f := top.with_name(top.name + ".zip"), "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for p in sorted(top.rglob("*")):
                z.write(p, Path("Kirinuki") / p.relative_to(top))
    else:
        with tarfile.open(f := top.with_name(top.name + ".tar.gz"), "w:gz", compresslevel=6) as t:
            t.add(top / "Kirinuki.app" if target == "mac" else top, "Kirinuki.app" if target == "mac" else "Kirinuki")
    done(f)


def done(f):
    print(f"{f}  {f.stat().st_size / 1e6:.0f} MB  sha256 {hashlib.file_digest(open(f, 'rb'), 'sha256').hexdigest()}", flush=True)


def installer(top, target):
    """What most people want: a setup program for Windows, a disk image for a Mac. Each needs a tool: makensis (which also runs on Linux), and a Mac."""
    if target == "win":
        nsis = shutil.which("makensis") or next((str(p) for v in ("ProgramFiles(x86)", "ProgramFiles") if (p := Path(os.environ.get(v, "?"), "NSIS", "makensis.exe")).exists()), None)
        if not nsis:
            raise SystemExit("Making the setup program needs NSIS: apt install nsis, or choco install nsis")
        f = top.with_name(f"Kirinuki-{VERSION}-setup.exe")
        size = sum(x.stat().st_size for x in top.rglob("*") if x.is_file()) // 1024
        subprocess.run([nsis, "-V2", "-INPUTCHARSET", "UTF8", f"-DVERSION={VERSION}", f"-DFROM={top}", f"-DTO={f}", f"-DSIZE={size}", str(HERE / "windows.nsi")], check=True)
    elif target == "mac" and sys.platform == "darwin":
        app, f = top / "Kirinuki.app", top.with_name(top.name + ".dmg")
        subprocess.run(["codesign", "--force", "--deep", "--sign", os.environ.get("KIRINUKI_SIGN", "-"), str(app)], check=True)
        if not (top / "Applications").is_symlink():
            os.symlink("/Applications", top / "Applications")
        subprocess.run(["hdiutil", "create", "-quiet", "-ov", "-volname", "Kirinuki", "-srcfolder", str(top), "-format", "UDZO", str(f)], check=True)
    else:
        return
    done(f)


if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("target", choices=TARGETS)
    a.add_argument("--models", type=Path, help="folder with the networks, to bring them along")
    a.add_argument("--out", type=Path, default=ROOT / "dist")
    a.add_argument("--folder", action="store_true", help="only the folder, not the file to download")
    a.add_argument("--installer", action="store_true", help="also a setup program (Windows) or a disk image (only on a Mac)")
    a = a.parse_args()
    top = build(a.target, a.out.resolve(), a.models)
    if not a.folder:
        pack(top, a.target)
    if a.installer:
        installer(top, a.target)
