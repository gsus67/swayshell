pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import qs.core
import qs.ui

Button {
    id: tile
    required property var entry
    required property var controller
    property bool compact: false
    property string subtitle: ""
    signal focused(var control)
    readonly property string imageSource: entry.appIcon || entry.iconName
        ? controller.applications.appIcon(entry.desktopIds ?? [], [entry.iconName ?? "", ...(entry.iconNames ?? [])],
            "application-x-executable", entry.themeFirst === true) : ""
    readonly property bool pinnable: entry.page === "apps" && entry.id !== "thispc"
    objectName: "eleven-" + entry.id
    focusPolicy: Qt.StrongFocus
    enabled: controller.interactive(entry)
    onActiveFocusChanged: if (activeFocus) focused(tile)
    onClicked: controller.activate(entry)
    Accessible.name: entry.label
    Accessible.description: controller.reasonText(entry) || subtitle
    padding: 8
    background: Rectangle {
        radius: 6
        color: tile.hovered || tile.activeFocus ? Theme.surfaceGlass : Theme.clear
        border.width: tile.activeFocus ? 1 : 0
        border.color: Theme.accent
    }
    contentItem: Item {
        IconImage {
            id: image
            x: tile.compact ? 4 : (parent.width - width) / 2
            y: tile.compact ? (parent.height - height) / 2 : 0
            width: tile.compact ? 28 : 32
            height: width
            source: tile.imageSource
            sourceSize.width: width
            sourceSize.height: height
            fillMode: Image.PreserveAspectFit
            visible: status === Image.Ready
            ink: Theme.text
        }
        IconGlyph {
            anchors.centerIn: image
            visible: !image.visible
            text: tile.entry.glyph ?? Icons.glyph(tile.entry.icon ?? "application")
            color: Theme.accent
            slotSize: image.width
            inkSize: tile.compact ? 22 : 28
        }
        Text {
            x: tile.compact ? 44 : 0
            y: tile.compact ? 0 : 38
            width: parent.width - x
            height: !tile.compact ? Math.max(0, parent.height - y)
                : tile.subtitle ? parent.height / 2 : parent.height
            text: Theme.plainText(tile.entry.label, Theme.menuTextLimit)
            textFormat: Text.PlainText
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            horizontalAlignment: tile.compact ? Text.AlignLeft : Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
            maximumLineCount: tile.compact ? 1 : 2
            wrapMode: tile.compact ? Text.NoWrap : Text.Wrap
        }
        Text {
            x: 44
            y: parent.height / 2
            width: parent.width - x
            height: parent.height / 2
            visible: tile.compact && tile.subtitle !== ""
            text: Theme.plainText(tile.subtitle, Theme.menuTextLimit)
            textFormat: Text.PlainText
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
        }
    }
    Menu {
        id: pinMenu
        MenuItem {
            text: tile.controller.applications.pinnedIds.includes(tile.entry.id)
                ? I18n.t("startmenu.unpin") : I18n.t("startmenu.pin")
            onTriggered: tile.controller.applications.togglePinned(tile.entry)
        }
    }
    TapHandler {
        enabled: tile.pinnable
        acceptedButtons: Qt.RightButton
        onTapped: pinMenu.popup()
    }
    Keys.onMenuPressed: if (pinnable) pinMenu.popup()
}
