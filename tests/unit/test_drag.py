import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
QS = shutil.which("quickshell") or shutil.which("qs")
NODE = shutil.which("node")
QML_TEST = next((str(path) for path in (
    Path(shutil.which("qmltestrunner6") or shutil.which("qmltestrunner") or "/nonexistent"),
    Path("/usr/lib/qt6/bin/qmltestrunner"), Path("/usr/lib64/qt6/bin/qmltestrunner"),
) if path.is_file()), None)

POINTER_QML = '''
import QtQuick
import QtTest
import "." as Core

TestCase {
    id: test
    name: "DragSourcePointer"
    when: windowShown
    visible: true
    width: 220; height: 60
    property int taps: 0

    QtObject {
        id: dragController
        property bool allowed: true
        property var calls: []
        property var sourceItem: null
        property bool suppressClick: false
        function press(id, item, point, wholeGroup) {
            sourceItem = item;
            calls.push([id, item === (wholeGroup ? pill : source), point.x, wholeGroup]);
        }
        function move(point) { calls.push(point.x); suppressClick = true; }
        function release(point) { sourceItem = null; calls.push(["release", point.x]); }
        function cancel(grabLost) { sourceItem = null; calls.push("cancel"); }
        function reset() { sourceItem = null; }
    }

    Item {
        id: source
        x: 20; width: 60; height: 40
        TapHandler { onTapped: if (!dragController.suppressClick) ++test.taps }
        Core.DragSource { controller: dragController; moduleId: "clock" }
    }

    Item {
        id: pill
        x: 90; width: 60; height: 40
        Item {
            id: handle
            width: 8; height: pill.height
            Core.DragSource { controller: dragController; moduleId: "audio"; groupItem: pill }
        }
    }

    function test_click_and_drag() {
        mouseClick(source, 10, 10, Qt.LeftButton);
        compare(dragController.calls, []);
        compare(taps, 1);

        // Drag across the module's edge and receive both scene positions before release.
        mousePress(source, 10, 10, Qt.LeftButton);
        mouseMove(test, 53, 10, 0, Qt.LeftButton);
        mouseMove(test, 115, 10, 0, Qt.LeftButton);
        mouseRelease(test, 125, 10, Qt.LeftButton);
        compare(dragController.calls[0], ["clock", true, 30, false]);
        verify(dragController.calls.includes(53));
        verify(dragController.calls.includes(115));
        compare(dragController.calls[dragController.calls.length - 1], ["release", 125]);
        compare(taps, 1);
    }

    function test_pill_handle_drags_the_whole_rectangle() {
        mousePress(handle, 4, 10, Qt.LeftButton);
        mouseMove(test, 110, 10, 0, Qt.LeftButton);
        mouseRelease(test, 155, 10, Qt.LeftButton);
        compare(dragController.calls[0], ["audio", true, 94, true]);
        compare(dragController.calls[dragController.calls.length - 1], ["release", 155]);
    }

    function test_disabled_handler_leaves_taps_alone() {
        dragController.allowed = false;
        mouseClick(source, 10, 10, Qt.LeftButton);
        compare(dragController.calls, []);
        compare(taps, 1);
    }

    function init() {
        dragController.allowed = true;
        dragController.calls = [];
        dragController.suppressClick = false;
        taps = 0;
    }
}
'''

QML = '''
import QtQuick
import Quickshell
import qs.core
ShellRoot {
    id: root
    property bool vertical: false
    property var runtime: ({
        bar: {dragReorder: true},
        layout: {left: [["clock"]], center: [["audio", "cpu"]], right: []},
        modules: {clock: {id: "clock"}, audio: {id: "audio"}, cpu: {id: "cpu"}}
    })
    property var moves: []
    property var log: ({})
    component Stub: Item {
        property var list: []
        property real offset: 0
        property real length: 0
        x: root.vertical ? 0 : offset
        y: root.vertical ? offset : 0
        width: root.vertical ? 26 : length
        height: root.vertical ? length : 26
        function hosts() { return list; }
    }
    component Host: Rectangle {
        property var entry
        property bool wanted: true
        property Item dragIsland
        property real offset: 0
        implicitWidth: 40
        implicitHeight: 40
        x: root.vertical ? 0 : offset
        y: root.vertical ? offset : 0
        width: root.vertical ? 22 : implicitWidth
        height: root.vertical ? implicitHeight : 22
        color: "red"
    }
    Component {
        id: temporaryHost
        Host {
            entry: ({id: "clock"})
            DragSource { controller: drag; moduleId: "clock" }
        }
    }
    Item {
        id: stage
        property real length: 600
        width: root.vertical ? 26 : length
        height: root.vertical ? length : 26
        Stub { id: leftPill; length: 48 }
        Stub { id: firstPill; offset: 246; length: 48 }
        Stub { id: secondPill; offset: 296; length: 48 }
        Host { id: clockHost; entry: ({id: "clock"}); dragIsland: leftPill }
        Host { id: audioHost; entry: ({id: "audio"}); offset: 250; dragIsland: firstPill }
        Host { id: cpuHost; entry: ({id: "cpu"}); offset: 300; dragIsland: secondPill }
        Stub { id: leftStub; length: 40; list: [clockHost] }
        Stub { id: centerStub; offset: 250; length: 90; list: [audioHost, cpuHost] }
        Stub { id: rightStub; offset: stage.length }
        BarDrag {
            id: drag
            runtime: root.runtime
            vertical: root.vertical
            sections: ({left: leftStub, center: centerStub, right: rightStub})
            onMoveRequested: args => root.moves.push(args)
        }
    }
    Timer {
        interval: 100; running: true
        onTriggered: {
            const log = root.log;
            // A click: less than 6 px of travel never becomes a drag.
            drag.press("clock", clockHost, Qt.point(10, 10));
            drag.move(Qt.point(14, 10));
            log.clickPhase = drag.phase;
            drag.release();
            log.clickSuppressed = drag.suppressClick;
            log.clickMoves = root.moves.length;
            // Unknown or malformed ids never start anything.
            drag.press("nope", clockHost, Qt.point(10, 10));
            log.unknownPhase = drag.phase;
            drag.press("--help", clockHost, Qt.point(10, 10));
            log.optionPhase = drag.phase;
            // Escape cancels: no move, the click is still swallowed until release.
            drag.press("clock", clockHost, Qt.point(10, 10));
            drag.move(Qt.point(300, 10));
            log.dragPhase = drag.phase;
            log.dragTarget = drag.target;
            drag.cancel();
            log.cancelPhase = drag.phase;
            log.cancelSuppressed = drag.suppressClick;
            drag.release();
            log.cancelMoves = root.moves.length;
            log.releaseGuard = drag.suppressClick;
            // Returning to the original slot restores the module without persisting.
            drag.press("clock", clockHost, Qt.point(10, 10));
            drag.move(Qt.point(300, 10));
            drag.move(Qt.point(20, 10));
            drag.release();
            log.ownSlot = [root.moves.length, clockHost.opacity];
            // A destination that would clip the module cannot be saved.
            stage.length = 100;
            drag.press("clock", clockHost, Qt.point(10, 10));
            drag.move(Qt.point(300, 10));
            log.clippedTarget = drag.target;
            drag.release();
            log.clippedMoves = root.moves.length;
            stage.length = 600;
            // A reload clears a live drag, including the previous release's click guard.
            drag.press("clock", clockHost, Qt.point(10, 10));
            drag.move(Qt.point(310, 10));
            root.runtime = {bar: root.runtime.bar, layout: root.runtime.layout, modules: root.runtime.modules};
            log.reload = [drag.phase, drag.suppressClick, clockHost.opacity];
            drag.release();
            log.reloadMoves = root.moves.length;
            // Switched off: nothing starts.
            root.runtime = {bar: {dragReorder: false}, layout: root.runtime.layout, modules: root.runtime.modules};
            drag.press("clock", clockHost, Qt.point(10, 10));
            log.disabledPhase = drag.phase;
            root.runtime = {bar: {dragReorder: true}, layout: root.runtime.layout, modules: root.runtime.modules};
            const item = temporaryHost.createObject(stage);
            drag.press("clock", item, Qt.point(10, 10));
            drag.move(Qt.point(310, 10));
            log.beforeDestruction = drag.phase;
            item.destroy();
            drop.start();
        }
    }
    Timer {
        id: drop
        interval: 100
        onTriggered: {
            const log = root.log;
            log.destroyed = [drag.phase, drag.suppressClick, root.moves.length];
            // On a vertical bar, reject the area beside the bar, then drop between pills.
            root.vertical = true;
            Theme.barStyle = "gotas";
            root.runtime = {bar: root.runtime.bar, layout: {left: [["clock"]], center: [["audio"], ["cpu"]], right: []},
                modules: root.runtime.modules};
            drag.press("clock", clockHost, Qt.point(10, 10));
            drag.move(Qt.point(30, 310));
            log.outsideVerticalBar = drag.target;
            drag.move(Qt.point(10, 310));
            log.dropTarget = drag.target;
            drag.release(Qt.point(10, 295));
            log.dropMoves = root.moves;
            log.afterPhase = drag.phase;
            console.log("RESULT " + JSON.stringify(log));
            checkFailure.start();
        }
    }
    Timer {
        id: checkFailure
        interval: 200
        onTriggered: {
            console.log("SAVE_ERROR " + drag.visible);
            Qt.quit();
        }
    }
}
'''

RECORDER = '''#!/bin/sh
# Test double for swayshellctl: records its argument list, one per line.
printf '%s\\n' "$@" > "$(dirname "$0")/arguments.txt"
exit "${MOVE_EXIT:-0}"
'''


@unittest.skipUnless(NODE, "node requerido")
class DragModelTests(unittest.TestCase):
    def test_node_drag_model_contract(self):
        subprocess.run(  # noqa: S603 - fixed local test, executable resolved on PATH
            [NODE, str(ROOT / "tests/unit/drag.test.js")], check=True, capture_output=True, text=True,
        )


@unittest.skipUnless(QS, "quickshell requerido para probar BarDrag")
class BarDragTests(unittest.TestCase):
    @unittest.skipUnless(QML_TEST, "qmltestrunner requerido")
    def test_drag_source_handles_qt_pointer_motion_and_keeps_taps(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("DragSource.qml", "DragModel.js"):
                shutil.copy(ROOT / "shell/core" / name, root)
            fixture = root / "tst_drag.qml"
            fixture.write_text(POINTER_QML, encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory}
            result = subprocess.run(  # noqa: S603 - resolved Qt runner and local fixture
                [QML_TEST, "-input", str(fixture)], env=env, text=True, capture_output=True, timeout=20,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_press_drag_cancel_and_persist_through_argument_list(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            core = base / "shell/core"
            core.mkdir(parents=True)
            (base / "bin").mkdir()
            for name in ("BarDrag.qml", "DragModel.js", "DragSource.qml", "I18n.qml", "Icons.qml",
                         "Resolved.js", "Theme.qml"):
                shutil.copy(ROOT / "shell/core" / name, core / name)
            (base / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            (base / "shell/ui").symlink_to(ROOT / "shell/ui", target_is_directory=True)
            (core / "qmldir").write_text(
                "module qs.core\nsingleton Theme 1.0 Theme.qml\nBarDrag 1.0 BarDrag.qml\n"
                "singleton I18n 1.0 I18n.qml\nsingleton Icons 1.0 Icons.qml\nDragSource 1.0 DragSource.qml\n")
            (base / "shell/shell.qml").write_text(QML, encoding="utf-8")
            recorder = base / "bin/swayshellctl"
            recorder.write_text(RECORDER, encoding="utf-8")
            recorder.chmod(recorder.stat().st_mode | stat.S_IXUSR)
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory, "MOVE_EXIT": "1"}
            result = subprocess.run(  # noqa: S603 - resolved quickshell, fixed local QML
                [QS, "-p", str(base / "shell/shell.qml"), "--no-color"], env=env,
                text=True, capture_output=True, timeout=20,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "is not a function"):
                self.assertNotIn(error, output)
            actual = json.loads(next(line.split("RESULT ", 1)[1]
                                     for line in output.splitlines() if "RESULT " in line))
            self.assertEqual(actual["clickPhase"], "pressed")
            self.assertFalse(actual["clickSuppressed"])
            self.assertEqual(actual["clickMoves"], 0)
            self.assertEqual(actual["unknownPhase"], "idle")
            self.assertEqual(actual["optionPhase"], "idle")
            self.assertEqual(actual["dragPhase"], "dragging")
            self.assertEqual(actual["dragTarget"]["section"], "center")
            self.assertEqual(actual["cancelPhase"], "cancelled")
            self.assertTrue(actual["cancelSuppressed"])
            self.assertEqual(actual["cancelMoves"], 0)
            self.assertTrue(actual["releaseGuard"])
            self.assertEqual(actual["ownSlot"], [0, 1])
            self.assertIsNone(actual["clippedTarget"])
            self.assertEqual(actual["clippedMoves"], 0)
            self.assertEqual(actual["reload"], ["idle", False, 1])
            self.assertEqual(actual["reloadMoves"], 0)
            self.assertEqual(actual["disabledPhase"], "idle")
            self.assertEqual(actual["beforeDestruction"], "dragging")
            self.assertEqual(actual["destroyed"], ["idle", False, 0])
            self.assertIsNone(actual["outsideVerticalBar"])
            self.assertEqual(actual["dropTarget"]["anchor"], "cpu")
            self.assertFalse(actual["dropTarget"]["newIsland"])
            expected = ["move", "clock", "center", "--before", "cpu", "--new-island"]
            self.assertEqual(actual["dropMoves"], [expected])
            self.assertEqual(actual["afterPhase"], "idle")
            self.assertIn("SAVE_ERROR true", output)
            self.assertIn("swayshell: move terminó con código 1", output)
            deadline = time.monotonic() + 3
            recorded = base / "bin/arguments.txt"
            while not recorded.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertEqual(recorded.read_text().splitlines(), expected)


if __name__ == "__main__":
    unittest.main()
