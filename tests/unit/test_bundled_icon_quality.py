import json
import re
import runpy
import shutil
import struct
import subprocess
import sys
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

MODULE = ROOT / "shell/modules/startmenu"
BUNDLE = ROOT / "shell/icons/web"
SHAPES = {"path", "rect", "circle", "ellipse", "polygon", "polyline", "line"}
WHITE = {"#fff", "#ffffff", "white"}
# Single-colour marks that must follow the theme text colour instead of keeping their own tile.
MONOCHROME = {"chatgpt", "grok", "opencode", "hermes", "codex", "pi", "install-mise", "update-mise", "jq"}


def tag(element):
    return element.tag.rsplit("}", 1)[-1].lower()


class BundledIconQualityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.object(sys, "path", [str(MODULE), *sys.path]):
            cls.webicons = runpy.run_path(str(MODULE / "webicons.py"))
            cls.colors = runpy.run_path(str(MODULE / "icon_colors.py"))
            cls.maintenance = runpy.run_path(str(MODULE / "maintenance.py"))
        cls.files = sorted(path for path in BUNDLE.iterdir() if path.suffix in (".svg", ".png"))

    def record(self, path):
        record = self.webicons["bundled_icon"](path.stem)
        self.assertIsNotNone(record, f"{path.name} is not accepted by the runtime loader")
        return record

    def png_stats(self, path):
        data = path.read_bytes()
        width, height = struct.unpack_from(">II", data, 16)
        pixels = list(self.colors["_png_pixels"](data))
        return width * height, pixels

    def test_png_icons_have_a_shape_and_are_not_empty_white_or_flat(self):
        for path in (item for item in self.files if item.suffix == ".png"):
            with self.subTest(icon=path.name):
                total, pixels = self.png_stats(path)
                self.assertTrue(pixels, "fully transparent")
                self.assertNotEqual({(255, 255, 255)}, set(pixels), "fully white")
                if len(pixels) == total:
                    self.assertGreater(len(set(pixels)), 1, "flat single colour covering the whole icon")
                else:
                    self.assertGreater(len(pixels) / total, 0.02, "almost fully transparent")

    def test_png_greyscale_icons_are_glyphs_without_a_tile(self):
        for path in (item for item in self.files if item.suffix == ".png"):
            with self.subTest(icon=path.name):
                total, pixels = self.png_stats(path)
                if all(red == green == blue for red, green, blue in pixels):
                    # Grey-only art is inked with the theme colour, which needs a single shade and no tile.
                    self.assertIn(self.record(path)["tone"], ("dark", "light"))
                    self.assertLess(len(pixels) / total, 0.9, "monochrome tile instead of a transparent glyph")

    def test_svg_icons_use_only_what_the_runtime_renderer_supports(self):
        for path in (item for item in self.files if item.suffix == ".svg"):
            with self.subTest(icon=path.name):
                text = path.read_text(encoding="utf-8")
                if path.stem in MONOCHROME:
                    self.assertNotIn("prefers-color-scheme", text)
                root = ElementTree.fromstring(text)  # noqa: S314 - repository file validated by the loader
                tags = [tag(element) for element in root.iter()]
                if path.stem in MONOCHROME:
                    self.assertNotIn("style", tags)
                self.assertEqual(tags.count("svg"), 1, "nested svg is not rendered by Qt")
                shapes = [element for element in root.iter() if tag(element) in SHAPES]
                self.assertTrue(shapes, "no shape")
                fills = {element.get("fill", "").lower() for element in shapes}
                self.assertFalse(fills and fills <= WHITE, "all shapes are white")

    @unittest.skipUnless(shutil.which("rsvg-convert"), "rsvg-convert requerido")
    def test_browser_and_development_menu_icons_are_solid_shapes(self):
        for name in ("menu-browsers", "menu-development"):
            with self.subTest(icon=name):
                data = subprocess.run(  # noqa: S603 - resolved rsvg-convert, repository file, no shell
                    [shutil.which("rsvg-convert"), "-w", "96", "-h", "96", str(BUNDLE / f"{name}.svg")],
                    capture_output=True, check=True, timeout=60,
                ).stdout
                depth, kind, step, _, _, passes, inflated = self.colors["_png_image"](data, check_indices=False)
                self.assertEqual((depth, kind), (8, 6), "expected an RGBA raster")
                rows = self.colors["_png_rows"](step, passes, inflated)
                ink = {(x, y) for y, (_, row) in enumerate(rows) for x, alpha in enumerate(row[3::4]) if alpha > 127}
                # Pixels with ink two viewBox units around them: thin strokes have next to none.
                core = sum(all((x + dx, y + dy) in ink for dx in range(-4, 5) for dy in range(-4, 5))
                           for x, y in ink)
                self.assertGreater(core / len(ink), 0.3)

    def test_every_monochrome_icon_is_recoloured_with_the_theme(self):
        for icon in sorted(MONOCHROME):
            with self.subTest(icon=icon):
                record = self.webicons["bundled_icon"](icon)
                self.assertIsNotNone(record)
                self.assertIn(record["tone"], ("dark", "light"))

    def test_every_greyscale_icon_has_a_recolourable_tone(self):
        for path in self.files:
            with self.subTest(icon=path.name):
                record = self.record(path)
                if path.suffix == ".png":
                    _, pixels = self.png_stats(path)
                    if all(red == green == blue for red, green, blue in pixels):
                        self.assertIn(record["tone"], ("dark", "light"))
                else:
                    paints = re.findall(r'fill="(#[0-9a-fA-F]{3,6}|white|black)"', path.read_text(encoding="utf-8"))
                    plain = not re.search(r"url\(|gradient|<style", path.read_text(encoding="utf-8"), re.IGNORECASE)
                    if plain and paints and all(paint.lower() in WHITE | {"#000", "#000000", "black", "#111111", "#111"}
                                      for paint in paints):
                        self.assertIn(record["tone"], ("dark", "light"))

    @unittest.skipUnless(shutil.which("node"), "node requerido")
    def test_monochrome_icons_are_selected_as_their_single_inkable_source(self):
        source = (ROOT / "shell/ui/WebIcon.js").read_text(encoding="utf-8")
        icons = {name: self.webicons["bundled_icon"](name) for name in sorted(MONOCHROME)}
        script = source.removeprefix(".pragma library\n") + f"""
            const icons = {json.dumps(icons)};
            console.log(JSON.stringify(Object.fromEntries(Object.entries(icons).map(
                ([name, icon]) => [name, select(icon)]))));
        """
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local evaluator
            [shutil.which("node"), "-e", script], text=True, capture_output=True, check=True, timeout=60,
        )
        for name, selected in json.loads(result.stdout).items():
            with self.subTest(icon=name):
                # One alpha-only image serves both themes: the ink colour, not the file, is what flips.
                self.assertEqual(selected, icons[name])
                self.assertIn(selected["tone"], ("dark", "light"))

    def test_inkable_icons_follow_the_text_colour_of_the_theme(self):
        image = (ROOT / "shell/ui/IconImage.qml").read_text(encoding="utf-8")
        self.assertIn('layer.enabled: tone === "dark" || tone === "light"', image)
        self.assertIn("colorizationColor: image.ink", image)
        self.assertIn("ink: Theme.text", (ROOT / "shell/ui/ListRow.qml").read_text(encoding="utf-8"))
        self.assertIn("ink: caption.color", (ROOT / "shell/ui/IconButton.qml").read_text(encoding="utf-8"))
        ink = (ROOT / "shell/ui/IconInk.qml").read_text(encoding="utf-8")
        self.assertIn("contrast: -1", ink)
        self.assertIn("colorization: 1", ink)

    def test_ai_entries_use_the_packaged_icon_before_any_system_icon(self):
        panel = (MODULE / "Panel.qml").read_text(encoding="utf-8")
        match = re.search(r"function aiEntry\(.*?\n    }\n", panel, re.DOTALL)
        self.assertIsNotNone(match)
        body = match.group(0)
        self.assertRegex(body, r"\[\],\s*\[webIcon\(id\),")
        self.assertNotIn('".desktop"', body)

    @unittest.skipUnless(shutil.which("node"), "node requerido")
    def test_run_exe_rows_resolve_to_their_own_icon(self):
        panel = (MODULE / "Panel.qml").read_text(encoding="utf-8")
        app_item = re.search(r"function appItem\(.*?\n    }\n", panel, re.DOTALL)[0]
        calls = re.findall(r'appItem\("(?:run-exe|remove-run-exe)",.*?, "run-exe"\)', panel, re.DOTALL)
        self.assertEqual(len(calls), 2)
        icon = self.webicons["bundled_icon"]("run-exe")
        resolver = (ROOT / "shell/core/SystemIcons.js").read_text(encoding="utf-8")
        script = resolver.removeprefix(".pragma library\n") + app_item + f"""
            const webIcon = () => ({json.dumps(icon)});
            const item = (id, key, glyph) => ({{id, icon: glyph}});
            console.log(JSON.stringify([{", ".join(calls)}].map(entry => resolve(entry.iconNames,
                {{base: "file:///shell/icons/system/", theme: () => ""}}))));
        """
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local evaluator
            [shutil.which("node"), "-e", script], text=True, capture_output=True, check=True, timeout=60,
        )
        self.assertEqual(json.loads(result.stdout), [icon["source"]] * 2)

    def test_every_app_entry_uses_the_packaged_icon_before_theme_names_or_installed_entries(self):
        panel = (MODULE / "Panel.qml").read_text(encoding="utf-8")
        match = re.search(r"function appItem\(.*?\n    }\n", panel, re.DOTALL)
        self.assertIsNotNone(match)
        body = match.group(0)
        self.assertRegex(body, r"desktopIds: web \? \[\] : ids")
        self.assertRegex(body, r"iconNames: web \? \[web\.source, \.\.\.names")
        self.assertIn("candidate?.source", body)

    def test_ai_icons_are_distinct_and_codex_is_not_the_chatgpt_blue_icon(self):
        ai = sorted(self.maintenance["AI_URLS"])
        digests = {}
        for name in ai:
            with self.subTest(icon=name):
                matches = [path for path in self.files if path.stem == name]
                self.assertEqual(len(matches), 1, "exactly one packaged file per entry")
                digests.setdefault(sha256(matches[0].read_bytes()).hexdigest(), []).append(name)
        self.assertTrue(all(len(names) == 1 for names in digests.values()), digests)
        codex = self.webicons["bundled_icon"]("codex")
        self.assertEqual(codex["tone"], "dark")
        _, pixels = self.png_stats(BUNDLE / "codex.png")
        self.assertFalse([pixel for pixel in pixels if pixel[2] > pixel[0] + 40], "codex icon must not be blue")


if __name__ == "__main__":
    unittest.main()
