import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
QS = shutil.which("quickshell") or shutil.which("qs")
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: E402,F401 - throwaway profile
from tests.unit.probe_process import run_in_group


class TaskViewTests(unittest.TestCase):
    @unittest.skipUnless(QS, "quickshell requerido para probar la vista de tareas")
    def test_quickshell_lists_windows_and_focuses_the_chosen_one(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shell = root / "shell"
            shell.mkdir()
            for name in ("core", "ui"):
                (shell / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            for name in ("themes", "i18n"):
                (root / name).symlink_to(ROOT / name, target_is_directory=True)
            (shell / "shell.qml").write_text("""
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    property var calls: []
    property int closed: 0

    QtObject {
        id: fakeTaskbar
        property var applications: ({entries: []})
        property var values: [
            {id: 7, title: "Editor", appId: "editor", workspace: "2", workspaceNumber: 2, active: true},
            {id: 5, title: "<b>Web</b>", appId: "web", workspace: "1", workspaceNumber: 1, active: false}
        ]
        function activate(item) { root.calls = root.calls.concat(item.window.id); }
        function icon(item) { return ""; }
    }

    TaskViewPanel {
        id: panel
        settings: ({})
        screen: null
        services: ({taskbar: fakeTaskbar})
        width: implicitWidth
        height: implicitHeight
        onCloseRequested: root.closed += 1
    }

    Timer {
        interval: 200
        running: true
        onTriggered: {
            const initial = panel.selectedId;
            // A refresh before any navigation must not move the selection.
            fakeTaskbar.values = [{id: 3, title: "Early", appId: "early", workspace: "0",
                                   workspaceNumber: 0, active: true}].concat(fakeTaskbar.values);
            const refreshed = panel.selectedId;
            panel.step(1);
            const next = panel.selectedId;
            panel.step(5);
            panel.activate(panel.windows.find(window => window.id === panel.selectedId));
            const order = panel.windows.map(window => window.id);
            fakeTaskbar.values = [];
            console.log("TASKVIEW " + JSON.stringify([order, initial, refreshed, next, root.calls, root.closed,
                                                     panel.windows.length, panel.selectedId]));
            Qt.quit();
        }
    }
}
""", encoding="utf-8")
            environment = dict(os.environ, QT_QPA_PLATFORM="offscreen", HOME=directory,
                               XDG_RUNTIME_DIR=directory, XDG_CONFIG_HOME=directory)
            environment.pop("WAYLAND_DISPLAY", None)
            environment.pop("SWAYSOCK", None)
            result = run_in_group([QS, "-p", str(shell / "shell.qml")], env=environment, timeout=30)
            output = result.stdout + result.stderr
            self.assertIn("TASKVIEW [[3,5,7],5,5,7,[7],1,0,0]", output)
            for error in ("TypeError", "WARN scene", "Unable to assign"):
                self.assertNotIn(error, output)
