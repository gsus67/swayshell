import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))
from swayshell.config import validate_config
from swayshell.manifest import discover
from swayshell.resolve import resolve

QS = shutil.which("quickshell") or shutil.which("qs")


class TaskbarTests(unittest.TestCase):
    def test_optional_module_preserves_default_layout(self):
        modules, errors = discover(ROOT / "shell/modules", official_roots=(ROOT / "shell/modules",))
        self.assertEqual(errors, {})
        config = validate_config(json.loads((ROOT / "config/config.default.json").read_text()))
        runtime, _ = resolve(config, modules, {}, {})
        self.assertNotIn("tasks", runtime["modules"])
        original = runtime["layout"]
        config["modules"]["tasks"] = {"enabled": True}
        enabled, _ = resolve(config, modules, {}, {})
        self.assertIn("tasks", enabled["modules"])
        self.assertIn(["tasks"], enabled["layout"]["left"])
        config["modules"]["tasks"] = {"enabled": False}
        disabled, _ = resolve(config, modules, {}, {})
        self.assertEqual(disabled["layout"], original)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_widget_actions_indicators_scroll_and_service_load(self):
        data = self.probe(PROBE)
        self.assertEqual(data["actions"], [2, "viewer.desktop"])
        self.assertEqual(data["closed"], [2])
        self.assertEqual(data["pinned"], ["viewer.desktop"])
        self.assertTrue(data["active"])
        self.assertTrue(data["urgent"])
        self.assertTrue(data["plain"])
        self.assertTrue(data["scroll"])
        self.assertTrue(data["vertical"])
        self.assertEqual(data["serviceItems"], 1)
        self.assertTrue(data["empty"])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_start_menu_and_taskbar_share_pin_changes(self):
        self.assertEqual(self.probe(PREFERENCES_PROBE), {"synced": True})

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_launch_results_are_scoped_to_menu_across_hot_toggle(self):
        data = self.probe(LAUNCH_ORIGIN_PROBE, fake_launcher=True)
        self.assertEqual(data["checks"], [True] * 9)

    def probe(self, source, fake_launcher=False):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            shell = base / "shell"
            shell.mkdir()
            for name in ("core", "ui", "modules", "icons"):
                if name == "modules" and fake_launcher:
                    shutil.copytree(ROOT / "shell/modules", shell / name)
                    (shell / name / "startmenu/launch.py").write_text(
                        'import sys\nsys.exit(0 if sys.argv[1] == "/success.desktop" else 1)\n',
                        encoding="utf-8")
                else:
                    (shell / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            for name in ("themes", "i18n", "bin", "lib", "scripts"):
                (base / name).symlink_to(ROOT / name, target_is_directory=True)
            (shell / "shell.qml").write_text(source, encoding="utf-8")
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QPA_PLATFORMTHEME="generic",
                       QT_QUICK_BACKEND="software", XDG_RUNTIME_DIR=directory,
                       XDG_CACHE_HOME=directory, XDG_CONFIG_HOME=directory, XDG_STATE_HOME=directory)
            for name in ("WAYLAND_DISPLAY", "SWAYSOCK", "I3SOCK"):
                env.pop(name, None)
            result = subprocess.run([QS, "-p", str(shell / "shell.qml"), "--no-color"],
                                    env=env, text=True, capture_output=True, timeout=15)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        for error in ("ReferenceError", "TypeError", "Binding loop", "Error:"):
            self.assertNotIn(error, output)
        payload = next((line.split("TASKBAR ", 1)[1] for line in output.splitlines() if "TASKBAR " in line), None)
        self.assertIsNotNone(payload, output)
        return json.loads(payload)


PROBE = """
import QtQuick
import QtTest
import Quickshell
import qs.core
import qs.ui
import "modules/tasks" as Taskbar
ShellRoot {
    id: root
    property var actions: []
    property var closed: []
    property var pinned: []
    TestCase { id: mouse; when: false }
    PlainToolTip { id: tooltip; description: "<b>Notes</b>" }
    TaskbarService { id: actual }
    QtObject {
        id: mock
        property var items: [
            {window: {id: 2, title: "<b>Notes</b>", active: true, urgent: true}, pinned: false},
            {application: {id: "viewer.desktop", name: "Viewer"}, window: null, pinned: true},
            {window: {id: 3, title: "Other"}, pinned: false}
        ]
        function icon(item) { return ""; }
        function activate(item) { root.actions = root.actions.concat([item.window?.id ?? item.application.id]); }
        function close(item) { root.closed = root.closed.concat([item.window.id]); }
        function togglePinned(item) { root.pinned = root.pinned.concat([item.application.id]); }
    }
    Window {
        visible: true; width: 400; height: 400
        Taskbar.Widget {
            id: widget
            settings: ({"max-items": 2})
            screen: ({name: "TEST"})
            services: ({taskbar: mock})
            width: implicitWidth
            height: implicitHeight
        }
    }
    function find(parent, name) {
        if (parent.objectName === name) return parent;
        for (const child of parent.children ?? []) {
            const found = find(child, name);
            if (found) return found;
        }
        return null;
    }
    Timer {
        interval: 200; running: true
        onTriggered: {
            const first = find(widget, "taskbarItem-0");
            const second = find(widget, "taskbarItem-1");
            first.clicked();
            second.clicked();
            mouse.mouseClick(first, first.width / 2, first.height / 2, Qt.MiddleButton);
            mouse.mouseClick(second, second.width / 2, second.height / 2, Qt.RightButton);
            widget.suppressClick = true;
            first.clicked();
            mouse.mouseClick(first, first.width / 2, first.height / 2, Qt.MiddleButton);
            mouse.mouseClick(second, second.width / 2, second.height / 2, Qt.RightButton);
            const indicator = find(first, "taskbarIndicator");
            const result = {actions: root.actions, closed: root.closed, pinned: root.pinned, active: first.highlighted,
                urgent: first.urgent && indicator.color.toString() === Theme.warning.toString(),
                plain: first.description === "<b>Notes</b>" && tooltip.contentItem.text === first.description
                    && tooltip.contentItem.textFormat === Text.PlainText,
                scroll: widget.children[1].contentWidth > widget.width};
            widget.vertical = true;
            result.vertical = widget.height === 2 * Theme.controlHeight
                && widget.children[1].contentHeight > widget.height;
            actual.applications.entries = [{id: "editor.desktop", name: "Editor"}];
            actual.values = [{id: 2, appId: "editor"}];
            result.serviceItems = actual.items.length;
            mock.items = [];
            result.empty = !widget.available;
            console.log("TASKBAR " + JSON.stringify(result));
            Qt.quit();
        }
    }
}
"""

PREFERENCES_PROBE = """
import QtQuick
import Quickshell
import qs.core
import "modules/startmenu" as Start
ShellRoot {
    id: root
    property int phase: 0
    property var entry: ({id: "editor.desktop", name: "Editor", keywords: [], generic: "", path: "/unused"})
    TaskbarService { id: taskbar }
    Start.Panel {
        id: panel
        settings: ({}); screen: ({width: 800, height: 700}); services: ({taskbar})
    }
    Timer {
        interval: 100; running: true; repeat: true
        onTriggered: {
            if (root.phase === 0 && !taskbar.applications.loading) {
                taskbar.applications.entries = [root.entry];
                panel.applications.togglePinned(root.entry);
                root.phase = 1;
            } else if (root.phase === 1 && taskbar.items.length === 1
                    && panel.elevenPinned.length === 1) {
                taskbar.togglePinned(taskbar.items[0]);
                root.phase = 2;
            } else if (root.phase === 2 && !taskbar.items.length && !panel.elevenPinned.length
                    && panel.applications === taskbar.applications) {
                console.log('TASKBAR {"synced":true}');
                Qt.quit();
            }
        }
    }
    Timer {
        interval: 8000; running: true
        onTriggered: { console.error("Pin sync timed out at phase " + root.phase); Qt.quit(); }
    }
}
"""

LAUNCH_ORIGIN_PROBE = """
import QtQuick
import Quickshell
import qs.core
import "modules/startmenu" as Start
ShellRoot {
    id: root
    property int phase: 0
    property int completed: 0
    property var checks: []
    TaskbarService { id: taskbar }
    Start.Panel {
        id: panel
        visible: false
        settings: ({}); screen: ({width: 800, height: 700}); services: ({taskbar})
    }
    Connections {
        target: panel.applications
        function onLaunchFinished(success: bool, origin: var): void { root.completed++; }
    }
    function entry(success) {
        return {id: "editor.desktop", name: "Editor", keywords: [], generic: "", page: "apps",
            path: success ? "/success.desktop" : "/failure.desktop"};
    }
    function check(value) { checks = checks.concat([value]); }
    Timer {
        interval: 100; running: true; repeat: true
        onTriggered: {
            if (root.phase === 0 && !panel.applications.loading) {
                taskbar.activate({application: root.entry(false)});
                root.phase++;
            } else if (root.phase === 1 && root.completed === 1) {
                root.check(panel.localMessage === "" && !panel.closing && !panel.visible);
                taskbar.activate({application: root.entry(true)});
                root.phase++;
            } else if (root.phase === 2 && root.completed === 2) {
                root.check(panel.localMessage === "" && !panel.closing && !panel.visible);
                panel.activate(root.entry(false));
                root.phase++;
            } else if (root.phase === 3 && root.completed === 3) {
                root.check(panel.localMessage === "startmenu.launch_failed" && !panel.closing);
                panel.activate(root.entry(true));
                root.phase++;
            } else if (root.phase === 4 && root.completed === 4) {
                root.check(panel.localMessage === "" && panel.closing);
                panel.closing = false;
                panel.services = ({});
                root.phase++;
            } else if (root.phase === 5 && !panel.applications.loading) {
                root.check(panel.applications !== taskbar.applications);
                panel.activate(root.entry(false));
                root.phase++;
            } else if (root.phase === 6 && root.completed === 5) {
                root.check(panel.localMessage === "startmenu.launch_failed" && !panel.closing);
                panel.activate(root.entry(true));
                root.phase++;
            } else if (root.phase === 7 && root.completed === 6) {
                root.check(panel.localMessage === "" && panel.closing);
                panel.closing = false;
                panel.services = ({taskbar});
                root.phase++;
            } else if (root.phase === 8) {
                root.check(panel.applications === taskbar.applications);
                taskbar.activate({application: root.entry(false)});
                root.phase++;
            } else if (root.phase === 9 && root.completed === 7) {
                root.check(panel.localMessage === "" && !panel.closing);
                console.log("TASKBAR " + JSON.stringify({checks: root.checks}));
                Qt.quit();
            }
        }
    }
    Timer {
        interval: 10000; running: true
        onTriggered: { console.error("Launch probe timed out at phase " + root.phase); Qt.quit(); }
    }
}
"""
