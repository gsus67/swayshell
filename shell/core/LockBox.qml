import QtQuick

// Minimal themed password prompt for the native lock screen.
FocusScope {
    id: box

    property bool active: true
    property bool authenticating: false
    // Pausa tras un fallo: se puede escribir (y se conserva), pero no enviar.
    property bool coolingDown: false
    property string errorText: ""
    readonly property bool inputActiveFocus: input.activeFocus
    readonly property int inputLength: input.length
    readonly property alias textInput: input

    signal submitted(string secret)
    signal edited()

    implicitWidth: Theme.lockBoxWidth
    implicitHeight: content.implicitHeight + 2 * Theme.menuPadding

    function clear(): void {
        input.text = "";
    }

    function focusInput(): void {
        if (active && visible)
            input.forceActiveFocus();
    }

    // A Timer child instead of a deferred call: it is dropped with the box.
    Timer {
        id: focusLater
        interval: 0
        onTriggered: box.focusInput()
    }

    onActiveChanged: {
        if (active)
            focusLater.start();
        else
            clear();
    }

    onAuthenticatingChanged: {
        if (!authenticating && active)
            focusLater.start();
    }

    Component.onCompleted: {
        if (active)
            focusLater.start();
    }

    Component.onDestruction: clear()

    Rectangle {
        id: frame
        objectName: "lockFrame"

        anchors.fill: parent
        radius: Theme.panelRadius
        color: Theme.panelBackground
        border.width: Theme.borderWidth
        border.color: box.errorText !== "" ? Theme.critical : Theme.accent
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

        Rectangle {
            id: field
            objectName: "lockField"

            width: parent.width
            height: Math.max(Theme.rowHeight, Theme.bodyFontSize + 2 * Theme.spacing)
            radius: Theme.controlRadius
            color: Theme.surfaceGlass
            border.width: Theme.borderWidth
            border.color: box.errorText !== "" ? Theme.critical : input.activeFocus ? Theme.accent : Theme.muted
            opacity: box.authenticating || box.coolingDown ? Theme.disabledControlOpacity : 1

            TextInput {
                id: input
                objectName: "lockInput"

                anchors.fill: parent
                anchors.leftMargin: Theme.spacing
                anchors.rightMargin: Theme.spacing
                verticalAlignment: TextInput.AlignVCenter
                clip: true
                focus: box.active
                enabled: box.active && !box.authenticating
                readOnly: !box.active || box.authenticating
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
                Accessible.name: I18n.t("lock.password")

                onTextEdited: box.edited()
                onAccepted: {
                    if (!box.active || box.authenticating || box.coolingDown || input.length === 0)
                        return;
                    const secret = input.text;
                    input.text = "";
                    box.submitted(secret);
                }

                Keys.onPressed: event => {
                    if (event.matches(StandardKey.Copy) || event.matches(StandardKey.Cut)) {
                        event.accepted = true;
                        return;
                    }
                    if (event.key === Qt.Key_Escape && !box.authenticating) {
                        input.text = "";
                        box.edited();
                        event.accepted = true;
                    }
                }
            }

            Text {
                id: placeholder
                objectName: "lockPlaceholder"

                anchors.fill: input
                verticalAlignment: Text.AlignVCenter
                visible: input.length === 0 && !input.preeditText
                text: I18n.t("lock.password")
                textFormat: Text.PlainText
                elide: Text.ElideRight
                color: Theme.muted
                font: input.font
            }
        }

        Text {
            id: errorLabel
            objectName: "lockError"

            width: parent.width
            visible: box.errorText !== ""
            text: box.errorText
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            horizontalAlignment: Text.AlignHCenter
            color: Theme.critical
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
        }
    }
}
