import QtQuick
import qs.ui

// Notice for a missing package. It shows the command the person can run
// themselves; nothing is installed or probed from here.
SecurityCard {
    id: card

    property string title: ""
    property string description: ""
    property string command: ""
    property bool canOpenTerminal: false
    signal openTerminalRequested()

    implicitHeight: column.implicitHeight + 2 * Theme.spacing

    Column {
        id: column
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: Theme.spacing
        spacing: Theme.spacing

        Row {
            width: parent.width
            spacing: Theme.spacing

            IconGlyph {
                id: warnIcon
                anchors.verticalCenter: parent.verticalCenter
                text: Icons.glyph("warning")
                color: Theme.statusWarn
            }
            Text {
                width: Math.max(0, parent.width - warnIcon.implicitWidth - parent.spacing)
                anchors.verticalCenter: parent.verticalCenter
                text: card.title
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.text
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
                font.bold: true
                Accessible.role: Accessible.Heading
                Accessible.name: text
            }
        }

        Text {
            width: parent.width
            text: card.description
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
        }

        Rectangle {
            width: parent.width
            visible: card.command !== ""
            implicitHeight: commandText.implicitHeight + Theme.spacing
            radius: Theme.controlRadius
            color: Theme.panelBackground
            border.width: Theme.borderWidth
            border.color: Theme.muted

            TextEdit {
                id: commandText
                objectName: "missingPackageCommand"
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                anchors.margins: Theme.spacing / 2
                readOnly: true
                textFormat: TextEdit.PlainText
                selectByMouse: true
                wrapMode: TextEdit.WrapAnywhere
                text: Theme.plainText(card.command, 200)
                color: Theme.text
                selectionColor: Theme.accent
                selectedTextColor: Theme.accentText
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
            }
        }

        IconButton {
            objectName: "missingPackageOpenTerminal"
            visible: card.canOpenTerminal
            icon: Icons.glyph("aur")
            label: I18n.t("firewall.open_terminal")
            highlighted: true
            color: Theme.accentGlass
            onClicked: card.openTerminalRequested()
        }
    }
}
