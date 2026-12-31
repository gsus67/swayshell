pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import qs.core
import qs.ui
import "../../core/SystemIcons.js" as SystemIcons

Button {
    id: tile
    required property var entry
    required property var controller
    property bool compact: false
    property string subtitle: ""
    // Eleven's measures by default; CrystalLayout sets its own.
    property int iconSize: compact ? 28 : 32
    property int fontSize: Theme.bodyFontSize
    property int tileRadius: 6
    property string namePrefix: "eleven-"
    signal focused(var control)
    readonly property string imageSource: entry.appIcon || entry.iconName
        ? controller.applications.appIcon(entry.desktopIds ?? [], [entry.iconName ?? "", ...(entry.iconNames ?? [])],
            "application-x-executable", entry.themeFirst === true) : ""
    readonly property bool pinnable: entry.page === "apps" && entry.id !== "thispc"
    objectName: namePrefix + entry.id
    focusPolicy: Qt.StrongFocus
    enabled: controller.interactive(entry)
    onActiveFocusChanged: if (activeFocus) focused(tile)
    onClicked: controller.activate(entry)
    Accessible.name: entry.label
    Accessible.description: controller.reasonText(entry) || subtitle
    padding: 8
    background: Rectangle {
        radius: tile.tileRadius
        color: tile.hovered || tile.activeFocus ? Theme.surfaceGlass : Theme.clear
        border.width: tile.activeFocus ? 1 : 0
        border.color: Theme.accent
    }
    contentItem: Item {
        Rectangle {
            objectName: "iconBackdrop"
            anchors.fill: image
            anchors.margins: -2
            radius: Theme.controlRadius
            visible: image.visible && SystemIcons.needsFill(tile.imageSource)
            color: Qt.rgba(Theme.text.r, Theme.text.g, Theme.text.b, Theme.light ? 0.06 : 0.25)
        }
        IconImage {
            id: image
            x: tile.compact ? 4 : (parent.width - width) / 2
            y: tile.compact ? (parent.height - height) / 2 : 0
            width: tile.iconSize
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
            inkSize: tile.compact ? 22 : tile.iconSize - 4
        }
        Text {
            id: nameText
            // Name over subtitle, both centred as a block: each keeps its own line height as the text grows.
            readonly property bool stacked: tile.compact && tile.subtitle !== ""
            x: tile.compact ? 44 : 0
            y: !tile.compact ? tile.iconSize + 6
                : stacked ? Math.max(0, (parent.height - implicitHeight - subtitleText.implicitHeight) / 2) : 0
            width: parent.width - x
            height: !tile.compact ? Math.max(0, parent.height - y) : stacked ? implicitHeight : parent.height
            text: Theme.plainText(tile.entry.label, Theme.menuTextLimit)
            textFormat: Text.PlainText
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: tile.fontSize
            horizontalAlignment: tile.compact ? Text.AlignLeft : Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
            maximumLineCount: tile.compact ? 1 : 2
            wrapMode: tile.compact ? Text.NoWrap : Text.Wrap
        }
        Text {
            id: subtitleText
            x: 44
            y: nameText.y + nameText.height
            width: parent.width - x
            height: implicitHeight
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
