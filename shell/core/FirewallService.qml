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
    property var ruleZones: []
    property string ruleZone: ""
    property string incoming: ""
    property string outgoing: ""
    property var rules: []
    property var permanentRules: []
    property bool permanentLoaded: false
    readonly property var displayRules: rules.concat(permanentRules.filter(rule => !rule.runtime))
    property var connections: []
    property var logs: []
    property bool connectionsTruncated: false
    property string connectionsMessageKey: ""
    property string logsMessageKey: ""
    property bool rulesLoaded: false
    property bool needsAuth: false
    property bool canMutate: false
    property bool canSetEnabled: false
    property bool canSetZone: false
    property bool canSavePermanent: false
    property var commonServices: []
    property string installHint: ""
    property bool canOpenTerminal: false
    property bool loading: false
    property bool busy: false
    property string messageKey: ""
    property bool messageIsError: false
    property string detail: ""

    property var pendingRequest: []
    property var authRetry: []
    property bool starting: false
    property bool timedOut: false
    readonly property bool terminalRunning: terminal.running

    Component.onDestruction: stopProcess()

    function stopProcess(): void {
        deadline.stop();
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
                || rule.kind === "port" && rule.target.toLowerCase() === item.port.toLowerCase())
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
        messageKey = "";
        messageIsError = false;
        detail = "";
        timedOut = false;
        pendingRequest = args;
        resetActivity("");
        authRetry = [];
        starting = true;
        deadline.interval = args.includes("--permanent") ? 160000 : privileged ? 75000 : 30000;
        deadline.restart();
        process.command = ["/usr/bin/python3", "-B", helper, ...args];
        process.running = true;
        return true;
    }

    function refresh(): void {
        run(["status"], false);
    }

    function refreshActivity(tab: int): void {
        if (tab === 2 || tab === 3)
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

    function setPolicy(direction: string, policy: string): void {
        if (backend === "ufw" && direction && policy)
            run(["set-policy", direction, policy], true);
    }

    function addPort(portValue: string, protocol: string, permanent: bool): bool {
        if (!active || !canMutate)
            return false;
        const trimmed = (portValue || "").trim();
        if (!validPortInput(trimmed) || !["tcp", "udp"].includes(protocol)) {
            messageKey = "firewall.port_invalid";
            messageIsError = true;
            return false;
        }
        const args = ["add-port", trimmed, protocol];
        if (backend === "firewalld" && (ruleZone || zone))
            args.push(ruleZone || zone);
        if (backend === "firewalld")
            args.push(permanent ? "--permanent" : "--runtime");
        return run(args, true);
    }

    function addService(serviceId: string, permanent: bool): bool {
        if (!active || !canMutate || !commonServices.some(item => item.id === serviceId))
            return false;
        const args = ["add-service", serviceId];
        if (backend === "firewalld" && (ruleZone || zone))
            args.push(ruleZone || zone);
        if (backend === "firewalld")
            args.push(permanent ? "--permanent" : "--runtime");
        return run(args, true);
    }

    function removeRule(rule: var, permanent: bool): bool {
        if (!active || !canMutate || !rule || !rule.removable || rule.system)
            return false;
        if (backend === "firewalld") {
            if (["service", "port"].includes(rule.kind) && rule.zone)
                return run(["remove-" + rule.kind, rule.target, rule.zone, permanent ? "--permanent" : "--runtime"], true);
            return false;
        }
        if (backend === "ufw") {
            return run(["remove-rule", rule.action, rule.direction, rule.target], true);
        }
        return false;
    }

    function savePermanent(): void {
        if (canSavePermanent && backend === "firewalld" && active)
            run(["save-permanent"], true);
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
        if (typeof data.zone === "string")
            zone = data.zone;
        if (Array.isArray(data.zones))
            zones = data.zones;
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
        detail = typeof data.detail === "string" ? data.detail : "";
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
            return;
        }
        if (code === 0 && status === 0) {
            try {
                const parsed = JSON.parse(response);
                if (parsed && typeof parsed === "object" && !Array.isArray(parsed) && typeof parsed.ok === "boolean") {
                    applyResponse(parsed);
                    pendingRequest = [];
                    return;
                }
            } catch (error) {}
        }
        failRequest("firewall.action_failed");
        pendingRequest = [];
    }

    Timer {
        id: deadline
        interval: 30000
        repeat: false
        onTriggered: {
            service.timedOut = true;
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
                service.pendingRequest = [];
            }
        }
        onExited: (code, status) => service.completeRequest(code, status, output.text)
    }

    Process {
        id: terminal
        stdinEnabled: false
        onExited: service.refresh()
    }
}
