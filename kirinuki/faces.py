"""Finding faces in pictures, real and drawn, and telling people apart. Runs on the processor, in a few thousandths of a second for
photographed faces and about a tenth for drawn ones, which need a much larger network.

real    OpenCV's YuNet and SFace
drawn   deepghs' anime face detector and CCIP, which knows a character by hair and clothes as well as by the face"""
import functools
import threading

import numpy as np

from . import models, weights

WIDE = 640  # pictures are given this wide or high, whichever is more
SAME = {"real": .40, "drawn": .75}  # faces at least this alike, on average, are one person; see docs/BENCHMARKS.md
JOIN = {"real": .40, "drawn": .80}  # people from different videos have to be more alike: the same style of drawing makes strangers look related
# For sorting everybody again, see gather(): how alike the middles of two people are, how alike their faces are on average, and what is
# taken off when they were never seen in the same series. ALIKE joins by itself. MAYBE is only offered:
# about half of those are right for drawn faces and fewer for real ones, so somebody has to look.
ALIKE, MAYBE, APART = {"real": (.55, .28), "drawn": (.85, .66)}, {"real": (.50, .20), "drawn": (.80, .60)}, {"real": .3, "drawn": .2}
# Real faces that are blurred, dark or turned away look like each other, whoever they are, and the detector is less sure of them. They
# never make or join people. Each is given to somebody seen clearly if it is alike enough to the middle of theirs, or to nobody.
CLEAR, NEAR = .87, .50
LOOK = {"real": .36, "drawn": .72}  # and this is enough to be found when somebody asks for one face
SMALLEST = {"real": 18, "drawn": 32}  # pixels; tiny drawn faces all look the same
_lock = threading.Lock()
EYES = np.array([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366], [41.5493, 92.3655], [70.7299, 92.2041]], np.float32)  # and nose and mouth, where SFace wants them
MEAN, STD = np.array([.48145466, .4578275, .40821073], np.float32), np.array([.26862954, .26130258, .27577711], np.float32)


@functools.cache
def _net(part, file=0):
    weights.get(part)
    return models._core().compile_model(str(weights.find(weights.PARTS[part][file])), "CPU", {"PERFORMANCE_HINT": "LATENCY", "INFERENCE_NUM_THREADS": models._threads()})


def _one_each(boxes, score, most):
    """Of boxes that overlap by more than `most`, only the surest."""
    order, keep = np.argsort(-score), []
    size = np.prod(boxes[:, 2:] - boxes[:, :2], 1)
    while len(order):
        i, rest = order[0], order[1:]
        keep.append(i)
        both = np.prod(np.clip(np.minimum(boxes[i, 2:], boxes[rest, 2:]) - np.maximum(boxes[i, :2], boxes[rest, :2]), 0, None), 1)
        order = rest[both / (size[i] + size[rest] - both) < most]
    return keep


def _find_real(x):
    room = np.zeros((WIDE, WIDE, 3), np.uint8)
    room[:x.shape[0], :x.shape[1]] = x
    r = {n: v[0] for k, v in _net("faces")(room[None, :, :, ::-1].transpose(0, 3, 1, 2).astype(np.float32)).items() for n in k.names}
    boxes, score, points = [], [], []
    for step in (8, 16, 32):
        n = WIDE // step
        at = np.stack(np.divmod(np.arange(n * n), n)[::-1], 1)
        s = np.sqrt(np.clip(r[f"cls_{step}"][:, 0], 0, 1) * np.clip(r[f"obj_{step}"][:, 0], 0, 1))
        ok = s > .7
        b = r[f"bbox_{step}"][ok]
        mid, half = (b[:, :2] + at[ok]) * step, np.exp(b[:, 2:]) * step / 2
        boxes.append(np.concatenate([mid - half, mid + half], 1))
        score.append(s[ok])
        points.append((r[f"kps_{step}"][ok].reshape(-1, 5, 2) + at[ok][:, None]) * step)
    boxes, score, points = map(np.concatenate, (boxes, score, points))
    return [(boxes[i], float(score[i]), points[i]) for i in _one_each(boxes, score, .3)]


def _find_drawn(x):
    room = np.zeros((-(-x.shape[0] // 32) * 32, -(-x.shape[1] // 32) * 32, 3), np.uint8)
    room[:x.shape[0], :x.shape[1]] = x
    r = _net("faces-drawn")(room.transpose(2, 0, 1)[None].astype(np.float32) / 255)[0][0]
    r = r[:, r[4] > .4].T
    boxes = np.concatenate([r[:, :2] - r[:, 2:4] / 2, r[:, :2] + r[:, 2:4] / 2], 1)
    return [(boxes[i], float(r[i, 4]), None) for i in _one_each(boxes, r[:, 4], .5)]


def _know_real(x, box, points):
    from PIL import Image
    a, p = EYES - EYES.mean(0), points - points.mean(0)
    u, d, v = np.linalg.svd(a.T @ p)  # the turn and size that bring the eyes, nose and mouth to their places
    side = np.array([1, np.sign(np.linalg.det(u @ v))])
    m = (d * side).sum() / (p ** 2).sum() * (u @ np.diag(side) @ v)
    back = np.linalg.inv(m)
    off = -back @ (EYES.mean(0) - m @ points.mean(0))
    im = Image.fromarray(x).transform((112, 112), Image.AFFINE, (*back[0], off[0], *back[1], off[1]), Image.BILINEAR)
    return _net("faces", 1)(np.asarray(im, np.float32).transpose(2, 0, 1)[None])[0][0]


def _know_drawn(x, box, points):
    from PIL import Image
    mid, half = (box[:2] + box[2:]) / 2, max(box[2:] - box[:2]) * .8
    im = Image.fromarray(x).crop(tuple(int(v) for v in (*(mid - half), *(mid + half)))).resize((384, 384), Image.BILINEAR)
    return _net("faces-drawn", 1)(((np.asarray(im, np.float32) / 255 - MEAN) / STD).transpose(2, 0, 1)[None])[0][0]


def find(x, kind):
    """RGB picture, up to 640 wide and high -> [(box as shares of the picture, how sure, unit vector)]"""
    x = np.ascontiguousarray(x)
    out = []
    with _lock:
        for box, sure, points in (_find_real if kind == "real" else _find_drawn)(x):
            if min(box[2:] - box[:2]) >= SMALLEST[kind]:
                v = (_know_real if kind == "real" else _know_drawn)(x, box, points)
                out.append((np.clip(box / np.array([x.shape[1], x.shape[0]] * 2), 0, 1), sure, v / np.linalg.norm(v)))
    return out


LONG = {"real": 128, "drawn": 768}  # values in a vector


def pack(v):
    """A unit vector in one byte per value"""
    return np.round(v / np.abs(v).max() * 127).astype(np.int8).tobytes()


def unpack(blobs):
    x = np.stack([np.frombuffer(b, np.int8) for b in blobs]).astype(np.float32)
    return x / np.linalg.norm(x, axis=1, keepdims=True)


def group(mean, count, same):
    """Join the most alike until the average likeness between any two groups is below `same`. `mean` are averages of unit vectors, so the
    product of two is the average likeness of their members. Returns lists of row numbers."""
    m, n, members = np.array(mean, np.float32), np.array(count, np.float32), [[i] for i in range(len(mean))]
    if not len(m):
        return []
    s = m @ m.T
    np.fill_diagonal(s, -9)
    best = s.argmax(1)
    value = s[np.arange(len(m)), best]
    while value[i := int(value.argmax())] >= same:
        j = int(best[i])
        m[i] = (m[i] * n[i] + m[j] * n[j]) / (n[i] + n[j])
        n[i] += n[j]
        members[i] += members[j]
        members[j] = []
        s[j], s[:, j], value[j] = -9, -9, -9
        row = m @ m[i]
        row[[i, *(k for k in range(len(m)) if not members[k])]] = -9
        s[i], s[:, i] = row, row
        for k in np.flatnonzero((best == j) | (best == i)):
            best[k], value[k] = s[k].argmax(), s[k].max()
        better = row > value
        best[better], value[better] = i, row[better]
        best[i], value[i] = row.argmax(), row.max()
    return [g for g in members if g]


def likeness(mean, series, kind, floor):
    """How alike the middles of everybody in `mean` are to those in the rows asked for, as a function of row numbers. Two people whose
    faces are too different on average, or who are only alike in being blurred, come out at -9."""
    size = np.linalg.norm(mean, axis=1)
    own = (series ** 2).sum(1)

    def row(i):
        near = mean @ mean[i].T
        far = 1 - np.minimum(1, series @ series[i].T / np.maximum(1e-9, np.minimum.outer(own, own[i])))
        return np.where(near < floor, -9, near / np.maximum(1e-9, np.multiply.outer(size, size[i])) - far * APART[kind])
    return row


def gather(mean, count, series, never, kind, stricter=0):
    """Like group(), for people from many videos. It compares their middles, so that somebody seen from many sides is not split up.
    `series`: how each one's faces are spread over the series, `never`: how often two were in the same picture."""
    m, n, share, no = np.array(mean, np.float32), np.array(count, np.float32), np.array(series, np.float32), np.array(never, np.float32)
    members, (same, floor) = [[i] for i in range(len(m))], ALIKE[kind]
    same += stricter
    if not len(m):
        return []
    gone = np.zeros(len(m), bool)

    def row(i):
        r = likeness(m, share, kind, floor)(i)
        r[(no[i] > .02 * np.minimum(n, n[i])) | gone] = -9  # a few pictures with a mirror or a photograph do not count
        r[i] = -9
        return r
    s = likeness(m, share, kind, floor)(np.arange(len(m))).astype(np.float32)
    s[no > .02 * np.minimum.outer(n, n)] = -9
    np.fill_diagonal(s, -9)
    best = s.argmax(1)
    value = s[np.arange(len(m)), best]
    while value[i := int(value.argmax())] >= same:
        j = int(best[i])
        a = n[i] / (n[i] + n[j])
        m[i], share[i] = m[i] * a + m[j] * (1 - a), share[i] * a + share[j] * (1 - a)
        n[i] += n[j]
        no[i] += no[j]
        no[:, i] = no[i]
        members[i] += members[j]
        members[j], gone[j] = [], True
        s[j], s[:, j], value[j] = -9, -9, -9
        r = row(i)
        s[i], s[:, i] = r, r
        for k in np.flatnonzero(((best == j) | (best == i)) & ~gone):
            best[k], value[k] = s[k].argmax(), s[k].max()
        better = (r > value) & ~gone
        best[better], value[better] = i, r[better]
        best[i], value[i] = r.argmax(), r.max()
    return [g for g in members if g]
