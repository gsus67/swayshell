pragma ComponentBehavior: Bound
import QtQuick
import qs.ui

// Password prompt of the native polkit agent, styled like the lock screen box.
// The secret lives only in `input`, travels once to AuthFlow.submit and is wiped
// on submit, cancel, completion and destruction: it is never logged, never kept
// in a property and never leaves the field on any other path.
FocusScope {
    id: prompt

    property var flow: null
    property bool attemptFailed: false
    readonly property bool active: flow !== null
    readonly property bool responseRequired: active && !flow.isCompleted && flow.isResponseRequired === true
    readonly property bool waiting: active && !flow.isCompleted && !responseRequired
    readonly property bool inputActiveFocus: input.activeFocus
    readonly property int inputLength: input.length
    readonly property alias textInput: input
    readonly property string identityName: active && flow.selectedIdentity
        ? flow.selectedIdentity.displayName : ""
    readonly property string infoText: active && flow.supplementaryIsError !== true
        ? flow.supplementaryMessage : ""
    readonly property string errorText: {
        if (!active)
            return "";
        if (flow.supplementaryIsError === true && flow.supplementaryMessage !== "")
            return flow.supplementaryMessage;
        if (flow.isCompleted && flow.isSuccessful === false && flow.isCancelled === false)
            return I18n.t("polkit.error");
        return attemptFailed ? I18n.t("polkit.failed") : "";
    }

    signal cancelled()

    implicitWidth: Theme.lockBoxWidth
    implicitHeight: content.implicitHeight + 2 * Theme.menuPadding

    function clear(): void {
        input.text = "";
    }

    function focusInput(): void {
        if (active && visible)
            input.forceActiveFocus();
    }

    function submitSecret(): void {
        if (!responseRequired || input.readOnly || input.length === 0)
            return;
        const secret = input.text;
        input.text = "";
        attemptFailed = false;
        flow.submit(secret);
    }

    function cancel(): void {
        clear();
        attemptFailed = false;
        cancelled();
    }

    // A Timer child instead of a deferred call: it is dropped with the prompt.
    Timer {
        id: focusLater
        interval: 0
        onTriggered: prompt.focusInput()
    }

    onFlowChanged: {
        clear();
        attemptFailed = false;
        focusLater.start();
    }

    onResponseRequiredChanged: {
        if (responseRequired) {
            clear();
            focusLater.start();
        }
    }

    onVisibleChanged: if (visible) focusLater.start()
    Component.onCompleted: focusLater.start()
    Component.onDestruction: clear()

    Connections {
        target: prompt.flow
        ignoreUnknownSignals: true

        function onAuthenticationFailed(): void {
            prompt.attemptFailed = true;
            focusLater.start();
        }

        function onIsCompletedChanged(): void {
            if (prompt.flow && prompt.flow.isCompleted)
                prompt.clear();
        }
    }

    Keys.onEscapePressed: event => {
        prompt.cancel();
        event.accepted = true;
    }

    Rectangle {
        id: frame
        objectName: "polkitFrame"

        anchors.fill: parent
        radius: Theme.panelRadius
        color: Theme.panelBackground
        border.width: Theme.borderWidth
        border.color: prompt.errorText !== "" ? Theme.critical : Theme.accent
    }

    Column {
        id: content

        anchors {
            left: parent.left
            right: parent.right
            verticalCenter: parent.verticalCenter
            leftMargin: Theme.menuPadding
            rightMargin: Theme.menuPadding
        }
        spacing: Theme.spacing

        Text {
            id: titleLabel
            objectName: "polkitTitle"

            width: parent.width
            text: I18n.t("polkit.title")
            textFormat: Text.PlainText
            elide: Text.ElideRight
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            font.bold: true
        }

        Text {
            id: messageLabel
            objectName: "polkitMessage"

            width: parent.width
            visible: text !== ""
            text: prompt.flow && prompt.flow.message ? prompt.flow.message : ""
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
        }

        Row {
            id: identityRow
            objectName: "polkitIdentityRow"

            width: parent.width
            visible: prompt.identityName !== ""
            spacing: Theme.spacing

            Text {
                id: identityLabel
                objectName: "polkitIdentityLabel"

                text: I18n.t("polkit.identity")
                textFormat: Text.PlainText
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
            }

            Text {
                id: identityValue
                objectName: "polkitIdentity"

                width: parent.width - identityLabel.width - parent.spacing
                text: prompt.identityName
                textFormat: Text.PlainText
                elide: Text.ElideRight
                color: Theme.text
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
            }
        }

        Rectangle {
            id: field
            objectName: "polkitField"

            width: parent.width
            height: Math.max(Theme.rowHeight, Theme.bodyFontSize + 2 * Theme.spacing)
            radius: Theme.controlRadius
            color: Theme.surfaceGlass
            border.width: Theme.borderWidth
            border.color: prompt.errorText !== "" ? Theme.critical
                : input.activeFocus ? Theme.accent : Theme.muted
            opacity: prompt.waiting ? Theme.disabledControlOpacity : 1

            TextInput {
                id: input
                objectName: "polkitInput"

                anchors.fill: parent
                anchors.leftMargin: Theme.spacing
                anchors.rightMargin: Theme.spacing
                verticalAlignment: TextInput.AlignVCenter
                clip: true
                focus: prompt.active
                enabled: prompt.responseRequired
                readOnly: !prompt.responseRequired
                // Always masked: polkit responses are secrets, even when the
                // protocol would allow echoing them.
                echoMode: TextInput.Password
                passwordCharacter: "•"
                selectByMouse: false
                maximumLength: 1024
                inputMethodHints: Qt.ImhSensitiveData | Qt.ImhNoPredictiveText
                    | Qt.ImhNoAutoUppercase | Qt.ImhHiddenText
                color: Theme.text
                selectionColor: Theme.accent
                selectedTextColor: Theme.accentText
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
                Accessible.name: I18n.t("polkit.password")

                onTextEdited: prompt.attemptFailed = false
                onAccepted: prompt.submitSecret()

                Keys.onPressed: event => {
                    if (event.matches(StandardKey.Copy) || event.matches(StandardKey.Cut)) {
                        event.accepted = true;
                        return;
                    }
                    if (event.key === Qt.Key_Escape) {
                        prompt.cancel();
                        event.accepted = true;
                    }
                }
            }

            Text {
                id: placeholder
                objectName: "polkitPlaceholder"

                anchors.fill: input
                verticalAlignment: Text.AlignVCenter
                visible: input.length === 0 && !input.preeditText
                text: I18n.t("polkit.password")
                textFormat: Text.PlainText
                elide: Text.ElideRight
                color: Theme.muted
                font: input.font
            }
        }

        Text {
            id: infoLabel
            objectName: "polkitInfo"

            width: parent.width
            visible: prompt.infoText !== "" && prompt.errorText === ""
            text: prompt.infoText
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
        }

        Text {
            id: errorLabel
            objectName: "polkitError"

            width: parent.width
            visible: prompt.errorText !== ""
            text: prompt.errorText
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            color: Theme.critical
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
        }

        Text {
            id: waitingLabel
            objectName: "polkitWaiting"

            width: parent.width
            visible: prompt.waiting
            text: I18n.t("polkit.authenticating")
            textFormat: Text.PlainText
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
        }

        Row {
            id: buttons
            objectName: "polkitButtons"

            anchors.horizontalCenter: parent.horizontalCenter
            spacing: Theme.spacing

            IconButton {
                id: cancelButton
                objectName: "polkitCancel"

                label: I18n.t("common.cancel")
                highlighted: activeFocus
                KeyNavigation.left: authenticateButton
                KeyNavigation.right: authenticateButton
                KeyNavigation.up: authenticateButton
                KeyNavigation.down: authenticateButton
                onClicked: prompt.cancel()
            }

            IconButton {
                id: authenticateButton
                objectName: "polkitAuthenticate"

                label: I18n.t("polkit.authenticate")
                highlighted: activeFocus
                urgent: true
                interactive: prompt.responseRequired && input.length > 0
                KeyNavigation.left: cancelButton
                KeyNavigation.right: cancelButton
                KeyNavigation.up: cancelButton
                KeyNavigation.down: cancelButton
                onClicked: if (interactive) prompt.submitSecret()
            }
        }
    }
}
