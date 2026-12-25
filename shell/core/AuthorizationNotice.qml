import QtQuick

// Why the controls of a page of the Security window wait: another operation of the window is running
// and may be asking for an authorization, and the system shows one authorization prompt at a time.
// The window sets `waiting`; the notice only tells it, it never decides anything.
Text {
    id: notice

    // Whatever disables the controls of the page: another service holds an authorization prompt.
    property bool waiting: false

    objectName: "securityAuthorizationNotice"
    visible: waiting
    text: I18n.t("security.authorization_wait")
    textFormat: Text.PlainText
    wrapMode: Text.Wrap
    color: Theme.statusWarn
    font.family: Theme.fontFamily
    font.pixelSize: Theme.labelFontSize
    Accessible.role: Accessible.StaticText
    Accessible.name: text
}
