pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Io
import "DragModel.js" as DragModel

// Drag-and-drop reordering overlay of one bar. Modules report press/move/release
// through DragSource; a press that travels less than DragModel.threshold() pixels
// stays a click. While dragging this item draws a translucent ghost under the
// cursor and a drop indicator; on release the move is persisted by running
// `swayshellctl move ID SECTION [--before|--after ID]` as an argument list (never
// through a shell), with IDs validated against the modules of the runtime state.
// It has no input handlers of its own, so it never intercepts pointer events.
Item {
    id: drag

    // resolved.json state: {layout, modules, bar}.
    required property var runtime
    // Section items by name, exposing hosts() in visual order, plus hidden hosts on request.
    required property var sections
    readonly property bool allowed: runtime.bar.dragReorder !== false
    // idle -> pressed -> dragging -> idle; "cancelled" lasts until the button is
    // released after Escape interrupted a drag.
    property string phase: "idle"
    readonly property bool dragging: phase === "dragging"
    // The module's own tap must not open its panel after a drag, nor right after it.
    readonly property bool suppressClick: phase === "dragging" || phase === "cancelled" || clickGuard.running
    property string sourceId: ""
    property var sourceItem: null
    property var ghostCapture: null
    property var target: null
    property point start: Qt.point(0, 0)
    property point grabOffset: Qt.point(0, 0)
    property point cursor: Qt.point(0, 0)

    signal dragStarted()
    // Emitted with the validated argument list just before swayshellctl runs.
    signal moveRequested(var args)

    anchors.fill: parent
    z: 1000
    focus: dragging
    visible: dragging || saveError.running

    function scenePoint(scene): point {
        const local = drag.mapFromItem(null, scene.x, scene.y);
        return Qt.point(local.x, local.y);
    }

    function press(moduleId, item, scene): void {
        if (!allowed || mover.running || phase !== "idle" || !item)
            return;
        if (!DragModel.knownModule(runtime.modules, moduleId))
            return;
        sourceId = moduleId;
        sourceItem = item;
        start = scenePoint(scene);
        cursor = start;
        const local = item.mapFromItem(null, scene.x, scene.y);
        grabOffset = Qt.point(local.x, local.y);
        phase = "pressed";
    }

    function move(scene): void {
        if (phase !== "pressed" && phase !== "dragging")
            return;
        cursor = scenePoint(scene);
        if (phase === "pressed") {
            if (!DragModel.exceeds(start.x, start.y, cursor.x, cursor.y))
                return;
            begin();
        }
        target = locate(cursor.x);
    }

    function release(): void {
        if (phase === "idle")
            return;
        const wasDrag = phase === "dragging" || phase === "cancelled";
        const point = phase === "dragging" ? locate(cursor.x) : null;
        const args = point ? DragModel.moveArguments(runtime.modules, runtime.layout, sourceId, point) : null;
        clear();
        if (wasDrag)
            clickGuard.restart();
        if (args)
            persist(args);
    }

    // Escape keeps the click blocked until release. Qt cancels the grab and tap together.
    function cancel(grabLost = false): void {
        if (grabLost) {
            reset();
            return;
        }
        if (phase === "dragging") {
            if (sourceItem)
                sourceItem.opacity = 1;
            phase = "cancelled";
        } else if (phase === "pressed") {
            clear();
        }
    }

    function reset(): void {
        clear();
        clickGuard.stop();
    }

    function begin(): void {
        phase = "dragging";
        ghostImage.source = "";
        if (sourceItem.width > 0 && sourceItem.height > 0) {
            const item = sourceItem;
            const gesture = ({});
            ghostCapture = gesture;
            item.grabToImage(result => {
                if (result && drag.dragging && drag.ghostCapture === gesture)
                    ghostImage.source = result.url;
            });
            item.opacity = 0.35;
        }
        dragStarted();
        forceActiveFocus();
    }

    function clear(): void {
        if (sourceItem)
            sourceItem.opacity = 1;
        phase = "idle";
        target = null;
        sourceItem = null;
        sourceId = "";
        ghostCapture = null;
        ghostImage.source = "";
    }

    function locate(x): var {
        const spans = {};
        for (const name of DragModel.sections()) {
            const section = sections[name];
            if (!section)
                continue;
            const start = drag.mapFromItem(section, 0, 0).x;
            spans[name] = {start: start, end: start + section.width};
        }
        const name = DragModel.sectionAt(x, spans);
        if (!spans[name])
            return null;
        const slots = sections[name].hosts().map(host => ({
            id: host.entry.id, x: drag.mapFromItem(host, 0, 0).x, width: host.width
        }));
        const point = DragModel.dropPoint(name, slots, x, sourceId, spans[name]);
        const args = DragModel.moveArguments(runtime.modules, runtime.layout, sourceId, point);
        if (!args)
            return point;

        const widths = {};
        for (const section of Object.values(sections)) {
            for (const host of section.hosts(false)) {
                if (host.wanted)
                    widths[host.entry.id] = host.implicitWidth;
            }
        }
        const metrics = {width: width, spacing: Theme.spacing, padding: Theme.barPadding,
                         controlSpacing: Theme.barControlSpacing, flat: Theme.flatBar,
                         islandSpacing: Theme.flatBar ? 0 : Theme.barPadding};
        return DragModel.fitsMove(runtime.layout, widths, args, metrics) ? point : null;
    }

    function persist(args): void {
        moveRequested(args);
        mover.command = [Quickshell.shellPath("../bin/swayshellctl")].concat(args);
        deadline.restart();
        mover.running = true;
    }

    // A reload of the runtime state (our own move, or an external edit) changes
    // the layout under the pointer: abandon the drag instead of acting on stale slots.
    onRuntimeChanged: if (phase !== "idle" || suppressClick) reset()
    Component.onDestruction: {
        if (sourceItem)
            sourceItem.opacity = 1;
    }

    Keys.onEscapePressed: event => {
        drag.cancel();
        event.accepted = true;
    }

    Timer {
        id: clickGuard

        interval: 80
    }

    Timer {
        id: deadline

        interval: 20000
        onTriggered: {
            saveError.restart();
            if (mover.running && Number(mover.processId) > 0) {
                mover.signal(15);
                killDeadline.restart();
            }
        }
    }

    Timer {
        id: killDeadline

        // Allow the CLI to restore the files and confirm the rollback via IPC.
        interval: 7000
        onTriggered: if (mover.running && Number(mover.processId) > 0) mover.signal(9)
    }

    Timer {
        id: saveError

        interval: 5000
    }

    Process {
        id: mover

        stdinEnabled: false
        environment: ({LC_ALL: "C", LANG: "C"})
        stderr: SplitParser {
            onRead: line => console.warn("swayshell: move: " + line.slice(0, 200))
        }
        onRunningChanged: if (!running) Qt.callLater(() => {
            if (!mover.running && deadline.running) {
                deadline.stop();
                saveError.restart();
            }
        })
        onExited: (code, status) => {
            deadline.stop();
            killDeadline.stop();
            if (status !== 0 || code !== 0) {
                console.warn(I18n.t("bar.move_failed", {code: code}));
                saveError.restart();
            }
        }
    }

    Rectangle {
        anchors.centerIn: parent
        visible: saveError.running
        width: Math.min(parent.width, message.implicitWidth + 2 * Theme.barPadding)
        height: parent.height
        color: Theme.panelBackground
        radius: Theme.radius

        Text {
            id: message

            anchors.centerIn: parent
            width: Math.max(0, parent.width - 2 * Theme.barPadding)
            horizontalAlignment: Text.AlignHCenter
            elide: Text.ElideRight
            textFormat: Text.PlainText
            text: I18n.t("bar.order_failed")
            color: Theme.warning
            font.family: Theme.barFontFamily
            font.pixelSize: Theme.barFontSize
        }
    }

    Rectangle {
        id: indicator

        visible: drag.dragging && drag.target !== null
        width: 2
        height: drag.height
        radius: Theme.radius
        x: drag.target ? Math.max(0, Math.min(drag.width - width, drag.target.edge - width / 2)) : 0
        color: Theme.barAccent
    }

    Rectangle {
        id: ghost

        visible: drag.dragging
        width: drag.sourceItem ? drag.sourceItem.width : 0
        height: drag.sourceItem ? drag.sourceItem.height : 0
        x: Math.max(0, Math.min(drag.width - width, drag.cursor.x - drag.grabOffset.x))
        y: (drag.height - height) / 2
        opacity: 0.7
        radius: Theme.radius
        color: ghostImage.status === Image.Ready ? Theme.clear : Theme.barHover
        border.width: ghostImage.status === Image.Ready ? 0 : Theme.borderWidth
        border.color: Theme.barAccent

        Image {
            id: ghostImage

            anchors.fill: parent
            cache: false
            fillMode: Image.PreserveAspectFit
        }

        Text {
            anchors.centerIn: parent
            visible: ghostImage.status !== Image.Ready
            text: drag.sourceId
            textFormat: Text.PlainText
            color: Theme.barForeground
            font.family: Theme.barFontFamily
            font.pixelSize: Theme.barFontSize
            elide: Text.ElideRight
            width: Math.min(implicitWidth, parent.width)
        }
    }
}
