"""Draws the app artwork with NumPy alone (no Pillow): soundboard.ico and the footer logo images.

    python tools/make_art.py icon                      -> soundboard.ico (+ assets/icon-256.png preview)
    python tools/make_art.py logo <logo-teal-48.png>   -> assets/logo-24.png, assets/logo-48.png (+ -hot)

The icon is a small pad bank on the app's graphite chassis: four pads, one of them lit and playing.
The footer logo is the ethmai.com "> em_" mark, recoloured from its transparent PNG to the app's
secondary text colour, and to the logo's teal for hover.
"""
import os
import struct
import sys
import zlib

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from theme import AMBER, CHASSIS, DUST, EDGE, INK, PANEL, PAD_COLORS, mix  # noqa: E402

TEAL = "#2DD4BF"


def rgb(hx):
    return np.array([int(hx[i:i + 2], 16) for i in (1, 3, 5)], dtype=np.float64)


# ---- PNG in/out (8-bit RGBA, non-interlaced: all this script needs)
def write_png(path, img):
    h, w, _ = img.shape
    raw = b"".join(b"\0" + img[y].astype(np.uint8).tobytes() for y in range(h))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    data = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(data)
    return data


def read_png(path):
    data = open(path, "rb").read()
    pos, idat, w, h = 8, b"", 0, 0
    while pos < len(data):
        n, t = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        if t == b"IHDR":
            w, h, depth, ctype, _, _, inter = struct.unpack(">IIBBBBB", body)
            assert depth == 8 and ctype == 6 and inter == 0, "expects 8-bit RGBA PNG"
        elif t == b"IDAT":
            idat += body
        pos += 12 + n
    raw = zlib.decompress(idat)
    stride, bpp = w * 4, 4
    out = np.zeros((h, stride), dtype=np.int32)
    prev = np.zeros(stride, dtype=np.int32)
    for y in range(h):
        f, line = raw[y * (stride + 1)], np.frombuffer(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)], np.uint8).astype(np.int32)
        cur = np.zeros(stride, dtype=np.int32)
        for x in range(stride):
            a = cur[x - bpp] if x >= bpp else 0
            b = prev[x]
            c = prev[x - bpp] if x >= bpp else 0
            if f == 0:
                p = 0
            elif f == 1:
                p = a
            elif f == 2:
                p = b
            elif f == 3:
                p = (a + b) // 2
            else:
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                p = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
            cur[x] = (line[x] + p) & 0xFF
        out[y], prev = cur, cur
    return out.reshape(h, w, 4).astype(np.float64)


# ---- drawing: shapes are signed distance fields in a 256-unit square, sampled 4x4 per pixel
def coverage(size, sdf):
    ss = 4
    n = size * ss
    c = (np.arange(n) + 0.5) / n * 256
    x, y = np.meshgrid(c, c)
    inside = (sdf(x, y) <= 0).astype(np.float64)
    return inside.reshape(size, ss, size, ss).mean(axis=(1, 3))


def rrect(x0, y0, x1, y1, r):
    cx, cy, hx, hy = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2 - r, (y1 - y0) / 2 - r

    def f(x, y):
        qx, qy = np.abs(x - cx) - hx, np.abs(y - cy) - hy
        return np.hypot(np.maximum(qx, 0), np.maximum(qy, 0)) + np.minimum(np.maximum(qx, qy), 0) - r
    return f


def paint(img, cov, color, alpha=1.0):
    a = cov * alpha
    img[..., :3] = img[..., :3] * (1 - a[..., None]) + rgb(color) * a[..., None]
    img[..., 3] = img[..., 3] * (1 - a) + 255 * a


def icon(size):
    img = np.zeros((size, size, 4))
    small = size <= 32
    paint(img, coverage(size, rrect(6, 6, 250, 250, 54)), mix(EDGE, "#ffffff", 0.06))  # rim
    paint(img, coverage(size, rrect(11 if not small else 14, 11 if not small else 14, 245 if not small else 242, 245 if not small else 242, 50)), CHASSIS)
    lo, hi, gap = 44, 212, 14
    p = (hi - lo - gap) / 2
    cells = [(lo, lo), (lo + p + gap, lo), (lo, lo + p + gap), (lo + p + gap, lo + p + gap)]
    colors = [AMBER, PAD_COLORS[0][1], PAD_COLORS[3][1], PAD_COLORS[5][1]]
    for i, ((x, y), col) in enumerate(zip(cells, colors)):
        lit = i == 0
        fill = col if lit else mix(PANEL, col, 0.5 if small else 0.26)
        paint(img, coverage(size, rrect(x, y, x + p, y + p, 16 if not small else 12)), fill)
        if not lit and not small:  # the pad's colour lip, as on the app's idle pads
            paint(img, coverage(size, rrect(x + 14, y + 3, x + p - 14, y + 11, 4)), col)
        if lit and not small:  # playing: a progress bar along the bottom
            paint(img, coverage(size, rrect(x + 12, y + p - 20, x + p - 12, y + p - 13, 3)), mix(col, INK, 0.3))
            paint(img, coverage(size, rrect(x + 12, y + p - 20, x + 12 + (p - 24) * 0.62, y + p - 13, 3)), INK)
    return img


def write_ico(path, sizes):
    pngs = [write_png(os.devnull, icon(n)) for n in sizes]
    head = struct.pack("<HHH", 0, 1, len(sizes))
    off, entries, body = 6 + 16 * len(sizes), b"", b""
    for n, b in zip(sizes, pngs):
        entries += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(b), off + len(body))
        body += b
    with open(path, "wb") as f:
        f.write(head + entries + body)


def logo(src):
    a = read_png(src)[..., 3]  # only the shape matters; colour is set below
    os.makedirs(os.path.join(ROOT, "assets"), exist_ok=True)
    for size in (24, 48):
        f = a.shape[0] // size
        alpha = a[:size * f, :size * f].reshape(size, f, size, f).mean(axis=(1, 3)) if f > 1 else a
        for name, col in (("", DUST), ("-hot", TEAL)):
            img = np.zeros((size, size, 4))
            img[..., :3] = rgb(col)
            img[..., 3] = alpha
            write_png(os.path.join(ROOT, "assets", f"logo-{size}{name}.png"), np.round(img))


if __name__ == "__main__":
    if sys.argv[1] == "icon":
        write_ico(os.path.join(ROOT, "soundboard.ico"), [16, 20, 24, 32, 40, 48, 64, 128, 256])
        os.makedirs(os.path.join(ROOT, "assets"), exist_ok=True)
        write_png(os.path.join(ROOT, "assets", "icon-256.png"), np.round(icon(256)))
        print("wrote soundboard.ico")
    elif sys.argv[1] == "logo":
        logo(sys.argv[2])
        print("wrote assets/logo-*.png")
