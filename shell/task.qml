import QtCore
import QtQuick
import QtQuick.Controls.Basic
import Quickshell
import Quickshell.Io
import qs.core
import qs.ui
import "core/Resolved.js" as Resolved

// Window of one long task, in its own process so that it survives a restart of the shell. It only talks
// to core/task_runner.py through the files of SWAYSHELL_TASK_DIR: state.json in; ready, answers.json and
// cancel out.
ShellRoot {
    id: root

    // An update replaces this tree while the window is open: no hot reload over a half-updated one.
    settings.watchFiles: false

    readonly property string directory: String(Quickshell.env("SWAYSHELL_TASK_DIR") || "")
    // Tests: close by itself once the task has ended.
    readonly property bool preview: Quickshell.env("SWAYSHELL_TASK_PREVIEW") === "close"
    property var task: ({})
    property string received: ""
    property int answeredId: 0
    readonly property bool running: (task.phase || "running") === "running"
    readonly property int smallestWidth: Quickshell.screens.reduce(
        (least, screen) => Math.min(least, screen.width), 1 << 30)
    readonly property int smallestHeight: Quickshell.screens.reduce(
        (least, screen) => Math.min(least, screen.height), 1 << 30)

    // The language and theme the shell is using, as it last resolved them.
    function adopt(text: string): void {
        let candidate = null;
        try {
            candidate = Resolved.sanitize(JSON.parse(text), () => {}, Theme.namedAccents);
        } catch (error) {
            return;
        }
        if (candidate === null)
            return;
        I18n.language = candidate.lang;
        Theme.palette = candidate.theme;
        Theme.source = candidate.themeSource !== undefined ? candidate.themeSource : "swayshell";
        Theme.themeName = candidate.themeName !== undefined ? candidate.themeName : "retro-terminal";
        Theme.configuredFont = candidate.font;
        Theme.textScale = candidate.textScale ?? 100;
        Theme.accentChoice = candidate.bar.accent;
    }

    function receive(text: string): void {
        if (text === received)
            return;
        let data = null;
        try {
            data = JSON.parse(text);
        } catch (error) {
            return;
        }
        if (!data || typeof data.phase !== "string")
            return;
        received = text;
        if (data.question && data.question.id === answeredId)
            data.question = null;
        task = data;
    }

    function answer(id: int, value: var): void {
        answeredId = id;
        task = Object.assign({}, task, {question: null});
        answerFile.setText(JSON.stringify({id: id, value: value}));
    }

    Component.onCompleted: {
        adopt(runtimeFile.text());
        readyFile.setText("1");
    }

    FileView {
        id: runtimeFile
        path: {
            const state = Quickshell.env("XDG_STATE_HOME") || "";
            const home = Quickshell.env("HOME") || StandardPaths.writableLocation(StandardPaths.HomeLocation);
            return (state.startsWith("/") ? state : home + "/.local/state") + "/swayshell/resolved.json";
        }
        blockLoading: true
        printErrors: false
    }

    FileView {
        id: stateFile
        path: root.directory + "/state.json"
        printErrors: false
        onLoaded: root.receive(text())
    }

    FileView {
        id: answerFile
        path: root.directory + "/answers.json"
        preload: false
        atomicWrites: true
        blockWrites: true
        printErrors: false
        // Show the question again: the answer did not reach the task.
        onSaveFailed: {
            root.answeredId = 0;
            root.received = "";
        }
    }

    FileView {
        id: readyFile
        path: root.directory + "/ready"
        preload: false
        blockWrites: true
        printErrors: false
    }

    FileView {
        id: cancelFile
        path: root.directory + "/cancel"
        preload: false
        blockWrites: true
        printErrors: false
    }

    // The final state stays on screen until the person closes the window.
    Timer {
        interval: 200
        running: root.running
        repeat: true
        onTriggered: stateFile.reload()
    }

    Timer {
        interval: 200
        running: root.preview && !root.running
        onTriggered: Qt.quit()
    }

    FloatingWindow {
        // Equal minimum and maximum sizes make Sway float it.
        title: root.task.title || ""
        implicitWidth: Math.min(Theme.scaled(560), root.smallestWidth - 32)
        implicitHeight: Math.min(Theme.scaled(460), root.smallestHeight - 32)
        minimumSize: Qt.size(implicitWidth, implicitHeight)
        maximumSize: Qt.size(implicitWidth, implicitHeight)
        color: Theme.base
        onVisibleChanged: if (!visible) Qt.quit()

        Flickable {
            id: scroll
            anchors.fill: parent
            clip: true
            // The room of the bar is always kept: the wrapped height never depends on whether it shows.
            contentWidth: width - scrollBar.implicitWidth - Theme.menuRowSpacing
            contentHeight: view.implicitHeight
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ThemedScrollBar { id: scrollBar }

            // A long sentence or a low screen leave controls outside: the focused one is brought into view.
            readonly property Item focusedItem: scroll.Window.activeFocusItem
            onFocusedItemChanged: reveal(focusedItem)
            onContentHeightChanged: reveal(focusedItem)

            function moveTo(y: real): void {
                contentY = Math.max(0, Math.min(contentHeight - height, y));
            }
            function reveal(item: var): void {
                for (let ancestor = item?.parent; ancestor; ancestor = ancestor.parent) {
                    if (ancestor !== view)
                        continue;
                    const top = item.mapToItem(view, 0, 0).y;
                    moveTo(Math.min(top, Math.max(contentY, top + item.height - height)));
                    return;
                }
            }

            // The sentence above the focused button is read with Page Up and Page Down.
            Keys.onPressed: event => {
                const step = event.key === Qt.Key_PageDown ? 1 : event.key === Qt.Key_PageUp ? -1 : 0;
                if (step === 0)
                    return;
                moveTo(contentY + step * height * 0.8);
                event.accepted = true;
            }

            TaskView {
                id: view
                width: scroll.contentWidth
                task: root.task
                onAnswered: (id, value) => root.answer(id, value)
                onCancelRequested: cancelFile.setText("1")
                onCloseRequested: Qt.quit()
            }
        }
    }
}
