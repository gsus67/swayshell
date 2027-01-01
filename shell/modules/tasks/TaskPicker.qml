pragma ComponentBehavior: Bound
import QtQuick
// Qualified: Controls has its own ContextMenu type, which would hide ours.
import QtQuick.Controls.Basic as Controls
import qs.core
import qs.ui
import "../../core/TaskbarModel.js" as TaskbarModel

// Opened by a click on an icon that holds several windows: the cards of the hover notice, one for every
// window, kept open until one is picked, Escape, a click outside or another click on the icon.
// Anchored as a Wayland popup window so the compositor centres it over the icon in real screen coordinates.
AnchoredPopup {
    id: picker
    property var taskbar: null
    // Height of the screen left for the popup; set by the surface that opens it.
    property real maximumHeight: 0
    // The icon that opened it gives the windows: the cards follow it while the popup is open.
    readonly property var entry: target?.modelData ?? null
    readonly property string iconSource: target?.iconSource ?? ""
    readonly property var windows: entry?.windows ?? (entry?.window ? [entry.window] : [])
    // Their ids, as text: a tree read or a new title gives new objects for the same windows.
    readonly property string windowIds: windows.map(window => String(window.id)).join(" ")
    readonly property ListModel rows: ListModel {}
    // After the new cards have been built.
    readonly property Timer keyboardLater: Timer {
        interval: 0
        onTriggered: picker.keepKeyboard()
    }
    // The card that last had the keyboard.
    property int current: 0
    // A window was closed from the popup: Sway moves the others, and their cards keep their picture.
    property bool holding: false
    // Meanwhile the popup does not shrink: placed again, it could slip from under the pointer.
    property real heldWidth: 0
    property real heldHeight: 0
    property int heldPictureHeight: 0
    // With more cards than the screen holds, they scroll beside a bar of their own.
    readonly property bool scrolls: maximumHeight > 0 && grid.full.height > maximumHeight - 2 * padding
    readonly property real gutter: scrolls ? scrollBar.implicitWidth + Theme.menuRowSpacing : 0

    readonly property int columns: Math.max(1, Math.min(windows.length, 3))
    readonly property real screenWidth: target?.Screen.width ?? 0
    readonly property real screenHeight: target?.Screen.height ?? 0
    readonly property int cardGap: Theme.scaled(8)
    readonly property int cardPadding: Math.max(Theme.scaled(8), Theme.borderWidth + 2)
    readonly property int padding: cardPadding
    readonly property int leftPadding: padding
    readonly property int topPadding: padding
    readonly property int widestPicture: screenWidth > 0
        ? Math.floor((screenWidth * 0.85 - (columns - 1) * cardGap) / columns) - 2 * cardPadding : 4096
    readonly property int pictureHeight: holding ? heldPictureHeight : Math.min(
        Theme.scaled(windows.length === 2 ? 144 : 120), Math.round(widestPicture / 1.6), screenHeight > 0 ? Math.round(screenHeight * 0.2) : 4096)
    readonly property real contentWidth: Math.max(grid.full.width + gutter, holding ? heldWidth : 0)
    readonly property real contentHeight: Math.max(view.implicitHeight, holding ? heldHeight : 0)

    function open(): void {
        if (target === null) return;
        grid.forceLayout();
        updatePosition();
        visible = true;
    }
    function close(): void {
        visible = false;
    }
    // A second click on the same icon closes it.
    function toggle(button: var): void {
        if (visible && target === button) {
            close();
            return;
        }
        close();
        target = button;
        // Laid out before it is placed.
        grid.forceLayout();
        open();
    }
    function syncCards(): void {
        TaskbarModel.syncRows(rows, windowIds ? windowIds.split(" ") : []);
        grid.forceLayout();
        // The row of the card with the keyboard may have changed.
        for (let i = 0; i < cards.count; ++i)
            if (cards.itemAt(i)?.hasKeyboard) current = i;
        if (!windowIds) close();
        else if (visible) keyboardLater.restart();
    }
    function focusCard(index: int): void {
        cards.itemAt(Math.max(0, Math.min(rows.count - 1, index)))?.forceActiveFocus(Qt.TabFocusReason);
    }
    // The card with the keyboard may be the one that closed.
    function keepKeyboard(): void {
        for (let i = 0; i < cards.count; ++i)
            if (cards.itemAt(i)?.hasKeyboard) return;
        focusCard(current);
    }
    function windowOf(windowId: string): var {
        return windows.find(candidate => String(candidate.id) === windowId);
    }
    function pick(windowId: string): void {
        const targetWindow = windowOf(windowId);
        if (targetWindow) taskbar?.dispatch(targetWindow.id, "focus");
        close();
    }
    function closeWindow(windowId: string): void {
        const targetWindow = windowOf(windowId);
        if (!targetWindow) return;
        heldWidth = contentWidth;
        heldHeight = contentHeight;
        heldPictureHeight = pictureHeight;
        holding = true;
        taskbar?.dispatch(targetWindow.id, "kill");
    }

    // While it is open no picture is taken for later: it would be in it.
    property bool counted: false
    function countNotice(shown: bool): void {
        if (shown === counted || typeof taskbar?.notices !== "number") return;
        counted = shown;
        taskbar.notices += shown ? 1 : -1;
    }
    Component.onDestruction: countNotice(false)

    // Close automatically if another application window becomes active outside the bar/dock.
    readonly property var activeWindowId: {
        const list = taskbar?.items ?? [];
        for (let i = 0; i < list.length; ++i)
            if (list[i]?.active === true || list[i]?.window?.active === true)
                return list[i].window?.id ?? null;
        return null;
    }
    property var openedActiveId: null
    property bool sawUnfocused: false
    onActiveWindowIdChanged: {
        if (!visible) return;
        // Taking exclusive keyboard focus on the bar/dock clears Sway's focused window to null: keep open.
        if (activeWindowId === null) {
            sawUnfocused = true;
            return;
        }
        if (sawUnfocused || activeWindowId !== openedActiveId)
            close();
    }

    function handleKey(event: var): bool {
        if (!visible) return false;
        if (event.key === Qt.Key_Escape) {
            close();
            event.accepted = true;
            return true;
        }
        if (event.key === Qt.Key_Space || event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
            const card = cards.itemAt(current);
            if (card && !event.isAutoRepeat) card.picked();
            event.accepted = true;
            return true;
        }
        const step = event.key === Qt.Key_Left ? -1 : event.key === Qt.Key_Right ? 1
            : event.key === Qt.Key_Up ? -picker.columns : event.key === Qt.Key_Down ? picker.columns : 0;
        if (!step) return false;
        // Up and Down stay put without a row that way; a shorter row below gives its last card.
        const row = Math.floor(picker.current / picker.columns);
        const last = Math.floor((picker.rows.count - 1) / picker.columns);
        if (!(event.key === Qt.Key_Up && row === 0) && !(event.key === Qt.Key_Down && row === last)) {
            const next = Math.max(0, Math.min(picker.rows.count - 1, picker.current + step));
            picker.current = next;
            picker.focusCard(next);
        }
        event.accepted = true;
        return true;
    }

    onWindowIdsChanged: syncCards()
    Component.onCompleted: syncCards()
    onVisibleChanged: {
        countNotice(visible);
        if (visible) {
            openedActiveId = activeWindowId;
            sawUnfocused = false;
            current = 0;
            focusCard(0);
            updatePosition();
            if (typeof taskbar?.refreshTree === "function") taskbar.refreshTree();
        } else {
            holding = false;
        }
    }

    // No pointer grab: clicking another icon on the bar or dock must reach it immediately.
    grabFocus: false
    implicitWidth: Math.max(1, contentWidth + 2 * padding + gapLeft + gapRight)
    implicitHeight: Math.max(1, contentHeight + 2 * padding + gapTop + gapBottom)
    visible: false

    Rectangle {
        id: panel
        objectName: "pickerSurface"
        x: picker.gapLeft
        y: picker.gapTop
        width: Math.max(1, picker.contentWidth + 2 * picker.padding)
        height: Math.max(1, picker.contentHeight + 2 * picker.padding)
        color: Theme.panelBackground
        radius: Theme.panelRadius
        border.width: Theme.borderWidth
        border.color: Theme.panelOutline

        Flickable {
            id: view
            x: picker.padding
            y: picker.padding
            width: picker.contentWidth
            height: picker.contentHeight
            // A popup takes no accessible name: its content carries the one of the icon that opened it.
            Accessible.role: Accessible.Pane
            Accessible.name: picker.target?.Accessible.name ?? ""
            implicitWidth: grid.full.width + picker.gutter
            implicitHeight: picker.maximumHeight > 0
                ? Math.min(grid.full.height, picker.maximumHeight - 2 * picker.padding) : grid.full.height
            contentWidth: grid.full.width
            contentHeight: grid.full.height
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            Controls.ScrollBar.vertical: ThemedScrollBar { id: scrollBar }
            Keys.onPressed: event => picker.handleKey(event)
            Grid {
                id: grid
                // In the middle of a popup that keeps the width it had with more cards.
                x: Math.round(Math.max(0, view.width - picker.gutter - width) / 2)
                columns: picker.columns
                spacing: picker.cardGap
                // Read again after each layout: cards that change places change the columns.
                property int layouts: 0
                onPositioningComplete: ++layouts
                readonly property size full: {
                    layouts;
                    const area = TaskbarModel.gridSize(children, columns, spacing);
                    return Qt.size(area.width, area.height);
                }
                Repeater {
                    id: cards
                    model: picker.rows
                    WindowThumbnail {
                        id: card
                        required property string windowId
                        required property int index
                        activeFocusOnTab: true
                        keyboard: true
                        onHasKeyboardChanged: {
                            if (!hasKeyboard) return;
                            picker.current = index;
                            // Brought into view when the cards scroll.
                            view.contentY = Math.max(0, Math.min(card.y,
                                Math.max(view.contentY, card.y + card.height - view.height)));
                        }
                        pictureHeight: picker.pictureHeight
                        minimumWidth: Math.min(picker.widestPicture, Theme.scaled(272))
                        maximumWidth: Math.min(picker.widestPicture, 2 * picker.pictureHeight)
                        padding: picker.cardPadding
                        crop: picker.taskbar?.previews?.[windowId] ?? null
                        frame: picker.taskbar?.frames?.[windowId] ?? null
                        iconSource: picker.iconSource
                        title: Theme.plainText(picker.windowOf(windowId)?.title ?? "", 512)
                            || Theme.plainText(picker.entry?.application?.name ?? "", 512)
                        showing: picker.visible
                        keeping: picker.holding
                        onPicked: picker.pick(windowId)
                        onCloseRequested: picker.closeWindow(windowId)
                    }
                }
            }
        }
    }
}
