"""Video file in, compact visual index out."""
import queue
import threading

import numpy as np

from . import gops, media, models, photos, quant
from .shots import ShotSampler

S = media.SIZE


def _signature(buf):
    """16x16 block means of luma and chroma, chroma weighted up: what cut detection compares."""
    b = buf.reshape(3, S // 16, 16, S // 16, 16)[:, :, ::2, :, ::2].mean((2, 4))
    b[1:] *= 1.5
    return b.astype(np.float32).ravel() * 1.5


def index_video(path, info, every=1.0, sensitivity=0.8, fast=True, dedupe=0.97, batch=48,
                progress=lambda f: None, cancelled=lambda: False, subs=None):
    """Returns dict(shots f32[n,2], times f32[m], shot_id u32[m], codes u8[m,576])."""
    if photos.is_photo(path):
        x = np.asarray(photos.upright(path, 1024))
        v = models.embed_images([models.planes(x)], S, dict(width=x.shape[1], height=x.shape[0]))
        return dict(shots=np.float32([[0, photos.SECONDS]]), times=np.float32([photos.SECONDS / 2]), shot_id=np.uint32([0]), codes=quant.pack(v))
    shots, times, owner, vecs = [], [], [], []
    q, fail = queue.Queue(6), []
    stop = threading.Event()

    def put(x):
        while not stop.is_set():
            try:
                return q.put(x, timeout=0.5)
            except queue.Full:
                pass

    def reader():
        sampler, pend = ShotSampler(every, sensitivity), []

        def take(shot):
            nonlocal pend
            a, b, frames = shot
            shots.append((a, b))
            pend += [(len(shots) - 1, t, f) for t, f in frames]
            if len(pend) >= batch:
                put(pend)
                pend = []

        try:
            for t, buf in media.decode(path, info, fast, subs):
                if stop.is_set():
                    return
                for s in sampler.push(t, _signature(buf), buf):
                    take(s)
            for s in sampler.finish():
                take(s)
            if pend:
                put(pend)
        except Exception as e:
            fail.append(e)
        finally:
            put(None)

    th = threading.Thread(target=reader, daemon=True)
    th.start()
    last = (-1, None)
    try:
        while (items := q.get()) is not None:
            if cancelled():
                raise InterruptedError
            for (sid, t, _), v in zip(items, models.embed_images([i[2] for i in items], S, info)):
                if dedupe and last[0] == sid and float(v @ last[1]) > dedupe:
                    continue  # held frame: adds storage, not information
                owner.append(sid)
                times.append(t)
                vecs.append(v)
                last = (sid, v)
            progress(min(1.0, times[-1] / max(1, info["duration"])))
    finally:
        stop.set()
        th.join(10)
    if fail:
        raise fail[0]
    return dict(shots=np.array(shots, np.float32), times=np.array(times, np.float32),
                shot_id=np.array(owner, np.uint32), codes=quant.pack(np.array(vecs, np.float32)))


def glance(path, info, sensitivity=0.8, batch=48, progress=lambda f: None, cancelled=lambda: False, subs=None):
    """A first index in a small part of the time, from keyframes and probable cuts alone. Finds most shots, not all."""
    floor = 14.0 - 10.0 * sensitivity
    starts, times, owner, vecs, wait, before = [], [], [], [], [], None

    def embed():
        if wait:
            vecs.extend(models.embed_images(wait, S, info))
            wait.clear()
    for t, buf in gops.likely(path, subs):
        if cancelled():
            raise InterruptedError
        sig = _signature(buf)
        if before is None or np.abs(sig - before).mean() > floor:
            starts.append(t)
        before = sig
        owner.append(len(starts) - 1)
        times.append(t)
        wait.append(buf)
        if len(wait) >= batch:
            embed()
            progress(min(1.0, t / max(1, info["duration"])))
    embed()
    ends = [*starts[1:], max(info["duration"], times[-1] + 0.04)]
    return dict(shots=np.array([*zip(starts, ends)], np.float32).reshape(-1, 2), times=np.array(times, np.float32),
                shot_id=np.array(owner, np.uint32), codes=quant.pack(np.array(vecs, np.float32)))
