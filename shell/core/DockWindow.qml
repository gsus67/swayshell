pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Wayland
import qs.modules.tasks as Tasks

PanelWindow {
    id: dockWindow

    required property var taskbar
    required property string position
    required property bool autohide
    // Distance of the bar from the screen edge.
    property int barMargin: 0
    // Apart from held so tests can drive it: offscreen, hover is unreliable.
    property bool pointerInside: hover.hovered
    // The pointer, an open menu or notice, or an icon being dragged keeps an autohidden dock on screen.
    readonly property bool held: pointerInside || dock.menuOpen || dock.dragging || dock.noticeOpen
    property bool revealed: false
    readonly property bool shown: !autohide || revealed
    // Autohidden, the window reaches the screen edge and holds the gap itself,
    // so the pointer stays inside it on the way to the dock.
    readonly property int gap: autohide ? Theme.panelGap : 0
    readonly property int edgeMargin: autohide ? 0 : Theme.panelGap
    // Fixed while autohiding: only the mask changes, so nothing flickers.
    readonly property int thickness: dock.thickness + gap
    // Leaves room at both ends for a bar on a perpendicular edge.
    readonly property real maxLength: screen
        ? (dock.vertical ? screen.height : screen.width) - 2 * (Theme.barHeight + barMargin + Theme.spacing)
        : dock.length
    readonly property real length: Math.min(dock.length, maxLength)

    // On screen with something in it: at start and each time an autohidden dock returns.
    readonly property bool presented: dock.count > 0 && shown
    onPresentedChanged: {
        if (presented)
            entrance.play();
    }
    Component.onCompleted: {
        if (presented)
            entrance.play();
    }

    function closeMenu(): void {
        dock.closeMenu();
    }

    onHeldChanged: {
        if (held) {
            hideDelay.stop();
            revealed = true;
        } else {
            hideDelay.restart();
        }
    }

    Timer {
        id: hideDelay
        interval: 400
        onTriggered: dockWindow.revealed = false
    }

    visible: dock.count > 0
    // A single anchored edge centres the surface along it.
    anchors {
        top: dockWindow.position === "top"
        bottom: dockWindow.position === "bottom"
        left: dockWindow.position === "left"
        right: dockWindow.position === "right"
    }
    margins {
        top: dockWindow.position === "top" ? dockWindow.edgeMargin : 0
        bottom: dockWindow.position === "bottom" ? dockWindow.edgeMargin : 0
        left: dockWindow.position === "left" ? dockWindow.edgeMargin : 0
        right: dockWindow.position === "right" ? dockWindow.edgeMargin : 0
    }
    exclusiveZone: dockWindow.autohide ? 0 : dock.thickness
    WlrLayershell.layer: WlrLayer.Top
    // Keyboard focus only while the menu is open, for its arrows, Enter and Escape.
    WlrLayershell.keyboardFocus: dock.menuOpen ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None
    implicitWidth: dock.vertical ? thickness : length
    implicitHeight: dock.vertical ? length : thickness
    surfaceFormat.opaque: false
    color: Theme.clear
    // Hidden, only a thin strip along the edge takes input.
    mask: Region { item: dockWindow.shown ? surface : edge }

    Item {
        id: surface
        objectName: "dockSurface"
        anchors.fill: parent

        HoverHandler { id: hover }

        Item {
            id: edge
            objectName: "dockEdge"
            readonly property int size: 2
            x: dockWindow.position === "right" ? parent.width - width : 0
            y: dockWindow.position === "bottom" ? parent.height - height : 0
            width: dock.vertical ? size : parent.width
            height: dock.vertical ? parent.height : size
        }

        Tasks.Dock {
            id: dock
            objectName: "dockContent"
            x: dockWindow.position === "left" ? dockWindow.gap : 0
            y: dockWindow.position === "top" ? dockWindow.gap : 0
            width: parent.width - (vertical ? dockWindow.gap : 0)
            height: parent.height - (vertical ? 0 : dockWindow.gap)
            visible: dockWindow.shown
            opacity: entrance.progress
            transform: EntryMotion {
                id: entrance
                edge: dockWindow.position
            }
            taskbar: dockWindow.taskbar
            position: dockWindow.position
        }
    }
}
