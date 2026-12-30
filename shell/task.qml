import QtQuick
import QtQuick.Controls.Basic
import Quickshell
import Quickshell.I3
import Quickshell.Io
import qs.core
import qs.ui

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
        readyFile.setText("1");
        decorate();
    }

    // A theme with rounded panels draws the frame of the window itself; a square one keeps the plain window.
    readonly property bool framed: Theme.panelRadius > 0
    // The border the window had before going without it, in the words of the command; empty while it has it.
    property string plain: ""

    // The border and title bar of Sway are square: a framed window goes without them, and gets back the ones
    // it had if the theme changes to a square one. The tree says what it has once it is on screen, with or
    // without the focus.
    function decorate(): void {
        if (framed) {
            if (plain === "")
                treeRead.start();
        } else if (plain !== "") {
            setBorder(plain);
            plain = "";
        }
    }

    function setBorder(border: string): void {
        I3.dispatch("[pid=" + Quickshell.processId + "] border " + border);
    }

    function ownNode(node: var): var {
        if (node.pid === Quickshell.processId)
            return node;
        for (const child of (node.nodes ?? []).concat(node.floating_nodes ?? [])) {
            const found = ownNode(child);
            if (found)
                return found;
        }
        return null;
    }

    onFramedChanged: decorate()

    Connections {
        target: I3
        function onConnected(): void {
            root.decorate();
        }
    }

    // Not on screen yet when the tree was read: its own window event asks again.
    I3IpcListener {
        subscriptions: ["window"]
        onIpcEvent: root.decorate()
    }

    Timer {
        id: treeRead
        interval: 75
        onTriggered: {
            if (treeReader.busy)
                restart();
            else
                treeReader.run(["--raw", "--type", "get_tree"]);
        }
    }

    LocalRunner {
        id: treeReader
        executable: "/usr/bin/swaymsg"
        outputLimit: 4 * 1024 * 1024
        // swaymsg ships with Sway: it is declared, so nothing is probed.
        declared: true
        onFinished: (code, data) => {
            if (code !== 0 || !root.framed || root.plain !== "")
                return;
            let node = null;
            try {
                node = root.ownNode(JSON.parse(data));
            } catch (error) {
                return;
            }
            if (!node)
                return;
            root.plain = node.border === "normal" || node.border === "pixel"
                ? node.border + " " + node.current_border_width : node.border;
            root.setBorder("none");
        }
    }

    ResolvedLook { live: true }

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
        id: window
        // Equal minimum and maximum sizes make Sway float it.
        title: root.task.title || ""
        implicitWidth: Math.min(Theme.scaled(560), root.smallestWidth - 32)
        implicitHeight: Math.min(Theme.scaled(460), root.smallestHeight - 32)
        minimumSize: Qt.size(implicitWidth, implicitHeight)
        maximumSize: Qt.size(implicitWidth, implicitHeight)
        // The corners of a framed window show what is behind it.
        surfaceFormat.opaque: false
        color: root.framed ? Theme.clear : Theme.base
        onVisibleChanged: if (!visible) Qt.quit()

        Rectangle {
            id: frame
            anchors.fill: parent
            visible: root.framed
            radius: Theme.panelRadius
            color: Theme.panelBackground
            border.width: Theme.borderWidth
            border.color: Theme.floatingPanels ? Theme.panelOutline : Theme.accent
        }

        Flickable {
            id: scroll
            anchors.fill: parent
            // Kept clear of the rounded corners.
            anchors.margins: Math.ceil(Theme.panelRadius / 2)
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
                availableHeight: scroll.height
                task: root.task
                onAnswered: (id, value) => root.answer(id, value)
                onCancelRequested: cancelFile.setText("1")
                onCloseRequested: Qt.quit()
            }
        }
    }
}
