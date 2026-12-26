"""Draws icon.png and icon.ico from scratch: python make_icon.py"""
import os
import struct
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))


def color_at(u, v):
    """Colour (r, g, b, a) at a point of the unit square."""
    r = 0.22        # rounded corners
    dx, dy = max(r - u, u - (1 - r), 0), max(r - v, v - (1 - r), 0)
    if dx * dx + dy * dy > r * r:
        return 0, 0, 0, 0
    back = (22 + 14 * v, 27 + 18 * v, 46 + 34 * v, 255)
    bend = 0.55 * (u - 0.5) ** 2        # panels grow towards the sides, like an arc
    if abs(v - 0.47) < 0.17 + bend:
        if 0.10 < u < 0.33 or 0.67 < u < 0.90:
            return 76, 141, 255, 255
        if 0.365 < u < 0.635:
            return 122, 226, 207, 255
    if abs(v - 0.80) < 0.022 and 0.36 < u < 0.64:
        return 150, 160, 185, 255
    return back


def draw(size, fine=4):
    """RGBA rows, top to bottom, averaged over fine x fine points per pixel."""
    rows = []
    for y in range(size):
        row = bytearray()
        for x in range(size):
            points = [color_at((x + (i + .5) / fine) / size, (y + (j + .5) / fine) / size)
                      for i in range(fine) for j in range(fine)]
            alpha = sum(p[3] for p in points)
            row += bytes(int(sum(p[c] * p[3] for p in points) / alpha) if alpha else 0 for c in range(3))
            row.append(alpha // len(points))
        rows.append(bytes(row))
    return rows


def png(size, rows):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(b"\0" + r for r in rows), 9)) + chunk(b"IEND", b""))


def bitmap(size, rows):
    head = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, 0, 0, 0, 0, 0)
    pixels = bytearray()
    for row in reversed(rows):
        for i in range(0, len(row), 4):
            pixels += bytes((row[i + 2], row[i + 1], row[i], row[i + 3]))
    return head + pixels + bytes((size + 31) // 32 * 4 * size)


def main():
    images = []
    for size in (16, 24, 32, 48, 64, 256):
        rows = draw(size)
        images.append((size, png(size, rows) if size == 256 else bitmap(size, rows)))
    with open(os.path.join(HERE, "icon.png"), "wb") as f:
        f.write(images[-1][1])
    offset = 6 + 16 * len(images)
    head, body = struct.pack("<HHH", 0, 1, len(images)), b""
    for size, data in images:
        head += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset + len(body))
        body += data
    with open(os.path.join(HERE, "icon.ico"), "wb") as f:
        f.write(head + body)


if __name__ == "__main__":
    main()
