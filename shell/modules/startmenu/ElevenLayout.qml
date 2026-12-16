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
    readonly property int columns: Math.max(1, Math.min(6, Math.floor(width / 88)))
    readonly property int recommendationColumns: width < 300 ? 1 : 2

    function controls(): var {
        const result = [allApps];
        for (const repeater of [pinned, recommendations, categories]) {
            for (let i = 0; i < repeater.count; i++) {
                const control = repeater.itemAt(i);
                if (control?.enabled) result.push(control);
            }
        }
        return result.concat([profile, powerButton]);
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
        buttons[(Math.max(-1, index) + delta + buttons.length) % buttons.length].forceActiveFocus();
    }
    Keys.onPressed: event => {
        if (powerMenu.opened) return;
        switch (event.key) {
        case Qt.Key_Escape: event.accepted = controller.handleKey(event); break;
        case Qt.Key_Tab: moveFocus(event.modifiers & Qt.ShiftModifier ? -1 : 1); event.accepted = true; break;
        case Qt.Key_Left: moveFocus(-1); event.accepted = true; break;
        case Qt.Key_Right: moveFocus(1); event.accepted = true; break;
        case Qt.Key_Up:
        case Qt.Key_Down: {
            const recommendation = focusedControl?.parent === recommendationGrid;
            const step = focusedControl?.entry ? (focusedControl.compact ? (recommendation ? recommendationColumns : 2) : columns) : 1;
            moveFocus(event.key === Qt.Key_Up ? -step : step);
            event.accepted = true;
            break;
        }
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

        Column {
            id: sections
            width: scroll.width
            spacing: 12
            Item {
                width: parent.width
                height: 32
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
                width: parent.width
                columns: layout.columns
                Repeater {
                    id: pinned
                    model: layout.controller.elevenPinned
                    ElevenTile {
                        required property var modelData
                        width: sections.width / layout.columns
                        height: 86
                        entry: modelData
                        controller: layout.controller
                        onFocused: control => layout.rememberFocus(control)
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
            Text {
                text: I18n.t("startmenu.recommended")
                textFormat: Text.PlainText
                color: Theme.text
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
                font.bold: true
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
                        height: 56
                        compact: true
                        entry: modelData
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
            Text {
                text: I18n.t("startmenu.categories")
                textFormat: Text.PlainText
                color: Theme.text
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
                font.bold: true
            }
            Grid {
                width: parent.width
                columns: 2
                Repeater {
                    id: categories
                    model: layout.controller.categories.filter(entry => entry.id !== "energy")
                    ElevenTile {
                        required property var modelData
                        width: sections.width / 2
                        height: 48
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
        height: 52
        color: Theme.surfaceGlass
        radius: 6
        Button {
            id: profile
            objectName: "elevenProfile"
            anchors { left: parent.left; verticalCenter: parent.verticalCenter; leftMargin: 12 }
            height: 40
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
            width: 44; height: 40
            focusPolicy: Qt.StrongFocus
            onActiveFocusChanged: if (activeFocus) layout.focusedControl = powerButton
            onClicked: powerMenu.popup()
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
                    model: layout.controller.powerActions.filter(entry =>
                        !["suspend", "hibernate"].includes(entry.id) || layout.controller.power?.can(entry.id))
                    delegate: MenuItem {
                        required property var modelData
                        text: modelData.label
                        enabled: layout.controller.interactive(Object.assign({page: "energy"}, modelData))
                        onTriggered: layout.controller.activate(Object.assign({page: "energy"}, modelData))
                    }
                    onObjectAdded: (index, object) => powerMenu.insertItem(index, object)
                    onObjectRemoved: (index, object) => powerMenu.removeItem(object)
                }
            }
        }
    }
}
