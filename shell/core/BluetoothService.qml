import QtQuick
import Quickshell
import Quickshell.Io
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
    // Searching and pairing run in bluetooth_helper.py (BlueZ over D-Bus, with our own pairing agent), only
    // on the user's action: a search ends by itself after its time limit, and both end when nobody looks.
    readonly property bool canPair: true
    property string helper: Quickshell.shellPath("core/bluetooth_helper.py")
    readonly property bool searching: scanner.running
    readonly property bool pairing: pairer.running
    property bool scanWanted: false
    property bool pairWanted: false
    property var found: []
    property var prompt: null
    property string target: ""
    property string targetName: ""
    onWatchingChanged: if (!watching && viewers === 0) release()
    function watch(): void { viewers++; }
    function unwatch(): void {
        viewers = Math.max(0, viewers - 1);
        if (viewers === 0 && !watching) release();
    }
    function search(): void {
        if (!known || !powered || scanner.running || pairer.running) return;
        found = [];
        messageKey = "";
        scanWanted = true;
        scanner.command = ["/usr/bin/python3", "-B", helper, "scan"];
        scanner.running = true;
    }
    function stopSearch(): void {
        scanWanted = false;
        scanner.running = false;
    }
    function pair(address): void {
        if (!known || !powered || pairer.running || !Model.mac(address)) return;
        const device = found.find(row => row.address === address);
        if (!device) return;
        stopSearch();
        target = address;
        targetName = device.name;
        prompt = null;
        messageKey = "bluetooth.pairing";
        pairWanted = true;
        pairer.command = ["/usr/bin/python3", "-B", helper, "pair", address];
        pairer.running = true;
    }
    function cancelPairing(): void {
        if (!pairWanted) return;
        pairWanted = false;
        prompt = null;
        messageKey = "";
        pairer.running = false;
    }
    function release(): void {
        stopSearch();
        cancelPairing();
        found = [];
        if (messageKey.startsWith("bluetooth.")) messageKey = "";
    }
    // An answer counts only for the question on screen, and only a shown code or a request can be accepted.
    function answer(id, accept): void {
        if (!prompt || prompt.id !== id || prompt.kind === "display") return;
        if (accept && prompt.kind !== "confirm" && prompt.kind !== "authorize") return;
        pairer.write((accept === true ? "yes " : "no ") + id + "\n");
        prompt = null;
    }
    function submitCode(id, value): bool {
        if (!prompt || prompt.id !== id) return false;
        const pattern = prompt.kind === "pin" ? /^[0-9A-Za-z]{1,16}$/
            : prompt.kind === "passkey" ? /^[0-9]{1,6}$/ : null;
        if (!pattern || !pattern.test(value)) return false;
        pairer.write("code " + id + " " + value + "\n");
        prompt = null;
        return true;
    }
    function forget(address): void {
        if (!known || busy) return;
        const args = Model.deviceArgs("remove", address, devices);
        if (!args) return;
        messageKey = "";
        start("action", args);
    }
    function scanLine(line): void {
        const event = scanWanted ? Model.bluetoothEvent(line) : null;
        if (!event) return;
        if (event.event === "devices") found = event.devices;
        else if (event.event === "done") {
            scanWanted = false;
            messageKey = found.length ? "" : "bluetooth.none_found";
        } else if (event.event === "error") {
            scanWanted = false;
            messageKey = "bluetooth.error_" + event.code;
        }
    }
    function pairLine(line): void {
        const event = pairWanted ? Model.bluetoothEvent(line) : null;
        if (!event) return;
        if (event.event === "prompt") {
            // Cleared first: a question that replaces another one starts again with Cancel focused.
            prompt = null;
            prompt = {kind: event.kind, id: event.id, code: event.code};
        } else if (event.event === "prompt_cancelled") prompt = null;
        else if (event.event === "paired") {
            pairWanted = false;
            prompt = null;
            found = found.filter(row => row.address !== target);
            messageKey = "bluetooth.paired_ok";
            refreshDevices();
        } else if (event.event === "error") {
            pairWanted = false;
            prompt = null;
            messageKey = "bluetooth.error_" + event.code;
        }
    }
    // A helper that ends without saying why (killed, or it never started) is a failure.
    function scanEnded(): void {
        if (!scanWanted) return;
        scanWanted = false;
        messageKey = "bluetooth.error_failed";
    }
    function pairEnded(): void {
        if (!pairWanted) return;
        pairWanted = false;
        prompt = null;
        messageKey = "bluetooth.error_failed";
    }
    function failure(): void {
        stage = "";
        nextAttempt = Date.now() + retryDelay;
        retryDelay = Math.min(300000, retryDelay * 2);
        // A search or a pairing talks to BlueZ by itself and reports its own errors: one failed
        // `bluetoothctl` read must not hide the adapter and silently cancel it.
        if (scanWanted || pairWanted) return;
        failed = true;
        if (snapshot !== null) snapshot = null;
        release();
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
        // Read before assigning: a view may go away with the adapter and release the helpers by itself.
        const switchedOff = powered && !next.powered;
        const interrupted = switchedOff && (scanWanted || pairWanted);
        if (JSON.stringify(snapshot) !== JSON.stringify(next)) snapshot = next;
        retryDelay = 30000; nextAttempt = 0;
        if (switchedOff) release();
        if (interrupted) messageKey = "bluetooth.error_powered_off";
    }
    Process {
        id: scanner
        // The helper ends when its input closes, so the pipe stays open while it runs.
        stdinEnabled: true
        stdout: SplitParser { onRead: data => service.scanLine(data) }
        onRunningChanged: if (!running) service.scanEnded()
    }
    Process {
        id: pairer
        stdinEnabled: true
        stdout: SplitParser { onRead: data => service.pairLine(data) }
        onRunningChanged: if (!running) service.pairEnded()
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
