function clamp(value) {
    return typeof value === "number" && isFinite(value) ? Math.max(0, Math.min(1, value)) : 0;
}

function percent(value) {
    return Math.round(clamp(value) * 100);
}

function step(value, direction) {
    return clamp(Math.round((clamp(value) + (direction > 0 ? 0.05 : -0.05)) * 100) / 100);
}

function icon(value, muted) {
    return muted || clamp(value) === 0 ? "audio-muted" : value < 0.34 ? "audio-low" : value < 0.67 ? "audio-medium" : "audio-high";
}
