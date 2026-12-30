import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.probe_process import run_in_group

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

REORDER_POINTER_QML = '''
import QtQuick
import QtTest
import "../../core" as Core

// Icons of 50 px in a list 150 px long inside a module that can be dragged itself.
TestCase {
    id: test
    name: "IconReorderPointer"
    when: windowShown
    visible: true
    width: 400; height: 400

    QtObject {
        id: moduleDrag
        property bool allowed: true
        property var sourceItem: null
        property int presses: 0
        function press(id, item) { ++presses; sourceItem = item; }
        function move(point) {}
        function release(point) { sourceItem = null; }
        function cancel(grabLost) { sourceItem = null; }
        function reset() { sourceItem = null; }
    }
    QtObject {
        id: mock
        property var calls: []
        function reorder(key, index) { calls.push([key, index]); }
    }
    property int clicks: 0
    property var entries: ["a", "b", "c", "d", "e"].map(key => ({key: key}))

    Item {
        id: module
        x: 100; y: 100
        width: list.vertical ? 50 : 150; height: list.vertical ? 150 : 50
        Core.DragSource { controller: moduleDrag; moduleId: "tasks" }
        Flickable {
            id: list
            property bool vertical: false
            anchors.fill: parent
            clip: true
            interactive: !reorder.allowed
            contentWidth: vertical ? width : 250
            contentHeight: vertical ? 250 : height
            IconReorder {
                id: reorder
                view: list
                entries: test.entries
                taskbar: mock
                vertical: list.vertical
                slot: 50
            }
            TouchScroll { list: reorder }
            Repeater {
                model: test.entries
                MouseArea {
                    required property int index
                    objectName: "icon-" + index
                    x: list.vertical ? 0 : reorder.place(index)
                    y: list.vertical ? reorder.place(index) : 0
                    width: 50; height: 50
                    onClicked: ++test.clicks
                }
            }
        }
    }

    function icon(index) { return findChild(list.contentItem, "icon-" + index); }
    // Presses the middle of a visible icon and moves the pointer to (x, y) of the test.
    function drag(from, x, y) {
        mousePress(module, list.vertical ? 25 : from * 50 + 25, list.vertical ? from * 50 + 25 : 25, Qt.LeftButton);
        mouseMove(test, x, y, 0, Qt.LeftButton);
        mouseMove(test, x, y, 0, Qt.LeftButton);
    }
    function release(x, y) { mouseRelease(test, x, y, Qt.LeftButton); }

    function init() {
        list.vertical = false;
        list.contentX = 0;
        list.contentY = 0;
        reorder.allowed = true;
        moduleDrag.allowed = true;
        mock.calls = [];
        moduleDrag.presses = 0;
        clicks = 0;
    }

    function test_click_stays_a_click() {
        mouseClick(module, 25, 25, Qt.LeftButton);
        compare(clicks, 1);
        compare(mock.calls, []);
        compare(reorder.dragging, false);
    }

    function test_move_without_dragging_the_module() {
        drag(0, 225, 125);
        verify(reorder.dragging);
        compare(icon(0).x, 100);
        compare(icon(1).x, 0);
        compare(icon(2).x, 50);
        release(225, 125);
        compare(mock.calls, [["a", 2]]);
        compare(moduleDrag.presses, 0);
        compare(clicks, 0);
        compare(reorder.dragging, false);
        compare(icon(0).x, 0);
    }

    function test_the_zone_is_the_limit_data() {
        return [
            {tag: "far right", from: 0, x: 399, y: 125, position: 100, call: ["a", 2], vertical: false},
            {tag: "far left", from: 2, x: 0, y: 125, position: 0, call: ["c", 0], vertical: false},
            {tag: "below the bar", from: 0, x: 175, y: 390, position: 50, call: ["a", 1], vertical: false},
            {tag: "outside the window", from: 0, x: 2000, y: -900, position: 100, call: ["a", 2], vertical: false},
            {tag: "vertical end", from: 0, x: 390, y: 399, position: 100, call: ["a", 2], vertical: true},
            {tag: "vertical start", from: 2, x: 125, y: 0, position: 0, call: ["c", 0], vertical: true},
        ];
    }
    function test_the_zone_is_the_limit(data) {
        list.vertical = data.vertical;
        drag(data.from, data.x, data.y);
        const item = icon(data.from);
        compare(data.vertical ? item.y : item.x, data.position);
        compare(data.vertical ? item.x : item.y, 0);
        release(data.x, data.y);
        compare(mock.calls, [data.call]);
        compare(moduleDrag.presses, 0);
    }

    // Scrolled: the zone is the visible part, and scrolling during the drag reaches the rest.
    function test_scrolled_list() {
        list.contentX = 100;
        drag(0, 0, 125);
        compare(icon(2).x, 100);
        release(0, 125);
        compare(mock.calls, []);
        drag(0, 399, 125);
        compare(icon(2).x, 200);
        list.contentX = 50;
        compare(icon(2).x, 150);
        release(399, 125);
        compare(mock.calls, [["c", 3]]);
    }

    // The task list is rebuilt whenever a title changes: the drag goes on.
    function test_rebuilt_and_closed() {
        const all = entries;
        drag(0, 225, 125);
        entries = all.map(entry => ({key: entry.key}));
        verify(reorder.dragging);
        compare(icon(0).x, 100);
        release(225, 125);
        compare(mock.calls, [["a", 2]]);
        mock.calls = [];
        drag(0, 225, 125);
        entries = all.slice(1);
        compare(reorder.dragging, false);
        release(225, 125);
        compare(mock.calls, []);
        entries = all;
    }

    // A finger scrolls the list: it neither moves an icon nor drags the module.
    function test_touch_scrolls_data() {
        return [{tag: "horizontal", vertical: false}, {tag: "vertical", vertical: true}];
    }
    function test_touch_scrolls(data) {
        list.vertical = data.vertical;
        const at = along => data.vertical ? [25, along] : [along, 25];
        const touch = touchEvent(module);
        touch.press(0, module, ...at(125)).commit();
        touch.move(0, module, ...at(75)).commit();
        touch.move(0, module, ...at(25)).commit();
        tryCompare(list, data.vertical ? 'contentY' : 'contentX', 100);
        compare(reorder.dragging, false);
        touch.release(0, module, ...at(25)).commit();
        compare(mock.calls, []);
        compare(moduleDrag.presses, 0);
        compare(clicks, 0);
    }

    function test_disabled() {
        reorder.allowed = false;
        moduleDrag.allowed = false;
        drag(0, 225, 125);
        compare(reorder.dragging, false);
        release(225, 125);
        compare(mock.calls, []);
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
            timeout=60,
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
            result = run_in_group([QML_TEST, "-input", str(fixture)], env=env, timeout=20)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertNotIn("Binding loop", result.stdout + result.stderr)

    @unittest.skipUnless(QML_TEST, "qmltestrunner requerido")
    def test_icon_drag_stays_in_its_area_and_never_drags_the_module(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "core").mkdir()
            (root / "modules/tasks").mkdir(parents=True)
            for name in ("DragSource.qml", "DragModel.js"):
                shutil.copy(ROOT / "shell/core" / name, root / "core")
            for name in ("IconReorder.qml", "TouchScroll.qml"):
                shutil.copy(ROOT / "shell/modules/tasks" / name, root / "modules/tasks")
            fixture = root / "modules/tasks/tst_reorder.qml"
            fixture.write_text(REORDER_POINTER_QML, encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory}
            result = run_in_group([QML_TEST, "-input", str(fixture)], env=env, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertNotIn("Binding loop", result.stdout + result.stderr)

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
            result = run_in_group(
                [QS, "-p", str(base / "shell/shell.qml"), "--no-color"], env=env,
                timeout=20,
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
            self.assertEqual((base / "bin/arguments.txt").read_text().splitlines(), expected)


if __name__ == "__main__":
    unittest.main()
