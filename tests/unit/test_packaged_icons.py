import json
import re
import runpy
import shutil
import statistics
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

SHELL = ROOT / "shell"
ICONS = SHELL / "icons"
SYSTEM = ICONS / "system"
SOURCE = (SHELL / "core/SystemIcons.js").read_text(encoding="utf-8")
PAIR = re.compile(r'"([^"]+)":\s*"([^"]+)"')
# Only the repository's own licence paths: a "licenses/" inside a URL is not a file.
LOCAL_LICENCE = re.compile(r"(?<![\w/.])licenses/([\w.-]+)")
NODE = shutil.which("node")


def luminance(rgb):
    """WCAG relative luminance of an 8-bit sRGB colour."""
    red, green, blue = (value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
                        for value in (channel / 255 for channel in rgb))
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def packaged_map():
    start = SOURCE.index("var FILES = {")
    return dict(PAIR.findall(SOURCE[start:SOURCE.index("};", start)]))


class PackagedIconsTests(unittest.TestCase):
    def test_every_referenced_icon_id_has_a_file(self):
        mapping = packaged_map()
        self.assertTrue(mapping, "SystemIcons.js has no packaged ids")
        for name, file in sorted(mapping.items()):
            with self.subTest(icon=name):
                self.assertTrue((SYSTEM / file).is_file(), f"{name} points at missing shell/icons/system/{file}")

    def test_packaged_files_are_credited_and_their_licences_ship(self):
        credits = (ICONS / "CREDITS").read_text(encoding="utf-8")
        for file in sorted(set(packaged_map().values())):
            with self.subTest(file=file):
                self.assertIn(file, credits, f"{file} is not listed in shell/icons/CREDITS")
        licences = sorted(set(LOCAL_LICENCE.findall(credits)))
        self.assertTrue(licences, "CREDITS names no local licence")
        for licence in licences:
            with self.subTest(licence=licence):
                self.assertTrue((ICONS / "licenses" / licence).is_file(), f"licence {licence} is missing")

    def test_licence_paths_are_read_from_local_references_only(self):
        text = "(https://creativecommons.org/licenses/by/3.0/), (licenses/GPL-2.0.txt) y licenses/MIT-imv.txt"
        self.assertEqual(LOCAL_LICENCE.findall(text), ["GPL-2.0.txt", "MIT-imv.txt"])

    def test_the_start_menu_backs_application_icons_with_a_theme_fill(self):
        # A dark logo such as Inkscape's needs a fill behind it on a dark panel; the logo stays as it is.
        row = (SHELL / "ui/ListRow.qml").read_text(encoding="utf-8")
        self.assertIn("property color iconBackdrop: Theme.clear", row)
        fill = row[row.index('objectName: "iconBackdrop"'):row.index("id: leadingImage")]
        self.assertIn("color: row.iconBackdrop", fill, "the fill must be painted behind the icon")
        panel = (SHELL / "modules/startmenu/Panel.qml").read_text(encoding="utf-8")
        self.assertRegex(panel, r"iconBackdrop: entry\.appIcon && !entry\.thumbnail && "
                                r"SystemIcons\.needsFill\(iconSource\)\s*"
                                r"\? Qt\.rgba\(Theme\.text\.r, Theme\.text\.g, Theme\.text\.b, ")

    def test_the_start_menu_tiles_back_dark_icons_too(self):
        tile = (SHELL / "modules/startmenu/ElevenTile.qml").read_text(encoding="utf-8")
        fill = tile[tile.index('objectName: "iconBackdrop"'):tile.index("id: image")]
        self.assertIn("anchors.fill: image", fill)
        self.assertIn("visible: image.visible && SystemIcons.needsFill(tile.imageSource)", fill)
        self.assertIn("Qt.rgba(Theme.text.r, Theme.text.g, Theme.text.b, ", fill)

    def test_the_fill_goes_to_the_near_black_packaged_icons_only(self):
        # Every packaged colour PNG is measured: a fill helps a near-black logo and dims a mid-tone one.
        # Grey-only marks are inked with the text colour instead. There is no SVG rasteriser here.
        colors = runpy.run_path(str(SHELL / "modules/startmenu/icon_colors.py"))
        start = SOURCE.index("var DARK = [")
        dark = set(re.findall(r'"([^"]+)"', SOURCE[start:SOURCE.index("];", start)]))
        medians = {}
        for path in sorted((ICONS / "web").glob("*.png")) + sorted(SYSTEM.glob("*.png")):
            data = path.read_bytes()
            if colors["classify_icon"](".png", data) == "color":
                medians[path.stem] = statistics.median(map(luminance, colors["_png_pixels"](data)))
        self.assertIn("inkscape", dark)
        for name, median in medians.items():
            with self.subTest(icon=name, median=round(median, 3)):
                if name in dark:
                    self.assertLess(median, 0.06, "a fill would dim this icon")
                else:
                    self.assertGreaterEqual(median, 0.02, "this icon vanishes on a dark panel")
        for name in ("firefox", "gimp", "kdenlive", "krita", "neovim", "wireshark"):
            with self.subTest(mid_tone=name):
                self.assertIn(name, medians)
                self.assertNotIn(name, dark)

    @unittest.skipUnless(NODE, "node requerido")
    def test_the_fill_is_chosen_by_the_icon_file_or_theme_name(self):
        sources = {
            "file:///shell/icons/web/inkscape.png": True,
            "image://icon/org.inkscape.Inkscape": True,
            "file:///usr/share/icons/hicolor/scalable/apps/org.inkscape.Inkscape.svg": True,
            "image://icon/com.obsproject.Studio": True,
            "file:///shell/icons/web/neovim.png": False,
            "image://icon/firefox": False,
            "": False,
        }
        script = SOURCE.removeprefix(".pragma library\n") + (
            f"\nconsole.log(JSON.stringify({json.dumps(list(sources))}.map(needsFill)));")
        result = subprocess.run(  # noqa: S603 - resolved node, local SystemIcons.js
            [NODE, "-e", script], check=True, capture_output=True, text=True, timeout=60)
        self.assertEqual(json.loads(result.stdout), list(sources.values()))

    def test_no_orphan_packaged_files(self):
        shipped = {path.name for path in SYSTEM.iterdir() if path.is_file()}
        self.assertEqual(shipped - set(packaged_map().values()), set(), "packaged icons nothing maps to")

    def test_resolver_has_no_network_or_cache_access(self):
        code = "\n".join(line for line in SOURCE.splitlines() if not line.lstrip().startswith("//"))
        for word in ("fetch", "XMLHttp", "Process", "cache", "Cache", "readFile"):
            self.assertNotIn(word, code, f"SystemIcons.js must resolve without {word}")

    def test_services_and_panel_use_packaged_icons(self):
        qmldir = (SHELL / "core/qmldir").read_text(encoding="utf-8")
        self.assertIn("singleton PackagedIcons 1.0 PackagedIcons.qml", qmldir)
        for relative in ("core/ApplicationService.qml", "core/WindowService.qml", "core/AudioService.qml"):
            with self.subTest(file=relative):
                self.assertIn("PackagedIcons.resolve(", (SHELL / relative).read_text(encoding="utf-8"))
        panel = (SHELL / "modules/startmenu/Panel.qml").read_text(encoding="utf-8")
        self.assertIn("themeFirst: true", panel)
        self.assertIn("entry.themeFirst === true", panel)

    def test_the_windows_vm_shortcut_icon_is_packaged(self):
        source = (SHELL / "modules/startmenu/windows_vm.py").read_text(encoding="utf-8")
        name = re.search(r"Icon=([\w.-]+)", source).group(1)
        self.assertIn(name, packaged_map(), "the shortcut would show the generic icon")

    def test_installed_applications_fall_back_to_their_icon_file(self):
        service = (SHELL / "core/ApplicationService.qml").read_text(encoding="utf-8")
        self.assertIn("[installed?.icon, installed?.iconFile, ...candidates]", service)
        # The Start menu rows carry no desktopIds, so they hand over the file themselves.
        panel = (SHELL / "modules/startmenu/Panel.qml").read_text(encoding="utf-8")
        self.assertIn("iconNames: [entry.iconFile]", panel)

    def test_only_the_singleton_asks_the_theme_for_icons(self):
        offenders = []
        for path in sorted(SHELL.rglob("*.qml")) + sorted(SHELL.rglob("*.js")):
            if path.name == "PackagedIcons.qml" or "Quickshell.iconPath(" not in path.read_text(encoding="utf-8"):
                continue
            offenders.append(str(path.relative_to(ROOT)))
        self.assertEqual(offenders, [], "use PackagedIcons.resolve instead of Quickshell.iconPath")


if __name__ == "__main__":
    unittest.main()
