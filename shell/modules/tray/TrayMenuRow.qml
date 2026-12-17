import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import qs.core
import qs.ui

// One row of a tray application's menu.
Button {
    id: row

    property bool separator: false
    // "check", "radio" or "" for a plain entry.
    property string toggleKind: ""
    property int toggleState: Qt.Unchecked
    property url iconSource: ""
    property bool submenu: false
    property bool backward: false

    focusPolicy: separator ? Qt.NoFocus : Qt.StrongFocus
    padding: separator ? 0 : 6
    implicitHeight: separator ? Theme.spacing
        : Math.max(Theme.rowHeight, implicitContentHeight + topPadding + bottomPadding)
    opacity: enabled || separator ? 1 : Theme.disabledControlOpacity
    Keys.onReturnPressed: event => { if (!event.isAutoRepeat) row.clicked(); }
    Keys.onEnterPressed: event => { if (!event.isAutoRepeat) row.clicked(); }

    Accessible.role: separator ? Accessible.Separator : Accessible.MenuItem
    Accessible.name: text
    Accessible.checkable: toggleKind !== ""
    Accessible.checked: toggleState === Qt.Checked

    background: Rectangle {
        radius: 6
        color: !row.separator && (row.hovered || row.activeFocus) ? Theme.controlFill(row) : Theme.clear
        border.width: row.activeFocus ? 2 : 0
        border.color: Theme.accent

        Rectangle {
            anchors.centerIn: parent
            width: parent.width
            height: 1
            color: Theme.panelOutline
            visible: row.separator
        }
    }

    contentItem: RowLayout {
        spacing: 6
        visible: !row.separator

        IconGlyph {
            visible: row.backward
            text: Icons.glyph("previous")
            color: Theme.text
        }
        Rectangle {
            objectName: "trayEntryMark"
            Layout.preferredWidth: 12
            Layout.preferredHeight: 12
            visible: row.toggleKind !== ""
            radius: row.toggleKind === "radio" ? 6 : 2
            color: Theme.clear
            border.width: 1
            border.color: Theme.text

            Rectangle {
                anchors.centerIn: parent
                width: 6
                height: row.toggleState === Qt.PartiallyChecked ? 2 : 6
                radius: row.toggleKind === "radio" ? 3 : 1
                color: Theme.accent
                visible: row.toggleState !== Qt.Unchecked
            }
        }
        IconImage {
            Layout.preferredWidth: 16
            Layout.preferredHeight: 16
            sourceSize.width: 16
            sourceSize.height: 16
            source: row.iconSource
            fillMode: Image.PreserveAspectFit
            visible: status === Image.Ready
        }
        Text {
            objectName: "trayEntryText"
            Layout.fillWidth: true
            text: row.text
            textFormat: Text.PlainText
            elide: Text.ElideRight
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
        }
        IconGlyph {
            objectName: "trayEntryArrow"
            visible: row.submenu
            text: Icons.glyph("next")
            color: Theme.text
        }
    }
}
