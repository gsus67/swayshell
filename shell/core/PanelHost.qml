import QtQuick
import Quickshell
import Quickshell.Wayland
import qs.core
import "BarGeometry.js" as BarGeometry

Scope {
    id: host

    property var entry: null
    required property var services
    property var targetScreen: null
    property real along: 0
    property real edge: 0
    property string position: "top"
    property string startMenuPosition: "button"
    readonly property bool centered: entry?.id === "startmenu" && startMenuPosition === "center"
    readonly property bool isOpen: entry !== null && panelItem !== null
    readonly property Item panelItem: content.item as Item
    readonly property bool externalDialogOpen: panelItem?.wallpaperDialogOpen === true

    function toggle(module: var, screen: var, along: real, edge: real, position: string): void {
        // External QML has the full authority of this process after authorization.
        if (module.external === true && module.trusted !== true)
            return;
        const wasOpen = entry !== null && entry.id === module.id && targetScreen === screen;
        close();
        if (wasOpen)
            return;

        targetScreen = screen;
        host.along = along;
        host.edge = edge;
        host.position = position;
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
            readonly property var geometry: BarGeometry.panelRect(host.position, host.along, host.edge,
                Qt.size(backdrop.width, backdrop.height), Qt.size(implicitWidth, implicitHeight), host.centered)
            visible: host.panelItem !== null
            x: geometry.x
            y: geometry.y
            width: geometry.width
            height: geometry.height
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
                    "gpu", "cpu", "memory", "battery", "bluetooth", "network", "audio", "brightness", "display"
                ].includes(host.entry?.id)

                anchors.fill: parent
                anchors.margins: Math.min(panel.contentInset, panel.width / 2, panel.height / 2)
                clip: Theme.panelRadius > 0 || panel.width < panel.implicitWidth || panel.height < panel.implicitHeight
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
        visible: backdrop.visible && panel.width > 0 && panel.height > 0
            && Theme.panelBlur && Boolean(Quickshell.env("SWAYSOCK"))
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
