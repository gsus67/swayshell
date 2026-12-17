pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import qs.core
import qs.ui

// Grid of tray icons; an open menu replaces the grid inside the same panel.
Item {
    id: panel

    required property var settings
    required property var screen
    required property var services

    readonly property var tray: services.tray ?? null
    readonly property var items: tray?.items ?? []
    readonly property int depth: tray?.depth ?? 0
    readonly property bool menuOpen: depth > 0
    readonly property int columns: 5
    // Cell that had the keyboard focus or opened a menu last.
    property int lastCell: 0

    implicitWidth: 18 * Theme.bodyFontSize + 2 * Theme.spacing
    implicitHeight: Math.min(Theme.quickSettingsMaxHeight, contents.implicitHeight + 2 * Theme.spacing)

    // Switching views and rebuilding the grid destroy or hide the focused control.
    onDepthChanged: Qt.callLater(panel.restoreFocus)
    onItemsChanged: Qt.callLater(panel.restoreFocus)
    Component.onDestruction: panel.tray?.closeMenu()

    readonly property Item focusedItem: panel.Window.activeFocusItem
    onFocusedItemChanged: {
        reveal(focusedItem);
        if (!panel.menuOpen)
            return;
        // An application updating its open menu destroys the focused row without changing the depth.
        for (let ancestor = focusedItem; ancestor; ancestor = ancestor.parent) {
            if (ancestor === panel)
                return;
        }
        Qt.callLater(panel.restoreFocus);
    }

    Keys.onPressed: event => {
        if (event.key === Qt.Key_Backspace && panel.menuOpen) {
            panel.tray.back();
            event.accepted = true;
        }
    }

    function restoreFocus(): void {
        const target = panel.menuOpen ? backRow : cells.itemAt(Math.min(panel.lastCell, cells.count - 1));
        target?.forceActiveFocus(Qt.TabFocusReason);
    }

    function reveal(item: var): void {
        for (let ancestor = item?.parent; ancestor; ancestor = ancestor.parent) {
            if (ancestor !== contents)
                continue;
            const top = item.mapToItem(contents, 0, 0).y;
            scroll.contentY = Math.max(0, Math.min(top, Math.max(scroll.contentY, top + item.height - scroll.height)));
            return;
        }
    }

    function close(): void {
        panel.Window.window?.close();
    }

    function openMenu(item: var, index: int): void {
        panel.lastCell = index;
        panel.tray.openMenu(item);
    }

    function choose(entry: var): void {
        if (entry.hasChildren)
            panel.tray.enterMenu(entry);
        else if (panel.tray.trigger(entry))
            panel.close();
    }

    Flickable {
        id: scroll
        anchors.fill: parent
        anchors.margins: Theme.spacing
        contentHeight: contents.implicitHeight
        boundsBehavior: Flickable.StopAtBounds
        clip: true

        ScrollBar.vertical: ThemedScrollBar { id: scrollBar }

        Column {
            id: contents

            width: parent.width - scrollBar.gutterWidth

            Text {
                objectName: "trayEmpty"
                width: parent.width
                visible: !panel.menuOpen && panel.items.length === 0
                text: I18n.t("tray.empty")
                textFormat: Text.PlainText
                wrapMode: Text.WordWrap
                horizontalAlignment: Text.AlignHCenter
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
            }

            Grid {
                id: grid
                objectName: "trayGrid"
                readonly property real cellSize: Math.max(Theme.rowHeight,
                    Math.floor((width - (columns - 1) * spacing) / columns))

                width: parent.width
                columns: panel.columns
                spacing: Theme.spacing / 2
                visible: !panel.menuOpen && panel.items.length > 0

                Keys.onPressed: event => {
                    const shown = Array.from(grid.children).filter(child => child.activeFocusOnTab);
                    const index = shown.findIndex(child => child.activeFocus);
                    if (index < 0)
                        return;
                    let target = index;
                    if (event.key === Qt.Key_Left)
                        target = index - 1;
                    else if (event.key === Qt.Key_Right)
                        target = index + 1;
                    else if (event.key === Qt.Key_Up)
                        target = index - grid.columns;
                    else if (event.key === Qt.Key_Down
                            && Math.floor(index / grid.columns) < Math.floor((shown.length - 1) / grid.columns))
                        target = Math.min(shown.length - 1, index + grid.columns);
                    if (target === index || target < 0 || target >= shown.length)
                        return;
                    shown[target].forceActiveFocus(Qt.TabFocusReason);
                    event.accepted = true;
                }

                Repeater {
                    id: cells
                    model: panel.items

                    IconButton {
                        id: cell
                        required property var modelData
                        required property int index
                        objectName: "trayItem-" + index
                        width: grid.cellSize
                        height: grid.cellSize
                        iconSize: 20
                        icon: Icons.glyph("application")
                        iconSource: panel.tray?.iconSource(modelData) ?? ""
                        description: panel.tray?.itemName(modelData) ?? ""
                        onActiveFocusChanged: if (activeFocus) panel.lastCell = index
                        onClicked: if (panel.tray.activate(modelData)) panel.close()

                        TapHandler {
                            acceptedButtons: Qt.MiddleButton
                            onTapped: {
                                panel.tray.secondary(cell.modelData);
                                panel.close();
                            }
                        }
                        TapHandler {
                            acceptedButtons: Qt.RightButton
                            onTapped: panel.openMenu(cell.modelData, cell.index)
                        }
                        Keys.onEnterPressed: cell.clicked()
                        Keys.onMenuPressed: panel.openMenu(cell.modelData, cell.index)
                        Keys.onPressed: event => {
                            if (event.key === Qt.Key_F10 && (event.modifiers & Qt.ShiftModifier)) {
                                panel.openMenu(cell.modelData, cell.index);
                                event.accepted = true;
                            }
                        }
                        HoverHandler { id: titleHover }
                        PlainToolTip {
                            visible: titleHover.hovered
                            description: cell.modelData?.hasMenu
                                ? cell.description + "\n" + I18n.t("tray.menu_hint") : cell.description
                        }
                    }
                }
            }

            Column {
                id: menu
                objectName: "trayMenu"
                width: parent.width
                visible: panel.menuOpen

                Keys.onPressed: event => {
                    if (event.key !== Qt.Key_Up && event.key !== Qt.Key_Down)
                        return;
                    const rows = Array.from(menu.children).filter(child => child.focusPolicy && child.enabled);
                    const index = rows.findIndex(child => child.activeFocus);
                    const target = rows[index + (event.key === Qt.Key_Down ? 1 : -1)];
                    if (index < 0 || !target)
                        return;
                    target.forceActiveFocus(Qt.TabFocusReason);
                    event.accepted = true;
                }

                TrayMenuRow {
                    id: backRow
                    objectName: "trayBack"
                    width: parent.width
                    backward: true
                    text: I18n.t("tray.back")
                    onClicked: panel.tray.back()
                }

                Text {
                    objectName: "trayMenuTitle"
                    width: parent.width
                    padding: 6
                    text: Theme.plainText(panel.tray?.menuTitle ?? "", 128)
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                }

                Repeater {
                    model: panel.menuOpen ? panel.tray.entries : []

                    TrayMenuRow {
                        required property var modelData
                        required property int index
                        objectName: "trayEntry-" + index
                        width: menu.width
                        separator: modelData?.isSeparator === true
                        enabled: !separator && modelData?.enabled === true
                        text: Theme.plainText(modelData?.text ?? "", 128)
                        toggleKind: panel.tray?.toggleKind(modelData) ?? ""
                        toggleState: modelData?.checkState ?? Qt.Unchecked
                        iconSource: panel.tray?.iconSource(modelData) ?? ""
                        submenu: modelData?.hasChildren === true
                        onClicked: panel.choose(modelData)
                    }
                }
            }
        }
    }
}
