import os
import subprocess
import tempfile

os.environ["KIRINUKI_DATA"] = tempfile.mkdtemp(prefix="kirinuki-test-")
os.environ["KIRINUKI_CLIPS"] = os.path.join(os.environ["KIRINUKI_DATA"], "clips-for-editing")
os.environ["KIRINUKI_WARM"] = "0"
os.environ["KIRINUKI_HOSTS"] = "testserver"
os.environ["KIRINUKI_IDLE"] = "5"
os.environ.setdefault("KIRINUKI_MODELS", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "models", "v1"))
os.environ.setdefault("KIRINUKI_ENGINE", "small")
for k in ("KIRINUKI_URL", "KIRINUKI_SMTP"):
    os.environ.pop(k, None)
import shutil  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

# Verdicts about this machine's video hardware are reused. The app ignores them by itself if the machine has changed.
_known = Path(__file__).parent.parent / "data" / "hardware.json"
if _known.exists():
    shutil.copy(_known, os.environ["KIRINUKI_DATA"])


@pytest.fixture(scope="session")
def sample(tmp_path_factory):
    """Three 4 s scenes (red, blue, test pattern) with tone and an English subtitle in each."""
    d = tmp_path_factory.mktemp("media")
    srt = d / "s.srt"
    srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nThe dragons are flying\n\n"
                   "2\n00:00:05,000 --> 00:00:06,000\n<i>Open the</i> window please\n\n"
                   "3\n00:00:09,000 --> 00:00:10,000\nTime travel is impossible\n")
    out = d / "sample.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=red:s=640x360:r=24:d=4", "-f", "lavfi", "-i",
                    "color=blue:s=640x360:r=24:d=4", "-f", "lavfi", "-i", "testsrc=s=640x360:r=24:d=4", "-f", "lavfi", "-i",
                    "sine=d=12", "-i", str(srt), "-filter_complex", "[0][1][2]concat=n=3[v]", "-map", "[v]", "-map", "3:a",
                    "-map", "4:s", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-c:s", "srt",
                    "-metadata:s:s:0", "language=eng", str(out)], check=True)
    return out


def put_video(c, data, name, collection="", folder=0, opts=None, piece=1 << 20):
    """Upload the way the browser does. Returns the answer to the last request that was made."""
    r = c.post("/api/uploads", json=dict(name=name, size=len(data), collection=collection, folder=folder, opts=opts or {}))
    if r.status_code != 200:
        return r
    uid, at = r.json()["id"], r.json()["at"]
    while at < len(data):
        r = c.patch(f"/api/uploads/{uid}?at={at}", content=data[at:at + piece])
        if r.status_code != 200:
            return r
        at = r.json()["at"]
    return c.post(f"/api/uploads/{uid}/finish")
