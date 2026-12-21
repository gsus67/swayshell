pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Io

// Read-only SELinux state. Nothing runs until refresh() is called (the Security
// window does it when it opens on the page); the helper only reads and never
// changes the mode. Any answer that is not the exact shape of the helper's JSON
// is discarded and shown as a read failure.
Scope {
    id: service

    // The program, the helper and the time limit are properties only so that a test can point
    // them at a slow helper or a missing interpreter; nothing else changes them.
    property string interpreter: "/usr/bin/python3"
    property string helper: Quickshell.shellPath("core/selinux_cli.py")
    property int timeoutMs: 15000

    // The only error keys the helper may answer with. Any other value (an unknown key, or the
    // key of a text that is not an error) is shown as a read failure, never as the raw key.
    readonly property var errorKeys: ["selinux.read_failed", "selinux.timeout", "selinux.output_too_large",
        "selinux.root_unsupported", "selinux.action_invalid", "selinux.unavailable"]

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

    Component.onDestruction: stopProcess()

    function stopProcess(): void {
        deadline.stop();
        if (process.running) {
            if (Number(process.processId) > 0)
                process.signal(9);
            else
                process.running = false;
        }
        starting = false;
        loading = false;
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
}
