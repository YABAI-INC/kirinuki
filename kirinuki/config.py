import os
from pathlib import Path

from . import photos
from .system import ROOT, data_folder

DATA = Path(os.environ.get("KIRINUKI_DATA") or data_folder())
VIDEO_EXT = {".mkv", ".mp4", ".m4v", ".mov", ".webm", ".avi", ".ts", ".m2ts", ".mts", ".wmv", ".flv", ".mpg", ".mpeg", ".ogv", ".3gp", ".mxf"}
MEDIA_EXT = VIDEO_EXT | photos.EXT
THUMB_CACHE_MB = int(os.environ.get("KIRINUKI_CACHE_MB", "300"))
VERSION = "3.0.0"
PORT = int(os.environ.get("KIRINUKI_PORT", "8765"))
URL = os.environ.get("KIRINUKI_URL", "").rstrip("/")  # where people reach the app, such as https://clips.example.com
SMTP = os.environ.get("KIRINUKI_SMTP", "")  # smtp://user:password@host:587?from=clips@example.com
TERMS = "2026-12-27"  # the day the terms last changed. A new date asks everybody to agree again.
