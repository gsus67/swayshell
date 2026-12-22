// In terse tabular mode, nmcli --escape yes escapes both ':' and '\\'. Reject malformed rows.
function fields(line) {
    const result = [];
    let field = "";
    for (let i = 0; i < line.length; ++i) {
        const ch = line[i];
        if (ch === "\\") {
            if (++i >= line.length || (line[i] !== ":" && line[i] !== "\\"))
                return null;
            field += line[i];
        } else if (ch === ":") {
            result.push(field);
            field = "";
        } else {
            field += ch;
        }
    }
    result.push(field);
    return result;
}

function rows(text, count) {
    return text.split("\n").filter(line => line.length > 0).map(fields)
        .filter(row => row !== null && row.length === count
                && row.every(value => !/[\x00-\x1f\x7f]/.test(value)));
}

// Multiline mode (the default of "device show" and "connection show <profile>") prints one
// "property:value" per line and never escapes the value: only the first ':' separates.
function properties(text) {
    return text.split("\n").filter(line => line.indexOf(":") > 0)
        .map(line => [line.slice(0, line.indexOf(":")), line.slice(line.indexOf(":") + 1)])
        .filter(row => row.every(value => !/[\x00-\x1f\x7f]/.test(value)));
}

function networks(text) {
    return rows(text, 4).filter(row => row[1] !== "" && /^\d{1,3}$/.test(row[2]) && Number(row[2]) <= 100)
        .map(row => ({active: row[0] === "yes", ssid: row[1], signal: Number(row[2]),
                      security: row[3] === "--" ? "" : row[3],
                      secured: row[3] !== "" && row[3] !== "--"}))
        .sort((a, b) => Number(b.active) - Number(a.active) || b.signal - a.signal)
        .filter((row, index, all) => all.findIndex(item => item.ssid === row.ssid) === index)
        .slice(0, 64);
}

function validUuid(value) {
    return typeof value === "string" && /^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/.test(value);
}

// Fixed name of the shared-mode hotspot profile; it is created and stopped only by this module.
var HOTSPOT_NAME = "swayshell-hotspot";

// Saved profiles of one nmcli type, all of them: they decide which networks are new. The hotspot
// profile is never a client profile.
function profiles(text, type) {
    const wanted = type || "802-11-wireless";
    return rows(text, 3).filter(row => validUuid(row[1]) && row[2] === wanted && row[0] !== HOTSPOT_NAME)
        .map(row => ({name: row[0], uuid: row[1]}));
}

// Most profiles that are listed or changed at once.
var PROFILE_ROWS = 64;

// The list cut to that many, in its order; the ones `keep` chooses go in first.
function boundedProfiles(list, keep) {
    if (list.length <= PROFILE_ROWS)
        return list;
    const kept = new Set(list.filter(item => keep(item)).concat(list.filter(item => !keep(item)))
        .slice(0, PROFILE_ROWS));
    return list.filter(item => kept.has(item));
}

function activeWifiProfiles(text) {
    return rows(text, 5).filter(row => row[0] !== HOTSPOT_NAME && validUuid(row[1])
        && row[2] === "802-11-wireless" && row[3] === "activated")
        .map(row => ({name: row[0], uuid: row[1]}));
}

function devices(text) {
    return rows(text, 4).map(row => ({name: row[0], type: row[1], state: row[2], connection: row[3]}));
}

function connectionDetails(text, devices) {
    const details = [];
    let current = null;
    for (const [key, value] of properties(text)) {
        if (key === "GENERAL.DEVICE") {
            const device = devices.find(item => item.name === value
                && ["wifi", "ethernet"].includes(item.type) && item.state.startsWith("connected"));
            current = device ? {name: device.name, connection: device.connection, type: device.type,
                address: [], gateway: [], dns: []} : null;
            if (current) details.push(current);
        } else if (current && value && value !== "--") {
            const match = /^IP[46]\.(ADDRESS|GATEWAY|DNS)(?:\[\d+\])?$/.exec(key);
            if (match)
                current[match[1].toLowerCase()].push(value);
        }
    }
    return details.filter(item => item.address.length || item.gateway.length || item.dns.length);
}

// Values for the details grid: IPv4 first, otherwise IPv6 (a routable address before a
// link-local one). Ping and link tracking stay IPv4-only.
function shownAddress(addresses) {
    const found = addresses.find(validAddress)
        || addresses.find(value => value.includes(":") && !/^fe[89ab]/i.test(value))
        || addresses.find(value => value.includes(":"));
    return found ? found.split("/")[0] : "";
}

function shownGateway(gateways) {
    return gateways.find(value => value && validGateway(value))
        || gateways.find(value => value.includes(":")) || "";
}

function connectionArgs(uuid) {
    return validUuid(uuid) ? ["connection", "up", "uuid", uuid] : [];
}

function icon(devices, networks) {
    if (devices.some(device => device.type === "ethernet" && device.state === "connected"))
        return "ethernet";
    const wifi = networks.find(network => network.active);
    if (devices.some(device => device.type === "wifi" && device.state === "connected"))
        return wifiSignalIcon(wifi ? wifi.signal : 0);
    return "network-offline";
}

function wifiSignalIcon(signal) {
    return signal < 34 ? "wifi-low" : signal < 67 ? "wifi-medium" : "wifi-high";
}

function hasWifi(devices) {
    return devices.some(device => device.type === "wifi");
}

function hasEthernet(devices) {
    return devices.some(device => device.type === "ethernet");
}

// Which "no connection" icon applies: a wired-only machine is simply offline,
// not "Wi-Fi unavailable"; Wi-Fi states only matter when there is no cable port.
function offlineIcon(devices, wifiEnabled) {
    if (devices.length === 0)
        return "network-offline";
    if (!hasWifi(devices))
        return hasEthernet(devices) ? "network-offline" : "wifi-unavailable";
    return wifiEnabled ? "network-offline" : "wifi-off";
}

// First Wi-Fi interface name, used for the hotspot ifname argument ("" when none).
function wifiDevice(devices) {
    const device = devices.find(item => item.type === "wifi");
    return device ? device.name : "";
}

// Dotted quad with octets 0..255; no leading '+'/'-' or spaces.
var OCTET = "(25[0-5]|2[0-4]\\d|1\\d\\d|[1-9]?\\d)";
var IPV4 = new RegExp("^" + OCTET + "(\\." + OCTET + "){3}$");

function validIpv4(value) {
    return typeof value === "string" && IPV4.test(value);
}

// "address/prefix" with prefix 1..32, the nmcli syntax for ipv4.addresses.
function validAddress(value) {
    const match = typeof value === "string" ? /^([^/]+)\/(\d{1,2})$/.exec(value) : null;
    return match !== null && validIpv4(match[1]) && Number(match[2]) >= 1 && Number(match[2]) <= 32;
}

// Empty gateway means none (nmcli clears the field).
function validGateway(value) {
    return value === "" || (validIpv4(value) && value !== "0.0.0.0" && !value.startsWith("127."));
}

// Server list split on spaces, commas or semicolons; null when empty, >4 entries or any invalid.
function dnsList(text) {
    const servers = typeof text === "string" ? text.split(/[\s,;]+/).filter(item => item !== "") : [];
    if (servers.length === 0 || servers.length > 4 || !servers.every(validIpv4))
        return null;
    return servers;
}

// Fixed presets for the DNS selector; "dhcp" means no static DNS.
var DNS_PRESETS = {
    public_1: ["1.1.1.1", "1.0.0.1"],
    public_8: ["8.8.8.8", "8.8.4.4"]
};

function dnsServers(mode, custom) {
    if (mode === "dhcp")
        return [];
    if (Object.prototype.hasOwnProperty.call(DNS_PRESETS, mode))
        return DNS_PRESETS[mode].slice();
    return mode === "custom" ? dnsList(custom) : null;
}

// Each form group opts into replacing only the corresponding profile fields.
function ipv4Plan(uuid, cfg) {
    if (!validUuid(uuid) || !cfg || (cfg.addressEdited !== true && cfg.dnsEdited !== true))
        return [];
    const modify = ["connection", "modify", "uuid", uuid];
    if (cfg.addressEdited === true) {
        const manual = cfg.method === "manual";
        if ((!manual && cfg.method !== "auto") || (manual && (!validAddress(cfg.address) || !validGateway(cfg.gateway))))
            return [];
        modify.push("ipv4.method", cfg.method, "ipv4.addresses", manual ? cfg.address : "",
                    "ipv4.gateway", manual ? cfg.gateway : "");
    }
    if (cfg.dnsEdited === true) {
        const dns = dnsServers(cfg.dnsMode, cfg.dns);
        if (dns === null)
            return [];
        modify.push("ipv4.dns", dns.join(","), "ipv4.ignore-auto-dns", dns.length > 0 ? "yes" : "no");
    }
    return modify;
}

function ipv4Reactivate(uuid, activeUuids) {
    return rows(activeUuids, 1).some(row => row[0] === uuid) ? connectionArgs(uuid) : [];
}

function activeLink(text, uuid) {
    return rows(text, 3).find(row => row[0] === uuid && validUuid(row[0]) && validIfname(row[1])
        && /^\/org\/freedesktop\/NetworkManager\/ActiveConnection\/\d+$/.test(row[2])) || null;
}

function sameActiveLink(before, after) {
    return before && after && before[0] === after[0] && before[1] === after[1] && before[2] === after[2];
}

function profileIpv4(text) {
    const fields = Object.create(null);
    for (const [name, value] of properties(text))
        fields[name] = value;
    const saved = (fields["ipv4.dns"] || "").split(/[\s,;]+/).filter(item => item !== "" && item !== "--");
    // With any server this panel cannot edit (a "dns+tls://" URI, "address#name"), showing
    // only the IPv4 part would mark a preset or drop servers on apply: represent none.
    const editable = saved.every(validIpv4);
    const dns = editable ? saved : [];
    const address = (fields["ipv4.addresses"] || "").split(",")[0].trim();
    const ignoreAutoDns = fields["ipv4.ignore-auto-dns"];
    // Saved profiles contain server addresses. Derive the preset when reading them.
    const preset = ignoreAutoDns === "yes" && Object.keys(DNS_PRESETS).find(mode =>
        DNS_PRESETS[mode].join(",") === dns.join(","));
    return {
        method: fields["ipv4.method"] || "",
        address: validAddress(address) ? address : "",
        gateway: validGateway(fields["ipv4.gateway"]) ? fields["ipv4.gateway"] : "",
        dns: dns.join(", "),
        dnsMode: !editable ? "" : dns.length ? preset || "custom" : ignoreAutoDns === "no" ? "dhcp" : ""
    };
}

function appliedProfileIpv4(current, cfg) {
    const base = current && typeof current === "object" ? current : {};
    const next = {
        method: base.method || "",
        address: base.address || "",
        gateway: base.gateway || "",
        dns: base.dns || "",
        dnsMode: base.dnsMode || ""
    };
    if (!cfg)
        return next;
    if (cfg.addressEdited === true) {
        const manual = cfg.method === "manual";
        next.method = cfg.method;
        next.address = manual ? cfg.address : "";
        next.gateway = manual ? cfg.gateway : "";
    }
    if (cfg.dnsEdited === true) {
        const dns = dnsServers(cfg.dnsMode, cfg.dns);
        if (dns !== null) {
            const preset = Object.keys(DNS_PRESETS).find(mode =>
                DNS_PRESETS[mode].join(",") === dns.join(","));
            next.dns = dns.join(", ");
            next.dnsMode = dns.length ? preset || "custom" : "dhcp";
        }
    }
    return next;
}

function trafficCounters(text, ifname) {
    if (!validIfname(ifname))
        return null;
    for (const line of text.split("\n")) {
        const colon = line.indexOf(":");
        if (colon < 0 || line.slice(0, colon).trim() !== ifname)
            continue;
        const fields = line.slice(colon + 1).trim().split(/\s+/);
        if (!/^\d+$/.test(fields[0]) || !/^\d+$/.test(fields[8]))
            return null;
        const rx = Number(fields[0]);
        const tx = Number(fields[8]);
        return Number.isSafeInteger(rx) && Number.isSafeInteger(tx) ? {rx, tx} : null;
    }
    return null;
}

function trafficSample(previous, counters, time) {
    if (!counters)
        return null;
    const elapsed = previous ? (time - previous.time) / 1000 : 0;
    const validDelta = elapsed > 0 && counters.rx >= previous.rx && counters.tx >= previous.tx;
    return {rx: counters.rx, tx: counters.tx, time,
        rxRate: validDelta ? (counters.rx - previous.rx) / elapsed : null,
        txRate: validDelta ? (counters.tx - previous.tx) / elapsed : null};
}

var PING_WINDOW_SIZE = 20;

function pingSample(text) {
    const loss = /(?:^|, )([\d.]+)% packet loss/m.exec(text);
    const latency = /rtt min\/avg\/max\/[a-z]+ = [\d.]+\/([\d.]+)\//.exec(text);
    const percent = loss ? Number(loss[1]) : NaN;
    const ms = latency ? Number(latency[1]) : NaN;
    return Number.isFinite(percent) && percent >= 0 && percent <= 100
        ? {loss: percent, latency: Number.isFinite(ms) ? ms : null} : null;
}

function pingWindow(previous, sample, limit) {
    const size = Number.isInteger(limit) && limit >= 1 && limit <= 100 ? limit : PING_WINDOW_SIZE;
    const history = previous && Array.isArray(previous.samples) ? previous.samples : [];
    if (!sample || typeof sample !== "object"
            || !Number.isFinite(sample.loss) || sample.loss < 0 || sample.loss > 100)
        return previous && history.length ? previous : null;
    const latency = typeof sample.latency === "number" && Number.isFinite(sample.latency) && sample.latency >= 0
        ? sample.latency : null;
    const samples = history.concat([{loss: sample.loss, latency}]).slice(-size);
    let lossSum = 0;
    let latencySum = 0;
    let latencyCount = 0;
    for (let i = 0; i < samples.length; ++i) {
        lossSum += samples[i].loss;
        if (samples[i].latency !== null) {
            latencySum += samples[i].latency;
            ++latencyCount;
        }
    }
    return {
        samples,
        loss: lossSum / samples.length,
        latency: latencyCount ? latencySum / latencyCount : null
    };
}

function pingArgs(ifname, address, count, deadline) {
    if (!validIfname(ifname) || !validIpv4(address))
        return [];
    const packets = count === undefined ? 3 : count;
    const wait = deadline === undefined ? packets + 1 : deadline;
    if (!Number.isInteger(packets) || packets < 1 || packets > 10
            || !Number.isInteger(wait) || wait < 1 || wait > 15)
        return [];
    return ["/usr/bin/ping", "-4", "-n", "-I", ifname, "-c", String(packets), "-W", "1", "-w", String(wait), address];
}

function activePingResult(internetResult, routerResult, liveWindow) {
    return internetResult || routerResult || liveWindow || null;
}

function formatAmount(value, rate) {
    if (typeof value !== "number" || !Number.isFinite(value) || value < 0)
        return "";
    const units = ["B", "KiB", "MiB", "GiB", "TiB", "PiB"];
    let scaled = value;
    let index = 0;
    while (index < units.length - 1 && Number(scaled.toFixed(index ? 1 : 0)) >= 1024) {
        scaled /= 1024;
        ++index;
    }
    return scaled.toFixed(index ? 1 : 0) + " " + units[index] + (rate ? "/s" : "");
}

function formatTraffic(sample, field, rate) {
    if (!sample || typeof sample !== "object" || !Object.prototype.hasOwnProperty.call(sample, field))
        return "";
    return formatAmount(sample[field], rate);
}

function formatLatency(result) {
    if (!result || typeof result !== "object")
        return "";
    const latency = result.latency;
    if (typeof latency !== "number" || !Number.isFinite(latency) || latency < 0)
        return "";
    return latency.toFixed(1) + " ms";
}

function formatLoss(result) {
    if (!result || typeof result !== "object")
        return "";
    const loss = result.loss;
    if (typeof loss !== "number" || !Number.isFinite(loss) || loss < 0 || loss > 100)
        return "";
    return loss.toFixed(0) + "%";
}

// Fixed nmcli argv lists to apply one DNS mode to saved Wi-Fi/Ethernet profiles
// (excluding swayshell's hotspot) and reactivate only those currently active.
function globalDnsPlan(profiles, mode, custom, activeUuids) {
    if (!Array.isArray(profiles) || dnsServers(mode, custom) === null)
        return [];
    const activeText = Array.isArray(activeUuids)
        ? activeUuids.filter(item => typeof item === "string").join("\n")
        : typeof activeUuids === "string" ? activeUuids : "";
    const modifies = [];
    const reactivates = [];
    const seen = Object.create(null);
    for (let i = 0; i < profiles.length && modifies.length < 128; ++i) {
        const profile = profiles[i];
        if (!profile || typeof profile !== "object" || !validUuid(profile.uuid) || seen[profile.uuid])
            continue;
        if (profile.name === HOTSPOT_NAME)
            continue;
        if (profile.type !== undefined
                && !["802-11-wireless", "802-3-ethernet", "wifi", "ethernet"].includes(profile.type))
            continue;
        const modify = ipv4Plan(profile.uuid, {dnsEdited: true, dnsMode: mode, dns: custom});
        if (!modify.length)
            continue;
        seen[profile.uuid] = true;
        modifies.push(modify);
        const up = ipv4Reactivate(profile.uuid, activeText);
        if (up.length)
            reactivates.push(up);
    }
    return modifies.concat(reactivates);
}

// Wired profile bound to the Ethernet device (matched by connection name); "" when none.
function wiredUuid(profiles, devices) {
    const device = devices.find(item => item.type === "ethernet" && item.connection !== "" && item.connection !== "--");
    const profile = device ? profiles.find(item => item.name === device.connection) : null;
    return profile ? profile.uuid : "";
}

// WPA2 passphrase: 8..63 printable ASCII characters.
function validPassphrase(value) {
    return typeof value === "string" && value.length >= 8 && value.length <= 63 && /^[\x20-\x7e]+$/.test(value);
}

// UTF-8 length of a string without control characters; -1 for anything else.
function textBytes(value) {
    if (typeof value !== "string" || /[\x00-\x1f\x7f]/.test(value))
        return -1;
    try {
        return encodeURIComponent(value).replace(/%[0-9A-F]{2}/g, "x").length;
    } catch (error) {
        return -1;
    }
}

// SSID: 1..32 UTF-8 bytes, no control characters.
function validSsid(value) {
    const bytes = textBytes(value);
    return bytes >= 1 && bytes <= 32;
}

// Kernel interface names: 1..15 chars, never starting with '-' (it would read as an nmcli option).
function validIfname(value) {
    return typeof value === "string" && /^[A-Za-z0-9_][A-Za-z0-9_.-]{0,14}$/.test(value);
}

// The add step creates an in-memory profile with no stored PSK. As with the interface name, a
// network name starting with '-' could read as an nmcli option.
function hotspotPlan(ifname, ssid, password) {
    if (!validIfname(ifname) || !validSsid(ssid) || ssid[0] === "-" || !validPassphrase(password))
        return [];
    return [["connection", "add", "save", "no", "type", "wifi", "ifname", ifname, "con-name", HOTSPOT_NAME,
             "ssid", ssid, "mode", "ap", "autoconnect", "no", "ipv4.method", "shared", "ipv6.method", "disabled",
             "802-11-wireless-security.key-mgmt", "wpa-psk", "802-11-wireless-security.proto", "rsn",
             "802-11-wireless-security.psk-flags", "2"]];
}

function addedHotspotUuid(text) {
    // nmcli keeps this C-locale result stable for scripts.
    const match = /^Connection 'swayshell-hotspot' \(([0-9a-f-]+)\) successfully added\.$/m.exec(text);
    return match && validUuid(match[1]) ? match[1] : "";
}

function hotspotActivateArgs(uuid) {
    return validUuid(uuid) ? connectionArgs(uuid).concat(["passwd-file", "/dev/stdin"]) : [];
}

function pskLine(secret) {
    // passwd-file strips unescaped edge spaces and decodes backslash escapes.
    return "802-11-wireless-security.psk:" + secret.replace(/[\\ ]/g, ch => ch === " " ? "\\040" : "\\\\") + "\n";
}

function hotspotStdin(password) {
    return validPassphrase(password) ? pskLine(password) : "";
}

function deleteArgs(uuid) {
    return validUuid(uuid) ? ["connection", "delete", "uuid", uuid] : [];
}

function hotspotStopArgs(uuid) {
    return deleteArgs(uuid);
}

function hotspotActivationPath(text) {
    const match = /\(D-Bus active path: (\/org\/freedesktop\/NetworkManager\/ActiveConnection\/\d+)\)/.exec(text);
    return match ? match[1] : "";
}

function activeHotspot(text) {
    const row = rows(text, 5).find(item => item[0] === HOTSPOT_NAME && validUuid(item[1])
        && item[2] === "802-11-wireless" && item[3] === "activated"
        && /^\/org\/freedesktop\/NetworkManager\/ActiveConnection\/\d+$/.test(item[4]));
    return row ? {uuid: row[1], path: row[4]} : null;
}

function hotspotShareable(credentials, active) {
    return !!(credentials && active && credentials.uuid === active.uuid && credentials.path === active.path);
}

// WIFI: payload for QR codes; ';', ',', ':', '"' and '\' are backslash-escaped.
function wifiPayload(ssid, password) {
    const escape = value => value.replace(/[\\;,:"]/g, ch => "\\" + ch);
    return "WIFI:T:WPA;S:" + escape(ssid) + ";P:" + escape(password) + ";;";
}

// Optional qrencode: SVG on stdout, nothing written to disk. [] when inputs are invalid.
function qrArgs(ssid, password) {
    if (!validSsid(ssid) || !validPassphrase(password))
        return [];
    return ["/usr/bin/qrencode", "-t", "SVG", "-o", "-"];
}

// Clipboard copy is marked sensitive so clipboard managers skip the entry.
function copyArgs(password) {
    return validPassphrase(password) ? ["/usr/bin/wl-copy", "--sensitive"] : [];
}

// A new network can be joined when it is open or WPA personal. Enterprise, WEP and OWE
// need settings this module does not offer. Returns "open", "wpa-psk", "sae" or "".
function joinKind(security) {
    if (typeof security !== "string")
        return "";
    if (security === "")
        return "open";
    const types = security.split(" ");
    if (types.includes("802.1X") || types.includes("WEP"))
        return "";
    if (types.includes("WPA1") || types.includes("WPA2"))
        return "wpa-psk";
    return types.includes("WPA3") ? "sae" : "";
}

// WPA2 takes 8..63 bytes or a 64-digit hex key; WPA3 (SAE) takes any non-empty password.
function validJoinSecret(kind, value) {
    const bytes = textBytes(value);
    if (kind === "open")
        return value === "";
    if (kind === "wpa-psk")
        return (bytes >= 8 && bytes <= 63) || (bytes === 64 && /^[0-9a-fA-F]{64}$/.test(value));
    return kind === "sae" && bytes >= 1 && bytes <= 128;
}

// The SSID is chosen by whoever runs the access point. One that starts with "-" is refused:
// nmcli can read it as one of its own options (--ask) even where a value is expected.
function canJoin(ssid, security) {
    return validSsid(ssid) && ssid !== HOTSPOT_NAME && ssid[0] !== "-" && joinKind(security) !== "";
}

// A profile being created carries a unique temporary name, chosen before nmcli runs, so that it
// can be deleted even when its UUID never arrives (deadline, killed process, service destroyed).
var JOIN_NAME_PREFIX = "swayshell-join-";

function joinName(now) {
    const seconds = Math.floor((now === undefined ? Date.now() : now) / 1000);
    let suffix = ("00000000" + seconds.toString(16)).slice(-8);
    while (suffix.length < 16)
        suffix += Math.floor(Math.random() * 16).toString(16);
    return JOIN_NAME_PREFIX + suffix;
}

function validJoinName(name) {
    return typeof name === "string" && name.startsWith(JOIN_NAME_PREFIX)
        && /^[0-9a-f]{16}$/.test(name.slice(JOIN_NAME_PREFIX.length));
}

function deleteJoinArgs(name) {
    return validJoinName(name) ? ["connection", "delete", "id", name] : [];
}

// A join takes less than this. An older temporary profile that is not in use was left behind.
var JOIN_STALE_SECONDS = 180;

// Temporary profiles left by a crash or by a service that went away while nmcli was still adding one.
// `saved` is the profile list and `activeText` the active connections.
function staleJoinUuids(saved, activeText, now) {
    const active = rows(activeText, 5).map(row => row[1]);
    const start = JOIN_NAME_PREFIX.length;
    return saved.filter(profile => validJoinName(profile.name) && !active.includes(profile.uuid)
            && Math.abs(now / 1000 - parseInt(profile.name.slice(start, start + 8), 16)) > JOIN_STALE_SECONDS)
        .map(profile => profile.uuid);
}

function uuidArgs(uuids) {
    return uuids.reduce((args, uuid) => args.concat(["uuid", uuid]), []);
}

function deleteProfilesArgs(uuids) {
    return uuids.length && uuids.every(validUuid) ? ["connection", "delete"].concat(uuidArgs(uuids)) : [];
}

// The profile list only has names: the network a saved profile belongs to is its SSID.
function profileSsidArgs(uuids) {
    return uuids.length && uuids.every(validUuid)
        ? ["--fields", "connection.uuid,802-11-wireless.ssid", "connection", "show"].concat(uuidArgs(uuids)) : [];
}

// uuid -> SSID. The detail view is multiline, where nmcli does not escape values.
function profileSsids(text) {
    const result = {};
    let uuid = "";
    for (const line of text.split("\n")) {
        const colon = line.indexOf(":");
        if (colon < 0)
            continue;
        const property = line.slice(0, colon);
        const content = line.slice(colon + 1);
        if (property === "connection.uuid")
            uuid = validUuid(content) ? content : "";
        else if (property === "802-11-wireless.ssid" && uuid && validSsid(content))
            result[uuid] = content;
    }
    return result;
}

// Profile for a new network. The password is never part of argv: it goes to stdin on activation.
// Until the first activation has worked the profile stays in memory (`save no`), with autoconnect
// off and a temporary name, so that a crash or a power cut leaves nothing on disk.
function joinPlan(ssid, security, password, name) {
    const kind = joinKind(security);
    if (!canJoin(ssid, security) || !validJoinSecret(kind, password) || !validJoinName(name))
        return [];
    const args = ["connection", "add", "save", "no", "type", "wifi", "ifname", "*", "con-name", name,
                  "ssid", ssid, "autoconnect", "no"];
    return kind === "open" ? args : args.concat(["802-11-wireless-security.key-mgmt", kind]);
}

function addedUuid(text) {
    // nmcli quotes the profile name before the UUID; the UUID is the last group of the line.
    const match = /^Connection '.*' \(([0-9a-f-]+)\) successfully added\.$/m.exec(text);
    return match && validUuid(match[1]) ? match[1] : "";
}

function joinActivateArgs(uuid, kind) {
    return kind === "open" ? connectionArgs(uuid) : hotspotActivateArgs(uuid);
}

function joinStdin(kind, password) {
    return kind !== "open" && validJoinSecret(kind, password) ? pskLine(password) : "";
}

// The profile takes the network's name, connects automatically from now on and is written to disk:
// `modify` without --temporary saves a profile that was only in memory.
function joinAutoconnectArgs(uuid, ssid) {
    return validUuid(uuid) && validSsid(ssid) && ssid[0] !== "-"
        ? ["connection", "modify", "uuid", uuid, "connection.id", ssid, "connection.autoconnect", "yes"] : [];
}
