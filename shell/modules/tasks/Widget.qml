pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui
import "../../core/TaskbarModel.js" as TaskbarModel

BarModule {
    id: widget
    readonly property alias contextMenu: contextMenu
    readonly property alias picker: windowPicker
    // The bar takes the keyboard while this is true.
    readonly property bool menuOpen: contextMenu.visible || windowPicker.visible
    readonly property var taskbar: services?.taskbar
    readonly property var entries: taskbar?.items ?? []
    readonly property int maxItems: Number.isInteger(settings["max-items"])
        ? Math.max(1, Math.min(20, settings["max-items"])) : 8
    readonly property int iconSize: Theme.eleven ? Math.max(Theme.scaled(12), Math.min(Theme.scaled(24), Theme.controlHeight - Theme.scaled(8))) : 0
    readonly property real controlWidth: Theme.barControlWidth(Theme.barIconInk, true, false, false)
    // Room beside the icon for the edges of a group, two pixels clear of it.
    readonly property real naturalSlotWidth: Math.max(controlWidth,
        Theme.eleven ? iconSize + Theme.scaled(20) : Theme.barIconInk + Theme.scaled(12))
    // A vertical bar is Theme.barHeight wide: a wider slot would clip the Eleven surface.
    readonly property real slotWidth: !vertical ? naturalSlotWidth
        : Math.min(naturalSlotWidth, Theme.eleven ? Theme.barHeight : Math.max(controlWidth, Theme.barHeight))
    // Offset last given to the context menu.
    readonly property var lastMenuOffset: menuState.offset
    readonly property int slots: Math.min(entries.length, maxItems)
    available: entries.length > 0
    implicitWidth: vertical ? slotWidth : slots * slotWidth
    implicitHeight: vertical ? slots * Theme.controlHeight : Theme.controlHeight

    // Buttons built. Set by hand, to close the menu before a list of another length rebuilds them.
    property int shown: 0
    // Counts the rebuilds: a button reads it once built, so one about to be destroyed is told apart
    // after `shown` already holds the new length.
    property int generation: 0
    Component.onCompleted: shown = entries.length
    onEntriesChanged: {
        if (entries.length === shown) return;
        contextMenu.close();
        windowPicker.close();
        generation++;
        shown = entries.length;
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

    function barGap(button: var): int {
        const side = barPosition === "left" || barPosition === "right";
        const extent = button ? (side ? button.width : button.height) : Theme.controlHeight;
        return Theme.panelGap + Math.max(0, Math.ceil((Theme.barHeight - extent) / 2));
    }

    TaskPicker {
        id: windowPicker
        objectName: "taskbarPicker"
        edge: widget.barPosition
        gap: widget.barGap(target)
        taskbar: widget.taskbar
        maximumHeight: widget.Screen.height - Theme.barHeight - widget.barMargin - 2 * Theme.panelGap
        onVisibleChanged: if (visible) widget.forceActiveFocus()
    }
    Keys.onPressed: event => windowPicker.handleKey(event)

    function closeMenu(): void {
        contextMenu.close();
        windowPicker.close();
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
        windowPicker.close();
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
        // A pointer drag moves the icon, not the list: wheel and touchpad scroll, also while dragging.
        interactive: !reorder.allowed

        IconReorder {
            id: reorder
            view: viewport
            entries: widget.entries
            taskbar: widget.taskbar
            vertical: widget.vertical
            slot: widget.vertical ? Theme.controlHeight : widget.slotWidth
            allowed: widget.taskbar?.dragReorder !== false
            onDraggingChanged: if (dragging) windowPicker.close()
            onDropped: key => {
                const entry = widget.entries.find(item => item.key === key);
                if (entry) widget.dismissed = TaskbarModel.noticeKey(entry, widget.taskbar?.grouping);
            }
        }

        TouchScroll { list: reorder }

        // A WheelHandler listens to one axis. Each takes its own events, so a diagonal one counts once.
        WheelHandler {
            acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
            onWheel: event => {
                if (event.angleDelta.y !== 0) reorder.scroll(event.angleDelta);
                event.accepted = true;
            }
        }

        WheelHandler {
            orientation: Qt.Horizontal
            acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
            onWheel: event => {
                if (event.angleDelta.y === 0) reorder.scroll(event.angleDelta);
                event.accepted = true;
            }
        }

        Repeater {
            // By number: a new list of the same length, as after a title change, keeps the buttons and their open menu.
            model: widget.shown
            IconButton {
                id: button
                required property int index
                readonly property var modelData: widget.entries[index] ?? ({})
                objectName: "taskbarItem-" + index
                x: !widget.vertical ? reorder.place(index)
                    : Theme.eleven ? Math.round((viewport.width - width) / 2) : 0
                y: widget.vertical ? reorder.place(index) : 0
                z: reorder.sourceIndex === index ? 1 : 0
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
                readonly property int windowCount: modelData.windows?.length ?? 0
                // A group also says how many windows it holds.
                Accessible.name: windowCount > 1 ? I18n.t("taskbar.window_count",
                        {name: Theme.plainText(description, accessibleNameLimit), count: windowCount})
                    : Theme.plainText(description, accessibleNameLimit)
                readonly property string noticeKey: TaskbarModel.noticeKey(modelData, widget.taskbar?.grouping)
                // Rebuild this button belongs to; -1 until it is built.
                property int built: -1
                Component.onCompleted: built = widget.generation
                // Another entry lands under the pointer: the pressed one no longer hides its notice.
                // Not when the list changes length: those buttons are about to be rebuilt.
                onNoticeKeyChanged: {
                    if (windowPicker.target === button) windowPicker.close();
                    if (titleTip.pointed && built === widget.generation && widget.entries.length === widget.shown
                            && widget.dismissed !== noticeKey)
                        widget.dismissed = "";
                }
                // The open menu lists what the entry held when it was opened.
                readonly property string menuKey: TaskbarModel.menuKey(modelData, widget.taskbar?.grouping)
                onMenuKeyChanged: if (contextMenu.parent === button) contextMenu.close()
                // A list reordered between press and release puts another entry under the pointer.
                property string pressedKey: ""
                readonly property bool moved: pressedKey !== "" && pressedKey !== menuKey
                onClicked: {
                    if (moved) return;
                    widget.dismissed = noticeKey;
                    if (widget.suppressClick) return;
                    if (TaskbarModel.asksWindow(modelData)) {
                        windowPicker.toggle(button);
                        return;
                    }
                    windowPicker.close();
                    widget.taskbar?.activate(modelData);
                }

                TapHandler {
                    acceptedButtons: Qt.LeftButton | Qt.MiddleButton | Qt.RightButton
                    // Forgotten once the release is handled: the keyboard has no press to compare with.
                    onPressedChanged: {
                        if (pressed) {
                            // A pending forget from the previous release must not clear this press.
                            pressForgetLater.stop();
                            button.pressedKey = button.menuKey;
                        } else {
                            pressForgetLater.restart();
                        }
                    }
                }
                Timer {
                    id: pressForgetLater
                    interval: 0
                    onTriggered: button.pressedKey = ""
                }
                TapHandler {
                    acceptedButtons: Qt.MiddleButton
                    onTapped: {
                        if (button.moved) return;
                        widget.dismissed = button.noticeKey;
                        windowPicker.close();
                        if (!widget.suppressClick) widget.taskbar?.secondaryActivate(button.modelData);
                    }
                }
                TapHandler {
                    acceptedButtons: Qt.RightButton
                    onTapped: {
                        if (button.moved) return;
                        widget.dismissed = button.noticeKey;
                        widget.showMenu(button);
                    }
                }
                // Rounded to a whole pixel, the glyph would stand closer to the edges of its group.
                exactGlyphCenter: true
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
                WindowStack {
                    objectName: "taskbarStack"
                    // Inside the hover and focus background: Eleven's surface, else the button.
                    anchors.margins: Theme.eleven ? Theme.scaled(2) : 0
                    count: button.windowCount
                    iconSize: widget.iconSize > 0 ? widget.iconSize : Theme.barIconInk
                    ink: button.accentFilled ? Theme.accentText
                        : !button.highlighted ? Theme.barForeground
                        // 0.8: the opacity of the faintest card at rest.
                        : !lifted ? Theme.fadedMarkInk(Theme.barAccent, Theme.barForeground, Theme.barTint,
                            Theme.barAlpha, Theme.eleven ? Theme.barSoftFill : Theme.clear, 0.8)
                        : Theme.markInk(Theme.barAccent, Theme.barForeground,
                            Theme.barTint, Theme.barAlpha, Theme.barHover)
                    lifted: button.hovered || button.activeFocus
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
                    id: titleTip
                    objectName: "taskbarToolTip"
                    target: button
                    edge: widget.barPosition
                    gap: widget.barGap(button)
                    entry: button.modelData
                    taskbar: widget.taskbar
                    iconSource: button.iconSource
                    pointed: titleHover.hovered
                    suppressed: widget.menuOpen || reorder.dragging || widget.dismissed === button.noticeKey
                }
            }
        }
    }
}
