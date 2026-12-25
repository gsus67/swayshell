pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Io
import qs.core
import "ThemedTerminal.js" as ThemedTerminal

Scope {
    id: service

    readonly property string helper: Quickshell.shellPath("core/firewall_cli.py")
    signal portAdded(string port, string protocol)

    property string backend: ""
    property bool available: false
    property bool active: false
    property string zone: ""
    property var zones: []
    // What each zone does with traffic no rule covers, by zone name: "default", "ACCEPT", "DROP" or "%%REJECT%%".
    // A zone that is not listed has an unknown target.
    property var zoneTargets: ({})
    // The zones in use (with an interface or a source), and the zones with the target ACCEPT whose rules, read in
    // execution, end in a reject of the rest: only those keep filtering. An ACCEPT zone not listed is open.
    property var activeZones: []
    property var rejectingZones: []
    property var ruleZones: []
    property string ruleZone: ""
    // Network interfaces with the zone each one is in: {name, zone, assigned}.
    property var interfaces: []
    property string incoming: ""
    property string outgoing: ""
    property var rules: []
    property var permanentRules: []
    property bool permanentLoaded: false
    readonly property var displayRules: rules.concat(permanentRules.filter(rule => !rule.runtime))
    // Some entry was not understood or did not fit whole: it is listed and marked.
    readonly property bool rulesIncomplete: rulesLoaded
        && displayRules.some(rule => rule.unrecognized === true || rule.truncated === true)
    property var connections: []
    property var logs: []
    property bool connectionsTruncated: false
    property string connectionsMessageKey: ""
    property string logsMessageKey: ""
    property bool rulesLoaded: false
    property bool needsAuth: false
    property bool canMutate: false
    property bool canSetEnabled: false
    // Whether the engine comes up at boot: enabled, disabled, masked, masked_runtime, conf_disabled, unknown or ""
    // (not read yet).
    property string bootState: ""
    // ufw.conf lacks ENABLED=yes, so ufw loads no rules at boot.
    property bool bootConfOff: false
    // Activating rewrites that line, so there is nothing to edit first.
    property bool bootConfFixable: false
    property bool canSetZone: false
    property bool canSavePermanent: false
    property var commonServices: []
    property string installHint: ""
    property bool canOpenTerminal: false
    property bool loading: false
    property bool busy: false
    property string messageKey: ""
    // The zone a refusal is about (the message names it), when it has one.
    property string messageZone: ""
    property bool messageIsError: false
    // A second cause (a catalog key) and what the failed command said; both show under the message.
    property string causeKey: ""
    property string detail: ""

    property var pendingRequest: []
    property var authRetry: []
    property bool starting: false
    property bool timedOut: false
    // Requests that change nothing; any other one that does not answer has an unknown result.
    readonly property var readRequests: ["status", "status-auth", "connections", "logs"]
    // Every answer of the helper that leaves the outcome of a change unconfirmed or only partly applied
    // (lib/swayshell/firewall.py):
    // the warning of any of them is kept, as after the other paths, until the user asks for something else.
    readonly property var uncertainKeys: ["firewall.change_uncertain", "firewall.timeout_uncertain",
        "firewall.runtime_uncertain", "firewall.rule_uncertain", "firewall.rule_partial",
        "firewall.interface_partial"]
    // The message an unconfirmed change keeps until the user asks for something else.
    property string uncertainKey: ""
    property bool rereadPending: false
    // Nothing runs and no re-read of an unconfirmed change is waiting: a new request may start
    // without taking that re-read (and its warning) away.
    readonly property bool settled: !busy && !rereadPending
    // The running request may ask Polkit for an authorization: the read with authorization
    // (`status-auth`) and every change. The plain reads (`status`, `connections`, `logs`) never do.
    // The terminal that asks for the password is separate (`terminalRunning`).
    readonly property bool authorizing: busy && pendingRequest.length > 0
        && (pendingRequest[0] === "status-auth" || isChange(pendingRequest))
    readonly property bool terminalRunning: terminal.running

    // Exact preview of the pending confirmation (see requestPreview).
    property var previewResult: null
    property var previewArgs: []
    // The backend and zone the preview was requested for: the helper previews with them.
    property string previewBackend: ""
    property string previewZone: ""
    property bool previewLoading: false
    property bool previewFailed: false
    property bool previewRestart: false
    property bool previewStarting: false
    readonly property var previewSteps: previewResult && !previewLoading && !previewFailed ? previewResult.steps : []

    Component.onDestruction: stopProcess()

    function stopProcess(): void {
        clearPreview();
        deadline.stop();
        rereadPending = false;
        if (process.running) {
            if (Number(process.processId) > 0)
                process.signal(9);
            else
                process.running = false;
        }
        busy = false;
        loading = false;
        starting = false;
    }

    function validPortInput(value: string): bool {
        if (typeof value !== "string")
            return false;
        const trimmed = value.trim();
        const match = /^([1-9][0-9]{0,4})(?:[-:]([1-9][0-9]{0,4}))?$/.exec(trimmed);
        if (!match)
            return false;
        const start = parseInt(match[1], 10);
        if (start < 1 || start > 65535)
            return false;
        if (match[2] !== undefined) {
            const end = parseInt(match[2], 10);
            if (end < 1 || end > 65535 || start >= end)
                return false;
        }
        return true;
    }

    // Only explicit, unrestricted allow rules can be represented by a switch.
    readonly property var serviceRules: commonServices.map(item => {
        const matches = rules.filter(rule =>
            (backend !== "firewalld" || rule.zone === (ruleZone || zone))
            && (rule.kind === "service" && rule.target === item.id
                || rule.kind === "port" && (item.match || [item.port]).some(
                    target => rule.target.toLowerCase() === String(target).toLowerCase()))
            && (backend === "firewalld" || rule.action === "allow" && rule.direction === "in"
                && rule.from === "Anywhere"));
        return {id: item.id, label: item.label, port: item.port,
            allowed: matches.length > 0, rule: matches[0] || null,
            editable: rulesLoaded && (matches.length === 0
                || matches.length === 1 && matches[0].removable && !matches[0].system)};
    })

    function toggleService(serviceId: string, allowed: bool, permanent: bool): bool {
        const item = serviceRules.find(entry => entry.id === serviceId);
        if (!item || !item.editable || !active || !canMutate)
            return false;
        if (item.allowed === allowed)
            return true;
        return allowed ? addService(serviceId, permanent) : removeRule(item.rule, permanent);
    }

    function run(args: var, privileged: bool): bool {
        if (busy || process.running)
            return false;
        busy = true;
        loading = args[0] === "status" || args[0] === "status-auth";
        // Listing connections or logs asks nothing new about the change: its warning stays.
        const activity = args[0] === "connections" || args[0] === "logs";
        if (!activity)
            uncertainKey = "";
        messageKey = uncertainKey;
        messageIsError = uncertainKey !== "";
        messageZone = "";
        causeKey = "";
        detail = "";
        timedOut = false;
        rereadPending = false;
        pendingRequest = args;
        resetActivity("");
        authRetry = [];
        starting = true;
        // The deadline kills the helper, so a change has to get all the time its slowest path can take
        // (tests/unit/test_firewall_deadlines.py adds it up): the detection of the backend (21 s, and
        // again at every read), the question of whether the engine starts at boot (5 s at every read),
        // the D-Bus calls, each privileged command with the 14 s that follow its own limit (2 s to reap
        // the killed client, up to 10 s to stop its unit and 2 s to reap that stop command) and the
        // reads after the change (each of them waits up to 45 s for the password when firewalld asks
        // for it): 353 s for a rule that is not permanent, 474 s for one that is, plus 3 s for the
        // start of the helper. The read that asks for authorization (status-auth) runs a
        // privileged command too and waits like a change; the others change nothing and keep 30 s.
        deadline.interval = args.includes("--permanent") ? 477000 : privileged ? 356000 : 30000;
        deadline.restart();
        process.command = ["/usr/bin/python3", "-B", helper, ...args];
        process.running = true;
        return true;
    }

    function refresh(): void {
        run(["status"], false);
    }

    function refreshActivity(tab: int): void {
        if ((tab === 2 || tab === 3) && settled)
            run([tab === 2 ? "connections" : "logs"], false);
    }

    function refreshPrivileged(): void {
        run(["status-auth"], true);
    }

    // Only activation exists: the firewall is never switched off.
    function activate(): void {
        if (canSetEnabled)
            run(["set-enabled", "on"], true);
    }

    function setZone(newZone: string): void {
        if (canSetZone && backend === "firewalld" && zones.includes(newZone) && newZone !== zone)
            run(["set-zone", newZone], true);
    }

    function setInterfaceZone(name: string, newZone: string, permanent: bool): void {
        const args = interfaceArgs(name, newZone, permanent);
        if (args)
            run(args, true);
    }

    function setPolicy(direction: string, policy: string): void {
        if (backend === "ufw" && direction && policy)
            run(["set-policy", direction, policy], true);
    }

    // The argv builders below are shared by the real actions and by the preview,
    // so what the confirmation shows is built from the same arguments that run.
    // The terminal helper (firewall_cli.py, TERMINAL_ACTIONS) accepts only these actions and
    // argument counts; tests/unit/test_firewall.py compares both, so change them together.
    function scopeArgs(permanent: bool): var {
        return backend === "firewalld" ? [permanent ? "--permanent" : "--runtime"] : [];
    }

    function zoneArgs(): var {
        return backend === "firewalld" && (ruleZone || zone) ? [ruleZone || zone] : [];
    }

    function portArgs(portValue: string, protocol: string, permanent: bool): var {
        const trimmed = (portValue || "").trim();
        if (!validPortInput(trimmed) || !["tcp", "udp"].includes(protocol))
            return null;
        return ["add-port", trimmed, protocol, ...zoneArgs(), ...scopeArgs(permanent)];
    }

    function serviceArgs(serviceId: string, permanent: bool): var {
        if (!commonServices.some(item => item.id === serviceId))
            return null;
        return ["add-service", serviceId, ...zoneArgs(), ...scopeArgs(permanent)];
    }

    function removeArgs(rule: var, permanent: bool): var {
        if (!rule || !rule.removable || rule.system)
            return null;
        if (backend === "firewalld") {
            if (["service", "port"].includes(rule.kind) && rule.zone)
                return ["remove-" + rule.kind, rule.target, rule.zone, ...scopeArgs(permanent)];
            return null;
        }
        if (backend === "ufw")
            return ["remove-rule", rule.action, rule.direction, rule.target];
        return null;
    }

    // Only an interface and a zone that the last reading listed can be chosen.
    function interfaceArgs(name: string, newZone: string, permanent: bool): var {
        if (backend !== "firewalld" || !active || !canSetZone || !zones.includes(newZone)
                || !interfaces.some(item => item.name === name))
            return null;
        return ["set-interface", name, newZone, ...scopeArgs(permanent)];
    }

    // Arguments of a pending confirmation, or null when it cannot run.
    function actionArgs(action: var): var {
        if (!action || !active && action.kind !== "activate")
            return null;
        switch (action.kind) {
        case "activate": return canSetEnabled ? ["set-enabled", "on"] : null;
        case "save-permanent": return canSavePermanent && backend === "firewalld" ? ["save-permanent"] : null;
        case "policy": return backend === "ufw" && action.direction && action.policy
            ? ["set-policy", action.direction, action.policy] : null;
        case "zone": return canSetZone && backend === "firewalld" && zones.includes(action.zone) && action.zone !== zone
            ? ["set-zone", action.zone] : null;
        case "interface": return interfaceArgs(action.name, action.zone, action.permanent);
        case "port": return portArgs(action.port, action.protocol, action.permanent);
        case "service": return serviceArgs(action.service, action.permanent);
        case "remove": return removeArgs(action.rule, action.permanent);
        case "toggle": {
            const item = serviceRules.find(entry => entry.id === action.service);
            if (!item || !item.editable)
                return null;
            return action.allowed ? serviceArgs(action.service, action.permanent) : removeArgs(item.rule, action.permanent);
        }
        default: return null;
        }
    }

    function addPort(portValue: string, protocol: string, permanent: bool): bool {
        if (!active || !canMutate)
            return false;
        const args = portArgs(portValue, protocol, permanent);
        if (!args) {
            // A local validation: the cause and detail of an earlier failure must not show under this message.
            messageKey = "firewall.port_invalid";
            messageIsError = true;
            messageZone = "";
            causeKey = "";
            detail = "";
            return false;
        }
        return run(args, true);
    }

    function addService(serviceId: string, permanent: bool): bool {
        const args = serviceArgs(serviceId, permanent);
        if (!active || !canMutate || !args)
            return false;
        return run(args, true);
    }

    function removeRule(rule: var, permanent: bool): bool {
        const args = removeArgs(rule, permanent);
        if (!active || !canMutate || !args)
            return false;
        return run(args, true);
    }

    function savePermanent(): void {
        if (canSavePermanent && backend === "firewalld" && active)
            run(["save-permanent"], true);
    }

    // Preview: asks the helper, as the unprivileged user, for the exact command or
    // D-Bus call that confirming would run. It starts only when a confirmation opens.
    function requestPreview(action: var): void {
        const args = actionArgs(action);
        previewResult = null;
        previewFailed = false;
        previewArgs = args || [];
        previewBackend = backend;
        previewZone = zone;
        if (!args || !args.length) {
            previewLoading = false;
            previewFailed = true;
            return;
        }
        previewLoading = true;
        if (previewProcess.running) {
            previewRestart = true;
            previewDeadline.restart();
            previewStop();
            return;
        }
        previewStart();
    }

    function clearPreview(): void {
        previewDeadline.stop();
        previewRestart = false;
        previewArgs = [];
        previewBackend = "";
        previewZone = "";
        previewResult = null;
        previewFailed = false;
        previewLoading = false;
        previewStop();
    }

    function previewStop(): void {
        if (previewProcess.running) {
            if (Number(previewProcess.processId) > 0)
                previewProcess.signal(9);
            else
                previewProcess.running = false;
        }
    }

    function previewStart(): void {
        previewRestart = false;
        previewStarting = true;
        previewDeadline.restart();
        previewProcess.command = ["/usr/bin/python3", "-B", helper, "preview", previewBackend, previewZone, ...previewArgs];
        previewProcess.running = true;
    }

    function completePreview(code: int, status: int, response: string): void {
        previewStarting = false;
        if (previewRestart) {
            previewStart();
            return;
        }
        if (!previewLoading)
            return;
        previewDeadline.stop();
        previewLoading = false;
        if (code === 0 && status === 0) {
            try {
                const parsed = JSON.parse(response);
                if (parsed && parsed.ok === true && Array.isArray(parsed.steps) && parsed.steps.length > 0) {
                    previewResult = parsed;
                    return;
                }
            } catch (error) {}
        }
        previewFailed = true;
    }

    function launchTerminal(arguments_: var): void {
        if (!canOpenTerminal || terminal.running)
            return;
        const session = ["WAYLAND_DISPLAY", "SWAYSOCK", "DISPLAY", "XAUTHORITY",
            "XDG_CURRENT_DESKTOP", "XDG_CONFIG_HOME", "XDG_DATA_HOME"]
            .map(name => [name, Quickshell.env(name)])
            .filter(pair => pair[1])
            .map(pair => "--setenv=" + pair.join("="));
        terminal.command = ["/usr/bin/systemd-run", "--user", "--wait", "--collect", "--expand-environment=no",
            "-p", "Type=exec", ...session, "--",
            ...ThemedTerminal.command("swayshell-maintenance-firewall", I18n.t("firewall.title"), Theme),
            "--hold", "--", "/usr/bin/python3", "-B", ...arguments_];
        terminal.running = true;
    }

    function openTerminal(): void {
        launchTerminal([Quickshell.shellPath("core/terminal_prompt.py"), I18n.selectedLanguage, installHint]);
    }

    function retryInTerminal(): void {
        if (authRetry.length)
            launchTerminal([helper, "--terminal", I18n.selectedLanguage, ...authRetry]);
    }

    function resetActivity(errorKey: string): void {
        const kind = pendingRequest[0];
        if (kind === "connections") {
            connections = [];
            connectionsTruncated = false;
            connectionsMessageKey = errorKey;
        } else if (kind === "logs") {
            logs = [];
            logsMessageKey = errorKey;
        }
    }

    function failRequest(errorKey: string): void {
        resetActivity(errorKey);
        messageKey = errorKey;
        messageIsError = true;
        // applyResponse sets the cause and detail the helper gave right after this call.
        messageZone = "";
        causeKey = "";
        detail = "";
    }

    function applyResponse(data: var): void {
        if (Array.isArray(data.connections)) {
            connections = data.connections;
            connectionsMessageKey = data.connectionsMessageKey || "";
            connectionsTruncated = data.connectionsTruncated === true;
        }
        if (Array.isArray(data.logs)) {
            logs = data.logs;
            logsMessageKey = data.logsMessageKey || "";
        }
        if (typeof data.backend === "string")
            backend = data.backend;
        if (typeof data.available === "boolean")
            available = data.available;
        if (typeof data.active === "boolean")
            active = data.active;
        if (typeof data.bootState === "string")
            bootState = data.bootState;
        if (typeof data.bootConfOff === "boolean")
            bootConfOff = data.bootConfOff;
        if (typeof data.bootConfFixable === "boolean")
            bootConfFixable = data.bootConfFixable;
        if (typeof data.zone === "string")
            zone = data.zone;
        if (Array.isArray(data.zones))
            zones = data.zones;
        if (data.zoneTargets && typeof data.zoneTargets === "object" && !Array.isArray(data.zoneTargets))
            zoneTargets = data.zoneTargets;
        if (Array.isArray(data.activeZones))
            activeZones = data.activeZones;
        if (Array.isArray(data.rejectingZones))
            rejectingZones = data.rejectingZones;
        if (Array.isArray(data.interfaces))
            interfaces = data.interfaces;
        if (Array.isArray(data.ruleZones)) {
            ruleZones = data.ruleZones;
            if (!ruleZones.includes(ruleZone))
                ruleZone = ruleZones[0] || "";
        }
        if (typeof data.incoming === "string")
            incoming = data.incoming;
        if (typeof data.outgoing === "string")
            outgoing = data.outgoing;
        if (typeof data.canMutate === "boolean")
            canMutate = data.canMutate;
        if (typeof data.canSetEnabled === "boolean")
            canSetEnabled = data.canSetEnabled;
        if (typeof data.canSetZone === "boolean")
            canSetZone = data.canSetZone;
        if (typeof data.canSavePermanent === "boolean")
            canSavePermanent = data.canSavePermanent;
        if (Array.isArray(data.commonServices))
            commonServices = data.commonServices;
        if (typeof data.installHint === "string")
            installHint = data.installHint;
        if (typeof data.canOpenTerminal === "boolean")
            canOpenTerminal = data.canOpenTerminal;

        permanentRules = Array.isArray(data.permanentRules) ? data.permanentRules : [];
        permanentLoaded = data.permanentLoaded === true;
        if (Array.isArray(data.rules))
            rules = data.rules;
        if (typeof data.rulesLoaded === "boolean")
            rulesLoaded = data.rulesLoaded;
        if (typeof data.needsAuth === "boolean")
            needsAuth = data.needsAuth;

        messageKey = typeof data.messageKey === "string" ? data.messageKey : "";
        messageIsError = data.ok === false;
        if (messageIsError)
            failRequest(messageKey || "firewall.action_failed");
        causeKey = typeof data.causeKey === "string" ? data.causeKey : "";
        detail = typeof data.detail === "string" ? data.detail : "";
        messageZone = typeof data.messageZone === "string" ? data.messageZone : "";
        if (messageKey === "firewall.polkit_agent_missing")
            authRetry = pendingRequest;
        if (data.ok && messageKey === "firewall.rule_added" && pendingRequest[0] === "add-port")
            portAdded(pendingRequest[1], pendingRequest[2]);
    }

    function completeRequest(code: int, status: int, response: string): void {
        deadline.stop();
        starting = false;
        busy = false;
        loading = false;
        if (timedOut) {
            pendingRequest = [];
            // The killed helper is gone: now the state can be read again.
            if (rereadPending)
                rereadLater.start();
            return;
        }
        const change = isChange(pendingRequest);
        if (code === 0 && status === 0) {
            try {
                const parsed = JSON.parse(response);
                if (parsed && typeof parsed === "object" && !Array.isArray(parsed) && typeof parsed.ok === "boolean") {
                    applyResponse(parsed);
                    const unconfirmed = change && uncertainKeys.includes(parsed.messageKey);
                    // No state came with it: the helper broke halfway through the change.
                    if (unconfirmed && parsed.messageKey === "firewall.change_uncertain" && typeof parsed.backend !== "string") {
                        markUnconfirmed();
                    } else {
                        // The helper read the state itself: the warning is kept, as after the other paths,
                        // while the connections and logs tabs are opened.
                        if (unconfirmed)
                            uncertainKey = parsed.messageKey;
                        keepUncertain();
                    }
                    pendingRequest = [];
                    return;
                }
            } catch (error) {}
        }
        // A helper that died or answered nonsense may have made the change first.
        if (change) {
            markUnconfirmed();
        } else {
            failRequest("firewall.action_failed");
            keepUncertain();
        }
        pendingRequest = [];
    }

    function isChange(args: var): bool {
        return args.length > 0 && !readRequests.includes(args[0]);
    }

    // A change whose outcome nobody told: say so and read the state again.
    function markUnconfirmed(): void {
        uncertainKey = "firewall.change_uncertain";
        rereadPending = true;
        failRequest(uncertainKey);
        rereadLater.start();
    }

    // An unconfirmed change outranks whatever the re-read says about itself.
    function keepUncertain(): void {
        if (uncertainKey !== "") {
            messageKey = uncertainKey;
            messageIsError = true;
        }
    }

    function rereadAfterUncertain(): void {
        if (!rereadPending)
            return;
        rereadPending = false;
        const key = uncertainKey;
        if (run(["status"], false)) {
            uncertainKey = key;
            keepUncertain();
        }
    }

    // A deferred call is a Timer child, so it is dropped with the service.
    Timer {
        id: rereadLater
        interval: 0
        onTriggered: service.rereadAfterUncertain()
    }

    Timer {
        id: deadline
        interval: 30000
        repeat: false
        onTriggered: {
            service.timedOut = true;
            const change = service.isChange(service.pendingRequest);
            if (change)
                service.uncertainKey = "firewall.timeout_uncertain";
            service.rereadPending = change;
            if (process.running) {
                if (Number(process.processId) > 0)
                    process.signal(9);
                else
                    process.running = false;
            }
            service.busy = false;
            service.loading = false;
            service.starting = false;
            service.failRequest("firewall.timeout");
            service.keepUncertain();
            // A helper that never ran sends no exit, so there is nothing to wait for.
            if (!process.running)
                rereadLater.start();
        }
    }

    Process {
        id: process
        stdinEnabled: false
        stdout: StdioCollector { id: output }
        onStarted: service.starting = false
        onRunningChanged: {
            if (!running && service.starting) {
                deadline.stop();
                service.starting = false;
                service.busy = false;
                service.loading = false;
                service.failRequest("firewall.action_failed");
                service.keepUncertain();
                service.pendingRequest = [];
            }
        }
        onExited: (code, status) => service.completeRequest(code, status, output.text)
    }

    Timer {
        id: previewDeadline
        interval: 10000
        repeat: false
        onTriggered: {
            service.previewRestart = false;
            service.previewLoading = false;
            service.previewFailed = true;
            service.previewStop();
        }
    }

    Process {
        id: previewProcess
        stdinEnabled: false
        stdout: StdioCollector { id: previewOutput }
        onStarted: service.previewStarting = false
        onRunningChanged: {
            if (!running && service.previewStarting) {
                service.previewStarting = false;
                if (service.previewRestart) {
                    service.previewStart();
                    return;
                }
                previewDeadline.stop();
                service.previewLoading = false;
                service.previewFailed = true;
            }
        }
        onExited: (code, status) => service.completePreview(code, status, previewOutput.text)
    }

    Process {
        id: terminal
        stdinEnabled: false
        onExited: service.refresh()
    }
}
