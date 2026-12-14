from pathlib import Path
import os
import runpy
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib


ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / "shell/modules/startmenu"
BUNDLE = ROOT / "shell/icons/web"

# AI entries whose official icon has not been downloaded yet (run scripts/bundle-icons.py <id>).
# The ratchet below fails when an id listed here is packaged, so the list can only shrink.
AI_NOT_YET_BUNDLED = set()


def rgba_png(width, height, pixel=(10, 120, 200, 255)):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    scanline = b"\0" + bytes(pixel) * width
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(scanline * height)) + chunk(b"IEND", b""))


SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><circle cx="16" cy="16" r="14" fill="#08c"/></svg>'


class BundledIconsTests(unittest.TestCase):
    def setUp(self):
        with patch.object(sys, "path", [str(MODULE), *sys.path]):
            self.webicons = runpy.run_path(str(MODULE / "webicons.py"))
            self.maintenance = runpy.run_path(str(MODULE / "maintenance.py"))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def bundled(self):
        return sorted(BUNDLE.iterdir()) if BUNDLE.is_dir() else []

    def test_every_packaged_icon_is_svg_or_png_of_at_least_64px(self):
        detect = self.webicons["_detect_icon"]
        raster_size = self.webicons["raster_size"]
        minimum = self.webicons["MIN_RASTER_EDGE"]
        self.assertGreaterEqual(minimum, 64)
        for path in self.bundled():
            with self.subTest(icon=path.name):
                self.assertFalse(path.is_symlink())
                self.assertIn(path.suffix, (".svg", ".png"))
                self.assertRegex(path.stem, r"^[a-z0-9][a-z0-9-]*$")
                extension, data = detect(path.read_bytes())
                self.assertEqual(extension, path.suffix, "formato inválido o no permitido")
                size = raster_size(data)
                if size:
                    self.assertGreaterEqual(min(size), minimum, f"{path.name}: raster {size} menor de {minimum}px")

    def test_packaged_ids_belong_to_a_known_icon_entry(self):
        known = set(self.maintenance["ALL_WEB_ICON_URLS"])
        for path in self.bundled():
            self.assertIn(path.stem, known, path.name)

    def test_no_ai_entry_is_left_without_an_icon(self):
        ai = set(self.maintenance["AI_URLS"])
        self.assertEqual(ai, set(self.maintenance["AI_TOOLS"]))
        self.assertTrue(AI_NOT_YET_BUNDLED <= ai)
        bundled_icon = self.webicons["bundled_icon"]
        for entry_id in sorted(ai):
            record = bundled_icon(entry_id)
            if entry_id in AI_NOT_YET_BUNDLED:
                self.assertIsNone(record, f"{entry_id} ya está empaquetado: quítalo de AI_NOT_YET_BUNDLED")
            else:
                self.assertIsNotNone(record, f"{entry_id} no tiene icono en shell/icons/web")
                self.assertTrue(record["source"].startswith("file:///"))
        for entry_id in ("codex", "chatgpt"):
            self.assertIn(entry_id, ai)
            self.assertIn(entry_id, self.maintenance["ICON_GROUPS"]["ai"])

    def test_every_icon_entry_has_a_packaged_icon(self):
        entries = set(self.maintenance["ALL_WEB_ICON_URLS"])
        packaged = {path.stem for path in self.bundled()}
        self.assertEqual(entries - packaged, set(), "entradas sin icono en shell/icons/web")
        self.assertEqual(set(self.webicons["bundled_icons"](sorted(entries))), entries)

    def test_signal_icon_is_a_sharp_full_colour_raster(self):
        data = (BUNDLE / "signal.png").read_bytes()
        self.assertGreaterEqual(min(self.webicons["raster_size"](data)), 256)
        self.assertEqual(self.webicons["bundled_icon"]("signal")["tone"], "color")

    def test_custom_bundle_adds_to_the_repository_bundle(self):
        icons = self.root / "web"
        icons.mkdir()
        (icons / "signal.png").write_bytes(rgba_png(128, 128))
        packaged = self.maintenance["packaged_web_icons"](["signal", "codex"], icons)
        self.assertEqual(Path(packaged["signal"]["source"].removeprefix("file://")).parent, icons.resolve())
        self.assertEqual(Path(packaged["codex"]["source"].removeprefix("file://")).parent, BUNDLE.resolve())

    def test_bundled_icon_accepts_good_icons_and_rejects_small_or_unsafe_ones(self):
        icons = self.root / "web"
        icons.mkdir()
        (icons / "good.png").write_bytes(rgba_png(128, 128))
        (icons / "vector.svg").write_bytes(SVG)
        (icons / "tiny.png").write_bytes(rgba_png(32, 32))
        (icons / "wide.png").write_bytes(rgba_png(128, 16))
        (icons / "fake.svg").write_bytes(b"not an image")
        (icons / "evil.svg").write_bytes(b'<svg xmlns="http://www.w3.org/2000/svg"><script>x</script></svg>')
        (self.root / "outside.png").write_bytes(rgba_png(128, 128))
        os.symlink(self.root / "outside.png", icons / "link.png")
        bundled_icon = self.webicons["bundled_icon"]
        self.assertTrue(bundled_icon("good", icons)["source"].startswith("file:///"))
        self.assertTrue(bundled_icon("vector", icons)["source"].endswith("vector.svg"))
        for name in ("tiny", "wide", "fake", "evil", "link", "missing", "../outside", "UP", ""):
            self.assertIsNone(bundled_icon(name, icons), name)
        self.assertEqual(set(self.webicons["bundled_icons"](["good", "tiny", "vector"], icons)), {"good", "vector"})

    def test_runtime_uses_packaged_icons_without_network_or_cache(self):
        icons = self.root / "web"
        icons.mkdir()
        for entry_id in ("signal", "chatgpt", "codex"):
            (icons / f"{entry_id}.png").write_bytes(rgba_png(128, 128))
        log = self.root / "curl.log"
        fake_curl = self.root / "fake-curl"
        fake_curl.write_text(f"#!{sys.executable}\nfrom pathlib import Path\nPath({str(log)!r}).touch()\nraise SystemExit(22)\n",
                             encoding="utf-8")
        fake_curl.chmod(0o700)
        cache = self.root / "cache"
        cached = self.maintenance["cached_web_icons"]
        fetched = self.maintenance["fetch_web_icons"]
        with patch.dict(cached.__globals__, {"CURL": str(fake_curl)}):
            for entry_id, record in (cached(cache, icons) | fetched("ai", cache, icons)
                                     | fetched("messaging", cache, icons)).items():
                if entry_id in ("signal", "chatgpt", "codex"):
                    self.assertEqual(Path(record["source"].removeprefix("file://")).parent, icons.resolve(), entry_id)
        self.assertFalse(log.exists(), "los iconos empaquetados no deben consultar la red")
        self.assertFalse(cache.exists(), "los iconos empaquetados no deben escribir caché")

    def test_bundle_script_is_present_and_keeps_quality_bar(self):
        source = (ROOT / "scripts/bundle-icons.py").read_text(encoding="utf-8")
        self.assertIn("MIN_RASTER_EDGE", source)
        for entry_id in ("codex", "chatgpt", "signal"):
            self.assertIn(f'"{entry_id}"', source)


if __name__ == "__main__":
    unittest.main()
