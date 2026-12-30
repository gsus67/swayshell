pragma ComponentBehavior: Bound
import QtQuick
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

    // Buttons are slots: the keyboard focus goes along with its application when the list is reordered.
    property Item focusedButton: null
    property string focusedKey: ""
    // Buttons built. Set by hand, to read the focus before a list of another length rebuilds them.
    property int shown: 0
    Component.onCompleted: shown = entries.length
    onEntriesChanged: {
        const key = focusedButton?.focus ? focusedKey : "";
        if (entries.length !== shown) {
            contextMenu.close();
            shown = entries.length;
        }
        if (key) followFocus(key);
    }

    function followFocus(key: string): void {
        const index = entries.findIndex(item => TaskbarModel.noticeKey(item, taskbar?.grouping) === key);
        const target = buttons.itemAt(index);
        if (target) {
            if (target !== focusedButton) target.forceActiveFocus();
        } else if (focusedButton?.focus) {
            // Its application is gone: the focus stays in the slot, which now holds another one.
            focusedKey = TaskbarModel.noticeKey(entries[focusedButton.index] ?? ({}), taskbar?.grouping);
        }
    }

    // Icon whose notice was hidden by pressing it. Kept here: the buttons are rebuilt when the list changes length.
    property string dismissed: ""
    HoverHandler { onHoveredChanged: if (!hovered) widget.dismissed = "" }

    QtObject {
        id: menuState
        property var offset: null
    }

    ContextMenu {
        id: contextMenu
        objectName: "taskbarContextMenu"
        taskbar: widget.taskbar
        maximumHeight: widget.Screen.height - Theme.barHeight - widget.barMargin - 2 * Theme.panelGap
        // The list is laid out, or changes, after the menu was placed.
        onHeightChanged: widget.placeMenu()
        onWidthChanged: widget.placeMenu()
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
        contextMenu.contentItem.positionViewAtBeginning();
        const at = popupOffset(button, contextMenu.implicitWidth, contextMenu.implicitHeight, false);
        menuState.offset = at;
        contextMenu.popup(button, at.x, at.y);
        placeMenu();
    }

    // Moves the open menu to where its current size fits.
    function placeMenu(): void {
        const button = contextMenu.parent;
        if (!contextMenu.visible || !button) return;
        const at = popupOffset(button, contextMenu.width, contextMenu.height, false);
        menuState.offset = at;
        contextMenu.x = at.x;
        contextMenu.y = at.y;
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
            id: buttons
            // By number: a new list of the same length, as after a title change, keeps the buttons and their open menu.
            model: widget.shown
            IconButton {
                id: button
                required property int index
                readonly property var modelData: widget.entries[index] ?? ({})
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
                readonly property string noticeKey: TaskbarModel.noticeKey(modelData, widget.taskbar?.grouping)
                // The open menu lists what the entry held when it was opened.
                readonly property string menuKey: TaskbarModel.menuKey(modelData, widget.taskbar?.grouping)
                onMenuKeyChanged: if (contextMenu.parent === button) contextMenu.close()
                onFocusChanged: {
                    if (!focus) return;
                    widget.focusedButton = button;
                    widget.focusedKey = noticeKey;
                }
                // A list reordered between press and release puts another entry under the pointer.
                property string pressedKey: ""
                readonly property bool moved: pressedKey !== "" && pressedKey !== menuKey
                onClicked: {
                    if (moved) return;
                    widget.dismissed = noticeKey;
                    if (!widget.suppressClick) widget.taskbar?.activate(modelData);
                }

                TapHandler {
                    acceptedButtons: Qt.LeftButton | Qt.MiddleButton
                    // Forgotten once the release is handled: the keyboard has no press to compare with.
                    onPressedChanged: {
                        if (pressed) button.pressedKey = button.menuKey;
                        else Qt.callLater(() => { if (button) button.pressedKey = ""; });
                    }
                }
                TapHandler {
                    acceptedButtons: Qt.MiddleButton
                    onTapped: {
                        if (button.moved) return;
                        widget.dismissed = button.noticeKey;
                        if (!widget.suppressClick) widget.taskbar?.secondaryActivate(button.modelData);
                    }
                }
                TapHandler {
                    acceptedButtons: Qt.RightButton
                    onTapped: {
                        widget.dismissed = button.noticeKey;
                        widget.showMenu(button);
                    }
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
                HoverHandler {
                    id: titleHover
                    onHoveredChanged: if (hovered && widget.dismissed !== button.noticeKey) widget.dismissed = ""
                }
                TaskToolTip {
                    objectName: "taskbarToolTip"
                    readonly property var at: widget.popupOffset(button, implicitWidth, implicitHeight, true)
                    x: at.x
                    y: at.y
                    entry: button.modelData
                    taskbar: widget.taskbar
                    iconSource: button.iconSource
                    pointed: titleHover.hovered
                    suppressed: contextMenu.visible || widget.dismissed === button.noticeKey
                }
            }
        }
    }
}
