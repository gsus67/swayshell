// Pure hardware parsers. No device label is ever used as a command argument.
function integer(value, max) {
    const raw = String(value === undefined ? "" : value).trim();
    if (!/^\d+$/.test(raw)) return null;
    const n = Number(raw);
    return Number.isSafeInteger(n) && n <= max ? n : null;
}
function interval(value) {
    return Number.isInteger(value) && value >= 1 && value <= 300 ? value : 10;
}
function temperature(value) {
    return Number.isInteger(value) && value >= 2500 && value <= 6500 ? value : 4500;
}
function deviceName(name) {
    return typeof name === "string" && /^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$/.test(name)
        && !name.includes("..");
}
// A battery of the computer itself, whether or not its level can be read.
function systemBattery(values, name) {
    const type = String(values.type || "").trim();
    if (type ? type !== "Battery" : name !== undefined && !/^BAT[0-9]+$/.test(name)) return false;
    return String(values.present || "").trim() !== "0" && String(values.scope || "").trim() !== "Device";
}
function battery(values, name) {
    if (!systemBattery(values, name)) return null;
    let percent = integer(values.capacity, 100);
    const charge = integer(values.charge_now, Number.MAX_SAFE_INTEGER);
    const chargeFull = integer(values.charge_full, Number.MAX_SAFE_INTEGER);
    if (String(values.capacity || "").trim() === "" && charge !== null && chargeFull > 0 && charge <= chargeFull)
        percent = Math.round(charge / chargeFull * 100);
    const status = String(values.status || "").trim();
    if (percent === null || !["Unknown", "Charging", "Discharging", "Not charging", "Full"].includes(status)) return null;
    let energy = integer(values.energy_now, Number.MAX_SAFE_INTEGER);
    let full = integer(values.energy_full, Number.MAX_SAFE_INTEGER);
    let power = integer(values.power_now, Number.MAX_SAFE_INTEGER);
    if (energy === null || !(power > 0) || (status === "Charging" && full === null)) {
        energy = charge; full = chargeFull;
        power = integer(values.current_now, Number.MAX_SAFE_INTEGER);
    }
    let minutes = null;
    if (energy !== null && power > 0) {
        if (status === "Discharging") minutes = Math.round(energy / power * 60);
        else if (status === "Charging" && full !== null && full >= energy)
            minutes = Math.round((full - energy) / power * 60);
    }
    const plugged = status === "Charging" || status === "Not charging" || status === "Full";
    return {percent: percent, status: status, charging: status === "Charging",
        plugged: plugged, critical: !plugged && percent < 15,
        time: minutes !== null && Number.isSafeInteger(minutes)
            ? Math.floor(minutes / 60) + " h " + minutes % 60 + " min" : "—"};
}
function batteryPlugged(entry) {
    return Boolean(entry && (entry.plugged === true || entry.charging === true
        || entry.status === "Charging" || entry.status === "Not charging" || entry.status === "Full"));
}
function batteryCritical(percent, status, charging) {
    const plugged = Boolean(charging) || status === "Charging" || status === "Not charging" || status === "Full";
    return !plugged && typeof percent === "number" && Number.isFinite(percent) && percent < 15;
}
function brightness(values) {
    const now = integer(values.brightness, Number.MAX_SAFE_INTEGER);
    const max = integer(values.max_brightness, Number.MAX_SAFE_INTEGER);
    return now !== null && max > 0 && now <= max ? Math.round(now / max * 100) : null;
}
function brightnessArgs(name, direction) {
    return direction === 1 || direction === -1 ? backlightArgs(name, direction > 0 ? "5%+" : "5%-") : null;
}
function brightnessSetArgs(name, percent) {
    return Number.isFinite(percent) && percent >= 0 && percent <= 100
        ? backlightArgs(name, Math.max(1, Math.round(percent)) + "%") : null;
}
function backlightArgs(name, value) {
    return deviceName(name) ? ["--device", name, "--min-value=1", "set", value] : null;
}
function label(value) {
    return String(value).replace(/[\x00-\x1f\x7f-\x9f\u00ad\u061c\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]/g, "").trim().slice(0, 80);
}
function mac(value) { return typeof value === "string" && /^([0-9A-F]{2}:){5}[0-9A-F]{2}$/.test(value); }
function devices(text) {
    const result = [];
    String(text).split(/\n/).slice(0, 512).forEach(line => {
        const match = /^Device ((?:[0-9A-F]{2}:){5}[0-9A-F]{2})(?: ([\s\S]*))?$/.exec(line.trim());
        if (match && !result.some(row => row.address === match[1]))
            result.push({address: match[1], name: label(match[2] || "") || match[1]});
    });
    return result;
}
function bluetooth(show, known, paired, connected) {
    const controller = /^Controller ((?:[0-9A-F]{2}:){5}[0-9A-F]{2})(?:\s|$)/m.exec(show);
    if (!controller) return null;
    const power = /^\s*Powered: (yes|no)\s*$/m.exec(show);
    if (!power) return null;
    const all = devices(known), active = devices(connected);
    // `adapter` is the controller these lists belong to: searching and pairing use that one.
    return {adapter: controller[1], powered: power[1] === "yes", devices: devices(paired).map(row => ({
        address: row.address, name: (all.find(entry => entry.address === row.address) || row).name,
        connected: active.some(entry => entry.address === row.address)
    }))};
}
function deviceArgs(action, address, paired) {
    return ["connect", "disconnect", "remove"].includes(action) && mac(address)
        && paired.some(row => row.address === address) ? [action, address] : null;
}
const BLUETOOTH_ERRORS = ["auth_failed", "failed", "no_adapter", "not_found", "powered_off", "rejected",
    "timeout", "unavailable"];
const BLUETOOTH_PROMPTS = ["confirm", "authorize", "pin", "passkey", "display"];
// One line of bluetooth_helper.py, rebuilt from closed lists; anything else is dropped.
function bluetoothEvent(line) {
    let data;
    try { data = JSON.parse(line); } catch (error) { return null; }
    if (!data || typeof data !== "object") return null;
    const event = data.event;
    if (["searching", "prompt_cancelled", "paired", "done"].includes(event)) return {event: event};
    if (event === "error")
        return {event: event, code: BLUETOOTH_ERRORS.includes(data.code) ? data.code : "failed"};
    if (event === "devices" && Array.isArray(data.devices)) {
        const rows = [];
        data.devices.slice(0, 32).forEach(row => {
            if (row && mac(row.address) && !rows.some(other => other.address === row.address))
                rows.push({address: row.address,
                    name: (typeof row.name === "string" ? label(row.name) : "") || row.address});
        });
        return {event: event, devices: rows};
    }
    if (event === "prompt" && BLUETOOTH_PROMPTS.includes(data.kind) && Number.isInteger(data.id) && data.id > 0
        && typeof data.code === "string" && /^[0-9A-Za-z]{0,16}$/.test(data.code))
        return {event: event, kind: data.kind, id: data.id, code: data.code};
    return null;
}
function logindArgs(args) {
    return ["--system", "call", "org.freedesktop.login1", "/org/freedesktop/login1",
        "org.freedesktop.login1.Manager"].concat(args);
}
function powerCommand(action) {
    if (action === "hibernate")
        return ["/usr/bin/busctl"].concat(logindArgs(["Hibernate", "b", "false"]));
    const commands = {
        suspend: ["/usr/bin/systemctl", "suspend"],
        reboot: ["/usr/bin/systemctl", "reboot"], poweroff: ["/usr/bin/systemctl", "poweroff"]
    };
    return Object.prototype.hasOwnProperty.call(commands, action) ? commands[action] : null;
}
function nightlightCommand(useWlsunset, value) {
    const t = temperature(value);
    return useWlsunset
        ? ["/usr/bin/wlsunset", "-T", String(Math.min(6500, t + 1)), "-t", String(Math.min(6499, t)),
            "-S", "00:00", "-s", "23:59", "-d", "0"]
        : ["/usr/bin/gammastep", "-m", "wayland", "-l", "0:0", "-t", String(t) + ":" + String(t), "-r"];
}
const POWER_PROFILE_ORDER = ["power-saver", "balanced", "performance"];
const POWER_PROFILE_META = {
    "power-saver": {icon: "profile-power-saver", labelKey: "battery.profile_power_saver"},
    "balanced": {icon: "profile-balanced", labelKey: "battery.profile_balanced"},
    "performance": {icon: "profile-performance", labelKey: "battery.profile_performance"}
};
function parsePowerProfiles(text) {
    const found = {};
    let active = "";
    String(text === undefined || text === null ? "" : text).split(/\r?\n/).slice(0, 256).forEach(line => {
        const match = /^(\*?)\s{0,2}(power-saver|balanced|performance):\s*$/.exec(line);
        if (!match) return;
        const name = match[2];
        found[name] = true;
        if (match[1] === "*") active = name;
    });
    const profiles = POWER_PROFILE_ORDER.filter(name => found[name] === true);
    if (!profiles.length || !active || !profiles.includes(active)) return null;
    return {active: active, profiles: profiles, hasPerformance: profiles.includes("performance")};
}
// `busctl get-property ... ActiveProfile Profiles` prints one line per property.
function parsePowerProfilesBus(text) {
    const lines = String(text === undefined || text === null ? "" : text).split(/\r?\n/);
    const match = /^s "([^"]*)"$/.exec(lines[0]);
    if (!match || !/^aa\{sv\} /.test(lines[1] || "")) return null;
    const profiles = POWER_PROFILE_ORDER.filter(name => lines[1].includes('"Profile" s "' + name + '"'));
    if (!profiles.length) return null;
    // A mode the service does not list among its own is inconsistent. Any other name (tuned-ppd
    // answers "unknown" for a TuneD profile outside its map) just leaves no mode active.
    if (POWER_PROFILE_ORDER.includes(match[1]) && !profiles.includes(match[1])) return null;
    const active = profiles.includes(match[1]) ? match[1] : "";
    return {active: active, profiles: profiles, hasPerformance: profiles.includes("performance")};
}
function powerProfileBusArgs(verb, args) {
    return ["--system", verb, "org.freedesktop.UPower.PowerProfiles",
        "/org/freedesktop/UPower/PowerProfiles", "org.freedesktop.UPower.PowerProfiles"].concat(args);
}
function powerProfileArgs(profile, availableProfiles) {
    if (typeof profile !== "string" || !POWER_PROFILE_ORDER.includes(profile)) return null;
    if (!Array.isArray(availableProfiles) || !availableProfiles.includes(profile)) return null;
    return ["set", profile];
}
function powerProfileState(snapshot) {
    if (!snapshot || !Array.isArray(snapshot.profiles) || !snapshot.profiles.length) {
        return {available: false, active: "", hasPerformance: false, items: []};
    }
    const offered = POWER_PROFILE_ORDER.filter(name => snapshot.profiles.includes(name));
    if (!offered.length)
        return {available: false, active: "", hasPerformance: false, items: []};
    const active = offered.includes(snapshot.active) ? snapshot.active : "";
    return {
        available: true,
        active: active,
        hasPerformance: offered.includes("performance"),
        items: powerProfileItems(offered, active)
    };
}

function powerProfileItems(offered, active) {
    return POWER_PROFILE_ORDER.map(id => ({
        id: id,
        icon: POWER_PROFILE_META[id].icon,
        labelKey: POWER_PROFILE_META[id].labelKey,
        available: offered.includes(id),
        active: active === id
    }));
}
