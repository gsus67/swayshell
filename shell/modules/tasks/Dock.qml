pragma ComponentBehavior: Bound
import QtQuick
// Qualified: Controls has its own ContextMenu type, which would hide ours.
import QtQuick.Controls.Basic as Controls
import qs.core
import qs.ui
import "../../core/BarGeometry.js" as BarGeometry
import "../../core/TaskbarModel.js" as TaskbarModel

Rectangle {
    id: dock

    property var taskbar: null
    // Screen edge the dock sits on: top, right, bottom or left.
    property string position: "bottom"
    readonly property alias contextMenu: contextMenu
    readonly property bool menuOpen: contextMenu.visible
    readonly property var entries: taskbar?.items ?? []
    readonly property int count: entries.length
    readonly property bool vertical: BarGeometry.vertical(position)
    readonly property int iconSize: 32
    readonly property int slotSize: iconSize + 16
    readonly property int padding: Math.max(4, Math.round(Theme.spacing / 2))
    readonly property int thickness: slotSize + 2 * padding
    // Length needed to show every entry.
    readonly property real length: count * slotSize + 2 * padding
    // Offset last given to the context menu.
    readonly property var lastMenuOffset: menuState.offset

    implicitWidth: vertical ? thickness : length
    implicitHeight: vertical ? length : thickness
    radius: Theme.panelRadius
    color: Theme.panelBackground
    border.width: Theme.borderWidth
    border.color: Theme.panelOutline
    Accessible.role: Accessible.ToolBar
    Accessible.name: I18n.t("dock.title")
    onVerticalChanged: {
        viewport.contentX = 0;
        viewport.contentY = 0;
    }

    QtObject {
        id: menuState
        property var offset: null
    }

    ContextMenu {
        id: contextMenu
        objectName: "dockContextMenu"
        taskbar: dock.taskbar
    }

    // Menus and tooltips open away from the screen edge.
    function popupOffset(button: var, popupWidth: real, popupHeight: real, centered: bool): var {
        const gap = dock.padding + Theme.panelGap;
        const x = position === "left" ? button.width + gap
            : position === "right" ? -popupWidth - gap
            : centered ? (button.width - popupWidth) / 2 : 0;
        const y = position === "top" ? button.height + gap
            : position === "bottom" ? -popupHeight - gap
            : centered ? (button.height - popupHeight) / 2 : 0;
        return {x: x, y: y};
    }

    function showMenu(button: var): void {
        contextMenu.entry = button.modelData;
        // The menu has no height until its list is laid out.
        contextMenu.contentItem.forceLayout();
        const at = popupOffset(button, contextMenu.implicitWidth, contextMenu.implicitHeight, false);
        menuState.offset = at;
        contextMenu.popup(button, at.x, at.y);
    }

    function closeMenu(): void {
        contextMenu.close();
    }

    Flickable {
        id: viewport
        objectName: "dockViewport"
        anchors.fill: parent
        anchors.margins: dock.padding
        clip: true
        contentWidth: dock.vertical ? width : dock.count * dock.slotSize
        contentHeight: dock.vertical ? dock.count * dock.slotSize : height
        flickableDirection: dock.vertical ? Flickable.VerticalFlick : Flickable.HorizontalFlick
        boundsBehavior: Flickable.StopAtBounds

        WheelHandler {
            onWheel: event => {
                const delta = (event.angleDelta.y || event.angleDelta.x) / 120;
                if (dock.vertical)
                    viewport.contentY = Math.max(0, Math.min(viewport.contentHeight - viewport.height,
                        viewport.contentY - delta * dock.slotSize));
                else
                    viewport.contentX = Math.max(0, Math.min(viewport.contentWidth - viewport.width,
                        viewport.contentX - delta * dock.slotSize));
                event.accepted = true;
            }
        }

        Repeater {
            model: dock.entries
            IconButton {
                id: button
                required property var modelData
                required property int index
                objectName: "dockItem-" + index
                x: dock.vertical ? 0 : index * dock.slotSize
                y: dock.vertical ? index * dock.slotSize : 0
                width: dock.slotSize
                height: dock.slotSize
                externalSurface: true
                iconSize: dock.iconSize
                icon: Icons.glyph("application")
                iconSource: dock.taskbar?.icon(modelData) ?? ""
                highlighted: modelData.active ?? modelData.window?.active === true
                urgent: modelData.urgent ?? modelData.window?.urgent === true
                description: Theme.plainText(modelData.window?.title || modelData.application?.name || "", 256)
                onClicked: dock.taskbar?.activate(modelData)

                TapHandler {
                    acceptedButtons: Qt.MiddleButton
                    onTapped: dock.taskbar?.secondaryActivate(button.modelData)
                }
                TapHandler {
                    acceptedButtons: Qt.RightButton
                    onTapped: dock.showMenu(button)
                }
                Rectangle {
                    anchors.fill: parent
                    anchors.margins: 2
                    z: -1
                    radius: Theme.controlRadius
                    color: button.hovered || button.activeFocus ? Theme.panelOutline : Theme.clear
                }
                // Sits on the side of the button that faces the screen edge.
                Rectangle {
                    objectName: "dockIndicator"
                    readonly property int extent: button.highlighted ? 16 : 6
                    width: dock.vertical ? 3 : extent
                    height: dock.vertical ? extent : 3
                    x: dock.position === "left" ? 1
                        : dock.position === "right" ? button.width - width - 1 : (button.width - width) / 2
                    y: dock.position === "top" ? 1
                        : dock.position === "bottom" ? button.height - height - 1 : (button.height - height) / 2
                    radius: 1.5
                    visible: !!button.modelData.window
                    color: button.urgent ? Theme.warning : button.highlighted ? Theme.accent : Theme.muted
                }
                HoverHandler { id: titleHover }
                PlainToolTip {
                    id: titleTip
                    readonly property var at: dock.popupOffset(button, implicitWidth, implicitHeight, true)
                    // A window of its own: the dock surface is too small to hold it.
                    popupType: Controls.Popup.Window
                    x: at.x
                    y: at.y
                    visible: titleHover.hovered && !contextMenu.visible
                    description: button.description + "\n" + I18n.t(
                        TaskbarModel.opensWindow(button.modelData) ? "taskbar.group_hint" : "taskbar.menu_hint")
                }
            }
        }
    }
}
