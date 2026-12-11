import QtQuick
import Quickshell
import Quickshell.Io
import "NetworkModel.js" as Model

Scope {
    id: network

    property bool moduleEnabled: false
    property bool available: false
    property bool wifiEnabled: false
    property string statusKey: "network.disabled"
    property string reportedState: ""
    property string errorKey: ""
    readonly property string status: statusKey ? I18n.t(statusKey) : reportedState
    readonly property string error: I18n.t(errorKey)
    property var devices: []
    property var networks: []
    property var profiles: []
    readonly property string connectionIcon: Model.icon(devices, networks)
    // Until the first device snapshot arrives nothing is known about Wi-Fi.
    readonly property bool devicesKnown: devices.length > 0
    readonly property string icon: Icons.glyph(connectionIcon !== "network-offline" ? connectionIcon
        : Model.offlineIcon(devices, wifiEnabled))
    readonly property bool hasWifi: Model.hasWifi(devices)
    readonly property bool busy: task !== "" || process.running
    property string task: ""
    property string output: ""
    property int remaining: 0
    property bool failed: false
    property bool manualScan: false
    property bool initialized: false
    property bool discarding: false

    function updateSnapshot(name: string, rows: var): void {
        if (JSON.stringify(network[name]) !== JSON.stringify(rows))
            network[name] = rows;
    }

    function resetUnavailable(): void {
        available = false;
        wifiEnabled = false;
        statusKey = moduleEnabled ? "network.unavailable" : "network.disabled";
        updateSnapshot("devices", []);
        updateSnapshot("networks", []);
        updateSnapshot("profiles", []);
    }

    function start(kind: string, args: var): bool {
        if (!moduleEnabled || busy)
            return false;
        task = kind;
        output = "";
        remaining = 131072;
        failed = false;
        deadline.restart();
        process.command = ["/usr/bin/nmcli", "--terse", "--escape", "yes", "--colors", "no",
                           "--wait", "10"].concat(args);
        process.running = true;
        return true;
    }

    function refresh(scan: bool): void {
        if (busy || !moduleEnabled)
            return;
        manualScan = scan;
        errorKey = "";
        start("status", ["--fields", "STATE", "general", "status"]);
    }

    function setWifi(value: bool): void {
        if (available)
            start("action", ["radio", "wifi", value ? "on" : "off"]);
    }

    function connectProfile(uuid: string): void {
        // Only UUIDs from the current saved-profile snapshot are accepted.
        const args = Model.connectionArgs(uuid);
        if (available && args.length && profiles.some(profile => profile.uuid === uuid))
            start("action", args);
    }

    function abort(key: string): void {
        failed = true;
        output = "";
        errorKey = key;
        if (process.running && Number(process.processId) > 0)
            process.signal(9);
        else {
            process.running = false;
            complete(-1);
        }
    }

    function collect(data: string, stdout: bool): void {
        if (failed || task === "")
            return;
        remaining -= data.length * 4;
        if (remaining < 0)
            abort("network.output_limit");
        else if (stdout)
            output += data;
        // stderr is bounded but never displayed or logged (it can contain external data).
    }

    function complete(code: int): void {
        if (task === "")
            return;
        deadline.stop();
        const kind = task;
        const data = output;
        task = "";
        output = "";
        // A disabled service may be reenabled before its killed process exits.
        // Discard that result and retry only after the shared process has stopped.
        if (discarding) {
            discarding = false;
            if (moduleEnabled)
                refresh(false);
            return;
        }
        if (!moduleEnabled)
            return;
        if (failed || code !== 0) {
            if (kind === "status" || code === 8 || code === 127) {
                resetUnavailable();
            }
            if (!errorKey)
                errorKey = kind === "action" ? "network.action_failed" : "network.nmcli_unavailable";
            return;
        }
        if (kind === "status") {
            const parsed = Model.rows(data, 1);
            if (parsed.length !== 1) {
                resetUnavailable();
                return;
            }
            available = true;
            reportedState = parsed[0][0];
            switch (reportedState) {
            case "unknown": statusKey = "common.unknown"; break;
            case "asleep": statusKey = "network.asleep"; break;
            case "disconnected": statusKey = "common.disconnected"; break;
            case "disconnecting": statusKey = "network.disconnecting"; break;
            case "connecting": statusKey = "network.connecting"; break;
            case "connected (local only)": statusKey = "network.local"; break;
            case "connected (site only)": statusKey = "network.site"; break;
            case "connected": statusKey = "common.connected"; break;
            default: statusKey = "";
            }
            start("radio", ["radio", "wifi"]);
        } else if (kind === "radio") {
            wifiEnabled = data.trim() === "enabled";
            start("devices", ["--fields", "DEVICE,TYPE,STATE,CONNECTION", "device", "status"]);
        } else if (kind === "devices") {
            updateSnapshot("devices", Model.devices(data));
            start("profiles", ["--fields", "NAME,UUID,TYPE", "connection", "show"]);
        } else if (kind === "profiles") {
            updateSnapshot("profiles", Model.profiles(data));
            if (wifiEnabled && devices.some(device => device.type === "wifi"))
                start("networks", ["--fields", "ACTIVE,SSID,SIGNAL,SECURITY", "device", "wifi", "list",
                                   "--rescan", manualScan ? "yes" : "no"]);
            else
                updateSnapshot("networks", []);
        } else if (kind === "networks") {
            updateSnapshot("networks", Model.networks(data));
        } else if (kind === "action") {
            refresh(false);
        }
    }

    onModuleEnabledChanged: {
        if (!initialized)
            return;
        if (moduleEnabled) {
            statusKey = "network.checking_manager";
            refresh(false);
        } else {
            resetUnavailable();
            errorKey = "";
            if (busy) {
                discarding = true;
                abort("");
            }
        }
    }

    Component.onCompleted: {
        initialized = true;
        if (moduleEnabled) {
            statusKey = "network.checking_manager";
            refresh(false);
        }
    }

    Timer {
        interval: 60000
        repeat: true
        running: network.moduleEnabled
        onTriggered: network.refresh(false)
    }

    Timer {
        id: deadline
        interval: 15000
        onTriggered: network.abort("network.timeout")
    }

    // One shared process in the root service, never one per widget, panel or screen.
    Process {
        id: process
        environment: ({LC_ALL: "C", LANG: "C"})
        stdinEnabled: false
        stdout: SplitParser {
            splitMarker: ""
            onRead: data => network.collect(data, true)
        }
        stderr: SplitParser {
            splitMarker: ""
            onRead: data => network.collect(data, false)
        }
        onExited: (code, exitStatus) => network.complete(exitStatus === 0 ? code : -1)
    }
}
