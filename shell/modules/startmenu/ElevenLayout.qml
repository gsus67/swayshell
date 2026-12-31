pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import qs.core
import qs.ui

FocusScope {
    id: layout
    required property var controller
    property var focusedControl: null
    readonly property alias energyMenu: powerMenu
    FontMetrics { id: bodyMetrics; font.family: Theme.fontFamily; font.pixelSize: Theme.bodyFontSize }
    FontMetrics { id: labelMetrics; font.family: Theme.fontFamily; font.pixelSize: Theme.labelFontSize }
    readonly property int bodyLine: Math.ceil(bodyMetrics.lineSpacing)
    readonly property int labelLine: Math.ceil(labelMetrics.lineSpacing)
    // The tiles and rows grow with the text: padding, icon, gap and the two lines of a name, a name with its
    // subtitle, or a row's label (the sizes at 100 % are the minimum).
    readonly property int tileHeight: Math.max(86, 2 * 8 + 32 + 6 + 2 * bodyLine)
    readonly property int recommendedTileHeight: Math.max(56, 2 * 8 + bodyLine + labelLine)
    readonly property int categoryTileHeight: Math.max(48, 2 * 8 + bodyLine)
    readonly property int rowHeight: Math.max(32, bodyLine + 8)
    readonly property int profileHeight: Math.max(40, bodyLine + 8)
    readonly property int columns: Math.max(1, Math.min(6, Math.floor(width / Theme.scaled(88))))
    readonly property int recommendationColumns: width < Theme.scaled(300) ? 1 : 2
    // Pinned apps fill three rows per page; the rest are a page away.
    readonly property int pinnedRows: 3
    readonly property int pageSize: columns * pinnedRows
    readonly property int pageCount: Math.max(1, Math.ceil(controller.elevenPinned.length / pageSize))
    property int pinnedPage: 0
    readonly property bool moreOpen: controller.applications.moreOpen
    property bool revealMore: false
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
        return [allApps].concat(items(pinned), pageCount > 1 ? items(pageDots) : [], items(recommendations),
            [moreOptions], moreOpen ? items(categories) : [], [profile, powerButton]);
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
    // Vertical arrows move by row inside a section and enter the neighbouring one at its edge.
    function moveVertical(direction): void {
        const rows = [
            {controls: items(pinned), columns: columns},
            {controls: pageCount > 1 ? items(pageDots) : [], columns: pageCount},
            {controls: items(recommendations), columns: recommendationColumns},
            {controls: moreOpen ? items(categories) : [], columns: 2},
            {controls: [profile, powerButton], columns: 2}
        ];
        const current = rows.findIndex(row => row.controls.includes(focusedControl));
        if (current < 0) { moveFocus(direction); return; }
        const section = rows[current];
        const index = section.controls.indexOf(focusedControl);
        const target = index + direction * section.columns;
        if (target >= 0 && target < section.controls.length) {
            section.controls[target].forceActiveFocus();
            return;
        }
        // Leaving Pinned downwards keeps the proportional column in the row below.
        const below = current === 0 && direction > 0 ? rows.slice(1, 3).find(row => row.controls.length) : null;
        if (below) {
            const column = Math.floor((index % columns) * below.columns / columns);
            below.controls[Math.min(column, below.controls.length - 1)].forceActiveFocus();
            return;
        }
        const buttons = controls();
        const edge = buttons.indexOf(section.controls[direction < 0 ? 0 : section.controls.length - 1]);
        buttons[(edge + direction + buttons.length) % buttons.length].forceActiveFocus();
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
        }
    }

    Flickable {
        id: scroll
        anchors { top: parent.top; left: parent.left; right: parent.right; bottom: footer.top }
        anchors.bottomMargin: 12
        contentHeight: sections.height
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ThemedScrollBar {}
        // Opening "More options" scrolls its categories into view once they have a size.
        onContentHeightChanged: {
            if (layout.revealMore && categoryGrid.height > 0) {
                contentY = Math.max(0, contentHeight - height);
                layout.revealMore = false;
            }
            returnToBounds();
        }

        Column {
            id: sections
            width: scroll.width
            spacing: 12
            Item {
                width: parent.width
                height: layout.rowHeight
                Text {
                    anchors { left: parent.left; verticalCenter: parent.verticalCenter }
                    text: I18n.t("startmenu.pinned")
                    textFormat: Text.PlainText
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                    font.bold: true
                    color: Theme.text
                }
                Button {
                    id: allApps
                    objectName: "elevenAllApps"
                    Accessible.name: I18n.t("startmenu.all_apps")
                    anchors.right: parent.right
                    height: parent.height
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
                        radius: 4; color: Theme.surfaceGlass
                        border.width: allApps.activeFocus ? 1 : 0; border.color: Theme.accent
                    }
                }
            }
            Grid {
                id: pinnedGrid
                width: parent.width
                // Every page keeps three rows so the sections below do not move.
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
                        entry: modelData
                        controller: layout.controller
                        onFocused: control => layout.rememberFocus(control)
                    }
                }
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
                        objectName: "elevenPage" + index
                        width: 24
                        height: 24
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
                                width: dot.index === layout.pinnedPage ? 16 : 8
                                height: 8
                                radius: 4
                                color: dot.index === layout.pinnedPage ? Theme.accent : Theme.muted
                            }
                        }
                        background: Rectangle {
                            radius: 4; color: dot.hovered ? Theme.surfaceGlass : Theme.clear
                            border.width: dot.activeFocus ? 1 : 0; border.color: Theme.accent
                        }
                    }
                }
            }
            Text {
                width: parent.width
                visible: pinned.count === 0
                text: I18n.t("startmenu.pin_hint")
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
            }
            Column {
                width: parent.width
                spacing: 2
                Text {
                    text: I18n.t("startmenu.recommended")
                    textFormat: Text.PlainText
                    color: Theme.text
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                    font.bold: true
                }
                Text {
                    width: parent.width
                    text: I18n.t("startmenu.recommended_subtitle")
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                }
            }
            Grid {
                id: recommendationGrid
                width: parent.width
                columns: layout.recommendationColumns
                Repeater {
                    id: recommendations
                    model: layout.controller.elevenRecommended
                    ElevenTile {
                        required property var modelData
                        width: sections.width / layout.recommendationColumns
                        height: layout.recommendedTileHeight
                        compact: true
                        entry: modelData
                        subtitle: layout.controller.applications.recentIds.includes(modelData.id)
                            ? I18n.t("startmenu.recommended_recent")
                            : modelData.aliases?.[0] || I18n.t("startmenu.recommended_app")
                        controller: layout.controller
                        onFocused: control => layout.rememberFocus(control)
                    }
                }
            }
            Text {
                visible: recommendations.count === 0
                width: parent.width
                text: I18n.t("startmenu.recommended_hint")
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
            }
            Button {
                id: moreOptions
                objectName: "elevenMoreOptions"
                height: layout.rowHeight
                focusPolicy: Qt.StrongFocus
                Accessible.name: I18n.t("startmenu.more_options")
                Accessible.description: I18n.t("startmenu.categories")
                Accessible.checkable: true
                Accessible.checked: layout.moreOpen
                onActiveFocusChanged: if (activeFocus) layout.rememberFocus(moreOptions)
                onClicked: {
                    layout.revealMore = !layout.moreOpen;
                    layout.controller.applications.setMoreOpen(!layout.moreOpen);
                }
                contentItem: Text {
                    text: I18n.t("startmenu.more_options") + (layout.moreOpen ? "  ▾" : "  ›")
                    textFormat: Text.PlainText
                    color: Theme.text
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                    font.bold: true
                    verticalAlignment: Text.AlignVCenter
                }
                background: Rectangle {
                    radius: 4; color: moreOptions.hovered ? Theme.surfaceGlass : Theme.clear
                    border.width: moreOptions.activeFocus ? 1 : 0; border.color: Theme.accent
                }
            }
            Grid {
                id: categoryGrid
                width: parent.width
                visible: layout.moreOpen
                columns: 2
                Repeater {
                    id: categories
                    model: layout.controller.categories.filter(entry => entry.id !== "energy")
                    ElevenTile {
                        required property var modelData
                        width: sections.width / 2
                        height: layout.categoryTileHeight
                        compact: true
                        entry: modelData
                        controller: layout.controller
                        onFocused: control => layout.rememberFocus(control)
                    }
                }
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
    Rectangle {
        id: footer
        anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
        height: layout.profileHeight + 12
        color: Theme.surfaceGlass
        radius: 6
        Button {
            id: profile
            objectName: "elevenProfile"
            anchors { left: parent.left; verticalCenter: parent.verticalCenter; leftMargin: 12 }
            height: layout.profileHeight
            focusPolicy: Qt.StrongFocus
            onActiveFocusChanged: if (activeFocus) layout.focusedControl = profile
            onClicked: layout.controller.setPage("system")
            contentItem: Row {
                spacing: 8
                Rectangle {
                    width: 32; height: 32; radius: 16; color: Theme.accent
                    Text {
                        anchors.centerIn: parent
                        text: Theme.home.split("/").pop().slice(0, 1).toUpperCase()
                        textFormat: Text.PlainText
                        color: Theme.accentText
                        font.pixelSize: 16
                    }
                }
                Text {
                    anchors.verticalCenter: parent.verticalCenter
                    text: Theme.plainText(Theme.home.split("/").pop(), 32)
                    textFormat: Text.PlainText
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                    color: Theme.text
                }
            }
            background: Rectangle {
                radius: 4; color: profile.hovered || profile.activeFocus ? Theme.base : Theme.clear
                border.width: profile.activeFocus ? 1 : 0; border.color: Theme.accent
            }
            Accessible.name: I18n.t("startmenu.system")
        }
        Button {
            id: powerButton
            objectName: "elevenPower"
            anchors { right: parent.right; verticalCenter: parent.verticalCenter; rightMargin: 8 }
            width: 44; height: layout.profileHeight
            focusPolicy: Qt.StrongFocus
            onActiveFocusChanged: if (activeFocus) layout.focusedControl = powerButton
            onClicked: { layout.controller.checkPower(); powerMenu.popup(); }
            Accessible.name: I18n.t("module.power.name")
            contentItem: IconGlyph { text: Icons.glyph("power"); color: Theme.text; slotSize: 24 }
            background: Rectangle {
                radius: 4; color: powerButton.hovered || powerButton.activeFocus ? Theme.base : Theme.clear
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
