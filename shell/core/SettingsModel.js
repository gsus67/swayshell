function changesFor(modules) {
    const args = [];
    for (const id of Object.keys(modules))
        args.push(modules[id] ? "--enable" : "--disable", id);
    return args;
}

function matchingZones(zones, query) {
    const normalize = value => value.toLowerCase().replace(/[/_\s]+/g, " ").trim();
    const words = normalize(query).split(" ");
    return zones.filter(zone => words.every(word => normalize(zone).includes(word)));
}

// What to show for the answer of core/sway_reload.py: a message key and the lines Sway rejected.
function reloadResult(code, output) {
    // The shared wording of these keys speaks of a file that was being saved.
    const own = {"sway.config_invalid": "settings.reload_invalid", "sway.reload_failed": "settings.reload_failed",
        "sway.busy": "settings.reload_busy"};
    const [key, ...errors] = output.trim().split("\n");
    const silent = code === 0 ? "settings.reload_done" : "settings.reload_unconfirmed";
    return {message: own[key] ?? (key || silent), errors};
}

if (typeof module !== "undefined")
    module.exports = { changesFor, matchingZones, reloadResult };
