// Brightness changes asked for and not yet written, {output name: percent}, shared with
// tests/unit/display_brightness.test.js. Only the last percent of each monitor is kept.
// Nothing here reads or writes anything.

// A copy with the value of that monitor replaced (the panel keeps its errors per monitor too).
function ask(queue, name, percent) {
    const asked = Object.assign({}, queue);
    asked[name] = percent;
    return asked;
}

// The percent a control shows: the queued one, else the one being written, else the one read.
function shown(queue, writing, name, read) {
    return queue[name] ?? (writing?.name === name ? writing.percent : read);
}

// The next write, {item, percent} or null, and what stays queued. An entry that already matches
// the reading, or whose monitor no longer offers control, is dropped. A `stale` reading (a write
// failed after it, and may have been applied) matches nothing.
function take(queue, readings) {
    const rest = Object.assign({}, queue);
    for (const name of Object.keys(rest)) {
        const item = readings.find(reading => reading.name === name);
        const percent = rest[name];
        delete rest[name];
        if (item?.state === "ok" && (item.stale || item.percent !== percent))
            return {write: {item: item, percent: percent}, queue: rest};
    }
    return {write: null, queue: rest};
}

// The writes still owed when the panel closes, [{item, percent}]. The one in flight is cut off, so
// it is owed again unless a later value replaces it.
function owed(queue, writing, readings) {
    const asked = writing === null ? queue : Object.assign(ask({}, writing.name, writing.percent), queue);
    return readings
        .filter(item => item.state === "ok" && asked[item.name] !== undefined
            && (item.name === writing?.name || item.stale || asked[item.name] !== item.percent))
        .map(item => ({item: item, percent: asked[item.name]}));
}

if (typeof module !== "undefined")
    module.exports = {ask, owed, shown, take};
