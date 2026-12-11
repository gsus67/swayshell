// Pure logic for drag-and-drop reordering of bar modules. No QML types, no
// side effects: tests/unit/drag.test.js loads this file in a bare VM context
// (so only function declarations, no top-level const) and shell/core/BarDrag.qml
// feeds it geometry measured from the real items.

function sections() {
    return ["left", "center-left", "center", "center-right", "right"];
}

// Pixels the pointer must travel before a press becomes a drag; below it the
// press is still a click that opens the panel.
function threshold() {
    return 6;
}

function own(value, key) {
    return value !== null && typeof value === "object"
        && Object.prototype.hasOwnProperty.call(value, key);
}

function isSection(value) {
    return typeof value === "string" && sections().indexOf(value) >= 0;
}

// Module IDs follow config.py's ID_PATTERN; the first character is a letter, so
// a valid ID can never be read as a command-line option.
function validId(value) {
    return typeof value === "string" && /^[a-z][a-z0-9-]{0,63}$/.test(value);
}

function knownModule(modules, id) {
    return validId(id) && own(modules, id) && own(modules[id], "id") && modules[id].id === id;
}

function exceeds(startX, startY, x, y, limit) {
    const max = limit === undefined ? threshold() : limit;
    if (![startX, startY, x, y, max].every(Number.isFinite))
        return false;
    return Math.hypot(x - startX, y - startY) >= max;
}

// Module IDs of one section in visual order, taken from the runtime layout.
function flat(layout, section) {
    if (!own(layout, section) || !Array.isArray(layout[section]))
        return [];
    return layout[section].reduce((all, island) => all.concat(Array.isArray(island) ? island : []), []);
}

// Use the closest section in the gaps. Empty sections have a zero-width span
// at their layout position, so they still get a zone between their neighbours.
function sectionAt(x, spans) {
    let nearest = "center";
    let distance = Infinity;
    for (const section of sections()) {
        const span = own(spans, section) ? spans[section] : null;
        if (!span)
            continue;
        const gap = Math.max(span.start - x, x - span.end, 0);
        if (gap === 0 && span.end > span.start)
            return section;
        if (gap < distance) {
            distance = gap;
            nearest = section;
        }
    }
    return nearest;
}

// Insertion point inside a section. slots: [{id, x, width}] of the visible
// modules in order (bar coordinates). A self anchor keeps the original slot.
function dropPoint(section, slots, x, sourceId, span) {
    const source = slots.find(slot => slot.id === sourceId);
    const others = slots.filter(slot => slot.id !== sourceId);
    if (source && (!others.length || (x >= source.x && x <= source.x + source.width)))
        return {section: section, anchor: sourceId, side: "", edge: source.x};
    if (!others.length)
        return {section: section, anchor: null, side: "", edge: span.start};
    for (let i = 0; i < others.length; i++) {
        if (x < others[i].x + others[i].width / 2)
            return {section: section, anchor: others[i].id, side: "before", edge: others[i].x};
    }
    const last = others[others.length - 1];
    return {section: section, anchor: last.id, side: "after", edge: last.x + last.width};
}

// Fixed argument list for `swayshellctl`, or null when anything is not a known
// module/section or the move changes nothing. Every value is a literal of this
// function or an ID that matched both the ID grammar and a known module.
function moveArguments(modules, layout, sourceId, target) {
    if (!knownModule(modules, sourceId) || !target || !isSection(target.section))
        return null;
    const current = flat(layout, target.section);
    const origin = current.indexOf(sourceId);
    const others = current.filter(id => id !== sourceId);
    const fallback = target.anchor === null || target.anchor === undefined;
    const anchor = fallback ? others[0] : target.anchor;
    const side = fallback ? "before" : target.side;
    if (fallback && anchor === undefined)
        return origin < 0 ? ["move", sourceId, target.section] : null;
    const at = others.indexOf(anchor);
    if (at < 0 || !knownModule(modules, anchor) || (side !== "before" && side !== "after"))
        return null;
    const index = at + (side === "after" ? 1 : 0);
    if (index === origin)
        return null;
    return ["move", sourceId, target.section, "--" + side, anchor];
}

function sideLimit(width, spacing) {
    return Math.max(0, (width - spacing) / 2);
}

function centerLimit(width, left, right, spacing) {
    return Math.max(0, width - 2 * (Math.max(left, right) + spacing));
}

function innerLimit(gap, spacing) {
    return Math.max(0, gap - 2 * spacing);
}

// Measure the same prefix of wanted modules that fits in Section. Widths
// include modules that are currently clipped because the move can free space.
function fitted(islands, widths, limit, metrics) {
    let width = 0;
    const ids = [];
    for (const island of islands) {
        let islandWidth = 0;
        const before = width + (width > 0 ? metrics.islandSpacing : 0);
        for (const id of island) {
            if (!(widths[id] > 0))
                continue;
            const next = islandWidth + widths[id]
                + (islandWidth > 0 ? metrics.controlSpacing : 2 * metrics.padding);
            if (before + next > limit)
                return {width: width, ids: ids};
            islandWidth = next;
            width = before + islandWidth;
            ids.push(id);
        }
    }
    return {width: width, ids: ids};
}

// Apply the CLI placement to a copy, then measure the destination with its
// post-move width limit. Side sections determine the limits of the inner ones.
function fitsMove(layout, widths, args, metrics) {
    const [, source, section, side, anchor] = args;
    const groups = {};
    for (const name of sections()) {
        groups[name] = (layout[name] || []).map(island => island.filter(id => id !== source))
            .filter(island => island.length);
    }
    if (anchor === undefined) {
        groups[section].push([source]);
    } else {
        const island = groups[section].find(group => group.includes(anchor));
        island.splice(island.indexOf(anchor) + (side === "--after" ? 1 : 0), 0, source);
    }
    if (metrics.flat) {
        for (const name of sections())
            groups[name] = [flat(groups, name)];
    }
    const sideMax = sideLimit(metrics.width, metrics.spacing);
    const left = fitted(groups.left, widths, sideMax, metrics);
    const right = fitted(groups.right, widths, sideMax, metrics);
    if (section === "left" || section === "right")
        return (section === "left" ? left : right).ids.includes(source);
    const center = fitted(groups.center, widths,
                          centerLimit(metrics.width, left.width, right.width, metrics.spacing), metrics);
    if (section === "center")
        return center.ids.includes(source);
    const gap = (metrics.width - center.width) / 2
        - (section === "center-left" ? left.width : right.width);
    return fitted(groups[section], widths, innerLimit(gap, metrics.spacing), metrics).ids.includes(source);
}
