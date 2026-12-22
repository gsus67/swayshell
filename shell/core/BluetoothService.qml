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
    // The reading that follows a pairing does not wait out an earlier failed one.
    property bool devicesUrgent: false
    // The controller of the last published lists, kept while the adapter is hidden after a failed read.
    property string listsAdapter: ""
    // Whether it was on then, so that turning it off is noticed after a failed read too.
    property bool listsPowered: false
    // `show` answered with another controller and its lists are not published yet.
    property bool stale: false
    // A read failed and none has worked since, whether or not the failure hid the adapter.
    property bool readFailed: false
    // The notice on screen when the reading in course started: only that one can be over because of it.
    property string noticeAtRead: ""
    property double nextAttempt: 0
    // When nextAttempt was set: a clock that reads earlier than this was set back.
    property double attemptMarkedAt: 0
    property int retryDelay: 30000
    property string messageKey: ""
    readonly property string message: Core.I18n.t(messageKey)
    // Searching and pairing run in bluetooth_helper.py (BlueZ over D-Bus, with our own pairing agent), only
    // on the user's action: a search ends by itself after its time limit, and both end when nobody looks.
    // Only the connection that follows a pairing (up to 15 s) is left to finish by itself.
    readonly property bool canPair: true
    property string helper: Quickshell.shellPath("core/bluetooth_helper.py")
    readonly property bool searching: scanner.running
    readonly property bool pairing: pairer.running && !connecting
    // Paired already, and the helper is still trying to connect it.
    property bool connecting: false
    readonly property string status: pairWanted ? Core.I18n.t("bluetooth.pairing")
        : connecting ? Core.I18n.t("bluetooth.connecting", {name: targetName}) : ""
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
        if (!known || !powered || stale || scanner.running || (pairer.running && !connecting)) return;
        found = [];
        messageKey = "";
        noticeAtRead = "";
        scanWanted = true;
        scanner.command = ["/usr/bin/python3", "-B", helper, "scan", snapshot.adapter];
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
        messageKey = "";
        noticeAtRead = "";
        pairWanted = true;
        pairer.command = ["/usr/bin/python3", "-B", helper, "pair", address, snapshot.adapter];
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
        if (!known || busy || stale) return;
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
            connecting = true;
            found = found.filter(row => row.address !== target);
            messageKey = "bluetooth.paired_ok";
            rereadAfterPairing();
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
        connecting = false;
        if (pairWanted) {
            pairWanted = false;
            prompt = null;
            messageKey = "bluetooth.error_failed";
        }
        // However it ended (cancelled or failed too), BlueZ may have the device paired by now.
        rereadAfterPairing();
    }
    function failure(): void {
        // A chain that breaks off has not published the device lists: they are still pending.
        if (["devices", "paired", "connected"].includes(stage)) devicesPending = true;
        stage = "";
        readFailed = true;
        attemptMarkedAt = Date.now();
        nextAttempt = attemptMarkedAt + retryDelay;
        retryDelay = Math.min(300000, retryDelay * 2);
        // A search or a pairing talks to BlueZ by itself and reports its own errors: one failed
        // `bluetoothctl` read must not hide the adapter and silently cancel it. Nor while the reading that
        // follows a pairing is still to come.
        if (scanWanted || pairWanted || connecting || devicesUrgent) return;
        // Why a search or a pairing ended outlasts the hidden adapter. Read first: a view may go away with it.
        const notice = messageKey.startsWith("bluetooth.error_") ? messageKey : "";
        failed = true;
        if (snapshot !== null) snapshot = null;
        release();
        if (notice) messageKey = notice;
    }
    function start(kind, args): bool {
        stage = kind;
        if (runner.run(args)) return true;
        if (kind === "action") {
            stage = "";
            messageKey = "common.start_failed";
        } else failure();
        return false;
    }
    function refresh(): void {
        // Set back, the clock would stretch the wait up to the old time: drop it.
        if (Date.now() < attemptMarkedAt) nextAttempt = 0;
        if (runner.missing || busy || (!devicesUrgent && Date.now() < nextAttempt)) return;
        devicesUrgent = false;
        noticeAtRead = messageKey;
        start("show", ["show"]);
    }
    function refreshDevices(): void {
        devicesPending = true;
        refresh();
    }
    function rereadAfterPairing(): void {
        devicesUrgent = true;
        refreshDevices();
    }
    function setPower(): void {
        if (!known || busy || stale) return;
        start("action", ["power", powered ? "off" : "on"]);
    }
    function toggleDevice(address): void {
        if (!known || !powered || busy || stale) return;
        const device = devices.find(row => row.address === address);
        // The helper is still connecting the device it has just paired: no second connection to it.
        if (!device || (connecting && address === target && !device.connected)) return;
        const args = Model.deviceArgs(device.connected ? "disconnect" : "connect", address, devices);
        if (args) start("action", args);
    }
    // The device lists and whatever was found or started belong to one controller.
    function checkController(controller): void {
        if (!listsAdapter || controller === listsAdapter) return;
        stale = true;
        devicesPending = true;
        // A helper may have reported its own error before this reading: the change explains it too.
        const interrupted = scanWanted || pairWanted || messageKey.startsWith("bluetooth.error_");
        release();
        if (interrupted) messageKey = "bluetooth.error_adapter_changed";
    }
    function publish(): void {
        const next = Model.bluetooth(showOutput, knownOutput, pairedOutput, connectedOutput);
        stage = "";
        if (next === null) { failure(); return; }
        failed = false;
        // Read before assigning: a view may go away with the adapter and release the helpers by itself.
        // Another controller that is off was not switched off: its own warning stays.
        const switchedOff = !stale && listsPowered && !next.powered;
        const interrupted = switchedOff && (scanWanted || pairWanted || messageKey.startsWith("bluetooth.error_"));
        // Off, hidden or unreadable until now and read on: a notice about that state is over. Why an attempt
        // ended stays. After a failed read, one that arrived while this reading ran is newer than it.
        if (next.powered && (!powered || (readFailed && messageKey === noticeAtRead))
            && ["bluetooth.error_no_adapter", "bluetooth.error_unavailable",
                "bluetooth.error_powered_off"].includes(messageKey)) messageKey = "";
        readFailed = false;
        listsAdapter = next.adapter;
        listsPowered = next.powered;
        stale = false;
        if (JSON.stringify(snapshot) !== JSON.stringify(next)) snapshot = next;
        retryDelay = 30000; nextAttempt = 0;
        // A device paired behind a cancelled or dead helper leaves the found ones.
        const isPaired = row => next.devices.some(device => device.address === row.address);
        if (found.some(isPaired)) found = found.filter(row => !isPaired(row));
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
                if (code === 0) service.devicesPending = true;
            } else if (code !== 0 || (service.stage === "show" && !Model.bluetooth(data, "", "", ""))) {
                service.failure();
            } else if (service.stage === "show") {
                service.showOutput = data;
                service.checkController(Model.bluetooth(data, "", "", "").adapter);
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
