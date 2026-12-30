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
        for licence in sorted(set(re.findall(r"licenses/([\w.-]+)", credits))):
            with self.subTest(licence=licence):
                self.assertTrue((ICONS / "licenses" / licence).is_file(), f"licence {licence} is missing")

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
