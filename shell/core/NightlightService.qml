import QtQuick
import Quickshell
import Quickshell.Io
import "HardwareModel.js" as Model

Item {
    id: service
    required property var settings
    property bool moduleEnabled: true
    // Not looked for at startup: the module counts as available until a probe finds neither tool.
    readonly property bool available: !(wlsunset.missing && gammastep.missing)
    // Both explicit checks are done (check() asks for them): only then is `available` a proven answer.
    readonly property bool checked: wlsunset.checked && gammastep.checked
    readonly property bool active: child.running
    property int retryDelay: 30000
    property bool requested: false
    property bool restartPending: false
    readonly property int configuredTemperature: Model.temperature(settings.temperature)
    property int temperatureOverride: 0
    readonly property int targetTemperature: temperatureOverride || configuredTemperature
    onConfiguredTemperatureChanged: temperatureOverride = 0
    onTargetTemperatureChanged: {
        if (child.running && requested) {
            stop(); restartPending = true;
        }
    }
    property int remaining: 16384
    property bool startPending: false
    onModuleEnabledChanged: if (!moduleEnabled) stop()
    // The tools are looked for when a panel that shows this module opens (its own panel or the opened
    // controls) or when the user turns it on, never at startup.
    function check(): void {
        wlsunset.check(); gammastep.check();
    }
    // Both probes are done: finish the start that was waiting for them.
    function probed(): void {
        if (!startPending || !wlsunset.checked || !gammastep.checked) return;
        startPending = false;
        toggleLater.start();
    }
    function setTemperature(kelvin: int): void {
        temperatureOverride = Model.temperature(kelvin);
    }
    function stop(): void {
        restartPending = false; requested = false; startPending = false;
        if (child.running) {
            if (Number(child.processId) > 0) child.signal(15);
            else child.running = false;
            stopDeadline.restart();
        }
    }
    function toggle(): void {
        if (child.running) { stop(); return; }
        if (!moduleEnabled || stopDeadline.running || !available || retryWait.running) return;
        // The tools are looked for just before the first start; probed() calls toggle() again.
        if (!wlsunset.checked || !gammastep.checked) { startPending = true; check(); return; }
        // wlsunset requires day > night. Keep both endpoints in the validated range.
        // The runtime directory is private to this user. flock survives a shell reload
        // with its child and refuses another owned instance without probing /proc.
        const runtime = Quickshell.env("XDG_RUNTIME_DIR");
        if (!runtime || runtime[0] !== "/") return;
        child.command = ["/usr/bin/flock", "--nonblock", "--no-fork", runtime + "/swayshell-nightlight.lock"]
            .concat(Model.nightlightCommand(wlsunset.exists, targetTemperature));
        remaining = 16384; requested = true;
        child.running = true;
        startDeadline.restart();
    }
    function discard(data): void {
        remaining -= data.length * 4;
        if (remaining < 0 && child.running && Number(child.processId) > 0) child.signal(9);
    }
    Component.onDestruction: {
        if (child.running && Number(child.processId) > 0) child.signal(15);
    }
    LocalRunner {
        id: wlsunset
        executable: "/usr/bin/wlsunset"
        onCheckedChanged: service.probed()
        onProbeEnded: service.probeLapsed()
    }
    LocalRunner {
        id: gammastep
        executable: "/usr/bin/gammastep"
        onCheckedChanged: service.probed()
        onProbeEnded: service.probeLapsed()
    }
    // A check that decided nothing (too slow, or ended by a signal) drops the start that waited for it,
    // so the switch is not left dead: pressing it again asks again.
    function probeLapsed(): void {
        startPending = false;
    }
    // A deferred toggle() that is dropped with the service.
    Timer {
        id: toggleLater; interval: 0
        onTriggered: service.toggle()
    }
    Timer {
        id: startDeadline; interval: 1500
        onTriggered: {
            if (child.running && Number(child.processId) <= 0) {
                child.running = false;
                retryWait.interval = service.retryDelay;
                retryWait.restart();
                service.retryDelay = Math.min(300000, service.retryDelay * 2);
                service.requested = false;
            }
        }
    }
    Timer {
        id: stopDeadline; interval: 1500
        onTriggered: if (child.running && Number(child.processId) > 0) child.signal(9)
    }
    // Counts elapsed time, so a clock set back cannot stretch the wait after a failed start or an unexpected exit.
    Timer { id: retryWait }
    Process {
        id: child
        stdinEnabled: false
        environment: ({LC_ALL: "C", LANG: "C"})
        stdout: SplitParser { splitMarker: ""; onRead: data => service.discard(data) }
        stderr: SplitParser { splitMarker: ""; onRead: data => service.discard(data) }
        onExited: (code, status) => {
            startDeadline.stop();
            stopDeadline.stop();
            if (service.requested) {
                retryWait.interval = service.retryDelay;
                retryWait.restart();
                service.retryDelay = Math.min(300000, service.retryDelay * 2);
            } else service.retryDelay = 30000;
            service.requested = false;
            if (service.restartPending) {
                service.restartPending = false;
                toggleLater.start();
            }
        }
    }
}
