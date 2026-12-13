// Pure speed-test model (Cloudflare method): ramp tables, statistics, curl argv
// builders, -w timing parser, /meta sanitizer, dial scale and formatters.

var CURL_BIN = "/usr/bin/curl";
var BASE_URL = "https://speed.cloudflare.com";
var WRITE_OUT_FORMAT = "%{http_code} %{time_appconnect} %{time_pretransfer} %{time_starttransfer} %{time_total}\\n";

var MIN_DURATION_MS = 10;
var RAMP_THRESHOLD_MS = 1000;
var DIAL_SCALES = [100, 250, 500, 1000, 2500, 5000, 10000];

var DOWNLOAD_RAMP = [
    {bytes: 100000, count: 10, warmup: 1},
    {bytes: 1000000, count: 8, warmup: 0},
    {bytes: 10000000, count: 6, warmup: 0},
    {bytes: 25000000, count: 4, warmup: 0},
    {bytes: 100000000, count: 3, warmup: 0},
    {bytes: 250000000, count: 2, warmup: 0}
];

var UPLOAD_RAMP = [
    {bytes: 100000, count: 8, warmup: 0},
    {bytes: 1000000, count: 6, warmup: 0},
    {bytes: 10000000, count: 4, warmup: 0},
    {bytes: 25000000, count: 4, warmup: 0},
    {bytes: 50000000, count: 3, warmup: 0}
];

function downloadRamp() {
    return DOWNLOAD_RAMP.map(item => ({bytes: item.bytes, count: item.count, warmup: item.warmup}));
}

function uploadRamp() {
    return UPLOAD_RAMP.map(item => ({bytes: item.bytes, count: item.count, warmup: item.warmup}));
}

// Kernel interface names: 1..15 chars, never starting with '-'.
function validIfname(value) {
    return typeof value === "string" && /^[A-Za-z0-9_][A-Za-z0-9_.-]{0,14}$/.test(value);
}

function baseCurlArgs(ifname, connectTimeout, maxTime) {
    return [
        CURL_BIN,
        "-q",
        "-4",
        "--interface", "if!" + ifname,
        "--noproxy", "*",
        "--proto", "=https",
        "--connect-timeout", String(connectTimeout),
        "--max-time", String(maxTime),
        "-sS", "-f"
    ];
}

function latencyArgs(ifname, count, maxTime) {
    if (!validIfname(ifname))
        return [];
    const requests = count === undefined ? 21 : count;
    const timeout = maxTime === undefined ? 20 : maxTime;
    if (!Number.isInteger(requests) || requests < 1 || requests > 25
            || !Number.isInteger(timeout) || timeout < 1 || timeout > 30)
        return [];
    const args = baseCurlArgs(ifname, 8, timeout).concat(["-w", WRITE_OUT_FORMAT]);
    const url = BASE_URL + "/__down?bytes=0";
    for (let i = 0; i < requests; ++i)
        args.push("-o", "/dev/null", url);
    return args;
}

function downloadArgs(ifname, bytes, count, maxTime) {
    if (!validIfname(ifname))
        return [];
    const tier = DOWNLOAD_RAMP.find(item => item.bytes === bytes);
    if (!tier)
        return [];
    const requests = count === undefined ? tier.count : count;
    const timeout = maxTime === undefined ? 25 : maxTime;
    if (!Number.isInteger(requests) || requests < 1 || requests > tier.count
            || !Number.isInteger(timeout) || timeout < 1 || timeout > 30)
        return [];
    const args = baseCurlArgs(ifname, 8, timeout).concat(["-w", WRITE_OUT_FORMAT]);
    const url = BASE_URL + "/__down?bytes=" + String(tier.bytes);
    for (let i = 0; i < requests; ++i)
        args.push("-o", "/dev/null", url);
    return args;
}

function uploadArgs(ifname, bytes, maxTime) {
    if (!validIfname(ifname))
        return [];
    const tier = UPLOAD_RAMP.find(item => item.bytes === bytes);
    if (!tier)
        return [];
    const timeout = maxTime === undefined ? 20 : maxTime;
    if (!Number.isInteger(timeout) || timeout < 1 || timeout > 30)
        return [];
    return baseCurlArgs(ifname, 8, timeout).concat([
        "-o", "/dev/null",
        "-w", WRITE_OUT_FORMAT,
        "-X", "POST",
        "-H", "Content-Length: " + String(tier.bytes),
        "-H", "Expect:",
        "--data-binary", "@-",
        BASE_URL + "/__up"
    ]);
}

function metaArgs(ifname, maxTime) {
    if (!validIfname(ifname))
        return [];
    const timeout = maxTime === undefined ? 8 : maxTime;
    if (!Number.isInteger(timeout) || timeout < 1 || timeout > 15)
        return [];
    return baseCurlArgs(ifname, 5, timeout).concat([BASE_URL + "/meta"]);
}

function parseTimingLine(line) {
    if (typeof line !== "string")
        return null;
    const trimmed = line.trim();
    const match = /^(\d{3}) (\d+(?:\.\d+)?) (\d+(?:\.\d+)?) (\d+(?:\.\d+)?) (\d+(?:\.\d+)?)$/.exec(trimmed);
    if (!match)
        return null;
    const httpCode = Number(match[1]);
    const appconnect = Number(match[2]);
    const pretransfer = Number(match[3]);
    const starttransfer = Number(match[4]);
    const total = Number(match[5]);
    if (httpCode < 200 || httpCode >= 300)
        return null;
    if (!Number.isFinite(appconnect) || !Number.isFinite(pretransfer)
            || !Number.isFinite(starttransfer) || !Number.isFinite(total))
        return null;
    return {httpCode, appconnect, pretransfer, starttransfer, total};
}

function latencyFromTiming(timing) {
    if (!timing || typeof timing !== "object")
        return null;
    if (typeof timing.starttransfer !== "number" || typeof timing.appconnect !== "number")
        return null;
    const ms = (timing.starttransfer - timing.appconnect) * 1000;
    return Number.isFinite(ms) && ms >= 0 ? ms : null;
}

function bandwidthFromTiming(direction, bytes, timing) {
    if ((direction !== "download" && direction !== "upload")
            || typeof bytes !== "number" || !Number.isFinite(bytes) || bytes <= 0
            || !timing || typeof timing !== "object")
        return null;
    const start = direction === "download" ? timing.starttransfer : timing.pretransfer;
    if (typeof timing.total !== "number" || typeof start !== "number")
        return null;
    const durationSec = timing.total - start;
    if (!Number.isFinite(durationSec) || durationSec < 0)
        return null;
    const durationMs = durationSec * 1000;
    const hitThreshold = durationMs >= RAMP_THRESHOLD_MS;
    if (durationMs < MIN_DURATION_MS)
        return {durationMs, mbps: null, hitThreshold};
    const mbps = (bytes * 8) / durationSec / 1e6;
    if (!Number.isFinite(mbps) || mbps <= 0)
        return {durationMs, mbps: null, hitThreshold};
    return {durationMs, mbps, hitThreshold};
}

function cleanNumbers(values) {
    if (!Array.isArray(values))
        return [];
    const out = [];
    for (let i = 0; i < values.length; ++i) {
        const value = values[i];
        if (typeof value === "number" && Number.isFinite(value) && value >= 0)
            out.push(value);
    }
    return out;
}

function percentile(values, q) {
    if (typeof q !== "number" || !Number.isFinite(q) || q < 0 || q > 1)
        return null;
    const valid = cleanNumbers(values);
    if (!valid.length)
        return null;
    valid.sort((a, b) => a - b);
    if (valid.length === 1)
        return valid[0];
    const pos = (valid.length - 1) * q;
    const lo = Math.floor(pos);
    const hi = Math.ceil(pos);
    if (lo === hi)
        return valid[lo];
    return valid[lo] + (valid[hi] - valid[lo]) * (pos - lo);
}

function median(values) {
    return percentile(values, 0.5);
}

function jitter(values) {
    const valid = cleanNumbers(values);
    if (valid.length < 2)
        return null;
    let sum = 0;
    for (let i = 1; i < valid.length; ++i)
        sum += Math.abs(valid[i] - valid[i - 1]);
    return sum / (valid.length - 1);
}

function cleanText(value, limit) {
    if (typeof value !== "string")
        return "";
    const stripped = value.replace(/[\x00-\x1f\x7f-\x9f\u00ad\u061c\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]/g, "").trim();
    return Array.from(stripped).slice(0, limit).join("");
}

function parseMeta(text) {
    if (typeof text !== "string" || text.length === 0 || text.length > 8192)
        return null;
    let data;
    try {
        data = JSON.parse(text);
    } catch (error) {
        return null;
    }
    if (!data || typeof data !== "object" || Array.isArray(data))
        return null;
    const meta = {
        colo: cleanText(data.colo, 16),
        city: cleanText(data.city, 64),
        country: cleanText(data.country, 16),
        asOrganization: cleanText(data.asOrganization, 80),
        clientIp: cleanText(data.clientIp, 64),
        httpProtocol: cleanText(data.httpProtocol, 24)
    };
    const any = meta.colo || meta.city || meta.country || meta.asOrganization
        || meta.clientIp || meta.httpProtocol;
    return any ? meta : null;
}

function dialScale(valueMbps, currentMax) {
    const minScale = DIAL_SCALES.indexOf(currentMax) >= 0 ? currentMax : DIAL_SCALES[0];
    if (typeof valueMbps !== "number" || !Number.isFinite(valueMbps) || valueMbps <= 0)
        return minScale;
    for (let i = 0; i < DIAL_SCALES.length; ++i) {
        if (DIAL_SCALES[i] >= minScale && valueMbps <= DIAL_SCALES[i])
            return DIAL_SCALES[i];
    }
    return DIAL_SCALES[DIAL_SCALES.length - 1];
}

function dialTicks(maxMbps) {
    const max = DIAL_SCALES.indexOf(maxMbps) >= 0 ? maxMbps : DIAL_SCALES[0];
    const step = max / 5;
    return [0, step, step * 2, step * 3, step * 4, max];
}

function dialFraction(valueMbps, maxMbps) {
    if (typeof valueMbps !== "number" || !Number.isFinite(valueMbps) || valueMbps <= 0)
        return 0;
    const max = typeof maxMbps === "number" && Number.isFinite(maxMbps) && maxMbps > 0 ? maxMbps : DIAL_SCALES[0];
    return Math.min(1, valueMbps / max);
}

function formatTick(value) {
    if (typeof value !== "number" || !Number.isFinite(value) || value < 0)
        return "0";
    if (value >= 1000) {
        const k = value / 1000;
        return (value % 1000 === 0 ? k.toFixed(0) : k.toFixed(1)) + "k";
    }
    return String(Math.round(value));
}

function formatMbpsValue(mbps) {
    if (typeof mbps !== "number" || !Number.isFinite(mbps) || mbps < 0)
        return "";
    return mbps >= 100 ? mbps.toFixed(0) : mbps.toFixed(1);
}

function formatMbps(mbps) {
    const value = formatMbpsValue(mbps);
    return value !== "" ? value + " Mbps" : "";
}

function formatMs(ms) {
    if (typeof ms !== "number" || !Number.isFinite(ms) || ms < 0)
        return "";
    return ms.toFixed(1) + " ms";
}

function formatSize(bytes) {
    if (typeof bytes !== "number" || !Number.isFinite(bytes) || bytes <= 0)
        return "";
    if (bytes >= 1000000) {
        const mb = bytes / 1000000;
        return (bytes % 1000000 === 0 ? mb.toFixed(0) : mb.toFixed(1)) + " MB";
    }
    const kb = bytes / 1000;
    return (bytes % 1000 === 0 ? kb.toFixed(0) : kb.toFixed(1)) + " kB";
}

function formatLocation(meta) {
    if (!meta || typeof meta !== "object")
        return "";
    const place = [meta.city, meta.country].filter(Boolean).join(", ");
    if (meta.colo && place)
        return meta.colo + " · " + place;
    return meta.colo || place;
}
