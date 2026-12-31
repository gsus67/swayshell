import re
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
        self.assertRegex(panel, r"iconBackdrop: entry\.appIcon && !entry\.thumbnail\s*"
                                r"\? Qt\.rgba\(Theme\.text\.r, Theme\.text\.g, Theme\.text\.b, ")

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
