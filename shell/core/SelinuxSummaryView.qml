pragma ComponentBehavior: Bound
import QtQuick
import qs.ui

// SELinux summary: mode, policy and configured mode. Read only: it has no control
// that changes SELinux and never offers to turn it off; its one extra button only asks the
// window to show the booleans page. Colours are Theme tokens.
Item {
    id: view

    signal booleansRequested()

    // SelinuxService (status, mode, policy, configMode, messageKey, loading).
    property var selinux: null

    readonly property string status: selinux ? selinux.status : ""
    readonly property string mode: status === "ok" && selinux ? selinux.mode : ""
    readonly property bool failed: status === "error"
    readonly property bool unavailable: status === "unavailable"
    readonly property bool loaded: status !== ""
    // A read is in progress: the first one, or a later one over the state already shown.
    readonly property bool reading: Boolean(selinux && selinux.loading)
    // The service cannot start another read while its helper still runs (even after a time-out).
    readonly property bool canReload: Boolean(selinux && !selinux.loading && !selinux.running)
    readonly property color tone: mode === "enforcing" ? Theme.statusGood
        : mode === "permissive" ? Theme.statusWarn
        : mode === "disabled" || failed ? Theme.statusBad
        : Qt.alpha(Theme.muted, 0.3)
    readonly property string modeText: mode === "" ? "" : I18n.t("selinux.mode_" + mode)
    readonly property string messageText: {
        if (!loaded || reading)
            return I18n.t("selinux.loading");
        if (failed || unavailable)
            return I18n.t(selinux.messageKey || "selinux.read_failed");
        return "";
    }

    implicitHeight: content.implicitHeight + 2 * Theme.spacing

    Column {
        id: content
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: Theme.spacing
        spacing: Theme.spacing * 1.5

        Item {
            width: parent.width
            implicitHeight: Math.max(titleText.implicitHeight, reloadButton.implicitHeight)

            Text {
                id: titleText
                anchors.left: parent.left
                anchors.right: reloadButton.left
                anchors.rightMargin: Theme.spacing
                anchors.verticalCenter: parent.verticalCenter
                text: I18n.t("selinux.title")
                textFormat: Text.PlainText
                elide: Text.ElideRight
                color: Theme.text
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize + 5
                font.bold: true
            }

            // Reads the state again; it changes nothing in SELinux.
            IconButton {
                id: reloadButton
                objectName: "selinuxReload"
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                icon: Icons.glyph("update")
                label: I18n.t("selinux.reload")
                interactive: view.canReload
                color: Theme.surfaceGlass
                opacity: interactive ? 1 : Theme.disabledControlOpacity
                onClicked: view.selinux.refresh()
            }
        }

        SecurityCard {
            id: card
            objectName: "selinuxSummaryCard"
            width: parent.width
            implicitHeight: cardColumn.implicitHeight + 2 * Theme.spacing
            border.color: view.tone
            // The state on show may be stale while a new read runs: the card dims and says so.
            opacity: view.reading && view.loaded ? Theme.disabledControlOpacity : 1

            Column {
                id: cardColumn
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: Theme.spacing
                spacing: Theme.spacing

                Row {
                    width: parent.width
                    spacing: Theme.spacing
                    visible: view.mode !== ""

                    IconGlyph {
                        id: modeIcon
                        anchors.verticalCenter: parent.verticalCenter
                        slotSize: Theme.menuDetailHeight
                        inkSize: Math.round(slotSize * 0.65)
                        text: Icons.glyph("shield")
                        color: view.tone
                    }

                    Text {
                        objectName: "selinuxModeText"
                        width: Math.max(0, parent.width - modeIcon.implicitWidth - parent.spacing
                                           - (badge.visible ? badge.width + parent.spacing : 0))
                        anchors.verticalCenter: parent.verticalCenter
                        text: view.modeText
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        color: Theme.text
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.bodyFontSize + 2
                        font.bold: true
                    }

                    Rectangle {
                        id: badge
                        objectName: "selinuxBadge"
                        visible: view.mode === "permissive"
                        width: visible ? badgeText.implicitWidth + 2 * Theme.spacing : 0
                        height: badgeText.implicitHeight + Theme.spacing
                        anchors.verticalCenter: parent.verticalCenter
                        radius: Theme.switchShape === "pill" ? height / 2 : 0
                        color: Theme.clear
                        border.width: Theme.borderWidth
                        border.color: Theme.statusWarn

                        Text {
                            id: badgeText
                            anchors.centerIn: parent
                            text: I18n.t("selinux.badge_log_only")
                            textFormat: Text.PlainText
                            color: Theme.statusWarn
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.labelFontSize
                            font.bold: true
                        }
                    }
                }

                Text {
                    objectName: "selinuxStateNote"
                    width: parent.width
                    visible: view.mode === "enforcing" || view.mode === "permissive"
                    text: view.mode === "" ? "" : I18n.t("selinux.state_" + view.mode)
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    color: Theme.text
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                }

                Text {
                    objectName: "selinuxDisabledNote"
                    width: parent.width
                    visible: view.mode === "disabled"
                    text: I18n.t("selinux.disabled_note")
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    color: Theme.text
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                }

                Text {
                    objectName: "selinuxPolicy"
                    width: parent.width
                    visible: view.mode !== "" && view.mode !== "disabled" && view.selinux.policy !== ""
                    text: I18n.t("selinux.policy", {policy: view.selinux ? view.selinux.policy : ""})
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                }

                Text {
                    objectName: "selinuxConfigMode"
                    width: parent.width
                    visible: view.mode !== "" && view.selinux.configMode !== ""
                    text: I18n.t("selinux.config_mode", {
                        mode: view.selinux && view.selinux.configMode !== ""
                            ? I18n.t("selinux.mode_" + view.selinux.configMode) : ""})
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                }

                Text {
                    objectName: "selinuxMessage"
                    width: parent.width
                    visible: view.messageText !== ""
                    text: view.messageText
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    color: view.failed && !view.reading ? Theme.statusBad : Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                }

                Text {
                    objectName: "selinuxFixedNote"
                    width: parent.width
                    visible: view.mode === "enforcing" || view.mode === "permissive"
                    text: I18n.t("selinux.cannot_disable")
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                }
            }
        }

        // Only moves to the booleans page; it changes nothing by itself.
        IconButton {
            objectName: "selinuxViewBooleans"
            label: I18n.t("selinux.view_booleans")
            color: Theme.surfaceGlass
            onClicked: view.booleansRequested()
        }
    }
}
