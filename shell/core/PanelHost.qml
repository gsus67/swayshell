import QtQuick
import Quickshell
import Quickshell.Wayland

Scope {
    id: host

    property var entry: null
    required property var services
    property var targetScreen: null
    property real centerX: 0
    property real edgeY: 0
    property bool bottom: false
    readonly property bool isOpen: backdrop.visible
    readonly property Item panelItem: content.item as Item

    function toggle(module: var, screen: var, x: real, y: real, below: bool): void {
        const wasOpen = entry !== null && entry.id === module.id && targetScreen === screen;
        close();
        if (wasOpen)
            return;

        targetScreen = screen;
        centerX = x;
        edgeY = y;
        bottom = below;
        content.setSource(module.panel, {settings: module.settings, screen: screen, services: host.services});
        entry = module;
    }

    function close(): void {
        entry = null;
    }

    Binding {
        target: content.item
        property: "services"
        value: host.services
        when: host.panelItem !== null
    }

    PanelWindow {
        id: backdrop

        screen: host.targetScreen
        visible: host.entry !== null && host.panelItem !== null
        anchors { top: true; bottom: true; left: true; right: true }
        exclusionMode: ExclusionMode.Ignore
        WlrLayershell.layer: WlrLayer.Overlay
        // Exclusive is required for text input in the validated Sway VM setup.
        // Keep it until panels can explicitly declare that they need no text input.
        WlrLayershell.keyboardFocus: visible ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None
        color: Theme.clear

        MouseArea {
            anchors.fill: parent
            focus: true
            Keys.forwardTo: host.panelItem ? [host.panelItem] : []
            Keys.onEscapePressed: host.close()
            onPressed: host.close()
        }

        PopupWindow {
            id: popup

            readonly property int contentInset: Theme.panelRadius > 0 ? Math.ceil(Theme.panelRadius / 2) : 0
            visible: backdrop.visible
            anchor.window: backdrop
            anchor.rect.x: Math.max(0, Math.min(host.centerX - implicitWidth / 2, backdrop.width - implicitWidth))
            anchor.rect.y: Math.max(0, Math.min(
                host.bottom ? host.edgeY - implicitHeight : host.edgeY, backdrop.height - implicitHeight
            ))
            implicitWidth: host.panelItem ? host.panelItem.implicitWidth + 2 * contentInset : 1
            implicitHeight: host.panelItem ? host.panelItem.implicitHeight + 2 * contentInset : 1
            color: Theme.clear

            onVisibleChanged: {
                if (!visible && backdrop.visible)
                    host.close();
            }

            Rectangle {
                anchors.fill: parent
                color: Theme.panelBackground
                radius: Theme.panelRadius
            }

            Loader {
                id: content

                anchors.fill: parent
                anchors.margins: popup.contentInset
                clip: Theme.panelRadius > 0
                active: host.entry !== null
                asynchronous: true

                onStatusChanged: {
                    if (status === Loader.Error || (status === Loader.Ready && host.panelItem === null))
                        host.close();
                }
            }

            Rectangle {
                anchors.fill: parent
                color: Theme.clear
                radius: Theme.panelRadius
                border.width: Theme.borderWidth
                border.color: Theme.accent
            }
        }
    }
}
