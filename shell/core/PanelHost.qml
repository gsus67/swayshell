import QtQuick
import Quickshell
import Quickshell.Wayland
import qs.core
import qs.ui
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
    // A closed panel that is still animating out: no entry, but drawn until it is gone.
    property bool closing: false
    // Id of the loaded panel. It outlives entry, so a leaving panel does not move.
    property string shownId: ""
    // The search palette is always centred, wherever the Start menu opens.
    readonly property bool centered: shownId === "task-view"
        || (shownId === "startmenu" && (startMenuPosition === "center" || panelItem?.searchPalette === true))
    readonly property bool isOpen: entry !== null && panelItem !== null
    readonly property Item panelItem: content.item as Item
    readonly property bool externalDialogOpen: panelItem?.wallpaperDialogOpen === true
        || panelItem?.fileDialogOpen === true

    function toggle(module: var, screen: var, along: real, edge: real, position: string): void {
        // External QML has the full authority of this process after authorization.
        if (module.external === true && module.trusted !== true)
            return;
        const wasOpen = entry !== null && entry.id === module.id && targetScreen === screen;
        if (wasOpen) {
            close();
            return;
        }
        // Reopening the panel that is leaving turns it around: the window stays
        // mapped and the fade resumes. The content is loaded anew, as always.
        const returning = closing && shownId === module.id && targetScreen === screen;
        const from = returning ? entrance.progress : 0;
        if (returning)
            content.active = false;
        else
            unload();

        targetScreen = screen;
        host.along = along;
        host.edge = edge;
        host.position = position;
        shownId = module.id;
        entry = module;
        content.setSource(module.panel, {settings: module.settings, screen: screen, services: host.services});
        content.active = true;
        if (content.status === Loader.Error || (content.status === Loader.Ready && host.panelItem === null)) {
            unload();
        } else if (returning) {
            closing = false;
            entrance.resume(from);
        }
    }

    // Closes for the shell at once. On Eleven and CrystalShell the panel is
    // unloaded after its exit animation.
    function close(): void {
        if (closing)
            return;
        if (!isOpen || !Theme.entryAnimation || !backdrop.visible) {
            unload();
            return;
        }
        // Set before entry is cleared, so the window never unmaps in between.
        closing = true;
        entry = null;
        dismiss.focus = true;
        entrance.leave();
    }

    // Without animation: for another panel or a new layout taking over.
    function unload(): void {
        entry = null;
        content.active = false;
        closing = false;
        dismiss.focus = true;
    }

    function updateEntry(nextEntry: var): void {
        entry = nextEntry;
        if (panelItem !== null)
            panelItem.settings = nextEntry.settings;
    }

    onPanelItemChanged: {
        if (panelItem !== null)
            entrance.play();
    }

    // A panel may ask to be closed once its action is done.
    Connections {
        target: content.item
        ignoreUnknownSignals: true
        function onCloseRequested() { host.close(); }
    }

    Binding {
        target: content.item
        property: "services"
        value: host.services
        when: host.panelItem !== null
    }

    // Panels that need to know they are no longer being read declare `leaving`.
    Binding {
        target: content.item
        property: "leaving"
        value: host.closing
        // Asked by name: reading the value here would loop when the Binding writes it.
        when: host.panelItem?.hasOwnProperty("leaving") === true
    }

    PanelWindow {
        id: backdrop

        screen: host.targetScreen
        readonly property Region passThrough: Region {}

        visible: host.isOpen && !host.externalDialogOpen || host.closing
        anchors { top: true; bottom: true; left: true; right: true }
        exclusionMode: ExclusionMode.Ignore
        WlrLayershell.layer: WlrLayer.Overlay
        // Exclusive is required for text input in the validated Sway VM setup.
        // Keep it until panels can explicitly declare that they need no text input.
        WlrLayershell.keyboardFocus: visible && !host.closing ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None
        surfaceFormat.opaque: false
        color: Theme.clear
        // A leaving panel takes no input: clicks reach what is underneath.
        mask: host.closing ? passThrough : null

        onVisibleChanged: {
            if (!visible && host.entry !== null && !host.externalDialogOpen)
                host.close();
        }

        MouseArea {
            id: dismiss

            anchors.fill: parent
            focus: true
            Keys.enabled: !host.closing
            Keys.forwardTo: host.panelItem ? [host.panelItem] : []
            Keys.onEscapePressed: host.close()
            onPressed: host.close()
        }

        Item {
            id: panel

            readonly property int contentInset: Theme.panelRadius > 0 ? Math.ceil(Theme.panelRadius / 2) : 0
            // A strip above the content for the close button, so it never covers a panel's own controls. A panel
            // with `ownsCloseButton` puts it in its own header row instead and gets no strip.
            readonly property int headerHeight: host.panelItem?.ownsCloseButton === true
                ? contentInset : Math.max(contentInset, Theme.borderWidth) + Theme.rowHeight
            // Eleven and Crystal panels, the Start menu included, stay next to the widget that opened
            // them, the theme's panel gap away from the screen edges, or centred when there is no room for it.
            readonly property real along: {
                if (!Theme.eleven && !Theme.crystal)
                    return host.along;
                const side = BarGeometry.vertical(host.position);
                const extent = side ? backdrop.height : backdrop.width;
                const half = Math.min(side ? implicitHeight : implicitWidth, extent) / 2;
                const margin = Math.min(Theme.panelGap, extent / 2 - half);
                return Math.max(half + margin, Math.min(host.along, extent - half - margin));
            }
            readonly property var geometry: BarGeometry.panelRect(host.position, along, host.edge,
                Qt.size(backdrop.width, backdrop.height), Qt.size(implicitWidth, implicitHeight), host.centered)
            visible: host.panelItem !== null
            x: geometry.x
            y: geometry.y
            width: geometry.width
            height: geometry.height
            implicitWidth: host.panelItem ? host.panelItem.implicitWidth + 2 * contentInset : 0
            implicitHeight: host.panelItem ? host.panelItem.implicitHeight + headerHeight + contentInset : 0
            Keys.onEscapePressed: host.close()
            // Only the drawing moves: x and y stay put.
            opacity: entrance.progress
            transform: EntryMotion {
                id: entrance
                edge: host.position
                onLeft: {
                    if (host.closing)
                        host.unload();
                }
            }

            Rectangle {
                anchors.fill: parent
                color: Theme.panelBackground
                radius: Theme.panelRadius
            }

            PanelShadow { cast: Theme.floatingPanels }

            MouseArea {
                anchors.fill: parent
            }

            Loader {
                id: content
                readonly property bool insetPanelControls: [
                    "gpu", "cpu", "memory", "battery", "bluetooth", "network", "audio", "brightness", "display", "keyboard"
                ].includes(host.shownId)

                anchors.fill: parent
                anchors.margins: Math.min(panel.contentInset, panel.width / 2, panel.height / 2)
                anchors.topMargin: Math.min(panel.headerHeight, panel.height - anchors.margins)
                clip: Theme.panelRadius > 0 || panel.width < panel.implicitWidth || panel.height < panel.implicitHeight
                active: false

                onStatusChanged: {
                    if (status === Loader.Error || (status === Loader.Ready && host.panelItem === null))
                        Qt.callLater(host.close);
                }
            }

            // Panels without their own button in the bar (the quick settings button stands in for
            // them), such as Display, Network or Battery, go back to the quick settings with the mouse
            // Back button. Above the content, so it also works over its controls; other buttons reach
            // them. Qt Wayland maps BTN_SIDE to BackButton and BTN_BACK to ExtraButton4.
            MouseArea {
                objectName: "standInBack"
                anchors.fill: parent
                enabled: !host.closing && (host.services.standsInFor?.("quicksettings",
                    host.targetScreen?.name ?? "") ?? []).includes(host.shownId)
                acceptedButtons: Qt.BackButton | Qt.ExtraButton4
                onClicked: host.services.openModule("quicksettings", host.targetScreen.name)
            }

            // The same as a click outside, for every panel. After the content, so Tab reaches it last.
            CloseButton {
                id: closeButton
                objectName: "panelClose"
                visible: host.panelItem?.ownsCloseButton !== true
                anchors.top: parent.top
                anchors.right: parent.right
                anchors.margins: panel.headerHeight - Theme.rowHeight
                onClicked: host.close()
                // A panel that moves Tab by itself takes it and the arrows back from here.
                Keys.onPressed: event => {
                    const tab = event.key === Qt.Key_Tab || event.key === Qt.Key_Backtab;
                    const arrow = [Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down].includes(event.key);
                    if ((!tab && !arrow) || typeof host.panelItem?.tabFromClose !== "function")
                        return;
                    dismiss.forceActiveFocus();
                    // An arrow only gives the keyboard back: the choice is where it was.
                    if (tab)
                        host.panelItem.tabFromClose(event.key === Qt.Key_Backtab
                            || !!(event.modifiers & Qt.ShiftModifier));
                    event.accepted = true;
                }
            }

            Binding {
                target: content.item
                property: "hostCloseButton"
                value: closeButton
                when: host.panelItem?.hasOwnProperty("hostCloseButton") === true
            }

            Rectangle {
                objectName: "panelOutline"
                anchors.fill: parent
                color: Theme.clear
                radius: Theme.panelRadius
                border.width: Theme.floatingPanels ? 1 : Theme.borderWidth
                border.color: Theme.floatingPanels ? Theme.panelOutline : Theme.accent
            }
        }
    }
}
