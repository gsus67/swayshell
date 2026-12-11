import QtQuick
import qs.core

// Single-line text input drawn only from Theme tokens. Callers validate the value themselves.
Rectangle {
    id: field

    property string text: ""
    property string placeholder: ""
    property bool invalid: false
    property bool password: false
    property bool revealed: false

    onVisibleChanged: if (!visible) revealed = false
    onTextChanged: if (text === "") revealed = false
    signal edited(string value)

    implicitWidth: Theme.fieldWidth
    implicitHeight: Theme.rowHeight
    radius: Theme.radius
    color: Theme.surface
    border.width: Theme.borderWidth
    border.color: field.invalid ? Theme.warning : input.activeFocus ? Theme.accent : Theme.muted

    TextInput {
        id: input

        anchors.left: parent.left
        anchors.right: field.password ? visibilityToggle.left : parent.right
        anchors.top: parent.top
        anchors.bottom: parent.bottom
        anchors.leftMargin: Theme.spacing
        anchors.rightMargin: Theme.spacing
        verticalAlignment: TextInput.AlignVCenter
        clip: true
        text: field.text
        echoMode: field.password && !field.revealed ? TextInput.Password : TextInput.Normal
        selectByMouse: !field.password
        inputMethodHints: field.password
            ? Qt.ImhSensitiveData | Qt.ImhNoPredictiveText | Qt.ImhNoAutoUppercase : Qt.ImhNone
        color: Theme.text
        selectionColor: Theme.accent
        selectedTextColor: Theme.accentText
        font.family: Theme.fontFamily
        font.pixelSize: Theme.bodyFontSize
        onTextEdited: field.edited(input.text)
        Keys.onPressed: event => {
            event.accepted = field.password && (event.matches(StandardKey.Copy) || event.matches(StandardKey.Cut));
        }

        Text {
            anchors.fill: parent
            verticalAlignment: Text.AlignVCenter
            visible: input.text === "" && !input.activeFocus
            text: Theme.plainText(field.placeholder, 64)
            textFormat: Text.PlainText
            color: Theme.muted
            font: input.font
        }
    }
    IconButton {
        id: visibilityToggle

        visible: field.password
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        label: I18n.t(field.revealed ? "network.password_hide" : "network.password_show")
        onClicked: field.revealed = !field.revealed
    }
}
