"""Generate web/assets/app.ico (dark purple tile, lavender radar) and notes.ico (same tile, lavender lines). No deps.

Since 0.32.0 the mark is a radar: outer and inner ring, a soft sweep with its beam, the centre and one blip ("an issue
on the radar"). Since 0.33.1 the .ico uses the dark colours of web/assets/logo-dark.svg (same shapes as logo.svg). Run: python tools/make_icon.py
"""
import math
import os
import struct
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "web", "assets", "app.ico")
OUT_NOTES = os.path.join(ROOT, "web", "assets", "notes.ico")
STYLE = {"kind": "app", "size": 64}

PURPLE = (0xD9, 0xC9, 0xFF, 255)      # lavender mark (name kept: "the mark colour")
SWEEP = (0x4E, 0x33, 0x88, 255)       # mid purple sweep area
TILE = (0x2B, 0x17, 0x52, 255)        # dark purple tile
EDGE = (0x4A, 0x34, 0x78, 255)        # hairline so the tile shows on a black taskbar
C = 32.0                               # radar centre
R_OUT, R_IN = 21.0, 11.0
SWEEP_FROM, SWEEP_TO = -90.0, -30.0    # degrees, screen coordinates (y down): from 12 o'clock to the beam
BEAM_END = (C + R_OUT * math.cos(math.radians(SWEEP_TO)), C + R_OUT * math.sin(math.radians(SWEEP_TO)))
BLIP = (C + 15.8 * math.cos(math.radians(135)), C + 15.8 * math.sin(math.radians(135)))


def seg_dist(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def tile_dist(x, y, r=15.0):
    """Signed distance to the rounded-square tile edge (negative inside)."""
    qx, qy = max(abs(x - 32) - (32 - r), 0), max(abs(y - 32) - (32 - r), 0)
    inner = min(max(abs(x - 32) - (32 - r), abs(y - 32) - (32 - r)), 0)
    return math.hypot(qx, qy) + inner - r


def sample(x, y):
    """RGBA for a point in 64x64 logo space."""
    d = tile_dist(x, y)
    if d > 0:
        return (0, 0, 0, 0)
    small = STYLE["size"] <= 24  # thicker strokes, fewer details so the mark survives 16-24 px
    if d > -(1.6 if small else 0.7):
        return EDGE
    if STYLE["kind"] == "notes":
        for yy, x2 in ((19, 48), (29, 48), (39, 48), (49, 36)):
            if seg_dist(x, y, 16, yy, x2, yy) <= (3.4 if small else 2.6):
                return PURPLE
        return TILE
    w = 2.0 if small else 1.6               # half stroke width
    r = math.hypot(x - C, y - C)
    if r <= (3.6 if small else 3.2):
        return PURPLE                        # centre
    if math.hypot(x - BLIP[0], y - BLIP[1]) <= (4.2 if small else 3.0):
        return PURPLE                        # blip
    if abs(r - R_OUT) <= w:
        return PURPLE                        # outer ring
    if not small and abs(r - R_IN) <= 1.2:
        return PURPLE                        # inner ring (dropped at 16-24 px)
    if seg_dist(x, y, C, C, *BEAM_END) <= w:
        return PURPLE                        # beam
    if r < R_OUT and SWEEP_FROM <= math.degrees(math.atan2(y - C, x - C)) <= SWEEP_TO:
        return SWEEP
    return TILE


def render(size):
    ss = 4 if size <= 64 else 3
    STYLE["size"] = size
    rows = []
    for j in range(size):
        row = bytearray()
        for i in range(size):
            acc = [0, 0, 0, 0]
            for sj in range(ss):
                for si in range(ss):
                    c = sample((i + (si + .5) / ss) * 64 / size, (j + (sj + .5) / ss) * 64 / size)
                    a = c[3]
                    acc[0] += c[0] * a
                    acc[1] += c[1] * a
                    acc[2] += c[2] * a
                    acc[3] += a
            a = acc[3]
            row += bytes((acc[0] // a, acc[1] // a, acc[2] // a, a // (ss * ss)) if a else (0, 0, 0, 0))
        rows.append(bytes(row))
    return rows


def png(size):
    raw = b"".join(b"\x00" + r for r in render(size))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def write_ico(path):
    sizes = [16, 24, 32, 48, 64, 128, 256]
    images = [png(s) for s in sizes]
    out = bytearray(struct.pack("<HHH", 0, 1, len(sizes)))
    offset = 6 + 16 * len(sizes)
    for s, img in zip(sizes, images):
        out += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(img), offset)
        offset += len(img)
    for img in images:
        out += img
    with open(path, "wb") as f:
        f.write(out)
    print(path)


def main():
    STYLE["kind"] = "app"
    write_ico(OUT)
    STYLE["kind"] = "notes"
    write_ico(OUT_NOTES)


if __name__ == "__main__":
    main()
