pragma ComponentBehavior: Bound
import QtQuick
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
    // The picker last opened. Each icon has its own, placed as its notice is: one shared and moved to
    // the icon on the click opened away from it.
    property var picker: null
    readonly property bool menuOpen: contextMenu.visible || picker?.visible === true
    readonly property alias dragging: reorder.dragging
    // The last notice shown: an autohidden dock stays while a window is picked in it.
    property var openNotice: null
    readonly property bool noticeOpen: openNotice?.visible === true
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
    // CrystalShell only: icons near the pointer grow; panels.animation turns it off.
    readonly property bool magnify: Theme.crystal && Theme.panelAnimation
    readonly property int magnifiedIconSize: 44
    // Pointer state along the dock, in content coordinates. Apart from the
    // handler so tests can drive it: offscreen, hover is unreliable.
    property bool pointing: pointer.hovered
    property real pointerAt: 0
    // Eases the magnification in and out; following the pointer is immediate.
    property real zoom: magnify && pointing ? 1 : 0
    Behavior on zoom {
        enabled: dock.magnify
        NumberAnimation { duration: 120; easing.type: Easing.OutCubic }
    }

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

    // Buttons built. Set by hand, to close the menu before a list of another length rebuilds them.
    property int shown: 0
    // Counts the rebuilds: a button reads it once built, so one about to be destroyed is told apart
    // after `shown` already holds the new length.
    property int generation: 0
    Component.onCompleted: shown = entries.length
    onEntriesChanged: {
        if (entries.length === shown) return;
        contextMenu.close();
        picker?.close();
        generation++;
        shown = entries.length;
    }

    // Icon whose notice was hidden by pressing it. Kept here: the buttons are rebuilt when the list changes length.
    property string dismissed: ""
    HoverHandler { onHoveredChanged: if (!hovered) dock.dismissed = "" }

    QtObject {
        id: menuState
        property var offset: null
    }

    ContextMenu {
        id: contextMenu
        objectName: "dockContextMenu"
        taskbar: dock.taskbar
        maximumHeight: dock.Screen.height - dock.thickness - 2 * Theme.panelGap
        // The list is laid out, or changes, after the menu was placed.
        onHeightChanged: dock.placeMenu()
        onWidthChanged: dock.placeMenu()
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

    function togglePicker(next: var, button: var): void {
        if (picker !== next) picker?.close();
        picker = next;
        next.toggle(button);
    }

    function showMenu(button: var): void {
        picker?.close();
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

    function closeMenu(): void {
        contextMenu.close();
        picker?.close();
    }

    // Full size under the pointer, fading to none two slots away. Slots do not
    // move or grow, so the targets stay put and the window keeps its size.
    function magnification(index: real): real {
        const reach = 2 * slotSize;
        const distance = Math.min(reach, Math.abs((index + 0.5) * slotSize - pointerAt));
        const weight = (1 + Math.cos(Math.PI * distance / reach)) / 2;
        return 1 + (magnifiedIconSize / iconSize - 1) * zoom * weight;
    }

    HoverHandler {
        id: pointer
        enabled: dock.magnify
    }
    // Keeps the last position while the magnification fades out.
    Binding {
        target: dock
        property: "pointerAt"
        when: pointer.hovered
        restoreMode: Binding.RestoreNone
        value: (dock.vertical ? pointer.point.position.y + viewport.contentY
            : pointer.point.position.x + viewport.contentX) - dock.padding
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
        // A pointer drag moves the icon, not the list: wheel and touchpad scroll, also while dragging.
        interactive: !reorder.allowed

        IconReorder {
            id: reorder
            view: viewport
            entries: dock.entries
            taskbar: dock.taskbar
            vertical: dock.vertical
            slot: dock.slotSize
            allowed: dock.taskbar?.dragReorder !== false
            onDraggingChanged: if (dragging) dock.picker?.close()
            onDropped: key => {
                const entry = dock.entries.find(item => item.key === key);
                if (entry) dock.dismissed = TaskbarModel.noticeKey(entry, dock.taskbar?.grouping);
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
            model: dock.shown
            IconButton {
                id: button
                required property int index
                readonly property var modelData: dock.entries[index] ?? ({})
                objectName: "dockItem-" + index
                x: dock.vertical ? 0 : reorder.place(index)
                y: dock.vertical ? reorder.place(index) : 0
                z: reorder.sourceIndex === index ? 1 : 0
                width: dock.slotSize
                height: dock.slotSize
                externalSurface: true
                iconSize: dock.iconSize
                // By the place the button is at now, which a drag changes.
                iconScale: dock.magnification((dock.vertical ? y : x) / dock.slotSize)
                iconDetail: dock.magnify ? dock.magnifiedIconSize / dock.iconSize : 1
                icon: Icons.glyph("application")
                iconSource: dock.taskbar?.icon(modelData) ?? ""
                highlighted: modelData.active ?? modelData.window?.active === true
                urgent: modelData.urgent ?? modelData.window?.urgent === true
                description: Theme.plainText(modelData.window?.title || modelData.application?.name || "", 256)
                readonly property int windowCount: modelData.windows?.length ?? 0
                // A group also says how many windows it holds.
                Accessible.name: windowCount > 1 ? I18n.t("taskbar.window_count",
                        {name: Theme.plainText(description, accessibleNameLimit), count: windowCount})
                    : Theme.plainText(description, accessibleNameLimit)
                readonly property string noticeKey: TaskbarModel.noticeKey(modelData, dock.taskbar?.grouping)
                // Rebuild this button belongs to; -1 until it is built.
                property int built: -1
                Component.onCompleted: built = dock.generation
                // Another entry lands under the pointer: the pressed one no longer hides its notice.
                // Not when the list changes length: those buttons are about to be rebuilt.
                onNoticeKeyChanged: {
                    windowPicker.close();
                    if (titleTip.pointed && built === dock.generation && dock.entries.length === dock.shown
                            && dock.dismissed !== noticeKey)
                        dock.dismissed = "";
                }
                // The open menu lists what the entry held when it was opened.
                readonly property string menuKey: TaskbarModel.menuKey(modelData, dock.taskbar?.grouping)
                onMenuKeyChanged: if (contextMenu.parent === button) contextMenu.close()
                // A list reordered between press and release puts another entry under the pointer.
                property string pressedKey: ""
                readonly property bool moved: pressedKey !== "" && pressedKey !== menuKey
                onClicked: {
                    if (moved) return;
                    dock.dismissed = noticeKey;
                    if (TaskbarModel.asksWindow(modelData)) {
                        dock.togglePicker(windowPicker, button);
                        return;
                    }
                    dock.picker?.close();
                    dock.taskbar?.activate(modelData);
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
                        dock.dismissed = button.noticeKey;
                        dock.picker?.close();
                        dock.taskbar?.secondaryActivate(button.modelData);
                    }
                }
                TapHandler {
                    acceptedButtons: Qt.RightButton
                    onTapped: {
                        if (button.moved) return;
                        dock.dismissed = button.noticeKey;
                        dock.showMenu(button);
                    }
                }
                Rectangle {
                    objectName: "dockSurface"
                    anchors.fill: parent
                    anchors.margins: 2
                    z: -1
                    radius: Theme.controlRadius
                    color: button.hovered || button.activeFocus ? Theme.panelOutline : Theme.clear
                }
                WindowStack {
                    objectName: "dockStack"
                    // Inside the hover and focus background.
                    anchors.margins: 2
                    count: button.windowCount
                    iconSize: dock.iconSize * button.iconScale
                    ink: !button.highlighted ? Theme.text
                        // 0.8: the opacity of the mark at rest.
                        : !lifted ? Theme.fadedMarkInk(Theme.accent, Theme.text, Theme.base, Theme.panelAlpha,
                            Theme.clear, 0.8)
                        : Theme.markInk(Theme.accent, Theme.text, Theme.base, Theme.panelAlpha, Theme.panelOutline)
                    lifted: button.hovered || button.activeFocus
                    keepMark: dock.magnify
                    towardsLeft: dock.position === "right"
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
                HoverHandler {
                    id: titleHover
                    onHoveredChanged: if (hovered && dock.dismissed !== button.noticeKey) dock.dismissed = ""
                }
                TaskPicker {
                    id: windowPicker
                    objectName: "dockPicker"
                    readonly property var at: dock.popupOffset(button, implicitWidth, implicitHeight, true)
                    x: at.x
                    y: at.y
                    taskbar: dock.taskbar
                    maximumHeight: dock.Screen.height - dock.thickness - 2 * Theme.panelGap
                }
                TaskToolTip {
                    id: titleTip
                    objectName: "dockToolTip"
                    readonly property var at: dock.popupOffset(button, implicitWidth, implicitHeight, true)
                    x: at.x
                    y: at.y
                    entry: button.modelData
                    taskbar: dock.taskbar
                    iconSource: button.iconSource
                    pointed: titleHover.hovered
                    suppressed: dock.menuOpen || reorder.dragging || dock.dismissed === button.noticeKey
                    onVisibleChanged: if (visible) dock.openNotice = titleTip
                }
            }
        }
    }
}
