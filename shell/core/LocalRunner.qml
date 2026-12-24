import QtQuick
import Quickshell.Io

// Single bounded child, with a one-time existence probe. Callers supply allowlisted arguments.
// Nothing runs at creation: the probe starts when a caller asks with check(), or just before the
// first run() when no check has been made. `missing` is true only once the probe found no executable;
// a probe that outlasts its deadline (or is ended by a signal) ends the pending run with finished(-1),
// leaves `checked` false and emits probeEnded(), so a caller that only called check() and waits for
// `checked` learns that nothing was decided and can drop its wait. The next check() or run() asks again.
// A `declared` runner is for a tool that the system always has (swaymsg ships with Sway): it never
// probes, and run() starts it at once.
Item {
    id: runner
    required property string executable
    property bool declared: false
    property bool checked: false
    property bool exists: false
    readonly property bool missing: checked && !exists
    property bool busy: false
    property bool failed: false
    property string output: ""
    property int outputLimit: 65536
    property int remaining: 0
    property int timeoutMs: 15000
    property var pendingArgs: null
    property var input: null // text for the child's stdin; without it stdin stays closed
    property bool lapsing: false // the deadline signalled the probe, which has not exited yet
    property bool recheck: false // a check() arrived while the signalled probe was closing: ask again once it exits
    signal finished(int code, string data)
    signal probeEnded() // the probe ended without an answer: `checked` stays false
    function check(): void {
        if (checked) return;
        if (probe.running) { if (lapsing) recheck = true; return; }
        probeDeadline.restart(); probe.running = true;
    }
    function run(args, stdinText): bool {
        if (missing || busy || child.running) return false;
        output = ""; remaining = outputLimit; failed = false; busy = true; input = stdinText ?? null;
        if (checked || declared) { launch(args); return true; }
        // The first run waits for the existence probe; a missing executable ends it with finished(-1).
        pendingArgs = args; deadline.restart(); check();
        return true;
    }
    function launch(args): void {
        child.command = [executable].concat(args); child.stdinEnabled = input !== null;
        deadline.restart(); child.running = true;
    }
    function probed(): void {
        const args = pendingArgs;
        if (args === null) return;
        pendingArgs = null;
        if (exists && busy && !failed) launch(args);
        else { failed = true; complete(-1); }
    }
    // The probe ended without deciding: end the pending run and tell those who wait for `checked`.
    function undecided(): void {
        probed();
        probeEnded();
    }
    function collect(data, stdout): void {
        if (!busy || failed) return;
        remaining -= data.length * 4;
        if (remaining < 0) abort();
        else if (stdout) output += data;
    }
    function abort(): void {
        failed = true;
        if (pendingArgs !== null) { pendingArgs = null; complete(-1); }
        else if (child.running && Number(child.processId) > 0) child.signal(9);
        else { child.running = false; complete(-1); }
    }
    function complete(code): void {
        if (!busy) return;
        deadline.stop(); busy = false; input = null;
        const data = failed ? "" : output;
        output = "";
        finished(failed ? -1 : code, data);
    }
    Component.onDestruction: {
        if (child.running && Number(child.processId) > 0) child.signal(9);
    }
    Timer { id: deadline; interval: runner.timeoutMs; onTriggered: runner.abort() }
    Timer {
        id: probeDeadline; interval: 1500
        onTriggered: {
            // A slow answer is no answer: the probe is stopped and nothing is recorded, so the next
            // check() or run() asks again instead of treating the tool as missing for good.
            if (probe.running && Number(probe.processId) > 0) { runner.lapsing = true; probe.signal(9); }
            else probe.running = false;
            runner.undecided();
        }
    }
    Process {
        id: probe
        command: ["/usr/bin/test", "-x", runner.executable]
        stdinEnabled: false
        onExited: (code, status) => {
            probeDeadline.stop();
            const lapsed = runner.lapsing;
            const again = runner.recheck || runner.pendingArgs !== null;
            runner.lapsing = false; runner.recheck = false;
            // Ended by a signal (the deadline's, or someone else's): it says nothing about the tool.
            if (status !== 0) {
                // The deadline already reported it; a check() or a run() that arrived while the killed probe
                // was still closing gets a new probe instead of waiting for a `checked` that never comes.
                if (lapsed) { if (again) runner.check(); }
                // Someone else's signal: a pending run ends with finished(-1) at once and the next ask looks again.
                else runner.undecided();
                return;
            }
            runner.exists = code === 0; runner.checked = true;
            runner.probed();
        }
    }
    Process {
        id: child
        stdinEnabled: false
        onStarted: if (runner.input !== null) { write(runner.input); stdinEnabled = false; }
        environment: ({LC_ALL: "C", LANG: "C"})
        stdout: SplitParser { splitMarker: ""; onRead: data => runner.collect(data, true) }
        stderr: SplitParser { splitMarker: ""; onRead: data => runner.collect(data, false) }
        onExited: (code, status) => runner.complete(status === 0 ? code : -1)
    }
}
