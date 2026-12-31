pragma ComponentBehavior: Bound
import QtQuick
import qs.ui

Item {
    id: view

    required property var firewall
    signal closeRequested()
    // The window around the view has its own close button, so the view shows none.
    property bool windowHasClose: false

    property int currentTab: 0
    property bool activityPending: false
    property real activityMaxHeight: 320
    onCurrentTabChanged: {
        activityList.contentY = 0;
        activityPending = currentTab >= 2;
        loadActivity();
    }

    function loadActivity(): void {
        if (activityPending && firewall && firewall.settled) {
            activityPending = false;
            firewall.refreshActivity(currentTab);
        }
    }

    // Deferred calls are Timer children, so they are dropped with the view.
    Timer {
        id: activityLater
        interval: 0
        onTriggered: view.loadActivity()
    }
    Timer {
        id: keepFocusLater
        interval: 0
        onTriggered: view.keepFocus()
    }
    Timer {
        id: restoreFocusLater
        interval: 0
        onTriggered: view.restoreFocus()
    }
    Connections {
        target: view.firewall
        function onSettledChanged(): void { activityLater.start(); }
    }
    property bool editorOpen: false
    property bool advancedOpen: false

    property int addMode: 0 // 0: port/range, 1: common service
    property string portText: ""
    property string protocol: "tcp"
    property string selectedService: "ssh"
    property var pendingConfirmation: null

    readonly property bool confirming: pendingConfirmation !== null
    // Blocking all outgoing traffic (ufw), removing the way in through ssh, opening a range of more than
    // widePortRangeLimit ports (#471: whatever listens on them becomes reachable from the network), and moving a
    // zone or an interface to a zone that drops everything (drop, block or a DROP/REJECT target) name the danger in
    // the confirmation and need an explicit acknowledgement before Confirm works. The key leaves out the duration,
    // so changing it does not undo the acknowledgement; another target does. What leaves a network without incoming
    // filtering (the policy "allow" for incoming traffic, the "trusted" zone or a zone with the ACCEPT target) is
    // never offered nor armed (opensEverything, #467).
    readonly property int widePortRangeLimit: 1024
    readonly property string riskKey: {
        const action = pendingConfirmation;
        if (!action)
            return "";
        if (opensWidePortRange(action))
            return "port:wide:" + String(action.port).trim() + "/" + action.protocol;
        if (action.kind === "policy" && action.direction === "outgoing"
                && (action.policy === "deny" || action.policy === "reject"))
            return "policy:outgoing:block";
        if (isSshRemoval(action))
            return "remove:ssh";
        if (action.kind === "zone" || action.kind === "interface") {
            const prefix = action.kind === "zone" ? "zone:" : "interface:" + action.name + ":";
            if (zoneRisk(action.zone) === "closed")
                return prefix + "closed:" + action.zone;
        }
        return "";
    }
    // The zones whose target could not be read (no permission, D-Bus failure, denial, timeout): they may accept
    // everything and the window cannot tell, so they are not offered nor armed and the backend refuses them too.
    // Reading the rules with authorization (or firewall-cmd --list-all-zones) states their target.
    readonly property var unknownTargetZones: ((firewall && firewall.zones) || []).filter(
        zone => !zoneAcceptsAll(zone) && zoneRisk(zone) === "unknown")
    readonly property string unknownTargetNotice: unknownTargetZones.length === 0 ? ""
        : I18n.t("firewall.warn_unknown_zone", {zone: unknownTargetZones.map(zone => Theme.plainText(zone, 32)).join(", ")})
    readonly property string riskWarning: {
        const action = pendingConfirmation;
        if (riskKey === "")
            return "";
        if (action.kind === "policy")
            return I18n.t("firewall.warn_block_outgoing");
        if (action.kind === "port")
            return I18n.t("firewall.warn_wide_port_range", {
                rule: Theme.plainText(String(action.port).trim() + "/" + action.protocol, 40),
                count: portRangeSize(action)});
        if (riskKey === "remove:ssh")
            return I18n.t("firewall.warn_remove_ssh");
        if (action.kind === "interface")
            return I18n.t("firewall.warn_closed_interface", {name: action.name, zone: action.zone});
        return I18n.t("firewall.warn_closed_zone", {zone: action.zone});
    }
    // What is already set and leaves the computer without incoming filtering (set outside this window): told, one
    // line each. The names come from the system, so each one is cleaned before it goes into the text.
    readonly property var openStateWarnings: {
        const state = firewall;
        const lines = [];
        if (!state || !state.available)
            return lines;
        if (state.backend === "ufw" && policyOpens("incoming", state.incoming))
            lines.push(I18n.t("firewall.warn_open_policy"));
        if (state.backend === "firewalld" && state.active) {
            // The same zones the backend checks before saving: the default zone and every active one (also a zone
            // bound to a source, which has no interface), not only the ones an interface was assigned to here.
            const told = [];
            const tell = (zone, open, key, params) => {
                if (!zone || told.includes(zone))
                    return;
                if (open) {
                    told.push(zone);
                    lines.push(I18n.t(key, params));
                } else if (zoneRisk(zone) === "unknown") {
                    told.push(zone);
                    lines.push(I18n.t("firewall.warn_unknown_state_zone", {zone: Theme.plainText(zone, 32)}));
                }
            };
            tell(state.zone, zoneAcceptsAll(state.zone), "firewall.warn_open_default_zone",
                {zone: Theme.plainText(state.zone, 32)});
            for (const item of state.interfaces || []) {
                // An interface without a zone of its own is the default zone, already told above.
                if (item.assigned && item.zone)
                    tell(item.zone, zoneAcceptsAll(item.zone), "firewall.warn_open_interface_state",
                        {name: Theme.plainText(item.name, 32), zone: Theme.plainText(item.zone, 32)});
            }
            for (const zone of state.activeZones || [])
                tell(zone, zoneAcceptsAll(zone), "firewall.warn_open_active_zone", {zone: Theme.plainText(zone, 32)});
        }
        return lines;
    }
    property string acknowledgedRisk: ""
    readonly property bool riskAcknowledged: riskKey === "" || acknowledgedRisk === riskKey
    readonly property bool portValid: Boolean(firewall && firewall.validPortInput(portText))
    // The read of the permissive domains of SELinux waits for its authorization (or its stopped process has
    // not ended): no change of the firewall asks for a second prompt of Polkit meanwhile. The window sets it.
    property bool permissiveBusy: false
    // Another service of the window (SELinux, the contexts, the install terminal of the alerts) holds an
    // authorization prompt: no change of the firewall asks for a second one meanwhile. The window sets it.
    property bool windowWorking: false
    readonly property bool canMutateNow: Boolean(firewall && firewall.available && firewall.canMutate && !firewall.busy)
        && !permissiveBusy && !windowWorking
    // The terminal that installs the firewall asks for the administrator password: like any other prompt, it waits
    // for the ones that are open (its own too: a change, or the terminal of an authorization).
    readonly property bool terminalBlocked: permissiveBusy || windowWorking
        || Boolean(firewall && (firewall.authorizing || firewall.terminalRunning))
    readonly property bool readyToMutate: canMutateNow && !confirming
    readonly property bool rulesEditable: Boolean(readyToMutate && firewall.active)
    readonly property bool canConfirmPending: {
        if (!confirming || !canMutateNow || !riskAcknowledged)
            return false;
        // The zone targets may be read again between arming and confirming: check the change once more.
        if (opensEverything(pendingConfirmation) || hasUnknownTarget(pendingConfirmation))
            return false;
        if (pendingConfirmation.permanent && firewall.canSavePermanent === false)
            return false;
        // Saving writes what runs now: not while the default zone or an interface zone accepts everything.
        if (pendingConfirmation.kind === "save-permanent")
            return Boolean(firewall && firewall.backend === "firewalld" && firewall.active
                && firewall.canSavePermanent !== false && openStateWarnings.length === 0);
        if (pendingConfirmation.kind === "policy")
            return Boolean(firewall && firewall.backend === "ufw");
        if (["zone", "interface"].includes(pendingConfirmation.kind))
            return Boolean(firewall && firewall.active && firewall.canSetZone !== false);
        if (["port", "service", "toggle"].includes(pendingConfirmation.kind))
            return Boolean(firewall && firewall.active);
        if (pendingConfirmation.kind === "remove")
            return Boolean(firewall && firewall.active);
        if (pendingConfirmation.kind === "activate")
            return Boolean(firewall && !firewall.active && firewall.canSetEnabled !== false);
        return false;
    }
    // Confirming is allowed only once the exact preview of this very action has loaded.
    readonly property bool previewReady: Boolean(confirming && firewall && !firewall.previewLoading
        && !firewall.previewFailed && firewall.previewSteps && firewall.previewSteps.length > 0)
    // What the systemd unit says about the next boot; empty when it is enabled or was not read.
    readonly property string unitWarning: {
        const state = firewall ? firewall.bootState : "";
        if (state === "disabled")
            return I18n.t("firewall.boot_disabled", {unit: firewall.backend});
        // systemd refuses to start a masked unit; ufw is activated without going through its own.
        if (state === "masked")
            return firewall.backend === "firewalld" && !firewall.active
                ? I18n.t("firewall.boot_masked_firewalld", {unit: firewall.backend})
                : I18n.t("firewall.boot_masked", {unit: firewall.backend});
        // Masked until the next boot (firewalld only): it cannot be started now.
        if (state === "masked_runtime")
            return firewall.active ? I18n.t("firewall.boot_unknown")
                : I18n.t("firewall.boot_masked_runtime_firewalld", {unit: firewall.backend});
        return state === "unknown" ? I18n.t("firewall.boot_unknown") : "";
    }
    // ufw's files without ENABLED=yes, whatever the unit says. The advice is to edit
    // ufw.conf: ufw takes "Yes" as enabled and so never rewrites the line.
    readonly property string confWarning: firewall
        && (firewall.bootConfOff || firewall.bootState === "conf_disabled")
        ? I18n.t("firewall.boot_conf_disabled") : ""
    // Why the firewall may be off after a restart.
    readonly property string bootWarning: [unitWarning, confWarning].filter(Boolean).join("\n")
    readonly property string confirmationText: {
        if (!pendingConfirmation)
            return "";
        if (pendingConfirmation.kind === "save-permanent")
            return I18n.t("firewall.confirm_save_permanent");
        if (pendingConfirmation.kind === "activate") {
            // Activating rewrites a fixable ufw.conf line: no edit is asked for here.
            const warning = firewall && firewall.bootConfFixable ? unitWarning : bootWarning;
            return I18n.t("firewall.confirm_activate") + (warning ? " " + warning : "");
        }
        if (pendingConfirmation.kind === "zone")
            return withWarning(I18n.t("firewall.confirm_zone", {zone: pendingConfirmation.zone}));
        if (pendingConfirmation.kind === "interface") {
            // The zone it already uses can be chosen again, to save it permanently.
            const same = ((firewall && firewall.interfaces) || []).some(item =>
                item.name === pendingConfirmation.name && item.zone === pendingConfirmation.zone);
            return withWarning(I18n.t(same ? "firewall.confirm_interface_same" : "firewall.confirm_interface",
                {name: pendingConfirmation.name, zone: pendingConfirmation.zone}));
        }
        if (pendingConfirmation.kind === "toggle" && !pendingConfirmation.allowed)
            return withWarning(I18n.t("firewall.confirm_remove", {rule: pendingConfirmation.label}));
        if (pendingConfirmation.kind === "port")
            return withWarning(I18n.t("firewall.confirm_open", {rule: pendingConfirmation.label}));
        if (["service", "toggle"].includes(pendingConfirmation.kind))
            return I18n.t("firewall.confirm_open", {rule: pendingConfirmation.label});
        if (pendingConfirmation.kind === "policy") {
            const directionLabel = pendingConfirmation.direction === "outgoing"
                ? I18n.t("firewall.policy_outgoing") : I18n.t("firewall.policy_incoming");
            return withWarning(I18n.t("firewall.confirm_policy", {
                direction: directionLabel,
                policy: policyLabel(pendingConfirmation.policy)
            }));
        }
        if (pendingConfirmation.kind === "remove")
            return withWarning(I18n.t("firewall.confirm_remove", {
                rule: Theme.plainText(pendingConfirmation.rule ? (pendingConfirmation.rule.target || "") : "", 80)
            }));
        return "";
    }
    // The interface whose zone is shown; the first one while none was chosen or it is gone.
    property string selectedInterface: ""
    readonly property var currentInterface: {
        const list = (firewall && firewall.interfaces) || [];
        return list.find(item => item.name === selectedInterface) || list[0] || null;
    }
    readonly property string rulesUnavailableText: {
        if (!firewall || firewall.rulesLoaded)
            return "";
        if (firewall.loading)
            return I18n.t("firewall.loading");
        // "Load rules" only exists with permission to change; without it the text must not ask to press it.
        if (firewall.needsAuth)
            return I18n.t(firewall.canMutate ? "firewall.authorization_required" : "firewall.authorization_unavailable");
        return I18n.t("firewall.rules_unavailable");
    }
    readonly property string subtitleText: {
        if (!firewall)
            return "";
        if (firewall.loading)
            return I18n.t("firewall.loading");
        if (firewall.busy)
            return I18n.t("firewall.working");
        if (firewall.messageKey)
            return I18n.t(firewall.messageKey, firewall.messageZone
                ? {zone: Theme.plainText(firewall.messageZone, 32)} : {});
        if (firewall.backend === "none")
            return I18n.t("firewall.none_short");
        if (firewall.available)
            return firewall.active ? I18n.t("firewall.state_active") : I18n.t("firewall.state_inactive");
        return "";
    }
    readonly property color subtitleColor: {
        if (!firewall)
            return Theme.muted;
        if (firewall.messageIsError || firewall.backend === "none")
            return Theme.statusWarn;
        if (firewall.busy || firewall.messageKey || firewall.active)
            return Theme.accent;
        return Theme.muted;
    }

    implicitWidth: 720
    implicitHeight: content.implicitHeight + 2 * Theme.spacing

    onCanMutateNowChanged: {
        if (!canMutateNow && pendingConfirmation !== null)
            pendingConfirmation = null;
    }

    Keys.forwardTo: confirming ? [confirmationCard.focusedButton] : []
    Keys.onEscapePressed: event => {
        event.accepted = confirming;
        if (event.accepted && !event.isAutoRepeat)
            cancelConfirmation();
    }

    // How many ports the port or range of a new rule holds. The ends are those the backend validates (1-65535, "-"
    // or ":"); a text that is not a valid range is never armed, so it counts as every port here (fail closed).
    function portRangeSize(action: var): int {
        const match = /^([0-9]+)(?:[-:]([0-9]+))?$/.exec(String(action.port).trim());
        if (!match)
            return 65535;
        return match[2] === undefined ? 1 : Number(match[2]) - Number(match[1]) + 1;
    }

    // Whether the port or range of a new rule holds more than widePortRangeLimit ports (#471).
    function opensWidePortRange(action: var): bool {
        return Boolean(action) && action.kind === "port" && portRangeSize(action) > widePortRangeLimit;
    }

    // Whether a change would leave a network without incoming filtering: the policy "allow" for incoming traffic
    // (ufw), or the zone "trusted" or a zone with the ACCEPT target (firewalld). They are never offered, never armed
    // and the backend refuses them too (#150, #467). A policy or a zone that is already so is shown with a warning.
    function opensEverything(action: var): bool {
        if (!action)
            return false;
        if (action.kind === "policy")
            return policyOpens(action.direction, action.policy);
        return (action.kind === "zone" || action.kind === "interface") && zoneAcceptsAll(action.zone);
    }

    // Whether the zone of a change has a target that could not be read: the backend refuses it (fail closed).
    function hasUnknownTarget(action: var): bool {
        return Boolean(action) && (action.kind === "zone" || action.kind === "interface")
            && zoneRisk(action.zone) === "unknown";
    }

    function policyOpens(direction: string, policy: string): bool {
        return direction === "incoming" && policy === "allow";
    }

    // zoneTargets is the target in execution (see zoneRisk); a target that could not be read is not known to accept.
    // A zone with the ACCEPT target that ends in an unconditional reject/drop rule (nm-shared, libvirt) does filter:
    // the backend lists it in rejectingZones only after checking the rules in execution. Until they are read (they
    // need the authorization), such a zone counts as open: fail closed.
    function zoneAcceptsAll(zone: string): bool {
        if ((((firewall && firewall.rejectingZones) || []).includes(zone)))
            return false;
        return zone === "trusted" || String(((firewall && firewall.zoneTargets) || {})[zone] || "").toUpperCase() === "ACCEPT";
    }

    // "closed" (drop, block, or target DROP/REJECT), "unknown" (the target could not be checked: no permission,
    // D-Bus failure, denial, timeout or invalid XML) or "" for a zone.
    // zoneTargets is the target in execution: with "Permanent" the saved target can be another one if the
    // configuration was not reloaded, and the risk is decided with the one in execution (the saved one is root-only
    // and reading it would need a second authorization). Documented in docs/FIREWALL.md, "Límite conocido del
    // guardado permanente".
    function zoneRisk(zone: string): string {
        const target = String(((firewall && firewall.zoneTargets) || {})[zone] || "").toUpperCase();
        if (zone === "drop" || zone === "block" || target === "DROP" || target === "%%REJECT%%")
            return "closed";
        return target === "" ? "unknown" : "";
    }

    // Whether a list of ports ("22", "20:25", "20-25", "22,80") holds the port 22. ufw writes a range with ":"
    // and several ports with ","; firewalld writes a range with "-".
    function portsInclude22(ports: string): bool {
        return ports.split(",").some(item => {
            const range = /^([0-9]+)[:-]([0-9]+)$/.exec(item);
            if (range)
                return Number(range[1]) <= 22 && 22 <= Number(range[2]);
            return /^[0-9]+$/.test(item) && Number(item) === 22;
        });
    }

    // Whether a rich rule of firewalld accepts ssh: its service, or a port (also a range) that holds 22 over tcp.
    // The quoted values are taken out first, so a log prefix cannot pass for the action.
    function richRuleAllowsSsh(text: string): bool {
        const unquoted = text.replace(/"[^"]*"/g, "\"\"");
        if (!/\baccept\b/.test(unquoted) || /\b(reject|drop|mark)\b/.test(unquoted))
            return false;
        const service = /(?:^|\s)service\s+name="([^"]*)"/.exec(text);
        if (service && service[1].toLowerCase() === "ssh")
            return true;
        const port = /(?:^|\s)port\s+port="([^"]*)"\s+protocol="([^"]*)"/.exec(text);
        return Boolean(port) && port[2].toLowerCase() === "tcp" && portsInclude22(port[1]);
    }

    // Whether the action removes the rule that lets ssh in (the ssh service, a rich rule that accepts it, or a
    // port or range of ports that holds 22/tcp), or switches that service off. The (v6) mark of a ufw rule is
    // not part of its target. The branch of the rich rules is preventive: they are listed as not removable and
    // the window has no command to remove one, so today it is never reached; it holds for the day there is one.
    function isSshRemoval(action): bool {
        if (action.kind === "toggle")
            return action.service === "ssh" && action.allowed === false;
        if (action.kind !== "remove" || !action.rule)
            return false;
        const rule = action.rule;
        if (rule.kind === "rich")
            return richRuleAllowsSsh(String(rule.target || ""));
        if (rule.action !== "allow" && rule.action !== "limit")
            return false;
        if (rule.direction !== "in" && rule.direction !== "")
            return false;
        const target = String(rule.target || "").replace(/ \(v6\)$/, "").toLowerCase();
        if (["ssh", "openssh"].includes(target))
            return true;
        const parts = target.split("/");
        if (parts.length > 2 || (parts.length === 2 && parts[1] !== "tcp"))
            return false;
        return portsInclude22(parts[0]);
    }

    // The question followed by the danger it carries, when the change has one.
    function withWarning(question: string): string {
        return [question, riskWarning].filter(Boolean).join(" ");
    }

    function policyLabel(policy: string): string {
        switch (policy) {
        case "allow": return I18n.t("firewall.policy_allow");
        case "deny": return I18n.t("firewall.policy_deny");
        case "reject": return I18n.t("firewall.policy_reject");
        case "limit": return I18n.t("firewall.policy_limit");
        case "disabled": return I18n.t("firewall.policy_disabled");
        default: return policy;
        }
    }

    function ruleKindLabel(kind: string): string {
        switch (kind) {
        case "service": return I18n.t("firewall.kind_service");
        case "port": return I18n.t("firewall.kind_port");
        case "rich": return I18n.t("firewall.kind_rich");
        case "policy": case "target": case "interface": case "source": case "protocol":
        case "forward-port": case "source-port": case "icmp-block": case "forward":
        case "masquerade": case "icmp-block-inversion": case "ingress-priority": case "egress-priority":
            return I18n.t("firewall.kind_" + kind);
        default: return I18n.t("firewall.kind_rule");
        }
    }

    function ruleActionLabel(action: string, direction: string): string {
        const dir = direction === "out" ? I18n.t("firewall.dir_out")
            : direction === "in" ? I18n.t("firewall.dir_in")
            : direction === "fwd" ? I18n.t("firewall.dir_fwd") : "";
        const verb = action === "rule" ? "" : policyLabel(action);
        return [verb, dir].filter(Boolean).join(" · ");
    }

    // Opens the form of a new rule in port mode with `port` and `protocol` typed in (the link from the
    // SELinux port labels). It only fills the fields: nothing is armed, confirmed or sent to the
    // firewall; the user reviews the zone and the exact action, and confirms it themselves.
    function prefillPort(port: string, newProtocol: string): void {
        if (!/^[1-9][0-9]{0,4}$/.test(port) || (newProtocol !== "tcp" && newProtocol !== "udp"))
            return;
        cancelConfirmation();
        currentTab = 0;
        addMode = 0;
        portText = port;
        protocol = newProtocol;
        editorOpen = true;
    }

    function submitPort(): void {
        if (!rulesEditable || !portValid)
            return;
        // The port is trimmed once: the action, its preview and its label all carry the same text.
        const port = portText.trim();
        armConfirmation({kind: "port", port: port, protocol: protocol, label: port + "/" + protocol});
    }

    Connections {
        target: view.firewall
        ignoreUnknownSignals: true
        function onPortAdded(port, protocol) {
            if (view.portText.trim() === port && view.protocol === protocol)
                view.portText = "";
        }
    }

    function armConfirmation(action: var): void {
        if (!readyToMutate || !action || opensEverything(action) || hasUnknownTarget(action))
            return;
        const active = view.Window.activeFocusItem;
        focusWasInside = Boolean(active) && isAncestor(view, active);
        focusOrigin = focusWasInside ? active : null;
        watchingFocus = false;
        acknowledgedRisk = "";
        pendingConfirmation = Object.assign({permanent: false}, action);
    }

    // What had the keyboard when the confirmation opened (it may be destroyed before it closes).
    property Item focusOrigin: null
    property bool focusWasInside: false
    // What restoreFocus gave the keyboard to: the refresh after the change may still destroy it.
    property Item focusRestored: null
    property bool watchingFocus: false
    readonly property Item focusedItem: view.Window.activeFocusItem
    onFocusedItemChanged: if (watchingFocus) keepFocusLater.start()
    onVisibleChanged: if (!visible) watchingFocus = false
    onConfirmingChanged: if (!confirming) {
        acknowledgedRisk = "";
        restoreFocusLater.start();
    }

    function isAncestor(ancestor: var, item: var): bool {
        for (let current = item; current; current = current.parent) {
            if (current === ancestor)
                return true;
        }
        return false;
    }

    // Closing the confirmation hides the button that had the keyboard: give it back to what asked, or
    // to the reload button if that is gone, so Tab goes on from there. Nothing moves if no control of
    // this view had it, or if the user is already somewhere else (another page or the sidebar).
    function restoreFocus(): void {
        if (confirming || !visible || !focusWasInside)
            return;
        const active = view.Window.activeFocusItem;
        if (active && !isAncestor(view, active) && !isAncestor(active, view))
            return;
        // A row already replaced by a refresh may not be destroyed yet, but taken out it is not visible.
        const target = focusOrigin && focusOrigin.visible ? focusOrigin : reloadButton;
        target.forceActiveFocus(Qt.TabFocusReason);
        focusRestored = target;
        watchingFocus = true;
    }

    // A refresh builds the lists again. If that takes away what restoreFocus chose, the keyboard falls
    // back to an ancestor of this view: give it to the reload button. Anywhere else, the user moved it.
    function keepFocus(): void {
        const active = view.Window.activeFocusItem;
        if (!watchingFocus || confirming || !visible || !active || active === focusRestored)
            return;
        watchingFocus = false;
        if (isAncestor(active, view))
            reloadButton.forceActiveFocus(Qt.TabFocusReason);
    }

    function cancelConfirmation(): void {
        pendingConfirmation = null;
    }

    // The exact command or D-Bus call is requested only when a confirmation opens
    // or its duration changes, never at startup, and nothing runs until confirmed.
    onPendingConfirmationChanged: {
        if (!firewall)
            return;
        if (pendingConfirmation === null)
            firewall.clearPreview();
        else
            firewall.requestPreview(pendingConfirmation);
    }

    // True only when the service would run, for this action, the very arguments it previewed,
    // on the same backend and zone the preview was built for.
    function previewMatchesAction(action: var): bool {
        if (!firewall || !action)
            return false;
        const args = firewall.actionArgs(action);
        return Array.isArray(args) && args.length > 0 && Array.isArray(firewall.previewArgs)
            && firewall.previewBackend === firewall.backend && firewall.previewZone === firewall.zone
            && JSON.stringify(args) === JSON.stringify(firewall.previewArgs);
    }

    function confirmPending(): void {
        if (!canConfirmPending || !previewReady)
            return;
        // Run exactly what was previewed: if the arguments of the action to run are not
        // those of the preview on screen, nothing runs and the preview is requested again.
        if (!previewMatchesAction(pendingConfirmation)) {
            firewall.requestPreview(pendingConfirmation);
            return;
        }
        const action = pendingConfirmation;
        pendingConfirmation = null;
        if (action.kind === "save-permanent")
            firewall.savePermanent();
        else if (action.kind === "policy")
            firewall.setPolicy(action.direction, action.policy);
        else if (action.kind === "remove")
            firewall.removeRule(action.rule, action.permanent);
        else if (action.kind === "zone")
            firewall.setZone(action.zone);
        else if (action.kind === "interface")
            firewall.setInterfaceZone(action.name, action.zone, action.permanent);
        else if (action.kind === "port")
            firewall.addPort(action.port, action.protocol, action.permanent);
        else if (action.kind === "service")
            firewall.addService(action.service, action.permanent);
        else if (action.kind === "toggle")
            firewall.toggleService(action.service, action.allowed, action.permanent);
        else if (action.kind === "activate")
            firewall.activate();
    }

    component Card: SecurityCard {}

    component SectionHeading: Text {
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.labelFontSize
        font.bold: true
        font.capitalization: Font.AllUppercase
        Accessible.role: Accessible.Heading
        Accessible.name: text
    }

    component PolicyRow: Item {
        id: policyRow
        required property string heading
        required property string direction
        required property string currentPolicy

        implicitHeight: Math.max(policyLabelText.implicitHeight, policyButtons.implicitHeight)

        Text {
            id: policyLabelText
            anchors.left: parent.left
            anchors.verticalCenter: parent.verticalCenter
            width: Math.min(implicitWidth, parent.width * 0.38)
            text: Theme.plainText(policyRow.heading, 48)
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
        }

        Row {
            id: policyButtons
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            spacing: Theme.menuRowSpacing / 2
            Accessible.role: Accessible.Grouping
            Accessible.name: Theme.plainText(policyRow.heading, 48)

            Repeater {
                model: ["allow", "deny", "reject"]
                IconButton {
                    id: policyButton
                    required property string modelData
                    objectName: "firewallPolicy_" + policyRow.direction + "_" + modelData
                    label: view.policyLabel(modelData)
                    // Both rows have the same three words: the name says which traffic.
                    description: Theme.plainText(policyRow.heading, 48) + ": " + label
                    labelFontSize: Theme.labelFontSize
                    highlighted: policyRow.currentPolicy === modelData
                    color: highlighted ? Theme.accentGlass : Theme.surfaceGlass
                    interactive: view.readyToMutate && policyRow.currentPolicy !== modelData
                    checkable: true
                    checked: highlighted
                    groupChoice: true
                    // Allowing all incoming traffic is never offered (#467); it shows only when it is already set.
                    visible: !view.policyOpens(policyRow.direction, modelData) || policyRow.currentPolicy === modelData
                    Accessible.role: Accessible.RadioButton
                    onClicked: if (policyButton.interactive) {
                        view.armConfirmation({
                            kind: "policy",
                            direction: policyRow.direction,
                            policy: policyButton.modelData
                        });
                    }
                }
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

        // The changes below wait while another service of the window holds an authorization prompt.
        AuthorizationNotice {
            id: pageNotice
            width: parent.width
            waiting: view.permissiveBusy || view.windowWorking
        }

        // Header: icon, title, backend tag, status line, and action buttons.
        Item {
            width: parent.width
            implicitHeight: Math.max(headerTitles.implicitHeight, headerActions.implicitHeight)

            Row {
                id: headerTitles
                anchors.left: parent.left
                anchors.right: headerActions.left
                anchors.rightMargin: Theme.spacing
                anchors.verticalCenter: parent.verticalCenter
                spacing: Theme.spacing

                IconGlyph {
                    id: leadIcon
                    anchors.verticalCenter: parent.verticalCenter
                    slotSize: Theme.menuDetailHeight
                    inkSize: Math.round(slotSize * 0.65)
                    text: Icons.glyph("firewall")
                    color: view.firewall && view.firewall.active ? Theme.accent : Theme.muted
                }

                Column {
                    width: Math.max(0, parent.width - leadIcon.implicitWidth - parent.spacing)
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 2

                    Row {
                        width: parent.width
                        spacing: Theme.spacing

                        Text {
                            id: titleHeading
                            width: parent.width
                            wrapMode: Text.Wrap
                            text: I18n.t("firewall.security_title")
                            textFormat: Text.PlainText
                            Accessible.role: Accessible.Heading
                            Accessible.name: text
                            color: Theme.text
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.bodyFontSize + 5
                            font.bold: true
                        }

                    }

                    Text {
                        width: parent.width
                        text: view.subtitleText
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        color: view.subtitleColor
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.labelFontSize
                        Accessible.role: Accessible.StaticText
                        Accessible.name: text
                    }

                    Text {
                        objectName: "firewallFailureDetail"
                        width: parent.width
                        visible: Boolean(view.firewall && view.firewall.messageIsError && !view.firewall.busy
                                         && (view.firewall.causeKey || view.firewall.detail))
                        text: view.firewall ? [view.firewall.causeKey ? I18n.t(view.firewall.causeKey) : "",
                                               Theme.plainText(view.firewall.detail, 140)]
                                                  .filter(line => line).join("\n") : ""
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.labelFontSize
                        Accessible.role: Accessible.StaticText
                        Accessible.name: text
                    }
                }
            }

            Row {
                id: headerActions
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                spacing: Theme.menuRowSpacing

                IconButton {
                    id: reloadButton
                    objectName: "firewallReload"
                    icon: Icons.glyph("update")
                    label: I18n.t("firewall.reload")
                    interactive: Boolean(view.firewall && !view.firewall.busy)
                    color: Theme.surfaceGlass
                    onClicked: {
                        if (view.currentTab >= 2) {
                            view.activityPending = true;
                            view.loadActivity();
                        } else {
                            view.firewall.refresh();
                        }
                    }
                }
                IconButton {
                    id: closeButton
                    objectName: "firewallClose"
                    visible: !view.windowHasClose
                    icon: Icons.glyph("discard")
                    label: I18n.t("firewall.close")
                    color: Theme.surfaceGlass
                    onClicked: view.closeRequested()
                }
            }
        }

        // Runtime status; the backend remains the authority.
        Card {
            width: parent.width
            visible: Boolean(view.firewall && view.firewall.available)
            implicitHeight: statusColumn.implicitHeight + 2 * Theme.spacing

            Column {
                id: statusColumn
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: Theme.spacing
                spacing: Theme.spacing

                SectionHeading {
                    width: parent.width
                    text: I18n.t("firewall.engine", {backend: view.firewall ? view.firewall.backend : ""})
                }

                Row {
                    width: parent.width
                    spacing: Theme.spacing
                    IconGlyph {
                        id: statusShield
                        anchors.verticalCenter: parent.verticalCenter
                        slotSize: Theme.menuDetailHeight * 1.5
                        inkSize: Math.round(slotSize * 0.65)
                        text: Icons.glyph("firewall")
                        color: view.firewall && view.firewall.active ? Theme.statusGood : Theme.statusWarn
                    }
                    ListRow {
                        id: statusRow
                        objectName: "firewallStatusRow"
                        width: parent.width - statusShield.implicitWidth - parent.spacing
                        anchors.verticalCenter: parent.verticalCenter
                        icon: ""
                        label: view.firewall && view.firewall.active ? I18n.t("firewall.state_active") : I18n.t("firewall.state_inactive")
                        labelColor: view.firewall && view.firewall.active ? Theme.statusGood : Theme.statusWarn
                        detail: view.firewall && view.firewall.active ? I18n.t("firewall.badge_active") : I18n.t("firewall.badge_inactive")
                        accessibleDescription: detail
                    }
                }

                Text {
                    objectName: "firewallBootState"
                    width: parent.width
                    visible: Boolean(view.firewall && view.firewall.bootState)
                    text: view.bootWarning || I18n.t("firewall.boot_enabled")
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    color: view.bootWarning ? Theme.statusWarn : Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                }

                Text {
                    width: parent.width
                    visible: Boolean(view.firewall && !view.firewall.canMutate && !view.firewall.busy)
                    text: I18n.t("firewall.pkexec_missing")
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    color: Theme.statusWarn
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                }

                Text {
                    width: parent.width
                    visible: Boolean(view.firewall && view.firewall.messageKey === "firewall.polkit_agent_missing")
                    text: I18n.t("firewall.polkit_agent_missing")
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    color: Theme.statusWarn
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                }

                IconButton {
                    visible: Boolean(view.firewall && view.firewall.canOpenTerminal
                        && view.firewall.authRetry && view.firewall.authRetry.length)
                    label: I18n.t("firewall.auth_terminal")
                    interactive: view.readyToMutate
                    onClicked: if (interactive) view.firewall.retryInTerminal()
                }

            }
        }

        // Confirmation prompt of every change: it shows the exact command or call before it runs.
        CommandConfirmationCard {
            id: confirmationCard
            objectName: "firewallConfirmation"
            summaryObjectName: "firewallConfirmationText"
            buttonsObjectName: "firewallConfirmationButtons"
            width: parent.width
            visible: view.confirming
            summary: view.confirmationText
            steps: view.firewall && view.firewall.previewSteps ? view.firewall.previewSteps : []
            loading: Boolean(view.firewall && view.firewall.previewLoading)
            unavailable: Boolean(view.firewall && view.firewall.previewFailed)
            active: view.confirming
            extraStop: riskAcknowledge
            canConfirm: view.canConfirmPending
            onCanceled: view.cancelConfirmation()
            onConfirmed: view.confirmPending()

            Flow {
                width: parent.width
                spacing: Theme.menuRowSpacing
                visible: Boolean(view.firewall && view.firewall.backend === "firewalld"
                    && view.pendingConfirmation
                    && ["port", "service", "toggle", "remove", "interface"].includes(view.pendingConfirmation.kind))
                Accessible.role: Accessible.Grouping
                Accessible.name: I18n.t("firewall.duration")
                Repeater {
                    model: ["firewall.until_restart", "firewall.per_rule_permanent"]
                    IconButton {
                        required property string modelData
                        required property int index
                        label: I18n.t(modelData)
                        highlighted: Boolean(view.pendingConfirmation && view.pendingConfirmation.permanent) === (index === 1)
                        checkable: true
                        checked: highlighted
                        groupChoice: true
                        interactive: view.canMutateNow && (index === 0 || view.firewall.canSavePermanent !== false)
                        onClicked: if (interactive) view.pendingConfirmation = Object.assign({}, view.pendingConfirmation, {permanent: index === 1})
                    }
                }
            }

            // Reinforced confirmation: Confirm stays disabled until this is ticked.
            IconButton {
                id: riskAcknowledge
                objectName: "firewallRiskAcknowledge"
                visible: view.riskKey !== ""
                // In the keyboard cycle of the buttons: Tab goes on to Cancel, Shift+Tab back to Confirm.
                KeyNavigation.tab: confirmationCard.cancelItem
                KeyNavigation.backtab: confirmationCard.confirmItem
                KeyNavigation.down: confirmationCard.cancelItem
                icon: Icons.glyph(view.riskAcknowledged ? "checkbox-on" : "checkbox-off")
                label: I18n.t("firewall.risk_acknowledge")
                highlighted: view.riskAcknowledged
                checkable: true
                checked: view.riskAcknowledged
                // Holding Space or Enter must not tick and untick it again and again.
                ignoreAutoRepeat: true
                interactive: view.canMutateNow
                onClicked: if (interactive) view.acknowledgedRisk = view.riskAcknowledged ? "" : view.riskKey
            }

            Text {
                width: parent.width
                visible: Boolean(view.pendingConfirmation && view.pendingConfirmation.kind === "interface")
                text: I18n.t("firewall.interface_duration")
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.muted
                font { family: Theme.fontFamily; pixelSize: Theme.labelFontSize }
            }
        }

        // Missing backend notice (never installs anything automatically).
        MissingPackageCard {
            objectName: "firewallMissingBackend"
            width: parent.width
            visible: Boolean(view.firewall && view.firewall.backend === "none")
            title: I18n.t("firewall.none_title")
            description: I18n.t("firewall.none_description")
            command: view.firewall ? view.firewall.installHint : ""
            canOpenTerminal: Boolean(view.firewall && view.firewall.canOpenTerminal)
            terminalBlocked: view.terminalBlocked
            pageNoticeShown: pageNotice.visible
            onOpenTerminalRequested: if (!view.terminalBlocked) view.firewall.openTerminal()
        }

        Row {
            width: parent.width
            visible: Boolean(view.firewall && view.firewall.available)
            spacing: Theme.spacing
            Repeater {
                model: ["incoming", "outgoing"]
                Card {
                    required property string modelData
                    width: (content.width - Theme.spacing) / 2
                    implicitHeight: summary.implicitHeight + 2 * Theme.spacing
                    Column {
                        id: summary
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: Theme.spacing }
                        spacing: Theme.menuRowSpacing
                        SectionHeading {
                            width: parent.width
                            text: I18n.t("firewall.summary_" + modelData)
                        }
                        Text {
                            width: parent.width
                            objectName: "firewallPolicy_" + modelData
                            text: view.rulesUnavailableText || (view.firewall ? view.policyLabel(view.firewall[modelData] || "") || I18n.t("firewall.policy_unknown") : "")
                            textFormat: Text.PlainText
                            wrapMode: Text.WordWrap
                            color: Theme.text
                            font { family: Theme.fontFamily; pixelSize: Theme.bodyFontSize; bold: true }
                        }
                    }
                }
            }
        }

        // Prompt to authorize listing rules when rootless read cannot access them (e.g. UFW).
        // It sits under the Incoming/Outgoing boxes that ask for it, so it is seen without scrolling.
        Card {
            objectName: "firewallAuthPrompt"
            width: parent.width
            visible: Boolean(view.firewall && view.firewall.available && view.firewall.needsAuth)
            implicitHeight: authColumn.implicitHeight + 2 * Theme.spacing

            Column {
                id: authColumn
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: Theme.spacing }
                spacing: Theme.menuRowSpacing

                Text {
                    width: parent.width
                    text: I18n.t(view.firewall && view.firewall.canMutate ? "firewall.rules_auth_hint" : "firewall.rules_auth_hint_unavailable")
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                }

                IconButton {
                    objectName: "firewallLoadRules"
                    icon: Icons.glyph("locked")
                    label: I18n.t("firewall.load_rules")
                    visible: Boolean(view.firewall && view.firewall.canMutate)
                    interactive: view.readyToMutate
                    highlighted: interactive
                    color: highlighted ? Theme.accentGlass : Theme.surfaceGlass
                    onClicked: if (interactive) view.firewall.refreshPrivileged()
                }
            }
        }

        Flow {
            objectName: "firewallTabs"
            width: parent.width
            spacing: Theme.menuRowSpacing
            Accessible.role: Accessible.PageTabList
            Accessible.name: I18n.t("firewall.tabs")
            Repeater {
                model: ["rules", "zones", "connections", "logs"]
                IconButton {
                    required property string modelData
                    required property int index
                    objectName: "firewallTab_" + modelData
                    label: I18n.t("firewall.tab_" + modelData)
                    highlighted: view.currentTab === index
                    checkable: true
                    checked: highlighted
                    groupChoice: true
                    Accessible.role: Accessible.PageTab
                    onClicked: view.currentTab = index
                }
            }
        }

        Card {
            width: parent.width
            visible: view.currentTab === 1 && Boolean(view.firewall && view.firewall.available)
            implicitHeight: zoneColumn.implicitHeight + 2 * Theme.spacing
            Column {
                id: zoneColumn
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: Theme.spacing }
                spacing: Theme.spacing
                // What is already set and leaves the computer without incoming filtering: it is shown, never offered.
                Text {
                    objectName: "firewallOpenState"
                    width: parent.width
                    visible: view.openStateWarnings.length > 0
                    text: view.openStateWarnings.join("\n")
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    color: Theme.statusWarn
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                }

                // UFW default incoming / outgoing policies.
                Column {
                    width: parent.width
                    visible: Boolean(view.firewall && view.firewall.backend === "ufw")
                    spacing: Theme.menuRowSpacing

                    SectionHeading {
                        width: parent.width
                        text: I18n.t("firewall.section_policy")
                    }

                    PolicyRow {
                        width: parent.width
                        heading: I18n.t("firewall.policy_incoming")
                        direction: "incoming"
                        currentPolicy: view.firewall ? view.firewall.incoming : ""
                    }

                    PolicyRow {
                        width: parent.width
                        heading: I18n.t("firewall.policy_outgoing")
                        direction: "outgoing"
                        currentPolicy: view.firewall ? view.firewall.outgoing : ""
                    }
                }

                // firewalld zone selector.
                Column {
                    width: parent.width
                    visible: Boolean(view.firewall && view.firewall.backend === "firewalld"
                        && view.firewall.active && view.firewall.zones.length > 0)
                    spacing: Theme.menuRowSpacing

                    SectionHeading {
                        width: parent.width
                        text: I18n.t("firewall.zone")
                    }

                    Flow {
                        width: parent.width
                        spacing: Theme.menuRowSpacing
                        Accessible.role: Accessible.Grouping
                        Accessible.name: I18n.t("firewall.zone")

                        Repeater {
                            model: view.firewall ? view.firewall.zones : []
                            IconButton {
                                required property string modelData
                                // A zone that accepts everything is never offered (#467); it shows only as the current one.
                                visible: !view.zoneAcceptsAll(modelData) || view.firewall.zone === modelData
                                label: Theme.plainText(modelData, 32)
                                labelFontSize: Theme.labelFontSize
                                highlighted: view.firewall && view.firewall.zone === modelData
                                checkable: true
                                checked: highlighted
                                groupChoice: true
                                color: highlighted ? Theme.accentGlass : Theme.surfaceGlass
                                // A zone whose target could not be read is not chosen either (see unknownTargetZones).
                                interactive: view.readyToMutate && view.firewall.canSetZone !== false && !highlighted
                                    && view.zoneRisk(modelData) !== "unknown"
                                onClicked: view.armConfirmation({kind: "zone", zone: modelData})
                            }
                        }
                    }

                    Text {
                        width: parent.width
                        visible: view.unknownTargetNotice !== ""
                        text: view.unknownTargetNotice
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        color: Theme.muted
                        font { family: Theme.fontFamily; pixelSize: Theme.labelFontSize }
                    }
                }

                // Zone of each network interface (firewalld).
                Column {
                    width: parent.width
                    visible: Boolean(view.firewall && view.firewall.backend === "firewalld"
                        && view.firewall.active && view.currentInterface)
                    spacing: Theme.menuRowSpacing

                    SectionHeading {
                        width: parent.width
                        text: I18n.t("firewall.interfaces")
                    }

                    Text {
                        width: parent.width
                        text: I18n.t("firewall.interface_hint")
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        color: Theme.muted
                        font { family: Theme.fontFamily; pixelSize: Theme.labelFontSize }
                    }

                    Flow {
                        width: parent.width
                        spacing: Theme.menuRowSpacing
                        Accessible.role: Accessible.Grouping
                        Accessible.name: I18n.t("firewall.interfaces")

                        Repeater {
                            model: (view.firewall && view.firewall.interfaces) || []
                            IconButton {
                                required property var modelData
                                objectName: "firewallInterface_" + modelData.name
                                label: Theme.plainText(modelData.name, 32)
                                labelFontSize: Theme.labelFontSize
                                highlighted: Boolean(view.currentInterface && view.currentInterface.name === modelData.name)
                                checkable: true
                                checked: highlighted
                                groupChoice: true
                                color: highlighted ? Theme.accentGlass : Theme.surfaceGlass
                                onClicked: view.selectedInterface = modelData.name
                            }
                        }
                    }

                    Text {
                        objectName: "firewallInterfaceState"
                        width: parent.width
                        text: view.currentInterface ? I18n.t(!view.currentInterface.zone ? "firewall.interface_unknown"
                            : view.currentInterface.assigned ? "firewall.interface_assigned" : "firewall.interface_default",
                            {name: view.currentInterface.name, zone: view.currentInterface.zone}) : ""
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        color: Theme.text
                        font { family: Theme.fontFamily; pixelSize: Theme.bodyFontSize }
                    }

                    Flow {
                        width: parent.width
                        spacing: Theme.menuRowSpacing
                        Accessible.role: Accessible.Grouping
                        Accessible.name: view.currentInterface
                            ? I18n.t("firewall.interface_zone", {name: view.currentInterface.name}) : ""

                        Repeater {
                            model: view.currentInterface ? view.firewall.zones : []
                            IconButton {
                                required property string modelData
                                objectName: "firewallInterfaceZone_" + modelData
                                // A zone that accepts everything is never offered (#467); it shows only as the current one.
                                visible: !view.zoneAcceptsAll(modelData)
                                    || Boolean(view.currentInterface && view.currentInterface.zone === modelData)
                                label: Theme.plainText(modelData, 32)
                                description: view.currentInterface ? I18n.t("firewall.interface_assign",
                                    {name: view.currentInterface.name, zone: modelData}) : ""
                                accessibleNameLimit: 256
                                labelFontSize: Theme.labelFontSize
                                highlighted: Boolean(view.currentInterface && view.currentInterface.zone === modelData)
                                checkable: true
                                checked: highlighted
                                groupChoice: true
                                color: highlighted ? Theme.accentGlass : Theme.surfaceGlass
                                // The current zone stays available: after a partial change it
                                // is the only way to retry saving it from here.
                                interactive: view.readyToMutate && view.firewall.canSetZone !== false
                                    && !view.zoneAcceptsAll(modelData) && view.zoneRisk(modelData) !== "unknown"
                                onClicked: if (interactive && view.currentInterface) view.armConfirmation(
                                    {kind: "interface", name: view.currentInterface.name, zone: modelData})
                            }
                        }
                    }
                    // The notice of the zones whose target is unknown is shown once, under the default zone.
                }
            }
        }

        Card {
            width: parent.width
            visible: view.currentTab >= 2
            implicitHeight: activityColumn.implicitHeight + 2 * Theme.spacing
            Column {
                id: activityColumn
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: Theme.spacing }
                spacing: Theme.menuRowSpacing
                readonly property var rows: !view.firewall ? [] : view.currentTab === 2
                    ? view.firewall.connections : view.firewall.logs
                readonly property string messageKey: !view.firewall ? "" : view.currentTab === 2
                    ? view.firewall.connectionsMessageKey : view.firewall.logsMessageKey
                Text {
                    width: parent.width
                    text: I18n.t("firewall.activity_hint")
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    color: Theme.muted
                    font { family: Theme.fontFamily; pixelSize: Theme.bodyFontSize }
                }
                Text {
                    width: parent.width
                    visible: activityColumn.messageKey !== "" || activityColumn.rows.length === 0
                    text: I18n.t(activityColumn.messageKey || (view.firewall && view.firewall.busy
                        ? "firewall.loading" : view.currentTab === 2 ? "firewall.connections_empty" : "firewall.logs_empty"))
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    color: Theme.muted
                    font { family: Theme.fontFamily; pixelSize: Theme.bodyFontSize }
                }
                Text {
                    objectName: "firewallConnectionsTruncated"
                    width: parent.width
                    visible: view.currentTab === 2 && Boolean(view.firewall && view.firewall.connectionsTruncated)
                    text: I18n.t("firewall.connections_truncated")
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    color: Theme.muted
                    font { family: Theme.fontFamily; pixelSize: Theme.bodyFontSize }
                }
                Flickable {
                    id: activityList
                    objectName: "firewallActivityList"
                    width: parent.width
                    height: Math.min(view.activityMaxHeight, activityRows.implicitHeight)
                    contentWidth: width
                    contentHeight: activityRows.implicitHeight
                    clip: true
                    boundsBehavior: Flickable.StopAtBounds
                    flickableDirection: Flickable.VerticalFlick
                    // The rows have no controls: without this the keyboard could not scroll them.
                    activeFocusOnTab: contentHeight > height
                    Accessible.role: Accessible.List
                    Accessible.name: I18n.t(view.currentTab === 2 ? "firewall.tab_connections" : "firewall.tab_logs")
                    Keys.onUpPressed: scrollBy(-Theme.rowHeight)
                    Keys.onDownPressed: scrollBy(Theme.rowHeight)
                    Keys.onPressed: event => {
                        const steps = {[Qt.Key_PageUp]: -height, [Qt.Key_PageDown]: height,
                            [Qt.Key_Home]: -contentHeight, [Qt.Key_End]: contentHeight};
                        if (steps[event.key] === undefined)
                            return;
                        scrollBy(steps[event.key]);
                        event.accepted = true;
                    }

                    function scrollBy(delta: real): void {
                        contentY = Math.max(0, Math.min(contentHeight - height, contentY + delta));
                    }

                    Rectangle {
                        parent: activityList
                        anchors.fill: parent
                        visible: activityList.activeFocus
                        color: Theme.clear
                        border.width: Math.max(1, Theme.borderWidth)
                        border.color: Theme.accent
                    }
                    Column {
                        id: activityRows
                        objectName: "firewallActivityRows"
                        width: parent.width
                        spacing: Theme.menuRowSpacing
                        Repeater {
                            model: activityColumn.rows
                            Text {
                                required property var modelData
                                width: activityRows.width
                                text: view.currentTab === 2
                                    ? [modelData.protocol, modelData.state, modelData.local, "→", modelData.peer, modelData.process].join("  ")
                                    : modelData
                                textFormat: Text.PlainText
                                wrapMode: Text.WrapAnywhere
                                color: Theme.text
                                font { family: Theme.fontFamily; pixelSize: Theme.bodyFontSize }
                                Accessible.role: Accessible.ListItem
                                Accessible.name: text
                            }
                        }
                    }
                }
            }
        }

        Card {
            width: parent.width
            visible: view.currentTab === 0 && Boolean(view.firewall && view.firewall.available)
            implicitHeight: serviceColumn.implicitHeight + 2 * Theme.spacing
            Column {
                id: serviceColumn
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: Theme.spacing }
                spacing: Theme.menuRowSpacing
                Item {
                    width: parent.width
                    implicitHeight: Math.max(newRule.implicitHeight, inboundHeading.implicitHeight)
                    SectionHeading {
                        id: inboundHeading
                        anchors { left: parent.left; right: newRule.left; rightMargin: Theme.spacing; verticalCenter: parent.verticalCenter }
                        text: I18n.t("firewall.inbound_rules")
                    }
                    IconButton {
                        id: newRule
                        objectName: "firewallNewRule"
                        anchors.right: parent.right
                        label: I18n.t("firewall.new_rule")
                        highlighted: view.editorOpen
                        checkable: true
                        checked: view.editorOpen
                        onClicked: view.editorOpen = !view.editorOpen
                    }
                }
                // Add port / range or common service card.
                Card {
                    width: parent.width
                    visible: view.currentTab === 0 && view.editorOpen && Boolean(view.firewall && view.firewall.available)
                    implicitHeight: addColumn.implicitHeight + 2 * Theme.spacing

                    Column {
                        id: addColumn
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.top: parent.top
                        anchors.margins: Theme.spacing
                        spacing: Theme.spacing

                        SectionHeading {
                            width: parent.width
                            text: I18n.t("firewall.section_add")
                        }

                        Text {
                            width: parent.width
                            visible: Boolean(view.firewall && !view.firewall.active && !view.firewall.loading)
                            text: I18n.t("firewall.activate_to_edit")
                            textFormat: Text.PlainText
                            wrapMode: Text.WordWrap
                            color: Theme.muted
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.labelFontSize
                        }

                        IconButton {
                            objectName: "firewallActivate"
                            visible: Boolean(view.firewall && !view.firewall.active && view.firewall.canMutate && !view.firewall.loading)
                            label: I18n.t("firewall.activate")
                            interactive: view.readyToMutate && view.firewall.canSetEnabled !== false
                            highlighted: interactive
                            onClicked: if (interactive && view.firewall.canSetEnabled !== false) view.armConfirmation({kind: "activate"})
                        }

                        Column {
                            width: parent.width
                            spacing: Theme.menuRowSpacing
                            visible: Boolean(view.firewall && view.firewall.active && view.firewall.canMutate)

                        Row {
                            width: parent.width
                            spacing: Theme.menuRowSpacing
                            Accessible.role: Accessible.Grouping
                            Accessible.name: I18n.t("firewall.rule_mode")

                            IconButton {
                                label: I18n.t("firewall.mode_port")
                                labelFontSize: Theme.labelFontSize
                                highlighted: view.addMode === 0
                                checkable: true
                                checked: highlighted
                                groupChoice: true
                                color: highlighted ? Theme.accentGlass : Theme.surfaceGlass
                                onClicked: view.addMode = 0
                            }
                            IconButton {
                                label: I18n.t("firewall.mode_service")
                                labelFontSize: Theme.labelFontSize
                                highlighted: view.addMode === 1
                                checkable: true
                                checked: highlighted
                                groupChoice: true
                                color: highlighted ? Theme.accentGlass : Theme.surfaceGlass
                                onClicked: view.addMode = 1
                            }
                        }

                        // Port or range form.
                        Column {
                            width: parent.width
                            visible: view.addMode === 0
                            spacing: Theme.menuRowSpacing

                            Row {
                                width: parent.width
                                spacing: Theme.menuRowSpacing

                                ThemedField {
                                    id: portField
                                    objectName: "firewallPortField"
                                    width: Math.max(140, parent.width - protoRow.implicitWidth - addPortButton.implicitWidth - 2 * parent.spacing)
                                    text: view.portText
                                    placeholder: I18n.t("firewall.port_placeholder")
                                    maximumLength: 15
                                    invalid: view.portText.trim() !== "" && !view.portValid
                                    description: invalid ? I18n.t("firewall.port_invalid") : ""
                                    onEdited: value => view.portText = value
                                    onAccepted: view.submitPort()
                                }

                                Row {
                                    id: protoRow
                                    spacing: Theme.menuRowSpacing / 2
                                    Accessible.role: Accessible.Grouping
                                    Accessible.name: I18n.t("firewall.protocol")

                                    Repeater {
                                        model: ["tcp", "udp"]
                                        IconButton {
                                            required property string modelData
                                            label: modelData.toUpperCase()
                                            labelFontSize: Theme.labelFontSize
                                            highlighted: view.protocol === modelData
                                            checkable: true
                                            checked: highlighted
                                            groupChoice: true
                                            color: highlighted ? Theme.accentGlass : Theme.surfaceGlass
                                            onClicked: view.protocol = modelData
                                        }
                                    }
                                }

                                IconButton {
                                    id: addPortButton
                                    objectName: "firewallAddPort"
                                    icon: Icons.glyph("install")
                                    label: I18n.t("firewall.open_port")
                                    interactive: view.rulesEditable && view.portValid
                                    highlighted: interactive
                                    color: highlighted ? Theme.accentGlass : Theme.surfaceGlass
                                    onClicked: view.submitPort()
                                }
                            }

                            Text {
                                width: parent.width
                                visible: view.portText.trim() !== "" && !view.portValid
                                text: I18n.t("firewall.port_invalid")
                                textFormat: Text.PlainText
                                wrapMode: Text.WordWrap
                                color: Theme.statusWarn
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.labelFontSize
                            }
                        }

                        // Common services selector.
                        Column {
                            width: parent.width
                            visible: view.addMode === 1
                            spacing: Theme.menuRowSpacing

                            Flow {
                                width: parent.width
                                spacing: Theme.menuRowSpacing
                                Accessible.role: Accessible.Grouping
                                Accessible.name: I18n.t("firewall.mode_service")

                                Repeater {
                                    model: view.firewall ? view.firewall.commonServices : []
                                    IconButton {
                                        required property var modelData
                                        label: Theme.plainText(modelData.label + " (" + modelData.port + ")", 80)
                                        labelFontSize: Theme.labelFontSize
                                        highlighted: view.selectedService === modelData.id
                                        checkable: true
                                        checked: highlighted
                                        groupChoice: true
                                        color: highlighted ? Theme.accentGlass : Theme.surfaceGlass
                                        onClicked: view.selectedService = modelData.id
                                    }
                                }
                            }

                            IconButton {
                                objectName: "firewallAddService"
                                icon: Icons.glyph("install")
                                label: I18n.t("firewall.open_service")
                                interactive: view.rulesEditable && view.selectedService !== ""
                                highlighted: interactive
                                color: highlighted ? Theme.accentGlass : Theme.surfaceGlass
                                onClicked: if (interactive) view.armConfirmation({kind: "service", service: view.selectedService, label: view.selectedService})
                            }
                        }
                        }
                    }
                }

                Text {
                    objectName: "firewallRulesIncomplete"
                    width: parent.width
                    visible: Boolean(view.firewall && view.firewall.rulesIncomplete)
                    text: I18n.t("firewall.rules_incomplete")
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    color: Theme.statusWarn
                    font { family: Theme.fontFamily; pixelSize: Theme.labelFontSize }
                }
                Text {
                    width: parent.width
                    text: I18n.t("firewall.runtime_hint")
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    color: Theme.muted
                    font { family: Theme.fontFamily; pixelSize: Theme.labelFontSize }
                }
                Text {
                    width: parent.width
                    visible: Boolean(view.firewall && view.firewall.ruleZones && view.firewall.ruleZones.length > 1)
                    text: I18n.t("firewall.rule_zone")
                    textFormat: Text.PlainText
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                }

                Flow {
                    width: parent.width
                    spacing: Theme.menuRowSpacing
                    visible: Boolean(view.firewall && view.firewall.ruleZones && view.firewall.ruleZones.length > 1)
                    Accessible.role: Accessible.Grouping
                    Accessible.name: I18n.t("firewall.rule_zone")
                    Repeater {
                        model: view.firewall ? view.firewall.ruleZones || [] : []
                        IconButton {
                            required property string modelData
                            label: Theme.plainText(modelData, 64)
                            highlighted: view.firewall.ruleZone === modelData
                            checkable: true
                            checked: highlighted
                            groupChoice: true
                            interactive: view.rulesEditable && !highlighted
                            onClicked: view.firewall.ruleZone = modelData
                        }
                    }
                }

                Text {
                    width: parent.width
                    visible: Boolean(view.firewall && view.firewall.backend === "firewalld")
                    text: I18n.t(view.firewall && view.firewall.permanentLoaded ? "firewall.persistence_hint" : "firewall.permanent_unavailable")
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                }

                IconButton {
                    visible: Boolean(view.firewall && view.firewall.backend === "firewalld" && view.firewall.active)
                    icon: Icons.glyph("apply")
                    label: I18n.t("firewall.save_permanent")
                    // Saving writes what runs now: not while a zone in use accepts everything (openStateWarnings tells it).
                    interactive: view.readyToMutate && view.firewall.canSavePermanent !== false
                        && view.openStateWarnings.length === 0
                    color: Theme.surfaceGlass
                    onClicked: if (interactive) view.armConfirmation({kind: "save-permanent"})
                }
                Repeater {
                    model: view.firewall ? view.firewall.serviceRules || [] : []
                    ListRow {
                        required property var modelData
                        width: serviceColumn.width
                        objectName: "firewallService_" + modelData.id
                        icon: Icons.glyph("firewall")
                        label: modelData.label
                        labelColor: !view.firewall.rulesLoaded ? Theme.muted : modelData.allowed ? Theme.statusGood : Theme.statusWarn
                        contextLabel: modelData.port.toUpperCase()
                        detail: !view.firewall.rulesLoaded ? view.rulesUnavailableText : I18n.t(modelData.allowed ? "firewall.allowed" : "firewall.no_explicit_rule")
                        accessibleDescription: contextLabel + " · " + detail
                        plainDetail: true
                        switchVisible: true
                        switchChecked: modelData.allowed
                        switchInteractive: view.rulesEditable && modelData.editable
                        onSwitchRequested: if (switchInteractive) {
                            view.armConfirmation({kind: "toggle", service: modelData.id,
                                allowed: !modelData.allowed, label: modelData.label + " " + modelData.port});
                        }
                    }
                }
                IconButton {
                    label: I18n.t("firewall.advanced_rules")
                    highlighted: view.advancedOpen
                    checkable: true
                    checked: view.advancedOpen
                    onClicked: view.advancedOpen = !view.advancedOpen
                }
            }
        }

        // Open rules / services / ports list card. With the rules unreadable (needsAuth) it opens
        // by itself only when there are rows to show (the policy rows UFW still returns); the
        // "Load rules" prompt lives in its own card above the tabs.
        Card {
            width: parent.width
            visible: view.currentTab === 0 && Boolean(view.firewall && view.firewall.available
                && (view.advancedOpen || (view.firewall.needsAuth && rulesColumn.shownRules.length > 0)))
            implicitHeight: rulesColumn.implicitHeight + 2 * Theme.spacing

            Column {
                id: rulesColumn
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: Theme.spacing
                spacing: Theme.menuRowSpacing
                // What is listed: the running rules plus the ones that are only saved.
                readonly property var shownRules: view.firewall ? (view.firewall.displayRules || view.firewall.rules) : []

                Item {
                    width: parent.width
                    implicitHeight: Math.max(rulesHeading.implicitHeight, rulesCount.implicitHeight)

                    SectionHeading {
                        id: rulesHeading
                        anchors.left: parent.left
                        anchors.right: rulesCount.left
                        anchors.rightMargin: Theme.spacing
                        anchors.verticalCenter: parent.verticalCenter
                        text: I18n.t("firewall.rules_title")
                    }
                    Text {
                        id: rulesCount
                        objectName: "firewallRulesCount"
                        anchors.right: parent.right
                        anchors.verticalCenter: parent.verticalCenter
                        visible: Boolean(view.firewall && view.firewall.rulesLoaded)
                        text: String(rulesColumn.shownRules.length)
                        textFormat: Text.PlainText
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.labelFontSize
                    }
                }

                Text {
                    width: parent.width
                    visible: Boolean(view.firewall && view.firewall.rulesLoaded && rulesColumn.shownRules.length === 0)
                    text: I18n.t("firewall.no_rules")
                    textFormat: Text.PlainText
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                }

                Repeater {
                    model: rulesColumn.shownRules

                    Rectangle {
                        id: ruleCard
                        required property var modelData
                        width: rulesColumn.width
                        implicitHeight: Math.max(Theme.rowHeight, ruleRow.implicitHeight + Theme.menuRowSpacing)
                        radius: Theme.controlRadius
                        color: Theme.panelBackground
                        border.width: Theme.borderWidth
                        border.color: Theme.muted

                        Item {
                            id: ruleRow
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.verticalCenter: parent.verticalCenter
                            anchors.leftMargin: Theme.spacing
                            anchors.rightMargin: Theme.menuRowSpacing
                            implicitHeight: Math.max(ruleInfo.implicitHeight, removeButton.implicitHeight)

                            Column {
                                id: ruleInfo
                                anchors.left: parent.left
                                anchors.right: removeButton.visible ? removeButton.left : parent.right
                                anchors.rightMargin: Theme.spacing
                                anchors.verticalCenter: parent.verticalCenter
                                spacing: 2

                                Row {
                                    width: parent.width
                                    spacing: Theme.spacing

                                    Text {
                                        id: kindText
                                        text: view.ruleKindLabel(ruleCard.modelData.kind || "")
                                        textFormat: Text.PlainText
                                        color: Theme.accent
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.labelFontSize
                                        font.bold: true
                                        font.capitalization: Font.AllUppercase
                                    }
                                    Text {
                                        id: targetText
                                        width: Math.max(0, parent.width - kindText.implicitWidth - parent.spacing)
                                        text: Theme.plainText(ruleCard.modelData.target || "", 2048)
                                        textFormat: Text.PlainText
                                        wrapMode: Text.Wrap
                                        color: Theme.text
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.bodyFontSize
                                    }
                                }

                                Text {
                                    id: ruleDetail
                                    objectName: "firewallRuleDetail"
                                    width: parent.width
                                    visible: text !== ""
                                    text: {
                                        const parts = [];
                                        if (ruleCard.modelData.permanent === false)
                                            parts.push(I18n.t("firewall.runtime_only"));
                                        else if (ruleCard.modelData.runtime === false)
                                            parts.push(I18n.t("firewall.permanent_only"));
                                        else if (ruleCard.modelData.permanent === true)
                                            parts.push(I18n.t("firewall.runtime_and_permanent"));
                                        if (ruleCard.modelData.system)
                                            parts.push(I18n.t("firewall.system_rule"));
                                        else if (!ruleCard.modelData.removable)
                                            parts.push(I18n.t("firewall.read_only"));
                                        if (ruleCard.modelData.unrecognized)
                                            parts.push(I18n.t("firewall.unrecognized"));
                                        if (ruleCard.modelData.truncated)
                                            parts.push(I18n.t("firewall.truncated"));
                                        if (ruleCard.modelData.zone)
                                            parts.push(Theme.plainText(ruleCard.modelData.zone, 64));
                                        const actionText = view.ruleActionLabel(ruleCard.modelData.action || "", ruleCard.modelData.direction || "");
                                        if (actionText)
                                            parts.push(actionText);
                                        if (ruleCard.modelData.from)
                                            parts.push(Theme.plainText(ruleCard.modelData.from, 2048));
                                        if (ruleCard.modelData.families)
                                            parts.push(Theme.plainText(ruleCard.modelData.families, 24));
                                        if (ruleCard.modelData.comment)
                                            parts.push(Theme.plainText(ruleCard.modelData.comment, 2048));
                                        return parts.join(" · ");
                                    }
                                    textFormat: Text.PlainText
                                    wrapMode: Text.Wrap
                                    color: Theme.muted
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.labelFontSize
                                }
                            }

                            IconButton {
                                id: removeButton
                                objectName: "firewallRemoveRule"
                                anchors.right: parent.right
                                anchors.verticalCenter: parent.verticalCenter
                                visible: Boolean(ruleCard.modelData.removable && !ruleCard.modelData.system)
                                icon: Icons.glyph("trash")
                                label: I18n.t("firewall.remove")
                                // Each rule has this button: its name says which one it removes.
                                description: I18n.t("firewall.remove_named", {rule: [kindText.text, targetText.text,
                                    ruleDetail.text].filter(part => part !== "").join(" ")})
                                // The whole rule: two long ones may differ only at the end.
                                accessibleNameLimit: 8192
                                labelFontSize: Theme.labelFontSize
                                interactive: view.rulesEditable
                                color: Theme.surfaceGlass
                                onClicked: if (removeButton.interactive) {
                                    view.armConfirmation({kind: "remove", rule: ruleCard.modelData});
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
