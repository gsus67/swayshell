pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Wayland
import qs.core
import qs.ui

// The Yes/No question to authorize an external module (shell/trust.qml). It sits in the overlay layer and owns
// the keyboard. No has the focus and Yes is only enabled one second after the window is on screen, so a click
// or a key meant for something else never accepts.
PanelWindow {
    id: window

    // {id, name, origin, commit, sha256, network, capabilities, required, optional} from swayshellctl.
    property var request: null
    property bool armed: false
    signal answered(bool accepted)

    visible: request !== null
    anchors { top: true; bottom: true; left: true; right: true }
    exclusionMode: ExclusionMode.Ignore
    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.keyboardFocus: WlrKeyboardFocus.Exclusive
    surfaceFormat.opaque: false
    color: Theme.clear

    property Timer arming: Timer {
        interval: 1000
        running: window.backingWindowVisible
        onTriggered: window.armed = true
    }
    property Timer focusLater: Timer {
        interval: 0
        running: window.backingWindowVisible
        onTriggered: buttons.cancelItem.forceActiveFocus()
    }

    function answer(accepted: bool): void {
        if (!accepted || armed)
            answered(accepted);
    }

    // Plain text of anything that came from a module or its repository.
    function field(key: string, value: var): string {
        return I18n.t(key) + ": " + (Theme.plainText(String(value ?? ""), 1024) || I18n.t("modules_manager.none"));
    }

    FocusScope {
        anchors.fill: parent
        focus: true
        Keys.onEscapePressed: event => {
            window.answer(false);
            event.accepted = true;
        }

        Rectangle {
            anchors.fill: parent
            color: Qt.rgba(0, 0, 0, 0.35)

            // A click outside the frame neither closes nor blurs the question.
            MouseArea {
                anchors.fill: parent
                onPressed: mouse => {
                    mouse.accepted = true;
                    buttons.cancelItem.forceActiveFocus();
                }
            }
        }

        Rectangle {
            anchors.centerIn: parent
            width: Math.min(parent.width - 2 * Theme.spacing, Theme.menuWidth * 1.8)
            height: Math.min(parent.height - 2 * Theme.spacing,
                details.implicitHeight + warning.implicitHeight + buttons.height
                    + 2 * Theme.menuPadding + 2 * Theme.spacing)
            radius: Theme.panelRadius
            color: Theme.panelBackground
            border.width: Theme.borderWidth
            border.color: Theme.warning

            Flickable {
                id: scroll
                anchors {
                    top: parent.top
                    left: parent.left
                    right: parent.right
                    bottom: warning.top
                    margins: Theme.menuPadding
                    bottomMargin: Theme.spacing
                }
                clip: true
                contentWidth: width
                contentHeight: details.implicitHeight

                Column {
                    id: details
                    width: parent.width
                    spacing: Theme.spacing

                    Line {
                        text: I18n.t("modules_manager.trust_title")
                        color: Theme.text
                    }
                    Line { text: window.field("modules_manager.field_name", window.request?.name) }
                    Line { text: window.field("modules_manager.field_id", window.request?.id) }
                    Line { text: window.field("modules_manager.field_origin", window.request?.origin) }
                    Line {
                        visible: !!window.request?.commit
                        text: window.field("modules_manager.field_commit", window.request?.commit)
                    }
                    Line { text: window.field("modules_manager.field_sha256", window.request?.sha256) }
                    Line {
                        text: window.field("modules_manager.field_network", I18n.t(window.request?.network === true
                            ? "modules_manager.network_yes" : "modules_manager.network_no"))
                    }
                    Line { text: window.field("modules_manager.field_capabilities", window.request?.capabilities) }
                    Line { text: window.field("modules_manager.field_required", window.request?.required) }
                    Line { text: window.field("modules_manager.field_optional", window.request?.optional) }
                }
            }

            // Outside the scrolled area: what the module declares never pushes the warning out of sight.
            Line {
                id: warning
                anchors {
                    left: parent.left
                    right: parent.right
                    bottom: buttons.top
                    margins: Theme.menuPadding
                    bottomMargin: Theme.spacing
                }
                text: I18n.t("modules_manager.trust_window_warning")
                color: Theme.warning
            }

            ConfirmationButtons {
                id: buttons
                anchors {
                    right: parent.right
                    bottom: parent.bottom
                    margins: Theme.menuPadding
                }
                active: true
                canConfirm: window.armed
                cancelLabel: I18n.t("modules_manager.trust_no")
                confirmLabel: I18n.t("modules_manager.trust_yes")
                question: I18n.t("modules_manager.trust_title")
                onCanceled: window.answer(false)
                onConfirmed: window.answer(true)
            }
        }
    }

    component Line: Text {
        width: parent.width
        color: Theme.muted
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        font.family: Theme.fontFamily
        font.pixelSize: Theme.bodyFontSize
    }
}
