pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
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
    // Nor while the permissive domains are read: reading the summary again would end that read, with
    // its authorization prompt open, without saying why.
    readonly property bool canReload: Boolean(selinux && !selinux.loading && !selinux.running
        && !selinux.permissiveLoading && !selinux.localBooleansLoading)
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

    // The permissive domains of the policy. The read needs authorization, so it only
    // happens when the user asks for it and after the exact command was shown and confirmed; until
    // then (and after a failure) the page never says that there are none.
    property bool readConfirming: false
    // The card that confirms the read, for the owner of the scroll to bring it into view.
    readonly property Item readConfirmationCard: readCard
    readonly property bool canRead: status === "ok" && mode !== "disabled"
    readonly property string permissiveStatus: selinux ? selinux.permissiveStatus : ""
    readonly property bool permissiveReading: Boolean(selinux && selinux.permissiveLoading)
    // The process of a stopped read has not ended yet: the service does not preview another until it has.
    readonly property bool permissiveRunning: Boolean(selinux && selinux.permissiveRunning)
    // The read of the permissive domains asks for an authorization too: the return to Enforcing must not
    // ask for a second one (two prompts of Polkit) nor read the summary again (that ends the read).
    // The read of the booleans with a saved change (the booleans page) asks for one as well.
    readonly property bool permissiveBusy: permissiveReading || permissiveRunning
        || Boolean(selinux && (selinux.localBooleansLoading || selinux.localBooleansRunning))
    // Another page of the window applies a change (contexts, ports or fixes of the alerts, the firewall):
    // that change holds its own authorization prompt, so neither the read nor the return to Enforcing may
    // ask for a second one. The window sets it. The x button or Esc may close the window while they
    // work, and opening it again on this page must not offer a second prompt.
    property bool windowWorking: false
    // The service of this page is busy with something that is not the return to Enforcing shown here (a
    // boolean, a fix of the alerts, their terminal, or a stale result next to a change of another page):
    // nothing on this page says it, so the notice does. The return to Enforcing that is applying says
    // so itself, in its own line.
    readonly property bool otherOperation: busy && !(changedMode && Boolean(selinux.actionApplying))
    readonly property var permissiveDomains: permissiveStatus === "ok" ? selinux.permissiveDomains : []
    readonly property bool hasPermissive: permissiveDomains.length > 0
    readonly property string permissiveText: {
        if (permissiveReading)
            return I18n.t("selinux.permissive_loading");
        // The process of a dropped read has not ended: the button waits for it and says so, not "not read".
        if (permissiveRunning)
            return I18n.t("selinux.permissive_finishing");
        if (permissiveStatus === "error")
            return I18n.t(selinux.permissiveMessageKey || "selinux.permissive_read_failed");
        if (permissiveStatus === "ok")
            return hasPermissive ? I18n.t("selinux.permissive_warning", {count: permissiveDomains.length})
                : I18n.t("selinux.permissive_none");
        return I18n.t("selinux.permissive_not_read");
    }

    implicitHeight: content.implicitHeight + 2 * Theme.spacing

    onVisibleChanged: if (!visible) {
        cancelConfirmation();
        cancelRead();
    }
    onModeChanged: {
        if (mode !== "permissive")
            cancelConfirmation();
        if (!canRead)
            cancelRead();
    }

    // Whoever forgets the permissive domains (the window when it opens again on this page, a reload)
    // also drops the preview of their read: its confirmation would be left on screen without a command.
    Connections {
        target: view.selinux
        ignoreUnknownSignals: true

        function onPermissiveForgotten(): void {
            view.cancelRead();
        }
    }

    Keys.forwardTo: confirming ? [confirmationCard.focusedButton]
        : readConfirming ? [readCard.focusedButton] : []
    Keys.onEscapePressed: event => {
        event.accepted = confirming || readConfirming;
        if (event.accepted && !event.isAutoRepeat) {
            cancelConfirmation();
            cancelRead();
        }
    }

    // Reloads the summary. The service forgets the permissive domains read before: they would no longer
    // be the current ones, and reading them again asks for the authorization again.
    function reload(): void {
        if (!canReload)
            return;
        cancelRead();
        selinux.refresh();
    }

    // Only asks: the command is previewed first and nothing is read until it is confirmed. Nothing
    // is shown when the helper cannot be asked yet (the process of a stopped read has not ended).
    function armPermissive(): void {
        if (readConfirming || confirming || busy || permissiveBusy || windowWorking || !canRead)
            return;
        if (selinux.requestPermissivePreview())
            readConfirming = true;
    }

    // Lays the page out now, so that the position of its cards is the one that will be drawn.
    function layoutNow(): void {
        content.forceLayout();
    }

    function cancelRead(): void {
        if (readConfirming)
            closeRead();
    }

    // The read, started or not, shows its result in the card where its button is: the scroll goes back.
    function closeRead(): void {
        readConfirming = false;
        selinux.clearPermissivePreview();
        content.forceLayout();
        confirmationClosed(false);
        const active = view.Window.activeFocusItem;
        if (visible && readButton.visible && (!active || isInside(active)))
            readButton.forceActiveFocus(Qt.TabFocusReason);
    }

    function confirmRead(): void {
        if (readConfirming && !busy && !permissiveBusy && !windowWorking && selinux.loadPermissive())
            closeRead();
    }

    function armEnforcing(): void {
        if (confirming || readConfirming || busy || permissiveBusy || windowWorking || mode !== "permissive")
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
        if (confirming && !busy && !permissiveBusy && !windowWorking && selinux.applyEnforcing())
            closeConfirmation(true);
    }

    Column {
        id: content
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: Theme.spacing
        spacing: Theme.spacing * 1.5

        // The buttons below wait while another service of the window holds an authorization prompt or this
        // service applies something that is not the return to Enforcing (the read of the permissive
        // domains of this page has its own state). One notice, whichever the cause: never two equal ones.
        AuthorizationNotice {
            width: parent.width
            waiting: view.windowWorking || view.otherOperation
        }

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
                onClicked: view.reload()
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
            canConfirm: view.confirming && view.selinux.actionPreviewReady && !view.busy && !view.permissiveBusy
                && !view.windowWorking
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
            // The state on show may be stale while a new read runs: only the fill dims (never the text) and
            // the note says so.
            color: view.reading && view.loaded
                   ? Qt.alpha(Theme.surface, Theme.panelAlpha * Theme.disabledControlOpacity)
                   : Theme.surfaceGlass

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
            interactive: !view.busy && !view.permissiveBusy && !view.windowWorking && !view.confirming
                && !view.readConfirming
            color: Theme.surfaceGlass
            onClicked: if (interactive) view.armEnforcing()
            // Owned by the button, so the call is dropped with it.
            property Timer keepFocusLater: Timer {
                interval: 0
                onTriggered: view.keepFocus()
            }
            onVisibleChanged: if (!visible) keepFocusLater.start()
        }

        CommandConfirmationCard {
            id: readCard
            objectName: "selinuxPermissiveConfirmation"
            width: parent.width
            visible: view.readConfirming
            active: view.readConfirming
            summaryObjectName: "selinuxPermissiveConfirmationText"
            buttonsObjectName: "selinuxPermissiveConfirmationButtons"
            summary: I18n.t("selinux.permissive_confirm")
            steps: view.readConfirming ? view.selinux.permissivePreviewSteps : []
            loading: view.readConfirming && view.selinux.permissivePreviewLoading
            unavailable: view.readConfirming && view.selinux.permissivePreviewFailed
            canConfirm: view.readConfirming && view.selinux.permissivePreviewReady && !view.busy
                && !view.permissiveBusy && !view.windowWorking
            onCanceled: view.cancelRead()
            onConfirmed: view.confirmRead()

            Text {
                width: parent ? parent.width : 0
                visible: text !== ""
                text: view.readConfirming && view.selinux.permissivePreviewFailed
                    ? I18n.t(view.selinux.permissivePreviewMessageKey) : ""
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.statusWarn
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
            }
        }

        // Domains that run without SELinux enforcing them: read only on request, never changed here.
        SecurityCard {
            id: permissiveCard
            objectName: "selinuxPermissiveCard"
            width: parent.width
            visible: view.canRead
            implicitHeight: permissiveColumn.implicitHeight + 2 * Theme.spacing
            border.color: view.permissiveStatus === "error" ? Theme.statusBad
                : view.hasPermissive ? Theme.statusWarn : Theme.muted

            Column {
                id: permissiveColumn
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: Theme.spacing
                spacing: Theme.spacing

                Text {
                    width: parent.width
                    text: I18n.t("selinux.permissive_title")
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    color: Theme.text
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize + 2
                    font.bold: true
                    Accessible.role: Accessible.Heading
                    Accessible.name: text
                }

                Text {
                    width: parent.width
                    text: I18n.t("selinux.permissive_note")
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }

                // Says what was read; a read that failed is never shown as "none".
                Text {
                    objectName: "selinuxPermissiveStatus"
                    width: parent.width
                    text: view.permissiveText
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    color: view.permissiveStatus === "error" ? Theme.statusBad
                        : view.hasPermissive ? Theme.statusWarn : Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                    font.bold: view.hasPermissive
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }

                // Up to 1024 domains can come back: only the rows in view exist, and the list has its own
                // maximum height and scrolls, so every domain stays reachable. The height follows the content
                // but never drops below one row while there is something to show (a list of height 0 creates
                // no row, so its content would stay 0 high), and the rows kept ready cover the whole maximum
                // height: a short list shows all its rows complete, even those that wrap onto two lines.
                ListView {
                    id: domainList
                    objectName: "selinuxPermissiveDomains"
                    readonly property int maxListHeight: Theme.menuRowHeight * 8
                    width: parent.width
                    height: count > 0 ? Math.min(Math.max(contentHeight, Theme.menuRowHeight), maxListHeight) : 0
                    cacheBuffer: maxListHeight * 2
                    visible: view.hasPermissive
                    clip: true
                    boundsBehavior: Flickable.StopAtBounds
                    model: view.hasPermissive ? view.permissiveDomains : []
                    ScrollBar.vertical: ThemedScrollBar { id: domainScroll }

                    delegate: Text {
                        id: domainText
                        required property var modelData
                        objectName: "selinuxPermissiveDomain"
                        width: domainList.width - domainScroll.gutterWidth
                        text: I18n.t("selinux.permissive_domain", {
                            name: domainText.modelData.name,
                            kind: I18n.t("selinux.permissive_kind_" + domainText.modelData.kind)
                        })
                        textFormat: Text.PlainText
                        wrapMode: Text.WrapAnywhere
                        color: Theme.text
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.bodyFontSize
                        Accessible.role: Accessible.StaticText
                        Accessible.name: text
                    }
                }

                Text {
                    objectName: "selinuxPermissiveCommand"
                    width: parent.width
                    visible: view.permissiveStatus !== "" && view.selinux.permissiveCommand !== ""
                    text: view.permissiveStatus !== "" ? view.selinux.permissiveCommand : ""
                    textFormat: Text.PlainText
                    wrapMode: Text.WrapAnywhere
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }

                // Only asks: the command is previewed first and nothing is read until it is confirmed.
                IconButton {
                    id: readButton
                    objectName: "selinuxPermissiveLoad"
                    label: I18n.t("selinux.permissive_load")
                    interactive: !view.busy && !view.confirming && !view.readConfirming
                        && !view.permissiveBusy && !view.windowWorking
                    color: Theme.surfaceGlass
                    onClicked: if (interactive) view.armPermissive()
                }
            }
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
