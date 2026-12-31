pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import qs.core
import qs.ui

// CrystalShell's Start: pinned apps in pages, a row of recent ones and the categories along the bottom.
// It offers Panel the same members as ElevenLayout.
FocusScope {
    id: layout
    required property var controller
    property var focusedControl: null
    readonly property alias energyMenu: powerMenu
    FontMetrics { id: bodyMetrics; font.family: Theme.fontFamily; font.pixelSize: Theme.bodyFontSize }
    FontMetrics { id: labelMetrics; font.family: Theme.fontFamily; font.pixelSize: Theme.labelFontSize }
    readonly property int bodyLine: Math.ceil(bodyMetrics.lineSpacing)
    readonly property int labelLine: Math.ceil(labelMetrics.lineSpacing)
    // The tiles and rows grow with the text: padding, icon, gap and the two lines of a name (the sizes
    // at 100 % are the minimum).
    readonly property int tileHeight: Math.max(92, 2 * 8 + 36 + 6 + 2 * bodyLine)
    readonly property int recentTileHeight: Math.max(72, 2 * 8 + 28 + 6 + 2 * bodyLine)
    readonly property int categoryTileHeight: Math.max(60, 2 * 2 + 24 + 6 + 2 * labelLine)
    readonly property int headerHeight: Math.max(28, labelLine + 8)
    readonly property int columns: Math.max(1, Math.min(6, Math.floor(width / Theme.scaled(100))))
    // Three rows of pinned apps, or two where the screen is too short for them.
    readonly property int pinnedRows: height >= 3 * tileHeight + headerHeight + recentTileHeight + 80 + footer.height
        ? 3 : 2
    readonly property int pageSize: columns * pinnedRows
    readonly property int pageCount: Math.max(1, Math.ceil(controller.elevenPinned.length / pageSize))
    property int pinnedPage: 0
    readonly property var recentRows: controller.applications.recentIds
        .map(id => controller.applicationRows.find(entry => entry.id === id))
        .filter(entry => entry && !controller.applications.pinnedIds.includes(entry.id))
        .slice(0, columns)
    onPageCountChanged: pinnedPage = Math.min(pinnedPage, pageCount - 1)

    function items(repeater): var {
        const result = [];
        for (let i = 0; i < repeater.count; i++) {
            const control = repeater.itemAt(i);
            if (control?.enabled) result.push(control);
        }
        return result;
    }
    function controls(): var {
        return [allApps].concat(items(pinned), pageCount > 1 ? items(pageDots) : [], items(recent),
            items(categories), [powerButton]);
    }
    function showPage(page): void {
        const target = Math.max(0, Math.min(pageCount - 1, page));
        if (target === pinnedPage) return;
        const position = focusedControl?.parent === pinnedGrid && focusedControl.activeFocus
            ? items(pinned).indexOf(focusedControl) : -1;
        pinnedPage = target;
        if (position >= 0) pinned.itemAt(Math.min(position, pinned.count - 1))?.forceActiveFocus();
    }
    function focusFirst(): void { allApps.forceActiveFocus(); }
    function focusLast(): void { powerButton.forceActiveFocus(); }
    function rememberFocus(control): void {
        focusedControl = control;
        const point = control.mapToItem(sections, 0, 0);
        if (point.y < scroll.contentY) scroll.contentY = point.y;
        else if (point.y + control.height > scroll.contentY + scroll.height)
            scroll.contentY = Math.min(Math.max(0, scroll.contentHeight - scroll.height), point.y + control.height - scroll.height);
    }
    function moveFocus(delta): void {
        const buttons = controls();
        const index = buttons.indexOf(focusedControl);
        if (delta < 0 && index <= 0) { controller.searchField.forceActiveFocus(); return; }
        // The close button, in the header row, comes after the last control.
        if (delta > 0 && index === buttons.length - 1 && controller.closeButton?.visible) {
            controller.closeButton.forceActiveFocus(Qt.TabFocusReason);
            return;
        }
        buttons[(Math.max(-1, index) + delta + buttons.length) % buttons.length].forceActiveFocus();
    }
    // Vertical arrows move by row, keeping the horizontal position when they change section.
    function moveVertical(direction): void {
        const rows = [
            {controls: items(pinned), columns: columns},
            {controls: pageCount > 1 ? items(pageDots) : [], columns: pageCount},
            {controls: items(recent), columns: columns},
            {controls: items(categories).concat([powerButton]), columns: categoryGrid.columns}
        ].filter(row => row.controls.length);
        const current = rows.findIndex(row => row.controls.includes(focusedControl));
        if (current < 0) { moveFocus(direction); return; }
        const section = rows[current];
        const index = section.controls.indexOf(focusedControl);
        const last = section.controls.length - 1;
        const line = Math.floor(index / section.columns);
        if (direction < 0 ? line > 0 : line < Math.floor(last / section.columns)) {
            section.controls[Math.min(last, index + direction * section.columns)].forceActiveFocus();
            return;
        }
        const next = rows[current + direction];
        if (!next) { allApps.forceActiveFocus(); return; }
        const column = Math.floor((index % section.columns + 0.5) * next.columns / section.columns);
        const start = direction > 0 ? 0
            : Math.floor((next.controls.length - 1) / next.columns) * next.columns;
        next.controls[Math.min(next.controls.length - 1, start + column)].forceActiveFocus();
    }
    Keys.onPressed: event => {
        if (powerMenu.opened) return;
        switch (event.key) {
        case Qt.Key_Escape: event.accepted = controller.handleKey(event); break;
        case Qt.Key_Tab: moveFocus(event.modifiers & Qt.ShiftModifier ? -1 : 1); event.accepted = true; break;
        case Qt.Key_Backtab: moveFocus(-1); event.accepted = true; break;
        case Qt.Key_Left: moveFocus(-1); event.accepted = true; break;
        case Qt.Key_Right: moveFocus(1); event.accepted = true; break;
        case Qt.Key_Up:
        case Qt.Key_Down:
            moveVertical(event.key === Qt.Key_Up ? -1 : 1);
            event.accepted = true;
            break;
        case Qt.Key_PageUp:
        case Qt.Key_PageDown:
            showPage(pinnedPage + (event.key === Qt.Key_PageUp ? -1 : 1));
            event.accepted = true;
            break;
        case Qt.Key_Return:
        case Qt.Key_Enter:
        case Qt.Key_Space:
            if (!event.isAutoRepeat) focusedControl?.clicked();
            event.accepted = true;
            break;
        default:
            // Typing anywhere in this view starts a search.
            if (event.text > " " && event.text !== "\u007f"
                    && !(event.modifiers & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier))) {
                controller.searchField.forceActiveFocus();
                controller.searchField.insert(controller.searchField.cursorPosition, event.text);
                event.accepted = true;
            }
        }
    }

    Flickable {
        id: scroll
        objectName: "crystalScroll"
        anchors { top: parent.top; left: parent.left; right: parent.right; bottom: footer.top }
        anchors.bottomMargin: 8
        contentHeight: sections.height
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ThemedScrollBar {}
        onContentHeightChanged: returnToBounds()

        Column {
            id: sections
            width: scroll.width
            spacing: 8
            Item {
                width: parent.width
                height: layout.headerHeight
                Text {
                    anchors { left: parent.left; leftMargin: 8; verticalCenter: parent.verticalCenter }
                    text: I18n.t("startmenu.pinned")
                    textFormat: Text.PlainText
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                    font.bold: true
                    color: Theme.muted
                }
                Button {
                    id: allApps
                    objectName: "crystalAllApps"
                    Accessible.name: I18n.t("startmenu.all_apps")
                    anchors.right: parent.right
                    height: parent.height
                    leftPadding: 12
                    rightPadding: 12
                    focusPolicy: Qt.StrongFocus
                    onActiveFocusChanged: if (activeFocus) layout.rememberFocus(allApps)
                    onClicked: layout.controller.setPage("all-apps")
                    contentItem: Text {
                        text: I18n.t("startmenu.all_apps") + "  ›"
                        textFormat: Text.PlainText
                        color: Theme.text
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.labelFontSize
                        verticalAlignment: Text.AlignVCenter
                    }
                    background: Rectangle {
                        radius: Theme.switchShape === "pill" ? height / 2 : 0; color: Theme.surfaceGlass
                        border.width: allApps.activeFocus ? 1 : 0; border.color: Theme.accent
                    }
                }
            }
            Grid {
                id: pinnedGrid
                width: parent.width
                // Every page keeps the same height so the sections below do not move.
                height: layout.pageCount > 1 ? layout.pinnedRows * layout.tileHeight : implicitHeight
                columns: layout.columns
                Repeater {
                    id: pinned
                    model: layout.controller.elevenPinned.slice(layout.pinnedPage * layout.pageSize,
                        (layout.pinnedPage + 1) * layout.pageSize)
                    ElevenTile {
                        required property var modelData
                        width: sections.width / layout.columns
                        height: layout.tileHeight
                        iconSize: 36
                        tileRadius: Theme.controlRadius
                        namePrefix: "crystal-"
                        entry: modelData
                        controller: layout.controller
                        onFocused: control => layout.rememberFocus(control)
                    }
                }
            }
            Text {
                width: parent.width
                visible: pinned.count === 0
                leftPadding: 8
                text: I18n.t("startmenu.pin_hint")
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
            }
            Row {
                anchors.horizontalCenter: parent.horizontalCenter
                visible: layout.pageCount > 1
                Repeater {
                    id: pageDots
                    model: layout.pageCount
                    Button {
                        id: dot
                        required property int index
                        objectName: "crystalPage" + index
                        width: 24
                        height: 20
                        padding: 0
                        focusPolicy: Qt.StrongFocus
                        Accessible.name: I18n.t("startmenu.pinned_page", {page: index + 1, total: layout.pageCount})
                        Accessible.checkable: true
                        Accessible.checked: index === layout.pinnedPage
                        onActiveFocusChanged: if (activeFocus) layout.rememberFocus(dot)
                        onClicked: layout.showPage(index)
                        contentItem: Item {
                            Rectangle {
                                anchors.centerIn: parent
                                width: 8
                                height: 8
                                radius: 4
                                color: dot.index === layout.pinnedPage ? Theme.accent : Theme.clear
                                border.width: 1
                                border.color: dot.index === layout.pinnedPage ? Theme.accent : Theme.muted
                            }
                        }
                        background: Rectangle {
                            radius: Theme.switchShape === "pill" ? height / 2 : 0; color: dot.hovered ? Theme.surfaceGlass : Theme.clear
                            border.width: dot.activeFocus ? 1 : 0; border.color: Theme.accent
                        }
                    }
                }
            }
            Text {
                width: parent.width
                leftPadding: 8
                text: I18n.t("startmenu.recent")
                textFormat: Text.PlainText
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
                font.bold: true
            }
            Grid {
                width: parent.width
                columns: layout.columns
                visible: recent.count > 0
                Repeater {
                    id: recent
                    model: layout.recentRows
                    ElevenTile {
                        required property var modelData
                        width: sections.width / layout.columns
                        height: layout.recentTileHeight
                        iconSize: 28
                        tileRadius: Theme.controlRadius
                        namePrefix: "crystal-recent-"
                        entry: modelData
                        controller: layout.controller
                        onFocused: control => layout.rememberFocus(control)
                    }
                }
            }
            Text {
                width: parent.width
                visible: recent.count === 0
                leftPadding: 8
                text: I18n.t("startmenu.recommended_hint")
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
            }
            Text {
                width: parent.width
                visible: text !== ""
                text: layout.controller.applications.preferencesFailed ? I18n.t("startmenu.preferences_failed")
                    : layout.controller.localMessage ? I18n.t(layout.controller.localMessage) : ""
                textFormat: Text.PlainText
                color: Theme.warning
                wrapMode: Text.Wrap
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
            }
        }
    }
    // The strip stays in place when the sections above need to scroll.
    Item {
        id: footer
        objectName: "crystalFooter"
        anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
        height: categoryGrid.height + 5
        Rectangle { width: parent.width; height: 1; color: Theme.panelOutline }
        Grid {
            id: categoryGrid
            objectName: "crystalStrip"
            anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
            columns: Math.max(1, Math.min(categories.count + 1, Math.floor(width / Theme.scaled(66))))
            Repeater {
                id: categories
                model: layout.controller.categories.filter(entry => entry.id !== "energy")
                ElevenTile {
                    required property var modelData
                    width: categoryGrid.width / categoryGrid.columns
                    height: layout.categoryTileHeight
                    padding: 2
                    iconSize: 24
                    fontSize: Theme.labelFontSize
                    tileRadius: Theme.controlRadius
                    namePrefix: "crystal-"
                    entry: modelData
                    controller: layout.controller
                    onFocused: control => layout.focusedControl = control
                }
            }
            Button {
                id: powerButton
                objectName: "crystalPower"
                width: categoryGrid.width / categoryGrid.columns
                height: layout.categoryTileHeight
                padding: 2
                focusPolicy: Qt.StrongFocus
                onActiveFocusChanged: if (activeFocus) layout.focusedControl = powerButton
                onClicked: { layout.controller.checkPower(); powerMenu.popup(); }
                Accessible.name: I18n.t("module.power.name")
                contentItem: Item {
                    IconGlyph {
                        id: powerGlyph
                        anchors.horizontalCenter: parent.horizontalCenter
                        text: Icons.glyph("power")
                        color: Theme.accent
                        slotSize: 24
                    }
                    Text {
                        y: 30
                        width: parent.width
                        height: Math.max(0, parent.height - y)
                        text: I18n.t("module.power.name")
                        textFormat: Text.PlainText
                        color: Theme.text
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.labelFontSize
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                        elide: Text.ElideRight
                    }
                }
                background: Rectangle {
                    radius: Theme.controlRadius
                    color: powerButton.hovered || powerButton.activeFocus ? Theme.surfaceGlass : Theme.clear
                    border.width: powerButton.activeFocus ? 1 : 0; border.color: Theme.accent
                }
                Menu {
                    id: powerMenu
                    y: -height
                    Instantiator {
                        // The list never changes: a check that ends only toggles `visible`, so the open
                        // menu keeps its items (and the keyboard highlight).
                        model: layout.controller.powerActions
                        delegate: MenuItem {
                            required property var modelData
                            text: modelData.label
                            readonly property bool listed: !["suspend", "hibernate"].includes(modelData.id)
                                || layout.controller.power?.offered(modelData.id) === true
                            visible: listed
                            height: listed ? implicitHeight : 0
                            // A hidden item is not enabled either, so the keyboard skips it.
                            enabled: listed && layout.controller.interactive(Object.assign({page: "energy"}, modelData))
                            onTriggered: layout.controller.activate(Object.assign({page: "energy"}, modelData))
                        }
                        onObjectAdded: (index, object) => powerMenu.insertItem(index, object)
                        onObjectRemoved: (index, object) => powerMenu.removeItem(object)
                    }
                }
            }
        }
    }
}
