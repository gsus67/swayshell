function clamp(value, max) {
    const limit = typeof max === "number" && isFinite(max) && max > 0 ? max : 1;
    return typeof value === "number" && isFinite(value) ? Math.max(0, Math.min(limit, value)) : 0;
}

function percent(value, max) {
    return Math.round(clamp(value, max) * 100);
}

function step(value, direction, max) {
    return clamp(Math.round((clamp(value, max) + (direction > 0 ? 0.05 : -0.05)) * 100) / 100, max);
}

function icon(value, muted) {
    return muted || clamp(value) === 0 ? "audio-muted" : value < 0.34 ? "audio-low" : value < 0.67 ? "audio-medium" : "audio-high";
}

function textValue(value) {
    return typeof value === "string" ? value.trim() : "";
}

function deviceLabel(node) {
    if (!node || typeof node !== "object")
        return "";
    return textValue(node.description) || textValue(node.nickname) || textValue(node.name);
}

// A port entry of audio_ports.py; the card name tells apart equal port names.
function portLabel(entry) {
    if (!entry || typeof entry !== "object")
        return "";
    const name = textValue(entry.label) || textValue(entry.port);
    const detail = textValue(entry.detail);
    return detail ? name + " · " + detail : name;
}

function streamLabel(node) {
    if (!node || typeof node !== "object")
        return "";
    const props = node.properties && typeof node.properties === "object" ? node.properties : null;
    return (props && textValue(props["application.name"]))
        || textValue(node.nickname)
        || textValue(node.description)
        || (props && textValue(props["media.name"]))
        || (props && textValue(props["application.process.binary"]))
        || textValue(node.name);
}

function validIconName(value) {
    const name = textValue(value);
    return /^[A-Za-z0-9][A-Za-z0-9._+-]{0,127}$/.test(name) && name.indexOf("..") < 0 ? name : "";
}

function streamIconName(node) {
    if (!node || typeof node !== "object")
        return "";
    const props = node.properties && typeof node.properties === "object" ? node.properties : null;
    if (!props)
        return "";
    return validIconName(props["application.icon-name"])
        || validIconName(props["application.process.binary"]);
}
