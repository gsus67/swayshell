pragma ComponentBehavior: Bound
import QtQuick
import qs.ui
import "SelinuxBooleans.js" as Booleans

// SELinux booleans: a searchable list with a switch per boolean. A switch never changes anything by
// itself: it opens a confirmation that shows the exact command (the helper's preview), with the
// duration (until restart, or permanent). Only confirming runs the change, through the service,
// which asks for the system authorization for that one command. Cancelling returns the switch to
// the value SELinux reports. Nothing is read until the page opens (the owner calls loadBooleans).
// Colours are Theme tokens.
Item {
    id: view

    // SelinuxService (booleans*, preview*, apply*, terminal*).
    property var selinux: null

    property string query: ""
    property string category: "all"
    // The list is cut so a policy with thousands of booleans does not build thousands of rows.
    property int pageSize: 50
    property int shownLimit: pageSize
    // {name, value: "on"|"off", scope: "session"|"permanent", terminal: bool}, or null when nothing waits
    // for a decision. `terminal` is a retry of a failed change in a terminal.
    property var pendingConfirmation: null
    // Which control had the keyboard when the change was asked for, and the boolean it is about.
    property string focusOrigin: ""
    property string focusName: ""
    readonly property bool confirming: pendingConfirmation !== null
    // The outcome of the last change is on show until another confirmation opens.
    property bool resultVisible: false
    // The decision ended and the page has been laid out without the card: the owner may now put
    // its scroll position back.
    signal confirmationClosed()

    readonly property string status: selinux ? selinux.booleansStatus : ""
    readonly property var all: selinux && selinux.booleans ? selinux.booleans : []
    // The names the confirmed read of the booleans with a saved change reported, or null until that read
    // was made (and confirmed): nothing is said about their saved changes before it.
    readonly property var localNames: selinux && selinux.localBooleansStatus === "ok"
        && Array.isArray(selinux.localBooleanNames) ? selinux.localBooleanNames : null
    readonly property bool localLoaded: localNames !== null
    readonly property bool localReading: Boolean(selinux && selinux.localBooleansLoading)
    // The process of a stopped read has not ended yet: the service does not preview another until it has.
    readonly property bool localRunning: Boolean(selinux && selinux.localBooleansRunning)
    // The confirmation of the read of the booleans with a saved change is on screen (nothing is read
    // before it).
    property bool localReadConfirming: false
    // The card that confirms the read, for the owner of the scroll to bring it into view.
    readonly property Item localReadCard: localCard
    readonly property var filtered: Booleans.filter(all, query, category,
        {modified: localNames, describe: descriptionOf})
    readonly property var shown: filtered.slice(0, shownLimit)
    readonly property var categories: Booleans.available(all)
    readonly property var categoryCounts: Booleans.counts(all, localNames)
    readonly property bool reading: Boolean(selinux && selinux.booleansLoading)
    // The read of the permissive domains or of the booleans with a saved change waits for its
    // authorization (or its stopped process has not ended): the service refuses a change meanwhile, so
    // none is armed or confirmed. The window sets it.
    property bool permissiveBusy: false
    // Another service of the window (contexts, firewall, the install terminal) holds an authorization
    // prompt: a second one would be a second authorization prompt. The window sets it.
    property bool windowWorking: false
    // This page's own service applies a change or runs its terminal.
    // The read of the booleans with a saved change holds an authorization prompt of this service too
    // (localReading, localRunning).
    readonly property bool ownBusy: Boolean(selinux && (selinux.applying || selinux.terminalRunning))
        || localReading || localRunning
    // Whatever holds an authorization prompt: its own service or another one of the window.
    readonly property bool busy: ownBusy || permissiveBusy || windowWorking
    // A switch can ask for a change only while the list is the one SELinux reported, and nothing else
    // is decided or running (the confirmation of the read of the saved changes is a decision too).
    readonly property bool canChange: Boolean(selinux) && status === "ok" && !reading && !busy && !confirming
        && !localReadConfirming
    // The read of the booleans runs as the user and asks for no authorization: only this page's own
    // service holds it back, not the prompts that other services of the window hold.
    // Reloading drops the marks of the booleans with a saved change, so it also waits for their read
    // (ownBusy).
    readonly property bool canReload: Boolean(selinux) && !reading && !ownBusy
    readonly property bool previewReady: Boolean(selinux && selinux.previewReady)
    // Reads pendingConfirmation itself, not `confirming`: when a confirmation ends, `confirming` may
    // still be the old value while this binding is evaluated, and the null would be dereferenced.
    readonly property bool canConfirmPending: pendingConfirmation !== null && !busy && Boolean(selinux)
        && selinux.previewMatches(pendingConfirmation.name, pendingConfirmation.value, pendingConfirmation.scope)
    readonly property string valueText: pendingConfirmation
        ? I18n.t(pendingConfirmation.value === "on" ? "selinux.bool_on" : "selinux.bool_off") : ""
    readonly property string confirmationText: pendingConfirmation
        ? I18n.t("selinux.confirm_set", {name: Theme.plainText(pendingConfirmation.name, 128), value: valueText}) : ""
    readonly property string listMessage: {
        if (!selinux || status === "" || reading)
            return I18n.t("selinux.booleans_loading");
        if (status === "disabled")
            return I18n.t("selinux.booleans_disabled");
        if (status !== "ok")
            return I18n.t(selinux.booleansMessageKey || "selinux.read_failed");
        // The group of the booleans with a saved change says nothing until they were read: it is never an
        // empty list then, and a read that failed says why.
        if (category === "modified" && !localLoaded) {
            if (localReading)
                return I18n.t("selinux.booleans_local_loading");
            if (localRunning)
                return I18n.t("selinux.booleans_local_finishing");
            if (selinux.localBooleansStatus === "error")
                return I18n.t(selinux.localBooleansMessageKey || "selinux.boolean_local_read_failed");
            return I18n.t("selinux.booleans_modified_unread");
        }
        if (filtered.length === 0)
            return I18n.t(category === "modified" && query === "" ? "selinux.booleans_local_none"
                : "selinux.booleans_empty");
        return "";
    }
    readonly property string localNote: {
        if (localReading)
            return I18n.t("selinux.booleans_local_loading");
        if (localRunning)
            return I18n.t("selinux.booleans_local_finishing");
        if (selinux && selinux.localBooleansStatus === "error")
            return I18n.t(selinux.localBooleansMessageKey || "selinux.boolean_local_read_failed");
        if (localLoaded)
            return I18n.t("selinux.booleans_local_note_loaded", {count: categoryCounts.modified || 0});
        return I18n.t("selinux.booleans_local_note_unread");
    }
    readonly property bool showResult: resultVisible && !confirming && Boolean(selinux)
        && !selinux.applying && selinux.applyMessageKey !== ""

    implicitWidth: 720
    implicitHeight: content.implicitHeight + 2 * Theme.spacing

    onQueryChanged: shownLimit = pageSize
    onCategoryChanged: shownLimit = pageSize
    // A category with no booleans left (after a reload) is not offered any more.
    onCategoriesChanged: if (categories.indexOf(category) < 0) category = "all"
    // A pending change does not outlive the list it was made on, nor a change that began elsewhere.
    onBusyChanged: {
        if (busy && confirming)
            cancelConfirmation();
        if (busy && localReadConfirming)
            cancelLocalRead();
    }
    onStatusChanged: {
        if (status !== "ok" && confirming)
            cancelConfirmation();
        if (status !== "ok" && localReadConfirming)
            cancelLocalRead();
    }
    onVisibleChanged: if (!visible) cancelLocalRead()

    Keys.forwardTo: confirming ? [confirmationCard.focusedButton]
        : localReadConfirming ? [localCard.focusedButton] : []
    Keys.onEscapePressed: event => {
        event.accepted = confirming || localReadConfirming;
        if (event.accepted && !event.isAutoRepeat) {
            cancelConfirmation();
            cancelLocalRead();
        }
    }

    Connections {
        target: view.selinux
        function onApplyingChanged(): void {
            if (view.selinux.applying)
                view.resultVisible = true;
        }

        // Whoever forgets the booleans with a saved change (a reload of the list, the window closing) also
        // drops the preview of their read: its confirmation would be left on screen without a command.
        function onLocalBooleansForgotten(): void {
            view.cancelLocalRead();
        }
    }

    // The plain-language text of a boolean, or "" when the catalog has none for it.
    function descriptionOf(name: string): string {
        const key = Booleans.descriptionKey(name);
        return key === "" ? "" : I18n.t(key);
    }

    // The line under a boolean: its technical name when a description is the title, its group and, only
    // once the booleans with a saved change were read, whether it has a saved change.
    function detailOf(name: string): string {
        const parts = [];
        if (descriptionOf(name) !== "")
            parts.push(Theme.plainText(name, 128));
        parts.push(categoryLabel(Booleans.categoryOf(name)));
        if (localLoaded)
            parts.push(I18n.t(localNames.indexOf(name) >= 0 ? "selinux.bool_modified"
                : "selinux.bool_default"));
        return parts.join(" · ");
    }

    // Only asks: the command is previewed first and nothing is read until it is confirmed. Nothing is
    // shown when the helper cannot be asked yet (the process of a stopped read has not ended).
    function armLocalRead(): void {
        if (!selinux || localReadConfirming || confirming || busy || status !== "ok")
            return;
        if (selinux.requestLocalBooleansPreview())
            localReadConfirming = true;
    }

    function cancelLocalRead(): void {
        if (localReadConfirming)
            closeLocalRead();
    }

    // The read, started or not, shows its result in the list: the scroll goes back.
    function closeLocalRead(): void {
        localReadConfirming = false;
        if (selinux)
            selinux.clearLocalBooleansPreview();
        content.forceLayout();
        confirmationClosed();
        const active = view.Window.activeFocusItem;
        if (visible && localLoadButton.visible && (!active || isAncestor(view, active)))
            localLoadButton.forceActiveFocus(Qt.TabFocusReason);
    }

    // Reads exactly what was previewed: the service refuses a command that is not the one on screen.
    function confirmLocalRead(): void {
        if (localReadConfirming && !busy && selinux.loadLocalBooleans())
            cancelLocalRead();
    }

    // The group of the booleans with a saved change: choosing it before the read asks for it, never reads
    // by itself.
    function chooseCategory(id: string): void {
        category = id;
        if (id === "modified" && !localLoaded)
            armLocalRead();
    }

    // The value of a boolean as SELinux reports it now.
    function realValue(name: string): string {
        for (const entry of all) {
            if (entry.name === name)
                return entry.value;
        }
        return "";
    }

    // The switch shows the value being decided for the boolean that waits for confirmation, else the real one.
    function checkedFor(name: string): bool {
        if (pendingConfirmation && pendingConfirmation.name === name)
            return pendingConfirmation.value === "on";
        return realValue(name) === "on";
    }

    // The control of this page that has the keyboard focus (by its object name), or "" when it is
    // elsewhere. A change started with the keyboard returns the focus there when it is decided.
    function focusedControlName(): string {
        for (let item = view.Window.activeFocusItem; item; item = item.parent) {
            if (item === view)
                return "";
            if (item.objectName !== "" && item.objectName.startsWith("selinuxBoolean"))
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

    // Gives the keyboard back to where the change was asked for: the control that had it, or the switch
    // of the boolean (a result button disappears while the change runs). Nothing moves if the user
    // left for something else (another page, another control outside this one).
    function focusBack(afterChange: bool): void {
        if (focusOrigin === "" || !visible)
            return;
        const active = view.Window.activeFocusItem;
        if (active && !isAncestor(view, active) && !isAncestor(active, view))
            return;
        const row = "selinuxBoolean_" + focusName;
        for (const name of afterChange ? [row, focusOrigin] : [focusOrigin, row]) {
            const control = findControl(view, name);
            if (control && control.visible) {
                control.forceActiveFocus(Qt.TabFocusReason);
                return;
            }
        }
    }

    function arm(name: string, value: string, scope: string, viaTerminal: bool): void {
        if (!selinux || confirming || localReadConfirming || busy || status !== "ok")
            return;
        // A retry keeps the failed result on show: cancelling brings it back with its buttons.
        if (!viaTerminal)
            resultVisible = false;
        focusOrigin = focusedControlName();
        focusName = name;
        pendingConfirmation = {name: name, value: value, scope: scope, terminal: viaTerminal};
    }

    function armChange(name: string, value: string, scope: string): void {
        arm(name, value, scope, false);
    }

    // After a failed change, the same one can be tried where a prompt can be typed in. It asks for
    // confirmation again, with a new preview of the exact command, and only that confirmation runs it.
    function armRetry(): void {
        const request = selinux && selinux.canRetryInTerminal ? selinux.lastRequest : null;
        if (request)
            arm(request.name, request.value, request.scope, true);
    }

    // Cancelling leaves nothing pending, so every switch shows the real value again.
    function cancelConfirmation(): void {
        if (confirming)
            closeConfirmation(false);
    }

    // Ends the decision (cancelled, or confirmed and started). The positioners lay out on the next
    // polish: without placing the page now, the card would still take its room when the owner puts
    // the scroll back and the keyboard focus returns, and both would be computed on a page that is
    // taller than the one that remains.
    function closeConfirmation(afterChange: bool): void {
        const wasConfirming = confirming;
        pendingConfirmation = null;
        if (wasConfirming) {
            content.forceLayout();
            confirmationClosed();
        }
        focusBack(afterChange);
    }

    // The exact command is requested only when a confirmation opens or its duration changes.
    onPendingConfirmationChanged: {
        if (!selinux)
            return;
        if (pendingConfirmation === null)
            selinux.clearPreview();
        else
            selinux.requestPreview(pendingConfirmation.name, pendingConfirmation.value, pendingConfirmation.scope);
    }

    function setScope(scope: string): void {
        if (confirming && !busy && pendingConfirmation.scope !== scope)
            pendingConfirmation = Object.assign({}, pendingConfirmation, {scope: scope});
    }

    // Runs exactly what was previewed: the service refuses a change that is not the one on screen.
    function confirmPending(): void {
        if (!canConfirmPending)
            return;
        const change = pendingConfirmation;
        // A retry in a terminal runs the same previewed change there; nothing else starts it.
        const started = change.terminal ? selinux.retryInTerminal(change.name, change.value, change.scope)
            : selinux.applyBoolean(change.name, change.value, change.scope);
        if (started)
            closeConfirmation(true);
    }

    // Offers the opposite change to the last one that worked, over the same duration.
    function revertApplied(): void {
        const done = selinux ? selinux.applied : null;
        if (done && done.previousValue)
            armChange(done.name, done.previousValue, done.scope);
    }

    function categoryLabel(id: string): string {
        return I18n.t("selinux.cat_" + id);
    }

    component SectionNote: Text {
        width: parent.width
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.labelFontSize
    }

    Column {
        id: content
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: Theme.spacing
        spacing: Theme.spacing * 1.5

        // The switches below wait while another service of the window holds an authorization prompt.
        AuthorizationNotice {
            width: parent.width
            waiting: view.permissiveBusy || view.windowWorking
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
                text: I18n.t("selinux.booleans_title")
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                Accessible.role: Accessible.Heading
                Accessible.name: text
                color: Theme.text
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize + 5
                font.bold: true
            }

            // Reads the list again; it changes nothing in SELinux.
            IconButton {
                id: reloadButton
                objectName: "selinuxBooleansReload"
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                icon: Icons.glyph("update")
                label: I18n.t("selinux.reload")
                interactive: view.canReload
                color: Theme.surfaceGlass
                onClicked: view.selinux.loadBooleans()
            }
        }

        // Which change is being decided, with the exact command and the duration.
        CommandConfirmationCard {
            id: confirmationCard
            objectName: "selinuxBooleansConfirmation"
            summaryObjectName: "selinuxBooleansConfirmationText"
            buttonsObjectName: "selinuxBooleansConfirmationButtons"
            width: parent.width
            visible: view.confirming
            summary: view.confirmationText
            steps: view.selinux && view.selinux.previewSteps ? view.selinux.previewSteps : []
            loading: Boolean(view.selinux && view.selinux.previewLoading)
            unavailable: Boolean(view.selinux && view.selinux.previewFailed)
            active: view.confirming
            canConfirm: view.canConfirmPending
            onCanceled: view.cancelConfirmation()
            onConfirmed: view.confirmPending()

            Flow {
                objectName: "selinuxBooleansScope"
                width: parent.width
                spacing: Theme.menuRowSpacing
                Accessible.role: Accessible.Grouping
                Accessible.name: I18n.t("selinux.scope_label")

                Repeater {
                    model: ["session", "permanent"]
                    IconButton {
                        required property string modelData
                        objectName: "selinuxBooleansScope_" + modelData
                        label: I18n.t("selinux.scope_" + modelData)
                        highlighted: Boolean(view.pendingConfirmation) && view.pendingConfirmation.scope === modelData
                        checkable: true
                        checked: highlighted
                        groupChoice: true
                        interactive: !view.busy
                        onClicked: if (interactive) view.setScope(modelData)
                    }
                }
            }

            SectionNote {
                objectName: "selinuxBooleansScopeNote"
                text: I18n.t(view.pendingConfirmation && view.pendingConfirmation.scope === "permanent"
                    ? "selinux.scope_permanent_note" : "selinux.scope_session_note")
            }

            SectionNote {
                objectName: "selinuxBooleansPolkitNote"
                text: I18n.t("selinux.polkit_note")
            }

            // What turning a delicate boolean on can break.
            Text {
                readonly property string key: view.selinux ? view.selinux.previewWarningKey || "" : ""
                objectName: "selinuxBooleansWarning"
                width: parent.width
                visible: key !== ""
                text: key !== "" ? I18n.t(key) : ""
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.statusWarn
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
                Accessible.role: Accessible.StaticText
                Accessible.name: text
            }

            // A retry opens a terminal, where the system can ask for the password.
            SectionNote {
                objectName: "selinuxBooleansTerminalNote"
                visible: Boolean(view.pendingConfirmation && view.pendingConfirmation.terminal)
                text: I18n.t("selinux.terminal_note")
            }

            // Why there is no command to confirm (for example the boolean already has that value).
            Text {
                objectName: "selinuxBooleansPreviewMessage"
                width: parent.width
                visible: Boolean(view.selinux && view.selinux.previewFailed && view.selinux.previewMessageKey !== "")
                text: view.selinux ? I18n.t(view.selinux.previewMessageKey || "selinux.read_failed") : ""
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.statusWarn
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
            }
        }

        // The read of the booleans with a saved change: the exact command, and nothing runs until it is
        // confirmed here.
        CommandConfirmationCard {
            id: localCard
            objectName: "selinuxBooleansLocalConfirmation"
            summaryObjectName: "selinuxBooleansLocalConfirmationText"
            buttonsObjectName: "selinuxBooleansLocalConfirmationButtons"
            width: parent.width
            visible: view.localReadConfirming
            active: view.localReadConfirming
            summary: I18n.t("selinux.booleans_local_confirm")
            steps: view.localReadConfirming && view.selinux ? view.selinux.localBooleansPreviewSteps : []
            loading: Boolean(view.localReadConfirming && view.selinux
                && view.selinux.localBooleansPreviewLoading)
            unavailable: Boolean(view.localReadConfirming && view.selinux
                && view.selinux.localBooleansPreviewFailed)
            canConfirm: Boolean(view.localReadConfirming && view.selinux
                && view.selinux.localBooleansPreviewReady && !view.busy)
            onCanceled: view.cancelLocalRead()
            onConfirmed: view.confirmLocalRead()

            Text {
                objectName: "selinuxBooleansLocalPreviewMessage"
                width: parent ? parent.width : 0
                visible: text !== ""
                text: view.localReadConfirming && view.selinux && view.selinux.localBooleansPreviewFailed
                    ? I18n.t(view.selinux.localBooleansPreviewMessageKey) : ""
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.statusWarn
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
            }
        }

        // The outcome of the last change, with the ways forward that make sense for it.
        SecurityCard {
            id: resultCard
            objectName: "selinuxBooleansResult"
            width: parent.width
            visible: view.showResult
            implicitHeight: resultColumn.implicitHeight + 2 * Theme.spacing
            border.color: view.selinux && view.selinux.applyOk ? Theme.statusGood : Theme.statusWarn

            Column {
                id: resultColumn
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: Theme.spacing }
                spacing: Theme.spacing

                Text {
                    objectName: "selinuxBooleansResultText"
                    width: parent.width
                    text: view.selinux && view.selinux.applyMessageKey ? I18n.t(view.selinux.applyMessageKey) : ""
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    color: Theme.text
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }

                Flow {
                    width: parent.width
                    spacing: Theme.menuRowSpacing

                    IconButton {
                        objectName: "selinuxBooleansRevert"
                        visible: Boolean(view.selinux && view.selinux.applyOk && view.selinux.applied
                            && view.selinux.applied.previousValue)
                        label: view.selinux && view.selinux.applied && view.selinux.applied.previousValue
                            ? I18n.t("selinux.revert", {
                                name: Theme.plainText(view.selinux.applied.name, 128),
                                value: I18n.t(view.selinux.applied.previousValue === "on" ? "selinux.bool_on" : "selinux.bool_off")
                            }) : ""
                        interactive: view.canChange
                        onClicked: if (interactive) view.revertApplied()
                    }

                    // After a change that failed (authorization denied or the command failed: the helper
                    // does not tell them apart) the same one can be tried where a prompt can be typed in.
                    // It asks again, with the exact command; nothing runs from this button.
                    IconButton {
                        objectName: "selinuxBooleansRetryTerminal"
                        visible: Boolean(view.selinux && view.selinux.canRetryInTerminal)
                        label: I18n.t("selinux.retry_terminal")
                        interactive: view.canChange && Boolean(view.selinux && view.selinux.canRetryInTerminal)
                        onClicked: if (interactive) view.armRetry()
                    }
                }
            }
        }

        SecurityCard {
            id: listCard
            objectName: "selinuxBooleansCard"
            width: parent.width
            implicitHeight: listColumn.implicitHeight + 2 * Theme.spacing
            // The list on show may be stale while a new read runs: only the fill dims (never the text) and the note says so.
            color: view.reading && view.all.length > 0 ? Qt.alpha(Theme.surface, Theme.panelAlpha * Theme.disabledControlOpacity) : Theme.surfaceGlass

            Column {
                id: listColumn
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: Theme.spacing }
                spacing: Theme.menuRowSpacing

                ThemedField {
                    id: searchField
                    objectName: "selinuxBooleansSearch"
                    width: parent.width
                    visible: view.status === "ok"
                    text: view.query
                    placeholder: I18n.t("selinux.booleans_search")
                    maximumLength: 128
                    onEdited: value => view.query = value
                }

                Flow {
                    objectName: "selinuxBooleansFilters"
                    width: parent.width
                    visible: view.status === "ok"
                    spacing: Theme.menuRowSpacing
                    Accessible.role: Accessible.Grouping
                    Accessible.name: I18n.t("selinux.booleans_filters")

                    Repeater {
                        model: view.categories
                        IconButton {
                            required property string modelData
                            objectName: "selinuxBooleansFilter_" + modelData
                            // The count of the group with a saved change is only known after its read:
                            // before it the chip says no number (a "0" would claim that no boolean
                            // has one).
                            label: modelData === "modified" && !view.localLoaded
                                ? view.categoryLabel(modelData)
                                : view.categoryLabel(modelData) + " "
                                    + (view.categoryCounts[modelData] || 0)
                            labelFontSize: Theme.labelFontSize
                            highlighted: view.category === modelData
                            checkable: true
                            checked: highlighted
                            groupChoice: true
                            color: highlighted ? Theme.accentGlass : Theme.surfaceGlass
                            onClicked: view.chooseCategory(modelData)
                        }
                    }
                }

                SectionNote {
                    objectName: "selinuxBooleansSummary"
                    visible: view.status === "ok"
                    text: I18n.t("selinux.booleans_summary", {enabled: view.selinux ? view.selinux.booleansEnabled : 0,
                        total: view.selinux ? view.selinux.booleansTotal : 0})
                }

                Text {
                    objectName: "selinuxBooleansMessage"
                    width: parent.width
                    visible: view.listMessage !== ""
                    text: view.listMessage
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    color: view.status === "error" || view.status === "unavailable" ? Theme.statusWarn : Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }

                RefocusRepeater {
                    model: view.status === "ok" ? view.shown : []

                    ListRow {
                        required property var modelData
                        width: listColumn.width
                        objectName: "selinuxBoolean_" + modelData.name
                        icon: Icons.glyph("shield")
                        label: view.descriptionOf(modelData.name) || modelData.name
                        detail: view.detailOf(modelData.name)
                        accessibleDescription: detail
                        plainDetail: true
                        switchVisible: true
                        switchChecked: view.checkedFor(modelData.name)
                        switchInteractive: view.canChange
                        // While a change runs the switches wait, but the one that has the keyboard keeps
                        // it: Qt refuses to take a tab stop away from the item that has the focus.
                        activeFocusOnTab: switchInteractive || activeFocus
                        focusHighlight: true
                        onSwitchRequested: if (switchInteractive)
                            view.armChange(modelData.name, modelData.value === "on" ? "off" : "on", "session")
                    }
                }

                Item {
                    width: parent.width
                    visible: view.status === "ok" && view.filtered.length > 0
                    implicitHeight: Math.max(shownNote.implicitHeight, moreButton.implicitHeight)

                    Text {
                        id: shownNote
                        objectName: "selinuxBooleansShowing"
                        anchors.left: parent.left
                        anchors.right: moreButton.visible ? moreButton.left : parent.right
                        anchors.rightMargin: Theme.spacing
                        anchors.verticalCenter: parent.verticalCenter
                        text: I18n.t("selinux.booleans_showing", {shown: view.shown.length, total: view.filtered.length})
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.labelFontSize
                    }

                    IconButton {
                        id: moreButton
                        objectName: "selinuxBooleansMore"
                        anchors.right: parent.right
                        anchors.verticalCenter: parent.verticalCenter
                        visible: view.shown.length < view.filtered.length
                        label: I18n.t("selinux.booleans_more")
                        onClicked: view.shownLimit += view.pageSize
                    }
                }

                SectionNote {
                    objectName: "selinuxBooleansPersistenceNote"
                    visible: view.status === "ok"
                    text: I18n.t("selinux.persistence_note")
                }

                // Which booleans have a saved change is not known until it is read, and reading it needs an
                // authorization: the button only asks, the card shows the command and waits.
                SectionNote {
                    objectName: "selinuxBooleansLocalNote"
                    visible: view.status === "ok"
                    text: view.localNote
                }

                IconButton {
                    id: localLoadButton
                    objectName: "selinuxBooleansLocalLoad"
                    visible: view.status === "ok" && !view.localLoaded
                    label: I18n.t("selinux.booleans_local_load")
                    interactive: view.status === "ok" && !view.confirming && !view.localReadConfirming
                        && !view.busy
                    color: Theme.surfaceGlass
                    onClicked: if (interactive) view.armLocalRead()
                }
            }
        }
    }
}
