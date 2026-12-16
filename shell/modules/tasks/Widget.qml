pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui

BarModule {
    id: widget
    readonly property alias contextMenu: contextMenu
    readonly property var taskbar: services?.taskbar
    readonly property var entries: taskbar?.items ?? []
    readonly property int maxItems: Number.isInteger(settings["max-items"])
        ? Math.max(1, Math.min(20, settings["max-items"])) : 8
    readonly property real slotWidth: Theme.barControlWidth(Theme.barIconInk, true, false, false)
    readonly property int slots: Math.min(entries.length, maxItems)
    available: entries.length > 0
    implicitWidth: vertical ? slotWidth : slots * slotWidth
    implicitHeight: vertical ? slots * Theme.controlHeight : Theme.controlHeight

    ContextMenu {
        id: contextMenu
        objectName: "taskbarContextMenu"
        taskbar: widget.taskbar
    }

    function showMenu(button: var): void {
        if (suppressClick) return;
        contextMenu.entry = button.modelData;
        contextMenu.popup(button, 0, button.height);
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
                icon: Icons.glyph("application")
                iconSource: widget.taskbar?.icon(modelData) ?? ""
                highlighted: modelData.active ?? modelData.window?.active === true
                urgent: modelData.urgent ?? modelData.window?.urgent === true
                description: Theme.plainText(modelData.window?.title || modelData.application?.name || "", 256)
                onClicked: if (!widget.suppressClick) widget.taskbar?.activate(modelData)

                TapHandler {
                    acceptedButtons: Qt.MiddleButton
                    onTapped: if (!widget.suppressClick) widget.taskbar?.close(button.modelData)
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
                    objectName: "taskbarIndicator"
                    anchors.bottom: parent.bottom
                    anchors.horizontalCenter: parent.horizontalCenter
                    width: button.highlighted ? 12 : 6
                    height: 2
                    radius: 1
                    visible: !!button.modelData.window
                    color: button.urgent ? Theme.warning : button.highlighted ? Theme.barAccent : Theme.muted
                }
                HoverHandler { id: titleHover }
                PlainToolTip {
                    visible: titleHover.hovered
                    description: button.description + "\n" + I18n.t("taskbar.menu_hint")
                }
            }
        }
    }
}
