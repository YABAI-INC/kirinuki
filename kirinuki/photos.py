"""Photos, treated as shots of five seconds in which nothing moves. Searching, people, bins and timelines then need nothing special."""
import json
import os
from fractions import Fraction

import numpy as np

EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".avif", ".heic", ".heif"}
FORMATS = ["JPEG", "MPO", "PNG", "WEBP", "BMP", "TIFF", "AVIF", "HEIF"]  # and nothing else Pillow would open, whatever a file calls itself
SECONDS, FPS, MOST = 5.0, 25, 3840  # MOST: the longest side in clips, which is what every editing program and graphics card can take
PIXELS = 300e6


def is_photo(path):
    return os.path.splitext(str(path))[1].lower() in EXT


def _open(path):
    from PIL import Image, ImageFile
    Image.MAX_IMAGE_PIXELS, ImageFile.LOAD_TRUNCATED_IMAGES = None, False  # we have a limit of our own, which a large panorama fits in
    try:
        import pi_heif
        pi_heif.register_heif_opener()
    except ImportError:
        pass  # iPhone photos then cannot be read; every other format can
    Image.init()
    try:
        im = Image.open(path, formats=[f for f in FORMATS if f in Image.OPEN])
    except Image.UnidentifiedImageError:
        raise ValueError("Not a readable picture")
    if im.width * im.height > PIXELS:
        raise ValueError(f"The picture is too large: {im.width} x {im.height}")
    return im


def _turned(im):
    return im.getexif().get(0x0112, 1) in (5, 6, 7, 8)


def upright(path, most):
    """The picture as it is meant to be seen, no side longer than `most`"""
    from PIL import Image, ImageOps
    try:
        with _open(path) as im:
            im.draft("RGB", (most, most))  # JPEG can be opened smaller, which is many times faster
            im = ImageOps.exif_transpose(im)
            if im.mode in ("I;16", "I;16B", "I", "F"):  # 16-bit scans
                x = np.asarray(im, np.float32)
                im = Image.fromarray(np.clip(x / (257 if x.max() > 255 else 1), 0, 255).astype(np.uint8))
            if im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info:
                im = im.convert("RGBA")
                back = Image.new("RGBA", im.size, "white")
                im = Image.alpha_composite(back, im)
            im = im.convert("RGB")
            im.thumbnail((most, most), Image.LANCZOS)
            return im
    except (OSError, SyntaxError, Image.DecompressionBombError) as e:
        if isinstance(e, FileNotFoundError):
            raise
        raise ValueError(f"The picture is damaged: {e}")


def probe(path):
    try:
        with _open(path) as im:
            w, h = im.size[::-1] if _turned(im) else im.size
    except (OSError, SyntaxError) as e:
        raise ValueError(f"Not a readable picture: {e}")
    return dict(duration=SECONDS, size=os.path.getsize(path), codec="photo", pix_fmt="yuv420p", width=w, height=h, fps=float(FPS), audio=[], subs=[])


def about(path):
    """What there is to tell about a photo, from the camera's own notes. Where it was taken is left out."""
    with _open(path) as im:
        e = im.getexif()
        more = e.get_ifd(0x8769)
        w, h = im.size[::-1] if _turned(im) else im.size
        kind = "HEIC" if im.format == "HEIF" else "JPEG" if im.format == "MPO" else im.format
    num = lambda x: float(Fraction(x)) if x else 0  # noqa: E731
    word = lambda x: "".join(c for c in str(x or "") if c.isprintable()).strip()[:80]  # noqa: E731
    out = dict(taken=word(more.get(0x9003) or e.get(0x0132)), camera=" ".join(dict.fromkeys(f"{word(e.get(0x010F))} {word(e.get(0x0110))}".split())), lens=word(more.get(0xA434)))
    try:
        t, f, iso, mm = num(more.get(0x829A)), num(more.get(0x829D)), more.get(0x8827), num(more.get(0x920A))
        out["exposure"] = ", ".join(x for x in ((f"1/{round(1 / t)} s" if t < .5 else f"{t:g} s") if t else "", f"f/{f:.2g}" if f else "",
                                                f"ISO {iso[0] if isinstance(iso, tuple) else iso}" if iso else "", f"{mm:g} mm" if mm else "") if x)
    except (ValueError, ZeroDivisionError, TypeError):
        out["exposure"] = ""
    return dict(container=kind, duration=SECONDS, bitrate=0, audio=[], subs=[], chapters=[], photo=out,
                video=[dict(index=0, codec=kind.lower(), profile="", lang="und", title="", default=True, forced=False, bitrate=0, width=w, height=h, pix_fmt="", fps=0, hdr=False)])


def size(w, h):
    """How large `plain` makes a photo"""
    k = min(1, MOST / max(w, h))
    return max(2, round(w * k) // 2 * 2), max(2, round(h * k) // 2 * 2)


def plain(v):
    """The photo as an upright JPEG that ffmpeg and every browser can read, made once"""
    from . import clips

    def make(out):
        im = upright(v["path"], MOST)
        w, h = im.width // 2 * 2 or 2, im.height // 2 * 2 or 2
        im = im.crop((0, 0, w, h)) if min(im.size) > 1 else im.resize((w, h))
        im.save(out, "JPEG", quality=95, subsampling=0)
    return clips.made((v["path"], v["mtime"], "plain"), ".jpg", make)


def is_one(v):
    """The same for a row of `videos`"""
    return json.loads(v["info"])["codec"] == "photo" if "info" in v.keys() and v["info"] else is_photo(v["path"])


def as_input(v, seconds):
    """What to tell ffmpeg for `seconds` of a photo"""
    return ["-f", "image2", "-pattern_type", "none", "-loop", "1", "-framerate", str(FPS), "-t", f"{seconds:.3f}", "-i", str(plain(v))]


