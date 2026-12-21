pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Io
import qs.core
import "ThemedTerminal.js" as ThemedTerminal

// SELinux state and booleans. Nothing runs until refresh() or loadBooleans() is called (the
// Security window does it when it opens on the page). The interface never raises its own
// privileges and never changes the mode: the only write is the change of one boolean, which the
// helper (selinux_cli.py) validates again and runs through pkexec only after the exact command was
// previewed and confirmed. Any answer that is not the exact shape of the helper's JSON is
// discarded and shown as a failure.
Scope {
    id: service

    // The program, the helper and the time limit are properties only so that a test can point
    // them at a slow helper or a missing interpreter; nothing else changes them.
    property string interpreter: "/usr/bin/python3"
    property string helper: Quickshell.shellPath("core/selinux_cli.py")
    property int timeoutMs: 15000
    // The helper limits a change to 75 s (until restart) or 160 s (permanent): these leave it margin.
    property int applySessionTimeoutMs: 90000
    property int applyPermanentTimeoutMs: 175000

    // The only error keys the helper may answer with (the same list as ERROR_KEYS in
    // lib/swayshell/selinux.py). Any other value (an unknown key, or the key of a text that is not an
    // error) is shown as a read failure, never as the raw key.
    readonly property var errorKeys: ["selinux.read_failed", "selinux.timeout", "selinux.output_too_large",
        "selinux.root_unsupported", "selinux.action_invalid", "selinux.unavailable",
        "selinux.boolean_invalid", "selinux.boolean_unknown", "selinux.privilege_unavailable",
        "selinux.apply_failed", "selinux.boolean_unchanged", "selinux.path_invalid", "selinux.type_invalid",
        "selinux.port_invalid", "selinux.context_failed", "selinux.relabel_failed", "selinux.port_failed", "selinux.path_symlink",
        "selinux.preflight.symlink", "selinux.preflight.path_missing", "selinux.preflight.conflict",
        "selinux.preflight.nested_mount", "selinux.preflight.rule_missing", "selinux.preflight.disabled",
        "selinux.preflight.read_failed"]
    // The only message key of a change that worked.
    readonly property string appliedKey: "selinux.boolean_applied"

    // "" until the first answer; then "ok", "unavailable" or "error".
    property string status: ""
    // "enforcing", "permissive", "disabled" or "unknown".
    property string mode: "unknown"
    property string policy: ""
    property string configMode: ""
    property string messageKey: ""
    property bool loading: false
    readonly property bool running: process.running
    property bool timedOut: false
    property bool starting: false

    // The booleans (getsebool -a through the helper): "" until the first answer, then "ok",
    // "unavailable", "disabled" or "error". Only name and running value; nothing else is inferred.
    property string booleansStatus: ""
    property var booleans: []
    property int booleansTotal: 0
    property int booleansEnabled: 0
    property string booleansMessageKey: ""
    property bool booleansLoading: false
    property bool booleansTimedOut: false
    property bool booleansStarting: false

    // Exact preview of the change on screen (the command the helper would run), requested only
    // when a confirmation opens or its duration changes.
    property string previewName: ""
    property string previewValue: ""
    property string previewScope: ""
    property var previewResult: null
    property string previewMessageKey: ""
    property bool previewLoading: false
    property bool previewFailed: false
    property bool previewRestart: false
    property bool previewStarting: false
    readonly property bool previewReady: previewResult !== null && !previewLoading && !previewFailed
    readonly property var previewSteps: previewReady
        ? [{type: "argv", command: previewResult.command, copyable: true}] : []

    // The change in progress and the outcome of the last one.
    property bool applying: false
    property bool applyStarting: false
    property bool applyTimedOut: false
    property bool applyOk: false
    property string applyMessageKey: ""
    // {name, value, scope, previousValue} of the last change that worked (for the offered reversion).
    property var applied: null
    // {name, value, scope} of the last change that was started (for a retry in a terminal).
    property var lastRequest: null
    readonly property bool terminalRunning: terminal.running
    property bool terminalStarting: false
    // The change failed (authorization denied or the command failed): it can be retried in a terminal.
    readonly property bool canRetryInTerminal: lastRequest !== null && !applyOk
        && applyMessageKey === "selinux.apply_failed" && !applying && !terminal.running

    Component.onDestruction: {
        stopProcess();
        stopBooleans();
        clearPreview();
        stopApply();
        if (terminal.running)
            terminal.running = false;
    }

    function killProcess(target: var): void {
        if (target.running) {
            if (Number(target.processId) > 0)
                target.signal(9);
            else
                target.running = false;
        }
    }

    function stopProcess(): void {
        deadline.stop();
        killProcess(process);
        starting = false;
        loading = false;
    }

    function validName(value: var): bool {
        return typeof value === "string" && /^[A-Za-z][A-Za-z0-9_]{0,127}$/.test(value);
    }

    function validValue(value: var): bool {
        return value === "on" || value === "off";
    }

    function validScope(value: var): bool {
        return value === "session" || value === "permanent";
    }

    function refresh(): bool {
        if (loading || process.running)
            return false;
        loading = true;
        timedOut = false;
        starting = true;
        deadline.restart();
        process.command = [interpreter, "-B", helper, "summary"];
        process.running = true;
        return true;
    }

    function failRead(key: string): void {
        status = "error";
        mode = "unknown";
        policy = "";
        configMode = "";
        messageKey = key;
    }

    // A key from the white list above, or "selinux.read_failed".
    function errorKey(value: var): string {
        return typeof value === "string" && errorKeys.includes(value) ? value : "selinux.read_failed";
    }

    // The policy name has the shape the helper accepts (a short word); anything else is discarded.
    function validPolicy(value: var): bool {
        return typeof value === "string" && /^(?:[A-Za-z0-9][A-Za-z0-9_.-]{0,63})?$/.test(value);
    }

    function validConfigMode(value: var): bool {
        return typeof value === "string" && ["", "enforcing", "permissive", "disabled"].includes(value);
    }

    function applyOutput(code: int, exitStatus: int, response: string): void {
        deadline.stop();
        starting = false;
        loading = false;
        if (timedOut)
            return;
        if (code === 0 && exitStatus === 0 && typeof response === "string" && response.length <= 4096) {
            try {
                const parsed = JSON.parse(response);
                if (applyParsed(parsed))
                    return;
            } catch (error) {}
        }
        failRead("selinux.read_failed");
    }

    function applyParsed(parsed: var): bool {
        if (!parsed || typeof parsed !== "object" || Array.isArray(parsed) || typeof parsed.ok !== "boolean")
            return false;
        if (!parsed.ok) {
            failRead(errorKey(parsed.messageKey));
            return true;
        }
        if (parsed.status === "unavailable") {
            status = "unavailable";
            mode = "unknown";
            policy = "";
            configMode = "";
            messageKey = "selinux.unavailable";
            return true;
        }
        if (parsed.status !== "ok" || !["enforcing", "permissive", "disabled"].includes(parsed.mode)
                || !validPolicy(parsed.policy ?? "") || !validConfigMode(parsed.configMode ?? ""))
            return false;
        status = "ok";
        mode = parsed.mode;
        policy = parsed.policy ?? "";
        configMode = parsed.configMode ?? "";
        messageKey = "";
        return true;
    }

    // ---- Booleans -------------------------------------------------------------------------

    function loadBooleans(): bool {
        if (booleansLoading || booleansProcess.running)
            return false;
        booleansLoading = true;
        booleansTimedOut = false;
        booleansStarting = true;
        booleansDeadline.restart();
        booleansProcess.command = [interpreter, "-B", helper, "booleans"];
        booleansProcess.running = true;
        return true;
    }

    function stopBooleans(): void {
        booleansDeadline.stop();
        killProcess(booleansProcess);
        booleansStarting = false;
        booleansLoading = false;
    }

    function failBooleans(key: string): void {
        booleansStatus = "error";
        booleans = [];
        booleansTotal = 0;
        booleansEnabled = 0;
        booleansMessageKey = key;
    }

    function applyBooleansOutput(code: int, exitStatus: int, response: string): void {
        booleansDeadline.stop();
        booleansStarting = false;
        booleansLoading = false;
        if (booleansTimedOut)
            return;
        // 2048 names of at most 128 characters fit well below this limit; more is not an answer.
        if (code === 0 && exitStatus === 0 && typeof response === "string" && response.length <= 600000) {
            try {
                if (applyBooleansParsed(JSON.parse(response)))
                    return;
            } catch (error) {}
        }
        failBooleans("selinux.read_failed");
    }

    function applyBooleansParsed(parsed: var): bool {
        if (!parsed || typeof parsed !== "object" || Array.isArray(parsed) || typeof parsed.ok !== "boolean")
            return false;
        if (!parsed.ok) {
            failBooleans(errorKey(parsed.messageKey));
            return true;
        }
        if (parsed.status === "unavailable" || parsed.status === "disabled") {
            booleansStatus = parsed.status;
            booleans = [];
            booleansTotal = 0;
            booleansEnabled = 0;
            booleansMessageKey = parsed.status === "unavailable" ? "selinux.unavailable" : "";
            return true;
        }
        if (parsed.status !== "ok" || !Array.isArray(parsed.booleans) || parsed.booleans.length > 2048)
            return false;
        const seen = {};
        const entries = [];
        let enabledCount = 0;
        for (const entry of parsed.booleans) {
            if (!entry || typeof entry !== "object" || !validName(entry.name) || !validValue(entry.value)
                    || seen[entry.name] === true)
                return false;
            seen[entry.name] = true;
            entries.push({name: entry.name, value: entry.value});
            if (entry.value === "on")
                enabledCount++;
        }
        booleansStatus = "ok";
        booleans = entries;
        booleansTotal = entries.length;
        booleansEnabled = enabledCount;
        booleansMessageKey = "";
        return true;
    }

    // ---- Preview of the change ------------------------------------------------------------

    // Asks the helper for the exact command (it only reads getsebool -a; nothing is run with
    // privileges). The arguments are checked here first: a malformed request is never sent.
    function requestPreview(name: string, value: string, scope: string): void {
        previewName = name;
        previewValue = value;
        previewScope = scope;
        previewResult = null;
        previewMessageKey = "";
        previewFailed = false;
        if (!validName(name) || !validValue(value) || !validScope(scope)) {
            previewLoading = false;
            previewFailed = true;
            previewMessageKey = "selinux.boolean_invalid";
            return;
        }
        previewLoading = true;
        if (previewProcess.running) {
            previewRestart = true;
            killProcess(previewProcess);
            return;
        }
        previewStart();
    }

    function clearPreview(): void {
        previewDeadline.stop();
        previewRestart = false;
        previewName = "";
        previewValue = "";
        previewScope = "";
        previewResult = null;
        previewMessageKey = "";
        previewFailed = false;
        previewLoading = false;
        previewStarting = false;
        killProcess(previewProcess);
    }

    function previewStart(): void {
        previewRestart = false;
        previewStarting = true;
        previewDeadline.restart();
        previewProcess.command = [interpreter, "-B", helper, "preview-boolean", previewName, previewValue, previewScope];
        previewProcess.running = true;
    }

    // The command the helper may answer with: pkexec, setsebool, `-P` only for a permanent change,
    // and exactly the name and value that were asked for.
    function commandMatches(command: var, name: string, value: string, scope: string): bool {
        if (typeof command !== "string" || command.length > 512)
            return false;
        const expected = new RegExp("^/usr/bin/pkexec /usr/s?bin/setsebool " + (scope === "permanent" ? "-P " : "")
            + name + " " + value + "$");
        return expected.test(command);
    }

    function completePreview(code: int, exitStatus: int, response: string): void {
        previewStarting = false;
        if (previewRestart) {
            previewStart();
            return;
        }
        if (!previewLoading)
            return;
        previewDeadline.stop();
        previewLoading = false;
        if (code === 0 && exitStatus === 0 && typeof response === "string" && response.length <= 4096) {
            try {
                const parsed = JSON.parse(response);
                if (parsed && typeof parsed === "object" && !Array.isArray(parsed) && typeof parsed.ok === "boolean") {
                    if (!parsed.ok) {
                        previewFailed = true;
                        previewMessageKey = errorKey(parsed.messageKey);
                        return;
                    }
                    if (commandMatches(parsed.command, previewName, previewValue, previewScope)
                            && validValue(parsed.previousValue)) {
                        previewResult = {name: previewName, value: previewValue, scope: previewScope,
                            command: parsed.command, previousValue: parsed.previousValue};
                        return;
                    }
                }
            } catch (error) {}
        }
        previewFailed = true;
        previewMessageKey = "selinux.read_failed";
    }

    // ---- The change ---------------------------------------------------------------------

    // The change that would run is exactly the one previewed on screen.
    function previewMatches(name: string, value: string, scope: string): bool {
        return previewReady && previewResult.name === name && previewResult.value === value
            && previewResult.scope === scope;
    }

    // Runs `set-boolean` for the previewed change (nothing else): the helper validates it again
    // and only the setsebool command goes through pkexec. False when nothing was started.
    function applyBoolean(name: string, value: string, scope: string): bool {
        if (applying || applyProcess.running || terminal.running || !previewMatches(name, value, scope))
            return false;
        applying = true;
        applyStarting = true;
        applyTimedOut = false;
        applyOk = false;
        applyMessageKey = "";
        applied = null;
        lastRequest = {name: name, value: value, scope: scope};
        applyDeadline.interval = scope === "permanent" ? applyPermanentTimeoutMs : applySessionTimeoutMs;
        applyDeadline.restart();
        applyProcess.command = [interpreter, "-B", helper, "set-boolean", name, value, scope];
        applyProcess.running = true;
        return true;
    }

    function stopApply(): void {
        applyDeadline.stop();
        killProcess(applyProcess);
        applyStarting = false;
        applying = false;
    }

    function failApply(key: string): void {
        applyOk = false;
        applied = null;
        applyMessageKey = key;
    }

    function completeApply(code: int, exitStatus: int, response: string): void {
        applyDeadline.stop();
        applyStarting = false;
        applying = false;
        if (applyTimedOut)
            return;
        let handled = false;
        if (code === 0 && exitStatus === 0 && typeof response === "string" && response.length <= 4096) {
            try {
                const parsed = JSON.parse(response);
                if (parsed && typeof parsed === "object" && !Array.isArray(parsed) && typeof parsed.ok === "boolean") {
                    handled = true;
                    if (parsed.ok && parsed.messageKey === appliedKey && lastRequest !== null) {
                        applyOk = true;
                        applyMessageKey = appliedKey;
                        applied = {name: lastRequest.name, value: lastRequest.value, scope: lastRequest.scope,
                            previousValue: validValue(parsed.previousValue) ? parsed.previousValue : ""};
                    } else {
                        failApply(parsed.ok ? "selinux.apply_failed" : errorKey(parsed.messageKey));
                    }
                }
            } catch (error) {}
        }
        if (!handled)
            failApply("selinux.apply_failed");
        // What the system has now is what is shown, whether the change worked or not.
        loadBooleans();
    }

    // The change that failed, in a terminal where the text agent of Polkit can ask for the password.
    // Like applyBoolean, it runs only the change whose exact command is previewed on screen, and only
    // after a failure that offers it (canRetryInTerminal).
    function retryInTerminal(name: string, value: string, scope: string): bool {
        if (!canRetryInTerminal || !previewMatches(name, value, scope))
            return false;
        const request = {name: name, value: value, scope: scope};
        if (!validName(request.name) || !validValue(request.value) || !validScope(request.scope))
            return false;
        lastRequest = request;
        const session = ["WAYLAND_DISPLAY", "SWAYSOCK", "DISPLAY", "XAUTHORITY",
            "XDG_CURRENT_DESKTOP", "XDG_CONFIG_HOME", "XDG_DATA_HOME"]
            .map(name => [name, Quickshell.env(name)])
            .filter(pair => pair[1])
            .map(pair => "--setenv=" + pair.join("="));
        applyMessageKey = "";
        terminalStarting = true;
        terminal.command = ["/usr/bin/systemd-run", "--user", "--wait", "--collect", "--expand-environment=no",
            "-p", "Type=exec", ...session, "--",
            ...ThemedTerminal.command("swayshell-maintenance-selinux", I18n.t("selinux.title"), Theme),
            "--hold", "--", "/usr/bin/python3", "-B", helper, "--terminal", I18n.selectedLanguage,
            "set-boolean", request.name, request.value, request.scope];
        terminal.running = true;
        return true;
    }

    Timer {
        id: deadline
        interval: service.timeoutMs
        repeat: false
        onTriggered: {
            service.timedOut = true;
            service.stopProcess();
            service.failRead("selinux.timeout");
        }
    }

    Timer {
        id: booleansDeadline
        interval: service.timeoutMs
        repeat: false
        onTriggered: {
            service.booleansTimedOut = true;
            service.stopBooleans();
            service.failBooleans("selinux.timeout");
        }
    }

    Timer {
        id: previewDeadline
        interval: service.timeoutMs
        repeat: false
        onTriggered: {
            service.previewRestart = false;
            service.previewLoading = false;
            service.previewFailed = true;
            service.previewMessageKey = "selinux.timeout";
            service.killProcess(previewProcess);
        }
    }

    // After a time-out the change may still have been applied: the message says so, and what the
    // system has now is read again.
    Timer {
        id: applyDeadline
        repeat: false
        onTriggered: {
            service.applyTimedOut = true;
            service.stopApply();
            service.failApply("selinux.timeout");
            service.loadBooleans();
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
                service.loading = false;
                service.failRead("selinux.read_failed");
            }
        }
        onExited: (code, exitStatus) => service.applyOutput(code, exitStatus, output.text)
    }

    Process {
        id: booleansProcess
        stdinEnabled: false
        stdout: StdioCollector { id: booleansOutput }
        onStarted: service.booleansStarting = false
        onRunningChanged: {
            if (!running && service.booleansStarting) {
                booleansDeadline.stop();
                service.booleansStarting = false;
                service.booleansLoading = false;
                service.failBooleans("selinux.read_failed");
            }
        }
        onExited: (code, exitStatus) => service.applyBooleansOutput(code, exitStatus, booleansOutput.text)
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
                service.previewMessageKey = "selinux.read_failed";
            }
        }
        onExited: (code, exitStatus) => service.completePreview(code, exitStatus, previewOutput.text)
    }

    Process {
        id: applyProcess
        stdinEnabled: false
        stdout: StdioCollector { id: changeOutput }
        onStarted: service.applyStarting = false
        onRunningChanged: {
            if (!running && service.applyStarting) {
                applyDeadline.stop();
                service.applyStarting = false;
                service.applying = false;
                service.failApply("selinux.apply_failed");
            }
        }
        onExited: (code, exitStatus) => service.completeApply(code, exitStatus, changeOutput.text)
    }

    Process {
        id: terminal
        stdinEnabled: false
        onStarted: service.terminalStarting = false
        onRunningChanged: {
            if (!running && service.terminalStarting) {
                service.terminalStarting = false;
                service.failApply("selinux.apply_failed");
            }
        }
        onExited: service.loadBooleans()
    }
}
