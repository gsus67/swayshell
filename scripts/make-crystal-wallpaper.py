#!/usr/bin/env python3
"""Draw the CrystalShell wallpaper: a dusk gradient under translucent glass facets.

Standard library only. The PNG holds IHDR, IDAT and IEND, so it carries no metadata.
"""

import struct
import sys
import zlib

WIDTH, HEIGHT = 2560, 1440
# Gradient corners, taken from the theme palette.
TOP_LEFT, TOP_RIGHT = (27, 29, 36), (48, 76, 158)
BOTTOM_LEFT, BOTTOM_RIGHT = (43, 46, 76), (143, 180, 255)
# Convex facets: points as fractions of the image, tint and opacity.
FACETS = (
    (((0.05, 1.00), (0.38, 0.22), (0.55, 1.00)), (143, 180, 255), 0.20),
    (((0.27, 1.00), (0.62, 0.10), (0.80, 0.74), (0.66, 1.00)), (217, 165, 240), 0.17),
    (((0.48, 1.00), (0.74, 0.34), (1.00, 0.58), (1.00, 1.00)), (127, 211, 224), 0.19),
    (((0.00, 0.72), (0.22, 0.48), (0.34, 1.00), (0.00, 1.00)), (48, 76, 158), 0.34),
    (((0.58, 0.00), (0.83, 0.00), (0.71, 0.47)), (243, 244, 248), 0.07),
)
BAYER = ((0, 8, 2, 10), (12, 4, 14, 6), (3, 11, 1, 9), (15, 7, 13, 5))


def span(points, y):
    """Left and right edge of a convex polygon on the line y, or None."""
    crossings = [
        x0 + (x1 - x0) * (y - y0) / (y1 - y0)
        for (x0, y0), (x1, y1) in zip(points, points[1:] + points[:1])
        if min(y0, y1) <= y < max(y0, y1)
    ]
    return (min(crossings), max(crossings)) if len(crossings) >= 2 else None


def mix(first, second, amount):
    return [a + (b - a) * amount for a, b in zip(first, second)]


def rows():
    facets = []
    for points, tint, alpha in FACETS:
        scaled = [(x * WIDTH, y * HEIGHT) for x, y in points]
        ys = [y for _, y in scaled]
        facets.append((scaled, min(ys), max(ys) - min(ys), tint, alpha))
    for y in range(HEIGHT):
        down = y / (HEIGHT - 1)
        left, right = mix(TOP_LEFT, BOTTOM_LEFT, down), mix(TOP_RIGHT, BOTTOM_RIGHT, down)
        line = [mix(left, right, x / (WIDTH - 1)) for x in range(WIDTH)]
        for points, top, height, tint, alpha in facets:
            edges = span(points, y + 0.5)
            if edges is None:
                continue
            start, end = edges
            depth = (y - top) / height
            for x in range(max(0, int(start)), min(WIDTH, int(end) + 1)):
                coverage = max(0.0, min(x + 1, end) - max(x, start))
                # Brighter near the upper tip, with a thin lit rim on the left edge.
                strength = alpha * (1.25 - 0.75 * depth)
                if x - start < 2.0:
                    strength += 0.22 * (1 - depth)
                line[x] = mix(line[x], tint, min(1.0, strength) * coverage)
        # Ordered dithering hides banding in the gradients.
        yield bytes(
            min(255, int(channel + (BAYER[y % 4][x % 4] + 0.5) / 16))
            for x, pixel in enumerate(line) for channel in pixel
        )


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def main(target):
    # The "Up" filter keeps smooth vertical gradients small.
    previous = bytes(WIDTH * 3)
    filtered = bytearray()
    for row in rows():
        filtered.append(2)
        filtered.extend((value - above) & 255 for value, above in zip(row, previous))
        previous = row
    header = struct.pack(">IIBBBBB", WIDTH, HEIGHT, 8, 2, 0, 0, 0)
    # "x" refuses to overwrite an existing file or follow a planted link.
    with open(target, "xb") as image:
        image.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
                    + chunk(b"IDAT", zlib.compress(bytes(filtered), 9)) + chunk(b"IEND", b""))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: make-crystal-wallpaper.py OUTPUT.png")
    main(sys.argv[1])
