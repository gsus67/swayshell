"""Behaviour of the SwayFX blur probe in shell/core/WindowService.qml, run through Quickshell."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
QS = shutil.which("quickshell") or shutil.which("qs")

PROBE = re.compile(r'^\[[a-z_]+="[^"]+"\] blur disable$')
PER_WINDOW = re.compile(r"^\[con_id=\d+\] blur (enable|disable)$")
SWAYFX = json.dumps([{"success": False, "error": "No matching node."}])
PLAIN_SWAY = json.dumps([{"success": False, "parse_error": True, "error": "Unknown/invalid command 'blur'"}])
TREE = json.dumps({
    "id": 1, "app_id": None,
    "nodes": [{"id": 2, "app_id": "foot", "nodes": [{"id": 11, "app_id": "swayshell-task-manager"}]}],
    "floating_nodes": [
        {"id": 12, "app_id": "swayshell-system-information"},
        {"id": 13, "app_id": "other"},
    ],
})
NEW_TASK_MANAGER = json.dumps({"change": "new", "container": {"id": 7, "app_id": "swayshell-task-manager"}})
NEW_OTHER = json.dumps({"change": "new", "container": {"id": 8, "app_id": "foot"}})
FOCUS_TASK_MANAGER = json.dumps({"change": "focus", "container": {"id": 9, "app_id": "swayshell-task-manager"}})
EVENTS = [NEW_TASK_MANAGER, NEW_OTHER, FOCUS_TASK_MANAGER]

SCENARIOS = {
    "swayfx": {"probe": SWAYFX, "tree": TREE},
    "plain_sway": {"probe": PLAIN_SWAY, "tree": TREE},
    "invalid_json": {"probe": "not json at all", "tree": TREE},
    "empty_reply": {"probe": "", "tree": TREE},
    "empty_list": {"probe": "[]", "tree": TREE},
    "not_a_list": {"probe": json.dumps({"success": True}), "tree": TREE},
    "mixed_parse_error": {"probe": json.dumps([{"success": True}, {"parse_error": True}]), "tree": TREE},
    "swayfx_bad_tree": {"probe": SWAYFX, "tree": "{broken"},
}


@unittest.skipUnless(QS, "quickshell requerido para probar la sonda de blur")
class WindowBlurProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "shell"
            root.mkdir()
            (root.parent / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            for name in ("core", "modules", "ui"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            service = (ROOT / "shell/core/WindowService.qml").read_text(encoding="utf-8")
            # Keep the real probe logic; record swaymsg arguments and IPC commands in memory.
            service = service.replace("LocalRunner {", "ProbeRunner {")
            service = service.replace("I3IpcListener {", "ProbeListener {")
            service = service.replace("I3.dispatch(", "service.sent.push(")
            (root / "ProbeWindow.qml").write_text(service[:service.rindex("}")] + '''
    property var calls: []
    property var sent: []
    property var listener: null
    property string probeReply: ""
    property string treeReply: ""
    component ProbeListener: Item {
        property var subscriptions: []
        signal ipcEvent(var event)
        Component.onCompleted: service.listener = this
    }
    component ProbeRunner: Item {
        required property string executable
        property bool exists: true
        property bool checked: false
        property int outputLimit: 0
        signal finished(int code, string data)
        function run(args) {
            service.calls.push({executable: executable, args: args});
            finished(0, args[1] === "-t" ? service.treeReply : service.probeReply);
            return true;
        }
        Component.onCompleted: checked = true
    }
}
''', encoding="utf-8")
            (root / "shell.qml").write_text('''
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    Component { id: windows; ProbeWindow {} }
    Timer {
        interval: 20
        running: true
        onTriggered: {
            const scenarios = JSON.parse(%s);
            const events = JSON.parse(%s);
            const results = {};
            for (const name of Object.keys(scenarios)) {
                const object = windows.createObject(null, {
                    probeReply: scenarios[name].probe, treeReply: scenarios[name].tree
                });
                const startup = object.sent.slice();
                const perEvent = events.map(data => {
                    const before = object.sent.length;
                    object.listener.ipcEvent({data: data});
                    return object.sent.slice(before);
                });
                results[name] = {supported: object.blurSupported, calls: object.calls,
                                 startup: startup, perEvent: perEvent};
                object.destroy();
            }
            console.info("BLUR_RESULT " + JSON.stringify({panelBlur: Theme.panelBlur, results: results}));
            Qt.quit();
        }
    }
}
''' % (json.dumps(json.dumps(SCENARIOS)), json.dumps(json.dumps(EVENTS))), encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "XDG_RUNTIME_DIR": str(root), "XDG_CONFIG_HOME": str(root), "XDG_CACHE_HOME": str(root)}
            env.pop("WAYLAND_DISPLAY", None)
            try:
                result = subprocess.run(  # noqa: S603 - resolved Quickshell and fixed local fixture
                    [QS, "-p", str(root / "shell.qml"), "--no-color"], env=env,
                    capture_output=True, text=True, timeout=20,
                )
            except subprocess.TimeoutExpired as error:
                raise AssertionError((error.stderr or "")[-2500:]) from error
            output = result.stdout + result.stderr
            match = re.search(r"BLUR_RESULT (\{.*\})", output)
            if result.returncode != 0 or match is None:
                raise AssertionError(output[-2500:])
            cls.data = json.loads(match.group(1))
            cls.results = cls.data["results"]

    def action(self):
        return "enable" if self.data["panelBlur"] else "disable"

    def test_probe_uses_a_criteria_that_matches_nothing(self):
        for name, run in self.results.items():
            with self.subTest(name):
                first = run["calls"][0]
                self.assertEqual(first["executable"], "/usr/bin/swaymsg")
                self.assertEqual(first["args"][0], "--raw")
                self.assertEqual(len(first["args"]), 2)
                # An empty criteria ([con_id=0]) is a parse error everywhere and no criteria at all
                # would switch the blur off for every window.
                self.assertRegex(first["args"][1], PROBE)
                self.assertNotIn("con_id", first["args"][1])

    def test_swayfx_answer_enables_blur(self):
        run = self.results["swayfx"]
        self.assertTrue(run["supported"])
        # An accepted command does not mean a window exists: "No matching node" is not a parse error.
        self.assertEqual(run["perEvent"][0], ["[con_id=7] blur " + self.action()])
        self.assertEqual(run["perEvent"][1:], [[], []])

    def test_plain_sway_parse_error_keeps_blur_off(self):
        run = self.results["plain_sway"]
        self.assertFalse(run["supported"])
        self.assertEqual(len(run["calls"]), 1)
        self.assertEqual(run["startup"], [])
        self.assertEqual(run["perEvent"], [[], [], []])

    def test_a_parse_error_among_several_answers_keeps_blur_off(self):
        self.assertFalse(self.results["mixed_parse_error"]["supported"])

    def test_unusable_answers_never_enable_blur(self):
        for name in ("invalid_json", "empty_reply", "empty_list", "not_a_list"):
            with self.subTest(name):
                run = self.results[name]
                self.assertFalse(run["supported"])
                self.assertEqual(len(run["calls"]), 1)
                self.assertEqual(run["startup"], [])
                self.assertEqual(run["perEvent"], [[], [], []])

    def test_windows_opened_before_the_probe_finished_get_blur(self):
        run = self.results["swayfx"]
        self.assertEqual(run["calls"][1]["args"], ["--raw", "-t", "get_tree"])
        self.assertEqual(run["calls"][1]["executable"], "/usr/bin/swaymsg")
        self.assertEqual(sorted(run["startup"]), sorted(f"[con_id={id}] blur {self.action()}" for id in (11, 12)))
        for command in run["startup"]:
            self.assertRegex(command, PER_WINDOW)

    def test_blur_is_not_reapplied_to_windows_after_plain_sway_or_a_bad_tree(self):
        self.assertEqual(self.results["swayfx_bad_tree"]["startup"], [])
        self.assertTrue(self.results["swayfx_bad_tree"]["supported"])
        self.assertEqual(len(self.results["plain_sway"]["calls"]), 1)


if __name__ == "__main__":
    unittest.main()
