import QtQuick
import QtQuick.Layouts
import qs.core

Flickable {
    id: root
    clip: true
    contentHeight: content.implicitHeight
    boundsBehavior: Flickable.StopAtBounds
    property var securityState: ({user: "", sessions: [], enabled: false, canEnable: false, reason: ""})
    property bool confirming: false
    property string message: ""
    // Its own notice: a failed read must not overwrite what the writer reported.
    property bool probeFailed: false
    property string selectedSession: ""

    Component.onCompleted: probe.running = true

    ScriptProcess {
        id: probe
        objectName: "securityProbe"
        script: "modules/startmenu/security.py"
        arguments: ["probe"]
        onExited: code => {
            try {
                if (code !== 0) throw new Error();
                root.securityState = JSON.parse(probe.text);
                if (!root.securityState.sessions.includes(root.selectedSession))
                    root.selectedSession = root.securityState.sessions[0] ?? "";
                root.probeFailed = false;
            } catch (error) { root.probeFailed = true; }
        }
    }
    ScriptProcess {
        id: writer
        objectName: "securityWriter"
        script: "modules/startmenu/security.py"
        onExited: code => {
            // A writer that died or answered nonsense may have made the change first.
            try { root.message = JSON.parse(writer.text).error || (code === 0 ? "security.saved" : "security.uncertain"); }
            catch (error) { root.message = "security.uncertain"; }
            root.confirming = false;
            probe.running = true;
        }
    }
    ColumnLayout {
        id: content
        width: root.width

        Text {
            Layout.fillWidth: true
            text: I18n.t("security.autologin")
            textFormat: Text.PlainText
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            wrapMode: Text.Wrap
        }
        Text {
            Layout.fillWidth: true
            text: I18n.t("security.warning")
            textFormat: Text.PlainText
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            wrapMode: Text.Wrap
        }
        Text {
            Layout.fillWidth: true
            text: I18n.t(root.securityState.enabled ? "security.enabled" : "security.disabled", {user: root.securityState.user})
            textFormat: Text.PlainText
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            wrapMode: Text.Wrap
        }
        Text {
            objectName: "securityReason"
            Layout.fillWidth: true
            visible: !!root.securityState.reason
            text: root.securityState.reason ? I18n.t(root.securityState.reason) : ""
            textFormat: Text.PlainText
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            wrapMode: Text.Wrap
        }
        Flow {
            Layout.fillWidth: true
            spacing: Theme.menuRowSpacing
            Repeater {
                model: root.securityState.sessions
                delegate: IconButton {
                    required property string modelData
                    label: modelData
                    highlighted: root.selectedSession === modelData
                    interactive: !writer.running && !root.confirming
                    onClicked: root.selectedSession = modelData
                }
            }
        }
        IconButton {
            objectName: "securityToggle"
            label: I18n.t(root.securityState.enabled ? "security.disable" : "security.enable")
            visible: !root.confirming
            interactive: !probe.running && !writer.running && (root.securityState.enabled || (root.securityState.canEnable && root.selectedSession !== ""))
            onClicked: {
                if (!interactive) return;
                root.message = "";
                if (root.securityState.enabled) {
                    writer.arguments = ["disable", "", ""];
                    writer.running = true;
                } else root.confirming = true;
            }
        }
        Text {
            Layout.fillWidth: true
            visible: root.confirming
            text: I18n.t("security.confirm_warning", {user: root.securityState.user, session: root.selectedSession})
            textFormat: Text.PlainText
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            wrapMode: Text.Wrap
        }
        RowLayout {
            visible: root.confirming
            IconButton {
                objectName: "securityConfirm"
                label: I18n.t("security.confirm")
                interactive: !probe.running && !writer.running && root.securityState.canEnable && root.selectedSession !== ""
                onClicked: {
                    if (!interactive) return;
                    writer.arguments = ["enable", root.securityState.user, root.selectedSession];
                    writer.running = true;
                }
            }
            IconButton {
                objectName: "securityCancel"
                label: I18n.t("security.cancel")
                interactive: !writer.running
                onClicked: root.confirming = false
            }
        }
        Text {
            Layout.fillWidth: true
            text: root.message ? I18n.t(root.message) : ""
            textFormat: Text.PlainText
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            wrapMode: Text.Wrap
        }
        Text {
            objectName: "securityProbeFailed"
            Layout.fillWidth: true
            visible: root.probeFailed
            text: I18n.t("security.probe_failed")
            textFormat: Text.PlainText
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            wrapMode: Text.Wrap
        }
    }
}
