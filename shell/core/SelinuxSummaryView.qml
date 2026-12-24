pragma ComponentBehavior: Bound
import QtQuick
import qs.ui

// SELinux summary: mode, policy and configured mode. The only change it offers is the return to
// Enforcing from Permissive, after the exact command is previewed and confirmed; it never offers to
// relax or turn off SELinux. Colours are Theme tokens.
Item {
    id: view

    signal booleansRequested()
    // The confirmation card closed. Unless the change started, the owner puts the scroll back.
    signal confirmationClosed(bool started)

    // SelinuxService (status, mode, policy, configMode, messageKey, loading).
    property var selinux: null

    readonly property string status: selinux ? selinux.status : ""
    readonly property string mode: status === "ok" && selinux ? selinux.mode : ""
    readonly property bool failed: status === "error"
    // The line that tells what coming back to Enforcing lasts (empty without the service).
    readonly property string enforcingNoticeKey: selinux ? selinux.enforcingConfirmNoticeKey() : ""
    readonly property bool unavailable: status === "unavailable"
    readonly property bool loaded: status !== ""
    // A read is in progress: the first one, or a later one over the state already shown.
    readonly property bool reading: Boolean(selinux && selinux.loading)
    // The service cannot start another read while its helper still runs (even after a time-out).
    readonly property bool canReload: Boolean(selinux && !selinux.loading && !selinux.running)
    readonly property color tone: mode === "enforcing" ? Theme.statusGood
        : mode === "permissive" ? Theme.statusWarn
        : mode === "disabled" || failed ? Theme.statusBad
        : Theme.muted
    readonly property string modeText: mode === "" ? "" : I18n.t("selinux.mode_" + mode)
    readonly property string messageText: {
        if (!loaded || reading)
            return I18n.t("selinux.loading");
        if (failed || unavailable)
            return I18n.t(selinux.messageKey || "selinux.read_failed");
        return "";
    }

    // The confirmation of the return to Enforcing is on screen.
    property bool confirming: false
    readonly property bool busy: Boolean(selinux
        && (selinux.actionApplying || selinux.applying || selinux.terminalRunning))
    // The last change of mode asked from here; the other changes belong to the alerts page.
    readonly property bool changedMode: Boolean(selinux && selinux.lastAction
        && selinux.lastAction.fields.operation === "enforcing")

    implicitHeight: content.implicitHeight + 2 * Theme.spacing

    onVisibleChanged: if (!visible) cancelConfirmation()
    onModeChanged: if (mode !== "permissive") cancelConfirmation()

    Keys.forwardTo: confirming ? [confirmationCard.focusedButton] : []
    Keys.onEscapePressed: event => {
        event.accepted = confirming;
        if (event.accepted && !event.isAutoRepeat)
            cancelConfirmation();
    }

    function armEnforcing(): void {
        if (confirming || busy || mode !== "permissive")
            return;
        confirming = true;
        selinux.requestEnforcingPreview();
    }

    function cancelConfirmation(): void {
        if (confirming)
            closeConfirmation(false);
    }

    // The page is laid out without the card before the scroll and the focus are put back.
    function closeConfirmation(started: bool): void {
        confirming = false;
        selinux.clearActionPreview();
        content.forceLayout();
        confirmationClosed(started);
        const active = view.Window.activeFocusItem;
        if (visible && returnButton.visible && (!active || isInside(active)))
            returnButton.forceActiveFocus(Qt.TabFocusReason);
    }

    function isInside(item: var): bool {
        for (let current = item; current; current = current.parent) {
            if (current === view)
                return true;
        }
        return false;
    }

    // Back in Enforcing the button is gone: the keyboard it had stays on the page, unless the user left.
    function keepFocus(): void {
        if (!visible || returnButton.visible || !returnButton.focus)
            return;
        const active = view.Window.activeFocusItem;
        let above = view;
        while (above && above !== active)
            above = above.parent;
        if (!active || above === active || isInside(active))
            booleansButton.forceActiveFocus(Qt.TabFocusReason);
    }

    function confirmEnforcing(): void {
        if (confirming && !busy && selinux.applyEnforcing())
            closeConfirmation(true);
    }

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
                wrapMode: Text.Wrap
                Accessible.role: Accessible.Heading
                Accessible.name: text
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
                onClicked: view.selinux.refresh()
            }
        }

        CommandConfirmationCard {
            id: confirmationCard
            objectName: "selinuxEnforcingConfirmation"
            width: parent.width
            visible: view.confirming
            active: view.confirming
            summaryObjectName: "selinuxEnforcingConfirmationText"
            buttonsObjectName: "selinuxEnforcingConfirmationButtons"
            summary: I18n.t("selinux.enforcing_confirm")
                + (view.enforcingNoticeKey !== "" ? "\n" + I18n.t(view.enforcingNoticeKey) : "")
            steps: view.confirming ? view.selinux.actionPreviewSteps : []
            loading: view.confirming && view.selinux.actionPreviewLoading
            unavailable: view.confirming && view.selinux.actionPreviewFailed
            canConfirm: view.confirming && view.selinux.actionPreviewReady && !view.busy
            onCanceled: view.cancelConfirmation()
            onConfirmed: view.confirmEnforcing()

            Text {
                width: parent ? parent.width : 0
                visible: text !== ""
                text: view.confirming && view.selinux.actionPreviewFailed
                    ? I18n.t(view.selinux.actionPreviewMessageKey) : ""
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.statusWarn
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
            }
            Text {
                width: parent ? parent.width : 0
                text: I18n.t("selinux.polkit_note")
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
            }
        }

        Text {
            objectName: "selinuxEnforcingResult"
            width: parent.width
            visible: view.changedMode && text !== ""
            text: !view.changedMode ? ""
                : view.selinux.actionApplying ? I18n.t("selinux.enforcing_applying")
                : view.selinux.actionMessageKey !== "" ? I18n.t(view.selinux.actionMessageKey) : ""
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            color: !view.changedMode || view.selinux.actionApplying ? Theme.muted
                : view.selinux.actionOk ? Theme.statusGood : Theme.statusBad
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            Accessible.role: Accessible.StaticText
            Accessible.name: text
        }

        SecurityCard {
            id: card
            objectName: "selinuxSummaryCard"
            width: parent.width
            implicitHeight: cardColumn.implicitHeight + 2 * Theme.spacing
            border.color: view.tone
            // The state on show may be stale while a new read runs: only the fill dims (never the text) and the note says so.
            color: view.reading && view.loaded ? Qt.alpha(Theme.surface, Theme.panelAlpha * Theme.disabledControlOpacity) : Theme.surfaceGlass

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
                    wrapMode: Text.Wrap
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }

                Text {
                    objectName: "selinuxConfigMode"
                    width: parent.width
                    visible: view.mode !== "" && view.selinux.configMode !== ""
                    text: I18n.t("selinux.config_mode", {
                        mode: view.selinux && view.selinux.configMode !== ""
                            ? I18n.t("selinux.mode_" + view.selinux.configMode) : ""})
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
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

        // Only asks: nothing changes until the previewed command is confirmed.
        IconButton {
            id: returnButton
            objectName: "selinuxReturnEnforcing"
            visible: view.status === "ok" && view.mode === "permissive"
            label: I18n.t("selinux.return_enforcing")
            interactive: !view.busy && !view.confirming
            color: Theme.surfaceGlass
            onClicked: if (interactive) view.armEnforcing()
            // Owned by the button, so the call is dropped with it.
            property Timer keepFocusLater: Timer {
                interval: 0
                onTriggered: view.keepFocus()
            }
            onVisibleChanged: if (!visible) keepFocusLater.start()
        }

        // Only moves to the booleans page; it changes nothing by itself.
        IconButton {
            id: booleansButton
            objectName: "selinuxViewBooleans"
            label: I18n.t("selinux.view_booleans")
            color: Theme.surfaceGlass
            onClicked: view.booleansRequested()
        }
    }
}
