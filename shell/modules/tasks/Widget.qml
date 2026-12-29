pragma ComponentBehavior: Bound
import QtQuick
// Qualified: Controls has its own ContextMenu type, which would hide ours.
import QtQuick.Controls.Basic as Controls
import qs.core
import qs.ui
import "../../core/TaskbarModel.js" as TaskbarModel

BarModule {
    id: widget
    readonly property alias contextMenu: contextMenu
    readonly property var taskbar: services?.taskbar
    readonly property var entries: taskbar?.items ?? []
    readonly property int maxItems: Number.isInteger(settings["max-items"])
        ? Math.max(1, Math.min(20, settings["max-items"])) : 8
    readonly property int iconSize: Theme.eleven ? Math.max(Theme.scaled(12), Math.min(Theme.scaled(24), Theme.controlHeight - Theme.scaled(8))) : 0
    readonly property real naturalSlotWidth: Math.max(
        Theme.barControlWidth(Theme.barIconInk, true, false, false), Theme.eleven ? iconSize + Theme.scaled(16) : 0)
    // A vertical bar is Theme.barHeight wide: a wider slot would clip the Eleven surface.
    readonly property real slotWidth: Theme.eleven && vertical
        ? Math.min(naturalSlotWidth, Theme.barHeight) : naturalSlotWidth
    // Offset last given to the context menu.
    readonly property var lastMenuOffset: menuState.offset
    readonly property int slots: Math.min(entries.length, maxItems)
    available: entries.length > 0
    implicitWidth: vertical ? slotWidth : slots * slotWidth
    implicitHeight: vertical ? slots * Theme.controlHeight : Theme.controlHeight

    QtObject {
        id: menuState
        property var offset: null
    }

    ContextMenu {
        id: contextMenu
        objectName: "taskbarContextMenu"
        taskbar: widget.taskbar
    }

    // Menus and tooltips open away from the bar, towards the middle of the screen, clear of every icon.
    function popupOffset(button: var, popupWidth: real, popupHeight: real, centered: bool): var {
        const side = barPosition === "left" || barPosition === "right";
        // The button sits in the middle of the bar: also clear the rest of its thickness.
        const gap = Theme.panelGap
            + Math.max(0, Math.ceil((Theme.barHeight - (side ? button.width : button.height)) / 2));
        const x = barPosition === "left" ? button.width + gap
            : barPosition === "right" ? -popupWidth - gap
            : centered ? Math.round((button.width - popupWidth) / 2) : 0;
        const y = barPosition === "top" ? button.height + gap
            : barPosition === "bottom" ? -popupHeight - gap
            : centered ? Math.round((button.height - popupHeight) / 2) : 0;
        return {x: x, y: y};
    }

    function showMenu(button: var): void {
        if (suppressClick) return;
        contextMenu.entry = button.modelData;
        // The menu has no height until its list is laid out.
        contextMenu.contentItem.forceLayout();
        const at = popupOffset(button, contextMenu.implicitWidth, contextMenu.implicitHeight, false);
        menuState.offset = at;
        contextMenu.popup(button, at.x, at.y);
    }

    Flickable {
        id: viewport
        objectName: "taskbarViewport"
        anchors.fill: parent
        clip: true
        contentWidth: widget.vertical ? width : widget.entries.length * widget.slotWidth
        contentHeight: widget.vertical ? widget.entries.length * Theme.controlHeight : height
        flickableDirection: widget.vertical ? Flickable.VerticalFlick : Flickable.HorizontalFlick
        boundsBehavior: Flickable.StopAtBounds

        WheelHandler {
            onWheel: event => {
                const delta = (event.angleDelta.y || event.angleDelta.x) / 120;
                if (widget.vertical)
                    viewport.contentY = Math.max(0, Math.min(viewport.contentHeight - viewport.height,
                        viewport.contentY - delta * Theme.controlHeight));
                else
                    viewport.contentX = Math.max(0, Math.min(viewport.contentWidth - viewport.width,
                        viewport.contentX - delta * widget.slotWidth));
                event.accepted = true;
            }
        }

        Repeater {
            model: widget.entries
            IconButton {
                id: button
                required property var modelData
                required property int index
                objectName: "taskbarItem-" + index
                x: !widget.vertical ? index * widget.slotWidth
                    : Theme.eleven ? Math.round((viewport.width - width) / 2) : 0
                y: widget.vertical ? index * Theme.controlHeight : 0
                width: widget.slotWidth
                height: Theme.controlHeight
                compact: true
                externalSurface: Theme.eleven
                iconSize: widget.iconSize
                icon: Icons.glyph("application")
                iconSource: widget.taskbar?.icon(modelData) ?? ""
                highlighted: modelData.active ?? modelData.window?.active === true
                urgent: modelData.urgent ?? modelData.window?.urgent === true
                description: Theme.plainText(modelData.window?.title || modelData.application?.name || "", 256)
                onClicked: if (!widget.suppressClick) widget.taskbar?.activate(modelData)

                TapHandler {
                    acceptedButtons: Qt.MiddleButton
                    onTapped: if (!widget.suppressClick) widget.taskbar?.secondaryActivate(button.modelData)
                }
                TapHandler {
                    acceptedButtons: Qt.RightButton
                    onTapped: widget.showMenu(button)
                }
                Keys.onMenuPressed: widget.showMenu(button)
                Keys.onPressed: event => {
                    if (event.key === Qt.Key_F10 && (event.modifiers & Qt.ShiftModifier)) {
                        widget.showMenu(button);
                        event.accepted = true;
                    }
                }
                Rectangle {
                    objectName: "taskbarSurface"
                    anchors.fill: parent
                    anchors.margins: Theme.scaled(2)
                    z: -1
                    radius: Theme.controlRadius
                    visible: Theme.eleven
                    color: button.hovered || button.activeFocus ? Theme.barHover
                        : button.highlighted ? Theme.barSoftFill : Theme.clear
                }
                Rectangle {
                    objectName: "taskbarIndicator"
                    anchors.bottom: parent.bottom
                    anchors.bottomMargin: Theme.eleven
                        ? Math.max(1, Math.min(Theme.scaled(4), (button.height - widget.iconSize) / 2 - Theme.scaled(3))) : 0
                    anchors.horizontalCenter: parent.horizontalCenter
                    width: Theme.scaled(button.highlighted ? (Theme.eleven ? 16 : 12) : 6)
                    height: Theme.scaled(Theme.eleven ? 3 : 2)
                    radius: Math.min(height / 2, (Theme.eleven ? 1.5 : 1) * Theme.textScale / 100)
                    visible: !!button.modelData.window
                    color: button.urgent ? Theme.warning : button.highlighted ? Theme.barAccent : Theme.muted
                }
                HoverHandler { id: titleHover }
                PlainToolTip {
                    objectName: "taskbarToolTip"
                    readonly property var at: widget.popupOffset(button, implicitWidth, implicitHeight, true)
                    // A window of its own: the bar surface is too small to hold it.
                    popupType: Controls.Popup.Window
                    x: at.x
                    y: at.y
                    visible: titleHover.hovered && !contextMenu.visible
                    description: [TaskbarModel.details(button.modelData, text => Theme.plainText(text, 512)), I18n.t(
                        TaskbarModel.opensWindow(button.modelData) ? "taskbar.group_hint" : "taskbar.menu_hint")]
                        .filter(Boolean).join("\n")
                }
            }
        }
    }
}
