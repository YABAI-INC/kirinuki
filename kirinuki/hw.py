"""Which video hardware paths work on this computer.

NVIDIA is driven directly. AMD is driven through VAAPI on Linux, and in WSL through a Windows build of ffmpeg
(D3D11 to read, which works on any vendor, and AMF to write), because WSL itself offers no AMD video driver. Nothing is assumed from
the name of the card: each path must first reproduce a processor-made reference, and the verdict is kept until the
GPU, its driver or ffmpeg changes.
"""
import functools
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from . import config, system

SIZE = 256
# Only real containers. ffmpeg goes by content and not by name, and a playlist renamed to .mkv could otherwise make it open
# other files on this computer or addresses on the network.
CONTAINERS = "matroska,webm,mov,mp4,m4a,3gp,3g2,mj2,avi,mpegts,flv,live_flv,asf,ogg,mpeg,mxf"
ONNX = ("CUDAExecutionProvider", "DmlExecutionProvider", "CoreMLExecutionProvider")  # graphics cards ONNX Runtime may offer
WSL = Path("/dev/dxg").exists() and Path("/proc/sys/fs/binfmt_misc").exists()
LABELS = dict(cuda="NVIDIA", amf="AMD", vaapi="AMD or Intel on Linux", d3d11="Any GPU through Windows", qsv="Intel", videotoolbox="Apple", cpu="Processor")
DECODERS, ENCODERS = (("videotoolbox",), ("videotoolbox",)) if system.MAC else (("cuda", "d3d11"), ("cuda", "amf", "qsv")) if system.WINDOWS \
    else (("cuda", "d3d11", "vaapi"), ("cuda", "amf", "vaapi"))  # besides the processor
_lock = threading.RLock()


@functools.cache
def windows_ffmpeg():
    if system.WINDOWS:
        return shutil.which("ffmpeg")
    if not WSL:
        return None
    for p in (os.environ.get("KIRINUKI_WINDOWS_FFMPEG"), shutil.which("ffmpeg.exe"), "/mnt/c/ffmpeg/bin/ffmpeg.exe"):
        if p and Path(p).is_file():
            try:  # WSL can lose its ability to start Windows programs until it restarts
                subprocess.run([p, "-version"], capture_output=True, timeout=20, stdin=subprocess.DEVNULL, check=True)
                return p
            except (OSError, subprocess.SubprocessError):
                return None


def is_windows(name):
    return name in ("amf", "d3d11")


def exe(name):
    return windows_ffmpeg() if is_windows(name) else "ffmpeg"


def path_for(name, path):
    """The path as the chosen ffmpeg sees it. WSL-only files become \\\\wsl.localhost paths."""
    if not is_windows(name) or not WSL:
        return str(path)
    return subprocess.run(["wslpath", "-w", str(path)], capture_output=True, text=True, check=True).stdout.rstrip("\n")


def _powershell(command):
    """Output lines, or none when Windows cannot be asked."""
    try:
        r = subprocess.run(["powershell.exe" if system.WINDOWS else "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe", "-NoProfile", "-Command",
                            "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + command],
                           capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
        return [x.strip() for x in r.stdout.splitlines() if x.strip()]
    except (OSError, subprocess.SubprocessError):
        return []


@functools.cache
def windows_folder(name):
    """A Windows folder such as MyVideos or ApplicationData, as a path usable here."""
    if system.WINDOWS:
        return next(iter(_powershell(f"[Environment]::GetFolderPath('{name}')")), None)
    if not WSL:
        return None
    known = config.DATA / "windows-folders.json"
    try:
        saved = json.loads(known.read_text())
    except (OSError, ValueError):
        saved = {}
    said = _powershell(f"[Environment]::GetFolderPath('{name}')")
    found = subprocess.run(["wslpath", "-u", said[0]], capture_output=True, text=True).stdout.strip() if said else ""
    if found and saved.get(name) != found:
        config.DATA.mkdir(parents=True, exist_ok=True)
        known.write_text(json.dumps({**saved, name: found}))
    return found or saved.get(name)  # remembered from when Windows could be asked


def editor_path(path):
    """The path as an editing program sees it: a Windows path in WSL."""
    return path_for("d3d11" if WSL else "cpu", path)


def vaapi_env():
    return {**os.environ, "LIBVA_DRIVER_NAME": "d3d12"} if WSL and "LIBVA_DRIVER_NAME" not in os.environ else None


def _vaapi_node():
    return os.environ.get("KIRINUKI_VAAPI") or next(map(str, sorted(Path("/dev/dri").glob("renderD*"))), "/dev/dri/renderD128")


# ---- decoding
# Halving with bilinear filtering is an exact box average, so these chains do not alias.
CPU_CHAIN = f"scale={SIZE}:{SIZE}:flags=area,format=yuv444p"
CUDA_CHAIN = (f"scale_cuda=960:540:interp_algo=bilinear:format=yuv444p,scale_cuda=480:270:interp_algo=bilinear,"
              f"scale_cuda={SIZE}:{SIZE}:interp_algo=bilinear,hwdownload,format=yuv444p")


def decode_args(name, codec, pix_fmt):
    """(arguments before -i, filter chain)"""
    fmt = "p010le" if "10" in pix_fmt else "nv12"
    av1 = ["-c:v", "av1"] if codec == "av1" else []
    if name == "cuda":
        return ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda", *(["-c:v", "av1_cuvid"] if av1 else [])], CUDA_CHAIN
    if name == "d3d11":
        return ["-hwaccel", "d3d11va", "-hwaccel_output_format", "d3d11", *av1], f"hwdownload,format={fmt},{CPU_CHAIN}"
    if name == "videotoolbox":
        return ["-hwaccel", "videotoolbox"], CPU_CHAIN
    if name == "vaapi":  # this scaler only does 4:2:0; stopping at twice the size leaves the colour planes at full size
        return ["-hwaccel", "vaapi", "-hwaccel_device", _vaapi_node(), "-hwaccel_output_format", "vaapi", *av1], \
            f"scale_vaapi=w=960:h=540,scale_vaapi=w={2 * SIZE}:h={2 * SIZE},hwdownload,format={fmt},{CPU_CHAIN}"
    return [], CPU_CHAIN


# ---- encoding
def encode_args(name, codec, quality, best=False, ten_bit=False, fast=False):
    """(arguments before -i, filters to append, encoder arguments). Lower `quality` is better, as with CRF. `best`: for keeping, and with
    `fast` at about twice the speed for files a few percent larger."""
    q, fmt = str(quality), "p010le" if ten_bit else "nv12"
    main10 = ["-profile:v", "main10"] if ten_bit else []
    if name == "cuda":
        tune = ["-preset", "p4" if fast else "p6", "-tune", "hq", "-spatial-aq", "1", "-temporal-aq", "1", "-rc-lookahead", "32"] if best \
            else ["-preset", "p4"]
        return (["-hwaccel", "cuda"] if best else []), f"format={'p010le' if ten_bit else 'yuv420p'}", \
            ["-c:v", f"{codec}_nvenc", *tune, "-rc", "vbr", "-cq", q, "-b:v", "0"]
    if name == "amf":
        qp = [x for k in ("-qp_i", "-qp_p", *(["-qp_b"] if codec == "h264" else [])) for x in (k, q)]
        # Some ffmpeg builds ruin the picture when converting nv12 straight to p010, so 10-bit goes through planar first.
        return (["-hwaccel", "d3d11va"] if best else []), f"{'format=yuv420p10le,' if ten_bit else ''}format={fmt}", \
            ["-c:v", f"{codec}_amf", "-usage", "transcoding", "-quality", "quality" if best and not fast else "balanced", "-rc", "cqp",
             *qp, *main10]
    if name == "qsv":
        return [], f"format={fmt}", ["-c:v", f"{codec}_qsv", "-preset", "slow" if best and not fast else "medium", "-global_quality", q, *main10]
    if name == "videotoolbox":  # its scale runs the other way, from 1 to 100
        return [], f"format={fmt}", ["-c:v", f"{codec}_videotoolbox", "-q:v", str(max(1, min(100, 118 - 2 * quality))), *main10, *(["-tag:v", "hvc1"] if codec == "hevc" else [])]
    if name == "vaapi":
        return ["-vaapi_device", _vaapi_node()], f"format={fmt},hwupload", \
            ["-c:v", f"{codec}_vaapi", "-rc_mode", "CQP", "-qp", q, *main10]
    return [], f"format={'yuv420p10le' if ten_bit else 'yuv420p'}", \
        ["-c:v", "libx265" if codec == "hevc" else "libx264", "-preset", ("fast" if fast else "medium") if best else "veryfast", "-crf", q,
         *(["-x265-params", "log-level=error"] if codec == "hevc" else [])]


# ---- checking
def _ff(name, args, timeout=45, **kw):
    return subprocess.run([exe(name), "-v", "error", "-nostdin", "-y", *args], capture_output=True, timeout=timeout,
                          env=vaapi_env() if name == "vaapi" else None, **kw)


def _samples(d):
    """Two seconds of moving 1080p per format, made on the processor."""
    src = ["-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=24:duration=2"]
    for key, enc in {"hevc/10": ["-pix_fmt", "yuv420p10le", "-c:v", "libx265", "-x265-params", "log-level=error"],
                     "hevc/8": ["-pix_fmt", "yuv420p", "-c:v", "libx265", "-x265-params", "log-level=error"],
                     "h264/8": ["-pix_fmt", "yuv420p", "-c:v", "libx264"],
                     "av1/10": ["-pix_fmt", "yuv420p10le", "-c:v", "libsvtav1"],
                     "av1/8": ["-pix_fmt", "yuv420p", "-c:v", "libsvtav1"]}.items():
        f = Path(d, key.replace("/", "-") + ".mkv")
        if _ff("cpu", [*src, *enc, "-preset", "10" if "av1" in key else "ultrafast", str(f)]).returncode == 0:
            yield key, f


def _frames(name, f, codec, pix):
    pre, vf = decode_args(name, codec, pix)
    r = _ff(name, [*pre, "-i", path_for(name, f), "-map", "0:v:0", "-vf", vf, "-fps_mode", "passthrough", "-f", "rawvideo",
                   "pipe:1"])
    if r.returncode or not r.stdout:
        raise RuntimeError(_problem(r, "no output"))
    return np.frombuffer(r.stdout, np.uint8).reshape(-1, 3 * SIZE * SIZE).astype(np.int16)


def _problem(r, default):
    """First line ffmpeg complained with, without its [component @ address] prefix."""
    lines = [x for x in r.stderr.decode(errors="replace").splitlines() if x.strip()]
    return re.sub(r"^\[[^\]]*\] *", "", lines[0].strip())[:160] if lines else default


def _try(f, *a):
    try:
        return f(*a)
    except Exception as e:
        return str(e).strip()[:160] or type(e).__name__


def _try_decode(name, f, key, ref):
    got = _frames(name, f, key.split("/")[0], "yuv420p10le" if key.endswith("/10") else "yuv420p")
    if len(got) != len(ref):
        return f"{len(got)} frames instead of {len(ref)}"
    worst = np.abs(got - ref).mean(1).max()
    return f"picture differs by {worst:.1f}" if worst > 4 else None


def _try_encode(name, src, key, ref, out):
    codec, ten = key.split("/")[0], key.endswith("/10")
    pre, vf, enc = encode_args(name, codec, 20, best=ten, ten_bit=ten)
    out.touch()  # wslpath needs the file to exist
    r = _ff(name, [*pre, "-i", path_for(name, src), "-vf", vf, *enc, path_for(name, out)])
    if r.returncode:
        return _problem(r, "failed")
    got = _frames("cpu", out, codec, "yuv420p10le" if ten else "yuv420p")
    if len(got) != len(ref) or np.abs(got - ref).mean(1).max() > 6:
        return "encoded picture does not match"


def _check():
    def usable(names):
        return [n for n in names if not is_windows(n) or windows_ffmpeg()]
    with tempfile.TemporaryDirectory(prefix="kirinuki-hw-") as d, ThreadPoolExecutor(3) as pool:
        files = dict(_samples(d))
        refs = {k: _frames("cpu", f, k.split("/")[0], "yuv420p") for k, f in files.items()}
        dec = {(k, n): pool.submit(_try, _try_decode, n, f, k, refs[k]) for k, f in files.items() for n in usable(DECODERS)}
        enc = {(k, n): pool.submit(_try, _try_encode, n, files["h264/8"], k, refs["h264/8"], Path(d, f"{n}-{i}.mkv"))
               for i, k in enumerate(("h264/8", "hevc/8", "hevc/10")) for n in usable(ENCODERS)}
        out = dict(errors={})
        for what, jobs in (("decode", dec), ("encode", enc)):
            out[what] = {k: [] for k, _ in jobs}
            for (k, n), job in jobs.items():
                if why := job.result():
                    out["errors"][f"{what} {k} {n}"] = why
                else:
                    out[what][k].append(n)
    return out


@functools.cache
def gpus():
    """Graphics cards with driver versions, as text."""
    if WSL or system.WINDOWS:
        return _powershell("Get-CimInstance Win32_VideoController | ForEach-Object { $_.Name + ', driver ' + $_.DriverVersion }")
    if system.MAC:
        r = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True)
        return [f"{r.stdout.strip()}, macOS {platform.mac_ver()[0]}"]
    out = []
    for dev in sorted(Path("/sys/class/drm").glob("card[0-9]/device")):
        try:
            out.append(f"{dev.joinpath('vendor').read_text().strip()}:{dev.joinpath('device').read_text().strip()}, "
                       f"kernel {platform.release()}")
        except OSError:
            pass
    return out


def _fingerprint():
    v = [subprocess.run([x, "-version"], capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout.split("\n")[0].strip()
         for x in ("ffmpeg", windows_ffmpeg()) if x]
    return [5, gpus(), sys.prefix, v, _vaapi_node(), os.access(_vaapi_node(), os.W_OK)]


_state, _read = None, 0


def _file():
    return config.DATA / "hardware.json"


def _save():
    global _read
    config.DATA.mkdir(parents=True, exist_ok=True)
    tmp = _file().with_suffix(".tmp")
    tmp.write_text(json.dumps(_state, indent=1))
    os.replace(tmp, _file())
    _read = _file().stat().st_mtime


def state(refresh=False):
    """Verdicts for this machine, tested on first use."""
    global _state, _read
    with _lock:
        at = _file().stat().st_mtime if _file().exists() else 0
        if _state is None or at != _read:  # the app and the worker share this file
            try:
                _state = json.loads(_file().read_text())
            except (OSError, ValueError):
                _state = {}
            _read = at
            _state.setdefault("prefer", "auto")
            refresh = refresh or _state.get("machine") != _fingerprint()
        if refresh:
            gpus.cache_clear()
            _state = dict(prefer=_state["prefer"], machine=_fingerprint(), **_check(), ai=_ask_ai())
            _save()
        return _state


def prefer(name):
    if name != "auto" and name not in LABELS:
        raise ValueError("Unknown video engine")
    with _lock:
        state()["prefer"] = name
        _save()


def _order(works):
    p = os.environ.get("KIRINUKI_VIDEO") or state()["prefer"]
    if p == "cpu":
        return ["cpu"]
    return [*([p] if p in works else []), *(n for n in works if n != p), "cpu"]


def decoders(codec, pix_fmt):
    """Paths to try in order. Formats the check does not cover (4:4:4, old codecs) use the processor."""
    if "420" not in pix_fmt or "12" in pix_fmt:
        return ["cpu"]
    return _order(state()["decode"].get(f"{codec}/{10 if '10' in pix_fmt else 8}", []))


def encoders(codec, ten_bit=False):
    return _order(state()["encode"].get(f"{codec}/{10 if ten_bit else 8}", []))


_ASK = """
import importlib.util, json, sys, time
def torch_card():
    if importlib.util.find_spec("torch"):
        import torch
        if torch.cuda.is_available():
            return torch.cuda.get_device_name(0), "rocm" if torch.version.hip else "cuda"
        if torch.backends.mps.is_available():
            return "Apple graphics", "mps"
def onnx_card():
    import numpy as np, onnxruntime as ort
    from kirinuki import hw, weights
    have = [p for p in hw.ONNX if p in ort.get_available_providers()]
    file = weights.find("large.onnx")
    if not have or not file:
        return
    # Any Windows computer offers DirectML, even without a card worth using. It has to beat the processor with a small network.
    from kirinuki import models
    x, size = np.zeros((16, 3, hw.SIZE, hw.SIZE), np.uint8), (168, 308)
    run = models.large_onnx
    run(x, size)
    t = time.time()
    run(x, size)
    if 16 / (time.time() - t) > 40:
        return "Graphics card through " + have[0].replace("ExecutionProvider", "").replace("Dml", "DirectML"), "onnx"
print(json.dumps(torch_card() or onnx_card() or ["Processor", "cpu"]))
"""


def _ask_ai():
    """Asked in a short-lived process: on AMD under WSL, a process that has looked at the card stays busy until it ends."""
    if os.environ.get("KIRINUKI_ENGINE") == "small":
        return ["Processor", "cpu"]
    try:
        r = subprocess.run([sys.executable, "-c", _ASK], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=180, cwd=config.ROOT)
        return json.loads(r.stdout.strip().split("\n")[-1]) if r.returncode == 0 else ["Processor", "cpu"]
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return ["Processor", "cpu"]


def ai():
    """(device name, kind) used for indexing and speech."""
    return tuple(state()["ai"])


def report():
    from . import models
    s, (device, kind) = state(), ai()
    return dict(gpus=s["machine"][1], ai=device, ai_kind=kind, prefer=os.environ.get("KIRINUKI_VIDEO") or s["prefer"],
                labels=LABELS, engine=models.engine(), fixed=bool(os.environ.get("KIRINUKI_ENGINE")), decode={k: _order(v) for k, v in s["decode"].items()},
                encode={k: _order(v) for k, v in s["encode"].items()}, errors=s["errors"])
