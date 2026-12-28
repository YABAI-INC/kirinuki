"""Draws the icon in the formats each platform wants. Only needed again when the drawing changes: python packaging/icon.py"""
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent


def draw(n):
    s = 4  # drawn larger, then made smaller, for smooth edges
    i = Image.new("RGB", (n * s, n * s), "#d63f28")
    u = n * s / 32
    ImageDraw.Draw(i).polygon([(x * u, y * u) for x, y in ((8, 8), (18, 8), (24, 16), (18, 24), (8, 24))], "white")
    return i.resize((n, n), Image.LANCZOS)


big = draw(1024)
draw(256).save(HERE / "kirinuki.png", optimize=True)
big.save(HERE / "kirinuki.icns")
draw(256).save(HERE / "kirinuki.ico", sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])
