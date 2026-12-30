pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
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
        onTriggered: buttons.cancelItem.forceActiveFocus()
    }
    onBackingWindowVisibleChanged: if (backingWindowVisible) focusLater.start()

    function answer(accepted: bool): void {
        if (!accepted || armed)
            answered(accepted);
    }

    // What does not fit is also reached with the keyboard: the buttons leave Page Up and Page Down alone.
    function scrollPage(step: int): void {
        const bottom = Math.max(0, scroll.contentHeight - scroll.height);
        scroll.contentY = Math.max(0, Math.min(bottom, scroll.contentY + step * scroll.height * 0.8));
    }

    FocusScope {
        anchors.fill: parent
        focus: true
        Keys.onEscapePressed: event => {
            window.answer(false);
            event.accepted = true;
        }
        Keys.onPressed: event => {
            const step = event.key === Qt.Key_PageDown ? 1 : event.key === Qt.Key_PageUp ? -1 : 0;
            if (step !== 0) {
                window.scrollPage(step);
                event.accepted = true;
            }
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
                // The room of the bar is always kept: the wrapped height never depends on whether it shows.
                contentWidth: width - scrollBar.implicitWidth - Theme.menuRowSpacing
                contentHeight: details.implicitHeight
                ScrollBar.vertical: ThemedScrollBar { id: scrollBar }

                Column {
                    id: details
                    width: parent.width
                    spacing: Theme.spacing

                    Line {
                        text: I18n.t("modules_manager.trust_title")
                        color: Theme.text
                    }
                    Field { key: "modules_manager.field_name"; value: window.request?.name }
                    Field { key: "modules_manager.field_id"; value: window.request?.id }
                    Field { key: "modules_manager.field_origin"; value: window.request?.origin }
                    Field {
                        visible: !!window.request?.commit
                        key: "modules_manager.field_commit"
                        value: window.request?.commit
                    }
                    Field { key: "modules_manager.field_sha256"; value: window.request?.sha256 }
                    Field {
                        key: "modules_manager.field_network"
                        value: I18n.t(window.request?.network === true
                            ? "modules_manager.network_yes" : "modules_manager.network_no")
                    }
                    Field { key: "modules_manager.field_capabilities"; value: window.request?.capabilities }
                    Field { key: "modules_manager.field_required"; value: window.request?.required }
                    Field { key: "modules_manager.field_optional"; value: window.request?.optional }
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

    // Label and value have their own column and color: whatever a value wraps to starts in the value column,
    // so text of a module never passes for another field.
    component Field: Row {
        id: row
        required property string key
        property var value
        width: parent.width
        spacing: Theme.spacing

        Line {
            id: label
            width: Math.round(row.width * 0.3)
            text: I18n.t(row.key) + ":"
        }
        Line {
            width: row.width - label.width - row.spacing
            // Plain text of anything that came from a module or its repository.
            text: Theme.plainText(String(row.value ?? ""), 1024) || I18n.t("modules_manager.none")
            color: Theme.text
        }
    }
}
