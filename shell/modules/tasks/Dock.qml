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

    function showMenu(button: var): void {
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
    }

    // Full size under the pointer, fading to none two slots away. Slots do not
    // move or grow, so the targets stay put and the window keeps its size.
    function magnification(index: int): real {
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
            id: buttons
            // By number: a new list of the same length, as after a title change, keeps the buttons and their open menu.
            model: dock.shown
            IconButton {
                id: button
                required property int index
                readonly property var modelData: dock.entries[index] ?? ({})
                objectName: "dockItem-" + index
                x: dock.vertical ? 0 : index * dock.slotSize
                y: dock.vertical ? index * dock.slotSize : 0
                width: dock.slotSize
                height: dock.slotSize
                externalSurface: true
                iconSize: dock.iconSize
                iconScale: dock.magnification(index)
                iconDetail: dock.magnify ? dock.magnifiedIconSize / dock.iconSize : 1
                icon: Icons.glyph("application")
                iconSource: dock.taskbar?.icon(modelData) ?? ""
                highlighted: modelData.active ?? modelData.window?.active === true
                urgent: modelData.urgent ?? modelData.window?.urgent === true
                description: Theme.plainText(modelData.window?.title || modelData.application?.name || "", 256)
                readonly property string noticeKey: TaskbarModel.noticeKey(modelData, dock.taskbar?.grouping)
                // The open menu lists what the entry held when it was opened.
                readonly property string menuKey: TaskbarModel.menuKey(modelData, dock.taskbar?.grouping)
                onMenuKeyChanged: if (contextMenu.parent === button) contextMenu.close()
                onFocusChanged: {
                    if (!focus) return;
                    dock.focusedButton = button;
                    dock.focusedKey = noticeKey;
                }
                // A list reordered between press and release puts another entry under the pointer.
                property string pressedKey: ""
                readonly property bool moved: pressedKey !== "" && pressedKey !== menuKey
                onClicked: {
                    if (moved) return;
                    dock.dismissed = noticeKey;
                    dock.taskbar?.activate(modelData);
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
                        dock.dismissed = button.noticeKey;
                        dock.taskbar?.secondaryActivate(button.modelData);
                    }
                }
                TapHandler {
                    acceptedButtons: Qt.RightButton
                    onTapped: {
                        dock.dismissed = button.noticeKey;
                        dock.showMenu(button);
                    }
                }
                Keys.onMenuPressed: dock.showMenu(button)
                Keys.onPressed: event => {
                    if (event.key === Qt.Key_F10 && (event.modifiers & Qt.ShiftModifier)) {
                        dock.showMenu(button);
                        event.accepted = true;
                    }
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
                HoverHandler {
                    id: titleHover
                    onHoveredChanged: if (hovered && dock.dismissed !== button.noticeKey) dock.dismissed = ""
                }
                TaskToolTip {
                    id: titleTip
                    readonly property var at: dock.popupOffset(button, implicitWidth, implicitHeight, true)
                    x: at.x
                    y: at.y
                    entry: button.modelData
                    taskbar: dock.taskbar
                    iconSource: button.iconSource
                    pointed: titleHover.hovered
                    suppressed: contextMenu.visible || dock.dismissed === button.noticeKey
                }
            }
        }
    }
}
