import QtQuick
import qs.core

// Asks the compositor whether an output offers a gamma ramp. It runs only when the user opens the
// controls (QuickSettings loads it when the panel opens and calls refresh on later openings): never at
// startup, never on close and never on a timer.
Item {
    id: probe

    // Unknown until a check says otherwise: the Night Light tool being installed is what the shell declares.
    property bool supported: true
    property bool waiting: false
    readonly property bool busy: runner.busy || waiting
    readonly property url helper: Qt.resolvedUrl("gamma_probe.py")

    function refresh(): void {
        const url = helper.toString();
        if (!url.startsWith("file:///"))
            return;
        if (!runner.checked) {
            // The runner reports whether Python exists first; the check starts then.
            waiting = true;
            runner.check();
            return;
        }
        waiting = false;
        runner.run(["-I", decodeURIComponent(url.slice(7))]);
    }

    Component.onCompleted: refresh()

    LocalRunner {
        id: runner
        executable: "/usr/bin/python3"
        timeoutMs: 2500
        onCheckedChanged: if (checked && probe.waiting) probe.refresh()
        // A check that decided nothing (too slow, or ended by a signal) must not leave the controls
        // waiting: `supported` stays as it was and the next opening asks again.
        onProbeEnded: probe.waiting = false
        onFinished: code => probe.supported = code === 0
    }
}
