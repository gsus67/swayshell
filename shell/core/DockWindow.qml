pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Wayland
import qs.modules.tasks as Tasks

PanelWindow {
    id: dockWindow

    required property var taskbar
    required property string position
    // Leaves room at both ends for a bar on a perpendicular edge.
    readonly property real maxLength: screen
        ? (dock.vertical ? screen.height : screen.width) - 2 * (Theme.barHeight + Theme.spacing)
        : dock.length
    readonly property real length: Math.min(dock.length, maxLength)

    function closeMenu(): void {
        dock.closeMenu();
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
        top: dockWindow.position === "top" ? Theme.panelGap : 0
        bottom: dockWindow.position === "bottom" ? Theme.panelGap : 0
        left: dockWindow.position === "left" ? Theme.panelGap : 0
        right: dockWindow.position === "right" ? Theme.panelGap : 0
    }
    exclusiveZone: dock.thickness
    WlrLayershell.layer: WlrLayer.Top
    WlrLayershell.keyboardFocus: WlrKeyboardFocus.None
    implicitWidth: dock.vertical ? dock.thickness : length
    implicitHeight: dock.vertical ? length : dock.thickness
    surfaceFormat.opaque: false
    color: Theme.clear

    Tasks.Dock {
        id: dock
        anchors.fill: parent
        taskbar: dockWindow.taskbar
        position: dockWindow.position
    }
}
