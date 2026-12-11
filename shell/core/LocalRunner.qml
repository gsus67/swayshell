import QtQuick
import Quickshell.Io

// Single bounded child, with a one-time existence probe. Callers supply allowlisted arguments.
Item {
    id: runner
    required property string executable
    property bool checked: false
    property bool exists: false
    property bool busy: false
    property bool failed: false
    property string output: ""
    property int outputLimit: 65536
    property int remaining: 0
    property int timeoutMs: 15000
    signal finished(int code, string data)
    function run(args): bool {
        if (!exists || busy || child.running) return false;
        output = ""; remaining = outputLimit; failed = false; busy = true;
        child.command = [executable].concat(args);
        deadline.restart(); child.running = true;
        return true;
    }
    function collect(data, stdout): void {
        if (!busy || failed) return;
        remaining -= data.length * 4;
        if (remaining < 0) abort();
        else if (stdout) output += data;
    }
    function abort(): void {
        failed = true;
        if (child.running && Number(child.processId) > 0) child.signal(9);
        else { child.running = false; complete(-1); }
    }
    function complete(code): void {
        if (!busy) return;
        deadline.stop(); busy = false;
        const data = failed ? "" : output;
        output = "";
        finished(failed ? -1 : code, data);
    }
    Component.onDestruction: {
        if (child.running && Number(child.processId) > 0) child.signal(9);
    }
    Timer { id: deadline; interval: runner.timeoutMs; onTriggered: runner.abort() }
    Timer {
        id: probeDeadline; interval: 1500; running: true
        onTriggered: {
            if (probe.running && Number(probe.processId) > 0) probe.signal(9);
            runner.checked = true;
        }
    }
    Process {
        id: probe
        command: ["/usr/bin/test", "-x", runner.executable]
        stdinEnabled: false
        running: true
        onExited: (code, status) => {
            probeDeadline.stop(); runner.exists = status === 0 && code === 0; runner.checked = true;
        }
    }
    Process {
        id: child
        stdinEnabled: false
        environment: ({LC_ALL: "C", LANG: "C"})
        stdout: SplitParser { splitMarker: ""; onRead: data => runner.collect(data, true) }
        stderr: SplitParser { splitMarker: ""; onRead: data => runner.collect(data, false) }
        onExited: (code, status) => runner.complete(status === 0 ? code : -1)
    }
}
