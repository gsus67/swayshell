import QtQuick
import qs.core as Core
import "HardwareModel.js" as Model

Item {
    id: service
    required property var settings
    // The status is read only while this is true: the loose module reads it from the start (the user
    // enabled it), the controls panel only while a panel is open.
    property bool watching: true
    property var snapshot: null
    readonly property bool available: runner.exists && snapshot !== null
    readonly property bool powered: available && snapshot.powered
    readonly property var devices: available ? snapshot.devices : []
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
    function failure(): void {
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
        if (!available || busy) return;
        start("action", ["power", powered ? "off" : "on"]);
    }
    function toggleDevice(address): void {
        if (!available || !powered || busy) return;
        const device = devices.find(row => row.address === address);
        const args = device ? Model.deviceArgs(device.connected ? "disconnect" : "connect", address, devices) : null;
        if (args) start("action", args);
    }
    function publish(): void {
        const next = Model.bluetooth(showOutput, knownOutput, pairedOutput, connectedOutput);
        stage = "";
        if (next === null) { failure(); return; }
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
        running: service.watching; repeat: true; triggeredOnStart: true
        onTriggered: service.refresh()
    }
}
