pragma ComponentBehavior: Bound
import QtQuick
import qs.ui
import "SelinuxContexts.js" as Contexts

// SELinux file contexts and ports, in two tabs (Files, Ports). A form never changes anything by
// itself: submitting it opens a confirmation that shows the exact commands (the helper's preview) and
// that the system will ask for authorization; only confirming runs them, through the service. The
// way back and the retry of a step that did not finish ask for the preview again, like any other
// change. Nothing is read until a form is submitted (the owner opens the page, nothing else).
// Colours are Theme tokens.
Item {
    id: view

    // SelinuxContextsService.
    property var contexts: null

    // "files" or "ports".
    property string tab: "files"

    // The forms.
    property string filePath: ""
    property bool fileSubfolders: true
    property string fileType: Contexts.fileTypes[0]
    property bool fileRelabel: false
    property string fileRelabelPath: ""
    property string removePattern: ""
    property string relabelPath: ""
    property string relabelScope: "recursive"
    property string portProtocol: "tcp"
    property string portSpec: ""
    property string portType: Contexts.portTypes[0]
    property string portQuery: ""
    property int pageSize: 50
    property int shownLimit: pageSize
    // The read-only lists and the label check: what is typed to search them and how many are shown.
    property string labelPath: ""
    property string fileRuleQuery: ""
    property int fileRulesLimit: pageSize
    property string policyQuery: ""
    property int policyLimit: pageSize

    // The request that waits for a decision, or null. `retry` and `revert` ones come from the result.
    property var pendingConfirmation: null
    // The control that had the keyboard when the request was made (it takes it back when decided).
    property string focusOrigin: ""
    readonly property bool confirming: pendingConfirmation !== null
    // The outcome of the last action is on show until a form is submitted.
    property bool resultVisible: false
    // The decision ended and the page has been laid out without the card: the owner may now put its
    // scroll position back.
    signal confirmationClosed()
    // The owner is asked to open the firewall page with this port and protocol already typed in. Nothing
    // is opened, changed or confirmed here: the user decides there, with the exact commands shown.
    signal firewallRequested(string port, string protocol)
    // The confirmation that is open runs the change in a terminal (the system's text agent asks for
    // the password there) instead of in this window.
    property bool confirmViaTerminal: false

    readonly property bool busy: Boolean(contexts && (contexts.applying || contexts.terminalRunning
        || contexts.terminalStarting))
    // The read of the permissive domains of SELinux waits for its authorization (or its stopped process has
    // not ended): no change, and no read that asks for authorization, starts a second prompt of Polkit
    // meanwhile. The window sets it.
    property bool permissiveBusy: false
    // Another service of the window (SELinux, the firewall, the install terminal) holds an authorization
    // prompt: no change, and no read that asks for authorization, starts a second one. The window sets it.
    property bool windowWorking: false
    readonly property bool quiet: Boolean(contexts) && !busy && !confirming
    readonly property bool idle: quiet && !permissiveBusy && !windowWorking
    readonly property bool portsLoaded: Boolean(contexts && contexts.portsLoaded)
    readonly property var portRules: portsLoaded ? contexts.localPorts : []
    readonly property var portsFiltered: Contexts.filterRules(portRules, portQuery)
    readonly property var portsShown: portsFiltered.slice(0, shownLimit)
    readonly property bool loadingPorts: busy && Boolean(contexts.lastRequest)
        && contexts.lastRequest.action === "list-local-ports"
    // The ports of the whole policy (read only, with the same confirmation as the local ones).
    readonly property bool policyLoaded: Boolean(contexts && contexts.policyPortsLoaded)
    readonly property var policyRules: policyLoaded ? contexts.policyPorts : []
    readonly property var policyFiltered: Contexts.filterRules(policyRules, policyQuery)
    readonly property var policyShown: policyFiltered.slice(0, policyLimit)
    readonly property bool loadingPolicy: busy && Boolean(contexts.lastRequest)
        && contexts.lastRequest.action === "list-policy-ports"
    // The reads that run as the user: the list of the file rules and the check of a label. One at a
    // time, and never while a change is being decided or run.
    readonly property bool readIdle: quiet && !contexts.reading
    readonly property bool fileRulesLoaded: Boolean(contexts && contexts.fileRulesLoaded)
    readonly property var fileRuleList: fileRulesLoaded ? contexts.fileRules : []
    readonly property var fileRulesFiltered: Contexts.filterFileRules(fileRuleList, fileRuleQuery)
    readonly property var fileRulesShown: fileRulesFiltered.slice(0, fileRulesLimit)
    readonly property bool loadingFileRules: Boolean(contexts && contexts.readRequest)
        && contexts.readRequest.action === "list-file-rules"
    readonly property bool checkingLabel: Boolean(contexts && contexts.readRequest)
        && contexts.readRequest.action === "check-label"
    readonly property var labelRequest: ({action: "check-label", path: labelPath.trim()})
    readonly property bool labelValid: Contexts.validReadRequest(labelRequest)
    readonly property bool labelInvalid: labelPath.trim() !== "" && !labelValid
    // The result counts only for the path that is still typed: after an edit it is not shown.
    readonly property var labelResult: contexts && contexts.labelResult && contexts.labelResult.path === labelPath.trim()
        ? contexts.labelResult : null
    // What the label check says, in words: the failure (only for the path it was about), the wait or
    // the result.
    readonly property string labelText: !contexts ? ""
        : contexts.labelMessageKey !== "" ? (contexts.labelMessagePath === labelPath.trim()
            ? I18n.t(contexts.labelMessageKey) : "")
        : checkingLabel ? I18n.t("selinux.ctx_label_checking")
        : labelResult ? I18n.t("selinux.ctx_label_" + labelResult.status) : ""

    // The requests of the forms, as the helper takes them.
    // A path typed with the subfolders suffix already (/srv/web(/.*)?) is used as it is: the suffix is
    // not added a second time, whatever the option says, and the note under the field says so.
    readonly property bool fileTypedSuffix: Contexts.splitPattern(filePath.trim()).suffix
    // The suffix fixes the option (checked, locked, with its note) only while the path is valid: an invalid
    // path shows the field error, and the option goes back to what the user chose, free and without note.
    readonly property bool fileSuffixFixed: fileTypedSuffix && !filePathInvalid
    readonly property var fileRequest: ({
        action: "set-context",
        pattern: Contexts.rulePattern(filePath.trim(), fileSubfolders),
        type: fileType,
        // Without its own path, the one of the rule: its base, since a path to relabel has no suffix.
        relabelPath: fileRelabel ? (fileRelabelPath.trim() || Contexts.patternBase(filePath.trim())) : null
    })
    readonly property var removeRequest: ({action: "remove-context", pattern: removePattern.trim()})
    readonly property var relabelRequest: ({action: "relabel", path: relabelPath.trim(), scope: relabelScope})
    readonly property var portRequest: ({action: "set-port", protocol: portProtocol, port: portSpec.trim(),
        type: portType})
    readonly property var loadRequest: ({action: "list-local-ports"})
    readonly property var policyRequest: ({action: "list-policy-ports"})

    readonly property bool fileValid: Contexts.validRequest(fileRequest)
    readonly property bool removeValid: Contexts.validRequest(removeRequest)
    readonly property bool relabelValid: Contexts.validRequest(relabelRequest)
    readonly property bool portValid: Contexts.validRequest(portRequest)
    // A path that was typed and is not one the helper accepts.
    readonly property bool filePathInvalid: filePath.trim() !== "" && !Contexts.validPattern(filePath.trim())
    // A valid path over a whole home or something hidden in one: said under the path, or nothing explains it.
    readonly property bool fileHomeRefused: Contexts.validPattern(filePath.trim())
        && Contexts.exposesHome(fileRequest.pattern)
    readonly property bool fileRelabelInvalid: fileRelabel && fileRelabelPath.trim() !== ""
        && !Contexts.pathInside(fileRelabelPath.trim(), filePath.trim())
    // The real reason: the path itself, the rule's path still missing or wrong, or one outside it.
    readonly property string fileRelabelReason: !Contexts.validPath(fileRelabelPath.trim())
        ? "selinux.ctx_invalid_path" : !Contexts.validPattern(filePath.trim())
        ? "selinux.ctx_invalid_rule_first" : "selinux.ctx_invalid_inside"
    readonly property bool removeInvalid: removePattern.trim() !== "" && !removeValid
    readonly property bool relabelInvalid: relabelPath.trim() !== "" && !relabelValid
    readonly property bool portInvalid: portSpec.trim() !== "" && !Contexts.validPort(portSpec.trim())

    // Reads pendingConfirmation itself, not `confirming`: when a confirmation ends, `confirming` may
    // still be the old value while this binding is evaluated, and the null would be dereferenced.
    readonly property bool canConfirmPending: pendingConfirmation !== null && !busy && !permissiveBusy
        && !windowWorking && Boolean(contexts)
        && contexts.previewMatches(pendingConfirmation)
    readonly property string confirmationText: pendingConfirmation ? summaryFor(pendingConfirmation) : ""
    readonly property var revertRequest: contexts ? contexts.revertRequest : null
    readonly property bool revertNeedsPorts: Boolean(contexts) && contexts.needsPorts(revertRequest)
    // A change of ports asks for its rules again (the preflight compares it with them): after an answer
    // that was lost they were dropped, so the retry waits until they are loaded.
    readonly property bool retryNeedsPorts: Boolean(contexts) && contexts.needsPorts(contexts.applyRetry)
    readonly property bool showResult: resultVisible && !confirming && Boolean(contexts) && !contexts.applying
        && contexts.applyMessageKey !== ""

    implicitWidth: 720
    implicitHeight: content.implicitHeight + 2 * Theme.spacing

    onPortQueryChanged: shownLimit = pageSize
    onFileRuleQueryChanged: fileRulesLimit = pageSize
    onPolicyQueryChanged: policyLimit = pageSize

    Keys.forwardTo: confirming ? [confirmationCard.focusedButton] : []
    Keys.onEscapePressed: event => {
        event.accepted = confirming;
        if (event.accepted && !event.isAutoRepeat)
            cancelConfirmation();
    }

    Connections {
        target: view.contexts
        function onApplyingChanged(): void {
            if (view.contexts.applying)
                view.resultVisible = true;
        }
    }

    // What the confirmation says in words (the exact commands are shown below it).
    function summaryFor(request: var): string {
        const parts = Contexts.describe(request);
        const safe = {};
        for (const name of Object.keys(parts))
            safe[name] = Theme.plainText(String(parts[name]), 256);
        switch (request.action) {
        case "set-context":
            return I18n.t(request.relabelPath ? "selinux.ctx_confirm_set_context_relabel"
                : "selinux.ctx_confirm_set_context", safe)
                + "\n" + I18n.t(Contexts.accessKey(request.type));
        case "remove-context":
            return I18n.t("selinux.ctx_confirm_remove_context", safe);
        case "relabel":
            return I18n.t(request.scope === "single" ? "selinux.ctx_confirm_relabel_single"
                : "selinux.ctx_confirm_relabel", safe);
        case "set-port":
            return I18n.t("selinux.ctx_confirm_set_port", safe);
        case "remove-port":
            return I18n.t("selinux.ctx_confirm_remove_port", safe);
        case "list-local-ports":
            return I18n.t("selinux.ctx_confirm_load");
        case "list-policy-ports":
            return I18n.t("selinux.ctx_confirm_load_policy");
        }
        return "";
    }

    function focusedControlName(): string {
        for (let item = view.Window.activeFocusItem; item; item = item.parent) {
            if (item === view)
                return "";
            if (item.objectName !== "" && item.objectName.startsWith("selinuxCtx"))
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

    // Gives the keyboard back to the control that asked for the request. Nothing moves if the user
    // left for something else (another page, another control outside this one).
    function focusBack(): void {
        if (focusOrigin === "" || !visible)
            return;
        const active = view.Window.activeFocusItem;
        if (active && !isAncestor(view, active) && !isAncestor(active, view))
            return;
        const control = findControl(view, focusOrigin);
        if (control && control.visible)
            control.forceActiveFocus(Qt.TabFocusReason);
    }

    // Opens the confirmation of `request`; the preview of its exact commands is asked for at once.
    // `again` keeps the last result on show (a retry or a way back: cancelling brings it back).
    function arm(request: var, again: bool, viaTerminal: bool): void {
        if (!idle || !Contexts.validRequest(request))
            return;
        if (!again)
            resultVisible = false;
        focusOrigin = focusedControlName();
        confirmViaTerminal = viaTerminal === true;
        pendingConfirmation = request;
    }

    function review(request: var): void {
        arm(request, false, false);
    }

    function loadPorts(): void {
        arm(loadRequest, false, false);
    }

    function loadPolicyPorts(): void {
        arm(policyRequest, false, false);
    }

    // The two reads that need no authorization: only a click or Enter on the control asks for them.
    function loadFileRules(): void {
        if (readIdle)
            contexts.requestFileRules();
    }

    function checkLabel(): void {
        if (readIdle && labelValid)
            contexts.requestLabel(labelRequest.path);
    }

    function removePort(rule: var): void {
        arm({action: "remove-port", protocol: rule.protocol, port: rule.port}, false, false);
    }

    // A step that did not finish, or the way back of what worked: both go through the same preview.
    function armAgain(request: var): void {
        arm(request, true, false);
    }

    // The change that failed, in a terminal: it asks for a fresh preview and runs only when confirmed.
    function armRetryTerminal(): void {
        if (contexts && contexts.canRetryInTerminal)
            arm(contexts.lastRequest, true, true);
    }

    // The firewall page with this port typed in; no firewall action is called from here.
    function openInFirewall(rule: var): void {
        if (idle && Contexts.singlePort(rule.port) && Contexts.validProtocol(rule.protocol))
            firewallRequested(rule.port, rule.protocol);
    }

    function cancelConfirmation(): void {
        if (confirming)
            closeConfirmation();
    }

    // Ends the decision. The positioners lay out on the next polish: without placing the page now, the
    // card would still take its room when the owner puts the scroll back.
    function closeConfirmation(): void {
        const wasConfirming = confirming;
        pendingConfirmation = null;
        confirmViaTerminal = false;
        if (wasConfirming) {
            content.forceLayout();
            confirmationClosed();
        }
        focusBack();
    }

    // The exact commands are requested only when a confirmation opens.
    onPendingConfirmationChanged: {
        if (!contexts)
            return;
        if (pendingConfirmation === null)
            contexts.clearPreview();
        else
            contexts.requestPreview(pendingConfirmation);
    }

    // Runs exactly what was previewed: the service refuses a request that is not the one on screen.
    function confirmPending(): void {
        if (!canConfirmPending)
            return;
        if (confirmViaTerminal) {
            if (contexts.retryInTerminal(pendingConfirmation)) {
                resultVisible = true;
                closeConfirmation();
            }
        } else if (contexts.applyRequest(pendingConfirmation)) {
            closeConfirmation();
        }
    }

    function typeLabel(type: string): string {
        return Theme.plainText(type, 64);
    }

    component SectionNote: Text {
        width: parent.width
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.labelFontSize
    }

    component CardTitle: Text {
        width: parent.width
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        color: Theme.text
        font.family: Theme.fontFamily
        font.pixelSize: Theme.bodyFontSize + 1
        font.bold: true
        Accessible.role: Accessible.Heading
        Accessible.name: text
    }

    // Why a field is not accepted, in words: the red border alone says nothing to a screen reader
    // or to someone who does not see the colour.
    component FieldError: Text {
        required property Item field
        width: parent.width
        visible: field.visible && field.invalid
        text: field.description
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        color: Theme.statusWarn
        font.family: Theme.fontFamily
        font.pixelSize: Theme.labelFontSize
        Accessible.role: Accessible.StaticText
        Accessible.name: text
    }

    component Choices: Flow {
        id: choices

        // The entries are {value, label}; the one equal to `current` is marked.
        property var entries: []
        property string current: ""
        property string prefix: ""
        // A locked group keeps showing its choice but cannot be changed now.
        property bool locked: false
        signal chosen(string value)

        width: parent.width
        spacing: Theme.menuRowSpacing
        Accessible.role: Accessible.Grouping

        Repeater {
            model: choices.entries
            IconButton {
                required property var modelData
                objectName: choices.prefix + modelData.value
                label: modelData.label
                labelFontSize: Theme.labelFontSize
                highlighted: choices.current === modelData.value
                checkable: true
                checked: highlighted
                groupChoice: true
                interactive: view.idle && !choices.locked
                color: highlighted ? Theme.accentGlass : Theme.surfaceGlass
                onClicked: if (interactive) choices.chosen(modelData.value)
            }
        }
    }

    Column {
        id: content
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: Theme.spacing
        spacing: Theme.spacing * 1.5

        // The fields below wait while another service of the window holds an authorization prompt.
        AuthorizationNotice {
            width: parent.width
            waiting: view.permissiveBusy || view.windowWorking
        }

        Text {
            id: titleText
            objectName: "selinuxCtxTitle"
            width: parent.width
            text: I18n.t("selinux.contexts_title")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize + 5
            font.bold: true
            Accessible.role: Accessible.Heading
            Accessible.name: text
        }

        Flow {
            objectName: "selinuxCtxTabs"
            width: parent.width
            spacing: Theme.menuRowSpacing
            Accessible.role: Accessible.PageTabList
            Accessible.name: I18n.t("selinux.ctx_tabs")

            Repeater {
                model: ["files", "ports"]
                IconButton {
                    required property string modelData
                    objectName: "selinuxCtxTab_" + modelData
                    label: I18n.t("selinux.ctx_tab_" + modelData)
                    highlighted: view.tab === modelData
                    checkable: true
                    checked: highlighted
                    groupChoice: true
                    Accessible.role: Accessible.PageTab
                    // A decision or a running action keeps the page where it is.
                    interactive: view.idle
                    onClicked: if (interactive) view.tab = modelData
                }
            }
        }

        // Which request is being decided, with the exact commands.
        CommandConfirmationCard {
            id: confirmationCard
            objectName: "selinuxCtxConfirmation"
            summaryObjectName: "selinuxCtxConfirmationText"
            buttonsObjectName: "selinuxCtxConfirmationButtons"
            width: parent.width
            visible: view.confirming
            summary: view.confirmationText
            steps: view.contexts && view.contexts.previewSteps ? view.contexts.previewSteps : []
            loading: Boolean(view.contexts && view.contexts.previewLoading)
            unavailable: Boolean(view.contexts && view.contexts.previewFailed)
            active: view.confirming
            canConfirm: view.canConfirmPending
            onCanceled: view.cancelConfirmation()
            onConfirmed: view.confirmPending()

            SectionNote {
                objectName: "selinuxCtxPolkitNote"
                text: I18n.t("selinux.ctx_polkit_note")
            }

            // Told before the removal: the check of the new port may refuse the way back. It cannot be
            // worked out here, since a local rule can hide the one of the policy for the same port.
            SectionNote {
                objectName: "selinuxCtxRemovePortNote"
                visible: view.pendingConfirmation !== null && view.pendingConfirmation.action === "remove-port"
                text: I18n.t("selinux.ctx_remove_port_note")
            }

            // The change runs in a terminal: the password is typed there, not in this window.
            SectionNote {
                objectName: "selinuxCtxTerminalNote"
                visible: view.confirmViaTerminal
                text: I18n.t("selinux.terminal_note")
            }

            // Why there is no command to confirm (a path that does not exist, a rule that is already
            // there, a link in the way).
            Text {
                objectName: "selinuxCtxPreviewMessage"
                width: parent.width
                visible: Boolean(view.contexts && view.contexts.previewFailed && view.contexts.previewMessageKey !== "")
                text: view.contexts ? I18n.t(view.contexts.previewMessageKey || "selinux.read_failed") : ""
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.statusWarn
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
            }
        }

        // While the commands run the page keeps still; the authorization prompt comes from the system.
        Text {
            objectName: "selinuxCtxWorking"
            width: parent.width
            visible: view.busy
            text: I18n.t("selinux.ctx_working")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            color: Theme.statusWarn
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            Accessible.role: Accessible.StaticText
            Accessible.name: text
        }

        // The outcome of the last action, with the ways forward that make sense for it.
        SecurityCard {
            id: resultCard
            objectName: "selinuxCtxResult"
            width: parent.width
            visible: view.showResult
            implicitHeight: resultColumn.implicitHeight + 2 * Theme.spacing
            border.color: view.contexts && view.contexts.applyOk ? Theme.statusGood
                : view.contexts && (view.contexts.applyPartial || view.contexts.terminalDone)
                    ? Theme.statusWarn : Theme.statusBad

            Column {
                id: resultColumn
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: Theme.spacing }
                spacing: Theme.spacing

                Text {
                    objectName: "selinuxCtxResultText"
                    width: parent.width
                    text: view.contexts && view.contexts.applyMessageKey ? I18n.t(view.contexts.applyMessageKey) : ""
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    color: Theme.text
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }

                // Part of the change is in place: say it and offer the exact next step.
                Text {
                    objectName: "selinuxCtxPartialNote"
                    width: parent.width
                    visible: Boolean(view.contexts && view.contexts.applyPartial)
                    text: I18n.t("selinux.ctx_partial_note")
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    color: Theme.statusWarn
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }

                SectionNote {
                    objectName: "selinuxCtxRevertPortsNote"
                    visible: view.revertNeedsPorts
                    text: I18n.t("selinux.ctx_revert_ports_note")
                }

                SectionNote {
                    objectName: "selinuxCtxRetryPortsNote"
                    visible: view.retryNeedsPorts
                    text: I18n.t("selinux.ctx_retry_ports_note")
                }

                Flow {
                    width: parent.width
                    spacing: Theme.menuRowSpacing

                    IconButton {
                        objectName: "selinuxCtxRetry"
                        visible: Boolean(view.contexts && view.contexts.applyPartial && view.contexts.applyRetry)
                        label: I18n.t("selinux.ctx_retry")
                        interactive: view.idle && !view.retryNeedsPorts
                        onClicked: if (interactive) view.armAgain(view.contexts.applyRetry)
                    }

                    // The change failed (authorization denied, no agent): the same change, in a terminal.
                    IconButton {
                        objectName: "selinuxCtxRetryTerminal"
                        visible: Boolean(view.contexts && view.contexts.canRetryInTerminal)
                        label: I18n.t("selinux.retry_terminal")
                        interactive: view.idle
                        onClicked: if (interactive) view.armRetryTerminal()
                    }

                    // The rule applied but the relabel after it never ran.
                    IconButton {
                        objectName: "selinuxCtxRetryRelabel"
                        visible: Boolean(view.contexts && view.contexts.applyPartial && view.contexts.applyRelabelRetry)
                        label: I18n.t("selinux.ctx_retry_relabel")
                        interactive: view.idle
                        onClicked: if (interactive) view.armAgain(view.contexts.applyRelabelRetry)
                    }

                    IconButton {
                        objectName: "selinuxCtxRevert"
                        visible: view.revertRequest !== null
                        label: I18n.t("selinux.ctx_revert")
                        interactive: view.idle && !view.revertNeedsPorts
                        onClicked: if (interactive) view.armAgain(view.revertRequest)
                    }
                }
            }
        }

        // ---- Files --------------------------------------------------------------------------

        SecurityCard {
            objectName: "selinuxCtxFileAddCard"
            width: parent.width
            visible: view.tab === "files"
            implicitHeight: fileAddColumn.implicitHeight + 2 * Theme.spacing

            Column {
                id: fileAddColumn
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: Theme.spacing }
                spacing: Theme.menuRowSpacing

                CardTitle {
                    text: I18n.t("selinux.ctx_file_add_title")
                }

                SectionNote {
                    text: I18n.t("selinux.ctx_files_note")
                }

                ThemedField {
                    id: filePathField
                    objectName: "selinuxCtxFilePath"
                    width: parent.width
                    text: view.filePath
                    placeholder: I18n.t("selinux.ctx_file_path")
                    maximumLength: 4096
                    invalid: view.filePathInvalid || view.fileHomeRefused
                    description: invalid ? I18n.t(view.filePathInvalid ? "selinux.ctx_invalid_path"
                        : "selinux.home_type_refused") : ""
                    enabled: view.idle
                    onEdited: value => view.filePath = value
                    onAccepted: if (view.fileValid && view.idle) view.review(view.fileRequest)
                }
                FieldError { field: filePathField }

                Choices {
                    objectName: "selinuxCtxFileSubfolders"
                    Accessible.name: I18n.t("selinux.ctx_file_subfolders")
                    entries: [{value: "yes", label: I18n.t("selinux.ctx_file_subfolders")}]
                    current: view.fileSubfolders || view.fileSuffixFixed ? "yes" : ""
                    prefix: "selinuxCtxFileSubfolders_"
                    locked: view.fileSuffixFixed
                    onChosen: view.fileSubfolders = !view.fileSubfolders
                }

                SectionNote {
                    objectName: "selinuxCtxFileSuffixNote"
                    visible: view.fileSuffixFixed
                    text: I18n.t("selinux.ctx_file_suffix_typed")
                }

                SectionNote {
                    text: I18n.t("selinux.ctx_type_label")
                }

                Choices {
                    objectName: "selinuxCtxFileTypes"
                    Accessible.name: I18n.t("selinux.ctx_type_label")
                    entries: Contexts.fileTypes.map(type => ({value: type, label: view.typeLabel(type)}))
                    current: view.fileType
                    prefix: "selinuxCtxFileType_"
                    onChosen: value => view.fileType = value
                }

                Choices {
                    objectName: "selinuxCtxFileRelabel"
                    Accessible.name: I18n.t("selinux.ctx_file_relabel")
                    entries: [{value: "yes", label: I18n.t("selinux.ctx_file_relabel")}]
                    current: view.fileRelabel ? "yes" : ""
                    prefix: "selinuxCtxFileRelabel_"
                    onChosen: view.fileRelabel = !view.fileRelabel
                }

                ThemedField {
                    id: fileRelabelField
                    objectName: "selinuxCtxFileRelabelPath"
                    width: parent.width
                    visible: view.fileRelabel
                    text: view.fileRelabelPath
                    placeholder: I18n.t("selinux.ctx_file_relabel_path")
                    maximumLength: 4096
                    invalid: view.fileRelabelInvalid
                    description: invalid ? I18n.t(view.fileRelabelReason) : ""
                    enabled: view.idle
                    onEdited: value => view.fileRelabelPath = value
                }
                FieldError { field: fileRelabelField }

                SectionNote {
                    visible: view.fileRelabel
                    text: I18n.t("selinux.ctx_time_note")
                }

                IconButton {
                    objectName: "selinuxCtxFileReview"
                    label: I18n.t("selinux.ctx_review")
                    interactive: view.idle && view.fileValid
                    onClicked: if (interactive) view.review(view.fileRequest)
                }
            }
        }

        SecurityCard {
            objectName: "selinuxCtxFileRemoveCard"
            width: parent.width
            visible: view.tab === "files"
            implicitHeight: fileRemoveColumn.implicitHeight + 2 * Theme.spacing

            Column {
                id: fileRemoveColumn
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: Theme.spacing }
                spacing: Theme.menuRowSpacing

                CardTitle {
                    text: I18n.t("selinux.ctx_file_remove_title")
                }

                SectionNote {
                    text: I18n.t("selinux.ctx_file_remove_note")
                }

                ThemedField {
                    id: removeField
                    objectName: "selinuxCtxRemovePattern"
                    width: parent.width
                    text: view.removePattern
                    placeholder: I18n.t("selinux.ctx_file_pattern")
                    maximumLength: 4096
                    invalid: view.removeInvalid
                    description: invalid ? I18n.t("selinux.ctx_invalid_pattern") : ""
                    enabled: view.idle
                    onEdited: value => view.removePattern = value
                    onAccepted: if (view.removeValid && view.idle) view.review(view.removeRequest)
                }
                FieldError { field: removeField }

                IconButton {
                    objectName: "selinuxCtxRemoveReview"
                    label: I18n.t("selinux.ctx_review")
                    interactive: view.idle && view.removeValid
                    onClicked: if (interactive) view.review(view.removeRequest)
                }
            }
        }

        SecurityCard {
            objectName: "selinuxCtxRelabelCard"
            width: parent.width
            visible: view.tab === "files"
            implicitHeight: relabelColumn.implicitHeight + 2 * Theme.spacing

            Column {
                id: relabelColumn
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: Theme.spacing }
                spacing: Theme.menuRowSpacing

                CardTitle {
                    text: I18n.t("selinux.ctx_relabel_title")
                }

                SectionNote {
                    text: I18n.t("selinux.ctx_relabel_note")
                }

                ThemedField {
                    id: relabelField
                    objectName: "selinuxCtxRelabelPath"
                    width: parent.width
                    text: view.relabelPath
                    placeholder: I18n.t("selinux.ctx_relabel_path")
                    maximumLength: 4096
                    invalid: view.relabelInvalid
                    description: invalid ? I18n.t("selinux.ctx_invalid_path") : ""
                    enabled: view.idle
                    onEdited: value => view.relabelPath = value
                    onAccepted: if (view.relabelValid && view.idle) view.review(view.relabelRequest)
                }
                FieldError { field: relabelField }

                Choices {
                    objectName: "selinuxCtxRelabelScope"
                    Accessible.name: I18n.t("selinux.ctx_relabel_title")
                    entries: ["recursive", "single"].map(scope => ({value: scope,
                        label: I18n.t("selinux.ctx_relabel_" + scope)}))
                    current: view.relabelScope
                    prefix: "selinuxCtxRelabelScope_"
                    onChosen: value => view.relabelScope = value
                }

                SectionNote {
                    text: I18n.t("selinux.ctx_time_note")
                }

                IconButton {
                    objectName: "selinuxCtxRelabelReview"
                    label: I18n.t("selinux.ctx_review")
                    interactive: view.idle && view.relabelValid
                    onClicked: if (interactive) view.review(view.relabelRequest)
                }
            }
        }

        // The label a path has against the one the rules give it (matchpathcon, as the user).
        SecurityCard {
            objectName: "selinuxCtxLabelCard"
            width: parent.width
            visible: view.tab === "files"
            implicitHeight: labelColumn.implicitHeight + 2 * Theme.spacing

            Column {
                id: labelColumn
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: Theme.spacing }
                spacing: Theme.menuRowSpacing

                CardTitle {
                    text: I18n.t("selinux.ctx_label_title")
                }

                SectionNote {
                    text: I18n.t("selinux.ctx_label_note")
                }

                ThemedField {
                    id: labelField
                    objectName: "selinuxCtxLabelPath"
                    width: parent.width
                    text: view.labelPath
                    placeholder: I18n.t("selinux.ctx_label_path")
                    maximumLength: 4096
                    invalid: view.labelInvalid
                    description: invalid ? I18n.t("selinux.ctx_invalid_path") : ""
                    enabled: view.idle
                    onEdited: value => view.labelPath = value
                    onAccepted: view.checkLabel()
                }
                FieldError { field: labelField }

                IconButton {
                    objectName: "selinuxCtxLabelCheck"
                    label: I18n.t("selinux.ctx_label_check")
                    interactive: view.readIdle && view.labelValid
                    onClicked: if (interactive) view.checkLabel()
                }

                Text {
                    objectName: "selinuxCtxLabelResult"
                    width: parent.width
                    visible: text !== ""
                    text: view.labelText
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    color: view.labelResult && view.labelResult.status === "match" ? Theme.statusGood
                        : view.labelResult ? Theme.statusWarn : Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }

                Text {
                    objectName: "selinuxCtxLabelCurrent"
                    width: parent.width
                    visible: Boolean(view.labelResult) && view.labelResult.current !== ""
                    text: view.labelResult ? I18n.t("selinux.ctx_label_current",
                        {context: Theme.plainText(view.labelResult.current, 256)}) : ""
                    textFormat: Text.PlainText
                    wrapMode: Text.WrapAnywhere
                    color: Theme.text
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }

                Text {
                    objectName: "selinuxCtxLabelExpected"
                    width: parent.width
                    visible: Boolean(view.labelResult)
                    text: view.labelResult ? I18n.t("selinux.ctx_label_expected",
                        {context: Theme.plainText(view.labelResult.expected, 256)}) : ""
                    textFormat: Text.PlainText
                    wrapMode: Text.WrapAnywhere
                    color: Theme.text
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }
            }
        }

        // The rules added on this machine, as the file keeps them (read only, as the user).
        SecurityCard {
            objectName: "selinuxCtxFileRulesCard"
            width: parent.width
            visible: view.tab === "files"
            implicitHeight: fileRulesColumn.implicitHeight + 2 * Theme.spacing

            Column {
                id: fileRulesColumn
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: Theme.spacing }
                spacing: Theme.menuRowSpacing

                CardTitle {
                    text: I18n.t("selinux.ctx_rules_title")
                }

                SectionNote {
                    text: I18n.t("selinux.ctx_rules_note")
                }

                IconButton {
                    objectName: "selinuxCtxFileRulesLoad"
                    label: I18n.t("selinux.ctx_rules_load")
                    interactive: view.readIdle
                    onClicked: if (interactive) view.loadFileRules()
                }

                Text {
                    objectName: "selinuxCtxFileRulesMessage"
                    width: parent.width
                    visible: text !== ""
                    text: view.loadingFileRules ? I18n.t("selinux.ctx_rules_loading")
                        : view.contexts && view.contexts.fileRulesMessageKey !== ""
                            ? I18n.t(view.contexts.fileRulesMessageKey)
                        : !view.fileRulesLoaded ? I18n.t("selinux.ctx_rules_not_loaded")
                        : view.fileRuleList.length === 0 ? I18n.t("selinux.ctx_rules_empty")
                        : view.fileRulesFiltered.length === 0 ? I18n.t("selinux.ctx_rules_no_match") : ""
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }

                ThemedField {
                    objectName: "selinuxCtxFileRulesSearch"
                    width: parent.width
                    visible: view.fileRulesLoaded && view.fileRuleList.length > 0
                    text: view.fileRuleQuery
                    placeholder: I18n.t("selinux.ctx_rules_filter")
                    maximumLength: 128
                    onEdited: value => view.fileRuleQuery = value
                }

                IconButton {
                    objectName: "selinuxCtxFileRulesClear"
                    visible: view.fileRulesLoaded && view.fileRuleList.length > 0 && view.fileRulesFiltered.length === 0
                    label: I18n.t("selinux.ctx_filter_clear")
                    onClicked: view.fileRuleQuery = ""
                }

                SectionNote {
                    objectName: "selinuxCtxFileRulesSummary"
                    visible: view.fileRulesLoaded && view.fileRuleList.length > 0
                    text: I18n.t("selinux.ctx_ports_summary", {shown: view.fileRulesShown.length,
                        total: view.fileRulesFiltered.length})
                }

                RefocusRepeater {
                    model: view.fileRulesLoaded ? view.fileRulesShown : []

                    Text {
                        id: fileRuleRow

                        required property var modelData
                        required property int index
                        width: fileRulesColumn.width
                        objectName: "selinuxCtxFileRule_" + fileRuleRow.index
                        text: Theme.plainText(fileRuleRow.modelData.pattern, 512) + "\n"
                            + I18n.t(Contexts.fileTypeKey(fileRuleRow.modelData.fileType))
                            + "  " + Theme.plainText(fileRuleRow.modelData.context, 256)
                        textFormat: Text.PlainText
                        wrapMode: Text.WrapAnywhere
                        color: Theme.text
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.bodyFontSize
                        Accessible.role: Accessible.StaticText
                        Accessible.name: text
                    }
                }

                IconButton {
                    objectName: "selinuxCtxFileRulesMore"
                    visible: view.fileRulesShown.length < view.fileRulesFiltered.length
                    label: I18n.t("selinux.booleans_more")
                    onClicked: view.fileRulesLimit += view.pageSize
                }
            }
        }

        // ---- Ports --------------------------------------------------------------------------

        SecurityCard {
            objectName: "selinuxCtxPortsCard"
            width: parent.width
            visible: view.tab === "ports"
            implicitHeight: portsColumn.implicitHeight + 2 * Theme.spacing

            Column {
                id: portsColumn
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: Theme.spacing }
                spacing: Theme.menuRowSpacing

                CardTitle {
                    text: I18n.t("selinux.ctx_ports_title")
                }

                // The local rules are readable only by the administrator: one explicit confirmation
                // with Polkit loads them, and the list is then handed back with every port action.
                SectionNote {
                    objectName: "selinuxCtxPortsLoadNote"
                    text: I18n.t("selinux.ctx_ports_load_note")
                }

                IconButton {
                    objectName: "selinuxCtxPortsLoad"
                    label: I18n.t("selinux.ctx_ports_load")
                    interactive: view.idle
                    onClicked: if (interactive) view.loadPorts()
                }

                Text {
                    objectName: "selinuxCtxPortsMessage"
                    width: parent.width
                    visible: text !== ""
                    text: view.loadingPorts ? I18n.t("selinux.ctx_ports_loading")
                        : !view.portsLoaded ? I18n.t("selinux.ctx_ports_not_loaded")
                        : view.portRules.length === 0 ? I18n.t("selinux.ctx_ports_empty")
                        : view.portsFiltered.length === 0 ? I18n.t("selinux.ctx_ports_no_match") : ""
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }

                ThemedField {
                    objectName: "selinuxCtxPortsSearch"
                    width: parent.width
                    visible: view.portsLoaded && view.portRules.length > 0
                    text: view.portQuery
                    placeholder: I18n.t("selinux.ctx_ports_filter")
                    maximumLength: 128
                    onEdited: value => view.portQuery = value
                }

                IconButton {
                    objectName: "selinuxCtxPortsClear"
                    visible: view.portsLoaded && view.portRules.length > 0 && view.portsFiltered.length === 0
                    label: I18n.t("selinux.ctx_filter_clear")
                    onClicked: view.portQuery = ""
                }

                SectionNote {
                    objectName: "selinuxCtxPortsSummary"
                    visible: view.portsLoaded && view.portRules.length > 0
                    text: I18n.t("selinux.ctx_ports_summary", {shown: view.portsShown.length,
                        total: view.portsFiltered.length})
                }

                RefocusRepeater {
                    model: view.portsLoaded ? view.portsShown : []

                    Item {
                        id: ruleRow

                        required property var modelData
                        width: portsColumn.width
                        objectName: "selinuxCtxPortRule_" + modelData.protocol + "_" + modelData.port
                        implicitHeight: Math.max(ruleText.implicitHeight, removeButton.implicitHeight, firewallLink.implicitHeight)

                        Text {
                            id: ruleText
                            anchors.left: parent.left
                            anchors.right: firewallLink.visible ? firewallLink.left : removeButton.left
                            anchors.rightMargin: Theme.spacing
                            anchors.verticalCenter: parent.verticalCenter
                            text: ruleRow.modelData.port + "/" + ruleRow.modelData.protocol + "  "
                                + view.typeLabel(ruleRow.modelData.type)
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                            color: Theme.text
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.bodyFontSize
                        }

                        // Opens the firewall page with this port typed in; it opens nothing by itself.
                        IconButton {
                            id: firewallLink
                            objectName: "selinuxCtxPortFirewall_" + ruleRow.modelData.protocol + "_"
                                + ruleRow.modelData.port
                            anchors.right: removeButton.left
                            anchors.rightMargin: Theme.menuRowSpacing
                            anchors.verticalCenter: parent.verticalCenter
                            visible: Contexts.singlePort(ruleRow.modelData.port)
                            label: I18n.t("selinux.ctx_open_firewall", {port: ruleRow.modelData.port,
                                protocol: ruleRow.modelData.protocol})
                            interactive: view.idle
                            onClicked: if (interactive) view.openInFirewall(ruleRow.modelData)
                        }

                        IconButton {
                            id: removeButton
                            objectName: "selinuxCtxPortRemove_" + ruleRow.modelData.protocol + "_"
                                + ruleRow.modelData.port
                            anchors.right: parent.right
                            anchors.verticalCenter: parent.verticalCenter
                            label: I18n.t("selinux.ctx_port_remove")
                            description: I18n.t("selinux.ctx_port_remove_named", {rule: ruleText.text})
                            interactive: view.idle
                            onClicked: if (interactive) view.removePort(ruleRow.modelData)
                        }
                    }
                }

                IconButton {
                    objectName: "selinuxCtxPortsMore"
                    visible: view.portsShown.length < view.portsFiltered.length
                    label: I18n.t("selinux.booleans_more")
                    onClicked: view.shownLimit += view.pageSize
                }
            }
        }

        // The ports of the whole policy: shown here and compared with every port that is added.
        // Reading them needs authorization like the local rules: the same explicit confirmation (the
        // exact command on screen), never at startup.
        SecurityCard {
            objectName: "selinuxCtxPolicyPortsCard"
            width: parent.width
            visible: view.tab === "ports"
            implicitHeight: policyColumn.implicitHeight + 2 * Theme.spacing

            Column {
                id: policyColumn
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: Theme.spacing }
                spacing: Theme.menuRowSpacing

                CardTitle {
                    text: I18n.t("selinux.ctx_policy_title")
                }

                SectionNote {
                    objectName: "selinuxCtxPolicyNote"
                    text: I18n.t("selinux.ctx_policy_note")
                }

                IconButton {
                    objectName: "selinuxCtxPolicyLoad"
                    label: I18n.t("selinux.ctx_policy_load")
                    interactive: view.idle
                    onClicked: if (interactive) view.loadPolicyPorts()
                }

                Text {
                    objectName: "selinuxCtxPolicyMessage"
                    width: parent.width
                    visible: text !== ""
                    text: view.loadingPolicy ? I18n.t("selinux.ctx_policy_loading")
                        : !view.policyLoaded ? I18n.t("selinux.ctx_policy_not_loaded")
                        : view.policyRules.length === 0 ? I18n.t("selinux.ctx_policy_empty")
                        : view.policyFiltered.length === 0 ? I18n.t("selinux.ctx_policy_no_match") : ""
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }

                ThemedField {
                    objectName: "selinuxCtxPolicySearch"
                    width: parent.width
                    visible: view.policyLoaded && view.policyRules.length > 0
                    text: view.policyQuery
                    placeholder: I18n.t("selinux.ctx_policy_filter")
                    maximumLength: 128
                    onEdited: value => view.policyQuery = value
                }

                IconButton {
                    objectName: "selinuxCtxPolicyClear"
                    visible: view.policyLoaded && view.policyRules.length > 0 && view.policyFiltered.length === 0
                    label: I18n.t("selinux.ctx_filter_clear")
                    onClicked: view.policyQuery = ""
                }

                SectionNote {
                    objectName: "selinuxCtxPolicySummary"
                    visible: view.policyLoaded && view.policyRules.length > 0
                    text: I18n.t("selinux.ctx_ports_summary", {shown: view.policyShown.length,
                        total: view.policyFiltered.length})
                }

                RefocusRepeater {
                    model: view.policyLoaded ? view.policyShown : []

                    Text {
                        id: policyRow

                        required property var modelData
                        required property int index
                        width: policyColumn.width
                        objectName: "selinuxCtxPolicyPort_" + policyRow.index
                        text: policyRow.modelData.port + "/" + policyRow.modelData.protocol + "  "
                            + view.typeLabel(policyRow.modelData.type)
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        color: Theme.text
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.bodyFontSize
                        Accessible.role: Accessible.StaticText
                        Accessible.name: text
                    }
                }

                IconButton {
                    objectName: "selinuxCtxPolicyMore"
                    visible: view.policyShown.length < view.policyFiltered.length
                    label: I18n.t("selinux.booleans_more")
                    onClicked: view.policyLimit += view.pageSize
                }
            }
        }

        SecurityCard {
            objectName: "selinuxCtxPortAddCard"
            width: parent.width
            visible: view.tab === "ports"
            implicitHeight: portAddColumn.implicitHeight + 2 * Theme.spacing

            Column {
                id: portAddColumn
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: Theme.spacing }
                spacing: Theme.menuRowSpacing

                CardTitle {
                    text: I18n.t("selinux.ctx_port_add_title")
                }

                SectionNote {
                    text: I18n.t("selinux.ctx_port_add_note")
                }

                Choices {
                    objectName: "selinuxCtxPortProtocol"
                    Accessible.name: I18n.t("selinux.ctx_protocol_label")
                    entries: Contexts.protocols.map(protocol => ({value: protocol, label: protocol.toUpperCase()}))
                    current: view.portProtocol
                    prefix: "selinuxCtxPortProtocol_"
                    onChosen: value => view.portProtocol = value
                }

                ThemedField {
                    id: portNumberField
                    objectName: "selinuxCtxPortNumber"
                    width: parent.width
                    text: view.portSpec
                    placeholder: I18n.t("selinux.ctx_port_number")
                    maximumLength: 11
                    invalid: view.portInvalid
                    description: invalid ? I18n.t("selinux.ctx_invalid_port") : ""
                    enabled: view.idle
                    onEdited: value => view.portSpec = value
                    onAccepted: if (view.portValid && view.idle) view.review(view.portRequest)
                }
                FieldError { field: portNumberField }

                SectionNote {
                    text: I18n.t("selinux.ctx_type_label")
                }

                Choices {
                    objectName: "selinuxCtxPortTypes"
                    Accessible.name: I18n.t("selinux.ctx_type_label")
                    entries: Contexts.portTypes.map(type => ({value: type, label: view.typeLabel(type)}))
                    current: view.portType
                    prefix: "selinuxCtxPortType_"
                    onChosen: value => view.portType = value
                }

                IconButton {
                    objectName: "selinuxCtxPortReview"
                    label: I18n.t("selinux.ctx_review")
                    interactive: view.idle && view.portValid
                    onClicked: if (interactive) view.review(view.portRequest)
                }
            }
        }

        SectionNote {
            objectName: "selinuxCtxPersistenceNote"
            text: I18n.t("selinux.ctx_persistence_note")
        }
    }
}
