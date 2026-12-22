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
    property double nextAttempt: 0
    // When nextAttempt was set: a clock that reads earlier than this was set back.
    property double attemptMarkedAt: 0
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
        Qt.callLater(toggle);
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
        // Set back, the clock would stretch the wait up to the old time: drop it.
        if (Date.now() < attemptMarkedAt) nextAttempt = 0;
        if (!moduleEnabled || stopDeadline.running || !available || Date.now() < nextAttempt) return;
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
    LocalRunner { id: wlsunset; executable: "/usr/bin/wlsunset"; onCheckedChanged: service.probed() }
    LocalRunner { id: gammastep; executable: "/usr/bin/gammastep"; onCheckedChanged: service.probed() }
    Timer {
        id: startDeadline; interval: 1500
        onTriggered: {
            if (child.running && Number(child.processId) <= 0) {
                child.running = false;
                service.attemptMarkedAt = Date.now();
                service.nextAttempt = service.attemptMarkedAt + service.retryDelay;
                service.retryDelay = Math.min(300000, service.retryDelay * 2);
                service.requested = false;
            }
        }
    }
    Timer {
        id: stopDeadline; interval: 1500
        onTriggered: if (child.running && Number(child.processId) > 0) child.signal(9)
    }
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
                service.attemptMarkedAt = Date.now();
                service.nextAttempt = service.attemptMarkedAt + service.retryDelay;
                service.retryDelay = Math.min(300000, service.retryDelay * 2);
            } else service.retryDelay = 30000;
            service.requested = false;
            if (service.restartPending) {
                service.restartPending = false;
                Qt.callLater(service.toggle);
            }
        }
    }
}
