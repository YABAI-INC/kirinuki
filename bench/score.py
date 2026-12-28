"""How good the search is, measured through the app itself, on shots that somebody has labelled by eye.

    python bench/score.py aot1=VIDEO ...    VIDEO is a number from `kirinuki list`, already indexed there

Reads the library in KIRINUKI_DATA. labels.json holds the labels and says how they were made; --labels takes your own, in the same form.
Average precision per search, over the labelled shots: 1.0 means that every right shot came before every wrong one."""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent.parent))
from kirinuki import models, quant  # noqa: E402
from kirinuki.db import one  # noqa: E402

p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
p.add_argument("videos", nargs="+", help="NAME=NUMBER, for example aot1=74")
p.add_argument("--labels", type=Path, default=Path(__file__).with_name("labels.json"))
p.add_argument("--each", action="store_true", help="also list every search")
a = p.parse_args()
labels, number = json.loads(a.labels.read_text()), {k: int(v) for k, v in (x.split("=") for x in a.videos)}


def load(name):
    r = one("SELECT * FROM visual WHERE video_id=?", number[name])
    if not r or not models.fits(r["model"]):
        raise SystemExit(f"{name} is not indexed with the engine in use")
    t, shots = np.frombuffer(r["times"], np.float32), np.array(labels["videos"][name]["shots"])
    return np.clip(np.searchsorted(shots[:, 0], t + .005, side="right") - 1, 0, len(shots) - 1), quant.unpack(np.frombuffer(r["codes"], np.uint8).reshape(len(t), -1)), len(shots)


every = {}
for group in labels["groups"]:
    names = [n for n in group["videos"] if n in number]
    if not names:
        continue
    got, start, at = [], {}, 0
    for n in names:
        start[n] = at
        shot, vectors, count = load(n)
        got.append((shot + at, vectors))
        at += count
    shot, vectors = np.concatenate([g[0] for g in got]), np.concatenate([g[1] for g in got])
    result = []
    for n in names:
        for words, right in labels["videos"][n]["searches"].items():
            best = np.full(at, -9, np.float32)
            np.maximum.at(best, shot, vectors @ models.embed_text(words))
            yes, maybe = ({start[n] + i for i in right[k]} for k in ("yes", "maybe"))
            hit = np.array([i in yes for i in np.argsort(-best, kind="stable") if i not in maybe])
            result.append(((np.cumsum(hit) / np.arange(1, len(hit) + 1))[hit].mean(), hit[0], words))
            if a.each:
                print(f"{result[-1][0]:.3f}  {words}")
    every[group["about"]] = result
    print(f"{' + '.join(names)} ({group['about']}): mAP {np.mean([r[0] for r in result]):.3f}, first result right {np.mean([r[1] for r in result]):.0%}, {len(result)} searches")
both = [r for x in every.values() for r in x]
print(f"All: mAP {np.mean([r[0] for r in both]):.3f}, first result right {np.mean([r[1] for r in both]):.0%}, engine {models.engine()}")
