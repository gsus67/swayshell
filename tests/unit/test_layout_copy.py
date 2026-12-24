"""The undo copy of an arrangement says which loose modules it turned off (core/LayoutCopy.qml, issue #405)."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.probe_process import run_in_group

QS = shutil.which("quickshell") or shutil.which("qs")

FIXTURE = '''
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    LayoutCopy { id: applied; name: "applied" }
    LayoutCopy { id: kept; name: "kept" }
    LayoutCopy { id: missing; name: "missing" }
    LayoutCopy { id: broken; name: "broken" }
    LayoutCopy { id: shape; name: "shape" }
    LayoutCopy { id: empty; name: "empty" }

    Timer {
        interval: 600
        running: true
        onTriggered: {
            console.log("RESULT " + JSON.stringify({
                applied: applied.turnedOff, kept: kept.turnedOff, missing: missing.turnedOff,
                broken: broken.turnedOff, shape: shape.turnedOff, empty: empty.turnedOff,
                direct: applied.parse('{"modules": {"audio": {}}}'), nonsense: applied.parse("null")}));
            Qt.quit();
        }
    }
}
'''

COPIES = {
    # The user had the network off already (its switch is saved as off); the layout turned the others off.
    # Night light is not a status icon, so it is never listed.
    "applied": {"version": 1, "modules": {"network": {"enabled": False}, "bluetooth": {}, "audio": {"enabled": True},
                                          "nightlight": {}, "battery": {"enabled": True}}},
    # Only the place of the modules is saved: a tile with no switch was on and the layout turned it off, but
    # the layout never touches the battery, so a place saved for it says nothing about it.
    "kept": {"version": 1, "modules": {"battery": {"section": "left"}, "network": {"order": 2}}},
    "shape": {"version": 1, "modules": ["network", "audio"]},
    "empty": {"version": 1, "modules": {}},
}


class LayoutCopyTests(unittest.TestCase):
    @unittest.skipUnless(QS, "quickshell requerido")
    def test_only_the_modules_the_layout_turned_off_are_listed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "shell"
            root.mkdir()
            for name in ("core", "ui"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            (root.parent / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            (root.parent / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            (root / "shell.qml").write_text(FIXTURE, encoding="utf-8")
            state = Path(directory) / "swayshell"
            state.mkdir()
            for name, content in COPIES.items():
                (state / f"{name}.json").write_text(json.dumps(content), encoding="utf-8")
            (state / "broken.json").write_text("{not json", encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group([QS, "-p", str(root / "shell.qml"), "--no-color"], env=env, timeout=20)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        for error in ("ReferenceError", "TypeError", "Binding loop", "Cannot assign", "Unable to assign"):
            self.assertNotIn(error, output)
        payload = next((line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line), None)
        self.assertIsNotNone(payload, output)
        found = json.loads(payload)
        self.assertEqual(found["applied"], ["bluetooth", "audio", "battery"])
        self.assertEqual(found["kept"], ["network"])
        for name in ("missing", "broken", "shape", "empty"):
            self.assertEqual(found[name], [], name)
        self.assertEqual(found["direct"], ["audio"])
        self.assertEqual(found["nonsense"], [])

    def test_the_shell_hands_the_button_what_the_layout_turned_off(self):
        shell = (ROOT / "shell/shell.qml").read_text(encoding="utf-8")
        self.assertIn('LayoutCopy { id: elevenCopy; name: "eleven-layout" }', shell)
        self.assertIn('LayoutCopy { id: crystalCopy; name: "crystal-layout" }', shell)
        self.assertIn("layoutOff: elevenCopy.turnedOff.concat(crystalCopy.turnedOff)", shell)
        # The names are the files that swayshellctl keeps its undo copies in.
        control = (ROOT / "bin/swayshellctl").read_text(encoding="utf-8")
        self.assertIn('copy="eleven-layout.json"', control)
        self.assertIn('copy="crystal-layout.json"', control)


if __name__ == "__main__":
    unittest.main()
