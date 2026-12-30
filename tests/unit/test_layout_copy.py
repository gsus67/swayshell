"""The undo copy of an arrangement says which loose modules it turned off (core/LayoutCopy.qml, issue #405)."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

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
    LayoutCopy { id: unversioned; name: "unversioned" }
    LayoutCopy { id: future; name: "future" }
    LayoutCopy { id: marked; name: "marked" }

    Timer {
        interval: 600
        running: true
        onTriggered: {
            console.log("RESULT " + JSON.stringify({
                applied: applied.turnedOff, kept: kept.turnedOff, missing: missing.turnedOff,
                broken: broken.turnedOff, shape: shape.turnedOff, empty: empty.turnedOff,
                unversioned: unversioned.turnedOff, future: future.turnedOff, marked: marked.turnedOff,
                direct: applied.parse('{"version": 1, "modules": {"audio": {}}}'),
                noVersion: applied.parse('{"modules": {"audio": {}}}'), nonsense: applied.parse("null")}));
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
    # The CLI only keeps and undoes a copy of version 1 (swayshellctl's own check): any other says nothing.
    "unversioned": {"modules": {"network": {}, "audio": {}}},
    "future": {"version": 2, "modules": {"network": {}, "audio": {}}},
    # The arrangement no longer turns the network off: a marked copy names it only for its place.
    "marked": {"version": 1, "networkKept": True, "modules": {"network": {"order": 2}, "bluetooth": {}}},
}

# A copy that appears after the shell started (an arrangement applied from the terminal) and one that undo
# removes. Undo publishes resolved.json first and deletes the copy afterwards (swayshellctl), so that is the
# order here. The shell notices both through the copy's own watcher, which also sees the file created or
# deleted, because it watches the directory; publishing resolved.json plays no part in it.
LIVE = '''
import QtQuick
import Quickshell
import Quickshell.Io
import qs.core

ShellRoot {
    id: root

    readonly property string directory: Quickshell.env("XDG_STATE_HOME") + "/swayshell/"
    property var seen: ({})

    LayoutCopy { id: late; name: "late" }
    LayoutCopy { id: gone; name: "gone" }

    FileView { id: lateFile; path: root.directory + "late.json"; printErrors: false }
    FileView { id: published; path: root.directory + "resolved.json"; printErrors: false }
    Process { id: undo; command: ["/usr/bin/rm", "-f", root.directory + "gone.json"] }

    Timer {
        interval: 500
        running: true
        repeat: true
        property int step: 0
        onTriggered: {
            const steps = [
                () => { root.seen.before = { late: late.turnedOff, gone: gone.turnedOff }; },
                () => { lateFile.setText(JSON.stringify({version: 1, modules: {network: {}, bluetooth: {enabled: false}}}));
                        published.setText(JSON.stringify({step: 1})); },
                () => { root.seen.created = { late: late.turnedOff, gone: gone.turnedOff }; },
                () => { published.setText(JSON.stringify({step: 2})); undo.running = true; },
                () => { },
                () => { root.seen.undone = { late: late.turnedOff, gone: gone.turnedOff }; }
            ];
            steps[step]();
            step++;
            if (step === steps.length) {
                console.log("RESULT " + JSON.stringify(root.seen));
                Qt.quit();
            }
        }
    }
}
'''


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
        self.assertEqual(found["marked"], ["bluetooth"])
        for name in ("missing", "broken", "shape", "empty"):
            self.assertEqual(found[name], [], name)
        for name in ("unversioned", "future"):
            self.assertEqual(found[name], [], name)
        self.assertEqual(found["direct"], ["audio"])
        self.assertEqual(found["noVersion"], [])
        self.assertEqual(found["nonsense"], [])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_a_copy_made_after_startup_is_read_and_one_undone_is_forgotten(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "shell"
            root.mkdir()
            for name in ("core", "ui"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            (root.parent / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            (root.parent / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            (root / "shell.qml").write_text(LIVE, encoding="utf-8")
            state = Path(directory) / "swayshell"
            state.mkdir()
            # Only the copy that undo removes is there when the shell starts; resolved.json is not.
            (state / "gone.json").write_text(json.dumps(
                {"version": 1, "modules": {"audio": {}, "battery": {"enabled": True}}}), encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group([QS, "-p", str(root / "shell.qml"), "--no-color"], env=env, timeout=30)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        # Only what precedes the RESULT line is checked: Qt.quit() tears the engine down after it.
        checked = result.stdout.split("RESULT ", 1)[0] + result.stderr
        for error in ("ReferenceError", "TypeError", "Binding loop", "Cannot assign", "Unable to assign"):
            self.assertNotIn(error, checked)
        payload = next((line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line), None)
        self.assertIsNotNone(payload, output)
        found = json.loads(payload)
        self.assertEqual(found["before"], {"late": [], "gone": ["audio", "battery"]})
        self.assertEqual(found["created"], {"late": ["network"], "gone": ["audio", "battery"]})
        self.assertEqual(found["undone"], {"late": ["network"], "gone": []})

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
