pragma ComponentBehavior: Bound
import QtQuick
import qs.ui
import "SelinuxAlerts.js" as Alerts
import "SelinuxContexts.js" as Contexts

// The denial alerts of the Security window (docs/DISENO-SELINUX-FIREWALL.md, section 2.4). Nothing is
// read until a confirmation that shows the exact command is accepted. A safe suggestion is applied
// only after its exact commands are previewed and confirmed, an advanced one can only be copied and a
// discarded one is never shown. Every text of sealert is plain text.
Item {
    id: view

    property var selinux: null
    // The service of file contexts and ports: it undoes and repeats the label and port fixes.
    property var contexts: null
    // The terminal that installs the missing package.
    property var installTerminal: null

    property string filter: "all"
    property string query: ""
    // {kind: "read"} | {kind: "fix", alertId, index} | {kind: "follow", via, request, terminal}
    property var pendingConfirmation: null
    readonly property bool confirming: pendingConfirmation !== null
    // Which preview the open confirmation asked for: "fix", "boolean", "contexts" or "".
    property string previewOwner: ""
    property string focusOrigin: ""
    // The confirmed read could not start yet: the confirmation stays open and says so.
    property bool readBusy: false
    // The suggestions with their details on screen, by key: the cards are built again on every filter.
    property var openDetails: ({})

    readonly property string status: selinux ? selinux.alertsStatus : ""
    readonly property bool loading: Boolean(selinux && selinux.alertsLoading)
    readonly property var alerts: status === "ok" ? selinux.alerts : []
    readonly property var fixableAlerts: alerts.filter(alert => view.fixable(alert))
    readonly property var shownAlerts: {
        const needle = query.trim().toLowerCase();
        const list = filter === "fixable" ? fixableAlerts : alerts;
        return needle === "" ? list : list.filter(alert => String(alert.source).toLowerCase().includes(needle)
            || (view.hasTarget(alert) && String(alert.target).toLowerCase().includes(needle)));
    }
    // The read of the permissive domains waits for its authorization (or its stopped process has not ended):
    // no fix, undo or retry asks for a second prompt of Polkit meanwhile. The window sets it.
    property bool permissiveBusy: false
    // Another service of the window (the firewall, the install terminal) holds an authorization prompt:
    // a second one would be a second authorization prompt. The window sets it.
    property bool windowWorking: false
    readonly property bool busy: Boolean(selinux
            && (selinux.applying || selinux.actionApplying || selinux.terminalRunning))
        || Boolean(contexts && (contexts.applying || contexts.terminalRunning || contexts.terminalStarting))
        || permissiveBusy || windowWorking
    readonly property var outcome: currentOutcome()
    // A change of ports is compared with the rules of the ports, which only the contexts page reads.
    readonly property bool revertNeedsPorts: Boolean(contexts) && contexts.needsPorts(outcome.revert)
    readonly property bool retryNeedsPorts: Boolean(contexts) && contexts.needsPorts(outcome.retry)

    readonly property var steps: {
        const pending = pendingConfirmation;
        if (!pending || !selinux)
            return [];
        if (pending.kind === "read")
            return [{type: "argv", command: Alerts.readCommand, copyable: true}];
        if (pending.kind === "fix")
            return selinux.actionPreviewSteps;
        return pending.via === "boolean" ? selinux.previewSteps : contexts.previewSteps;
    }
    readonly property bool previewLoading: {
        if (!selinux || previewOwner === "")
            return false;
        if (previewOwner === "fix")
            return selinux.actionPreviewLoading;
        return previewOwner === "boolean" ? selinux.previewLoading : contexts.previewLoading;
    }
    // Why there is no preview, or "".
    readonly property string previewError: {
        if (!selinux || previewOwner === "")
            return "";
        if (previewOwner === "fix")
            return selinux.actionPreviewFailed ? selinux.actionPreviewMessageKey : "";
        const source = previewOwner === "boolean" ? selinux : contexts;
        return source.previewFailed ? source.previewMessageKey : "";
    }
    readonly property bool canConfirmPending: {
        const pending = pendingConfirmation;
        if (!pending || !selinux)
            return false;
        if (pending.kind === "read")
            return !loading;
        if (busy)
            return false;
        if (pending.kind === "fix")
            return selinux.actionPreviewReady;
        const request = pending.request;
        return pending.via === "boolean" ? selinux.previewMatches(request.name, request.value, request.scope)
            : contexts.previewMatches(request);
    }

    // The confirmation card closed: the owner puts the scroll back, unless what was confirmed started
    // and its progress is at the top of the page.
    signal confirmationClosed(bool started)

    implicitWidth: 720
    implicitHeight: content.implicitHeight + 2 * Theme.spacing

    // A Timer child instead of a deferred call: it is dropped with the view.
    Timer {
        id: restoreFocusLater
        interval: 0
        onTriggered: view.restoreLostFocus()
    }

    onVisibleChanged: if (!visible) cancelConfirmation()
    onLoadingChanged: restoreFocusLater.start()
    onStatusChanged: restoreFocusLater.start()

    Keys.forwardTo: confirming ? [confirmationCard.focusedButton] : []
    Keys.onEscapePressed: event => {
        event.accepted = confirming;
        if (event.accepted && !event.isAutoRepeat)
            cancelConfirmation();
    }

    onPendingConfirmationChanged: syncPreview()

    Connections {
        target: view.selinux

        // A pending fix points into the list it was chosen from, and so do the open details.
        function onAlertsChanged(): void {
            view.openDetails = ({});
            if (view.pendingConfirmation && view.pendingConfirmation.kind === "fix")
                view.cancelConfirmation();
        }

        // The port lists the preview of a fix was made with changed: it is asked for again with the new
        // ones (a refused one too), so the card never stays without steps, loading or reason.
        function onPortFixPreviewDropped(): void {
            const pending = view.pendingConfirmation;
            if (pending && pending.kind === "fix" && view.previewOwner === "fix")
                view.selinux.requestFixPreview(pending.alertId, pending.index,
                    view.fixRules(pending.alertId, pending.index));
        }
    }

    Connections {
        target: view.installTerminal
        ignoreUnknownSignals: true

        function onRunningChanged(): void {
            restoreFocusLater.start();
        }
    }

    function fixable(alert: var): bool {
        return alert.suggestions.some(entry => entry.kind === "safe");
    }

    // A denial on a process or a capability has no object to name: sealert says "Unknown" or nothing.
    function hasTarget(alert: var): bool {
        return alert.target !== "" && alert.target !== "Unknown";
    }

    function titleText(alert: var): string {
        if (hasTarget(alert))
            return I18n.t("selinux.alerts_card_title", {source: alert.source, target: alert.target});
        return alert.permission ? I18n.t("selinux.alerts_card_title_no_target",
                {source: alert.source, permission: alert.permission, class: alert.class})
            : I18n.t("selinux.alerts_card_title_source", {source: alert.source});
    }

    function toggleDetails(key: string): void {
        const next = Object.assign({}, openDetails);
        next[key] = next[key] !== true;
        openDetails = next;
    }

    // The suggestions that may be on screen, each with its index in the alert.
    function visibleSuggestions(alert: var): var {
        const list = [];
        for (let index = 0; index < alert.suggestions.length; index++) {
            if (alert.suggestions[index].kind !== "discarded")
                list.push({entry: alert.suggestions[index], index: index});
        }
        return list;
    }

    function metaText(alert: var): string {
        const parts = [];
        if (alert.lastSeen)
            parts.push(I18n.t("selinux.alerts_last_seen", {when: alert.lastSeen}));
        if (alert.count !== null)
            parts.push(alert.count === 1 ? I18n.t("selinux.alerts_seen_once")
                : I18n.t("selinux.alerts_seen_times", {count: alert.count}));
        if (alert.permission)
            parts.push(I18n.t("selinux.alerts_permission", {permission: alert.permission, class: alert.class}));
        return parts.join(" · ");
    }

    function headingText(alert: var, entry: var): string {
        if (entry.kind !== "safe")
            return I18n.t("selinux.alerts_advanced");
        if (alert.confidence === null)
            return I18n.t("selinux.alerts_suggested");
        return alert.confidence >= 80 ? I18n.t("selinux.alerts_suggested_high")
            : alert.confidence >= 50 ? I18n.t("selinux.alerts_suggested_medium")
            : I18n.t("selinux.alerts_suggested_low");
    }

    // The line of a confirmation that says who gains access; nothing when it adds no label rule.
    function accessText(rule: var): string {
        const key = rule ? Contexts.accessKey(rule.type) : "";
        return key === "" ? "" : "\n" + I18n.t(key);
    }

    // What a safe suggestion does, from its typed fields and never from the text of sealert.
    function actionText(fields: var): string {
        if (fields.operation === "boolean")
            return I18n.t("selinux.alerts_do_boolean_" + fields.value + (fields.persistent ? "_persistent" : ""),
                {name: fields.name});
        if (fields.operation === "restorecon")
            return I18n.t(fields.recursive ? "selinux.alerts_do_restorecon_recursive"
                : "selinux.alerts_do_restorecon", {path: fields.path});
        if (fields.operation === "fcontext")
            return I18n.t("selinux.alerts_do_fcontext", {pattern: fields.pattern, type: fields.type});
        return I18n.t("selinux.alerts_do_port", {protocol: fields.protocol, port: fields.port, type: fields.type});
    }

    function detailsText(entry: var): string {
        const lines = [I18n.t("selinux.alerts_original"), Theme.plainText(entry.original, 4096)];
        for (const key of entry.normalizations)
            lines.push(I18n.t(key));
        if (entry.reason)
            lines.push(I18n.t(entry.reason));
        return lines.join("\n");
    }

    // The last change this page shows: the fix itself, or the undo or retry asked for after it. Which
    // one is kept by the service, as this page is destroyed with the window; an undo or retry is shown
    // only while its service has started nothing else since. The return to enforcing belongs to the
    // summary.
    function currentOutcome(): var {
        const none = {applying: false, ok: false, partial: false, warn: false, key: "", revert: null,
            retry: null, relabel: null, terminal: null};
        if (!selinux)
            return none;
        if (selinux.followVia === "contexts")
            return contexts && contexts.runs === selinux.followRun ? contextsOutcome(none) : none;
        if (selinux.followVia === "boolean")
            return selinux.booleanRuns === selinux.followRun ? booleanOutcome(none) : none;
        if (!selinux.lastAction)
            return none;
        if (selinux.lastAction.fields.operation === "enforcing")
            return selinux.keptFix ? Object.assign(none, selinux.keptFix) : none;
        return Object.assign(none, {applying: selinux.actionApplying, ok: selinux.actionOk,
            partial: selinux.actionPartial, key: selinux.actionMessageKey, revert: selinux.actionRevert,
            retry: selinux.actionRetry, relabel: selinux.actionRelabelRetry});
    }

    // A failed undo or retry can be asked for again, whatever made it fail.
    function contextsOutcome(none: var): var {
        const change = contexts.keptChange ?? contexts;
        const working = change.applying || change.terminalRunning;
        const failed = !working && !change.applyOk && !change.applyPartial && !change.terminalDone
            && change.applyMessageKey !== "";
        return Object.assign(none, {applying: working, ok: change.applyOk, partial: change.applyPartial,
            warn: change.terminalDone, key: change.applyMessageKey, revert: change.revertRequest,
            retry: change.applyRetry ?? (failed ? change.lastRequest : null), relabel: change.applyRelabelRetry,
            terminal: change.canRetryInTerminal ? change.lastRequest : null});
    }

    function booleanOutcome(none: var): var {
        const working = selinux.applying || selinux.terminalRunning;
        const last = selinux.lastRequest;
        const again = last ? {action: "set-boolean", name: last.name, value: last.value, scope: last.scope} : null;
        const unchanged = selinux.applyMessageKey === "selinux.boolean_unchanged";
        const failed = !working && !selinux.applyOk && !unchanged && !selinux.booleanTerminalDone
            && selinux.applyMessageKey !== "";
        return Object.assign(none, {applying: working, ok: selinux.applyOk,
            warn: unchanged || selinux.booleanTerminalDone, key: selinux.applyMessageKey,
            retry: failed ? again : null, terminal: selinux.canRetryInTerminal ? again : null});
    }

    // The rules that a fix of a port is compared with, or null (not a port, or not loaded).
    function fixRules(alertId: int, index: int): var {
        const fix = selinux.fixRequest(alertId, index);
        return fix && contexts && fix.fields.operation === "port" ? contexts.rulesFor(Alerts.requestOf(fix.fields))
            : null;
    }

    function canFollow(request: var): bool {
        if (!request || !selinux || confirming || busy)
            return false;
        return request.action === "set-boolean" || (Boolean(contexts) && !contexts.needsPorts(request));
    }

    // The control of this page that has the keyboard focus (by its object name), or "".
    function focusedControlName(): string {
        for (let item = view.Window.activeFocusItem; item; item = item.parent) {
            if (item === view)
                return "";
            if (item.objectName !== "" && item.objectName.startsWith("selinux"))
                return item.objectName;
        }
        return "";
    }

    function findControl(item: var, name: string): var {
        if (item.objectName === name)
            return item;
        for (const child of item.children) {
            const found = findControl(child, name);
            if (found)
                return found;
        }
        return null;
    }

    function isAncestor(ancestor: var, item: var): bool {
        for (let current = item; current; current = current.parent) {
            if (current === ancestor)
                return true;
        }
        return false;
    }

    // Gives the keyboard back to where the confirmation was asked for, unless the user left.
    function focusBack(): void {
        if (focusOrigin === "" || !visible)
            return;
        const active = view.Window.activeFocusItem;
        if (active && !isAncestor(view, active) && !isAncestor(active, view))
            return;
        for (const name of [focusOrigin, "selinuxAlertsCancelRead", "selinuxAlertsRead"]) {
            const control = findControl(view, name);
            if (control && control.visible) {
                control.forceActiveFocus(Qt.TabFocusReason);
                return;
            }
        }
    }

    // What was confirmed is running: the keyboard goes to what shows it.
    function focusStarted(): void {
        if (!visible)
            return;
        const control = findControl(view, loading ? "selinuxAlertsCancelRead" : "selinuxAlertsResult");
        if (control && control.visible)
            control.forceActiveFocus(Qt.TabFocusReason);
        else
            focusBack();
    }

    // A control that had the keyboard went away, or came back without it (the read ended, the package
    // terminal closed): the page keeps it, unless the user left.
    function restoreLostFocus(): void {
        if (!visible || loading || confirming)
            return;
        const active = view.Window.activeFocusItem;
        if (active && !isAncestor(view, active) && !isAncestor(active, view))
            return;
        const install = findControl(view, "missingPackageOpenTerminal");
        if (install && install.focus && install.visible) {
            install.forceActiveFocus(Qt.TabFocusReason);
            return;
        }
        const cancel = findControl(view, "selinuxAlertsCancelRead");
        if ((cancel && cancel.focus) || (install && install.focus))
            findControl(view, "selinuxAlertsRead").forceActiveFocus(Qt.TabFocusReason);
    }

    function arm(pending: var): void {
        if (confirming)
            return;
        readBusy = false;
        focusOrigin = focusedControlName();
        pendingConfirmation = pending;
    }

    function armRead(): void {
        if (selinux && !loading)
            arm({kind: "read"});
    }

    function armFix(alertId: int, index: int): void {
        if (selinux && !busy && status === "ok")
            arm({kind: "fix", alertId: alertId, index: index});
    }

    // An undo, a retry or a retry in a terminal of what the fix left.
    function armFollow(request: var, terminal: bool): void {
        if (canFollow(request))
            arm({kind: "follow", via: request.action === "set-boolean" ? "boolean" : "contexts",
                request: request, terminal: terminal});
    }

    function syncPreview(): void {
        const pending = pendingConfirmation;
        if (pending === null) {
            if (previewOwner === "fix")
                selinux.clearActionPreview();
            else if (previewOwner === "boolean")
                selinux.clearPreview();
            else if (previewOwner === "contexts")
                contexts.clearPreview();
            previewOwner = "";
        } else if (pending.kind === "fix") {
            previewOwner = "fix";
            selinux.requestFixPreview(pending.alertId, pending.index, fixRules(pending.alertId, pending.index));
        } else if (pending.kind === "follow") {
            previewOwner = pending.via;
            if (pending.via === "boolean")
                selinux.requestPreview(pending.request.name, pending.request.value, pending.request.scope);
            else
                contexts.requestPreview(pending.request);
        }
    }

    function cancelConfirmation(): void {
        if (confirming)
            closeConfirmation(false);
    }

    // The page is laid out without the card before the scroll and the focus are put back.
    function closeConfirmation(started: bool): void {
        pendingConfirmation = null;
        readBusy = false;
        content.forceLayout();
        confirmationClosed(started);
        if (started)
            focusStarted();
        else
            focusBack();
    }

    // Runs exactly what is on screen: the services refuse a change that was not previewed.
    function confirmPending(): void {
        if (!canConfirmPending)
            return;
        const pending = pendingConfirmation;
        if (pending.kind === "read") {
            // The only call that reads the alerts. It refuses while a cancelled read is still ending.
            readBusy = !selinux.loadAlerts();
            if (!readBusy)
                closeConfirmation(true);
            return;
        }
        if (pending.kind === "fix") {
            if (selinux.applyFix(pending.alertId, pending.index))
                closeConfirmation(true);
            return;
        }
        const request = pending.request;
        let started = false;
        if (pending.via === "boolean")
            started = pending.terminal ? selinux.retryInTerminal(request.name, request.value, request.scope)
                : selinux.applyBoolean(request.name, request.value, request.scope);
        else
            started = pending.terminal ? contexts.retryInTerminal(request) : contexts.applyRequest(request);
        if (started) {
            selinux.followRun = pending.via === "boolean" ? selinux.booleanRuns : contexts.runs;
            selinux.followVia = pending.via;
            closeConfirmation(true);
        }
    }

    component Note: Text {
        width: parent ? parent.width : 0
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.labelFontSize
        Accessible.role: Accessible.StaticText
        Accessible.name: text
    }

    component Title: Note {
        color: Theme.text
        font.pixelSize: Theme.bodyFontSize
        font.bold: true
        Accessible.role: Accessible.Heading
    }

    // Selectable text of sealert, never rich text.
    component Quoted: Rectangle {
        id: box
        property string value: ""
        property string textName: ""
        width: parent ? parent.width : 0
        implicitHeight: edit.implicitHeight + Theme.spacing
        radius: Theme.controlRadius
        color: Theme.panelBackground
        border.width: Theme.borderWidth
        border.color: Theme.muted

        TextEdit {
            id: edit
            objectName: box.textName
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            anchors.margins: Theme.spacing / 2
            readOnly: true
            activeFocusOnTab: false
            textFormat: TextEdit.PlainText
            selectByMouse: true
            wrapMode: TextEdit.WrapAnywhere
            text: box.value
            color: Theme.text
            selectionColor: Theme.accent
            selectedTextColor: Theme.accentText
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
            Accessible.role: Accessible.StaticText
            Accessible.name: text
        }
    }

    component ActionButton: IconButton {
        // Their names end with the alert's title, which carries a whole path.
        accessibleNameLimit: 8192
        labelFontSize: Theme.labelFontSize
        color: highlighted ? Theme.accentGlass : Theme.surfaceGlass
    }

    Column {
        id: content
        anchors { left: parent.left; right: parent.right; top: parent.top; margins: Theme.spacing }
        spacing: Theme.spacing * 1.5

        // The buttons below wait while another service of the window holds an authorization prompt.
        AuthorizationNotice {
            id: pageNotice
            width: parent.width
            waiting: view.permissiveBusy || view.windowWorking
        }

        Title {
            objectName: "selinuxAlertsTitle"
            text: view.status === "ok" ? I18n.t("selinux.alerts_title_count", {count: view.selinux.alertsTotal})
                : I18n.t("selinux.alerts_title")
        }

        CommandConfirmationCard {
            id: confirmationCard
            objectName: "selinuxAlertsConfirmation"
            width: parent.width
            visible: view.confirming
            active: view.confirming
            summaryObjectName: "selinuxAlertsConfirmationText"
            buttonsObjectName: "selinuxAlertsConfirmationButtons"
            summary: {
                const pending = view.pendingConfirmation;
                if (!pending)
                    return "";
                if (pending.kind === "read")
                    return I18n.t("selinux.alerts_read_confirm");
                if (pending.kind === "follow")
                    return I18n.t("selinux.alerts_follow_confirm") + view.accessText(
                        pending.request.action === "set-context" ? pending.request : null);
                const alert = view.alerts[pending.alertId];
                if (!alert)
                    return "";
                const entry = alert.suggestions[pending.index];
                return I18n.t("selinux.alerts_fix_confirm", {source: alert.source})
                    + view.accessText(entry && entry.fields && entry.fields.operation === "fcontext"
                        ? entry.fields : null);
            }
            steps: view.steps
            loading: view.previewLoading
            unavailable: view.previewError !== ""
            canConfirm: view.canConfirmPending
            onCanceled: view.cancelConfirmation()
            onConfirmed: view.confirmPending()

            // The warning of a delicate boolean, of whichever preview is on screen.
            Note {
                readonly property string key: !view.selinux ? ""
                    : view.previewOwner === "fix" ? view.selinux.actionPreviewWarningKey
                    : view.previewOwner === "boolean" ? view.selinux.previewWarningKey : ""
                objectName: "selinuxAlertsWarning"
                visible: key !== ""
                text: key !== "" ? I18n.t(key) : ""
                color: Theme.statusWarn
            }
            Note {
                objectName: "selinuxAlertsPreviewError"
                visible: view.previewError !== ""
                text: view.previewError !== "" ? I18n.t(view.previewError) : ""
                color: Theme.statusWarn
            }
            Note {
                objectName: "selinuxAlertsReadBusy"
                visible: view.readBusy
                text: I18n.t("selinux.alerts_read_busy")
                color: Theme.statusWarn
            }
            Note {
                visible: Boolean(view.pendingConfirmation) && view.pendingConfirmation.kind !== "read"
                text: view.pendingConfirmation && view.pendingConfirmation.terminal
                    ? I18n.t("selinux.terminal_note") : I18n.t("selinux.polkit_note")
            }
        }

        SecurityCard {
            objectName: "selinuxAlertsResult"
            width: parent.width
            visible: view.outcome.applying || view.outcome.key !== ""
            border.color: view.outcome.applying ? Theme.muted : view.outcome.ok ? Theme.statusGood
                : view.outcome.partial || view.outcome.warn ? Theme.statusWarn : Theme.statusBad
            border.width: activeFocus ? Theme.borderWidth * 2 : Theme.borderWidth
            implicitHeight: resultColumn.implicitHeight + 2 * Theme.spacing
            // Takes the keyboard when a change is confirmed; Tab moves on to its buttons.
            Accessible.role: Accessible.Grouping
            Accessible.name: resultTitle.text
            Accessible.focusable: true

            Column {
                id: resultColumn
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: Theme.spacing }
                spacing: Theme.spacing

                Title {
                    id: resultTitle
                    objectName: "selinuxAlertsResultText"
                    text: view.outcome.applying ? I18n.t("selinux.alerts_applying")
                        : view.outcome.key !== "" ? I18n.t(view.outcome.key) : ""
                }
                Note {
                    objectName: "selinuxAlertsPartialNote"
                    visible: view.outcome.partial && !view.outcome.applying
                    text: I18n.t("selinux.ctx_partial_note")
                    color: Theme.statusWarn
                }
                Note {
                    objectName: "selinuxAlertsPortsNote"
                    visible: view.revertNeedsPorts || view.retryNeedsPorts
                    text: view.revertNeedsPorts ? I18n.t("selinux.ctx_revert_ports_note")
                        : I18n.t("selinux.ctx_retry_ports_note")
                }
                Flow {
                    width: parent.width
                    spacing: Theme.spacing

                    ActionButton {
                        objectName: "selinuxAlertsRetry"
                        visible: view.outcome.retry !== null && !view.outcome.applying
                        label: I18n.t("selinux.ctx_retry")
                        interactive: view.canFollow(view.outcome.retry)
                        onClicked: if (interactive) view.armFollow(view.outcome.retry, false)
                    }
                    ActionButton {
                        objectName: "selinuxAlertsTerminal"
                        visible: view.outcome.terminal !== null && !view.outcome.applying
                        label: I18n.t("selinux.retry_terminal")
                        interactive: view.canFollow(view.outcome.terminal)
                        onClicked: if (interactive) view.armFollow(view.outcome.terminal, true)
                    }
                    ActionButton {
                        objectName: "selinuxAlertsRelabelRetry"
                        visible: view.outcome.relabel !== null && !view.outcome.applying
                        label: I18n.t("selinux.ctx_retry_relabel")
                        interactive: view.canFollow(view.outcome.relabel)
                        onClicked: if (interactive) view.armFollow(view.outcome.relabel, false)
                    }
                    ActionButton {
                        objectName: "selinuxAlertsRevert"
                        visible: view.outcome.revert !== null && !view.outcome.applying
                        label: I18n.t("selinux.ctx_revert")
                        interactive: view.canFollow(view.outcome.revert)
                        onClicked: if (interactive) view.armFollow(view.outcome.revert, false)
                    }
                }
            }
        }

        Note {
            objectName: "selinuxAlertsIntro"
            visible: view.status === "" && !view.loading
            text: I18n.t("selinux.alerts_intro")
        }

        MissingPackageCard {
            objectName: "selinuxAlertsMissing"
            width: parent.width
            visible: view.status === "missing" && !view.loading
            title: I18n.t("selinux.alerts_missing_title")
            description: I18n.t("selinux.alerts_missing")
            command: view.status === "missing" ? view.selinux.alertsInstallHint : ""
            canOpenTerminal: Boolean(view.installTerminal) && !view.installTerminal.running
            // The terminal asks for the administrator password: it waits for every other prompt of the window.
            terminalBlocked: view.busy
            pageNoticeShown: pageNotice.visible
            onOpenTerminalRequested: if (!view.busy) view.installTerminal.open(view.selinux.alertsInstallHint)
        }

        Note {
            objectName: "selinuxAlertsTerminalFailed"
            visible: view.status === "missing" && Boolean(view.installTerminal && view.installTerminal.failed)
            text: I18n.t("selinux.alerts_terminal_failed")
            color: Theme.statusWarn
        }

        Note {
            objectName: "selinuxAlertsTerminalInterrupted"
            visible: view.status === "missing" && Boolean(view.installTerminal && view.installTerminal.interrupted)
            text: I18n.t("selinux.alerts_terminal_interrupted")
            color: Theme.statusWarn
        }

        Note {
            objectName: "selinuxAlertsMessage"
            visible: view.loading || view.status === "error"
            text: view.loading ? I18n.t("selinux.alerts_reading")
                : view.status === "error" ? I18n.t(view.selinux.alertsMessageKey) : ""
            color: view.loading ? Theme.muted : Theme.statusWarn
        }

        Flow {
            width: parent.width
            spacing: Theme.spacing

            ActionButton {
                objectName: "selinuxAlertsRead"
                visible: !view.loading
                label: view.status === "" ? I18n.t("selinux.alerts_read") : I18n.t("selinux.alerts_read_again")
                interactive: view.selinux !== null && !view.confirming
                onClicked: if (interactive) view.armRead()
            }
            ActionButton {
                objectName: "selinuxAlertsCancelRead"
                visible: view.loading
                label: I18n.t("selinux.alerts_cancel_read")
                onClicked: view.selinux.stopAlerts()
            }
        }

        Flow {
            width: parent.width
            visible: view.status === "ok"
            spacing: Theme.menuRowSpacing
            Accessible.role: Accessible.Grouping
            Accessible.name: I18n.t("selinux.alerts_filters")

            ActionButton {
                objectName: "selinuxAlertsFilterAll"
                label: I18n.t("selinux.alerts_filter_all", {count: view.alerts.length})
                highlighted: view.filter === "all"
                checkable: true
                checked: highlighted
                groupChoice: true
                onClicked: view.filter = "all"
            }
            ActionButton {
                objectName: "selinuxAlertsFilterFixable"
                label: I18n.t("selinux.alerts_filter_fixable", {count: view.fixableAlerts.length})
                highlighted: view.filter === "fixable"
                checkable: true
                checked: highlighted
                groupChoice: true
                onClicked: view.filter = "fixable"
            }
        }

        ThemedField {
            objectName: "selinuxAlertsSearch"
            width: parent.width
            visible: view.status === "ok"
            text: view.query
            placeholder: I18n.t("selinux.alerts_search")
            maximumLength: 128
            onEdited: value => view.query = value
        }

        Note {
            objectName: "selinuxAlertsMore"
            readonly property string key: view.status !== "ok" ? "" : view.selinux.alertsMessageKey !== ""
                ? view.selinux.alertsMessageKey : view.selinux.alertsTruncated ? "selinux.alert.more_alerts" : ""
            visible: key !== ""
            text: key !== "" ? I18n.t(key) : ""
        }

        Note {
            objectName: "selinuxAlertsEmpty"
            visible: view.status === "ok" && view.shownAlerts.length === 0
            text: view.alerts.length === 0 ? I18n.t("selinux.alerts_none")
                : view.query.trim() !== "" ? I18n.t("selinux.alerts_no_match", {query: view.query.trim()})
                : I18n.t("selinux.alerts_empty")
        }
        ActionButton {
            objectName: "selinuxAlertsClearFilter"
            visible: view.status === "ok" && view.alerts.length > 0 && view.shownAlerts.length === 0
            label: I18n.t("selinux.alerts_clear_filter")
            onClicked: {
                view.query = "";
                view.filter = "all";
                view.findControl(view, "selinuxAlertsFilterAll").forceActiveFocus(Qt.TabFocusReason);
            }
        }

        RefocusRepeater {
            model: view.shownAlerts

            SecurityCard {
                id: alertCard
                required property var modelData
                readonly property var suggestions: view.visibleSuggestions(modelData)

                objectName: "selinuxAlert_" + modelData.id
                width: content.width
                implicitHeight: alertColumn.implicitHeight + 2 * Theme.spacing

                Column {
                    id: alertColumn
                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: Theme.spacing }
                    spacing: Theme.spacing

                    Title {
                        objectName: "selinuxAlertTitle"
                        text: view.titleText(alertCard.modelData)
                    }
                    Note {
                        objectName: "selinuxAlertMeta"
                        visible: text !== ""
                        text: view.metaText(alertCard.modelData)
                    }
                    Note {
                        objectName: "selinuxAlertAdvice"
                        visible: text !== ""
                        text: alertCard.modelData.advice
                    }
                    Note {
                        visible: alertCard.suggestions.length === 0
                        text: I18n.t("selinux.alerts_no_suggestion")
                    }

                    Repeater {
                        model: alertCard.suggestions

                        Column {
                            id: suggestion
                            required property var modelData
                            readonly property var entry: modelData.entry
                            readonly property bool safe: entry.kind === "safe"
                            readonly property string key: alertCard.modelData.id + "_" + modelData.index
                            readonly property string original: Theme.plainText(entry.original, 4096)
                            // Copying a cleaned or cut text would give a command that is not the one sealert wrote.
                            readonly property bool copyable: entry.copyable && original === entry.original
                            readonly property bool detailsOpen: view.openDetails[key] === true
                            // Every suggestion has buttons with the same words; their name says which one.
                            readonly property string about: view.headingText(alertCard.modelData, entry) + ". "
                                + view.titleText(alertCard.modelData)

                            objectName: "selinuxSuggestion_" + key
                            width: alertColumn.width
                            spacing: Theme.spacing / 2

                            Title {
                                objectName: "selinuxSuggestionHeading"
                                text: view.headingText(alertCard.modelData, suggestion.entry)
                            }
                            Note {
                                objectName: "selinuxSuggestionText"
                                text: suggestion.safe ? view.actionText(suggestion.entry.fields)
                                    : I18n.t("selinux.alerts_advanced_note")
                                color: Theme.text
                            }
                            Quoted {
                                visible: suggestion.original !== ""
                                value: suggestion.original
                                textName: "selinuxSuggestionOriginal"
                            }
                            Note {
                                objectName: "selinuxSuggestionReason"
                                visible: !suggestion.safe && Boolean(suggestion.entry.reason)
                                text: visible ? I18n.t(suggestion.entry.reason) : ""
                            }
                            Note {
                                objectName: "selinuxSuggestionNotCopyable"
                                visible: !suggestion.safe && suggestion.original !== "" && !suggestion.copyable
                                text: I18n.t("selinux.alerts_copy_altered")
                            }
                            Quoted {
                                objectName: "selinuxSuggestionDetailsBox"
                                visible: suggestion.detailsOpen
                                value: view.detailsText(suggestion.entry)
                                textName: "selinuxSuggestionDetailsText"
                            }
                            Flow {
                                width: parent.width
                                spacing: Theme.spacing

                                ActionButton {
                                    objectName: "selinuxSuggestionDetails_" + suggestion.key
                                    label: I18n.t(suggestion.detailsOpen ? "security.details_hide"
                                        : "security.details_show")
                                    description: label + ". " + suggestion.about
                                    onClicked: view.toggleDetails(suggestion.key)
                                }
                                // Not hidden but never created: an advanced suggestion has no way to run.
                                Repeater {
                                    model: suggestion.safe ? 1 : 0

                                    ActionButton {
                                        objectName: "selinuxSuggestionApply_" + suggestion.key
                                        label: I18n.t("selinux.alerts_review")
                                        description: label + ". " + suggestion.about
                                        highlighted: true
                                        interactive: !view.busy && !view.confirming
                                        onClicked: if (interactive)
                                            view.armFix(alertCard.modelData.id, suggestion.modelData.index)
                                    }
                                }
                                ActionButton {
                                    objectName: "selinuxSuggestionCopy_" + suggestion.key
                                    visible: !suggestion.safe && suggestion.original !== "" && suggestion.copyable
                                    label: I18n.t("selinux.alerts_copy")
                                    description: label + ". " + suggestion.about
                                    // Without sealert's prompt mark: pasted with "# " it would do nothing.
                                    onClicked: Clipboard.copy(suggestion.original.replace(/^[#$] /, ""))
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
