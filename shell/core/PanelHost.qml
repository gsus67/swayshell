import QtQuick
import Quickshell
import Quickshell.Wayland
import qs.core

Scope {
    id: host

    property var entry: null
    required property var services
    property var targetScreen: null
    property real centerX: 0
    property real edgeY: 0
    property bool bottom: false
    property string startMenuPosition: "button"
    readonly property bool centered: entry?.id === "startmenu" && startMenuPosition === "center"
    readonly property bool isOpen: entry !== null && panelItem !== null
    readonly property Item panelItem: content.item as Item
    readonly property bool externalDialogOpen: panelItem?.wallpaperDialogOpen === true

    function toggle(module: var, screen: var, x: real, y: real, below: bool): void {
        const wasOpen = entry !== null && entry.id === module.id && targetScreen === screen;
        close();
        if (wasOpen)
            return;

        targetScreen = screen;
        centerX = x;
        edgeY = y;
        bottom = below;
        entry = module;
        content.setSource(module.panel, {settings: module.settings, screen: screen, services: host.services});
        content.active = true;
        if (content.status === Loader.Error || (content.status === Loader.Ready && host.panelItem === null))
            close();
    }

    function close(): void {
        entry = null;
        content.active = false;
        dismiss.focus = true;
    }

    function updateEntry(nextEntry: var): void {
        entry = nextEntry;
        if (panelItem !== null)
            panelItem.settings = nextEntry.settings;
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
        visible: host.isOpen && !host.externalDialogOpen
        anchors { top: true; bottom: true; left: true; right: true }
        exclusionMode: ExclusionMode.Ignore
        WlrLayershell.layer: WlrLayer.Overlay
        // Exclusive is required for text input in the validated Sway VM setup.
        // Keep it until panels can explicitly declare that they need no text input.
        WlrLayershell.keyboardFocus: visible ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None
        surfaceFormat.opaque: false
        color: Theme.clear

        onVisibleChanged: {
            if (!visible && host.entry !== null && !host.externalDialogOpen)
                host.close();
        }

        MouseArea {
            id: dismiss

            anchors.fill: parent
            focus: true
            Keys.forwardTo: host.panelItem ? [host.panelItem] : []
            Keys.onEscapePressed: host.close()
            onPressed: host.close()
        }

        Item {
            id: panel

            readonly property int contentInset: Theme.panelRadius > 0 ? Math.ceil(Theme.panelRadius / 2) : 0
            visible: host.panelItem !== null
            x: host.centered ? Math.max(0, (backdrop.width - implicitWidth) / 2)
                : Math.max(0, Math.min(host.centerX - implicitWidth / 2, backdrop.width - implicitWidth))
            y: Math.max(0, Math.min(
                host.centered ? (backdrop.height - implicitHeight) / 2
                    : host.bottom ? host.edgeY - implicitHeight : host.edgeY, backdrop.height - implicitHeight
            ))
            implicitWidth: host.panelItem ? host.panelItem.implicitWidth + 2 * contentInset : 0
            implicitHeight: host.panelItem ? host.panelItem.implicitHeight + 2 * contentInset : 0
            Keys.onEscapePressed: host.close()

            Rectangle {
                anchors.fill: parent
                color: Theme.panelBackground
                radius: Theme.panelRadius
            }

            MouseArea {
                anchors.fill: parent
            }

            Loader {
                id: content
                readonly property bool insetPanelControls: [
                    "gpu", "cpu", "memory", "battery", "bluetooth", "network", "audio", "brightness"
                ].includes(host.entry?.id)

                anchors.fill: parent
                anchors.margins: panel.contentInset
                clip: Theme.panelRadius > 0
                active: false

                onStatusChanged: {
                    if (status === Loader.Error || (status === Loader.Ready && host.panelItem === null))
                        Qt.callLater(host.close);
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

    // The blur surface follows the panel geometry behind the input overlay.
    PanelWindow {
        id: panelBlur
        screen: host.targetScreen
        visible: backdrop.visible && Theme.panelBlur && Boolean(Quickshell.env("SWAYSOCK"))
        anchors { top: true; left: true }
        margins { top: Math.round(panel.y); left: Math.round(panel.x) }
        implicitWidth: panel.width
        implicitHeight: panel.height
        exclusionMode: ExclusionMode.Ignore
        WlrLayershell.layer: WlrLayer.Top
        WlrLayershell.namespace: "swayshell-panel-glass"
        mask: Region {}
        surfaceFormat.opaque: false
        color: Theme.clear
    }
}
