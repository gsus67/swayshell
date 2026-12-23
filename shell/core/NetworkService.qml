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
    readonly property string error: I18n.t(errorKey, {name: joinLeftover})
    // Temporary profile that could not be deleted, named in network.join_cleanup_failed.
    property string joinLeftover: ""
    // The error, when a join reported it: a panel shows it even if Wi-Fi went away meanwhile.
    property string joinFailureKey: ""
    // The error, when an action left it: a later read that fails does not replace it, unless it
    // finds nmcli or NetworkManager absent (codes 8 and 127), which does (see replaceWarning).
    property string actionFailureKey: ""
    onErrorKeyChanged: joinFailureKey = actionFailureKey = ""
    property var devices: []
    property var networks: []
    property var profiles: []
    property var activeWifiProfiles: []
    // uuid -> SSID of the saved Wi-Fi profiles; a profile whose SSID is unknown is taken by its name.
    property var profileSsids: ({})
    // A temporary join profile that is not connected is a leftover, not a saved network.
    readonly property var wifiProfiles: activeWifiProfiles.concat(profiles.filter(profile => !wifiProfileActive(profile.uuid)
            && !Model.validJoinName(profile.name)))
        .map(profile => Object.assign({ssid: profileSsids[profile.uuid] || profile.name}, profile))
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
    // The network being joined: {ssid, name, kind, password, uuid}; `name` is the temporary profile
    // name. The password is dropped once handed to nmcli.
    property var joining: null
    readonly property string joiningSsid: joining ? joining.ssid : ""
    // Emitted when an attempt ends; `key` is the i18n key of what went wrong, or "".
    signal joinFinished(string ssid, bool ok, string key)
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
        updateSnapshot("profileSsids", {});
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
        launch(kind, args, input);
        return true;
    }

    // Runs nmcli on the shared process, which the caller knows to be idle.
    function launch(kind: string, args: var, input: string): void {
        task = kind;
        output = "";
        // The SSIDs of every saved profile take about twice as much as the list of profiles.
        remaining = kind === "ssids" ? 524288 : 131072;
        failed = false;
        // Authentication and DHCP on a new network can take longer than any other call.
        const slow = kind === "joinActivate";
        deadline.interval = slow ? 35000 : 15000;
        deadline.restart();
        process.command = ["/usr/bin/nmcli", "--terse", "--escape", "yes", "--colors", "no",
                           "--wait", slow ? "30" : "10"].concat(args);
        process.input = input;
        process.stdinEnabled = input !== "";
        process.didStart = false;
        process.running = true;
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
        // An action that starts drops the previous warning, to show its own outcome.
        if (available && start("action", ["radio", "wifi", value ? "on" : "off"]))
            errorKey = "";
    }

    function connectProfile(uuid: string): void {
        // Only UUIDs from the current saved-profile snapshot are accepted.
        const args = Model.connectionArgs(uuid);
        if (available && args.length && profiles.some(profile => profile.uuid === uuid)
                && start("action", args))
            errorKey = "";
    }

    function joinSupported(ssid: string, security: string): bool {
        return Model.canJoin(ssid, security);
    }

    function joinReady(ssid: string, security: string, password: string): bool {
        return Model.joinPlan(ssid, security, password, Model.joinName()).length > 0;
    }

    // Creates a profile for a network that has none, activates it and only then names it after the
    // network and enables autoconnect.
    function joinNetwork(ssid: string, security: string, password: string): bool {
        const name = Model.joinName();
        const plan = Model.joinPlan(ssid, security, password, name);
        if (!available || !wifiEnabled || !plan.length || wifiProfiles.some(profile => profile.ssid === ssid)
                || !start("joinAdd", plan))
            return false;
        errorKey = "";
        joining = {ssid, name, kind: Model.joinKind(security), password, uuid: ""};
        return true;
    }

    // Only fixed messages: nmcli's stderr is never shown. Exit status 3 is a timeout, 4 a failed activation.
    function joinErrorKey(kind: string, code: int): string {
        // 8: NetworkManager is not running. 127: there is no nmcli. Neither is about this network.
        if (code === 8 || code === 127)
            return "network.nmcli_unavailable";
        if (errorKey === "network.output_limit")
            return errorKey;
        if (kind === "joinAdd")
            return code === 3 || errorKey === "network.timeout" ? "network.join_save_timeout"
                : "network.join_save_failed";
        if (code === 3 || errorKey === "network.timeout")
            return "network.join_timeout";
        return code === 4 && joining.kind !== "open" ? "network.join_wrong_password" : "network.join_failed";
    }

    // Connected, but the profile could not be saved.
    function autoconnectErrorKey(code: int): string {
        if (code === 8 || code === 127)
            return "network.nmcli_unavailable";
        return errorKey === "network.output_limit" ? errorKey : "network.join_autoconnect_failed";
    }

    // For what a later nmcli run finds. That a saved IPv4 was not applied, and what a join had to
    // say, stay until the next refresh or action.
    function replaceWarning(key: string): void {
        if (errorKey !== "network.ipv4_reapply_failed" && !joinFailureKey)
            errorKey = key;
    }

    // For a read that fails: it does not take the place of what an action had to say either.
    function replaceReadWarning(key: string): void {
        if (!actionFailureKey)
            replaceWarning(key);
    }

    // The queries that only tell what there is; every other task is a step of an action.
    function isReadTask(kind: string): bool {
        return ["status", "radio", "devices", "profiles", "ssids", "active", "networks", "details",
                "ipv4Read"].includes(kind);
    }

    function setActionError(key: string): void {
        errorKey = key;
        actionFailureKey = key;
    }

    function setJoinError(key: string): void {
        errorKey = key;
        joinFailureKey = key;
    }

    function completeJoin(kind: string, ok: bool, code: int, data: string): void {
        if (!ok && (code === 8 || code === 127))
            resetUnavailable();
        if (kind === "joinAdd") {
            const uuid = ok ? Model.addedUuid(data) : "";
            if (!uuid) {
                setJoinError(joinErrorKey(kind, code));
                joining.password = "";
                // Without NetworkManager there is nothing to delete with. Otherwise the profile may
                // exist although nmcli failed or was killed: delete it by its temporary name.
                if (code === 8 || code === 127)
                    finishJoin(false, errorKey);
                else
                    start("joinCleanup", Model.deleteJoinArgs(joining.name));
                return;
            }
            joining.uuid = uuid;
            const secret = Model.joinStdin(joining.kind, joining.password);
            joining.password = "";
            start("joinActivate", Model.joinActivateArgs(uuid, joining.kind), secret);
        } else if (kind === "joinActivate") {
            if (ok) {
                start("joinAutoconnect", Model.joinAutoconnectArgs(joining.uuid, joining.ssid));
                return;
            }
            // A wrong password must not leave a broken profile behind.
            setJoinError(joinErrorKey(kind, code));
            start("joinCleanup", Model.deleteArgs(joining.uuid));
        } else if (kind === "joinAutoconnect") {
            finishJoin(true, ok ? "" : autoconnectErrorKey(code));
        } else {
            // Exit status 10 means there was no such profile: nothing was left behind.
            if (ok || code === 10) {
                finishJoin(false, errorKey);
            } else if (code === 8 || code === 127) {
                // The profile only lived in memory; if it survives, a later read sweeps it.
                finishJoin(false, "network.nmcli_unavailable");
            } else {
                joinLeftover = joining.name;
                finishJoin(false, "network.join_cleanup_failed");
            }
        }
    }

    function finishJoin(ok: bool, key: string): void {
        const ssid = joining.ssid;
        joining = null;
        refresh(false);
        setJoinError(key);
        joinFinished(ssid, ok, key);
    }

    // nmcli run that nobody follows up: the service is going away, was disabled or is tidying up.
    function detachNmcli(args: var): void {
        if (args.length)
            Quickshell.execDetached(["/usr/bin/nmcli"].concat(args));
    }

    // For a failure with no panel left to show it.
    function warnDetached(key: string): void {
        Quickshell.execDetached(["/usr/bin/notify-send", "--", I18n.t("network.title"), I18n.t(key)]);
    }

    // On destruction: finish a profile that already connected, delete one that did not. A delete that
    // overtakes a pending add leaves an in-memory profile, which a later refresh removes.
    function abandonJoin(): void {
        if (!joining)
            return;
        detachNmcli(task === "joinAutoconnect" ? Model.joinAutoconnectArgs(joining.uuid, joining.ssid)
                                               : Model.deleteJoinArgs(joining.name));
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
        // Modifying a leftover of a join would write it to disk.
        const wanted = profile => profile.uuid !== hotspotUuid
            && (!Model.validJoinName(profile.name) || wifiProfileActive(profile.uuid));
        // The global DNS plan is bounded; the connected profiles are never the ones left out.
        return Model.boundedProfiles(profiles.filter(wanted), profile => wifiProfileActive(profile.uuid))
            .concat(Model.boundedProfiles(wiredProfiles.filter(wanted), profile => profile.uuid === wiredUuid));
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
        errorKey = "";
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
        if (hotspotActive && start("action", Model.hotspotStopArgs(activeHotspot.uuid)))
            errorKey = "";
    }

    function showQr(): void {
        if (hotspotShareable && !qrProcess.running && start("shareQr", activeQuery)) {
            errorKey = "";
            qrSvg = "";
            qrMissing = false;
        }
    }

    function copyPassword(): void {
        if (hotspotShareable && !copyProcess.running && start("shareCopy", activeQuery)) {
            errorKey = "";
            copyStatusKey = "";
        }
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
        if (isReadTask(task)) {
            replaceReadWarning(key);
        } else if (!actionFailureKey) {
            // Otherwise this step only cleans up after a failed action, whose warning stays.
            replaceWarning(key);
            actionFailureKey = errorKey;
        }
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
            const join = joining;
            joining = null;
            if (join && kind === "joinAdd")
                detachNmcli(Model.deleteJoinArgs(join.name));
            else if (join && kind === "joinActivate")
                detachNmcli(code === 0 ? Model.joinAutoconnectArgs(join.uuid, join.ssid)
                                       : Model.deleteArgs(join.uuid));
            else if (join && kind === "joinCleanup" && (failed || (code !== 0 && code !== 10)))
                detachNmcli(Model.deleteJoinArgs(join.name));
            else if (join && kind === "joinAutoconnect" && (failed || code !== 0)) {
                if (!join.retried) {
                    // Connected, but still temporary: try once again before telling the user.
                    join.retried = true;
                    joining = join;
                    discarding = true;
                    // The warning is about how the second attempt ends.
                    errorKey = "";
                    launch(kind, Model.joinAutoconnectArgs(join.uuid, join.ssid), "");
                    return;
                }
                warnDetached(autoconnectErrorKey(code));
            }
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
                replaceWarning("network.nmcli_unavailable");
                return;
            }
            if (!failed && code === 0) {
                ipv4Reads = Object.assign({}, ipv4Reads, {[uuid]: "done"});
                updateSnapshot("ipv4Profiles", Object.assign({}, ipv4Profiles, {[uuid]: Model.profileIpv4(data)}));
                return;
            }
            if (!failed && !ipv4Reads[uuid] && available && knownProfile(uuid)) {
                ipv4Reads = Object.assign({}, ipv4Reads, {[uuid]: "retry"});
                if (startIpv4Read(uuid))
                    return;
            }
            ipv4Reads = Object.assign({}, ipv4Reads, {[uuid]: "done"});
            // It replaces the warnings of earlier reads, not those of an action or a join. When this
            // read itself ran out of time or space, its own warning stays.
            if (!failed)
                replaceReadWarning("network.ipv4_read_failed");
            return;
        }
        if (kind.startsWith("join")) {
            completeJoin(kind, !failed && code === 0, code, data);
            return;
        }
        // A status or radio reply that cannot be understood is a failed read as well.
        const states = kind === "status" ? Model.rows(data, 1) : [];
        const unreadable = kind === "status" ? states.length !== 1
            : kind === "radio" && !["enabled", "disabled"].includes(data.trim());
        if (failed || code !== 0 || unreadable) {
            if (kind === "ipv4Reapply" && !failed && code !== 8 && code !== 127) {
                start("ipv4FallbackCheck", activeLinkQuery);
                return;
            }
            // A profile that vanished meanwhile: keep the SSIDs already known.
            if (kind === "ssids" && code !== 8 && code !== 127) {
                start("active", activeQuery);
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
            // Only these mean there is nothing to talk to (see joinErrorKey). Anything else
            // is a one-off failure: what is already known stays until a refresh succeeds.
            const absent = code === 8 || code === 127;
            if (absent)
                resetUnavailable();
            else if (kind === "status" && !available)
                statusKey = "common.unknown";
            if (["ipv4After", "ipv4Reapply", "ipv4FallbackCheck", "ipv4Up"].includes(kind))
                errorKey = "network.ipv4_reapply_failed";
            else if (absent)
                replaceWarning("network.nmcli_unavailable");
            else if (!errorKey) {
                if (isReadTask(kind))
                    errorKey = "network.read_failed";
                else if (kind.startsWith("share"))
                    setActionError("network.hotspot_share_failed");
                else
                    setActionError(kind.startsWith("ipv4") ? "network.ipv4_save_failed" : "network.action_failed");
            }
            if (kind === "hotspotActivate" && failedHotspot?.uuid && available)
                start("hotspotCleanup", Model.hotspotStopArgs(failedHotspot.uuid));
            else if (["globalDnsStep", "ipv4After", "ipv4Reapply", "ipv4FallbackCheck", "ipv4Up"].includes(kind) && available) {
                const keptError = errorKey, keptActionKey = actionFailureKey;
                refresh(false);
                errorKey = keptError;
                actionFailureKey = keptActionKey;
            }
            return;
        }
        if (kind === "status") {
            available = true;
            reportedState = states[0][0];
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
            const ssidQuery = Model.profileSsidArgs(profiles.map(profile => profile.uuid));
            if (ssidQuery.length) {
                start("ssids", ssidQuery);
            } else {
                updateSnapshot("profileSsids", {});
                start("active", activeQuery);
            }
        } else if (kind === "ssids") {
            updateSnapshot("profileSsids", Model.profileSsids(data));
            start("active", activeQuery);
        } else if (kind === "active") {
            const stale = Model.staleJoinUuids(profiles, data, Date.now());
            if (stale.length) {
                detachNmcli(Model.deleteProfilesArgs(stale));
                updateSnapshot("profiles", profiles.filter(profile => !stale.includes(profile.uuid)));
            }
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
                setActionError("network.action_failed");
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
                // These join steps finish on their own, so that no half-made profile is left behind.
                if (!["joinAdd", "joinAutoconnect", "joinCleanup"].includes(task))
                    abort("");
            }
        }
    }

    Component.onDestruction: abandonJoin()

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
        // Untranslated messages, but UTF-8: the plain C locale mangles non-ASCII network names.
        environment: ({LC_ALL: "C.UTF-8", LANG: "C.UTF-8", LANGUAGE: "C"})
        property string input: ""
        property bool didStart: false
        onStarted: {
            didStart = true;
            if (stdinEnabled) {
                write(input);
                input = "";
                stdinEnabled = false;
            }
        }
        // As above: without nmcli there is no onExited. 127 is what a shell reports for it.
        onRunningChanged: if (!running && !didStart)
            network.complete(127)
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
