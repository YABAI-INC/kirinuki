"""The files of the networks: which there are, where they are kept, and fetching them the first time one is needed."""
import hashlib
import json
import logging
import os
import threading
import urllib.request
from pathlib import Path

from . import config

log = logging.getLogger("kirinuki")
FOLDER = Path(os.environ.get("KIRINUKI_MODELS") or config.DATA / "models" / "v1")
SHIPPED = config.ROOT / "models"  # packages that work without the internet bring the files along
URL = os.environ.get("KIRINUKI_MODELS_URL", "https://github.com/YABAI-INC/kirinuki/releases/download/models-1").rstrip("/")
# What each part needs. An OpenVINO network is a pair of files, and the .xml is the one to open.
PARTS = {"words": ["words.xml", "words.bin", "tokenizer.json"], "small-words": ["small-words.xml", "small-words.bin", "small-tokenizer.json"], "small": ["small.xml", "small.bin"],
         "large": ["large.safetensors"], "large-onnx": ["large.onnx"],
         "text": ["text-find.onnx", "text-read.onnx", "text-letters.txt"],
         "faces": ["face-real.onnx", "who-real.onnx"], "faces-drawn": ["face-drawn.onnx", "who-drawn.onnx"]}
_lock, state = threading.Lock(), {}  # file name -> (bytes so far, bytes in all) while fetching


def _known():
    return json.loads((Path(__file__).parent / "weights.json").read_text())


def find(name):
    return next((d / name for d in (FOLDER, SHIPPED) if (d / name).is_file()), None)


def get(part):
    """Path of a part's main file. Fetches what is missing."""
    with _lock:
        for name in PARTS[part]:
            if not find(name):
                fetch(name)
    return find(PARTS[part][0])


def missing(parts):
    return [n for p in parts for n in PARTS[p] if not find(n)]


def fetch(name):
    """Continue where an earlier attempt stopped, and keep the file only if it is exactly the one expected."""
    want = _known()[name]
    FOLDER.mkdir(parents=True, exist_ok=True)
    part = FOLDER / f"{name}.part"
    log.info("Fetching %s, %.0f MB", name, want["size"] / 1e6)
    try:
        for attempt in range(5):
            have = part.stat().st_size if part.exists() else 0
            if have >= want["size"]:
                break
            try:
                ask = urllib.request.Request(want.get("url") or f"{URL}/{name}", headers={"Range": f"bytes={have}-", "User-Agent": "kirinuki"})
                with urllib.request.urlopen(ask, timeout=30) as r, open(part, "ab" if r.status == 206 else "wb") as f:
                    have = f.tell()
                    while b := r.read(1 << 20):
                        have += len(b)
                        f.write(b)
                        state[name] = have, want["size"]
            except OSError as e:
                if attempt == 4:
                    raise RuntimeError(f"A required model file could not be downloaded ({e}). Check the internet connection and try again.")
        with open(part, "rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != want["sha256"]:
                part.unlink()
                raise RuntimeError(f"{name} arrived damaged. Try again.")
        part.replace(FOLDER / name)
    finally:
        state.pop(name, None)
