"""The preference queue of the real ApplicationService, under an offscreen quickshell (#304)."""

import json
import os
import re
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

# The stub only records what it is asked to run; the probe decides when each request ends.
STUBS = {
    "qmldir": "module qs.core\n"
              "singleton I18n 1.0 I18n.qml\n"
              "singleton PackagedIcons 1.0 PackagedIcons.qml\n"
              "singleton Probe 1.0 Probe.qml\n"
              "singleton Theme 1.0 Theme.qml\n"
              "ScriptProcess 1.0 ScriptProcess.qml\n"
              "ApplicationService 1.0 ApplicationService.qml\n",
    "I18n.qml": 'pragma Singleton\nimport QtQuick\nQtObject {\n'
                '    property string selectedLanguage: "en"\n'
                '    function t(key) { return key; }\n}\n',
    "PackagedIcons.qml": "pragma Singleton\nimport QtQuick\nQtObject {}\n",
    "Theme.qml": "pragma Singleton\nimport QtQuick\nQtObject {\n"
                 "    property bool eleven: false\n"
                 "    property bool crystal: false\n}\n",
    "Probe.qml": "pragma Singleton\nimport QtQuick\nQtObject {\n"
                 "    property var runner: null\n"
                 "    property var events: []\n}\n",
    "ScriptProcess.qml": """import QtQuick
Item {
    id: stub
    property string script: ""
    property var arguments: []
    property bool running: false
    property string text: ""
    signal exited(int code)
    onRunningChanged: {
        if (!running)
            return;
        Probe.runner = stub;
        Probe.events.push(stub.arguments.join(" "));
    }
}
""",
}

PROBE = """
import QtQuick
import Quickshell
import qs.core
ShellRoot {
    id: root
    // What the preferences file would hold: each request answers with the state it leaves.
    property bool fileMoreOpen: false
    property int idle: 0

    function finish() {
        const runner = Probe.runner;
        const action = runner.arguments[0];
        if (action === "expand" || action === "collapse")
            fileMoreOpen = action === "expand";
        runner.text = JSON.stringify({pinned: [], recent: [], moreOpen: fileMoreOpen});
        runner.running = false;
        runner.exited(0);
    }

    ApplicationService {
        id: apps
        onLaunchFinished: (success, origin) => Probe.events.push("launchFinished " + success + " " + origin)
    }

    // One step per turn of the event loop, so deferred calls run in between.
    Timer {
        interval: 20; running: true; repeat: true
        property bool started: false
        onTriggered: {
            if (!started) {
                started = true;
                apps.preferencesEnabled = true;
                SCENARIO
                return;
            }
            if (Probe.runner.running) {
                root.idle = 0;
                root.finish();
            } else if (++root.idle > 3) {
                console.log("QUEUE " + JSON.stringify({events: Probe.events, moreOpen: apps.moreOpen,
                    pending: apps.preferenceQueue.length}));
                Qt.quit();
            }
        }
    }
}
"""

# What shell.qml does when resolved.json is first read, in its order: the theme, the runtime that loads the
# task bar, and the revision. SERVICE is the real menuApplications of shell.qml.
STARTUP_PROBE = """
import QtQuick
import Quickshell
import qs.core
ShellRoot {
    id: root
    property string loadedRevision: ""
    QtObject {
        id: taskbarLoader
        property var item: null
    }
SERVICE
    Timer {
        interval: 20; running: true
        onTriggered: {
            BEFORE
            Theme.eleven = true;
            SCENARIO
            root.loadedRevision = "1";
            report.start();
        }
    }
    // Later: the service takes its setting once the whole apply is over.
    Timer {
        id: report
        interval: 100
        onTriggered: {
            console.log("QUEUE " + JSON.stringify({events: Probe.events,
                pending: menuApplications.preferenceQueue.length}));
            Qt.quit();
        }
    }
}
"""


@unittest.skipUnless(QS, "quickshell required")
class PreferenceQueueTests(unittest.TestCase):
    def probe(self, scenario, template=PROBE):
        with tempfile.TemporaryDirectory() as directory:
            shell = Path(directory)
            core = shell / "core"
            startmenu = shell / "modules/startmenu"
            core.mkdir()
            startmenu.mkdir(parents=True)
            shutil.copyfile(ROOT / "shell/core/ApplicationService.qml", core / "ApplicationService.qml")
            for name, content in STUBS.items():
                (core / name).write_text(content, encoding="utf-8")
            (startmenu / "apps.py").write_text('print("[]")\n', encoding="utf-8")
            (shell / "shell.qml").write_text(template.replace("SCENARIO", scenario), encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            for name in ("WAYLAND_DISPLAY", "SWAYSOCK", "I3SOCK"):
                env.pop(name, None)
            result = run_in_group([QS, "-p", str(shell / "shell.qml"), "--no-color"], env=env, timeout=15)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        for error in ("ReferenceError", "TypeError", "Error:"):
            self.assertNotIn(error, output)
        payload = next((line.split("QUEUE ", 1)[1] for line in output.splitlines() if "QUEUE " in line), None)
        self.assertIsNotNone(payload, output)
        state = json.loads(payload)
        self.assertEqual(state["pending"], 0, state)
        return state

    def startup_template(self):
        source = (ROOT / "shell/shell.qml").read_text(encoding="utf-8")
        service = re.search(r"(?ms)^    ApplicationService \{\n        id: menuApplications$.*?^    \}$", source)
        self.assertIsNotNone(service)
        # The order the probe reproduces.
        order = [source.index(text) for text in (
            "Theme.themeName = candidate", "root.runtime = nextLayout;", "root.loadedRevision = candidate")]
        self.assertEqual(order, sorted(order))
        return STARTUP_PROBE.replace("SERVICE", service[0])

    def test_startup_lists_preferences_only_without_a_task_bar(self):
        template = self.startup_template().replace("BEFORE", "")
        # With a task bar, its own service lists them: the shell's one must not run a second list.
        self.assertEqual(self.probe("taskbarLoader.item = root;", template)["events"], [])
        self.assertEqual(self.probe("", template)["events"], ["list"])

    def test_a_hot_change_of_theme_and_task_bar_does_not_list_preferences_twice(self):
        template = self.startup_template().replace("BEFORE", 'root.loadedRevision = "0";')
        self.assertEqual(self.probe("taskbarLoader.item = root;", template)["events"], [])
        self.assertEqual(self.probe("", template)["events"], ["list"])

    def test_request_made_before_the_next_one_starts_waits_behind_it(self):
        # The menu is opened and closed again while the first listing is still running.
        state = self.probe("""
            apps.setMoreOpen(true);
            root.finish();
            apps.setMoreOpen(false);
        """)
        self.assertEqual(state["events"], ["list", "expand", "collapse"])
        self.assertFalse(state["moreOpen"])

    def test_late_request_goes_after_everything_already_waiting(self):
        state = self.probe("""
            apps.preference("toggle", "a");
            apps.preference("toggle", "b");
            root.finish();
            apps.preference("toggle", "c");
        """)
        self.assertEqual(state["events"], ["list", "toggle a", "toggle b", "toggle c"])

    def test_request_made_while_a_result_is_applied_waits_its_turn(self):
        state = self.probe("""
            apps.preference("toggle", "a");
            const request = () => {
                apps.preferencesChanged.disconnect(request);
                apps.preference("toggle", "b");
            };
            apps.preferencesChanged.connect(request);
            root.finish();
        """)
        self.assertEqual(state["events"], ["list", "toggle a", "toggle b"])

    def test_launch_is_reported_once_after_the_queue_is_written(self):
        state = self.probe("""
            apps.launchingOrigin = "menu";
            apps.preference("recent", "a");
            apps.launchResultPending = true;
            root.finish();
            apps.preference("toggle", "b");
        """)
        self.assertEqual(state["events"], ["list", "recent a", "toggle b", "launchFinished true menu"])


if __name__ == "__main__":
    unittest.main()
