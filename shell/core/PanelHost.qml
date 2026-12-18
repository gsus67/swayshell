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
    // A closed panel that is still animating out: no entry, but drawn until it is gone.
    property bool closing: false
    // Id of the loaded panel. It outlives entry, so a leaving panel does not move.
    property string shownId: ""
    // The search palette is always centred, wherever the Start menu opens.
    readonly property bool centered: shownId === "task-view"
        || (shownId === "startmenu" && (startMenuPosition === "center" || panelItem?.palette === true))
    // Eleven's Start menu hugs the left corner of the screen, wherever its button sits on a horizontal
    // bar: at the bottom-left with a bottom bar (like Windows), at the top-left under a top bar.
    readonly property bool pinnedStart: Theme.eleven && shownId === "startmenu" && !centered
        && startMenuPosition === "button"
    readonly property bool isOpen: entry !== null && panelItem !== null
    readonly property Item panelItem: content.item as Item
    readonly property bool externalDialogOpen: panelItem?.wallpaperDialogOpen === true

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
            // Crystal's rounded corners would show the square blur surface; it is pulled inside them.
            readonly property int blurInset: Theme.crystal ? Math.ceil(Theme.panelRadius * 0.3) : 0
            // Eleven centres along the bar, except its Start menu on a horizontal bar, which geometry
            // pins to the left screen corner (pinnedStart). Crystal stays under the widget that opened the panel,
            // 8 px away from the screen edges, or centred when there is no room for that margin.
            readonly property real along: {
                const side = BarGeometry.vertical(host.position);
                const extent = side ? backdrop.height : backdrop.width;
                if (Theme.eleven)
                    return extent / 2;
                if (!Theme.crystal)
                    return host.along;
                const half = Math.min(side ? implicitHeight : implicitWidth, extent) / 2;
                const margin = Math.min(8, extent / 2 - half);
                return Math.max(half + margin, Math.min(host.along, extent - half - margin));
            }
            readonly property var geometry: BarGeometry.panelRect(host.position, along, host.edge,
                Qt.size(backdrop.width, backdrop.height), Qt.size(implicitWidth, implicitHeight), host.centered,
                host.pinnedStart ? Theme.panelGap : undefined)
            visible: host.panelItem !== null
            x: geometry.x
            y: geometry.y
            width: geometry.width
            height: geometry.height
            implicitWidth: host.panelItem ? host.panelItem.implicitWidth + 2 * contentInset : 0
            implicitHeight: host.panelItem ? host.panelItem.implicitHeight + 2 * contentInset : 0
            Keys.onEscapePressed: host.close()
            // Only the drawing moves: x and y, and with them the blur surface, stay put.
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
                    "gpu", "cpu", "memory", "battery", "bluetooth", "network", "audio", "brightness", "display"
                ].includes(host.shownId)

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
                objectName: "panelOutline"
                anchors.fill: parent
                color: Theme.clear
                radius: Theme.panelRadius
                border.width: Theme.floatingPanels ? 1 : Theme.borderWidth
                border.color: Theme.floatingPanels ? Theme.panelOutline : Theme.accent
            }
        }
    }

    // The blur surface follows the panel geometry behind the input overlay.
    PanelWindow {
        id: panelBlur
        screen: host.targetScreen
        visible: backdrop.visible && panel.width > 2 * panel.blurInset && panel.height > 2 * panel.blurInset
            && Theme.panelBlur && Boolean(Quickshell.env("SWAYSOCK"))
        anchors { top: true; left: true }
        margins { top: Math.round(panel.y) + panel.blurInset; left: Math.round(panel.x) + panel.blurInset }
        implicitWidth: panel.width - 2 * panel.blurInset
        implicitHeight: panel.height - 2 * panel.blurInset
        exclusionMode: ExclusionMode.Ignore
        WlrLayershell.layer: WlrLayer.Top
        WlrLayershell.namespace: "swayshell-panel-glass"
        mask: Region {}
        surfaceFormat.opaque: false
        color: Theme.clear
    }
}
