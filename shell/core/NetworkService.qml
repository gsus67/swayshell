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
    property var activeWifiProfiles: []
    readonly property var wifiProfiles: activeWifiProfiles.concat(profiles.filter(profile => !wifiProfileActive(profile.uuid)))
    property var wiredProfiles: []
    property var connectionDetails: []
    readonly property var activeQuery: ["--fields", "NAME,UUID,TYPE,STATE,ACTIVE-PATH",
                                        "connection", "show", "--active"]
    readonly property var activeUuidQuery: ["--fields", "UUID", "connection", "show", "--active"]
    readonly property var activeLinkQuery: ["--fields", "UUID,DEVICE,ACTIVE-PATH", "connection", "show", "--active"]
    property var activeHotspot: null
    readonly property bool hotspotActive: activeHotspot !== null
    readonly property string wifiName: Model.wifiDevice(devices)
    readonly property string wiredUuid: Model.wiredUuid(wiredProfiles, devices)
    property var startingHotspot: null
    property var hotspotCredentials: null
    readonly property bool hotspotShareable: Model.hotspotShareable(hotspotCredentials, activeHotspot)
    property var pendingIpv4: null
    property string readingIpv4: ""
    property var ipv4Profiles: ({})
    // A refresh requests new reads without discarding the last successful values.
    property var ipv4Reads: ({})
    signal ipv4Saved(string uuid)
    property var pendingGlobalDns: null
    signal globalDnsApplied(string mode, string custom)
    property string qrSvg: ""
    property bool qrMissing: false
    property string copyStatusKey: ""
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
        updateSnapshot("activeWifiProfiles", []);
        updateSnapshot("wiredProfiles", []);
        updateSnapshot("connectionDetails", []);
        updateSnapshot("ipv4Profiles", {});
        ipv4Reads = {};
        updateActiveHotspot(null);
    }

    function start(kind: string, args: var, input = ""): bool {
        if (!moduleEnabled || busy)
            return false;
        task = kind;
        output = "";
        remaining = 131072;
        failed = false;
        deadline.restart();
        process.command = ["/usr/bin/nmcli", "--terse", "--escape", "yes", "--colors", "no",
                           "--wait", "10"].concat(args);
        process.input = input;
        process.stdinEnabled = input !== "";
        process.running = true;
        return true;
    }

    function refresh(scan: bool): void {
        if (busy || !moduleEnabled)
            return;
        manualScan = scan;
        errorKey = "";
        ipv4Reads = {};
        start("status", ["--fields", "STATE", "general", "status"]);
    }

    function refreshDetails(): void {
        if (devices.some(device => ["wifi", "ethernet"].includes(device.type)
                && device.state.startsWith("connected")))
            start("details", ["--fields", "GENERAL.DEVICE,IP4,IP6", "device", "show"]);
        else
            updateSnapshot("connectionDetails", []);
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

    function wifiProfileActive(uuid: string): bool {
        return activeWifiProfiles.some(profile => profile.uuid === uuid);
    }

    function wifiSignalIcon(signal: int): string {
        return Icons.glyph(Model.wifiSignalIcon(signal));
    }

    function knownProfile(uuid: string): bool {
        return wifiProfileActive(uuid) || profiles.some(profile => profile.uuid === uuid)
            || wiredProfiles.some(profile => profile.uuid === uuid);
    }

    function needsIpv4(uuid: string): bool {
        return ipv4Reads[uuid] !== "done";
    }

    function startIpv4Read(uuid: string): bool {
        if (available && Model.validUuid(uuid) && knownProfile(uuid)
                && start("ipv4Read", ["--fields", "ipv4.method,ipv4.addresses,ipv4.gateway,ipv4.dns,ipv4.ignore-auto-dns",
                                     "connection", "show", "uuid", uuid])) {
            readingIpv4 = uuid;
            return true;
        }
        return false;
    }

    function readIpv4(uuid: string): void {
        if (needsIpv4(uuid))
            startIpv4Read(uuid);
    }

    function ipv4Ready(uuid: string, cfg: var): bool {
        return knownProfile(uuid) && Model.ipv4Plan(uuid, cfg).length > 0;
    }

    function applyIpv4(uuid: string, cfg: var): bool {
        const args = Model.ipv4Plan(uuid, cfg);
        if (!available || !knownProfile(uuid) || !args.length || !start("ipv4Before", activeLinkQuery))
            return false;
        errorKey = "";
        pendingIpv4 = {uuid, args, cfg: Object.assign({}, cfg), link: null};
        return true;
    }

    function clientProfiles(): var {
        const hotspotUuid = activeHotspot ? activeHotspot.uuid : "";
        return profiles.concat(wiredProfiles).filter(profile => profile.uuid !== hotspotUuid);
    }

    function dnsValid(mode: string, custom: string): bool {
        return Model.dnsServers(mode, custom) !== null;
    }

    function globalDnsReady(mode: string, custom: string): bool {
        return Model.globalDnsPlan(clientProfiles(), mode, custom, "").length > 0;
    }

    function applyGlobalDns(mode: string, custom: string): bool {
        if (!available || !globalDnsReady(mode, custom) || !start("globalDnsBefore", activeUuidQuery))
            return false;
        errorKey = "";
        pendingGlobalDns = {mode, custom, steps: []};
        return true;
    }

    function hotspotReady(ssid: string, password: string): bool {
        return Model.hotspotPlan(wifiName, ssid, password).length > 0;
    }

    function startHotspot(ssid: string, password: string): bool {
        const plan = Model.hotspotPlan(wifiName, ssid, password);
        if (!available || !wifiEnabled || hotspotActive || !plan.length || !start("hotspotAdd", plan[0]))
            return false;
        startingHotspot = {ssid, password, uuid: ""};
        return true;
    }

    function updateActiveHotspot(active: var): void {
        activeHotspot = active;
        if (!hotspotShareable) {
            hotspotCredentials = null;
            qrSvg = "";
            qrProcess.input = "";
            copyStatusKey = "";
        }
    }

    function stopHotspot(): void {
        if (hotspotActive)
            start("action", Model.hotspotStopArgs(activeHotspot.uuid));
    }

    function showQr(): void {
        if (hotspotShareable && !qrProcess.running && start("shareQr", activeQuery)) {
            qrSvg = "";
            qrMissing = false;
        }
    }

    function copyPassword(): void {
        if (hotspotShareable && !copyProcess.running && start("shareCopy", activeQuery))
            copyStatusKey = "";
    }

    function shareHotspot(kind: string): void {
        const credentials = hotspotCredentials;
        if (!hotspotShareable)
            return;
        if (kind === "shareQr") {
            qrSvg = "";
            qrMissing = false;
            qrProcess.input = Model.wifiPayload(credentials.ssid, credentials.password);
            qrProcess.command = Model.qrArgs(credentials.ssid, credentials.password);
            qrProcess.stdinEnabled = true;
            qrProcess.running = true;
        } else {
            copyProcess.input = credentials.password;
            copyProcess.command = Model.copyArgs(credentials.password);
            copyProcess.stdinEnabled = true;
            copyProcess.running = true;
        }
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
        process.input = "";
        // A disabled service may be reenabled before its killed process exits.
        // Discard that result and retry only after the shared process has stopped.
        if (discarding) {
            startingHotspot = null;
            pendingIpv4 = null;
            readingIpv4 = "";
            pendingGlobalDns = null;
            discarding = false;
            if (moduleEnabled)
                refresh(false);
            return;
        }
        if (!moduleEnabled)
            return;
        if (kind === "ipv4Read") {
            const uuid = readingIpv4;
            readingIpv4 = "";
            if (code === 8 || code === 127) {
                resetUnavailable();
            } else if (!failed && code === 0) {
                ipv4Reads = Object.assign({}, ipv4Reads, {[uuid]: "done"});
                updateSnapshot("ipv4Profiles", Object.assign({}, ipv4Profiles, {[uuid]: Model.profileIpv4(data)}));
            } else if (!failed && !ipv4Reads[uuid] && available && knownProfile(uuid)) {
                ipv4Reads = Object.assign({}, ipv4Reads, {[uuid]: "retry"});
                if (!startIpv4Read(uuid)) {
                    ipv4Reads = Object.assign({}, ipv4Reads, {[uuid]: "done"});
                    if (!errorKey)
                        errorKey = "network.ipv4_read_failed";
                }
            } else {
                ipv4Reads = Object.assign({}, ipv4Reads, {[uuid]: "done"});
                if (!errorKey)
                    errorKey = "network.ipv4_read_failed";
            }
            return;
        }
        if (failed || code !== 0) {
            if (kind === "ipv4Reapply" && !failed && code !== 8 && code !== 127) {
                start("ipv4FallbackCheck", activeLinkQuery);
                return;
            }
            if (kind === "details" && code !== 8 && code !== 127) {
                updateSnapshot("connectionDetails", []);
                return;
            }
            pendingIpv4 = null;
            pendingGlobalDns = null;
            const failedHotspot = startingHotspot;
            startingHotspot = null;
            if (kind === "status" || code === 8 || code === 127)
                resetUnavailable();
            if (["ipv4After", "ipv4Reapply", "ipv4FallbackCheck", "ipv4Up"].includes(kind))
                errorKey = "network.ipv4_reapply_failed";
            else if (!errorKey && kind.startsWith("ipv4"))
                errorKey = "network.ipv4_save_failed";
            if (!errorKey)
                errorKey = ["status", "radio", "devices", "profiles", "active", "networks"].includes(kind)
                    ? "network.nmcli_unavailable" : "network.action_failed";
            if (kind === "hotspotActivate" && failedHotspot?.uuid && available)
                start("hotspotCleanup", Model.hotspotStopArgs(failedHotspot.uuid));
            else if (["globalDnsStep", "ipv4After", "ipv4Reapply", "ipv4FallbackCheck", "ipv4Up"].includes(kind) && available) {
                const keptError = errorKey;
                refresh(false);
                errorKey = keptError;
            }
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
            updateSnapshot("wiredProfiles", Model.profiles(data, "802-3-ethernet"));
            start("active", activeQuery);
        } else if (kind === "active") {
            updateSnapshot("activeWifiProfiles", Model.activeWifiProfiles(data));
            updateActiveHotspot(Model.activeHotspot(data));
            const knownIpv4 = {};
            for (const uuid of Object.keys(ipv4Profiles)) {
                if (knownProfile(uuid))
                    knownIpv4[uuid] = ipv4Profiles[uuid];
            }
            updateSnapshot("ipv4Profiles", knownIpv4);
            if (wifiEnabled && devices.some(device => device.type === "wifi"))
                start("networks", ["--fields", "ACTIVE,SSID,SIGNAL,SECURITY", "device", "wifi", "list",
                                   "--rescan", manualScan ? "yes" : "no"]);
            else {
                updateSnapshot("networks", []);
                refreshDetails();
            }
        } else if (kind === "networks") {
            updateSnapshot("networks", Model.networks(data));
            refreshDetails();
        } else if (kind === "details") {
            updateSnapshot("connectionDetails", Model.connectionDetails(data, devices));
        } else if (kind === "ipv4Before") {
            pendingIpv4.link = Model.activeLink(data, pendingIpv4.uuid);
            start("ipv4Modify", pendingIpv4.args);
        } else if (kind === "ipv4Modify") {
            const uuid = pendingIpv4.uuid;
            const updated = Model.appliedProfileIpv4(ipv4Profiles[uuid], pendingIpv4.cfg);
            updateSnapshot("ipv4Profiles", Object.assign({}, ipv4Profiles, {[uuid]: updated}));
            ipv4Reads = Object.assign({}, ipv4Reads, {[uuid]: ""});
            ipv4Saved(uuid);
            if (pendingIpv4.link)
                start("ipv4After", activeLinkQuery);
            else {
                pendingIpv4 = null;
                refresh(false);
            }
        } else if (kind === "ipv4After" || kind === "ipv4FallbackCheck") {
            const link = Model.activeLink(data, pendingIpv4.uuid);
            if (Model.sameActiveLink(pendingIpv4.link, link)) {
                if (kind === "ipv4After")
                    start("ipv4Reapply", ["device", "reapply", link[1]]);
                else
                    start("ipv4Up", Model.connectionArgs(link[0]).concat(["ifname", link[1]]));
            } else {
                pendingIpv4 = null;
                refresh(false);
                if (kind === "ipv4FallbackCheck")
                    errorKey = "network.ipv4_reapply_failed";
            }
        } else if (kind === "ipv4Reapply" || kind === "ipv4Up") {
            pendingIpv4 = null;
            refresh(false);
        } else if (kind === "globalDnsBefore") {
            const steps = pendingGlobalDns
                ? Model.globalDnsPlan(clientProfiles(), pendingGlobalDns.mode, pendingGlobalDns.custom, data)
                : [];
            if (steps.length > 0) {
                pendingGlobalDns.steps = steps.slice(1);
                start("globalDnsStep", steps[0]);
            } else {
                pendingGlobalDns = null;
                refresh(false);
            }
        } else if (kind === "globalDnsStep") {
            if (pendingGlobalDns && pendingGlobalDns.steps.length > 0) {
                const next = pendingGlobalDns.steps.shift();
                start("globalDnsStep", next);
            } else {
                const applied = pendingGlobalDns;
                pendingGlobalDns = null;
                if (applied)
                    globalDnsApplied(applied.mode, applied.custom);
                refresh(false);
            }
        } else if (kind === "hotspotAdd") {
            const uuid = Model.addedHotspotUuid(data);
            if (!uuid) {
                startingHotspot = null;
                errorKey = "network.action_failed";
                return;
            }
            startingHotspot.uuid = uuid;
            start("hotspotActivate", Model.hotspotActivateArgs(uuid), Model.hotspotStdin(startingHotspot.password));
        } else if (kind === "hotspotActivate") {
            const path = Model.hotspotActivationPath(data);
            if (path)
                hotspotCredentials = Object.assign({path}, startingHotspot);
            startingHotspot = null;
            refresh(false);
        } else if (kind === "shareQr" || kind === "shareCopy") {
            updateActiveHotspot(Model.activeHotspot(data));
            shareHotspot(kind);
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

    Process {
        id: qrProcess
        property string input: ""
        property string svg: ""
        onStarted: {
            svg = "";
            write(input);
            input = "";
            stdinEnabled = false;
        }
        stdout: SplitParser {
            splitMarker: ""
            onRead: data => {
                if (qrProcess.svg.length + data.length <= 65536)
                    qrProcess.svg += data;
            }
        }
        // Quickshell 0.2.1 only emits runningChanged when an executable cannot start.
        onRunningChanged: if (!running && input !== "") {
            input = "";
            network.qrMissing = true;
        }
        onExited: (code, status) => {
            network.qrMissing = code !== 0 || status !== 0;
            network.qrSvg = network.hotspotShareable && !network.qrMissing ? svg : "";
            svg = "";
        }
    }

    Process {
        id: copyProcess
        property string input: ""
        onStarted: {
            write(input);
            input = "";
            stdinEnabled = false;
        }
        onRunningChanged: if (!running && input !== "") {
            input = "";
            if (network.hotspotShareable)
                network.copyStatusKey = "network.hotspot_copy_failed";
        }
        onExited: (code, status) => {
            if (network.hotspotShareable)
                network.copyStatusKey = code === 0 && status === 0
                    ? "network.hotspot_copied" : "network.hotspot_copy_failed";
        }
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
        property string input: ""
        onStarted: if (stdinEnabled) {
            write(input);
            input = "";
            stdinEnabled = false;
        }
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
