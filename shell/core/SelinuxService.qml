pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Io
import qs.core
import "ThemedTerminal.js" as ThemedTerminal
import "SelinuxAlerts.js" as Alerts
import "SelinuxContexts.js" as Contexts

// SELinux state, booleans and denial alerts. Nothing runs until a function asks for it (the
// Security window reads state and booleans when it opens on the page; the alerts only after an
// explicit confirmation). The interface never raises its own privileges. The writes are the change
// of one boolean, the fix of one safe suggestion of an alert and the return from permissive to
// enforcing mode (never the other way): the helper (selinux_cli.py) validates each one again and
// runs it through pkexec only after the exact command was previewed and confirmed. Any answer that
// is not the exact shape of the helper's JSON is discarded and shown as a failure.
Scope {
    id: service

    // The program, the helper and the time limit are properties only so that a test can point
    // them at a slow helper or a missing interpreter; nothing else changes them.
    property string interpreter: "/usr/bin/python3"
    property string helper: Quickshell.shellPath("core/selinux_cli.py")
    property int timeoutMs: 15000
    // The helper limits a change to 75 s (until restart) or 160 s (permanent), and may then take 20 s
    // more (5 s to reap the killed client, up to 10 s to stop its unit and 5 s to reap that stop
    // command): these leave it margin for both.
    property int applySessionTimeoutMs: 110000
    property int applyPermanentTimeoutMs: 195000

    // The only error keys the helper may answer with (the same list as ERROR_KEYS in
    // lib/swayshell/selinux.py). Any other value (an unknown key, or the key of a text that is not an
    // error) is shown as a read failure, never as the raw key.
    readonly property var errorKeys: ["selinux.read_failed", "selinux.timeout", "selinux.output_too_large",
        "selinux.root_unsupported", "selinux.action_invalid", "selinux.unavailable",
        "selinux.boolean_invalid", "selinux.boolean_unknown", "selinux.privilege_unavailable",
        "selinux.apply_failed", "selinux.boolean_unchanged", "selinux.boolean_session_only",
        "selinux.path_invalid", "selinux.path_too_long", "selinux.type_invalid",
        "selinux.port_invalid", "selinux.home_type_refused", "selinux.home_scan_refused", "selinux.context_failed",
        "selinux.relabel_failed", "selinux.port_failed", "selinux.path_symlink",
        "selinux.preflight.symlink", "selinux.preflight.path_missing", "selinux.preflight.conflict",
        "selinux.preflight.nested_mount", "selinux.preflight.rule_missing", "selinux.preflight.disabled",
        "selinux.preflight.read_failed", "selinux.preflight.ports_not_loaded", "selinux.alerts_missing",
        "selinux.alerts_unreadable", "selinux.alert_not_applicable", "selinux.enforcing_unchanged",
        "selinux.mode_failed", "selinux.interrupted", "selinux.permissive_read_failed",
        "selinux.boolean_local_read_failed"]
    // A change that ends with one of these may have been made (UNCERTAIN_KEYS in the helper).
    readonly property var uncertainKeys: ["selinux.timeout", "selinux.interrupted"]
    // The warning each delicate boolean carries when turned on (the same table as DELICATE_BOOLEANS in
    // lib/swayshell/selinux.py); a preview may carry that warning and no other.
    readonly property var warningByBoolean: ({
        "secure_mode_policyload": "selinux.warn.policyload",
        "secure_mode_insmod": "selinux.warn.insmod",
        "secure_mode": "selinux.warn.secure_mode",
        "deny_execmem": "selinux.warn.deny_execmem",
        "domain_kernel_load_modules": "selinux.warn.kernel_modules",
        "selinuxuser_execheap": "selinux.warn.exec_heap",
        "selinuxuser_execmod": "selinux.warn.exec_memory",
        "selinuxuser_execstack": "selinux.warn.exec_memory",
        "deny_ptrace": "selinux.warn.ptrace",
        "mmap_low_allowed": "selinux.warn.mmap_low",
        "ssh_sysadm_login": "selinux.warn.ssh_sysadm_login",
        "xdm_sysadm_login": "selinux.warn.xdm_sysadm_login"
    })
    // The only message key of a boolean change that worked.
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
    // The new read waits for the process of a stopped one to end.
    property bool refreshRestart: false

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
    property bool booleansRestart: false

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
    // The warning of a delicate boolean (an i18n key), "" when the change needs none.
    readonly property string previewWarningKey: previewReady && previewResult.warningKey
        ? previewResult.warningKey : ""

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
    // Counts the changes started here, so that who follows one of them can tell it from a later one.
    property int booleanRuns: 0
    // The terminal of the last change ran and was closed: what it did is not known here.
    property bool booleanTerminalDone: false
    readonly property bool terminalRunning: terminal.running
    property bool terminalStarting: false
    // The change failed (authorization denied or the command failed): it can be retried in a terminal.
    readonly property bool canRetryInTerminal: lastRequest !== null && !applyOk
        && applyMessageKey === "selinux.apply_failed" && !applying && !actionApplying && !terminal.running
        && !permissiveLoading && !permissiveRunning && !localBooleansLoading && !localBooleansRunning

    // The denial alerts (sealert through the helper): "" until asked, then "ok", "missing" (the
    // package of sealert, with its install command) or "error".
    property string alertsStatus: ""
    property var alerts: []
    property int alertsTotal: 0
    property bool alertsTruncated: false
    property string alertsMessageKey: ""
    property string alertsInstallHint: ""
    property bool alertsLoading: false
    property bool alertsStarting: false
    // The helper gives sealert 60 s and then reads the booleans.
    property int alertsTimeoutMs: 90000

    // The confirmation of a fix or of the return to enforcing: the request on screen and the exact
    // commands the helper would run for it.
    property var actionRequest: null
    property var actionPreview: null
    property string actionPreviewMessageKey: ""
    property bool actionPreviewLoading: false
    property bool actionPreviewFailed: false
    property bool actionPreviewRestart: false
    property bool actionPreviewStarting: false
    property int actionPreviewTimeoutMs: 30000
    readonly property bool actionPreviewReady: actionPreview !== null && !actionPreviewLoading && !actionPreviewFailed
    readonly property var actionPreviewSteps: actionPreviewReady
        ? actionPreview.commands.map(command => ({type: "argv", command: command, copyable: true})) : []
    readonly property string actionPreviewWarningKey: actionPreviewReady && actionPreview.warningKey
        ? actionPreview.warningKey : ""

    // The fix in progress and the outcome of the last one. `actionPartial`: only part of it applied,
    // or it is not known whether it did. Then `actionRetry` and `actionRelabelRetry` are what can be
    // asked for again, as requests of the file contexts page (null when there is none).
    property var actionRetry: null
    property var actionRelabelRetry: null
    property bool actionApplying: false
    property bool actionApplyStarting: false
    property bool actionApplyTimedOut: false
    property bool actionOk: false
    property bool actionPartial: false
    property var actionRevert: null
    property string actionMessageKey: ""
    property var lastAction: null
    // What the alerts page shows of its last fix. It lives here because the page is destroyed when the
    // window closes. `followVia` ("boolean", "contexts" or "") and `followRun` say which later change,
    // an undo or a retry, replaced the fix; `keptFix` is the outcome of the fix while a return to
    // enforcing owns the properties above.
    property string followVia: ""
    property int followRun: 0
    property var keptFix: null
    // Added to the time the helper may take for the steps of a fix; it includes the 20 s the helper
    // may need to stop the unit of a step that timed out (reaping, stop and reaping again).
    property int actionMarginMs: 35000
    // A fix of a port started or ended: the local port rules read before are not trusted any more.
    signal portRulesTouched()
    // The preview of a fix of a port was dropped because the lists of the contexts page changed.
    signal portFixPreviewDropped()
    // The permissive domains, their read and their preview were dropped: a page showing the
    // confirmation of that read closes it.
    signal permissiveForgotten()

    // The permissive domains (the list of the policy tools): a read only, and an explicit one. Reading the
    // policy store needs authorization, so nothing runs until the summary page asks for the exact
    // command (a preview, which runs nothing with privileges) and the user confirms it. The status is ""
    // until a read finished, then "ok" (permissiveDomains, perhaps empty because none is permissive) or
    // "error": a list that could not be read is never an empty one.
    property string permissiveStatus: ""
    property var permissiveDomains: []
    property string permissiveMessageKey: ""
    // The command of the last read, exactly as it was previewed and confirmed.
    property string permissiveCommand: ""
    property bool permissiveLoading: false
    property bool permissiveStarting: false
    // The helper allows the read 75 s (Polkit may be waiting for the password) and, when it hangs,
    // the stop of its unit follows: 95 s is the worst case of the helper. 105 s is the deadline of
    // the interface (the same one as the reads of the ports), which leaves it a margin of 10 s.
    property int permissiveTimeoutMs: 105000
    // The preview of the command on screen.
    property string permissivePreviewCommand: ""
    property string permissivePreviewMessageKey: ""
    property bool permissivePreviewLoading: false
    property bool permissivePreviewFailed: false
    property bool permissivePreviewStarting: false
    property bool permissivePreviewRestart: false
    property int permissivePreviewTimeoutMs: 30000
    readonly property bool permissivePreviewReady: permissivePreviewCommand !== ""
        && !permissivePreviewLoading && !permissivePreviewFailed
    readonly property var permissivePreviewSteps: permissivePreviewReady
        ? [{type: "argv", command: permissivePreviewCommand, copyable: true}] : []
    // The process of the read is still alive: until it is gone no read or preview starts, so the end
    // of the old process is never taken for the new read. A read that was dropped (the window closed,
    // the summary was read again) is not killed: its authorization prompt lives in a transient unit
    // that only the helper stops, so the process runs until the helper ends it by itself (its own
    // limit of 75 s plus the stop of its unit: 95 s at most) and its answer is thrown away. The preview
    // process has its own restart.
    readonly property bool permissiveRunning: permissiveProcess.running
    // The read in flight was dropped: it keeps the service busy (permissiveRunning) but says nothing.
    property bool permissiveDiscarded: false

    // The booleans with a saved change (the helper names the exact command): a read like the permissive
    // domains, explicit, previewed and confirmed, because the policy store needs authorization. The
    // status is "" until a read finished, then "ok" (localBooleanNames, perhaps empty because no boolean
    // has a saved change) or "error": names that could not be read are never an empty list. Nothing is
    // known about them (null) until then.
    signal localBooleansForgotten()
    property string localBooleansStatus: ""
    property var localBooleanNames: null
    property string localBooleansMessageKey: ""
    // The command of the last read, exactly as it was previewed and confirmed.
    property string localBooleansCommand: ""
    property bool localBooleansLoading: false
    property bool localBooleansStarting: false
    // The same limits as the read of the permissive domains: the helper allows 75 s, 95 s is its worst
    // case.
    property int localBooleansTimeoutMs: 105000
    // The preview of the command on screen.
    property string localBooleansPreviewCommand: ""
    property string localBooleansPreviewMessageKey: ""
    property bool localBooleansPreviewLoading: false
    property bool localBooleansPreviewFailed: false
    property bool localBooleansPreviewStarting: false
    property bool localBooleansPreviewRestart: false
    property int localBooleansPreviewTimeoutMs: 30000
    readonly property bool localBooleansPreviewReady: localBooleansPreviewCommand !== ""
        && !localBooleansPreviewLoading && !localBooleansPreviewFailed
    readonly property var localBooleansPreviewSteps: localBooleansPreviewReady
        ? [{type: "argv", command: localBooleansPreviewCommand, copyable: true}] : []
    // The process of the read is still alive: as with the permissive domains, a dropped read is not
    // killed (its authorization prompt lives in a transient unit only the helper stops) and keeps the
    // service busy until it ends by itself.
    readonly property bool localBooleansRunning: localBooleansProcess.running
    property bool localBooleansDiscarded: false

    Component.onDestruction: {
        stopProcess();
        clearLocalBooleansPreview();
        stopLocalBooleans();
        clearPermissivePreview();
        stopPermissive();
        stopBooleans();
        clearPreview();
        stopApply();
        stopAlerts();
        clearActionPreview();
        stopAction();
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
        refreshRestart = false;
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

    // The warning that turning `name` to `value` must carry: its own when it is a delicate boolean
    // turned on, "" otherwise.
    function expectedWarning(name: var, value: var): string {
        return value === "on" && typeof name === "string"
            && Object.prototype.hasOwnProperty.call(warningByBoolean, name) ? warningByBoolean[name] : "";
    }

    // The warning key of a preview of `name` = `value`: exactly the expected one (a missing key counts
    // as ""), null when it is any other (not believed).
    function warningOf(received: var, name: var, value: var): var {
        const expected = expectedWarning(name, value);
        return (received === undefined ? "" : received) === expected ? expected : null;
    }

    function refresh(): bool {
        // A new summary does not keep the permissive domains read before: they would sit next to it as
        // if they were from the same moment. They are forgotten here, whoever asks for the summary, and
        // even when the new read has to wait (the answer of the old one is no longer current either).
        forgetPermissive();
        // The same for the booleans marked as having a saved change: they belong to the list that is
        // being replaced.
        forgetLocalBooleans();
        // A read past its time limit is not replaced until it is gone; a stopped one (window
        // closed) is followed by the new one as soon as it ends. The wait has the same limit.
        if (loading || (process.running && timedOut))
            return false;
        loading = true;
        timedOut = false;
        if (process.running) {
            refreshRestart = true;
            deadline.restart();
        } else {
            summaryStart();
        }
        return true;
    }

    function summaryStart(): void {
        refreshRestart = false;
        starting = true;
        deadline.restart();
        process.command = [interpreter, "-B", helper, "summary"];
        process.running = true;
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
        if (booleansLoading || (booleansProcess.running && booleansTimedOut))
            return false;
        // The marks of the booleans with a saved change belong to the list that is being replaced (a
        // change, a reload): they are read again, with their authorization, when the page asks for them.
        forgetLocalBooleans();
        booleansLoading = true;
        booleansTimedOut = false;
        if (booleansProcess.running) {
            booleansRestart = true;
            booleansDeadline.restart();
        } else {
            booleansStart();
        }
        return true;
    }

    function booleansStart(): void {
        booleansRestart = false;
        booleansStarting = true;
        booleansDeadline.restart();
        booleansProcess.command = [interpreter, "-B", helper, "booleans"];
        booleansProcess.running = true;
    }

    function stopBooleans(): void {
        booleansDeadline.stop();
        booleansRestart = false;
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
            previewDeadline.restart();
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
        previewProcess.command = [interpreter, "-B", helper, "preview-boolean", previewName, previewValue,
                                  previewScope];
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
                    const warning = warningOf(parsed.warningKey, previewName, previewValue);
                    if (commandMatches(parsed.command, previewName, previewValue, previewScope)
                            && validValue(parsed.previousValue) && warning !== null) {
                        previewResult = {name: previewName, value: previewValue, scope: previewScope,
                            command: parsed.command, previousValue: parsed.previousValue, warningKey: warning};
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
        // One authorization prompt at a time: not while the permissive domains or the booleans with a
        // saved change are being read (nor while the process of a stopped read has not ended: its prompt
        // may still be open).
        if (applying || applyProcess.running || actionApplying || actionProcess.running || terminal.running
                || permissiveLoading || permissiveRunning || localBooleansLoading
                || localBooleansRunning || !previewMatches(name, value, scope))
            return false;
        applying = true;
        applyStarting = true;
        applyTimedOut = false;
        applyOk = false;
        applyMessageKey = "";
        applied = null;
        lastRequest = {name: name, value: value, scope: scope};
        booleanRuns += 1;
        booleanTerminalDone = false;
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
                    if (parsed.ok && parsed.messageKey === appliedKey && lastRequest !== null) {
                        handled = true;
                        applyOk = true;
                        applyMessageKey = appliedKey;
                        const canRevert = validValue(parsed.previousValue) && parsed.canRevert !== false;
                        applied = {name: lastRequest.name, value: lastRequest.value, scope: lastRequest.scope,
                            previousValue: canRevert ? parsed.previousValue : ""};
                    } else if (!parsed.ok) {
                        handled = true;
                        failApply(errorKey(parsed.messageKey));
                    }
                }
            } catch (error) {}
        }
        // The helper died or answered nonsense: the boolean may have been changed first.
        if (!handled)
            failApply("selinux.interrupted");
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
        booleanRuns += 1;
        booleanTerminalDone = false;
        terminalStarting = true;
        terminal.command = ["/usr/bin/systemd-run", "--user", "--wait", "--collect", "--expand-environment=no",
            "-p", "Type=exec", ...session, "--",
            ...ThemedTerminal.command("swayshell-maintenance-selinux", I18n.t("selinux.title"), Theme),
            "--hold", "--", "/usr/bin/python3", "-B", helper, "--terminal", I18n.selectedLanguage,
            "set-boolean", request.name, request.value, request.scope];
        terminal.running = true;
        return true;
    }

    // ---- Denial alerts ------------------------------------------------------------------

    // Reads the alerts. Only for an explicit, confirmed request: nothing else in the service calls it.
    function loadAlerts(): bool {
        if (alertsLoading || alertsProcess.running)
            return false;
        dropFixPreview();
        alertsLoading = true;
        alertsStarting = true;
        alertsDeadline.restart();
        alertsProcess.command = [interpreter, "-B", helper, "alerts"];
        alertsProcess.running = true;
        return true;
    }

    function stopAlerts(): void {
        alertsDeadline.stop();
        killProcess(alertsProcess);
        alertsStarting = false;
        alertsLoading = false;
    }

    function clearAlerts(): void {
        stopAlerts();
        failAlerts("");
        alertsStatus = "";
    }

    // A pending fix refers to a suggestion of the list: it goes when that list is emptied or replaced.
    function dropFixPreview(): void {
        if (actionRequest !== null && actionRequest.action === "apply-alert-fix" && !actionApplying)
            clearActionPreview();
    }

    // The preview of a fix of a port was made with the port lists of the contexts page: when those change
    // it no longer says what applying would do, so it goes (a fix already running is left alone), whether
    // it was ready, loading or refused. The page that had it open is told, to ask for it again.
    function dropPortFixPreview(): void {
        if (actionRequest !== null && actionRequest.action === "apply-alert-fix" && !actionApplying
                && Boolean(actionRequest.fields) && actionRequest.fields.operation === "port") {
            clearActionPreview();
            portFixPreviewDropped();
        }
    }

    function failAlerts(key: string): void {
        dropFixPreview();
        alertsStatus = "error";
        alerts = [];
        alertsTotal = 0;
        alertsTruncated = false;
        alertsMessageKey = key;
        alertsInstallHint = "";
    }

    function applyAlertsOutput(code: int, exitStatus: int, response: string): void {
        alertsDeadline.stop();
        alertsStarting = false;
        // A read that was stopped (cleared or timed out) says nothing when its process ends.
        if (!alertsLoading)
            return;
        alertsLoading = false;
        if (code === 0 && exitStatus === 0 && typeof response === "string" && response.length <= Alerts.responseLimit) {
            try {
                if (applyAlertsParsed(JSON.parse(response)))
                    return;
            } catch (error) {}
        }
        failAlerts("selinux.read_failed");
    }

    function applyAlertsParsed(parsed: var): bool {
        if (!parsed || typeof parsed !== "object" || Array.isArray(parsed) || typeof parsed.ok !== "boolean")
            return false;
        if (!parsed.ok) {
            failAlerts(errorKey(parsed.messageKey));
            if (alertsMessageKey === "selinux.alerts_missing") {
                // The command shown is our own, never a text of the answer.
                alertsStatus = "missing";
                alertsInstallHint = Alerts.installHint;
            }
            return true;
        }
        const answer = Alerts.parseAlerts(parsed);
        if (answer === null)
            return false;
        // One asked for while this list was being read belongs to the old one.
        dropFixPreview();
        alerts = answer.alerts;
        alertsTotal = answer.total;
        alertsTruncated = answer.truncated;
        alertsMessageKey = answer.messageKey;
        alertsInstallHint = "";
        alertsStatus = "ok";
        return true;
    }

    // ---- Permissive domains ------------------------------------------------------------------

    // A key from the white list, or the failure of this read (never the raw key, never "none").
    function permissiveKey(value: var): string {
        return typeof value === "string" && errorKeys.includes(value) ? value : "selinux.permissive_read_failed";
    }

    // The command the helper may show for the read: pkexec and the official program, nothing else.
    function permissiveCommandMatches(command: var): bool {
        return Contexts.permissiveCommandMatches(command);
    }

    // The domains of a good answer, or null: exactly `{name, kind}`, a type name and a known section.
    function validPermissiveDomains(list: var): var {
        if (!Array.isArray(list) || list.length > 1024)
            return null;
        const domains = [];
        for (const entry of list) {
            if (!entry || typeof entry !== "object" || Array.isArray(entry) || Object.keys(entry).length !== 2
                    || typeof entry.name !== "string" || !/^[A-Za-z][A-Za-z0-9_.-]{0,127}$/.test(entry.name)
                    || (entry.kind !== "builtin" && entry.kind !== "custom"))
                return null;
            domains.push({name: entry.name, kind: entry.kind});
        }
        return domains;
    }

    // Asks the helper for the exact command (it runs nothing with privileges). Nothing starts while a
    // read is in progress or its process has not ended. False when nothing was asked.
    function requestPermissivePreview(): bool {
        if (permissiveLoading || permissiveStarting || permissiveRunning || localBooleansLoading
                || localBooleansRunning
                || applying || applyProcess.running || actionApplying || actionProcess.running || terminal.running)
            return false;
        clearPermissivePreview();
        permissivePreviewLoading = true;
        permissivePreviewDeadline.restart();
        // A process that was just stopped may still be ending: the new one starts when it has.
        if (permissivePreviewProcess.running)
            permissivePreviewRestart = true;
        else
            permissivePreviewStart();
        return true;
    }

    function permissivePreviewStart(): void {
        permissivePreviewRestart = false;
        permissivePreviewStarting = true;
        permissivePreviewProcess.command = [interpreter, "-B", helper, "preview-list-permissive"];
        permissivePreviewProcess.running = true;
    }

    function clearPermissivePreview(): void {
        permissivePreviewDeadline.stop();
        permissivePreviewRestart = false;
        permissivePreviewCommand = "";
        permissivePreviewMessageKey = "";
        permissivePreviewFailed = false;
        permissivePreviewLoading = false;
        permissivePreviewStarting = false;
        killProcess(permissivePreviewProcess);
    }

    function failPermissivePreview(key: string): void {
        permissivePreviewDeadline.stop();
        permissivePreviewLoading = false;
        permissivePreviewCommand = "";
        permissivePreviewFailed = true;
        permissivePreviewMessageKey = permissiveReadFailureKey(key);
    }

    function completePermissivePreview(code: int, exitStatus: int, response: string): void {
        permissivePreviewStarting = false;
        if (permissivePreviewRestart) {
            permissivePreviewStart();
            return;
        }
        if (!permissivePreviewLoading)
            return;
        if (code === 0 && exitStatus === 0 && typeof response === "string" && response.length <= 65536) {
            try {
                const parsed = JSON.parse(response);
                if (parsed && typeof parsed === "object" && !Array.isArray(parsed) && typeof parsed.ok === "boolean") {
                    if (!parsed.ok) {
                        failPermissivePreview(permissiveKey(parsed.messageKey));
                        return;
                    }
                    if (permissiveCommandMatches(parsed.command)) {
                        permissivePreviewDeadline.stop();
                        permissivePreviewCommand = parsed.command;
                        // A good answer ends any failure of an earlier one: it is never ready and failed.
                        permissivePreviewFailed = false;
                        permissivePreviewMessageKey = "";
                        permissivePreviewLoading = false;
                        return;
                    }
                }
            } catch (error) {}
        }
        failPermissivePreview("selinux.permissive_read_failed");
    }

    // Reads the list: only the command that is previewed on screen, after the confirmation. False when
    // nothing was started.
    function loadPermissive(): bool {
        // One authorization prompt at a time: not while a change is applied either.
        if (permissiveLoading || permissiveStarting || permissiveRunning || !permissivePreviewReady
                || localBooleansLoading || localBooleansRunning
                || applying || applyProcess.running || actionApplying || actionProcess.running || terminal.running)
            return false;
        permissiveLoading = true;
        permissiveStarting = true;
        permissiveDiscarded = false;
        // What the read runs is the command that was shown. The view closes the confirmation (closeRead in
        // SelinuxSummaryView.qml) and with it clears the preview once the read has started.
        permissiveCommand = permissivePreviewCommand;
        permissiveStatus = "";
        permissiveMessageKey = "";
        permissiveDomains = [];
        permissiveDeadline.restart();
        permissiveProcess.command = [interpreter, "-B", helper, "list-permissive"];
        permissiveProcess.running = true;
        return true;
    }

    // Ends the read for good: its process is killed. Only for the time limit (the helper did not end
    // by itself) and for the destruction of the service; a read that is merely dropped goes through
    // discardPermissive().
    function stopPermissive(): void {
        permissiveDeadline.stop();
        killProcess(permissiveProcess);
        permissiveStarting = false;
        permissiveLoading = false;
        permissiveDiscarded = false;
    }

    // Drops the read in flight without stopping it: the helper cannot be cut off without leaving its
    // authorization prompt open (killing it leaves pkexec alone in its unit), so the process is left to
    // end by itself, the service stays busy until it has (permissiveRunning) and the answer is not
    // taken. The time limit stays armed in case the helper hangs.
    function discardPermissive(): void {
        permissiveDiscarded = permissiveRunning || permissiveStarting;
        permissiveLoading = false;
        if (!permissiveDiscarded)
            permissiveDeadline.stop();
    }

    // The time limit of the read: the helper did not end by itself. A dropped read fails silently.
    function expirePermissive(): void {
        const dropped = permissiveDiscarded;
        stopPermissive();
        if (!dropped)
            failPermissive("selinux.timeout");
    }

    // What the last read said is only true when it was made: closing the window or reloading the page
    // drops the read (its answer is not taken), the preview and the answer, so a list of an earlier
    // moment is never shown as the current one. The next read asks for its authorization again, once
    // the old process is gone.
    function forgetPermissive(): void {
        discardPermissive();
        clearPermissivePreview();
        permissiveStatus = "";
        permissiveDomains = [];
        permissiveMessageKey = "";
        permissiveCommand = "";
        permissiveForgotten();
    }

    // A read changes nothing, so no change is in doubt: any other failure of the helper (for instance
    // `selinux.read_failed`) is the failure of this read, not another text. Four causes keep their own
    // text: the helper does not run as root, there is no way to ask for authorization, the read took
    // too long or its output was too large. The list and the preview of its command both show this key.
    function permissiveReadFailureKey(key: string): string {
        return key === "selinux.root_unsupported" || key === "selinux.privilege_unavailable"
            || key === "selinux.timeout" || key === "selinux.output_too_large"
            ? key : "selinux.permissive_read_failed";
    }

    function failPermissive(key: string): void {
        permissiveStatus = "error";
        permissiveDomains = [];
        permissiveMessageKey = permissiveReadFailureKey(key);
    }

    function completePermissive(code: int, exitStatus: int, response: string): void {
        permissiveDeadline.stop();
        permissiveStarting = false;
        // A dropped read ended by itself: the service is free again and its answer is not taken.
        permissiveDiscarded = false;
        if (!permissiveLoading)
            return;
        permissiveLoading = false;
        if (code === 0 && exitStatus === 0 && typeof response === "string" && response.length <= 262144) {
            try {
                const parsed = JSON.parse(response);
                if (parsed && typeof parsed === "object" && !Array.isArray(parsed) && typeof parsed.ok === "boolean") {
                    if (!parsed.ok) {
                        failPermissive(permissiveKey(parsed.messageKey));
                        return;
                    }
                    const domains = validPermissiveDomains(parsed.domains);
                    if (domains !== null && parsed.messageKey === "" && parsed.command === permissiveCommand) {
                        permissiveDomains = domains;
                        permissiveStatus = "ok";
                        permissiveMessageKey = "";
                        return;
                    }
                }
            } catch (error) {}
        }
        failPermissive("selinux.permissive_read_failed");
    }

    // ---- Booleans with a saved change --------------------------------------------------------

    // A key from the white list, or the failure of this read (never the raw key, never "none").
    function localBooleansKey(value: var): string {
        return typeof value === "string" && errorKeys.includes(value)
            ? value : "selinux.boolean_local_read_failed";
    }

    // The command the helper may show for the read: pkexec and the official program, nothing else.
    function localBooleansCommandMatches(command: var): bool {
        return Contexts.localBooleansCommandMatches(command);
    }

    // The names of a good answer, or null: a list of boolean names (letters, digits and underscores).
    function validLocalBooleanNames(list: var): var {
        if (!Array.isArray(list) || list.length > 2048)
            return null;
        const names = [];
        for (const entry of list) {
            if (typeof entry !== "string" || !/^[A-Za-z][A-Za-z0-9_]{0,127}$/.test(entry))
                return null;
            names.push(entry);
        }
        return names;
    }

    // Asks the helper for the exact command (it runs nothing with privileges). Nothing starts while a
    // read is in progress or its process has not ended. False when nothing was asked.
    function requestLocalBooleansPreview(): bool {
        if (localBooleansLoading || localBooleansStarting || localBooleansRunning || permissiveLoading
                || permissiveStarting || permissiveRunning || applying || applyProcess.running
                || actionApplying || actionProcess.running || terminal.running)
            return false;
        clearLocalBooleansPreview();
        localBooleansPreviewLoading = true;
        localBooleansPreviewDeadline.restart();
        // A process that was just stopped may still be ending: the new one starts when it has.
        if (localBooleansPreviewProcess.running)
            localBooleansPreviewRestart = true;
        else
            localBooleansPreviewStart();
        return true;
    }

    function localBooleansPreviewStart(): void {
        localBooleansPreviewRestart = false;
        localBooleansPreviewStarting = true;
        localBooleansPreviewProcess.command = [interpreter, "-B", helper, "preview-list-local-booleans"];
        localBooleansPreviewProcess.running = true;
    }

    function clearLocalBooleansPreview(): void {
        localBooleansPreviewDeadline.stop();
        localBooleansPreviewRestart = false;
        localBooleansPreviewCommand = "";
        localBooleansPreviewMessageKey = "";
        localBooleansPreviewFailed = false;
        localBooleansPreviewLoading = false;
        localBooleansPreviewStarting = false;
        killProcess(localBooleansPreviewProcess);
    }

    function failLocalBooleansPreview(key: string): void {
        localBooleansPreviewDeadline.stop();
        localBooleansPreviewLoading = false;
        localBooleansPreviewCommand = "";
        localBooleansPreviewFailed = true;
        localBooleansPreviewMessageKey = localBooleansReadFailureKey(key);
    }

    function completeLocalBooleansPreview(code: int, exitStatus: int, response: string): void {
        localBooleansPreviewStarting = false;
        if (localBooleansPreviewRestart) {
            localBooleansPreviewStart();
            return;
        }
        if (!localBooleansPreviewLoading)
            return;
        if (code === 0 && exitStatus === 0 && typeof response === "string" && response.length <= 65536) {
            try {
                const parsed = JSON.parse(response);
                if (parsed && typeof parsed === "object" && !Array.isArray(parsed)
                        && typeof parsed.ok === "boolean") {
                    if (!parsed.ok) {
                        failLocalBooleansPreview(localBooleansKey(parsed.messageKey));
                        return;
                    }
                    if (localBooleansCommandMatches(parsed.command)) {
                        localBooleansPreviewDeadline.stop();
                        localBooleansPreviewCommand = parsed.command;
                        localBooleansPreviewFailed = false;
                        localBooleansPreviewMessageKey = "";
                        localBooleansPreviewLoading = false;
                        return;
                    }
                }
            } catch (error) {}
        }
        failLocalBooleansPreview("selinux.boolean_local_read_failed");
    }

    // Reads the names: only the command that is previewed on screen, after the confirmation. False when
    // nothing was started.
    function loadLocalBooleans(): bool {
        // One authorization prompt at a time: not while a change is applied or the domains are read.
        if (localBooleansLoading || localBooleansStarting || localBooleansRunning
                || !localBooleansPreviewReady || permissiveLoading || permissiveStarting
                || permissiveRunning || applying || applyProcess.running || actionApplying
                || actionProcess.running || terminal.running)
            return false;
        // What the read runs is the command that was shown. It is taken before the state changes: the
        // page closes its confirmation (and clears this preview) as soon as the service is busy.
        const shown = localBooleansPreviewCommand;
        localBooleansCommand = shown;
        localBooleansLoading = true;
        localBooleansStarting = true;
        localBooleansDiscarded = false;
        localBooleansStatus = "";
        localBooleansMessageKey = "";
        localBooleanNames = null;
        localBooleansDeadline.restart();
        localBooleansProcess.command = [interpreter, "-B", helper, "list-local-booleans"];
        localBooleansProcess.running = true;
        return true;
    }

    // Ends the read for good (the time limit and the destruction of the service); a read that is merely
    // dropped goes through discardLocalBooleans().
    function stopLocalBooleans(): void {
        localBooleansDeadline.stop();
        killProcess(localBooleansProcess);
        localBooleansStarting = false;
        localBooleansLoading = false;
        localBooleansDiscarded = false;
    }

    // Drops the read in flight without stopping it (see permissiveDiscarded): the service stays busy until
    // it has ended and its answer is not taken. The time limit stays armed in case the helper hangs.
    function discardLocalBooleans(): void {
        localBooleansDiscarded = localBooleansRunning || localBooleansStarting;
        localBooleansLoading = false;
        if (!localBooleansDiscarded)
            localBooleansDeadline.stop();
    }

    // The time limit of the read: the helper did not end by itself. A dropped read fails silently.
    function expireLocalBooleans(): void {
        const dropped = localBooleansDiscarded;
        stopLocalBooleans();
        if (!dropped)
            failLocalBooleans("selinux.timeout");
    }

    // What the last read said is only true when it was made: reloading the list drops the read, the
    // preview and the names, so a mark of an earlier moment is never shown as the current one.
    function forgetLocalBooleans(): void {
        discardLocalBooleans();
        clearLocalBooleansPreview();
        localBooleansStatus = "";
        localBooleanNames = null;
        localBooleansMessageKey = "";
        localBooleansCommand = "";
        localBooleansForgotten();
    }

    // A read changes nothing: any failure of the helper but four is the failure of this read. The four
    // keep their own text: not root, no way to ask for authorization, the read took too long, its output
    // was too large.
    function localBooleansReadFailureKey(key: string): string {
        return key === "selinux.root_unsupported" || key === "selinux.privilege_unavailable"
            || key === "selinux.timeout" || key === "selinux.output_too_large"
            ? key : "selinux.boolean_local_read_failed";
    }

    function failLocalBooleans(key: string): void {
        localBooleansStatus = "error";
        localBooleanNames = null;
        localBooleansMessageKey = localBooleansReadFailureKey(key);
    }

    function completeLocalBooleans(code: int, exitStatus: int, response: string): void {
        localBooleansDeadline.stop();
        localBooleansStarting = false;
        // A dropped read ended by itself: the service is free again and its answer is not taken.
        localBooleansDiscarded = false;
        if (!localBooleansLoading)
            return;
        localBooleansLoading = false;
        if (code === 0 && exitStatus === 0 && typeof response === "string" && response.length <= 262144) {
            try {
                const parsed = JSON.parse(response);
                if (parsed && typeof parsed === "object" && !Array.isArray(parsed)
                        && typeof parsed.ok === "boolean") {
                    if (!parsed.ok) {
                        failLocalBooleans(localBooleansKey(parsed.messageKey));
                        return;
                    }
                    const names = validLocalBooleanNames(parsed.names);
                    if (names !== null && parsed.messageKey === ""
                            && parsed.command === localBooleansCommand) {
                        localBooleanNames = names;
                        localBooleansStatus = "ok";
                        localBooleansMessageKey = "";
                        return;
                    }
                }
            } catch (error) {}
        }
        failLocalBooleans("selinux.boolean_local_read_failed");
    }

    // ---- Fix of a suggestion and return to enforcing --------------------------------------

    // The request of one safe suggestion of the list on screen, or null.
    function fixRequest(alertId: int, index: int): var {
        const alert = alertsStatus === "ok" ? alerts[alertId] : undefined;
        const entry = alert ? alert.suggestions[index] : undefined;
        if (!entry || entry.kind !== "safe")
            return null;
        return {action: "apply-alert-fix", fields: entry.fields,
            arguments: [alert.labelRule ? "true" : "false", entry.original]};
    }

    // The return to enforcing mode, only from permissive.
    function enforcingRequest(): var {
        return status === "ok" && mode === "permissive"
            ? {action: "set-enforcing", fields: {operation: "enforcing"}, arguments: []} : null;
    }

    // The confirmation of the return to enforcing only stands while the mode is permissive.
    onModeChanged: {
        if (!actionApplying && actionRequest !== null && actionRequest.action === "set-enforcing"
                && enforcingRequest() === null)
            clearActionPreview();
    }

    function sameAction(first: var, second: var): bool {
        return first !== null && second !== null && first.action === second.action
            && JSON.stringify(first.arguments) === JSON.stringify(second.arguments)
            && JSON.stringify(first.fields) === JSON.stringify(second.fields);
    }

    // A fix of a port is compared with `rules` (the port lists of the contexts page, or null when not
    // loaded: the helper then refuses). They stay out of `arguments`, so applying still recognizes the
    // request, and sends the same lists that were previewed.
    function requestFixPreview(alertId: int, index: int, rules: var): void {
        const request = fixRequest(alertId, index);
        if (request !== null)
            request.rules = rules ?? null;
        requestActionPreview(request, "selinux.alert_not_applicable");
    }

    function requestEnforcingPreview(): void {
        requestActionPreview(enforcingRequest(), "selinux.enforcing_unchanged");
    }

    // Asks the helper for the exact commands of `request` (nothing runs with privileges); a null
    // request is refused with `refusal` and nothing is sent.
    function requestActionPreview(request: var, refusal: string): void {
        if (actionApplying)
            return;
        actionRequest = request;
        actionPreview = null;
        actionPreviewFailed = request === null;
        actionPreviewMessageKey = request === null ? refusal : "";
        actionPreviewLoading = request !== null;
        actionPreviewRestart = actionPreviewLoading && actionPreviewProcess.running;
        // actionPreviewStart() starts the limit again; this one covers the wait for a stopped process.
        if (request === null)
            actionPreviewDeadline.stop();
        else
            actionPreviewDeadline.restart();
        if (actionPreviewProcess.running)
            killProcess(actionPreviewProcess);
        else if (request !== null)
            actionPreviewStart();
    }

    function clearActionPreview(): void {
        actionPreviewDeadline.stop();
        actionPreviewRestart = false;
        actionRequest = null;
        actionPreview = null;
        actionPreviewMessageKey = "";
        actionPreviewFailed = false;
        actionPreviewLoading = false;
        actionPreviewStarting = false;
        killProcess(actionPreviewProcess);
    }

    function actionPreviewStart(): void {
        actionPreviewRestart = false;
        actionPreviewStarting = true;
        actionPreviewDeadline.restart();
        actionPreviewProcess.command = [interpreter, "-B", helper,
            actionRequest.action === "set-enforcing" ? "preview-set-enforcing" : "preview-apply-alert-fix",
            ...actionRequest.arguments, ...Contexts.ruleArguments(actionRequest.rules)];
        actionPreviewProcess.running = true;
    }

    function failActionPreview(key: string): void {
        actionPreviewDeadline.stop();
        actionPreviewLoading = false;
        actionPreview = null;
        actionPreviewFailed = true;
        actionPreviewMessageKey = key;
    }

    // The preview of a good answer, or null: the commands must be exactly those of the request.
    function previewedAction(parsed: var, request: var): var {
        const enforcing = request.action === "set-enforcing";
        const commands = enforcing ? [parsed.command] : parsed.commands;
        if (!Alerts.commandsMatch(commands, Alerts.stepsOf(request.fields)))
            return null;
        if (!enforcing && (parsed.operation !== request.fields.operation
                || !Alerts.revertMatches(parsed.revert, request.fields)))
            return null;
        // Only a boolean has a warning: the one of its name and value, as the request states them.
        const boolean = request.fields.operation === "boolean";
        const warning = warningOf(parsed.warningKey, boolean ? request.fields.name : undefined,
                                  boolean ? request.fields.value : undefined);
        if (warning === null)
            return null;
        return {commands: commands.slice(), revert: enforcing ? null : parsed.revert ?? null, warningKey: warning};
    }

    function completeActionPreview(code: int, exitStatus: int, response: string): void {
        actionPreviewStarting = false;
        if (actionPreviewRestart) {
            actionPreviewStart();
            return;
        }
        if (!actionPreviewLoading)
            return;
        if (code === 0 && exitStatus === 0 && typeof response === "string" && response.length <= 65536) {
            try {
                const parsed = JSON.parse(response);
                if (parsed && typeof parsed === "object" && !Array.isArray(parsed) && typeof parsed.ok === "boolean") {
                    if (!parsed.ok) {
                        failActionPreview(errorKey(parsed.messageKey));
                        return;
                    }
                    const preview = previewedAction(parsed, actionRequest);
                    if (preview !== null) {
                        actionPreviewDeadline.stop();
                        actionPreview = preview;
                        actionPreviewLoading = false;
                        return;
                    }
                }
            } catch (error) {}
        }
        failActionPreview("selinux.read_failed");
    }

    function applyFix(alertId: int, index: int): bool {
        return applyActionRequest(fixRequest(alertId, index));
    }

    function applyEnforcing(): bool {
        return applyActionRequest(enforcingRequest());
    }

    // Runs only the request whose exact commands are previewed on screen. False when nothing started.
    function applyActionRequest(request: var): bool {
        if (actionApplying || actionProcess.running || applying || applyProcess.running || terminal.running
                || permissiveLoading || permissiveRunning || localBooleansLoading
                || localBooleansRunning || !actionPreviewReady || !sameAction(request, actionRequest))
            return false;
        if (request.action === "apply-alert-fix") {
            keptFix = null;
            followVia = "";
        } else if (lastAction !== null && lastAction.action === "apply-alert-fix") {
            keptFix = {applying: false, ok: actionOk, partial: actionPartial, key: actionMessageKey,
                revert: actionRevert, retry: actionRetry, relabel: actionRelabelRetry, terminal: null};
        }
        actionApplying = true;
        actionApplyStarting = true;
        actionApplyTimedOut = false;
        actionOk = false;
        actionPartial = false;
        actionRevert = null;
        actionRetry = null;
        actionRelabelRetry = null;
        actionMessageKey = "";
        lastAction = {action: request.action, fields: request.fields, revert: actionPreview.revert};
        actionDeadline.interval = Alerts.deadlineSeconds(request.fields) * 1000 + actionMarginMs;
        actionDeadline.restart();
        actionProcess.command = [interpreter, "-B", helper, request.action, ...request.arguments,
            ...Contexts.ruleArguments(actionRequest.rules)];
        actionProcess.running = true;
        if (request.fields.operation === "port")
            portRulesTouched();
        return true;
    }

    function stopAction(): void {
        actionDeadline.stop();
        killProcess(actionProcess);
        actionApplyStarting = false;
        actionApplying = false;
    }

    // The change of mode lasts until the next restart: with the boot configuration in permissive mode
    // or disabled the confirmation says so, and so does the result (see `appliedMessageKey`).
    function enforcingConfirmNoticeKey(): string {
        return configMode === "permissive" ? "selinux.enforcing_confirm_restart"
            : configMode === "disabled" ? "selinux.enforcing_confirm_disabled" : "";
    }

    function appliedMessageKey(key: string): string {
        if (key !== "selinux.enforcing_applied")
            return key;
        return configMode === "permissive" ? "selinux.enforcing_applied_until_restart"
            : configMode === "disabled" ? "selinux.enforcing_applied_disabled" : key;
    }

    function failAction(key: string): void {
        actionOk = false;
        actionMessageKey = key;
    }

    // Part of the change applied, or it is not known whether it did (`answer` null): the way back
    // stays, and so does what is left to ask for again.
    function markActionPartial(answer: var): void {
        if (lastAction === null)
            return;
        const retries = Alerts.retriesOf(lastAction.fields, answer);
        actionPartial = true;
        actionRevert = lastAction.revert;
        actionRetry = retries.retry;
        actionRelabelRetry = retries.relabelRetry;
    }

    // The outcome of a change that ran is not known: the interface gave up waiting (`key`
    // "selinux.timeout"), or the helper died or answered something unreadable.
    function failUnknownAction(key: string): void {
        failAction(key);
        markActionPartial(null);
    }

    // The key of a change that never started: nothing ran, so nothing changed.
    function actionFailureKey(): string {
        return lastAction !== null && lastAction.action === "set-enforcing"
            ? "selinux.mode_failed" : "selinux.apply_failed";
    }

    // The confirmation is closed. Whatever the outcome, what this service shows and the change may
    // have touched (the mode or the booleans) is read again; it keeps no file contexts or ports. The
    // summary read (refresh) forgets the permissive domains read before.
    function afterAction(): void {
        clearActionPreview();
        if (lastAction === null)
            return;
        if (lastAction.fields.operation === "enforcing")
            refresh();
        else if (lastAction.fields.operation === "boolean")
            loadBooleans();
        else if (lastAction.fields.operation === "port")
            portRulesTouched();
    }

    function completeAction(code: int, exitStatus: int, response: string): void {
        actionDeadline.stop();
        actionApplyStarting = false;
        actionApplying = false;
        if (actionApplyTimedOut)
            return;
        let handled = false;
        if (code === 0 && exitStatus === 0 && typeof response === "string" && response.length <= 65536) {
            try {
                const parsed = JSON.parse(response);
                if (parsed && typeof parsed === "object" && !Array.isArray(parsed) && typeof parsed.ok === "boolean"
                        && lastAction !== null
                        && (!parsed.ok || parsed.messageKey === Alerts.appliedKeyOf(lastAction.fields))) {
                    handled = true;
                    if (parsed.ok) {
                        actionOk = true;
                        actionMessageKey = appliedMessageKey(parsed.messageKey);
                        actionRevert = lastAction.revert;
                    } else {
                        failAction(errorKey(parsed.messageKey));
                        // A single command that was cut off does not say whether it finished.
                        if (parsed.partial === true)
                            markActionPartial(parsed);
                        else if (uncertainKeys.includes(actionMessageKey))
                            markActionPartial(null);
                    }
                }
            } catch (error) {}
        }
        if (!handled)
            failUnknownAction("selinux.interrupted");
        afterAction();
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

    Timer {
        id: alertsDeadline
        interval: service.alertsTimeoutMs
        repeat: false
        onTriggered: {
            service.stopAlerts();
            service.failAlerts("selinux.timeout");
        }
    }

    Timer {
        id: actionPreviewDeadline
        interval: service.actionPreviewTimeoutMs
        repeat: false
        onTriggered: {
            service.actionPreviewRestart = false;
            service.failActionPreview("selinux.timeout");
            service.killProcess(actionPreviewProcess);
        }
    }

    // After a time-out the fix may still have been applied: the message says so.
    Timer {
        id: actionDeadline
        repeat: false
        onTriggered: {
            service.actionApplyTimedOut = true;
            service.stopAction();
            service.failUnknownAction("selinux.timeout");
            service.afterAction();
        }
    }

    Timer {
        id: permissivePreviewDeadline
        interval: service.permissivePreviewTimeoutMs
        repeat: false
        onTriggered: {
            service.permissivePreviewRestart = false;
            service.failPermissivePreview("selinux.timeout");
            service.killProcess(permissivePreviewProcess);
        }
    }

    // After the limit the answer is not waited for: the list is an error, never an empty one.
    Timer {
        id: permissiveDeadline
        interval: service.permissiveTimeoutMs
        repeat: false
        onTriggered: service.expirePermissive()
    }

    Process {
        id: permissivePreviewProcess
        stdinEnabled: false
        stdout: StdioCollector { id: permissivePreviewOutput }
        onStarted: service.permissivePreviewStarting = false
        onRunningChanged: {
            if (!running && service.permissivePreviewStarting) {
                service.permissivePreviewStarting = false;
                if (service.permissivePreviewRestart)
                    service.permissivePreviewStart();
                else if (service.permissivePreviewLoading)
                    service.failPermissivePreview("selinux.permissive_read_failed");
            }
        }
        onExited: (code, exitStatus) => service.completePermissivePreview(code, exitStatus,
            permissivePreviewOutput.text)
    }

    Process {
        id: permissiveProcess
        stdinEnabled: false
        stdout: StdioCollector { id: permissiveOutput }
        onStarted: service.permissiveStarting = false
        onRunningChanged: {
            if (running)
                return;
            // A dropped read that is gone has nothing to say: the service is free again.
            const dropped = service.permissiveDiscarded;
            service.permissiveDiscarded = false;
            if (dropped)
                permissiveDeadline.stop();
            if (service.permissiveStarting) {
                permissiveDeadline.stop();
                service.permissiveStarting = false;
                if (!dropped) {
                    service.permissiveLoading = false;
                    service.failPermissive("selinux.permissive_read_failed");
                }
            }
        }
        // A read that was stopped (time limit) or dropped (window closed) says nothing when its
        // process ends.
        onExited: (code, exitStatus) => service.completePermissive(code, exitStatus, permissiveOutput.text)
    }

    Timer {
        id: localBooleansPreviewDeadline
        interval: service.localBooleansPreviewTimeoutMs
        repeat: false
        onTriggered: {
            service.localBooleansPreviewRestart = false;
            service.failLocalBooleansPreview("selinux.timeout");
            service.killProcess(localBooleansPreviewProcess);
        }
    }

    // After the limit the answer is not waited for: the names are an error, never an empty list.
    Timer {
        id: localBooleansDeadline
        interval: service.localBooleansTimeoutMs
        repeat: false
        onTriggered: service.expireLocalBooleans()
    }

    Process {
        id: localBooleansPreviewProcess
        stdinEnabled: false
        stdout: StdioCollector { id: localBooleansPreviewOutput }
        onStarted: service.localBooleansPreviewStarting = false
        onRunningChanged: {
            if (!running && service.localBooleansPreviewStarting) {
                service.localBooleansPreviewStarting = false;
                if (service.localBooleansPreviewRestart)
                    service.localBooleansPreviewStart();
                else if (service.localBooleansPreviewLoading)
                    service.failLocalBooleansPreview("selinux.boolean_local_read_failed");
            }
        }
        onExited: (code, exitStatus) => service.completeLocalBooleansPreview(code, exitStatus,
            localBooleansPreviewOutput.text)
    }

    Process {
        id: localBooleansProcess
        stdinEnabled: false
        stdout: StdioCollector { id: localBooleansOutput }
        onStarted: service.localBooleansStarting = false
        onRunningChanged: {
            if (running)
                return;
            // A dropped read that is gone has nothing to say: the service is free again.
            const dropped = service.localBooleansDiscarded;
            service.localBooleansDiscarded = false;
            if (dropped)
                localBooleansDeadline.stop();
            if (service.localBooleansStarting) {
                localBooleansDeadline.stop();
                service.localBooleansStarting = false;
                if (!dropped) {
                    service.localBooleansLoading = false;
                    service.failLocalBooleans("selinux.boolean_local_read_failed");
                }
            }
        }
        // A read that was stopped (time limit) or dropped (reload) says nothing when its process ends.
        onExited: (code, exitStatus) => service.completeLocalBooleans(code, exitStatus,
            localBooleansOutput.text)
    }

    Process {
        id: alertsProcess
        stdinEnabled: false
        stdout: StdioCollector { id: alertsCollector }
        onStarted: service.alertsStarting = false
        onRunningChanged: {
            if (!running && service.alertsStarting) {
                alertsDeadline.stop();
                service.alertsStarting = false;
                service.alertsLoading = false;
                service.failAlerts("selinux.read_failed");
            }
        }
        onExited: (code, exitStatus) => service.applyAlertsOutput(code, exitStatus, alertsCollector.text)
    }

    Process {
        id: actionPreviewProcess
        stdinEnabled: false
        stdout: StdioCollector { id: actionPreviewOutput }
        onStarted: service.actionPreviewStarting = false
        onRunningChanged: {
            if (!running && service.actionPreviewStarting) {
                service.actionPreviewStarting = false;
                if (service.actionPreviewRestart)
                    service.actionPreviewStart();
                else if (service.actionPreviewLoading)
                    service.failActionPreview("selinux.read_failed");
            }
        }
        onExited: (code, exitStatus) => service.completeActionPreview(code, exitStatus, actionPreviewOutput.text)
    }

    Process {
        id: actionProcess
        stdinEnabled: false
        stdout: StdioCollector { id: actionOutput }
        onStarted: service.actionApplyStarting = false
        onRunningChanged: {
            if (!running && service.actionApplyStarting) {
                actionDeadline.stop();
                service.actionApplyStarting = false;
                service.actionApplying = false;
                service.failAction(service.actionFailureKey());
            }
        }
        onExited: (code, exitStatus) => service.completeAction(code, exitStatus, actionOutput.text)
    }

    Process {
        id: process
        stdinEnabled: false
        stdout: StdioCollector { id: output }
        onStarted: service.starting = false
        onRunningChanged: {
            if (!running && service.refreshRestart) {
                service.summaryStart();
            } else if (!running && service.starting) {
                deadline.stop();
                service.starting = false;
                service.loading = false;
                service.failRead("selinux.read_failed");
            }
        }
        // A read that was stopped (window closed, time limit) says nothing when its process ends.
        onExited: (code, exitStatus) => {
            if (service.refreshRestart)
                service.summaryStart();
            else if (service.loading)
                service.applyOutput(code, exitStatus, output.text);
        }
    }

    Process {
        id: booleansProcess
        stdinEnabled: false
        stdout: StdioCollector { id: booleansOutput }
        onStarted: service.booleansStarting = false
        onRunningChanged: {
            if (!running && service.booleansRestart) {
                service.booleansStart();
            } else if (!running && service.booleansStarting) {
                booleansDeadline.stop();
                service.booleansStarting = false;
                service.booleansLoading = false;
                service.failBooleans("selinux.read_failed");
            }
        }
        onExited: (code, exitStatus) => {
            if (service.booleansRestart)
                service.booleansStart();
            else if (service.booleansLoading)
                service.applyBooleansOutput(code, exitStatus, booleansOutput.text);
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
        // The terminal was closed. What it did is not known here: that is said, and the list is read.
        onExited: {
            service.booleanTerminalDone = true;
            service.applyMessageKey = "selinux.boolean_terminal_done";
            service.loadBooleans();
        }
    }
}
