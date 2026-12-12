pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Wayland
import qs.core
import qs.ui

Scope {
    id: host

    property var targetScreen: null
    property bool isOpen: false

    function open(screen: var): void {
        if (isOpen && targetScreen === screen)
            return;
        targetScreen = screen;
        view.resetSelection();
        isOpen = true;
    }

    function close(): void {
        isOpen = false;
    }

    FilesService {
        id: files
        active: host.isOpen
        onOpened: host.close()
    }

    PanelWindow {
        id: backdrop

        screen: host.targetScreen
        visible: host.isOpen
        anchors { top: true; bottom: true; left: true; right: true }
        exclusionMode: ExclusionMode.Ignore
        WlrLayershell.layer: WlrLayer.Overlay
        WlrLayershell.keyboardFocus: visible ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None
        color: Theme.clear

        MouseArea {
            anchors.fill: parent
            acceptedButtons: Qt.AllButtons
            focus: true
            Keys.forwardTo: [view]
            onPressed: host.close()
        }

        PopupWindow {
            id: popup

            visible: backdrop.visible
            anchor.window: backdrop
            anchor.rect.x: Math.max(0, Math.round((backdrop.width - implicitWidth) / 2))
            anchor.rect.y: Math.max(0, Math.round((backdrop.height - implicitHeight) / 2))
            implicitWidth: Math.max(1, Math.min(view.implicitWidth, backdrop.width - 2 * Theme.spacing))
            implicitHeight: Math.max(1, Math.min(view.implicitHeight, backdrop.height - 2 * Theme.spacing))
            color: Theme.clear

            onVisibleChanged: {
                if (!visible && backdrop.visible)
                    host.close();
            }

            FilesView {
                id: view
                anchors.fill: parent
                focus: true
                service: files
                onDismissed: host.close()
            }
        }
    }
}
