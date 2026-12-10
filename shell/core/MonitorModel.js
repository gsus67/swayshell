// Pure parsers shared by services and Node tests. Invalid/absent sources return null.
function number(text, maximum) {
    const raw = String(text).trim();
    if (!/^\d+(?:\.\d+)?$/.test(raw)) return null;
    const value = Number(raw);
    return Number.isFinite(value) && value <= maximum ? value : null;
}

function interval(value) {
    return Number.isInteger(value) && value >= 1 && value <= 10 ? value : 2;
}

function cpuStat(text) {
    const result = {};
    String(text).split(/\n/).forEach(line => {
        const fields = line.trim().split(/\s+/);
        if (!/^cpu(?:\d+)?$/.test(fields[0]) || fields.length < 5) return;
        const ticks = fields.slice(1).map(value => /^\d+$/.test(value) ? Number(value) : NaN);
        if (ticks.some(value => !Number.isSafeInteger(value))) return;
        // guest and guest_nice are already included in user and nice.
        const total = ticks.slice(0, 8).reduce((a, b) => a + b, 0);
        const idle = ticks[3] + (ticks[4] || 0);
        if (Number.isSafeInteger(total)) result[fields[0]] = {total: total, idle: idle};
    });
    return result;
}

function cpuUsage(previous, current, lastValues = []) {
    if (!Object.keys(current).length) return lastValues;
    const result = [];
    Object.keys(current).forEach(name => {
        const before = previous[name];
        const after = current[name];
        if (!before) return;
        const total = after.total - before.total;
        // Linux iowait may decrease. Clamp it without dropping the core.
        const idle = Math.max(0, Math.min(total, after.idle - before.idle));
        if (!Number.isFinite(total) || total <= 0 || !Number.isFinite(idle)) {
            const last = lastValues.find(core => core.name === name);
            if (last) result.push(last);
            return;
        }
        result.push({name: name, percent: Math.round(100 * (total - idle) / total)});
    });
    return result;
}

function loadAverage(text) {
    const fields = String(text).trim().split(/\s+/);
    if (fields.length < 3) return null;
    const loads = fields.slice(0, 3).map(value => number(value, 1000000));
    return loads.includes(null) ? null : loads;
}

function memory(text) {
    const values = {};
    String(text).split(/\n/).forEach(line => {
        const match = /^(\w+):\s+(\d+)\s+kB\s*$/.exec(line);
        if (!match) return;
        const value = Number(match[2]) * 1024;
        if (Number.isSafeInteger(value)) values[match[1]] = value;
    });
    if (!(values.MemTotal > 0) || values.MemAvailable === undefined
        || values.MemAvailable > values.MemTotal) return null;
    const used = values.MemTotal - values.MemAvailable;
    const swapValid = values.SwapTotal !== undefined && values.SwapFree !== undefined
        && values.SwapFree <= values.SwapTotal;
    return {total: values.MemTotal, available: values.MemAvailable, used: used,
        percent: Math.round(used * 100 / values.MemTotal),
        swapTotal: swapValid ? values.SwapTotal : null,
        swapUsed: swapValid ? values.SwapTotal - values.SwapFree : null,
        free: values.MemFree ?? null, buffers: values.Buffers ?? null,
        cached: values.Cached ?? null};
}

function nvidia(text) {
    const result = [];
    String(text).trim().split(/\n/).forEach((line, index) => {
        const fields = line.split(',');
        if (fields.length !== 4) return;
        const usage = number(fields[0], 100);
        if (usage === null) return;
        let used = number(fields[1], 10000000);
        let total = number(fields[2], 10000000);
        if (used === null || total === null || total <= 0 || used > total) {
            used = null; total = null;
        }
        result.push({name: 'NVIDIA ' + index, percent: usage,
            used: used === null ? null : used * 1048576,
            total: total === null ? null : total * 1048576,
            temperature: temperature(fields[3], 1)});
    });
    return result;
}

function temperature(text, scale) {
    const value = number(text, 150 * scale);
    return value !== null && value > 0 ? value / scale : null;
}

function cpuSensor(name) {
    return /^(coretemp|k10temp|zenpower)$/.test(String(name).trim());
}

function severity(value) {
    return value >= 90 ? 'critical' : value >= 75 ? 'warning' : '';
}

function bytes(value) {
    if (value === null || value === undefined) return '—';
    return (value / 1073741824).toFixed(1) + ' GiB';
}
