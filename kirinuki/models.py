"""Words and pictures as vectors in one shared space, where a description lies close to the pictures it fits.

There are two engines, each with a picture half and a word half that belong together:

large   Mistral Multimodal Embed 1B, for a graphics card: through PyTorch where that is installed, otherwise through ONNX Runtime
small   Meta's Perception Encoder B/16, for the processor alone, a tenth of the work

An installation uses one of them, chosen for its hardware the first time and changed only on purpose, because the pictures then have
to be read again. Words are always read on the processor, so searching never waits for the graphics card (see jobs.py).
nets.py has the large network, weights.py fetches the files, docs/BENCHMARKS.md has the comparison."""
import functools
import importlib.util
import os
import threading

import numpy as np

from . import hw, settings, weights
from .quant import rotation

# The name is kept with every index, because vectors of different engines cannot be compared. Then the files for words and how they are put.
ENGINES = {"large": ("clipstral-1", "words", ["{}", "anime screenshot of {}", "a scene of {}"], 77),
           "small": ("pe-b16-192-1", "small-words", ["{}"], 32)}
told = None  # on a machine that works for a server: the engine that server uses
DRAWN = 0.0  # how much closer a drawn picture has to be to "drawing" than to "photograph"
TO_YUV = np.linalg.inv(np.array([[1.164384, 0, 1.792741], [1.164384, -0.213249, -0.532909], [1.164384, 2.112402, 0]])).T.astype(np.float32)
BYTES = 512  # of one stored picture: 1024 values of 4 bits, for both
BATCH = 16  # for ONNX Runtime
CLEAR = {"large": .05}  # and by how much a single shot has to differ from its video to count as the other kind
_lock, _seeing = threading.RLock(), threading.Lock()


@functools.cache
def _core():
    import openvino
    return openvino.Core()


def _threads():
    from .gops import CORES
    return CORES


def engine():
    """"large" or "small". Decided once: a graphics card that is missing for a day must not make a library be read again."""
    e = told or os.environ.get("KIRINUKI_ENGINE") or settings.get("engine")
    if e not in ENGINES:
        e = "small" if hw.ai()[1] == "cpu" else "large"
        settings.put("engine", e)
    return e


def space():
    return ENGINES[engine()][0]


def fits(name):
    """Whether vectors made in that space can be compared with those made here"""
    return isinstance(name, str) and name.removesuffix(" quick") == space()


# ---- words
@functools.lru_cache(1)
def _words(part):
    from tokenizers import Tokenizer
    net = _core().compile_model(str(weights.get(part)), "CPU", {"PERFORMANCE_HINT": "LATENCY", "INFERENCE_NUM_THREADS": min(8, _threads())})
    return net.create_infer_request(), Tokenizer.from_file(str(weights.find(weights.PARTS[part][2])))


def embed_text(text):
    """Unit query vector in rotated space."""
    return _embed_text(engine(), " ".join(text.lower().split()))


@functools.lru_cache(512)
def _embed_text(engine, text):
    v, (_, part, templates, most) = 0, ENGINES[engine]
    with _lock:
        ask, tok = _words(part)
        for t in templates:
            ids = tok.encode(t.format(text)).ids
            if len(ids) > most:
                ids = ids[:most - 1] + ids[-1:]  # the end mark is what the answer is read from
            v = v + ask.infer({0: np.array([ids], np.int64)})[0][0]
    return (v / np.linalg.norm(v)) @ rotation(len(v))


# ---- pictures
def reader():
    """(engine, how it runs): torch, onnx, or cpu"""
    kind = hw.ai()[1]
    if engine() == "small" or kind == "cpu":
        return engine(), "cpu"
    return "large", "onnx" if kind == "onnx" or not importlib.util.find_spec("torch") else "torch"


def shape(info):
    """The size at which Large sees a video: its own proportions, sides that are multiples of 28, always about as many pixels."""
    w, h = max(1, info.get("width") or 16), max(1, info.get("height") or 9)
    k = 224 / (w * h) ** 0.5
    return tuple(min(448, max(84, round(v * k / 28) * 28)) for v in (h, w))


@functools.lru_cache(1)
def _large_torch():
    import torch
    from safetensors.torch import load_file

    from . import nets
    dev = "cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu"
    half = torch.float32 if dev == "cpu" else torch.bfloat16 if dev == "cuda" and torch.cuda.is_bf16_supported() else torch.float16
    net = nets.Pictures(nets.large(load_file(weights.get("large")), half)).to(dev).eval()

    def run(x, size):
        with torch.inference_mode():
            return net(torch.from_numpy(x).to(dev, non_blocking=True), size).cpu().numpy()
    return run


@functools.lru_cache(2)
def _large_onnx(size):
    import onnxruntime as ort
    o = ort.SessionOptions()
    o.log_severity_level = 3
    for k, v in zip("nhw", (BATCH, *size)):  # several times faster than working the sizes out on every call
        o.add_free_dimension_override_by_name(k, v)
    net = ort.InferenceSession(str(weights.get("large-onnx")), o, providers=[p for p in hw.ONNX if p in ort.get_available_providers()] + ["CPUExecutionProvider"])
    return net, dict(down=_resize(hw.SIZE, size[0]), across=_resize(hw.SIZE, size[1]))


def large_onnx(x, size):
    net, how = _large_onnx(size)
    out = []
    for i in range(0, len(x), BATCH):
        part = x[i:i + BATCH]
        out.append(net.run(None, {"x": np.pad(part, ((0, BATCH - len(part)), (0, 0), (0, 0), (0, 0))), **how})[0][:len(part)])
    return np.concatenate(out)


@functools.lru_cache(1)
def _large_slow():
    """The large network on the processor, a few pictures per second. Good enough for the one somebody searches with."""
    net = _core().compile_model(str(weights.get("large-onnx")), "CPU", {"PERFORMANCE_HINT": "LATENCY", "INFERENCE_NUM_THREADS": min(8, _threads())})
    return lambda x, size: net((x, _resize(hw.SIZE, size[0]), _resize(hw.SIZE, size[1])))[0]


def _resize(n, m):
    """Bicubic resizing from n to m values as a matrix, the same as PyTorch's with antialiasing."""
    k = max(1, n / m)
    x = np.abs((np.arange(m)[:, None] + .5) * n / m - .5 - np.arange(n)) / k
    w = np.where(x < 1, (1.5 * x - 2.5) * x * x + 1, np.where(x < 2, ((-.5 * x + 2.5) * x - 4) * x + 2, 0))
    return (w / w.sum(1, keepdims=True)).astype(np.float32)


@functools.lru_cache(1)
def _small():
    import openvino
    net = _core().compile_model(str(weights.get("small")), "CPU", {"PERFORMANCE_HINT": "THROUGHPUT", "INFERENCE_NUM_THREADS": _threads()})
    todo = openvino.AsyncInferQueue(net)

    def run(x, size):
        out = [None] * len(x)
        todo.set_callback(lambda r, i: out.__setitem__(i, r.get_output_tensor(0).data[0].copy()))
        for i in range(len(x)):
            todo.start_async({0: x[i:i + 1]}, i)
        todo.wait_all()
        return np.stack(out)
    return run


def planes(rgb):
    """A picture as ffmpeg hands them over: squeezed to a square, three full planes of Y, U and V"""
    from PIL import Image
    x = np.asarray(Image.fromarray(rgb).resize((hw.SIZE, hw.SIZE), Image.BICUBIC), np.float32)
    return np.clip(np.round(x @ TO_YUV + np.float32([16, 128, 128])), 0, 255).astype(np.uint8).transpose(2, 0, 1)


def embed_picture(rgb):
    """A picture somebody searches with, in rotated space. Always on the processor, so that the app itself never holds the graphics card."""
    h, w = rgb.shape[:2]
    x = planes(rgb)[None]
    with _lock:
        v = _small()(x, None)[0] if engine() == "small" else _large_slow()(x, shape(dict(width=w, height=h)))[0]
    return (v / np.linalg.norm(v)).astype(np.float32) @ rotation(len(v))


def embed_images(yuv, size, info=None):
    """Planar YUV pictures of size x size, squeezed from the proportions in `info`, to unit vectors."""
    x = np.stack(yuv).reshape(-1, 3, size, size)
    net, how = reader()
    with _seeing:  # two lanes of a worker can come here at once
        v = _see(net, how, x, shape(info or {})).astype(np.float32)
    return v / np.linalg.norm(v, axis=1, keepdims=True)


def _see(net, how, x, size):
    run = _small() if net == "small" else _large_torch() if how == "torch" else large_onnx if how == "onnx" else _large_slow()
    return run(x, size)
