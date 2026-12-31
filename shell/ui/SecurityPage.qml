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
    property string selectedSession: ""
    // Solo una lectura correcta permite presentar el estado y ofrecer activar.
    property bool stateKnown: false
    // Fallo de la última lectura; va aparte para no pisar el resultado de un cambio.
    property string probeError: ""
    // Sin estado conocido solo se ofrece la acción que reduce el riesgo.
    readonly property bool offersDisable: !stateKnown || securityState.enabled

    // The neighbours of the page in the Tab order of whoever shows it.
    property Item outsideFocus: null
    property Item outsideBacktabFocus: null
    readonly property Item focused: controls().find(control => control.activeFocus) ?? null

    Component.onCompleted: probe.running = true

    // The buttons take no Tab of their own, so it reaches the page, which walks them in this order.
    Keys.onTabPressed: event => { event.accepted = root.step(false); }
    Keys.onBacktabPressed: event => { event.accepted = root.step(true); }

    function controls(): var {
        const sessions = [];
        for (let i = 0; i < sessionList.count; i++) sessions.push(sessionList.itemAt(i));
        return [retryButton].concat(sessions, [toggleButton, confirmButton, cancelButton])
            .filter(control => control && control.visible && control.enabled);
    }

    function focusControl(control: Item, back: bool): bool {
        if (!control) return false;
        control.forceActiveFocus(back ? Qt.BacktabFocusReason : Qt.TabFocusReason);
        if (control !== outsideFocus && control !== outsideBacktabFocus) {
            const y = control.mapToItem(content, 0, 0).y;
            contentY = Math.max(Math.min(contentY, y), y + control.height - height);
        }
        return true;
    }

    // Into the page from outside: the first control, or the last one going back.
    function enter(back: bool): bool {
        const list = controls();
        return focusControl(list[back ? list.length - 1 : 0] ?? null, back);
    }

    function step(back: bool): bool {
        const list = controls();
        const next = list[list.indexOf(focused) + (back ? -1 : 1)];
        return focusControl(next ?? (back ? outsideBacktabFocus : outsideFocus), back);
    }

    function isState(value: var): bool {
        return !!value && typeof value.user === "string" && Array.isArray(value.sessions)
            && value.sessions.every(entry => typeof entry === "string")
            && typeof value.enabled === "boolean" && typeof value.canEnable === "boolean"
            && typeof value.reason === "string";
    }

    function readFailed(error: var): void {
        root.stateKnown = false;
        root.confirming = false;
        root.probeError = error && error !== "security.failed" ? error : "security.probe_failed";
    }

    ScriptProcess {
        id: probe
        objectName: "securityProbe"
        script: "modules/startmenu/security.py"
        arguments: ["probe"]
        onExited: code => {
            try {
                const result = JSON.parse(probe.text);
                if (code !== 0) {
                    root.readFailed(result.error);
                    return;
                }
                if (!root.isState(result)) {
                    root.readFailed("");
                    return;
                }
                // Una confirmación pedida sobre la lectura anterior deja de valer.
                root.confirming = false;
                root.securityState = result;
                if (!root.securityState.sessions.includes(root.selectedSession))
                    root.selectedSession = root.securityState.sessions[0] ?? "";
                root.stateKnown = true;
                root.probeError = "";
            } catch (error) { root.readFailed(""); }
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
            objectName: "securityStatus"
            Layout.fillWidth: true
            visible: root.stateKnown
            text: I18n.t(root.securityState.enabled ? "security.enabled" : "security.disabled", {user: root.securityState.user})
            textFormat: Text.PlainText
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            wrapMode: Text.Wrap
        }
        Text {
            objectName: "securityProbeError"
            Layout.fillWidth: true
            visible: root.probeError !== ""
            text: root.probeError ? I18n.t(root.probeError) : ""
            textFormat: Text.PlainText
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            wrapMode: Text.Wrap
        }
        IconButton {
            id: retryButton
            objectName: "securityRetry"
            activeFocusOnTab: false
            onVisibleChanged: if (!visible && activeFocus) toggleButton.forceActiveFocus()
            label: I18n.t("security.retry")
            visible: root.probeError !== ""
            interactive: !probe.running && !writer.running
            onClicked: {
                if (!interactive) return;
                probe.running = true;
            }
        }
        Text {
            objectName: "securityReason"
            Layout.fillWidth: true
            visible: root.stateKnown && !!root.securityState.reason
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
                id: sessionList
                model: root.stateKnown ? root.securityState.sessions : []
                delegate: IconButton {
                    required property string modelData
                    objectName: "securitySession-" + modelData
                    activeFocusOnTab: false
                    label: modelData
                    highlighted: root.selectedSession === modelData
                    checkable: true
                    checked: highlighted
                    groupChoice: true
                    interactive: !writer.running && !root.confirming
                    onClicked: root.selectedSession = modelData
                }
            }
        }
        IconButton {
            id: toggleButton
            objectName: "securityToggle"
            activeFocusOnTab: false
            // The confirmation hands the keyboard to Cancel, so that a second Enter enables nothing.
            onVisibleChanged: if (!visible && activeFocus && root.confirming) cancelButton.forceActiveFocus()
            label: I18n.t(root.offersDisable ? "security.disable" : "security.enable")
            // Una cuenta rechazada por el programa tampoco puede desactivar.
            visible: !root.confirming && (root.stateKnown || root.probeError === "security.probe_failed")
            interactive: !probe.running && !writer.running && (root.offersDisable || (root.securityState.canEnable && root.selectedSession !== ""))
            onClicked: {
                if (!interactive) return;
                root.message = "";
                if (root.offersDisable) {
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
                id: confirmButton
                objectName: "securityConfirm"
                activeFocusOnTab: false
                onVisibleChanged: if (!visible && activeFocus) toggleButton.forceActiveFocus()
                label: I18n.t("security.confirm")
                interactive: !probe.running && !writer.running && root.stateKnown && root.securityState.canEnable && root.selectedSession !== ""
                onClicked: {
                    if (!interactive) return;
                    writer.arguments = ["enable", root.securityState.user, root.selectedSession];
                    writer.running = true;
                }
            }
            IconButton {
                id: cancelButton
                objectName: "securityCancel"
                activeFocusOnTab: false
                onVisibleChanged: if (!visible && activeFocus) toggleButton.forceActiveFocus()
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
    }
}
