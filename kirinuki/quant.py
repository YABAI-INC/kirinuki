"""4-bit vectors. A fixed random rotation spreads energy evenly over dimensions, so a
uniform quantiser works on any content with nothing fitted to the data."""
import functools
import os
from concurrent.futures import ThreadPoolExecutor

import numpy as np

CLIP = 4.5


@functools.lru_cache(2)
def rotation(dim):
    q, r = np.linalg.qr(np.random.default_rng(20251218).standard_normal((dim, dim)))
    return (q * np.sign(np.diag(r))).astype(np.float32)


def pack(x):
    """float unit vectors (n, d) -> uint8 (n, d/2)"""
    y = np.asarray(x, np.float32) @ rotation(x.shape[1])
    s = np.abs(y).std(1, keepdims=True) * CLIP / 7.5
    q = (np.clip(np.floor(y / s), -8, 7) + 8).astype(np.uint8)
    return q[:, ::2] | q[:, 1::2] << 4


def unpack(codes):
    """uint8 codes -> unit float32 vectors, still in rotated space (numpy)"""
    c = np.empty((len(codes), codes.shape[1] * 2), np.float32)
    c[:, ::2], c[:, 1::2] = codes & 15, codes >> 4
    c -= 7.5
    return c / np.linalg.norm(c, axis=1, keepdims=True)


def expand(codes, chunk=65536):
    """Packed codes -> (int8 matrix, lengths), the form scores() wants. Twice the size and much faster to search."""
    x, size = np.empty((len(codes), codes.shape[1] * 2), np.int8), np.empty(len(codes), np.float32)
    for i in range(0, len(codes), chunk):
        c = codes[i:i + chunk]
        x[i:i + chunk, ::2], x[i:i + chunk, 1::2] = (c & 15).astype(np.int8) - 8, (c >> 4).astype(np.int8) - 8
        y = x[i:i + chunk].astype(np.float32) + 0.5
        size[i:i + chunk] = np.sqrt(np.einsum("ij,ij->i", y, y))
    return x, size


_pool = ThreadPoolExecutor(min(8, os.cpu_count() or 1), "search")


def scores(query, expanded, chunk=2048):
    """Cosine of one rotated unit query with every row of an expanded index."""
    x, size = expanded
    if not len(x):
        return np.zeros(0, np.float32)
    q = np.asarray(query, np.float32)
    parts = _pool.map(lambda i: x[i:i + chunk].astype(np.float32) @ q, range(0, len(x), chunk)) if len(x) > chunk else [x.astype(np.float32) @ q]
    return (np.concatenate(list(parts)) + 0.5 * q.sum()) / size
