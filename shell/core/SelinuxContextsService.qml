pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Io
import qs.core
import "SelinuxContexts.js" as Contexts
import "ThemedTerminal.js" as ThemedTerminal

// SELinux file contexts and ports. Nothing runs until the page asks for a preview, and the page
// asks only when a form is submitted. The interface never raises its own privileges: the helper
// (selinux_cli.py) validates every request again and runs the one command through pkexec, and only
// after the exact commands were previewed, shown and confirmed. Any answer that is not the exact
// shape of the helper's JSON, or a command that is not the one of the request on screen, is
// discarded and shown as a failure.
Scope {
    id: service

    // The program, the helper and the time limits are properties only so that a test can point them
    // at a slow helper; nothing else changes them.
    property string interpreter: "/usr/bin/python3"
    property string helper: Quickshell.shellPath("core/selinux_cli.py")
    // The preview only reads (the preflight): a short limit.
    property int timeoutMs: 15000
    // The helper allows 160 s to a rule, 300 s to a relabel and 75 s to the read of the local port
    // rules, each with its own deadline, and reads the mode (10 s) before each plan; the interface waits
    // that long (Contexts.seconds adds the reads past the first) plus this margin, which includes one
    // read and the 20 s the helper may need to stop the unit of a step that timed out (5 s to reap the
    // killed client, up to 10 s to stop its unit and 5 s to reap that stop command).
    property int marginMs: 30000

    // The same keys as ERROR_KEYS in lib/swayshell/selinux.py. Any other value is a failure of the
    // kind of the request, never the raw key.
    readonly property var errorKeys: ["selinux.read_failed", "selinux.timeout", "selinux.output_too_large",
        "selinux.root_unsupported", "selinux.action_invalid", "selinux.unavailable",
        "selinux.boolean_invalid", "selinux.boolean_unknown", "selinux.privilege_unavailable",
        "selinux.apply_failed", "selinux.boolean_unchanged", "selinux.boolean_session_only",
        "selinux.path_invalid", "selinux.path_too_long", "selinux.type_invalid",
        "selinux.port_invalid", "selinux.home_type_refused", "selinux.home_scan_refused", "selinux.context_failed", "selinux.relabel_failed", "selinux.port_failed", "selinux.path_symlink",
        "selinux.preflight.symlink", "selinux.preflight.path_missing", "selinux.preflight.conflict",
        "selinux.preflight.nested_mount", "selinux.preflight.rule_missing", "selinux.preflight.disabled",
        "selinux.preflight.read_failed", "selinux.preflight.ports_not_loaded", "selinux.alerts_missing",
        "selinux.alerts_unreadable", "selinux.alert_not_applicable", "selinux.enforcing_unchanged",
        "selinux.mode_failed", "selinux.interrupted", "selinux.permissive_read_failed",
        "selinux.boolean_local_read_failed"]
    // A change that ends with one of these may have been made (UNCERTAIN_KEYS in the helper).
    readonly property var uncertainKeys: ["selinux.timeout", "selinux.interrupted"]
    // What a finished action answers with, per action. The reads of the port rules have no key of
    // their own: the interface says that they were loaded.
    readonly property var appliedKeys: ({
        "set-context": ["selinux.context_applied", "selinux.context_relabeled"],
        "remove-context": ["selinux.context_removed", "selinux.context_removed_relabeled"],
        "relabel": ["selinux.relabel_applied"],
        "set-port": ["selinux.port_applied"],
        "remove-port": ["selinux.port_removed"],
        "list-local-ports": [""],
        "list-policy-ports": [""]
    })
    readonly property string loadedKey: "selinux.ports_loaded"
    readonly property string policyLoadedKey: "selinux.policy_ports_loaded"

    // The local port rules, once the user asked for them (one Polkit confirmation): null before.
    property var localPorts: null
    readonly property bool portsLoaded: localPorts !== null
    // The ports of the whole policy: the same explicit read, kept apart. Besides showing them, adding
    // a port hands back the ones that share a port with it.
    property var policyPorts: null
    readonly property bool policyPortsLoaded: policyPorts !== null

    // The two reads that need no privilege, each only when the user asks. `fileRules` is null before
    // the list was asked for; `labelResult` is the last check of a path. One read runs at a time.
    property var fileRules: null
    readonly property bool fileRulesLoaded: fileRules !== null
    property string fileRulesMessageKey: ""
    property var labelResult: null
    property string labelMessageKey: ""
    // The path the failure `labelMessageKey` is about: the page shows it only while that path is typed.
    property string labelMessagePath: ""
    property var readRequest: null
    property bool readStarting: false
    readonly property bool reading: readRequest !== null
    readonly property bool readRunning: readProcess.running
    readonly property var readCommand: readProcess.command
    // `check-label` runs matchpathcon twice (10 s each): the read waits longer than a preview.
    property int readTimeoutMs: 30000

    // The request whose exact commands are on screen, and the preview of it.
    property var previewRequest: null
    property var previewResult: null
    property string previewMessageKey: ""
    property bool previewLoading: false
    property bool previewFailed: false
    property bool previewRestart: false
    property bool previewStarting: false
    readonly property bool previewReady: previewResult !== null && !previewLoading && !previewFailed
    // One step per command, in the order they run.
    readonly property var previewSteps: previewReady
        ? previewResult.commands.map(line => ({type: "argv", command: line, copyable: true})) : []

    // The action in progress and the outcome of the last one.
    property bool applying: false
    property bool applyStarting: false
    property bool applyTimedOut: false
    property bool applyOk: false
    property string applyMessageKey: ""
    // The rule applied but a later step did not (or the answer was lost): the exact steps to finish it.
    property bool applyPartial: false
    property var applyRetry: null
    property var applyRelabelRetry: null
    // The request that was started, and the way back the helper typed for it (the interface asks for
    // the preview of that request again before it runs anything).
    property var lastRequest: null
    // Counts the changes started here (not the lists that are only read), so that who follows one of
    // them can tell it from a later one. A list overwrites the result: the last change is kept here
    // meanwhile, with its way back.
    property int runs: 0
    property var keptChange: null
    // How many commands the previewed plan had (a relabel after the rule makes it two).
    property int lastSteps: 1
    property var applyRevert: null
    readonly property int applyIntervalMs: applyDeadline.interval
    readonly property bool applyRunning: applyProcess.running
    // The argv of the last preview and of the last action (what the helper was asked, never a shell line).
    readonly property var previewCommand: previewProcess.command
    readonly property var applyCommand: applyProcess.command
    // The way back is on offer after a change that applied, wholly or in part.
    readonly property var revertRequest: (applyOk || applyPartial) && !applying ? applyRevert : null

    // The same change in a terminal, where the text agent of Polkit can ask for the password. It is
    // offered after a failure of the command itself (authorization denied, no agent, the command
    // failed), never after a partial result, a time-out or a success.
    readonly property bool terminalRunning: terminal.running
    property bool terminalStarting: false
    // The terminal ran and was closed: the state of the rules is read again, not guessed.
    property bool terminalDone: false
    property bool terminalNeverStarted: false
    readonly property var terminalCommand: terminal.command
    readonly property var terminalKeys: ["selinux.context_failed", "selinux.relabel_failed",
        "selinux.port_failed", "selinux.privilege_unavailable"]
    readonly property bool canRetryInTerminal: lastRequest !== null && !Contexts.isListing(lastRequest)
        && !applyOk && !applyPartial && !applying && !terminal.running && !terminalStarting
        && terminalKeys.includes(applyMessageKey)

    Component.onDestruction: {
        clearPreview();
        stopApply();
        stopRead();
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

    function errorKey(value: var, fallback: string): string {
        return typeof value === "string" && errorKeys.includes(value) ? value : fallback;
    }

    // The failure of the kind of the request, for an answer that has no usable key.
    function failureKey(request: var): string {
        if (!request)
            return "selinux.read_failed";
        if (request.action === "relabel")
            return "selinux.relabel_failed";
        if (request.action === "set-port" || request.action === "remove-port")
            return "selinux.port_failed";
        if (Contexts.isListing(request))
            return "selinux.preflight.read_failed";
        return "selinux.context_failed";
    }

    // What a request that is not valid is told: the path of a file rule, or the port of a port rule.
    function invalidKey(request: var): string {
        const action = request ? request.action : "";
        return action === "set-port" || action === "remove-port" ? "selinux.port_invalid" : "selinux.path_invalid";
    }

    // The rules handed back to the helper: only a port action carries them. Null while a list it
    // needs was not loaded: removing needs the local one, adding also the one of the policy.
    // It reads the lists themselves, not `portsLoaded` / `policyPortsLoaded`: it is also called from a
    // handler of their change signals, where those derived bindings may not have been updated yet.
    function rulesFor(request: var): var {
        if (!request || localPorts === null)
            return null;
        if (request.action === "remove-port")
            return {local: localPorts};
        if (request.action === "set-port" && policyPorts !== null)
            return {local: localPorts,
                policy: Contexts.overlappingRules(policyPorts, request.protocol, request.port)};
        return null;
    }

    // Whether `request` changes a port and the rules it has to be compared with are not loaded.
    function needsPorts(request: var): bool {
        return Boolean(request) && (request.action === "remove-port" || request.action === "set-port")
            && !rulesFor(request);
    }

    // The cached rules of the ports may no longer be those of the system: both lists go.
    function forgetPorts(): void {
        localPorts = null;
        policyPorts = null;
    }

    // The limit of the request in milliseconds: one deadline per step (160 s a rule, 300 s a relabel).
    function deadlineMs(request: var, steps: int): int {
        return Contexts.seconds(request, steps) * 1000 + marginMs;
    }

    // ---- Preview ------------------------------------------------------------------------------

    // Asks the helper for the exact commands (it reads and compares; nothing runs with privileges).
    // The request is checked here first: a malformed one is never sent.
    function requestPreview(request: var): void {
        if (terminal.running || terminalStarting)
            return;
        previewRequest = request;
        previewResult = null;
        previewMessageKey = "";
        previewFailed = false;
        if (!Contexts.validRequest(request)) {
            previewLoading = false;
            previewFailed = true;
            previewMessageKey = invalidKey(request);
            return;
        }
        // A change of ports needs its lists: the preflight compares the request with them.
        if ((request.action === "set-port" || request.action === "remove-port") && rulesFor(request) === null) {
            previewLoading = false;
            previewFailed = true;
            previewMessageKey = "selinux.preflight.ports_not_loaded";
            return;
        }
        previewLoading = true;
        if (previewProcess.running) {
            previewRestart = true;
            previewDeadline.restart();
            killProcess(previewProcess);
            return;
        }
        previewStart();
    }

    function clearPreview(): void {
        previewDeadline.stop();
        previewRestart = false;
        previewRequest = null;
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
        previewProcess.command = [interpreter, "-B", helper, "preview-" + previewRequest.action,
            ...Contexts.cliArguments(previewRequest, rulesFor(previewRequest))];
        previewProcess.running = true;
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
        if (code === 0 && exitStatus === 0 && typeof response === "string" && response.length <= 65536) {
            try {
                const parsed = JSON.parse(response);
                if (parsed && typeof parsed === "object" && !Array.isArray(parsed) && typeof parsed.ok === "boolean") {
                    if (!parsed.ok) {
                        previewFailed = true;
                        previewMessageKey = errorKey(parsed.messageKey, "selinux.read_failed");
                        return;
                    }
                    // A read of port rules has one command and nothing to undo: its answer is only
                    // `command`.
                    const reading = Contexts.isListing(previewRequest);
                    const commands = reading ? [parsed.command] : parsed.commands;
                    if (Contexts.commandsMatch(commands, previewRequest)
                            && parsed.command === Contexts.joined(commands)
                            && (reading ? parsed.revert === undefined || parsed.revert === null
                                : Contexts.revertMatches(parsed.revert, previewRequest))) {
                        previewResult = {request: previewRequest, commands: commands,
                            command: parsed.command, revert: parsed.revert ?? null,
                            rules: rulesFor(previewRequest)};
                        return;
                    }
                }
            } catch (error) {}
        }
        previewFailed = true;
        previewMessageKey = "selinux.read_failed";
    }

    // What would run is exactly what is previewed on screen.
    function previewMatches(request: var): bool {
        return previewReady && Contexts.sameRequest(previewResult.request, request);
    }

    // ---- The reads that need no privilege ---------------------------------------------------------

    // Runs `list-file-rules` or `check-label <path>` as the user, only when the page asks (a click, never
    // at startup or on opening). The request is checked here first: a malformed one is never sent.
    // False when nothing was started.
    function requestRead(request: var): bool {
        if (reading || readProcess.running)
            return false;
        if (!Contexts.validReadRequest(request)) {
            if (request && request.action === "check-label") {
                labelResult = null;
                labelMessageKey = "selinux.path_invalid";
                labelMessagePath = typeof request.path === "string" ? request.path.trim() : "";
            } else if (request && request.action === "list-file-rules") {
                fileRulesMessageKey = "selinux.read_failed";
            }
            return false;
        }
        if (request.action === "check-label") {
            labelResult = null;
            labelMessageKey = "";
            labelMessagePath = "";
        } else {
            fileRulesMessageKey = "";
        }
        readRequest = request;
        readStarting = true;
        readDeadline.restart();
        readProcess.command = [interpreter, "-B", helper, request.action, ...Contexts.readArguments(request)];
        readProcess.running = true;
        return true;
    }

    function requestFileRules(): bool {
        return requestRead({action: "list-file-rules"});
    }

    function requestLabel(path: string): bool {
        return requestRead({action: "check-label", path: path});
    }

    function stopRead(): void {
        readDeadline.stop();
        killProcess(readProcess);
        readStarting = false;
        readRequest = null;
    }

    function failRead(request: var, key: string): void {
        if (request.action === "check-label") {
            labelResult = null;
            labelMessageKey = key;
            labelMessagePath = request.path;
        } else {
            fileRulesMessageKey = key;
        }
    }

    // The answer must be exactly the helper's JSON for the request that was started; anything else is
    // a failed read, never shown as a result.
    function completeRead(code: int, exitStatus: int, response: string): void {
        readDeadline.stop();
        readStarting = false;
        const request = readRequest;
        if (!request)
            return;
        readRequest = null;
        const limit = request.action === "list-file-rules" ? Contexts.fileRulesResponseLimit : 8192;
        if (code === 0 && exitStatus === 0 && typeof response === "string" && response.length <= limit) {
            try {
                const parsed = JSON.parse(response);
                if (parsed && typeof parsed === "object" && !Array.isArray(parsed) && typeof parsed.ok === "boolean") {
                    if (!parsed.ok) {
                        failRead(request, errorKey(parsed.messageKey, "selinux.read_failed"));
                        return;
                    }
                    if (request.action === "list-file-rules") {
                        const rules = Contexts.validFileRules(parsed.rules);
                        if (rules !== null && parsed.messageKey === "") {
                            fileRules = rules;
                            fileRulesMessageKey = "";
                            return;
                        }
                    } else {
                        const label = Contexts.validLabel(parsed, request.path);
                        if (label !== null) {
                            labelResult = label;
                            labelMessageKey = "";
                            labelMessagePath = "";
                            return;
                        }
                    }
                }
            } catch (error) {}
        }
        failRead(request, "selinux.read_failed");
    }

    // ---- The action -----------------------------------------------------------------------------

    function resetResult(): void {
        applyOk = false;
        applyMessageKey = "";
        applyPartial = false;
        applyRetry = null;
        applyRelabelRetry = null;
        applyRevert = null;
        terminalDone = false;
    }

    // Runs the previewed request (nothing else): the helper validates it again and only its commands
    // go through pkexec. False when nothing was started.
    function applyRequest(request: var): bool {
        if (applying || applyProcess.running || terminal.running || terminalStarting || !previewMatches(request))
            return false;
        // Everything the preview holds is taken before anything else changes: whoever listens to
        // `applying` may end the confirmation, which clears the preview.
        const steps = previewResult.commands.length;
        const rules = previewResult.rules;
        const revert = previewResult.revert;
        lastSteps = steps;
        if (!Contexts.isListing(request)) {
            runs += 1;
            keptChange = null;
        } else if (lastRequest !== null && !Contexts.isListing(lastRequest)) {
            keptChange = {applying: false, terminalRunning: false, canRetryInTerminal: false, applyOk: applyOk,
                applyPartial: applyPartial, terminalDone: terminalDone, applyMessageKey: applyMessageKey,
                revertRequest: revertRequest, applyRetry: applyRetry, applyRelabelRetry: applyRelabelRetry,
                lastRequest: lastRequest};
        }
        resetResult();
        applying = true;
        applyStarting = true;
        applyTimedOut = false;
        lastRequest = request;
        applyRevert = revert;
        applyDeadline.interval = deadlineMs(request, steps);
        applyDeadline.restart();
        applyProcess.command = [interpreter, "-B", helper, request.action, ...Contexts.cliArguments(request, rules)];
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
        applyMessageKey = key;
    }

    // The outcome of a command is not known (the interface gave up waiting, or the helper's own limit
    // ran out without saying which step finished): the rule may or may not be in place. The way back
    // stays, the same request (and the relabel that follows it) can be asked for again, and the
    // preflight refuses what is already there. The cached rules of the ports are not trusted any more.
    function markUncertain(request: var): void {
        if (!request || Contexts.isListing(request) || !Contexts.validRequest(request))
            return;
        applyPartial = true;
        applyRetry = request;
        applyRelabelRetry = relabelOf(Contexts.relabelAfter(request, lastSteps), request);
        if (request.action === "set-port" || request.action === "remove-port")
            forgetPorts();
    }

    // `key` is "selinux.timeout" only when a time limit really ran out.
    function failUnknown(key: string): void {
        failApply(key);
        markUncertain(lastRequest);
    }

    // Someone else changes the local port rules: the cached lists go, and so does a list still being
    // read (it may be older than the change) or the message that says the rules are loaded. A preview
    // of a port, ready or not, was built with the old rules: it is asked for again, and refused until
    // they are loaded again.
    function dropPorts(): void {
        forgetPorts();
        const pending = previewRequest;
        if (pending && (pending.action === "set-port" || pending.action === "remove-port")) {
            clearPreview();
            requestPreview(pending);
        }
        if (!Contexts.isListing(lastRequest))
            return;
        if (applying) {
            applyTimedOut = true;
            stopApply();
            failApply(failureKey(lastRequest));
        } else if (applyMessageKey === loadedKey || applyMessageKey === policyLoadedKey) {
            applyOk = false;
            applyMessageKey = "";
        }
    }

    // A relabel the helper (or the interface) offers, only if it belongs to the rule of `request`.
    function relabelOf(value: var, request: var): var {
        return value && value.action === "relabel" && Contexts.validRequest(value)
            && Contexts.retryMatches(value, request) ? value : null;
    }

    function completeApply(code: int, exitStatus: int, response: string): void {
        applyDeadline.stop();
        applyStarting = false;
        applying = false;
        if (applyTimedOut)
            return;
        const request = lastRequest;
        let handled = false;
        // The list of the ports of the whole policy is the one long answer (4096 rules at most): its
        // limit is the longest answer the helper can give, not a round number.
        const limit = request && request.action === "list-policy-ports" ? Contexts.policyPortsResponseLimit : 262144;
        if (code === 0 && exitStatus === 0 && typeof response === "string" && response.length <= limit) {
            try {
                handled = readApplied(JSON.parse(response), request);
            } catch (error) {
                handled = false;
            }
        }
        if (handled)
            return;
        if (request && !Contexts.isListing(request)) {
            // The helper died, was cut short or answered something unreadable: the change may have
            // been made, so it is as uncertain as the interface's own time-out (the way back and the
            // retry stay, the cached rules of the ports go).
            failUnknown("selinux.interrupted");
        } else {
            failApply(failureKey(request));
            applyRevert = null;
        }
    }

    function readApplied(parsed: var, request: var): bool {
        if (!parsed || typeof parsed !== "object" || Array.isArray(parsed) || typeof parsed.ok !== "boolean"
                || !request)
            return false;
        if (parsed.ok) {
            const keys = appliedKeys[request.action] ?? [];
            const relabelled = request.action === "set-context" ? Boolean(request.relabelPath) : lastSteps > 1;
            if (keys.length === 0 || parsed.messageKey !== keys[keys.length > 1 && relabelled ? 1 : 0]
                    || parsed.partial === true)
                return false;
            if (request.action === "list-local-ports") {
                const rules = Contexts.validRules(parsed.rules);
                if (rules === null)
                    return false;
                localPorts = rules;
                applyOk = true;
                applyMessageKey = loadedKey;
                return true;
            }
            if (request.action === "list-policy-ports") {
                const policy = Contexts.validPolicyRules(parsed.rules);
                if (policy === null)
                    return false;
                policyPorts = policy;
                applyOk = true;
                applyMessageKey = policyLoadedKey;
                return true;
            }
            applyOk = true;
            applyMessageKey = parsed.messageKey;
            if (request.action === "set-port") {
                const added = {type: request.type, protocol: request.protocol, port: request.port};
                localPorts = portsLoaded ? Contexts.withRule(localPorts, added) : null;
                policyPorts = policyPortsLoaded ? Contexts.withRule(policyPorts, added) : null;
            } else if (request.action === "remove-port") {
                localPorts = portsLoaded ? Contexts.withoutRule(localPorts, request.protocol, request.port) : null;
                // What the policy says for that port once the local rule is gone is not known here.
                policyPorts = null;
            }
            return true;
        }
        failApply(errorKey(parsed.messageKey, failureKey(request)));
        if (parsed.partial === true) {
            applyPartial = true;
            applyRetry = Contexts.retryMatches(parsed.retry, request) ? parsed.retry ?? null : null;
            applyRelabelRetry = relabelOf(parsed.relabelRetry, request);
            // A rule that was cut off may have changed the rules of the ports.
            if (uncertainKeys.includes(applyMessageKey) && (request.action === "set-port"
                    || request.action === "remove-port"))
                forgetPorts();
        } else if (uncertainKeys.includes(applyMessageKey)) {
            // A single command (a port, a relabel) was cut off: it does not say whether it
            // finished, so this is as uncertain as the interface's own time-out.
            markUncertain(request);
        } else {
            applyRevert = null;
        }
        return true;
    }

    // ---- The same change in a terminal -----------------------------------------------------------

    // Runs the change that failed in a terminal. Like applyRequest it runs only the request whose exact
    // commands are previewed on screen, and only after a failure that offers it (canRetryInTerminal).
    function retryInTerminal(request: var): bool {
        if (!canRetryInTerminal || !Contexts.validRequest(request) || !Contexts.sameRequest(request, lastRequest)
                || !previewMatches(request))
            return false;
        const rules = previewResult.rules;
        const steps = previewResult.commands.length;
        const session = ["WAYLAND_DISPLAY", "SWAYSOCK", "DISPLAY", "XAUTHORITY",
            "XDG_CURRENT_DESKTOP", "XDG_CONFIG_HOME", "XDG_DATA_HOME"]
            .map(name => [name, Quickshell.env(name)])
            .filter(pair => pair[1])
            .map(pair => "--setenv=" + pair.join("="));
        lastSteps = steps;
        runs += 1;
        keptChange = null;
        applyMessageKey = "";
        applyRevert = null;
        terminalDone = false;
        terminalNeverStarted = false;
        terminalStarting = true;
        terminal.command = ["/usr/bin/systemd-run", "--user", "--wait", "--collect", "--expand-environment=no",
            "-p", "Type=exec", ...session, "--",
            ...ThemedTerminal.command("swayshell-maintenance-selinux", I18n.t("selinux.title"), Theme),
            "--hold", "--", interpreter, "-B", helper, "--terminal", I18n.selectedLanguage,
            request.action, ...Contexts.cliArguments(request, rules)];
        terminal.running = true;
        return true;
    }

    // The terminal was closed. What it did is not known here: the page says so and, for a port, the
    // cached rules are dropped so that the next change reads them again.
    function terminalFinished(): void {
        if (terminalNeverStarted)
            return;
        const ports = Boolean(lastRequest)
            && (lastRequest.action === "set-port" || lastRequest.action === "remove-port");
        if (ports)
            forgetPorts();
        terminalDone = true;
        applyOk = false;
        applyPartial = false;
        applyRetry = null;
        applyRelabelRetry = null;
        applyRevert = null;
        applyMessageKey = ports ? "selinux.ctx_terminal_done_ports" : "selinux.ctx_terminal_done";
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

    Timer {
        id: readDeadline
        interval: service.readTimeoutMs
        repeat: false
        onTriggered: {
            const request = service.readRequest;
            service.stopRead();
            if (request)
                service.failRead(request, "selinux.timeout");
        }
    }

    Timer {
        id: applyDeadline
        repeat: false
        onTriggered: {
            service.applyTimedOut = true;
            service.stopApply();
            service.failUnknown("selinux.timeout");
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
                service.previewMessageKey = "selinux.read_failed";
            }
        }
        onExited: (code, exitStatus) => service.completePreview(code, exitStatus, previewOutput.text)
    }

    Process {
        id: readProcess
        stdinEnabled: false
        stdout: StdioCollector { id: readOutput }
        onStarted: service.readStarting = false
        onRunningChanged: {
            if (!running && service.readStarting) {
                const request = service.readRequest;
                service.stopRead();
                if (request)
                    service.failRead(request, "selinux.read_failed");
            }
        }
        onExited: (code, exitStatus) => service.completeRead(code, exitStatus, readOutput.text)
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
                service.failApply(service.failureKey(service.lastRequest));
                service.applyRevert = null;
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
                service.terminalNeverStarted = true;
                service.failApply(service.failureKey(service.lastRequest));
                service.applyRevert = null;
            }
        }
        onExited: service.terminalFinished()
    }
}
