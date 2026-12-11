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
                      secured: row[3] !== "" && row[3] !== "--"}))
        .sort((a, b) => Number(b.active) - Number(a.active) || b.signal - a.signal)
        .filter((row, index, all) => all.findIndex(item => item.ssid === row.ssid) === index)
        .slice(0, 64);
}

function validUuid(value) {
    return typeof value === "string" && /^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/.test(value);
}

function profiles(text) {
    return rows(text, 3).filter(row => validUuid(row[1]) && row[2] === "802-11-wireless")
        .map(row => ({name: row[0], uuid: row[1]})).slice(0, 64);
}

function devices(text) {
    return rows(text, 4).map(row => ({name: row[0], type: row[1], state: row[2], connection: row[3]}));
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
