pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import Quickshell
import Quickshell.Wayland
import qs.core
import qs.ui

// The Yes/No question to authorize an external module or to remove a module (shell/trust.qml). It sits in the
// overlay layer and owns the keyboard. No has the focus and Yes is only enabled one second after the window is
// on screen, so a click or a key meant for something else never accepts. It shows the name, the ID and the warning;
// to authorize, the rest is behind a details button, except what gets installed.
PanelWindow {
    id: window

    // {id, name, origin, commit, sha256, network, capabilities, required, optional, setup} from swayshellctl, or
    // {action: "remove" | "disable", id, name} to remove a module.
    // `setup` is swayshell's own text of what activating the module also installs, or "".
    property var request: null
    // Not `title`: the window that stands in for this one in the tests already has a property with that name.
    readonly property string questionTitle: I18n.t(request?.action === "remove" ? "modules_manager.remove_title"
        : request?.action === "disable" ? "modules_manager.disable_title" : "modules_manager.trust_title")
    property bool armed: false
    // Closed again for every request.
    property bool detailsOpen: false
    readonly property string setupText: String(request?.setup ?? "")
    signal answered(bool accepted)

    onRequestChanged: {
        detailsOpen = false;
        scroll.contentY = 0;
    }
    onDetailsOpenChanged: scroll.contentY = 0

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
        if (!scroll.visible)
            return;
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
            id: card
            anchors.centerIn: parent
            width: Math.min(parent.width - 2 * Theme.spacing, Theme.menuWidth * 1.5)
            height: Math.min(parent.height - 2 * Theme.spacing,
                header.height + footer.height + 3 * Theme.menuPadding
                    + (scroll.visible ? content.implicitHeight + Theme.menuPadding : 0))
            radius: Theme.panelRadius
            color: Theme.panelBackground
            border.width: Theme.borderWidth
            border.color: Theme.warning

            // Outside the scrolled area: what the module declares never pushes the question, the name or the
            // warning out of sight.
            Column {
                id: header
                anchors {
                    top: parent.top
                    left: parent.left
                    right: parent.right
                    margins: Theme.menuPadding
                }
                spacing: Theme.spacing

                Line {
                    id: heading
                    text: window.questionTitle
                    color: Theme.text
                    font.pixelSize: Math.round(Theme.bodyFontSize * 1.3)
                    font.bold: true
                }
                // The name is text of the module and has no label: its frame holds every line it wraps to, so it
                // never passes for text of this window.
                Rectangle {
                    id: namePlate
                    width: parent.width
                    height: nameText.height + 2 * Theme.spacing
                    radius: Theme.controlRadius
                    color: Theme.surface
                    border.width: Theme.borderWidth
                    border.color: Qt.rgba(Theme.muted.r, Theme.muted.g, Theme.muted.b, 0.4)

                    Line {
                        id: nameText
                        x: Theme.spacing
                        y: Theme.spacing
                        width: parent.width - 2 * Theme.spacing
                        // With the ID: two modules may have the same name.
                        text: (Theme.plainText(String(window.request?.name ?? ""), 1024)
                            || I18n.t("modules_manager.none"))
                            + " · " + Theme.plainText(String(window.request?.id ?? ""), 1024)
                        color: Theme.text
                        font.bold: true
                    }
                }
                Line {
                    id: warning
                    text: I18n.t(window.request?.action === "remove" ? "modules_manager.remove_window_warning"
                        : window.request?.action === "disable" ? "modules_manager.disable_window_warning"
                        : "modules_manager.trust_window_warning")
                    color: Theme.warning
                }
            }

            Flickable {
                id: scroll
                anchors {
                    top: header.bottom
                    left: parent.left
                    right: parent.right
                    bottom: footer.top
                    leftMargin: Theme.menuPadding
                    rightMargin: Theme.menuPadding
                    topMargin: scroll.visible ? Theme.menuPadding : 0
                    bottomMargin: Theme.menuPadding
                }
                visible: window.detailsOpen || window.setupText !== ""
                clip: true
                // The room of the bar is always kept: the wrapped height never depends on whether it shows.
                contentWidth: width - scrollBar.implicitWidth - Theme.menuRowSpacing
                contentHeight: content.implicitHeight
                ScrollBar.vertical: ThemedScrollBar { id: scrollBar }

                Column {
                    id: content
                    width: parent.width
                    spacing: Theme.spacing

                    // Never behind the details button: the Yes also starts this. It scrolls, so a long list of
                    // programs never pushes the buttons off the screen.
                    Line {
                        id: setupNotice
                        visible: window.setupText !== ""
                        text: window.setupText
                        color: Theme.text
                    }

                    Column {
                        id: details
                        visible: window.detailsOpen
                        width: parent.width
                        spacing: Theme.spacing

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
            }

            Item {
                id: footer
                anchors {
                    left: parent.left
                    right: parent.right
                    bottom: parent.bottom
                    margins: Theme.menuPadding
                }
                height: buttons.height

                // Joins the keyboard cycle of the buttons: No, Yes, details.
                IconButton {
                    id: detailsButton
                    // A removal has nothing technical to show.
                    visible: !window.request?.action
                    anchors {
                        left: parent.left
                        verticalCenter: parent.verticalCenter
                    }
                    height: Theme.rowHeight
                    label: I18n.t(window.detailsOpen
                        ? "modules_manager.trust_details_hide" : "modules_manager.trust_details")
                    contentColor: Theme.muted
                    highlighted: activeFocus
                    ignoreAutoRepeat: true
                    KeyNavigation.tab: buttons.cancelItem
                    KeyNavigation.backtab: buttons.confirmItem
                    KeyNavigation.right: buttons.cancelItem
                    KeyNavigation.down: buttons.cancelItem
                    onClicked: window.detailsOpen = !window.detailsOpen
                }

                ConfirmationButtons {
                    id: buttons
                    anchors.right: parent.right
                    active: true
                    canConfirm: window.armed
                    extraStop: detailsButton
                    cancelLabel: I18n.t("modules_manager.trust_no")
                    confirmLabel: I18n.t("modules_manager.trust_yes")
                    question: window.questionTitle
                    onCanceled: window.answer(false)
                    onConfirmed: window.answer(true)
                }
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
            width: Math.round(row.width * 0.36)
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
