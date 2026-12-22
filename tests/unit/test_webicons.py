import base64
import io
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
import zlib


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.unit import profile_env  # noqa: E402,F401 - throwaway profile
ROOT = Path(__file__).resolve().parents[2]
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
    return f'{prefix}<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">{body}</svg>'.encode("utf-8")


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
        # These tests exercise discovery and cache: hide the icons packaged in the repository.
        self.enterContext(patch.object(sys.modules["webicons"], "BUNDLED_DIR", self.root / "no-bundle"))
        self.cache = self.root / "cache" / "swayshell" / "webicons"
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
            if isinstance(value, tuple):
                code, body = value
            else:
                code, body = 0, value
            encoded[url] = {"code": code, "body": base64.b64encode(body).decode("ascii")}
        self.responses_file.write_text(json.dumps(encoded), encoding="utf-8")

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

    def test_hub_prefers_largest_eligible_manifest_icon_and_caches_both_variants(self):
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
        fetch = self.maintenance["fetch_web_icons"]
        with patch.dict(fetch.__globals__, {"CURL": str(self.fake_curl)}):
            icon = fetch("gaming", self.cache)["corsair-hub"]
        for item, expected, tone in (
            (icon, large, "color"), (icon["variants"]["dark"], black, "dark"),
            (icon["variants"]["light"], white, "light"),
        ):
            self.assertEqual(item["tone"], tone)
            self.assertEqual(Path(item["source"].removeprefix("file://")).read_bytes(), expected)
        calls = [command[-1] for command in self.curl_calls() if command[-1].startswith(base)
                 or command[-1].startswith(("https://www.corsair.com/favicon", "https://foreign.example/"))]
        self.assertCountEqual(calls, list(urls.keys())[:2] + [
            base + "assets/images/pwa-512x512.png", base + "assets/images/favicon_32_black.png",
            base + "assets/images/favicon_32_white.png",
        ])
        self.assertEqual(self.maintenance["cached_web_icons"](self.cache)["corsair-hub"], icon)

    def test_hub_falls_back_to_smaller_accepted_manifest_icon_instead_of_legacy_cache(self):
        page = self.maintenance["CORSAIR_URL"]
        base = page.removesuffix("index.html")
        small = rgba_png((8, 16, 222, 255), size=(192, 192))
        self.cache.mkdir(parents=True)
        (self.cache / (self.webicons["cache_key"](page) + ".ico")).write_bytes(make_ico())
        self.assertNotIn("corsair-hub", self.maintenance["cached_web_icons"](self.cache))
        self.write_responses({
            page: b'<link rel="manifest" href="./meta/app.webmanifest">',
            base + "meta/app.webmanifest": json.dumps({"icons": [
                {"src": "../assets/large.png", "sizes": "512x512"},
                {"src": "../assets/small.png", "sizes": "192x192", "purpose": "any"},
            ]}).encode(),
            base + "assets/large.png": make_png(512, 512, extra_bytes=self.webicons["ICON_MAX_BYTES"]),
            base + "assets/small.png": small,
        })
        resolve = self.webicons["resolve_icons"]
        results = resolve({"corsair-hub": page}, curl=str(self.fake_curl), directory=self.cache, page_only=(page,))
        self.assertEqual(results["corsair-hub"]["tone"], "color")
        self.assertEqual(Path(results["corsair-hub"]["source"].removeprefix("file://")).read_bytes(), small)
        self.assertEqual([call[-1] for call in self.curl_calls()], [
            page, base + "meta/app.webmanifest", base + "assets/large.png", base + "assets/small.png",
        ])

    def test_hub_does_not_use_domain_favicon_when_the_page_has_no_icon(self):
        page = self.maintenance["CORSAIR_URL"]
        self.write_responses({page: b"<html></html>", "https://www.corsair.com/favicon.ico": make_ico()})
        resolve = self.webicons["resolve_icons"]
        self.assertEqual(resolve({"corsair-hub": page}, curl=str(self.fake_curl), directory=self.cache,
                                 page_only=(page,)), {})
        self.assertEqual([call[-1] for call in self.curl_calls()], [page])

    @unittest.skipUnless(shutil.which("node"), "node requerido")
    def test_theme_selects_black_or_white_but_prioritizes_color(self):
        source = (ROOT / "shell/ui/WebIcon.js").read_text(encoding="utf-8")
        script = source.removeprefix(".pragma library\n") + """
            const dark = {source: 'file:///black.png', tone: 'dark'};
            const light = {source: 'file:///white.png', tone: 'light'};
            const variants = {dark, light};
            const mono = {...dark, variants};
            const color = {source: 'file:///color.png', tone: 'color', variants};
            console.log(JSON.stringify([select(mono, false), select(mono, true),
                select(color, false), select(color, true), select(dark, false)]));
        """
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local evaluator
            [shutil.which("node"), "-e", script], text=True, capture_output=True, check=True, timeout=60,
        )
        self.assertEqual([icon["source"] for icon in json.loads(result.stdout)], [
            "file:///white.png", "file:///black.png", "file:///color.png", "file:///color.png", "file:///black.png",
        ])

    def test_fake_curl_fetches_same_origin_favicon_without_browser_headers_and_caches_in_user_dir(self):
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
        cached_favicon = self.webicons["cached_favicon"]
        valid_url = self.maintenance["valid_web_url"]
        uri = cached_favicon(page, curl=str(self.fake_curl), valid_url=valid_url, directory=self.cache)
        self.assertTrue(uri.startswith("file:///"))
        cached_path = Path(uri.removeprefix("file://"))
        self.assertTrue(cached_path.is_file())
        self.assertEqual(cached_path.parent, self.cache.resolve())
        self.assertEqual(cached_path.read_bytes(), png)
        self.assertEqual(stat.S_IMODE(cached_path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.cache.stat().st_mode), 0o700)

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

        # Second call uses the user cache and never runs curl again.
        second = cached_favicon(page, curl=str(self.fake_curl), valid_url=valid_url, directory=self.cache)
        self.assertEqual(second, uri)
        self.assertEqual(len(self.curl_calls()), 2)

    def test_size_limits_and_invalid_images_are_rejected_silently(self):
        valid_url = self.maintenance["valid_web_url"]
        cached_favicon = self.webicons["cached_favicon"]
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
                self.assertEqual(
                    cached_favicon(url, curl=str(self.fake_curl), valid_url=valid_url, directory=self.cache),
                    "",
                )
        self.assertFalse(self.cache.exists() and any(self.cache.iterdir()))

    def test_silent_failure_on_curl_error_missing_binary_or_symlink_cache(self):
        valid_url = self.maintenance["valid_web_url"]
        cached_favicon = self.webicons["cached_favicon"]
        self.write_responses({
            "https://down.example/": (22, b""),
            "https://down.example/favicon.ico": (22, b""),
            "https://ok.example/": b"",
            "https://ok.example/favicon.ico": make_ico(),
        })
        self.assertEqual(
            cached_favicon("https://down.example/", curl=str(self.fake_curl), valid_url=valid_url, directory=self.cache),
            "",
        )
        self.assertEqual(
            cached_favicon("https://ok.example/", curl=str(self.root / "missing-curl"),
                           valid_url=valid_url, directory=self.cache),
            "",
        )
        # Refuse a symlinked cache directory silently.
        target = self.root / "real-dir"
        target.mkdir()
        linked = self.root / "linked-cache"
        linked.symlink_to(target, target_is_directory=True)
        self.assertEqual(
            cached_favicon("https://ok.example/", curl=str(self.fake_curl), valid_url=valid_url, directory=linked),
            "",
        )
        self.assertEqual(list(target.iterdir()), [])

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
        resolve_icons = self.webicons["resolve_icons"]
        with patch.object(self.webicons["IconLinks"], "feed", side_effect=AssertionError("boom")):
            self.assertEqual(favicon(str(self.fake_curl), page, valid_url), (".ico", ico))
        for error in (OSError, RuntimeError, ValueError):
            with self.subTest(error=error.__name__):
                with patch.dict(favicon.__globals__, {"_discover_icons": Mock(side_effect=error("boom"))}):
                    self.assertEqual(favicon(str(self.fake_curl), page, valid_url), ("", b""))
                with patch.dict(resolve_icons.__globals__, {"_resolve_favicon": Mock(side_effect=error("boom"))}):
                    for items in ({"a": page}, {"a": page, "b": page + "b"}):
                        self.assertEqual(resolve_icons(items, directory=self.cache), {})

    def test_a_page_that_is_not_utf8_keeps_its_declared_icons(self):
        page = "https://icons.example/"
        icon = make_svg()
        self.write_responses({
            page: '<title>Caf\u00e9</title><link rel="icon" href="/icon.svg">'.encode("latin-1"),
            page + "icon.svg": icon,
        })
        valid_url = self.maintenance["valid_web_url"]
        self.assertEqual(self.webicons["favicon"](str(self.fake_curl), page, valid_url), (".svg", icon))

    def test_page_only_never_takes_the_icon_of_the_domain(self):
        page = "https://icons.example/app/"
        ico = make_ico()
        self.write_responses({page: b"<title>No icon</title>", "https://icons.example/favicon.ico": ico})
        valid_url = self.maintenance["valid_web_url"]
        favicon = self.webicons["favicon"]
        self.assertEqual(favicon(str(self.fake_curl), page, valid_url, page_only=True), ("", b""))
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

    def test_cached_icons_are_validated_again_when_read(self):
        url = "https://icons.example/"
        cache_key = self.webicons["cache_key"]
        current = cache_key(f"v2:site:{url}")
        bad = make_svg('<image href="/usr/share/a.png"/>')
        self.cache.mkdir(parents=True)

        def lookup():
            return self.webicons["cached_favicon"](url, directory=self.cache, fetch=False)

        for name, data in (
            (f"{current}-color.svg", bad),
            (f"{cache_key(url)}.svg", bad),
            (f"{current}-color.png", make_svg()),
        ):
            with self.subTest(refused=name):
                path = self.cache / name
                path.write_bytes(data)
                self.assertEqual(lookup(), "")
                path.unlink()
        legacy = self.cache / f"{cache_key(url)}.svg"
        legacy.write_bytes(make_svg())
        self.assertEqual(lookup(), legacy.resolve().as_uri())
        legacy.unlink()
        valid = self.cache / f"{current}-color.svg"
        valid.write_bytes(make_svg())
        (self.cache / f"{current}-variant-dark.svg").write_bytes(bad)
        record = self.webicons["resolve_icons"]({"a": url}, directory=self.cache, fetch=False)["a"]
        self.assertEqual((record["source"], record["variants"]), (valid.resolve().as_uri(), {}))
        variants = {}
        for shade in ("dark", "light"):
            variant = self.cache / f"{current}-variant-{shade}.svg"
            variant.write_bytes(make_svg())
            variants[shade] = {"source": variant.resolve().as_uri(), "tone": shade}
        record = self.webicons["resolve_icons"]({"a": url}, directory=self.cache, fetch=False)["a"]
        self.assertEqual(record["variants"], variants)

    def test_a_cached_icon_keeps_the_tone_it_was_stored_with(self):
        url = "https://icons.example/"
        current = self.webicons["cache_key"](f"v2:site:{url}")
        self.cache.mkdir(parents=True)
        for tone in ("color", "dark", "light"):
            with self.subTest(tone=tone):
                path = self.cache / f"{current}-{tone}.svg"
                path.write_bytes(make_svg())
                record = self.webicons["resolve_icons"]({"a": url}, directory=self.cache, fetch=False)["a"]
                self.assertEqual((record["source"], record["tone"]), (path.resolve().as_uri(), tone))
                path.unlink()

    def test_an_icon_of_the_old_cache_gets_the_tone_of_its_pixels(self):
        url = "https://icons.example/"
        legacy = self.cache / f"{self.webicons['cache_key'](url)}.svg"
        self.cache.mkdir(parents=True)
        for paint, tone in (("#000", "dark"), ("#fff", "light"), ("blue", "color")):
            with self.subTest(tone=tone):
                legacy.write_bytes(make_svg(f'<path fill="{paint}" d="M0 0L1 1"/>'))
                record = self.webicons["resolve_icons"]({"a": url}, directory=self.cache, fetch=False)["a"]
                self.assertEqual(record, {"source": legacy.resolve().as_uri(), "tone": tone, "variants": {}})

    def test_a_cached_icon_is_read_up_to_the_size_limit(self):
        url = "https://icons.example/"
        current = self.webicons["cache_key"](f"v2:site:{url}")
        path = self.cache / f"{current}-color.png"
        self.cache.mkdir(parents=True)
        limit = 256 * 1024
        for size, expected in ((limit, path.resolve().as_uri()), (limit + 1, "")):
            with self.subTest(size=size):
                path.write_bytes(make_png().ljust(size, b"\0"))
                found = self.webicons["cached_favicon"](url, directory=self.cache, fetch=False)
                self.assertEqual(found, expected)

    def test_a_cached_icon_that_cannot_be_opened_is_skipped(self):
        url = "https://icons.example/"
        cache_key = self.webicons["cache_key"]
        self.cache.mkdir(parents=True)
        unreadable = self.cache.resolve() / f"{cache_key(f'v2:site:{url}')}-color.svg"
        legacy = self.cache.resolve() / f"{cache_key(url)}.svg"
        unreadable.write_bytes(make_svg())
        legacy.write_bytes(make_svg())
        real_open = os.open

        def refuse(path, *args, **kwargs):
            if Path(path) == unreadable:
                raise PermissionError(13, "denied")
            return real_open(path, *args, **kwargs)

        with patch.object(os, "open", refuse):
            found = self.webicons["cached_favicon"](url, directory=self.cache, fetch=False)
        self.assertEqual(found, legacy.as_uri())

    def test_a_cache_directory_of_another_user_or_open_to_all_is_not_used(self):
        url = "https://icons.example/"
        self.cache.mkdir(parents=True)
        icon = self.cache / f"{self.webicons['cache_key'](url)}.svg"
        icon.write_bytes(make_svg())

        def lookup():
            return self.webicons["cached_favicon"](url, directory=self.cache, fetch=False)

        self.cache.chmod(0o700)
        self.assertEqual(lookup(), icon.resolve().as_uri())
        self.cache.chmod(0o702)
        self.assertEqual(lookup(), "")
        self.cache.chmod(0o700)
        # Only the directory changes owner: the files in it stay ours.
        real_fstat, directory = os.fstat, self.cache.stat().st_ino

        def foreign(fd):
            info = real_fstat(fd)
            if info.st_ino != directory:
                return info
            fields = list(info)
            fields[stat.ST_UID] += 1
            return os.stat_result(fields)

        with patch.object(os, "fstat", foreign):
            self.assertEqual(lookup(), "")

    def test_a_cached_icon_of_another_user_is_not_used(self):
        url = "https://icons.example/"
        self.cache.mkdir(parents=True)
        icon = self.cache.resolve() / f"{self.webicons['cache_key'](url)}.svg"
        icon.write_bytes(make_svg())
        real_lstat = Path.lstat

        def foreign(path):
            info = real_lstat(path)
            if path != icon:
                return info
            fields = list(info)
            fields[stat.ST_UID] += 1
            return os.stat_result(fields)

        with patch.object(Path, "lstat", foreign):
            self.assertEqual(self.webicons["cached_favicon"](url, directory=self.cache, fetch=False), "")
        self.assertEqual(self.webicons["cached_favicon"](url, directory=self.cache, fetch=False), icon.as_uri())

    def test_a_packaged_icon_must_match_its_extension(self):
        self.cache.mkdir(parents=True)
        (self.cache / "wrong.png").write_bytes(make_svg())
        self.assertIsNone(self.webicons["bundled_icon"]("wrong", self.cache))
        (self.cache / "wrong.svg").write_bytes(make_svg())
        record = self.webicons["bundled_icon"]("wrong", self.cache)
        self.assertEqual(record["source"], (self.cache / "wrong.svg").resolve().as_uri())

    def test_reading_an_icon_leaves_no_descriptor_open(self):
        self.cache.mkdir(parents=True)
        (self.cache / "folder.svg").mkdir()
        (self.cache / "file.svg").write_bytes(make_svg())
        before = len(os.listdir("/proc/self/fd"))
        self.assertIsNone(self.webicons["bundled_icon"]("folder", self.cache))
        self.assertIsNotNone(self.webicons["bundled_icon"]("file", self.cache))
        self.assertEqual(len(os.listdir("/proc/self/fd")), before)

    def test_a_fifo_is_never_read_as_an_icon(self):
        self.cache.mkdir(parents=True)
        os.mkfifo(self.cache / "pipe.svg")
        holder = os.open(self.cache / "pipe.svg", os.O_RDWR)
        try:
            os.write(holder, make_svg())
            self.assertIsNone(self.webicons["bundled_icon"]("pipe", self.cache))
        finally:
            os.close(holder)

    def test_a_fifo_without_a_writer_does_not_block(self):
        self.cache.mkdir(parents=True)
        os.mkfifo(self.cache / "pipe.svg")
        result = []
        reader = threading.Thread(target=lambda: result.append(self.webicons["bundled_icon"]("pipe", self.cache)),
                                  daemon=True)
        reader.start()
        reader.join(5)
        blocked = reader.is_alive()
        if blocked:  # A writer lets the reader go, so that the test fails instead of hanging.
            os.close(os.open(self.cache / "pipe.svg", os.O_WRONLY | os.O_NONBLOCK))
            reader.join(5)
        self.assertFalse(blocked)
        self.assertEqual(result, [None])

    def test_svg_favicons_accept_safe_svg_and_reject_active_or_external_content(self):
        valid_url = self.maintenance["valid_web_url"]
        cached_favicon = self.webicons["cached_favicon"]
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
                uri = cached_favicon(url, curl=str(self.fake_curl), valid_url=valid_url, directory=self.cache)
                self.assertTrue(uri.startswith("file:///") and uri.endswith(".svg"), uri)
                cached_path = Path(uri.removeprefix("file://"))
                self.assertEqual(cached_path.read_bytes(), expected)
                self.assertEqual(stat.S_IMODE(cached_path.stat().st_mode), 0o600)
                before = len(self.curl_calls())
                self.assertEqual(
                    cached_favicon(url, curl=str(self.fake_curl), valid_url=valid_url, directory=self.cache),
                    uri,
                )
                self.assertEqual(len(self.curl_calls()), before)

        for rejected in (
            "https://cross.example/", "https://script.example/", "https://foreign.example/",
            "https://href-https.example/", "https://xlink-http.example/", "https://href-file.example/",
            "https://href-entity.example/", "https://entity.example/", "https://html-svg.example/",
            "https://big-svg.example/",
        ):
            with self.subTest(rejected_svg=rejected):
                self.assertEqual(
                    cached_favicon(rejected, curl=str(self.fake_curl), valid_url=valid_url, directory=self.cache),
                    "",
                )
        self.assertNotIn("https://other.example/logo.svg", [argv[-1] for argv in self.curl_calls()])

    def test_direct_image_url_fetches_image_directly_without_html_lookup(self):
        valid_url = self.maintenance["valid_web_url"]
        cached_favicon = self.webicons["cached_favicon"]
        png = make_png(128, 128)
        direct_png = "https://icons.example/games/icon/app.png"
        bad_svg = "https://icons.example/games/icon/bad.svg"
        self.write_responses({
            direct_png: png,
            bad_svg: make_svg("<script>alert(1)</script>"),
        })
        uri = cached_favicon(direct_png, curl=str(self.fake_curl), valid_url=valid_url, directory=self.cache)
        self.assertTrue(uri.startswith("file:///") and uri.endswith(".png"), uri)
        self.assertEqual(Path(uri.removeprefix("file://")).read_bytes(), png)
        self.assertEqual([argv[-1] for argv in self.curl_calls()], [direct_png])

        # Second lookup returns the cached file without running curl again.
        self.assertEqual(
            cached_favicon(direct_png, curl=str(self.fake_curl), valid_url=valid_url, directory=self.cache),
            uri,
        )
        self.assertEqual(len(self.curl_calls()), 1)

        # Direct URLs still apply HTTPS validation and image safety checks.
        self.assertEqual(
            cached_favicon("http://icons.example/games/icon/app.png", curl=str(self.fake_curl),
                           valid_url=valid_url, directory=self.cache),
            "",
        )
        self.assertEqual(
            cached_favicon(bad_svg, curl=str(self.fake_curl), valid_url=valid_url, directory=self.cache),
            "",
        )

    def test_maintenance_web_icons_cli_fetches_allowlisted_groups_and_probe_never_hits_network(self):
        ico = make_ico()
        png = make_png(128, 128)
        responses = {}
        for group_name in self.maintenance["ICON_GROUPS"]:
            for url in self.maintenance["ICON_GROUPS"][group_name].values():
                if url.lower().endswith(self.webicons["CACHE_EXTENSIONS"]):
                    responses[url] = png
                else:
                    responses[url] = b""
                    origin_base = re.match(r"https://[^/]+", url)[0]
                    responses[origin_base + "/favicon.ico"] = ico
        hub = self.maintenance["CORSAIR_URL"]
        responses[hub] = b'<link rel="icon" href="./icon.png">'
        responses[hub.removesuffix("index.html") + "icon.png"] = png
        self.write_responses(responses)

        main = self.maintenance["main"]
        funcs = main.__globals__
        with (
            patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.root / "xdg-cache")}),
            patch.dict(funcs, {"CURL": str(self.fake_curl)}),
            patch("sys.stdout", new_callable=io.StringIO) as out,
        ):
            self.assertEqual(main(["web-icons", "unknown-group"]), 2)
            self.assertEqual(main(["web-icons", "gaming"]), 0)
            gaming = json.loads(out.getvalue())
            for key in ("xbox-cloud-gaming", "geforce-now", "corsair-hub", "heroic", "battlenet", "steam", "lutris", "roblox"):
                self.assertTrue(gaming.get(key, {}).get("source", "").startswith("file:///"), key)
            first_count = len(self.curl_calls())
            self.assertGreater(first_count, 0)

            # Second fetch for gaming is fully served from cache without calling curl.
            out.seek(0)
            out.truncate()
            self.assertEqual(main(["web-icons", "gaming"]), 0)
            self.assertEqual(json.loads(out.getvalue()), gaming)
            self.assertEqual(len(self.curl_calls()), first_count)

            # Other icon groups resolve their configured entries.
            for group_name, expected in (
                ("ai", ("antigravity", "claude", "grok", "codex", "hermes", "chatgpt", "opencode", "pi")),
                ("messaging", ("telegram", "signal", "element", "whatsapp")),
                ("drivers", ("mesa",)),
            ):
                out.seek(0)
                out.truncate()
                self.assertEqual(main(["web-icons", group_name]), 0)
                fetched = json.loads(out.getvalue())
                for key in expected:
                    self.assertTrue(fetched.get(key, {}).get("source", "").startswith("file:///"), (group_name, key))

            # Cache-only lookup returns cached icons without calling curl.
            before_cache_only = len(self.curl_calls())
            cached_all = self.maintenance["cached_web_icons"]()
            self.assertEqual(len(self.curl_calls()), before_cache_only)
            for key in ("xbox-cloud-gaming", "heroic", "battlenet", "antigravity", "claude", "chatgpt", "pi",
                        "telegram", "whatsapp", "mesa"):
                self.assertTrue(cached_all.get(key, {}).get("source", "").startswith("file:///"), key)
            self.assertEqual(main(["web-icons", "dns"]), 2)
            self.assertEqual(len(self.curl_calls()), before_cache_only)
            self.assertTrue({"public_1", "public_8"}.isdisjoint(cached_all))

        # Verify no icon files were written inside the repository.
        self.assertFalse((MODULE / "webicons").exists())

    def test_url_constants_are_valid_https_and_cover_icon_groups(self):
        valid_url = self.maintenance["valid_web_url"]
        self.assertEqual(self.webicons["CACHE_EXTENSIONS"], (".png", ".ico", ".svg"))
        for name in ("CORSAIR_URL", "HEROIC_URL", "BATTLENET_URL", "STEAM_URL", "LUTRIS_URL",
                     "ROBLOX_URL", "WINE_URL", "FLATHUB_URL", "AUR_URL", "MISE_URL", "MESA_URL",
                     "LOCALSEND_URL"):
            self.assertTrue(valid_url(self.maintenance[name]), name)
        self.assertEqual(self.maintenance["HEROIC_URL"], "https://heroicgameslauncher.com/")
        self.assertEqual(self.maintenance["BATTLENET_URL"], "https://lutris.net/games/icon/battlenet.png")
        self.assertEqual(self.maintenance["MESA_URL"], "https://www.mesa3d.org/")
        self.assertEqual(self.maintenance["ICON_GROUPS"]["drivers"], {"mesa": "https://www.mesa3d.org/"})
        self.assertEqual(set(self.maintenance["AI_URLS"]), set(self.maintenance["AI_TOOLS"]))
        self.assertEqual(set(self.maintenance["MESSAGING_URLS"]), {"telegram", "signal", "element", "whatsapp"})
        self.assertNotIn("dns", self.maintenance["ICON_GROUPS"])
        for group, urls in self.maintenance["ICON_GROUPS"].items():
            for key, url in urls.items():
                self.assertTrue(valid_url(url), (group, key, url))

    def test_messaging_gaming_ai_and_install_never_fall_back_to_generic_when_icon_exists(self):
        panel = (MODULE / "Panel.qml").read_text(encoding="utf-8")
        # Messaging entries must keep dedicated fallback glyphs and resolve installed/Flatpak/favicon icons.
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
        # Lazy first-open icon fetch must cover every app/service submenu.
        # Only the keys of iconPageGroups count: a page name elsewhere in the panel fetches nothing.
        groups = re.search(r"iconPageGroups: \(\{(.*?)\}\)", panel, re.S)[1]
        pages = {quoted or bare for quoted, bare in re.findall(r'(?:"([\w-]+)"|(\w+)):', groups)}
        for page in ("install-gaming", "ai", "remove-ai", "install-messaging", "remove-messaging",
                     "install", "development", "tools", "remove-tools", "compatibility", "drivers"):
            self.assertIn(page, pages)

    @unittest.skipUnless(shutil.which("node"), "node requerido")
    def test_app_icon_priority_keeps_installed_desktop_icon_over_cached_favicon_and_generic(self):
        source = (ROOT / "shell/core/ApplicationService.qml").read_text(encoding="utf-8")
        app_fn = re.search(r"function appIcon\(.*?\n    \}", source, re.S)[0]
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
