"""Streaming shot detection and per-shot frame sampling."""
import numpy as np

W = 10  # frames of context either side of a candidate cut


class ShotSampler:
    """Feed (t, signature, frame) in order; emits (start, end, [(t, frame), ...]) per shot.

    A cut is a frame difference that is a local peak and stands well clear of its
    neighbourhood, so fast motion does not read as a string of cuts. Shots longer than
    `max_len` are split, which also bounds how many frames are ever held in memory.
    """

    def __init__(self, every=1.0, sensitivity=0.8, max_len=15.0, min_len=0.3):
        self.every, self.max_len, self.min_len = every, max_len, min_len
        self.ratio = 4.5 - 3.0 * sensitivity
        self.floor = 14.0 - 10.0 * sensitivity
        self.buf, self.prev = [], None
        self.start = None

    def _emit(self, n):
        items, self.buf = self.buf[:n], self.buf[n:]
        end = self.buf[0][0] if self.buf else items[-1][0] + 0.04
        start = self.start
        self.start = end
        ts = np.array([i[0] for i in items])
        k = max(1, int(np.ceil((end - start) / self.every)))
        want = start + (end - start) * (np.arange(k) + 0.5) / k
        pick = sorted({int(np.abs(ts - w).argmin()) for w in want})
        return start, end, [(items[i][0], items[i][2]) for i in pick]

    def _is_cut(self, i):
        d = np.array([b[1] for b in self.buf[max(1, i - W):i + W + 1]])
        c = self.buf[i][1]
        if c < self.floor or c < d.max():
            return False
        rest = (d.sum() - c) / max(1, len(d) - 1)
        return c > self.ratio * rest + 2

    def push(self, t, sig, frame):
        diff = 0.0 if self.prev is None else float(np.abs(sig - self.prev).mean())
        self.prev = sig
        if self.start is None:
            self.start = t
        self.buf.append((t, diff, frame))
        i = len(self.buf) - 1 - W
        if i > 0 and self.buf[i][0] - self.start >= self.min_len and self._is_cut(i):
            yield self._emit(i)
        elif self.buf[-1][0] - self.start > self.max_len + 2:
            yield self._emit(int(np.searchsorted([b[0] for b in self.buf], self.start + self.max_len)))

    def finish(self):
        i = 1
        while i < len(self.buf):
            if self.buf[i][0] - self.start >= self.min_len and self._is_cut(i):
                yield self._emit(i)
                i = 1
            else:
                i += 1
        if self.buf:
            yield self._emit(len(self.buf))
