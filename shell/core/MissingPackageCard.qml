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
    // Another authorization prompt is open (or a read that holds one): the terminal asks for the
    // administrator password too, so its button waits.
    property bool terminalBlocked: false
    // The page already shows its own notice of the same cause: a second one would repeat it.
    property bool pageNoticeShown: false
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

        // Why the button waits: the person must not be left with a disabled button and no reason.
        AuthorizationNotice {
            objectName: "missingPackageWaiting"
            width: parent.width
            waiting: card.canOpenTerminal && card.terminalBlocked && !card.pageNoticeShown
        }

        IconButton {
            objectName: "missingPackageOpenTerminal"
            visible: card.canOpenTerminal
            interactive: !card.terminalBlocked
            icon: Icons.glyph("aur")
            label: I18n.t("firewall.open_terminal")
            highlighted: true
            color: Theme.accentGlass
            onClicked: if (interactive) card.openTerminalRequested()
        }
    }
}
