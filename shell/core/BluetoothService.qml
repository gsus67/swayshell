import QtQuick
import qs.core as Core
import "HardwareModel.js" as Model

Item {
    id: service
    required property var settings
    // Nothing is looked for or read at startup. The status is read, and then repeated, only while an
    // owner asks for it (`watching`) or a panel showing it is open (watch()/unwatch()).
    property bool watching: false
    property int viewers: 0
    property var snapshot: null
    // Optimistic like the Night Light tool: the module counts as available (its widget is shown) until
    // a look at the tool or a read proves otherwise.
    property bool failed: false
    readonly property bool available: !runner.missing && !failed
    readonly property bool known: snapshot !== null
    readonly property bool powered: known && snapshot.powered
    readonly property var devices: known ? snapshot.devices : []
    readonly property bool busy: runner.busy || stage !== ""
    property string stage: ""
    property string showOutput: ""
    property string knownOutput: ""
    property string pairedOutput: ""
    property string connectedOutput: ""
    property bool devicesPending: false
    property double nextAttempt: 0
    property int retryDelay: 30000
    property string messageKey: ""
    readonly property string message: Core.I18n.t(messageKey)
    function watch(): void { viewers++; }
    function unwatch(): void { viewers = Math.max(0, viewers - 1); }
    function failure(): void {
        failed = true;
        if (snapshot !== null) snapshot = null;
        stage = "";
        nextAttempt = Date.now() + retryDelay;
        retryDelay = Math.min(300000, retryDelay * 2);
    }
    function start(kind, args): bool {
        stage = kind;
        if (runner.run(args)) return true;
        stage = "";
        if (kind === "action") messageKey = "common.start_failed";
        else failure();
        return false;
    }
    function refresh(): void {
        if (runner.missing || busy || Date.now() < nextAttempt) return;
        start("show", ["show"]);
    }
    function refreshDevices(): void {
        devicesPending = true;
        refresh();
    }
    function setPower(): void {
        if (!known || busy) return;
        start("action", ["power", powered ? "off" : "on"]);
    }
    function toggleDevice(address): void {
        if (!known || !powered || busy) return;
        const device = devices.find(row => row.address === address);
        const args = device ? Model.deviceArgs(device.connected ? "disconnect" : "connect", address, devices) : null;
        if (args) start("action", args);
    }
    function publish(): void {
        const next = Model.bluetooth(showOutput, knownOutput, pairedOutput, connectedOutput);
        stage = "";
        if (next === null) { failure(); return; }
        failed = false;
        if (JSON.stringify(snapshot) !== JSON.stringify(next)) snapshot = next;
        retryDelay = 30000; nextAttempt = 0;
    }
    LocalRunner {
        id: runner
        executable: "/usr/bin/bluetoothctl"
        onFinished: (code, data) => {
            if (service.stage === "action") {
                service.messageKey = code === 0 ? "" : "common.operation_failed";
                service.stage = "";
                if (code === 0) service.refreshDevices();
                return;
            }
            if (code !== 0) { service.failure(); return; }
            if (service.stage === "show") {
                if (!Model.bluetooth(data, "", "", "")) { service.failure(); return; }
                service.showOutput = data;
                if (service.devicesPending) {
                    service.devicesPending = false;
                    service.start("devices", ["devices"]);
                } else service.publish();
            } else if (service.stage === "devices") {
                service.knownOutput = data; service.start("paired", ["devices", "Paired"]);
            } else if (service.stage === "paired") {
                service.pairedOutput = data; service.start("connected", ["devices", "Connected"]);
            } else if (service.stage === "connected") {
                service.connectedOutput = data; service.publish();
            }
            if (!service.busy && service.devicesPending) service.refresh();
        }
    }
    Timer {
        interval: Math.max(5, Model.interval(service.settings.interval)) * 1000
        // Also retried after a failed read, so a widget hidden by it (`available` false) comes back once the
        // wait of failure()/nextAttempt has passed; never before a failure, and never when the tool is missing.
        running: service.watching || service.viewers > 0 || (service.failed && !runner.missing)
        repeat: true; triggeredOnStart: true
        onTriggered: service.refresh()
    }
}
