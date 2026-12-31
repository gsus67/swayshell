import ast
import base64
import contextlib
import io
import ipaddress
import json
import os
import re
import runpy
import shutil
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
import zlib
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

MODULE = ROOT / "shell/modules/startmenu"


def png_chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def make_png(width=32, height=32, extra_bytes=0):
    """A complete greyscale PNG; the extra bytes follow IEND."""
    image = (b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
             + png_chunk(b"IDAT", zlib.compress(bytes((width + 1) * height))) + png_chunk(b"IEND", b""))
    return image + (b"\0" * extra_bytes)


def ico_of(*frames, size=(1, 1)):
    """An ICO whose directory gives every image the same size."""
    offset = 6 + 16 * len(frames)
    directory = images = b""
    for frame in frames:
        directory += struct.pack("<BBBBHHII", *size, 0, 0, 1, 32, len(frame), offset + len(images))
        images += frame
    return b"\0\0\x01\0" + struct.pack("<H", len(frames)) + directory + images


def make_dib(compression=0, masks=b""):
    """A 1x1 32-bit ICO bitmap: header, one pixel and its mask."""
    return struct.pack("<IiiHHIIiiII", 40, 1, 2, 1, 32, compression, 0, 0, 0, 0, 0) + masks + bytes(8)


def make_ico(extra_bytes=0):
    """One 1x1 image after the directory, then the extra bytes."""
    return ico_of(make_dib()) + bytes(extra_bytes)


def make_svg(body='<circle cx="16" cy="16" r="14"/>', prefix=""):
    return f'{prefix}<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">{body}</svg>'.encode()


def rgba_png(*pixels, size=None):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    width, height = size or (len(pixels), 1)
    row = bytes(channel for pixel in pixels for channel in pixel)
    scanline = b"\0" + row * (width // len(pixels))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(scanline * height)) + chunk(b"IEND", b""))


class WebIconsTests(unittest.TestCase):
    def setUp(self):
        with patch.object(sys, "path", [str(MODULE), *sys.path]):
            self.webicons = runpy.run_path(str(MODULE / "webicons.py"))
            self.maintenance = runpy.run_path(str(MODULE / "maintenance.py"))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        # These tests exercise launcher favicon discovery and packaged-icon reading: hide the repository icons.
        self.enterContext(patch.object(sys.modules["webicons"], "BUNDLED_DIR", self.root / "no-bundle"))
        self.packaged_dir = self.root / "packaged-icons"
        self.log = self.root / "curl.log"
        self.responses_file = self.root / "responses.json"
        self.fake_curl = self.root / "fake-curl"
        self.fake_curl.write_text(
            f"#!{sys.executable}\n"
            "import base64, json, sys\n"
            "from pathlib import Path\n"
            f"log = Path({str(self.log)!r})\n"
            f"responses = json.loads(Path({str(self.responses_file)!r}).read_text(encoding='utf-8'))\n"
            "args = sys.argv[1:]\n"
            "with log.open('a', encoding='utf-8') as stream:\n"
            "    stream.write(json.dumps(args) + '\\n')\n"
            "url = args[-1]\n"
            "entry = responses.get(url)\n"
            "if entry is None:\n"
            "    sys.exit(22)\n"
            "if '--write-out' in args:\n"
            "    sys.stderr.write(entry.get('redirect', ''))\n"
            "code = entry.get('code', 0)\n"
            "body = base64.b64decode(entry.get('body', ''))\n"
            "if body:\n"
            "    sys.stdout.buffer.write(body)\n"
            "sys.exit(code)\n",
            encoding="utf-8",
        )
        self.fake_curl.chmod(0o700)

    def write_responses(self, mapping):
        encoded = {}
        for url, value in mapping.items():
            redirect = ""
            if isinstance(value, str):
                code, body, redirect = 0, b"", value
            elif isinstance(value, tuple):
                code, body = value
            else:
                code, body = 0, value
            encoded[url] = {"code": code, "body": base64.b64encode(body).decode("ascii"), "redirect": redirect}
        self.responses_file.write_text(json.dumps(encoded), encoding="utf-8")

    def bundle_script(self):
        # The script imports the start menu modules by name: forget them afterwards.
        with patch.object(sys, "path", [str(MODULE), *sys.path]), patch.dict(sys.modules):
            return runpy.run_path(str(ROOT / "scripts/bundle-icons.py"))

    def curl_calls(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines() if line]

    def test_page_discovery_prefers_the_largest_declared_touch_icon(self):
        page = "https://icons.example/"
        small = rgba_png((8, 16, 222, 255), size=(48, 48))
        large = rgba_png((8, 16, 222, 255), size=(180, 180))
        self.write_responses({
            page: (b'<link rel="icon" sizes="48x48" href="/small.png">'
                   b'<link rel="apple-touch-icon" sizes="180x180" href="/large.png">'),
            page + "small.png": small,
            page + "large.png": large,
        })
        discover = self.webicons["favicon"]
        valid = self.maintenance["valid_web_url"]
        with patch.dict(discover.__globals__, {}):
            extension, data = discover(str(self.fake_curl), page, valid)
        self.assertEqual((extension, data), (".png", large))

    def test_cut_or_damaged_raster_icons_are_not_icons(self):
        valid = self.webicons["valid_icon"]
        png, ico = make_png(), make_ico()
        self.assertTrue(valid(".png", png))
        self.assertTrue(valid(".ico", ico))

        def with_data(compressed):
            return png[:33] + png_chunk(b"IDAT", compressed) + png_chunk(b"IEND", b"")

        cases = {
            "header only": png[:33], "without IEND": png[:-12], "cut checksum": png[:-1],
            "wrong checksum": png[:-13] + bytes((png[-13] ^ 1,)) + png[-12:],
            "without IDAT": png[:33] + png_chunk(b"IEND", b""),
            "not zlib": with_data(b"pixels"), "too little data": with_data(zlib.compress(b"\0")),
        }
        for name, data in cases.items():
            with self.subTest(case=name):
                self.assertFalse(valid(".png", data))
        for name, data in {"cut image": ico[:-1], "no images": ico[:4] + bytes(18),
                           "empty entry": ico[:6] + bytes(24), "not an image": ico_of(b"\xff" * 40),
                           "bitmap without pixels": ico_of(make_dib()[:40]),
                           "damaged PNG inside": ico_of(png[:-12], size=(32, 32)),
                           "one damaged image of two": ico_of(make_dib(), b"\xff" * 40),
                           "too many images": ico_of(*[make_dib()] * 33)}.items():
            with self.subTest(case=name):
                self.assertFalse(valid(".ico", data))
        for name, data in {"PNG inside": ico_of(png, size=(32, 32)),
                           "channel masks": ico_of(make_dib(3, bytes(12))),
                           "many images": ico_of(*[make_dib()] * 32)}.items():
            with self.subTest(case=name):
                self.assertTrue(valid(".ico", data))

    def test_png_needs_its_palette_and_known_filters(self):
        valid = self.webicons["valid_icon"]

        def png(kind, scanline, *extra):
            return (b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, kind, 0, 0, 0))
                    + b"".join(extra) + png_chunk(b"IDAT", zlib.compress(scanline)) + png_chunk(b"IEND", b""))

        self.assertTrue(valid(".png", png(3, b"\0\0", png_chunk(b"PLTE", b"abc"))))
        self.assertFalse(valid(".png", png(3, b"\0\0")))
        self.assertFalse(valid(".png", png(3, b"\0\0", png_chunk(b"PLTE", b""))))
        self.assertTrue(valid(".png", png(0, b"\x04\0")))
        self.assertFalse(valid(".png", png(0, b"\x09\0")))

    def test_png_chunks_against_the_specification_are_not_icons(self):
        valid = self.webicons["valid_icon"]
        data = zlib.compress(b"\0\0")
        idat, plte = png_chunk(b"IDAT", data), png_chunk(b"PLTE", b"abc")

        def png(kind, *chunks):
            header = struct.pack(">IIBBBBB", 1, 1, 8, kind, 0, 0, 0)
            return (b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", header) + b"".join(chunks)
                    + png_chunk(b"IEND", b""))

        halves = png_chunk(b"IDAT", data[:4]), png_chunk(b"IDAT", data[4:])
        note = png_chunk(b"tEXt", b"a\0b")
        self.assertTrue(valid(".png", png(3, plte, *halves)))
        self.assertTrue(valid(".png", png(3, plte, idat, note)))
        self.assertTrue(valid(".png", png(3, png_chunk(b"PLTE", bytes(3 * 256)), idat)))
        cases = {
            "palette after the data": png(3, idat, plte),
            "two palettes": png(3, plte, plte, idat),
            "empty palette before a good one": png(3, png_chunk(b"PLTE", b""), plte, idat),
            "more than 256 colors": png(0, png_chunk(b"PLTE", bytes(3 * 257)), idat),
            "chunk name with a digit": png(0, png_chunk(b"te1t", b""), idat),
            "lowercase third letter": png(0, png_chunk(b"abcd", b""), idat),
            "lowercase third letter after a capital": png(0, idat, png_chunk(b"aBcd", b"")),
            "half a color": png(3, png_chunk(b"PLTE", b"abcd"), idat),
            "greyscale with an empty palette": png(0, png_chunk(b"PLTE", b""), idat),
            "greyscale with a late palette": png(0, idat, plte),
            "data split by another chunk": png(0, halves[0], note, halves[1]),
            "unknown critical chunk": png(0, png_chunk(b"ABCD", b""), idat),
            "second header": png(0, png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0)), idat),
        }
        for name, image in cases.items():
            with self.subTest(case=name):
                self.assertFalse(valid(".png", image))
                self.assertFalse(valid(".ico", ico_of(image)))

    def test_png_transparency_an_image_reader_ignores_does_not_change_the_tone(self):
        valid, classify = self.webicons["valid_icon"], self.webicons["classify_icon"]

        def png(kind, scanline, *chunks):
            """A row of two pixels: a black one, which is seen, and a white one."""
            header = struct.pack(">IIBBBBB", 2, 1, 8, kind, 0, 0, 0)
            idat = png_chunk(b"IDAT", zlib.compress(scanline))
            return (b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", header)
                    + b"".join(idat if chunk is None else chunk for chunk in chunks) + png_chunk(b"IEND", b""))

        def trns(data):
            return png_chunk(b"tRNS", data)

        plte = png_chunk(b"PLTE", b"\0\0\0\xff\xff\xff")
        indexed, grey, rgb = b"\0\0\x01", b"\0\0\xff", b"\0" + bytes(3) + b"\xff" * 3
        hidden, opaque = trns(b"\xff\0"), trns(b"\xff\xff")
        grey_white, rgb_white = trns(b"\0\xff"), trns(b"\0\xff" * 3)
        # None stands for the image data; a "dark" tone means the white pixel was taken as transparent.
        cases = {
            "palette": (3, indexed, (plte, hidden, None), "dark"),
            "longer than the palette": (3, indexed, (plte, trns(b"\xff\0\xff"), None), "color"),
            "before the palette": (3, indexed, (hidden, plte, None), "color"),
            "before and after the palette": (3, indexed, (opaque, plte, hidden, None), "dark"),
            "after the data": (3, indexed, (plte, None, hidden), "color"),
            "repeated": (3, indexed, (plte, opaque, hidden, None), "color"),
            "repeated, the first one kept": (3, indexed, (plte, hidden, opaque, None), "dark"),
            "after an unusable one": (3, indexed, (plte, trns(b"\xff\0\xff"), hidden, None), "dark"),
            "greyscale": (0, grey, (grey_white, None), "dark"),
            "greyscale, odd length": (0, grey, (trns(b"\0\xff\0"), None), "color"),
            "greyscale, after the data": (0, grey, (None, grey_white), "color"),
            "greyscale, repeated": (0, grey, (trns(b"\0\x07"), grey_white, None), "color"),
            "RGB": (2, rgb, (plte, rgb_white, None), "dark"),
            "RGB, odd length": (2, rgb, (trns(b"\0\xff" * 2 + b"\0"), None), "color"),
            "RGB, before the palette": (2, rgb, (rgb_white, plte, None), "dark"),
            "RGB, before and after the palette": (2, rgb, (rgb_white, plte, trns(bytes(6)), None), "dark"),
            "RGB, only the low byte counts": (2, rgb, (trns(b"\x01\xff" * 3), None), "dark"),
            "greyscale, both bytes count": (0, grey, (trns(b"\x01\xff"), None), "color"),
            "greyscale with alpha": (4, b"\0\0\xff\xff\xff", (trns(b"\0\xff" * 2), None), "color"),
            "RGB with alpha": (6, b"\0" + bytes(3) + b"\xff" * 5, (trns(b"\0\xff" * 4), None), "color"),
        }
        for name, (kind, scanline, chunks, tone) in cases.items():
            with self.subTest(case=name):
                image = png(kind, scanline, *chunks)
                self.assertTrue(valid(".png", image))
                self.assertEqual(classify(".png", image), tone)

    def test_16_bit_rgb_png_with_transparency_is_not_an_icon(self):
        valid = self.webicons["valid_icon"]
        header = struct.pack(">IIBBBBB", 1, 1, 16, 2, 0, 0, 0)
        idat = png_chunk(b"IDAT", zlib.compress(bytes(7)))
        trns = png_chunk(b"tRNS", bytes(6))

        def png(*chunks):
            return (b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", header) + b"".join(chunks)
                    + png_chunk(b"IEND", b""))

        self.assertTrue(valid(".png", png(idat)))
        self.assertFalse(valid(".png", png(trns, idat)))
        self.assertFalse(valid(".ico", ico_of(png(trns, idat))))
        # A transparency that is ignored does no harm.
        self.assertTrue(valid(".png", png(idat, trns)))
        self.assertTrue(valid(".png", png(png_chunk(b"tRNS", bytes(2)), idat)))

    def test_16_bit_png_samples_are_reduced_to_8_bits_as_qt_does(self):
        valid, classify = self.webicons["valid_icon"], self.webicons["classify_icon"]

        def png(kind, *pixels):
            header = struct.pack(">IIBBBBB", len(pixels), 1, 16, kind, 0, 0, 0)
            row = b"\0" + b"".join(struct.pack(f">{len(pixel)}H", *pixel) for pixel in pixels)
            return (b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", header) + png_chunk(b"IDAT", zlib.compress(row))
                    + png_chunk(b"IEND", b""))

        # Qt rounds v / 257: up to 128 is 0 and from 129 on is 1; 32767 is 127 and 32768 is 128.
        cases = {
            "grey, alpha that rounds to nothing": (png(4, (0, 0xffff), (0xffff, 128)), "dark"),
            "grey, faintest visible alpha": (png(4, (0, 0xffff), (0xffff, 129)), "color"),
            "color, alpha that rounds to nothing": (png(6, (0, 0, 0, 0xffff), (0xffff, 0, 0, 128)), "dark"),
            "color, faintest visible alpha": (png(6, (0, 0, 0, 0xffff), (0xffff, 0, 0, 129)), "color"),
            "darkest half": (png(0, (32767,)), "dark"),
            "lightest half": (png(0, (32768,)), "light"),
            "color lost in the rounding": (png(2, (0, 128, 0)), "dark"),
            "color kept by the rounding": (png(2, (0, 129, 0)), "color"),
        }
        for name, (image, tone) in cases.items():
            with self.subTest(case=name):
                self.assertTrue(valid(".png", image))
                self.assertEqual(classify(".png", image), tone)

    def test_an_ico_cannot_multiply_the_cost_of_its_images(self):
        valid = self.webicons["valid_icon"]

        def repeated(times, frame, size):
            """An ICO whose entries all name the same bytes."""
            entry = struct.pack("<BBBBHHII", size, size, 0, 0, 1, 32, len(frame), 6 + 16 * times)
            return b"\0\0\x01\0" + struct.pack("<H", times) + entry * times + frame

        # The directory says 1x1: the size that counts is the one in the PNG header.
        large = make_png(512, 512)
        self.assertTrue(valid(".ico", repeated(2, large, 1)))
        self.assertFalse(valid(".ico", repeated(3, large, 1)))
        self.assertFalse(valid(".ico", repeated(32, large, 1)))
        bitmap = (struct.pack("<IiiHHIIiiII", 40, 256, 512, 1, 1, 0, 0, 0, 0, 0, 0)
                  + bytes(8) + bytes(32 * 256 * 2))
        self.assertTrue(valid(".ico", repeated(8, bitmap, 0)))
        self.assertFalse(valid(".ico", repeated(9, bitmap, 0)))
        usual = [make_png(edge, edge) for edge in (16, 24, 32, 48, 64, 128, 256)] * 3
        self.assertTrue(valid(".ico", ico_of(*usual, size=(0, 0))))

    def test_classification_does_not_check_the_palette_indices_again(self):
        classify = self.webicons["classify_icon"]
        image = (b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 3, 0, 0, 0))
                 + png_chunk(b"PLTE", bytes(3)) + png_chunk(b"IDAT", zlib.compress(b"\0\0"))
                 + png_chunk(b"IEND", b""))
        bitmap = (struct.pack("<IiiHHIIiiII", 40, 1, 2, 1, 8, 0, 0, 0, 0, 1, 0) + bytes(4) + bytes(8))
        with patch.dict(classify.__globals__, {"_check_indices": Mock(side_effect=AssertionError("checked again"))}):
            self.assertEqual(classify(".png", image), "dark")
            self.assertEqual(classify(".ico", ico_of(image, bitmap)), "dark")

    def test_palette_images_stay_inside_their_palette(self):
        valid, classify = self.webicons["valid_icon"], self.webicons["classify_icon"]

        def png(width, depth, colors, scanlines, height=1, interlace=0):
            header = struct.pack(">IIBBBBB", width, height, depth, 3, 0, 0, interlace)
            return (b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", header) + png_chunk(b"PLTE", bytes(3 * colors))
                    + png_chunk(b"IDAT", zlib.compress(scanlines)) + png_chunk(b"IEND", b""))

        def dib(width, depth, colors, row):
            """One row of a palette ICO bitmap, with its mask."""
            return (struct.pack("<IiiHHIIiiII", 40, width, 2, 1, depth, 0, 0, 0, 0, colors, 0)
                    + bytes(4 * (colors or 1 << depth)) + row + bytes(4))

        good = {
            "full 1-bit palette": png(8, 1, 2, b"\0\xff"),
            "last color": png(4, 2, 3, b"\0\x24"),
            "unused bits after the row": png(1, 1, 1, b"\0\x7f"),
            "filtered row": png(2, 8, 2, b"\x01\x01\x00"),
            "interlaced": png(2, 8, 2, b"\0\x01\0\x00", interlace=1),
        }
        bad = {
            "more colors than the depth": png(1, 1, 200, b"\0\0"),
            "index outside": png(1, 8, 1, b"\0\x01"),
            "packed index outside": png(4, 2, 3, b"\0\x27"),
            "index outside after the filter": png(2, 8, 2, b"\x01\x01\x01"),
            "index outside in the second row": png(1, 8, 2, b"\0\x00\0\x02", height=2),
            "interlaced index outside": png(2, 8, 2, b"\0\x01\0\x02", interlace=1),
        }
        for name, data in good.items():
            with self.subTest(case=name):
                self.assertTrue(valid(".png", data))
                self.assertTrue(valid(".ico", ico_of(data)))
                self.assertEqual(classify(".png", data), "dark")
        for name, data in bad.items():
            with self.subTest(case=name):
                self.assertFalse(valid(".png", data))
                self.assertFalse(valid(".ico", ico_of(data)))
                self.assertEqual(classify(".png", data), "color")
        for name, width, data, accepted in (
            ("last color", 1, dib(1, 8, 2, b"\x01\0\0\0"), True),
            ("unused bytes after the row", 1, dib(1, 8, 1, b"\0\xff\xff\xff"), True),
            ("full palette", 2, dib(2, 4, 0, b"\xff\0\0\0"), True),
            ("index outside", 1, dib(1, 8, 1, b"\x01\0\0\0"), False),
            ("packed index outside", 2, dib(2, 4, 2, b"\x12\0\0\0"), False),
        ):
            with self.subTest(bitmap=name):
                image = ico_of(data, size=(width, 1))
                self.assertEqual(valid(".ico", image), accepted)
                self.assertEqual(classify(".ico", image), "dark" if accepted else "color")

    def test_classification_refuses_a_doctype_in_any_encoding(self):
        classify = self.webicons["classify_icon"]
        document = ('<?xml version="1.0" encoding="{}"?>{}<svg xmlns="http://www.w3.org/2000/svg">'
                    '<rect fill="#000"/></svg>')
        doctypes = ("<!DOCTYPE svg>", '<!DOCTYPE svg [<!ENTITY a "b">]>')
        for encoding, codec in (("UTF-8", "utf-8"), ("UTF-16", "utf-16"), ("UTF-16", "utf-16-le"),
                                ("UTF-16", "utf-16-be")):
            with self.subTest(codec=codec):
                self.assertEqual(classify(".svg", document.format(encoding, "").encode(codec)), "dark")
                for doctype in doctypes:
                    self.assertEqual(classify(".svg", document.format(encoding, doctype).encode(codec)), "color")
        self.assertEqual(classify(".svg", document.format("no-such-codec", "").encode()), "color")

    def test_classification_uses_visible_pixels_and_svg_paints(self):
        classify = self.webicons["classify_icon"]
        black = (12, 12, 12, 255)
        white = (245, 245, 245, 255)
        hidden = (160, 20, 60, 0)
        dark_png = rgba_png(black, hidden)
        ico = (b"\0\0\x01\0\x01\0"
               + struct.pack("<BBBBHHII", 2, 1, 0, 0, 1, 32, len(dark_png), 22) + dark_png)
        dib = (struct.pack("<IiiHHIIiiII", 40, 2, 2, 1, 24, 0, 0, 0, 0, 0, 0)
               + bytes((255, 255, 255, 180, 32, 90, 0, 0)) + b"\x40\0\0\0")
        dib_ico = (b"\0\0\x01\0\x01\0"
                   + struct.pack("<BBBBHHII", 2, 1, 0, 0, 1, 24, len(dib), 22) + dib)
        for extension, data, tone in (
            (".png", dark_png, "dark"),
            (".png", rgba_png(white, hidden), "light"),
            (".png", rgba_png(black, white), "color"),
            (".png", rgba_png((100, 10, 20, 255)), "color"),
            (".ico", ico, "dark"),
            (".ico", dib_ico, "light"),
            (".svg", make_svg(), "dark"),
            (".svg", make_svg('<path style="fill:none; stroke:#fff" d="M0 0L1 1"/>'), "light"),
            (".svg", make_svg('<path fill="blue" d="M0 0L1 1"/>'), "color"),
        ):
            with self.subTest(extension=extension, tone=tone):
                self.assertEqual(classify(extension, data), tone)

    def test_hub_prefers_largest_eligible_manifest_icon_over_the_page_links(self):
        page = self.maintenance["CORSAIR_URL"]
        base = page.removesuffix("index.html")
        small = rgba_png((220, 15, 30, 255), size=(192, 192))
        large = rgba_png((15, 220, 30, 255), size=(512, 512))
        black = rgba_png((0, 0, 0, 255))
        white = rgba_png((255, 255, 255, 255))
        urls = {
            page: (b'<link rel="icon" href="./assets/images/favicon_32_black.png">'
                   b'<link rel="icon" href="./assets/images/favicon_32_white.png">'
                   b'<link rel="manifest" href="./manifest.webmanifest">'),
            base + "manifest.webmanifest": json.dumps({"icons": [
                {"src": "./assets/images/mask.png", "sizes": "512x512", "purpose": "maskable"},
                {"src": "https://foreign.example/icon.png", "sizes": "512x512", "purpose": "any"},
                {"src": "./assets/images/too-big.png", "sizes": "1024x1024", "purpose": "any"},
                {"src": "./assets/images/pwa-192x192.png", "sizes": "192x192", "purpose": "any"},
                {"src": "./assets/images/pwa-512x512.png", "sizes": "512x512", "purpose": "any"},
            ]}).encode(),
            base + "assets/images/pwa-192x192.png": small,
            base + "assets/images/pwa-512x512.png": large,
            base + "assets/images/favicon_32_black.png": black,
            base + "assets/images/favicon_32_white.png": white,
        }
        self.write_responses(urls)
        favicon = self.webicons["favicon"]
        self.assertEqual(favicon(str(self.fake_curl), page, self.bundle_script()["page_icons_only"]),
                         (".png", large))
        self.assertEqual([call[-1] for call in self.curl_calls()], [
            page, base + "manifest.webmanifest", base + "assets/images/pwa-512x512.png",
        ])

    def test_hub_falls_back_to_smaller_accepted_manifest_icon(self):
        page = self.maintenance["CORSAIR_URL"]
        base = page.removesuffix("index.html")
        small = rgba_png((8, 16, 222, 255), size=(192, 192))
        self.write_responses({
            page: b'<link rel="manifest" href="./meta/app.webmanifest">',
            base + "meta/app.webmanifest": json.dumps({"icons": [
                {"src": "../assets/large.png", "sizes": "512x512"},
                {"src": "../assets/small.png", "sizes": "192x192", "purpose": "any"},
            ]}).encode(),
            base + "assets/large.png": make_png(512, 512, extra_bytes=self.webicons["ICON_MAX_BYTES"]),
            base + "assets/small.png": small,
        })
        favicon = self.webicons["favicon"]
        self.assertEqual(favicon(str(self.fake_curl), page, self.bundle_script()["page_icons_only"]),
                         (".png", small))
        self.assertEqual([call[-1] for call in self.curl_calls()], [
            page, base + "meta/app.webmanifest", base + "assets/large.png", base + "assets/small.png",
        ])

    def test_hub_does_not_use_domain_favicon_when_the_page_has_no_icon(self):
        page = self.maintenance["CORSAIR_URL"]
        self.write_responses({page: b"<html></html>", "https://www.corsair.com/favicon.ico": make_ico()})
        favicon = self.webicons["favicon"]
        self.assertEqual(favicon(str(self.fake_curl), page, self.bundle_script()["page_icons_only"]),
                         ("", b""))
        self.assertEqual([call[-1] for call in self.curl_calls()], [page])

    @unittest.skipUnless(shutil.which("node"), "node requerido")
    def test_select_keeps_only_local_icons_and_returns_them_unchanged(self):
        source = (ROOT / "shell/ui/WebIcon.js").read_text(encoding="utf-8")
        script = source.removeprefix(".pragma library\n") + """
            const dark = {source: 'file:///black.png', tone: 'dark'};
            const color = {source: 'file:///color.png', tone: 'color'};
            const remote = {source: 'https://example.invalid/icon.png', tone: 'color'};
            console.log(JSON.stringify([select(dark), select(color), select(remote), select(null), select({})]));
        """
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local evaluator
            [shutil.which("node"), "-e", script], text=True, capture_output=True, check=True, timeout=60,
        )
        self.assertEqual(json.loads(result.stdout), [
            {"source": "file:///black.png", "tone": "dark"},
            {"source": "file:///color.png", "tone": "color"},
            None, None, None,
        ])
        self.assertNotIn("variants", source)

    def test_fake_curl_fetches_same_origin_favicon_without_browser_headers(self):
        png = make_png(32, 32)
        page = "https://example.org/portal"
        self.write_responses({
            page: (
                b'<html><head>'
                b'<link rel="icon" href="https://other.example/evil.png">'
                b'<link rel="shortcut icon" href="/assets/logo.png">'
                b"</head></html>"
            ),
            "https://example.org/assets/logo.png": png,
        })
        valid_url = self.maintenance["valid_web_url"]
        self.assertEqual(self.webicons["favicon"](str(self.fake_curl), page, valid_url), (".png", png))

        calls = self.curl_calls()
        self.assertEqual(len(calls), 2)
        for argv in calls:
            self.assertIn("--proto", argv)
            self.assertIn("=https", argv)
            self.assertIn("--max-filesize", argv)
            self.assertEqual(argv[-2], "--")
            for forbidden in ("-A", "--user-agent", "-H", "--header", "-L", "--location"):
                self.assertNotIn(forbidden, argv)
        self.assertEqual([argv[-1] for argv in calls], [page, "https://example.org/assets/logo.png"])

    def test_launcher_requests_connect_only_to_the_addresses_checked_as_public(self):
        png = make_png(32, 32)
        public = ("93.184.216.34", "2606:2800:220:1::1")
        asked = []

        def resolve(host, port):
            asked.append((host, port))
            return public

        self.write_responses({
            "https://example.org:8443/app": b'<link rel="icon" href="/logo.png">',
            "https://example.org:8443/logo.png": png,
        })
        valid_url = self.maintenance["valid_favicon_url"]
        with patch("socket.getaddrinfo", return_value=[(2, 1, 0, "", ("93.184.216.34", 8443))]):
            # Upper case and the final dot name the same host, which curl must look up as written in --resolve.
            found = self.webicons["favicon"](str(self.fake_curl), "https://Example.ORG.:8443/app", valid_url, resolve)
        self.assertEqual(found, (".png", png))
        self.assertEqual(asked, [("example.org", 8443)] * 2)
        calls = self.curl_calls()
        self.assertEqual([argv[-1] for argv in calls],
                         ["https://example.org:8443/app", "https://example.org:8443/logo.png"])
        for argv in calls:
            self.assertEqual(argv[argv.index("--noproxy"):argv.index("--noproxy") + 2], ["--noproxy", "*"])
            self.assertEqual(argv[argv.index("--resolve") + 1],
                             "example.org:8443:93.184.216.34,[2606:2800:220:1::1]")
            self.assertLess(argv.index("--resolve"), argv.index("--"))

    def test_the_pinned_request_only_adds_the_proxy_and_address_options(self):
        # The approved curl argument list (test_project_rules) holds them as *options: this bounds its content.
        pinned = self.webicons["_pinned"]
        for url in ("https://example.org/a", "https://example.org:444/a", "https://93.184.216.34/a"):
            with self.subTest(url=url):
                options = pinned(url, lambda _host, _port: ("93.184.216.34",))[1]
                self.assertEqual(options[:2], ["--noproxy", "*"])
                self.assertIn(options[2:3], ([], ["--resolve"]))
                self.assertEqual(len(options), 2 if "93." in url else 4)

    def test_a_request_without_checked_addresses_is_never_made(self):
        self.write_responses({"https://rebind.example/": make_png(32, 32)})
        download = self.webicons["download"]
        self.assertEqual(download(str(self.fake_curl), "https://rebind.example/", 1024, lambda _host, _port: ()), b"")
        self.assertEqual(download(str(self.fake_curl), "https://", 1024, lambda _host, _port: ("93.184.216.34",)), b"")
        self.assertEqual(self.curl_calls(), [])

    def test_an_address_literal_is_not_resolved_but_never_goes_through_a_proxy(self):
        self.write_responses({"https://93.184.216.34/x": b"a", "https://[2606:2800:220:1::1]:444/x": b"b"})
        download = self.webicons["download"]
        for url, expected in (("https://93.184.216.34./x", b"a"), ("https://[2606:2800:220:1::1]:444/x", b"b")):
            with self.subTest(url=url):
                self.assertEqual(download(str(self.fake_curl), url, 1024, lambda host, _port: (host,)), expected)
                argv = self.curl_calls()[-1]
                self.assertIn("--noproxy", argv)
                self.assertNotIn("--resolve", argv)

    def test_the_download_without_a_resolver_keeps_the_options_of_the_icon_script(self):
        self.write_responses({"https://example.org/": b"a"})
        self.assertEqual(self.webicons["download"](str(self.fake_curl), "https://example.org/", 1024), b"a")
        argv = self.curl_calls()[0]
        self.assertNotIn("--resolve", argv)
        self.assertNotIn("--noproxy", argv)
        self.assertNotIn("--insecure", argv)

    def test_the_unverified_certificate_serves_only_the_icon_of_a_web_launcher(self):
        # AGENTS.md rule 1(g): --insecure and the local network connection are for that icon and nothing else.
        insecure, uses = set(), {"LocalSite": set(), "local_addresses": set(), "launcher_icon": set()}
        for folder in ("bin", "lib", "shell", "scripts"):
            for path in (ROOT / folder).rglob("*"):
                if not path.is_file() or "__pycache__" in path.parts:
                    continue
                source = path.read_text(encoding="utf-8", errors="replace")
                name = path.relative_to(ROOT).as_posix()
                if "--insecure" in source:
                    insecure.add(name)
                if path.suffix != ".py":
                    continue
                for top in ast.parse(source).body:
                    for node in ast.walk(top):
                        used = getattr(node, "id", None) or getattr(node, "attr", None) or (
                            node.name if isinstance(node, ast.alias) else None)
                        if used in uses:
                            uses[used].add((name, getattr(top, "name", "<module>")))
        icons, maintenance = "shell/modules/startmenu/webicons.py", "shell/modules/startmenu/maintenance.py"
        self.assertEqual(insecure, {icons})
        self.assertEqual(uses, {
            "LocalSite": {(icons, "_pinned"), (icons, "_request"), (icons, "_fetch_page"),
                          (maintenance, "<module>"), (maintenance, "launcher_icon")},
            "local_addresses": {(maintenance, "launcher_icon")},
            "launcher_icon": {(maintenance, "web_app_mutation")},
        })

    def test_real_curl_connects_to_the_checked_address_whatever_the_form_of_the_name(self):
        curl, openssl = self.webicons["CURL"], shutil.which("openssl")
        # CI has both (curl in the image, openssl installed): a missing one is a failure, not a skip.
        if (openssl is None or not os.access(curl, os.X_OK)) and os.environ.get("GITHUB_ACTIONS") != "true":
            self.skipTest("curl and openssl are needed")
        names = ("rebind.test", "xn--bcher-kva.test")
        certificate, key = self.root / "server.pem", self.root / "server.key"
        subprocess.run(  # noqa: S603 - fixed arguments, private temporary files
            [openssl, "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
             "-keyout", str(key), "-out", str(certificate), "-days", "1", "-subj", "/CN=rebind.test",
             "-addext", "subjectAltName=" + ",".join(f"DNS:{name}" for name in names)],
            check=True, capture_output=True, timeout=30)
        png = make_png(32, 32)

        class Icon(BaseHTTPRequestHandler):
            timeout = 10  # also bounds the TLS handshake, done at the first read of each connection

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(png)))
                self.end_headers()
                self.wfile.write(png)

            def log_message(self, *_args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Icon)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(certificate, key)
        server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 30)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        # The names do not exist: only --resolve can reach the server. A proxy of the environment is closed.
        proxy = {name: "http://127.0.0.1:9" for name in ("https_proxy", "HTTPS_PROXY", "all_proxy", "ALL_PROXY")}
        with patch.dict(os.environ, {"CURL_CA_BUNDLE": str(certificate), "SSL_CERT_FILE": str(certificate), **proxy}):
            for name in ("rebind.test", "REBIND.Test", "rebind.test.", "xn--bcher-kva.test", "XN--BCHER-KVA.TEST."):
                with self.subTest(name=name):
                    asked = []

                    def resolve(host, port_number, asked=asked):
                        asked.append((host, port_number))
                        return ("127.0.0.1",)

                    body = self.webicons["download"](curl, f"https://{name}:{port}/icon.png", 1024, resolve)
                    self.assertEqual(body, png)
                    self.assertEqual(asked, [(name.lower().rstrip("."), port)])

    def test_only_private_addresses_and_local_names_are_local(self):
        local = self.maintenance["local_addresses"]

        def addrinfo(*addresses):
            return [(2, 1, 0, "", (address, 443)) for address in addresses]

        with patch("socket.getaddrinfo") as resolve:
            for host in ("10.0.0.7", "172.16.0.1", "172.31.255.254", "192.168.1.1", "fd00::1"):
                with self.subTest(host=host):
                    self.assertEqual(local(host, 9443), (host,))
            # Public, loopback, link-local (cloud metadata) and shared addresses; names of any other kind.
            for host in ("93.184.216.34", "172.32.0.1", "127.0.0.1", "::1", "169.254.169.254", "fe80::1",
                         "0.0.0.0", "100.64.0.1", "localhost", "nas", "example.org", "nas.lan.example.org"):  # noqa: S104 - a rejected address, not a bind
                with self.subTest(host=host):
                    self.assertEqual(local(host, 443), ())
            resolve.assert_not_called()
        for name, answers, expected in (
            ("nas.local", ("192.168.1.5",), ("192.168.1.5",)),
            ("NAS.Lan.", ("10.0.0.7", "fe80::1%eth0", "fd00::7"), ("10.0.0.7", "fd00::7")),
            ("nas.lan", ("93.184.216.34",), ()),
            ("nas.lan", ("10.0.0.7", "93.184.216.34"), ()),
            ("nas.local", ("127.0.0.1",), ()),
            ("nas.local", ("169.254.169.254",), ()),
        ):
            with self.subTest(name=name, answers=answers), \
                    patch("socket.getaddrinfo", return_value=addrinfo(*answers)):
                self.assertEqual(local(name, 443), expected)

    def test_only_the_local_server_typed_accepts_an_unverified_certificate(self):
        pinned, site = self.webicons["_pinned"], self.webicons["LocalSite"]("NAS.lan.", 9443, ("10.0.0.7",))
        options = pinned("https://nas.lan:9443/", site)[1]
        self.assertIn("--insecure", options)
        self.assertEqual(options[options.index("--resolve") + 1], "nas.lan:9443:10.0.0.7")
        for other in ("https://nas.lan/", "https://other.lan:9443/", "https://10.0.0.7:9443/",
                      "https://example.org:9443/"):
            with self.subTest(other=other):
                self.assertEqual(pinned(other, site), ("", []))
        public = pinned("https://nas.lan:9443/", lambda _host, _port: ("93.184.216.34",))[1]
        for option in ("--insecure", "--write-out"):
            self.assertNotIn(option, public)

    def test_a_local_page_follows_redirects_only_inside_its_origin(self):
        png, origin = make_png(), "https://10.0.0.7:9443"
        site = self.webicons["LocalSite"]("10.0.0.7", 9443, ("10.0.0.7",))
        favicon, valid_url = self.webicons["favicon"], self.maintenance["valid_web_url"]
        self.write_responses({
            origin + "/": origin + "/desktop/?os=ugospro#top",
            origin + "/desktop/?os=ugospro": b'<link rel="icon" href="./favicon.ico">',
            origin + "/desktop/favicon.ico": png,
        })
        self.assertEqual(favicon(str(self.fake_curl), origin + "/", valid_url, site), (".png", png))
        self.assertEqual([call[-1] for call in self.curl_calls()],
                         [origin + "/", origin + "/desktop/?os=ugospro", origin + "/desktop/favicon.ico"])
        for target in ("https://example.org/", "https://10.0.0.8:9443/", "https://10.0.0.7/",
                       "http://10.0.0.7:9443/", "https://user@10.0.0.7:9443/x"):
            with self.subTest(target=target):
                self.log.unlink()
                self.write_responses({origin + "/": target, target: b'<link rel="icon" href="/a.png">'})
                self.assertEqual(favicon(str(self.fake_curl), origin + "/", valid_url, site), ("", b""))
                self.assertEqual([call[-1] for call in self.curl_calls()], [origin + "/", origin + "/favicon.ico"])
        # A loop ends.
        self.log.unlink()
        self.write_responses({origin + "/": origin + "/"})
        self.assertEqual(favicon(str(self.fake_curl), origin + "/", valid_url, site), ("", b""))
        self.assertEqual(len(self.curl_calls()), self.webicons["MAX_REDIRECTS"] + 2)
        # A name typed with a final dot is the same origin as the target curl reports without it.
        self.log.unlink()
        named = "https://nas.local:9443"
        self.write_responses({
            named + "/": named + "/desktop/",
            named + "/desktop/": b'<link rel="icon" href="./favicon.ico">',
            named + "/desktop/favicon.ico": png,
        })
        site = self.webicons["LocalSite"]("nas.local.", 9443, ("10.0.0.7",))
        self.assertEqual(favicon(str(self.fake_curl), "https://nas.local.:9443/", valid_url, site), (".png", png))
        self.assertEqual([call[-1] for call in self.curl_calls()],
                         [named + "/", named + "/desktop/", named + "/desktop/favicon.ico"])

    def test_an_uncompressed_ipv6_server_follows_the_redirect_curl_reports_compressed(self):
        png, typed, origin = make_png(), "https://[fd00:0:0:0:0:0:0:1]:9443", "https://[fd00::1]:9443"
        host = "fd00:0:0:0:0:0:0:1"
        site = self.webicons["LocalSite"](host, 9443, (host,))
        favicon, valid_url = self.webicons["favicon"], self.maintenance["valid_web_url"]
        self.write_responses({
            origin + "/": origin + "/desktop/",
            origin + "/desktop/": b'<link rel="icon" href="./favicon.ico">',
            origin + "/desktop/favicon.ico": png,
        })
        self.assertEqual(favicon(str(self.fake_curl), typed + "/", valid_url, site), (".png", png))
        self.assertEqual([call[-1] for call in self.curl_calls()],
                         [origin + "/", origin + "/desktop/", origin + "/desktop/favicon.ico"])

    def test_a_local_server_with_a_self_signed_certificate_gives_its_icon_to_the_web_app(self):
        openssl = shutil.which("openssl")
        if (openssl is None or not os.access(self.webicons["CURL"], os.X_OK)) \
                and os.environ.get("GITHUB_ACTIONS") != "true":
            self.skipTest("curl and openssl are needed")
        certificate, key = self.root / "nas.pem", self.root / "nas.key"
        # Self-signed and for another name, as a NAS ships it.
        subprocess.run(  # noqa: S603 - fixed arguments, private temporary files
            [openssl, "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
             "-keyout", str(key), "-out", str(certificate), "-days", "1", "-subj", "/CN=nas.invalid"],
            check=True, capture_output=True, timeout=30)
        png, requests = make_png(64, 64), []
        pages = {
            "/desktop/?os=ugospro": b'<link rel="icon" href="./favicon.ico">',
            "/desktop/favicon.ico": png,
        }

        class Nas(BaseHTTPRequestHandler):
            timeout = 10

            def do_GET(self):
                requests.append((self.path, self.headers.get("Cookie"), self.headers.get("Authorization")))
                body = pages.get(self.path)
                if self.path == "/":
                    self.send_response(302)
                    self.send_header("Location", "/desktop/?os=ugospro")
                    self.send_header("Set-Cookie", "session=1")
                    body = b""
                elif body is None:
                    self.send_error(404)
                    return
                else:
                    self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Nas)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(certificate, key)
        server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 30)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        page = f"https://127.0.0.1:{server.server_address[1]}/"
        mutation = self.maintenance["web_app_mutation"]
        app_id = self.maintenance["web_app_id"](page)
        with tempfile.TemporaryDirectory() as temporary, patch.dict(mutation.__globals__, {
            "web_app_directory": lambda: Path(temporary) / "applications",
            "available": lambda path: path in {"/usr/bin/chromium", self.webicons["CURL"]},
        }), patch.dict(os.environ, {"XDG_DATA_HOME": temporary, "XDG_DATA_DIRS": temporary + "/none"}):
            directory = Path(temporary) / "applications"
            create = ["create", "--", "NAS", page, "/usr/bin/chromium"]
            # Loopback is not a local network server: generic icon and not one request.
            self.assertEqual(mutation(create), 0)
            self.assertIn("Icon=web-browser\n", (directory / app_id).read_text(encoding="utf-8"))
            self.assertEqual(requests, [])
            # Taken as one, so the test server stands for the NAS: creating again updates the icon.
            with patch.dict(mutation.__globals__, {"LOCAL_NETWORKS": (ipaddress.ip_network("127.0.0.0/8"),)}):
                self.assertEqual(mutation(create), 0)
            icon = directory / f".{app_id}.png"
            self.assertEqual(icon.read_bytes(), png)
            self.assertIn(f"Icon={icon}\n", (directory / app_id).read_text(encoding="utf-8"))
        self.assertEqual(requests, [(path, None, None) for path in
                                    ("/", "/desktop/?os=ugospro", "/desktop/favicon.ico")])

    def test_size_limits_and_invalid_images_are_rejected_silently(self):
        valid_url = self.maintenance["valid_web_url"]
        favicon = self.webicons["favicon"]
        too_big = make_png(32, 32, extra_bytes=256 * 1024 + 1)
        too_wide = make_png(1024, 1024)
        self.write_responses({
            "https://big.example/": b'<link rel="icon" href="/big.png">',
            "https://big.example/big.png": too_big,
            "https://wide.example/": b'<link rel="icon" href="/wide.png">',
            "https://wide.example/wide.png": too_wide,
            "https://html.example/": b"<html>not an image</html>",
            "https://html.example/favicon.ico": b"<html>still not an ico</html>",
        })
        for url in ("https://big.example/", "https://wide.example/", "https://html.example/"):
            with self.subTest(url=url):
                self.assertEqual(favicon(str(self.fake_curl), url, valid_url), ("", b""))

    def test_silent_failure_on_curl_error_or_missing_binary(self):
        valid_url = self.maintenance["valid_web_url"]
        favicon = self.webicons["favicon"]
        self.write_responses({
            "https://down.example/": (22, b""),
            "https://down.example/favicon.ico": (22, b""),
            "https://ok.example/": b"",
            "https://ok.example/favicon.ico": make_ico(),
        })
        self.assertEqual(favicon(str(self.fake_curl), "https://down.example/", valid_url), ("", b""))
        self.assertEqual(favicon(str(self.root / "missing-curl"), "https://ok.example/", valid_url), ("", b""))

    def assert_svg(self, expected, cases):
        for name, body in cases.items():
            with self.subTest(expected=expected, case=name):
                self.assertIs(self.webicons["_valid_svg"](make_svg(body)), expected, body[:200])

    def test_discovery_errors_never_escape(self):
        page = "https://icons.example/"
        ico = make_ico()
        self.write_responses({page: b'<link rel="icon" href="/a.ico">', page + "favicon.ico": ico})
        valid_url = self.maintenance["valid_web_url"]
        favicon = self.webicons["favicon"]
        with patch.object(self.webicons["IconLinks"], "feed", side_effect=AssertionError("boom")):
            self.assertEqual(favicon(str(self.fake_curl), page, valid_url), (".ico", ico))
        for error in (OSError, RuntimeError, ValueError):
            with self.subTest(error=error.__name__), patch.dict(
                    favicon.__globals__, {"_discover_icons": Mock(side_effect=error("boom"))}):
                self.assertEqual(favicon(str(self.fake_curl), page, valid_url), ("", b""))

    def test_a_page_that_is_not_utf8_keeps_its_declared_icons(self):
        page = "https://icons.example/"
        icon = make_svg()
        self.write_responses({
            page: '<title>Caf\u00e9</title><link rel="icon" href="/icon.svg">'.encode("latin-1"),
            page + "icon.svg": icon,
        })
        valid_url = self.maintenance["valid_web_url"]
        self.assertEqual(self.webicons["favicon"](str(self.fake_curl), page, valid_url), (".svg", icon))

    def test_bundle_script_page_icons_never_take_the_icon_of_the_domain(self):
        page = "https://icons.example/app/"
        ico = make_ico()
        self.write_responses({page: b"<title>No icon</title>", "https://icons.example/favicon.ico": ico})
        valid_url = self.maintenance["valid_web_url"]
        favicon = self.webicons["favicon"]
        self.assertEqual(favicon(str(self.fake_curl), page, self.bundle_script()["page_icons_only"]), ("", b""))
        self.assertEqual([call[-1] for call in self.curl_calls()], [page])
        self.assertEqual(favicon(str(self.fake_curl), page, valid_url), (".ico", ico))

    def test_huge_character_references_never_escape_as_errors(self):
        reference = "&#" + "1" * 5000 + ";"
        self.assert_svg(True, {"comment": f"<!-- {reference} -->"})
        self.assert_svg(False, {"text": f"<title>{reference}</title>", "attribute": f'<g id="{reference}"/>'})
        page = "https://icons.example/"
        ico = make_ico()
        self.write_responses({
            page: f'<link rel="icon" href="{reference}">'.encode(),
            page + "favicon.ico": ico,
        })
        valid_url = self.maintenance["valid_web_url"]
        favicon = self.webicons["favicon"]
        self.assertEqual(favicon(str(self.fake_curl), page, valid_url), (".ico", ico))
        with patch.dict(favicon.__globals__, {"_discover_icons": Mock(side_effect=ValueError("boom"))}):
            self.assertEqual(favicon(str(self.fake_curl), page, valid_url), ("", b""))

    def test_a_packaged_icon_must_match_its_extension(self):
        self.packaged_dir.mkdir(parents=True)
        (self.packaged_dir / "wrong.png").write_bytes(make_svg())
        self.assertIsNone(self.webicons["bundled_icon"]("wrong", self.packaged_dir))
        (self.packaged_dir / "wrong.svg").write_bytes(make_svg())
        record = self.webicons["bundled_icon"]("wrong", self.packaged_dir)
        self.assertEqual(record["source"], (self.packaged_dir / "wrong.svg").resolve().as_uri())

    def test_a_packaged_icon_that_cannot_be_opened_is_skipped(self):
        self.packaged_dir.mkdir(parents=True)
        unreadable = self.packaged_dir.resolve() / "locked.svg"
        fallback = self.packaged_dir.resolve() / "locked.png"
        unreadable.write_bytes(make_svg())
        fallback.write_bytes(make_png(64, 64))
        real_open = os.open

        def refuse(path, *args, **kwargs):
            if Path(path).name == unreadable.name:
                raise PermissionError(13, "denied")
            return real_open(path, *args, **kwargs)

        with patch.object(os, "open", refuse):
            record = self.webicons["bundled_icon"]("locked", self.packaged_dir)
        self.assertEqual(record["source"], fallback.as_uri())

    def test_reading_an_icon_leaves_no_descriptor_open(self):
        self.packaged_dir.mkdir(parents=True)
        (self.packaged_dir / "folder.svg").mkdir()
        (self.packaged_dir / "file.svg").write_bytes(make_svg())
        before = len(os.listdir("/proc/self/fd"))
        self.assertIsNone(self.webicons["bundled_icon"]("folder", self.packaged_dir))
        self.assertIsNotNone(self.webicons["bundled_icon"]("file", self.packaged_dir))
        self.assertEqual(len(os.listdir("/proc/self/fd")), before)

    def test_a_fifo_is_never_read_as_an_icon(self):
        self.packaged_dir.mkdir(parents=True)
        os.mkfifo(self.packaged_dir / "pipe.svg")
        holder = os.open(self.packaged_dir / "pipe.svg", os.O_RDWR)
        try:
            os.write(holder, make_svg())
            self.assertIsNone(self.webicons["bundled_icon"]("pipe", self.packaged_dir))
        finally:
            os.close(holder)

    def test_a_fifo_without_a_writer_does_not_block(self):
        self.packaged_dir.mkdir(parents=True)
        os.mkfifo(self.packaged_dir / "pipe.svg")
        result = []
        reader = threading.Thread(target=lambda: result.append(self.webicons["bundled_icon"]("pipe", self.packaged_dir)),
                                  daemon=True)
        reader.start()
        reader.join(5)
        blocked = reader.is_alive()
        if blocked:  # A writer lets the reader go, so that the test fails instead of hanging.
            os.close(os.open(self.packaged_dir / "pipe.svg", os.O_WRONLY | os.O_NONBLOCK))
            reader.join(5)
        self.assertFalse(blocked)
        self.assertEqual(result, [None])

    def test_svg_favicons_accept_safe_svg_and_reject_active_or_external_content(self):
        valid_url = self.maintenance["valid_web_url"]
        favicon = self.webicons["favicon"]
        plain_svg = make_svg()
        prolog_svg = (
            b"\xef\xbb\xbf<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
            b"<!-- safe icon -->\n"
            b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 32 32">'
            b'<defs><linearGradient id="g"/></defs><rect width="8" height="8" fill="url(#g)"/></svg>'
        )
        oversized_svg = make_svg("<g>" + ("a" * (256 * 1024 + 1)) + "</g>")
        self.write_responses({
            "https://plain.example/": b'<link rel="icon" type="image/svg+xml" href="/favicon.svg">',
            "https://plain.example/favicon.svg": plain_svg,
            "https://prolog.example/": b'<link rel="icon" href="/brand.svg">',
            "https://prolog.example/brand.svg": prolog_svg,
            "https://cross.example/": b'<link rel="icon" href="https://other.example/logo.svg">',
            "https://other.example/logo.svg": plain_svg,
            "https://script.example/": b'<link rel="icon" href="/bad.svg">',
            "https://script.example/bad.svg": make_svg("<script>alert(1)</script>"),
            "https://foreign.example/": b'<link rel="icon" href="/bad.svg">',
            "https://foreign.example/bad.svg": make_svg("<foreignObject><div/></foreignObject>"),
            "https://href-https.example/": b'<link rel="icon" href="/bad.svg">',
            "https://href-https.example/bad.svg": make_svg('<image href="https://other.example/x.png"/>'),
            "https://xlink-http.example/": b'<link rel="icon" href="/bad.svg">',
            "https://xlink-http.example/bad.svg": (
                b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 8 8">'
                b'<image xlink:href="http://other.example/x.png"/></svg>'
            ),
            "https://href-file.example/": b'<link rel="icon" href="/bad.svg">',
            "https://href-file.example/bad.svg": make_svg('<image href="file:///etc/passwd"/>'),
            "https://href-entity.example/": b'<link rel="icon" href="/bad.svg">',
            "https://href-entity.example/bad.svg": make_svg('<image href="&#104;ttps://other.example/x.png"/>'),
            "https://entity.example/": b'<link rel="icon" href="/bad.svg">',
            "https://entity.example/bad.svg": (
                b'<!DOCTYPE svg [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
                b'<svg xmlns="http://www.w3.org/2000/svg">&xxe;</svg>'
            ),
            "https://html-svg.example/": b'<link rel="icon" href="/bad.svg">',
            "https://html-svg.example/bad.svg": b"<html><body><svg/></body></html>",
            "https://big-svg.example/": b'<link rel="icon" href="/big.svg">',
            "https://big-svg.example/big.svg": oversized_svg,
        })

        for url, expected in (("https://plain.example/", plain_svg), ("https://prolog.example/", prolog_svg)):
            with self.subTest(valid_svg=url):
                self.assertEqual(favicon(str(self.fake_curl), url, valid_url), (".svg", expected))

        for rejected in (
            "https://cross.example/", "https://script.example/", "https://foreign.example/",
            "https://href-https.example/", "https://xlink-http.example/", "https://href-file.example/",
            "https://href-entity.example/", "https://entity.example/", "https://html-svg.example/",
            "https://big-svg.example/",
        ):
            with self.subTest(rejected_svg=rejected):
                self.assertEqual(favicon(str(self.fake_curl), rejected, valid_url), ("", b""))
        self.assertNotIn("https://other.example/logo.svg", [argv[-1] for argv in self.curl_calls()])

    def test_direct_image_url_fetches_image_directly_without_html_lookup(self):
        valid_url = self.maintenance["valid_web_url"]
        favicon = self.webicons["favicon"]
        png = make_png(128, 128)
        direct_png = "https://icons.example/games/icon/app.png"
        bad_svg = "https://icons.example/games/icon/bad.svg"
        self.write_responses({
            direct_png: png,
            bad_svg: make_svg("<script>alert(1)</script>"),
        })
        self.assertEqual(favicon(str(self.fake_curl), direct_png, valid_url), (".png", png))
        self.assertEqual([argv[-1] for argv in self.curl_calls()], [direct_png])

        # Direct URLs still apply HTTPS validation and image safety checks.
        self.assertEqual(favicon(str(self.fake_curl), "http://icons.example/games/icon/app.png", valid_url),
                         ("", b""))
        self.assertEqual(favicon(str(self.fake_curl), bad_svg, valid_url), ("", b""))

    def test_menu_and_maintenance_never_request_icons_over_the_network(self):
        # Only packaged icons: no subcommand, cache or QML runner fetches icons by itself.
        for name in ("cached_favicon", "resolve_icons", "cache_directory", "cache_key"):
            self.assertNotIn(name, self.webicons)
        for name in ("fetch_web_icons", "cached_web_icons", "ICON_GROUPS"):
            self.assertNotIn(name, self.maintenance)
        urls = self.maintenance["ALL_WEB_ICON_URLS"]
        self.write_responses({})
        main = self.maintenance["main"]
        with (
            patch.object(sys.modules["webicons"], "BUNDLED_DIR", ROOT / "shell/icons/web"),
            patch.dict(main.__globals__, {"CURL": str(self.fake_curl)}),
            patch("sys.stdout", new_callable=io.StringIO),
        ):
            icons = self.maintenance["packaged_web_icons"](urls)
            for arguments in (["web-icons", "gaming"], ["web-icons", "ai"], ["web-icons"]):
                self.assertEqual(main(arguments), 2, arguments)
        self.assertEqual(self.curl_calls(), [])
        # Only the entries listed as pending are left with the generic glyph.
        listed = (ROOT / "shell/icons/web/PENDIENTES.tsv").read_text(encoding="utf-8").splitlines()
        self.assertEqual(set(icons), set(urls) - {line.split("\t")[0] for line in listed})
        for key, record in icons.items():
            self.assertTrue(record["source"].startswith("file:///"), key)

        # The capabilities probe that the menu runs: no curl, even when every program it asks for fails.
        asked = []

        def failing_run(args, *_args, **_kwargs):
            asked.append(list(args))
            raise OSError("no program may run here")

        with (
            patch.dict(main.__globals__, {"CURL": str(self.fake_curl)}),
            # The probe imports its sibling modules lazily, as the script does from its own directory.
            patch.object(sys, "path", [str(MODULE), *sys.path]),
            patch.dict(sys.modules),
            patch("subprocess.run", side_effect=failing_run),
            patch("sys.stdout", new_callable=io.StringIO) as output,
        ):
            self.assertEqual(main(["probe"]), 0)
        self.assertIsInstance(json.loads(output.getvalue()), dict)
        self.assertTrue(asked)
        # Any curl: the real one (webicons has its own default path) and the fake one of maintenance.
        programs = [Path(argv[0]).name for argv in asked]
        self.assertNotIn("curl", programs)
        self.assertNotIn(self.fake_curl.name, programs)
        # Nor the fake one run by any other way than subprocess.run (Popen, os.system).
        self.assertEqual(self.curl_calls(), [])
        # The menu and the package window have no runner that asks for icons.
        for relative in ("shell/modules/startmenu/Panel.qml", "shell/core/PackageWindow.qml"):
            source = (ROOT / relative).read_text(encoding="utf-8")
            for forbidden in ("web-icons", "webIconsRunner", "requestIconGroup", "fetchedIconGroups", "curl"):
                self.assertNotIn(forbidden, source, (relative, forbidden))

    def test_bundled_icon_file_returns_the_bytes_the_shell_would_load(self):
        self.packaged_dir.mkdir(parents=True)
        svg = make_svg()
        (self.packaged_dir / "mark.svg").write_bytes(svg)
        (self.packaged_dir / "tiny.png").write_bytes(make_png(32, 32))
        icon_file = self.webicons["bundled_icon_file"]
        self.assertEqual(icon_file("mark", self.packaged_dir), (".svg", svg))
        for entry_id in ("tiny", "missing", "../mark", "", None):
            with self.subTest(entry_id=entry_id):
                self.assertEqual(icon_file(entry_id, self.packaged_dir), ("", b""))

    def test_installing_a_catalog_web_app_uses_its_packaged_icon_and_never_runs_curl(self):
        maintenance = self.maintenance
        entries = {
            "whatsapp": "https://web.whatsapp.com",
            "corsair-hub": maintenance["CORSAIR_URL"],
            "xbox-cloud-gaming": maintenance["CLOUD_GAMES"]["xbox-cloud-gaming"],
            "geforce-now": maintenance["CLOUD_GAMES"]["geforce-now"],
        }
        self.assertEqual(maintenance["PACKAGED_LAUNCHER_ICONS"], {url: entry for entry, url in entries.items()})
        chromium = "/usr/bin/chromium"
        mutation = maintenance["web_app_mutation"]
        self.write_responses({})
        for bundle, packaged in ((ROOT / "shell/icons/web", True), (self.root / "no-bundle", False)):
            for entry_id, url in entries.items():
                with self.subTest(entry=entry_id, packaged=packaged), tempfile.TemporaryDirectory() as temporary:
                    directory = Path(temporary) / "applications"
                    environment = {"XDG_DATA_HOME": temporary, "XDG_DATA_DIRS": temporary + "/none"}
                    with (
                        patch.dict(os.environ, environment),
                        patch.object(sys.modules["webicons"], "BUNDLED_DIR", bundle),
                        patch.dict(mutation.__globals__, {
                            "web_app_directory": lambda directory=directory: directory,
                            "available": lambda path: path in {chromium, str(self.fake_curl)},
                            "CURL": str(self.fake_curl),
                            "web_app_exists": lambda _url: False,
                            "web_app_window_taken": lambda _url, _browser: False,
                        }),
                        patch("subprocess.run", side_effect=AssertionError("a catalog entry ran a program")),
                    ):
                        arguments = maintenance["web_app_command"](True, entry_id, url, required=True)
                        self.assertEqual(arguments[3:6], ["web-app", "create", "--"])
                        self.assertEqual(mutation(arguments[4:]), 0)
                        app_id = maintenance["web_app_id"](url)
                        entry = (directory / app_id).read_text(encoding="utf-8")
                        icons = [path for path in directory.iterdir() if path.name != app_id]
                        if packaged:
                            extension, data = self.webicons["bundled_icon_file"](entry_id, bundle)
                            self.assertTrue(extension)
                            self.assertEqual(icons, [directory / f".{app_id}{extension}"])
                            self.assertEqual(icons[0].read_bytes(), data)
                            self.assertIn(f"Icon={icons[0]}\n", entry)
                        else:
                            self.assertEqual(icons, [])
                            self.assertIn("Icon=web-browser\n", entry)
                        self.assertEqual(self.curl_calls(), [])
                        self.assertEqual(mutation(["remove", "--", app_id]), 0)
                        self.assertEqual(os.listdir(directory), [])

    def test_only_a_web_app_with_the_url_of_the_person_downloads_its_favicon(self):
        mutation = self.maintenance["web_app_mutation"]
        self.write_responses({})
        with tempfile.TemporaryDirectory() as temporary, patch.dict(mutation.__globals__, {
            "web_app_directory": lambda: Path(temporary) / "applications",
            "available": lambda path: path in {"/usr/bin/chromium", str(self.fake_curl)},
            "CURL": str(self.fake_curl),
            "valid_favicon_url": lambda _url: True,
            "public_addresses": lambda _host, _port: ("93.184.216.34",),
        }), patch.dict(os.environ, {"XDG_DATA_HOME": temporary, "XDG_DATA_DIRS": temporary + "/none"}):
            self.assertEqual(mutation(["create", "--", "Mine", "https://mine.example/", "/usr/bin/chromium"]), 0)
        # The page first, then the icon of the domain, which the empty answers did not give.
        self.assertEqual([call[-1] for call in self.curl_calls()],
                         ["https://mine.example/", "https://mine.example/favicon.ico"])

    def test_a_large_page_keeps_its_declared_icon(self):
        page, png = "https://large.example/", make_png()
        self.write_responses({page: b'<link rel="icon" href="/a.png">' + b" " * (600 * 1024), page + "a.png": png})
        favicon = self.webicons["favicon"]
        self.assertEqual(favicon(str(self.fake_curl), page, self.maintenance["valid_web_url"]), (".png", png))

    def test_creating_again_a_web_app_left_without_icon_retries_it(self):
        mutation = self.maintenance["web_app_mutation"]
        command = self.maintenance["web_app_command"]
        page, png = "https://mine.example/", make_png()
        app_id = self.maintenance["web_app_id"](page)
        self.write_responses({})
        with tempfile.TemporaryDirectory() as temporary, patch.dict(mutation.__globals__, {
            "web_app_directory": lambda: Path(temporary) / "applications",
            "available": lambda path: path in {"/usr/bin/chromium", str(self.fake_curl)},
            "CURL": str(self.fake_curl),
            "valid_favicon_url": lambda _url: True,
            "public_addresses": lambda _host, _port: ("93.184.216.34",),
        }), patch.dict(os.environ, {"XDG_DATA_HOME": temporary, "XDG_DATA_DIRS": temporary + "/none"}):
            directory = Path(temporary) / "applications"
            create = ["create", "--", "Mine", page, "/usr/bin/chromium"]
            self.assertEqual(mutation(create), 0)
            saved = (directory / app_id).read_bytes()
            # Still no icon: the shortcut stays as it was.
            with patch("sys.stdout", new=io.StringIO()):
                self.assertEqual(mutation(create), 1)
            self.assertEqual((directory / app_id).read_bytes(), saved)
            self.assertEqual(os.listdir(directory), [app_id])
            self.write_responses({page: b'<link rel="icon" href="/a.png">', page + "a.png": png})
            self.assertIsNotNone(command(True, "Mine", page))
            self.assertEqual(mutation(create), 0)
            icon = directory / f".{app_id}.png"
            self.assertEqual(icon.read_bytes(), png)
            self.assertIn(f"Icon={icon}\n", (directory / app_id).read_text(encoding="utf-8"))
            self.assertEqual(sorted(os.listdir(directory)), sorted([app_id, icon.name]))
            # With its icon it is an ordinary duplicate again.
            self.assertIsNone(command(True, "Mine", page))

    def test_replacing_a_web_app_keeps_the_temporary_name_until_it_is_closed(self):
        mutation = self.maintenance["web_app_mutation"]
        real = tempfile.NamedTemporaryFile

        @contextlib.contextmanager
        def strict(*args, **kwargs):
            with real(*args, **kwargs) as entry:
                yield entry
                os.lstat(entry.name)  # Python 3.11 raises on close when the name is already gone.

        with tempfile.TemporaryDirectory() as temporary, patch.dict(mutation.__globals__, {
            "web_app_directory": lambda: Path(temporary), "available": lambda _path: True,
            "launcher_icon": Mock(side_effect=[("", b""), (".png", make_png())]),
        }), patch.dict(os.environ, {"XDG_DATA_HOME": temporary, "XDG_DATA_DIRS": temporary + "/none"}):
            create = ["create", "--", "Mine", "https://mine.example/", "/usr/bin/chromium"]
            self.assertEqual(mutation(create), 0)
            with patch("tempfile.NamedTemporaryFile", strict):
                self.assertEqual(mutation(create), 0)
            self.assertEqual(len(os.listdir(temporary)), 2)

    def test_bundle_script_takes_the_page_icons_only_for_the_corsair_hub(self):
        script = self.bundle_script()
        validators = {}

        def record(_curl, source, valid_url):
            validators[source] = valid_url
            return "", b""

        corsair = script["maintenance"].CORSAIR_URL
        with patch.object(script["webicons"], "favicon", record):
            self.assertEqual(script["best_remote"]("corsair-hub", corsair), ("", b""))
            self.assertEqual(script["best_remote"]("steam", "https://store.steampowered.com/"), ("", b""))
        self.assertIs(validators[corsair], script["page_icons_only"])
        self.assertIs(validators["https://store.steampowered.com/"], script["maintenance"].valid_web_url)
        self.assertTrue(script["page_icons_only"](corsair))
        self.assertFalse(script["page_icons_only"]("https://www.corsair.com/favicon.ico"))

    def test_url_constants_are_valid_https_and_cover_every_packaged_entry(self):
        valid_url = self.maintenance["valid_web_url"]
        self.assertEqual(self.webicons["IMAGE_EXTENSIONS"], (".png", ".ico", ".svg"))
        for name in ("CORSAIR_URL", "HEROIC_URL", "BATTLENET_URL", "STEAM_URL", "LUTRIS_URL",
                     "ROBLOX_URL", "WINE_URL", "FLATHUB_URL", "AUR_URL", "MISE_URL", "MESA_URL",
                     "LOCALSEND_URL"):
            self.assertTrue(valid_url(self.maintenance[name]), name)
        self.assertEqual(self.maintenance["HEROIC_URL"], "https://heroicgameslauncher.com/")
        self.assertEqual(self.maintenance["BATTLENET_URL"], "https://lutris.net/games/icon/battlenet.png")
        self.assertEqual(self.maintenance["MESA_URL"], "https://www.mesa3d.org/")
        self.assertEqual(self.maintenance["ALL_WEB_ICON_URLS"]["mesa"], "https://www.mesa3d.org/")
        self.assertEqual(set(self.maintenance["AI_URLS"]), set(self.maintenance["AI_TOOLS"]))
        self.assertEqual(set(self.maintenance["MESSAGING_URLS"]), {"telegram", "signal", "element", "whatsapp"})
        self.assertNotIn("dns", self.maintenance["ALL_WEB_ICON_URLS"])
        for key, url in self.maintenance["ALL_WEB_ICON_URLS"].items():
            self.assertTrue(valid_url(url), (key, url))

    def test_messaging_gaming_ai_and_install_never_fall_back_to_generic_when_icon_exists(self):
        panel = (MODULE / "Panel.qml").read_text(encoding="utf-8")
        # Messaging entries keep dedicated fallback glyphs and resolve installed, Flatpak or packaged icons.
        for name in ("telegram", "signal", "element"):
            self.assertRegex(panel, rf'messagingApp\("{name}",')
        self.assertIn('appItem("whatsapp", "startmenu.messaging_whatsapp"', panel)
        self.assertIn('"WhatsApp", "whatsapp"', panel)
        self.assertIn('webIcon(id)', panel)
        for key in ("steam", "lutris", "battlenet", "corsair-hub", "heroic", "roblox"):
            self.assertIn(f'webIcon("{key}")', panel)
        for key in ("install-flatpak", "add-flathub", "install-aur", "install-mise",
                    "mesa", "localsend", "bitwarden", "rustdesk"):
            self.assertIn(f'webIcon("{key}")', panel)

    @unittest.skipUnless(shutil.which("node"), "node requerido")
    def test_app_icon_priority_keeps_installed_desktop_icon_over_packaged_icon_and_generic(self):
        source = (ROOT / "shell/core/ApplicationService.qml").read_text(encoding="utf-8")
        app_fn = re.search(r"function appIcon\(.*?\n    \}", source, re.DOTALL)[0]
        cleaned = re.sub(r": (?:string|var|bool|real)", "", app_fn)
        system_icons = (ROOT / "shell/core/SystemIcons.js").read_text(encoding="utf-8").replace(".pragma library", "")
        script = system_icons + """
            const PackagedIcons = {resolve: (names, options) => resolve(names, {
                base: "file:///shell/icons/system/", theme: name => Quickshell.iconPath(name, true),
                themeFirst: options?.themeFirst === true, generic: options?.generic ?? "",
            })};
        """ + cleaned + """
            const Quickshell = {
                iconPath(name) {
                    const theme = {
                        "org.telegram.desktop": "file:///theme/telegram.svg",
                        "application-x-executable": "file:///theme/generic.svg",
                    };
                    return theme[name] || "";
                }
            };
            let entries = [
                {id: "org.telegram.desktop.desktop", icon: "file:///installed/telegram.png"},
                {id: "xbox.desktop", icon: "file:///installed/xbox.png"},
            ];
            const out = {
                installedBeatsFavicon: appIcon(["xbox.desktop"], ["file:///cache/xbox.png"], "application-x-executable"),
                installedMessagingBeatsTheme: appIcon(["org.telegram.desktop.desktop"], ["org.telegram.desktop", "file:///cache/tg.png"], ""),
                uninstalledUsesFavicon: appIcon(["missing.desktop"], ["", "file:///cache/claude.png"], "application-x-executable"),
                uninstalledMessagingUsesTheme: appIcon(["other.desktop"], ["org.telegram.desktop", "file:///cache/tg.png"], ""),
                offlineDedicatedGlyphReturnsEmpty: appIcon(["missing.desktop"], ["missing", ""], ""),
                offlineGenericFallback: appIcon(["missing.desktop"], ["missing", ""], "application-x-executable"),
            };
            console.log(JSON.stringify(out));
        """
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local evaluator
            [shutil.which("node"), "-e", script], text=True, capture_output=True, check=True, timeout=60,
        )
        self.assertEqual(json.loads(result.stdout), {
            "installedBeatsFavicon": "file:///installed/xbox.png",
            "installedMessagingBeatsTheme": "file:///installed/telegram.png",
            "uninstalledUsesFavicon": "file:///cache/claude.png",
            "uninstalledMessagingUsesTheme": "file:///theme/telegram.svg",
            "offlineDedicatedGlyphReturnsEmpty": "",
            "offlineGenericFallback": "file:///shell/icons/system/application-x-executable.svg",
        })


if __name__ == "__main__":
    unittest.main()
