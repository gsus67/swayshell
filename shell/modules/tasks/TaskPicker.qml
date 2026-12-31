pragma ComponentBehavior: Bound
import QtQuick
// Qualified: Controls has its own ContextMenu type, which would hide ours.
import QtQuick.Controls.Basic as Controls
import qs.core
import qs.ui
import "../../core/TaskbarModel.js" as TaskbarModel

// Opened by a click on an icon that holds several windows: the cards of the hover notice, one for every
// window, kept open until one is picked, Escape, a click outside or another click on the icon.
Controls.Popup {
    id: picker
    property var taskbar: null
    // Height of the screen left for the popup; set by the surface that opens it.
    property real maximumHeight: 0
    // The icon that opened it gives the windows: the cards follow it while the popup is open.
    readonly property var entry: parent?.modelData ?? null
    readonly property string iconSource: parent?.iconSource ?? ""
    readonly property var windows: entry?.windows ?? (entry?.window ? [entry.window] : [])
    // Their ids, as text: a tree read or a new title gives new objects for the same windows.
    readonly property string windowIds: windows.map(window => String(window.id)).join(" ")
    readonly property ListModel rows: ListModel {}
    // The cards exist only while it is open: built for every closed picker, they would slow the bar.
    property bool loaded: false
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
    readonly property real screenWidth: parent?.Screen.width ?? 0
    readonly property real screenHeight: parent?.Screen.height ?? 0
    readonly property int cardGap: Theme.scaled(4)
    readonly property int cardPadding: Math.max(Theme.scaled(6), Theme.borderWidth + 2)
    readonly property int widestPicture: screenWidth > 0
        ? Math.floor((screenWidth * 0.85 - (columns - 1) * cardGap) / columns) - 2 * cardPadding : 4096
    readonly property int pictureHeight: holding ? heldPictureHeight : Math.min(
        Theme.scaled(windows.length === 2 ? 144 : 120), Math.round(widestPicture / 1.6), screenHeight > 0 ? Math.round(screenHeight * 0.2) : 4096)

    // A second click on the same icon closes it.
    function toggle(button: var): void {
        if (visible && parent === button) {
            close();
            return;
        }
        close();
        parent = button;
        // Built and laid out before it is placed, so it is centred with its size.
        loaded = true;
        syncCards();
        open();
    }
    function syncCards(): void {
        TaskbarModel.syncRows(rows, loaded && windowIds ? windowIds.split(" ") : []);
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
        const target = windowOf(windowId);
        if (target) taskbar?.dispatch(target.id, "focus");
        close();
    }
    function closeWindow(windowId: string): void {
        const target = windowOf(windowId);
        if (!target) return;
        heldWidth = contentWidth;
        heldHeight = contentHeight;
        heldPictureHeight = pictureHeight;
        holding = true;
        taskbar?.dispatch(target.id, "kill");
    }

    // While it is open no picture is taken for later: it would be in it.
    property bool counted: false
    function countNotice(shown: bool): void {
        if (shown === counted || typeof taskbar?.notices !== "number") return;
        counted = shown;
        taskbar.notices += shown ? 1 : -1;
    }
    onVisibleChanged: countNotice(visible)
    Component.onDestruction: countNotice(false)

    onWindowIdsChanged: syncCards()
    onOpened: {
        current = 0;
        focusCard(0);
        if (typeof taskbar?.refreshTree === "function") taskbar.refreshTree();
    }
    onClosed: {
        holding = false;
        loaded = false;
        rows.clear();
    }

    popupType: Controls.Popup.Window
    focus: true
    // A press on its own icon is left to the icon, which closes it.
    closePolicy: Controls.Popup.CloseOnEscape | Controls.Popup.CloseOnPressOutsideParent
    // That of the hover notice: the same cards take the same size and place.
    padding: Math.max(2, Math.round(Theme.spacing / 2))
    // Centred on its icon. Inside a window it is pushed only as far as needed to stay in it; as a window
    // of its own the compositor slides it, because Qt does not know where the bar is on the screen.
    margins: popupType === Controls.Popup.Item ? Theme.scaled(6) : -1
    contentWidth: Math.max(grid.full.width + gutter, holding ? heldWidth : 0)
    contentHeight: Math.max(view.implicitHeight, holding ? heldHeight : 0)
    background: Rectangle {
        color: Theme.panelBackground
        radius: Theme.panelRadius
        border.width: Theme.borderWidth
        border.color: Theme.panelOutline
    }
    contentItem: Flickable {
        id: view
        // A popup takes no accessible name: its content carries the one of the icon that opened it.
        Accessible.role: Accessible.Pane
        Accessible.name: picker.parent?.Accessible.name ?? ""
        implicitWidth: grid.full.width + picker.gutter
        implicitHeight: picker.maximumHeight > 0
            ? Math.min(grid.full.height, picker.maximumHeight - 2 * picker.padding) : grid.full.height
        contentWidth: grid.full.width
        contentHeight: grid.full.height
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        Controls.ScrollBar.vertical: ThemedScrollBar { id: scrollBar }
        // Arrows the card with the keyboard did not take.
        Keys.onPressed: event => {
            const step = event.key === Qt.Key_Left ? -1 : event.key === Qt.Key_Right ? 1
                : event.key === Qt.Key_Up ? -picker.columns : event.key === Qt.Key_Down ? picker.columns : 0;
            if (!step) return;
            // Up and Down stay put without a row that way; a shorter row below gives its last card.
            const row = Math.floor(picker.current / picker.columns);
            const last = Math.floor((picker.rows.count - 1) / picker.columns);
            if (!(event.key === Qt.Key_Up && row === 0) && !(event.key === Qt.Key_Down && row === last))
                picker.focusCard(picker.current + step);
            event.accepted = true;
        }
        Grid {
            id: grid
            // In the middle of a popup that keeps the width it had with more cards.
            x: Math.round(Math.max(0, view.width - picker.gutter - width) / 2)
            columns: picker.columns
            spacing: picker.cardGap
            horizontalItemAlignment: Grid.AlignHCenter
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
