pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import qs.core
import qs.ui

Item {
    id: panel

    required property var settings
    required property var screen
    required property var services

    readonly property var vpn: services.vpn
    readonly property var snapshot: vpn?.snapshot ?? ({ tunnels: [], active: null })
    readonly property bool busy: !vpn || vpn.busy
    readonly property string feedback: vpn?.launchError || snapshot.message || ""
    readonly property string dependencies: snapshot.dependency || ""
    property bool importing: false

    implicitWidth: 28 * Theme.bodyFontSize
    implicitHeight: contents.implicitHeight + 2 * Theme.spacing

    Component.onCompleted: vpn?.run("list")

    function importFile(): void {
        if (busy || !path.text.length)
            return;
        vpn.run("import", path.text);
        path.clear();
        importing = false;
    }

    Column {
        id: contents
        anchors.fill: parent
        anchors.margins: Theme.spacing
        spacing: Theme.spacing

        ListRow {
            width: parent.width
            label: I18n.t("module.vpn.name") + " · WireGuard"
        }

        ListView {
            id: tunnels
            width: parent.width
            height: Math.min(6 * Theme.rowHeight, contentHeight)
            visible: count > 0
            clip: true
            model: panel.snapshot.tunnels
            ScrollBar.vertical: ThemedScrollBar {}

            delegate: ListRow {
                required property var modelData
                width: tunnels.width - Theme.spacing
                // implicitHeight does not count the second line.
                height: contextLabel !== "" ? Theme.menuDetailHeight : Math.max(implicitHeight, Theme.rowHeight)
                label: Theme.plainText(modelData.name, 120)
                readonly property bool unanswered: modelData.active && !modelData.connected
                // The second line is a single one: a duplicate that does not answer has its own short text.
                contextLabel: !modelData.actionable
                    ? I18n.t(unanswered ? "vpn.duplicate_unanswered" : "vpn.duplicate_name")
                    : unanswered ? I18n.t("vpn.state_connecting") : ""
                switchVisible: true
                switchChecked: modelData.active
                switchInteractive: modelData.actionable && !panel.busy
                onSwitchRequested: panel.vpn.run(modelData.active ? "down" : "up", modelData.name)
            }
        }

        Text {
            width: parent.width
            visible: text !== ""
            text: I18n.t(panel.busy ? "vpn.loading" : panel.feedback
                || (panel.snapshot.active === false && !tunnels.count ? "vpn.empty" : ""))
            textFormat: Text.PlainText
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            color: panel.feedback && !panel.busy ? Theme.warning : Theme.muted
            wrapMode: Text.Wrap
        }

        Text {
            width: parent.width
            visible: text !== ""
            text: I18n.t(panel.dependencies)
            textFormat: Text.PlainText
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            color: Theme.warning
            wrapMode: Text.Wrap
        }

        IconButton {
            visible: panel.dependencies !== ""
            label: I18n.t("vpn.install")
            enabled: !!panel.snapshot.installable && !panel.busy
            onClicked: panel.vpn.install()
        }

        Text {
            width: parent.width
            visible: panel.dependencies !== "" && !panel.snapshot.installable
            text: I18n.t("vpn.terminal_required")
            textFormat: Text.PlainText
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            color: Theme.muted
            wrapMode: Text.Wrap
        }

        Row {
            spacing: Theme.spacing

            IconButton {
                label: I18n.t("vpn.refresh")
                enabled: !panel.busy
                onClicked: panel.vpn.run("list")
            }

            IconButton {
                label: I18n.t("vpn.import")
                visible: panel.snapshot.active !== null
                enabled: !panel.busy && (!panel.importing || path.text.length > 0)
                onClicked: {
                    if (panel.importing) {
                        panel.importFile();
                    } else {
                        panel.importing = true;
                        path.forceActiveFocus();
                    }
                }
            }
        }

        TextField {
            id: path

            width: parent.width
            visible: panel.importing
            enabled: !panel.busy
            placeholderText: I18n.t("vpn.path")
            Accessible.name: placeholderText
            maximumLength: 4096
            color: Theme.text
            placeholderTextColor: Theme.muted
            selectionColor: Theme.accent
            selectedTextColor: Theme.accentText
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            background: Rectangle {
                color: Theme.surfaceGlass
                border.color: path.activeFocus ? Theme.accent : Theme.muted
                border.width: Theme.borderWidth
                radius: Theme.controlRadius
            }
            onAccepted: panel.importFile()
        }
    }
}
