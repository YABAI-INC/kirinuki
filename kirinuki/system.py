"""What differs between Windows, macOS and Linux, in one place. Imported before anything else in the package."""
import os
import subprocess
import sys
from pathlib import Path

ALONE = 0x01000000  # for Popen on Windows: this one outlives us
WINDOWS, MAC = sys.platform == "win32", sys.platform == "darwin"
ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / "bin"  # packages bring ffmpeg along here
if BIN.is_dir():
    os.environ["PATH"] = f"{BIN}{os.pathsep}{os.environ.get('PATH', '')}"
for name in ("stdout", "stderr"):  # a Windows program without a console has neither
    if getattr(sys, name) is None:
        setattr(sys, name, open(os.devnull, "w"))
for stream in (sys.stdout, sys.stderr):  # Windows consoles default to an old character set
    if WINDOWS and stream is not None and hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8", errors="replace")


def _prctl(sig):
    import ctypes
    ctypes.CDLL(None, use_errno=True).prctl(1, sig)  # PR_SET_PDEATHSIG


def die_with_parent():
    """Runs in a new process before it starts: if the thread that made it ends, the kernel stops it too."""
    import signal
    _prctl(signal.SIGTERM)


def killed_with_parent():
    import signal
    _prctl(signal.SIGKILL)


def tied(gently=True):
    """Extra arguments for Popen, so that a program does not outlive the app. Windows does this for every program we start, below.
    macOS has no such thing: there a program that writes to us ends when it notices that nobody listens."""
    return dict(preexec_fn=die_with_parent if gently else killed_with_parent) if sys.platform == "linux" else {}


if WINDOWS:
    import ctypes
    from ctypes import wintypes

    _k = ctypes.WinDLL("kernel32", use_last_error=True)
    _k.CreateJobObjectW.restype = _k.OpenProcess.restype = wintypes.HANDLE
    _k.AssignProcessToJobObject.argtypes = wintypes.HANDLE, wintypes.HANDLE

    class _Basic(ctypes.Structure):
        _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("flags", wintypes.DWORD), ("c", ctypes.c_size_t), ("d", ctypes.c_size_t),
                    ("e", wintypes.DWORD), ("f", ctypes.c_size_t), ("g", wintypes.DWORD), ("h", wintypes.DWORD)]

    class _Extended(ctypes.Structure):
        _fields_ = [("basic", _Basic), ("io", ctypes.c_uint64 * 6), ("mem", ctypes.c_size_t * 4)]

    _job = wintypes.HANDLE(_k.CreateJobObjectW(None, None))
    _limit = _Extended()
    _limit.basic.flags = 0x2000  # everything in the job ends when the last handle to it closes, which is when we end
    _k.SetInformationJobObject(_job, 9, ctypes.byref(_limit), ctypes.sizeof(_limit))

    class _Popen(subprocess.Popen):
        """No console window flashes up for each ffmpeg, and none outlives the app."""

        def __init__(self, *a, **kw):
            kw["creationflags"] = kw.get("creationflags", 0) | subprocess.CREATE_NO_WINDOW
            super().__init__(*a, **kw)
            if kw["creationflags"] & ALONE:
                return
            _k.AssignProcessToJobObject(_job, wintypes.HANDLE(int(self._handle)))

    subprocess.Popen = _Popen


def free_memory():
    """Bytes that programs can still have, or None where that is not known"""
    if WINDOWS:
        class Status(ctypes.Structure):
            _fields_ = [("size", wintypes.DWORD), ("load", wintypes.DWORD), *((k, ctypes.c_uint64) for k in ("total", "free", "a", "b", "c", "d", "e"))]
        s = Status(size=ctypes.sizeof(Status))
        return s.free if _k.GlobalMemoryStatusEx(ctypes.byref(s)) else None
    try:
        return next(int(x.split()[1]) * 1024 for x in open("/proc/meminfo") if x.startswith("MemAvailable"))
    except (OSError, StopIteration):
        return None


def data_folder():
    """Where the installed app keeps its things. Run from its source or as a portable copy, it keeps them beside itself."""
    if not (ROOT / "installed").exists() or (ROOT / "portable").exists():
        return ROOT / "data"
    if WINDOWS:
        return Path(os.environ["LOCALAPPDATA"]) / "Kirinuki"
    if MAC:
        return Path.home() / "Library" / "Application Support" / "Kirinuki"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "kirinuki"
