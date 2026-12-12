// nmcli --terse --escape yes escapes both ':' and '\\'. Reject malformed rows.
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

// Saved profiles of one nmcli type. The hotspot profile is never a client profile.
function profiles(text, type) {
    const wanted = type || "802-11-wireless";
    return rows(text, 3).filter(row => validUuid(row[1]) && row[2] === wanted && row[0] !== HOTSPOT_NAME)
        .map(row => ({name: row[0], uuid: row[1]})).slice(0, 64);
}

function devices(text) {
    return rows(text, 4).map(row => ({name: row[0], type: row[1], state: row[2], connection: row[3]}));
}

function connectionDetails(text, devices) {
    const details = [];
    let current = null;
    for (const [key, value] of rows(text, 2)) {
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

function connectionArgs(uuid) {
    return validUuid(uuid) ? ["connection", "up", "uuid", uuid] : [];
}

function icon(devices, networks) {
    if (devices.some(device => device.type === "ethernet" && device.state === "connected"))
        return "ethernet";
    const wifi = networks.find(network => network.active);
    if (devices.some(device => device.type === "wifi" && device.state === "connected"))
        return !wifi || wifi.signal < 34 ? "wifi-low" : wifi.signal < 67 ? "wifi-medium" : "wifi-high";
    return "network-offline";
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
    return value === "" || validIpv4(value);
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
    cloudflare: ["1.1.1.1", "1.0.0.1"],
    google: ["8.8.8.8", "8.8.4.4"]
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

// SSID: 1..32 UTF-8 bytes, no control characters.
function validSsid(value) {
    if (typeof value !== "string" || /[\x00-\x1f\x7f]/.test(value))
        return false;
    try {
        const bytes = encodeURIComponent(value).replace(/%[0-9A-F]{2}/g, "x").length;
        return bytes >= 1 && bytes <= 32;
    } catch (error) {
        return false;
    }
}

// Kernel interface names: 1..15 chars, never starting with '-' (it would read as an nmcli option).
function validIfname(value) {
    return typeof value === "string" && /^[A-Za-z0-9_][A-Za-z0-9_.-]{0,14}$/.test(value);
}

// The add step creates an in-memory profile with no stored PSK.
function hotspotPlan(ifname, ssid, password) {
    if (!validIfname(ifname) || !validSsid(ssid) || !validPassphrase(password))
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

function hotspotStdin(password) {
    // passwd-file strips unescaped edge spaces and decodes backslash escapes.
    return validPassphrase(password)
        ? "802-11-wireless-security.psk:" + password.replace(/[\\ ]/g, ch => ch === " " ? "\\040" : "\\\\") + "\n"
        : "";
}

function hotspotStopArgs(uuid) {
    return validUuid(uuid) ? ["connection", "delete", "uuid", uuid] : [];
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
