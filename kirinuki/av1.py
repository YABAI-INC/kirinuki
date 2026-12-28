"""Find AV1 packets that no later frame reads, without decoding anything.

Encoders such as SVT-AV1 store nearly every frame in a reference slot, so the usual
"non-reference" flag is useless. Each inter frame header does list the slots it reads,
which lets us prove that a stored frame is never used and can be left undecoded.
"""
import struct


class _Bits:
    def __init__(self, data):
        self.data, self.pos = data, 0

    def read(self, n):
        v = 0
        for _ in range(n):
            v = v << 1 | (self.data[self.pos >> 3] >> (7 - (self.pos & 7)) & 1)
            self.pos += 1
        return v


def obus(buf):
    i = 0
    while i < len(buf):
        head = buf[i]
        i += 1
        if head & 4:
            i += 1
        if head & 2:
            size = shift = 0
            while True:
                x = buf[i]
                i += 1
                size |= (x & 127) << shift
                shift += 7
                if x < 128:
                    break
        else:
            size = len(buf) - i
        yield head >> 3 & 15, buf[i:i + size]
        i += size


def parse_sequence(buf):
    r = _Bits(buf)
    r.read(4)
    if r.read(1):
        raise ValueError("reduced still picture header")
    decoder_model = delay_bits = 0
    if r.read(1):
        r.read(64)
        if r.read(1):
            zeros = 0
            while not r.read(1):
                zeros += 1
            r.read(zeros)
        decoder_model = r.read(1)
        if decoder_model:
            delay_bits = r.read(5) + 1
            r.read(42)
    if decoder_model:
        raise ValueError("decoder model info not supported")
    display_delay = r.read(1)
    for _ in range(r.read(5) + 1):
        r.read(12)
        if r.read(5) > 7:
            r.read(1)
        if display_delay and r.read(1):
            r.read(4)
    r.read(r.read(4) + 1 + r.read(4) + 1)
    id_len = 0
    if r.read(1):
        id_len = r.read(4) + 2
        id_len += r.read(3) + 1
    r.read(7)
    order_hint = r.read(1)
    if order_hint:
        r.read(2)
    screen = 2 if r.read(1) else r.read(1)
    integer_mv = (2 if r.read(1) else r.read(1)) if screen else 2
    return dict(ohb=r.read(3) + 1 if order_hint else 0, screen=screen, imv=integer_mv, id_len=id_len)


def frames(buf, seq):
    """[(refresh_mask, slots_read)] for each frame header in a temporal unit."""
    out = []
    for kind, p in obus(buf):
        if kind not in (3, 6):
            continue
        r = _Bits(p)
        if r.read(1):
            out.append((0, [r.read(3)]))
            continue
        ftype, shown = r.read(2), r.read(1)
        if not shown:
            r.read(1)
        key_shown = ftype == 0 and shown
        resilient = 1 if ftype == 3 or key_shown else r.read(1)
        r.read(1)
        screen = r.read(1) if seq["screen"] == 2 else seq["screen"]
        if screen and seq["imv"] == 2:
            r.read(1)
        r.read(seq["id_len"])
        if ftype != 3:
            r.read(1)
        r.read(seq["ohb"])
        if ftype not in (0, 2) and not resilient:
            r.read(3)
        refresh = 255 if ftype == 3 or key_shown else r.read(8)
        reads = []
        if ftype == 1:
            if resilient and seq["ohb"]:
                r.read(8 * seq["ohb"])
            if seq["ohb"] and r.read(1):
                reads = list(range(8))
            else:
                for _ in range(7):
                    reads.append(r.read(3))
                    r.read(seq["id_len"] and 0)
        elif ftype == 3:
            reads = list(range(8))
        out.append((refresh, reads))
    return out


def prune(packets, seq):
    """Yield packets of an iterable of (pts, bytes, is_key), minus those nothing reads."""
    slots, gop, used = [None] * 8, [], set()

    def flush():
        for i, (pts, data) in enumerate(gop):
            if i == 0 or i in used:
                yield pts, data

    for pts, data, key in packets:
        if key and gop:
            # Forward references across a keyframe are possible only for leading frames;
            # those live in this GOP already, so everything before it can be decided now.
            yield from flush()
            slots, gop, used = [None] * 8, [], set()
        i = len(gop)
        gop.append((pts, data))
        for refresh, reads in frames(data, seq):
            used.update(slots[k] for k in reads if slots[k] is not None and slots[k] != i)
            for k in range(8):
                if refresh >> k & 1:
                    slots[k] = i
    yield from flush()


def ivf_header(w, h):
    return struct.pack("<4sHH4sHHIIII", b"DKIF", 0, 32, b"AV01", w, h, 1000, 1, 0, 0)


def ivf_packet(pts_ms, data):
    return struct.pack("<IQ", len(data), pts_ms) + data
