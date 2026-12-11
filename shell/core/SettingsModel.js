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

if (typeof module !== "undefined")
    module.exports = { changesFor, matchingZones };
