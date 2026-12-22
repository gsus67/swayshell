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

function dropCoordinate(point, size, vertical, grouped) {
    if (vertical) {
        if (point.x <= 0 || point.x >= size.width || point.y < 0 || point.y > size.height)
            return null;
        return point.y;
    }
    return grouped && (point.y <= 0 || point.y >= size.height) ? null : point.x;
}

// Module IDs of one section in visual order, taken from the runtime layout.
function flat(layout, section) {
    if (!own(layout, section) || !Array.isArray(layout[section]))
        return [];
    return layout[section].reduce((all, island) => all.concat(Array.isArray(island) ? island : []), []);
}

function groupMembers(layout, sourceId) {
    for (const section of sections()) {
        const group = layout[section]?.find(members => members.includes(sourceId));
        if (group)
            return group;
    }
    return [];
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

// Visible module slots are in bar coordinates. When pills are visible, their
// bounds include padding so the gaps between controls still belong to the pill.
function dropPoint(section, slots, x, sourceId, span, grouped = false) {
    const source = slots.find(slot => slot.id === sourceId);
    let others = slots.filter(slot => slot.id !== sourceId);
    if (source && ((!grouped && !others.length) || (x >= source.x && x <= source.x + source.width)))
        return {section: section, anchor: sourceId, side: "", edge: source.x};
    if (grouped) {
        const pill = slots.find(slot => x > slot.islandStart && x < slot.islandEnd);
        if (!pill) {
            const next = others.find(slot => x <= slot.islandStart);
            if (next)
                return {section, anchor: next.id, side: "before", edge: next.islandStart, newIsland: true};
            const last = others[others.length - 1];
            if (last)
                return {section, anchor: last.id, side: "after", edge: last.islandEnd, newIsland: true};
            return {section, anchor: null, side: "", edge: span.start, newIsland: true};
        }
        others = others.filter(slot => slot.islandStart === pill.islandStart);
        if (!others.length)
            return {section, anchor: sourceId, side: "", edge: pill.islandStart};
    }
    if (!others.length)
        return {section: section, anchor: null, side: "", edge: span.start};
    for (const slot of others) {
        if (x < slot.x + slot.width / 2)
            return {section, anchor: slot.id, side: "before", edge: slot.x, newIsland: grouped ? false : undefined};
    }
    const last = others[others.length - 1];
    return {section, anchor: last.id, side: "after", edge: last.x + last.width, newIsland: grouped ? false : undefined};
}

// Keep whole pills intact. Over their interior, each half points to the nearest edge.
function groupDropPoint(section, slots, x, sourceMembers, span) {
    const underPointer = slots.find(slot => x > slot.islandStart && x < slot.islandEnd);
    if (underPointer) {
        if (sourceMembers.includes(underPointer.id))
            return null;
        const before = x < (underPointer.islandStart + underPointer.islandEnd) / 2;
        return {section, anchor: underPointer.id, side: before ? "before" : "after",
                edge: before ? underPointer.islandStart : underPointer.islandEnd};
    }
    const others = slots.filter(slot => !sourceMembers.includes(slot.id));
    if (!others.length && slots.length)
        return null;
    const next = others.find(slot => x <= slot.islandStart);
    if (next)
        return {section, anchor: next.id, side: "before", edge: next.islandStart};
    const last = others[others.length - 1];
    return last ? {section, anchor: last.id, side: "after", edge: last.islandEnd}
        : {section, anchor: null, side: "", edge: span.start};
}

function groupMoveArguments(modules, layout, sourceId, target) {
    if (!knownModule(modules, sourceId) || !target || !isSection(target.section))
        return null;
    const destination = layout[target.section] || [];
    const origin = destination.findIndex(group => group.includes(sourceId));
    if (!groupMembers(layout, sourceId).length)
        return null;
    const args = ["move", sourceId, target.section];
    if (target.anchor === null) {
        if (origin >= 0 && origin === destination.length - 1)
            return null;
    } else {
        const anchor = destination.findIndex(group => group.includes(target.anchor));
        if (anchor < 0 || anchor === origin || !knownModule(modules, target.anchor)
            || (target.side !== "before" && target.side !== "after"))
            return null;
        const index = anchor + (target.side === "after" ? 1 : 0) - (origin >= 0 && origin < anchor ? 1 : 0);
        if (index === origin)
            return null;
        args.push("--" + target.side, target.anchor);
    }
    args.push("--group");
    return args;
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
    const after = side === "after";
    let index = at + (after ? 1 : 0);
    let sameGroup = true;
    if (target.newIsland !== undefined) {
        const destination = layout[target.section].find(group => group.includes(anchor));
        if (target.newIsland) {
            const members = destination.filter(id => id !== sourceId);
            index = others.indexOf(members[0]) + (after ? members.length : 0);
            sameGroup = layout[target.section].some(group => group.length === 1 && group[0] === sourceId);
        } else {
            sameGroup = destination.includes(sourceId);
        }
    }
    if (index === origin && sameGroup)
        return null;
    const args = ["move", sourceId, target.section, "--" + side, anchor];
    if (target.newIsland)
        args.push("--new-island");
    return args;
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

// What fits in every section of a bar holding those islands. Side sections
// determine the limits of the inner ones.
function fittedBar(groups, widths, metrics) {
    const sideMax = sideLimit(metrics.width, metrics.spacing);
    const left = fitted(groups.left, widths, sideMax, metrics);
    const right = fitted(groups.right, widths, sideMax, metrics);
    const center = fitted(groups.center, widths,
                          centerLimit(metrics.width, left.width, right.width, metrics.spacing), metrics);
    const inner = (name, side) => fitted(groups[name], widths,
        innerLimit((metrics.width - center.width) / 2 - side.width, metrics.spacing), metrics);
    return {left: left, "center-left": inner("center-left", left), center: center,
            "center-right": inner("center-right", right), right: right};
}

// Apply the CLI placement to a copy, then measure the destination with its
// post-move width limit.
function fitsMove(layout, widths, args, metrics) {
    const [, source, section, side, anchor, placement] = args;
    const wholeGroup = args.includes("--group");
    const members = wholeGroup ? groupMembers(layout, source) : [source];
    const groups = {};
    for (const name of sections()) {
        groups[name] = (layout[name] || []).map(island => island.filter(id => !members.includes(id)))
            .filter(island => island.length);
    }
    if (anchor === undefined) {
        groups[section].push(members);
    } else {
        const target = groups[section];
        const group = target.findIndex(island => island.includes(anchor));
        const offset = side === "--after" ? 1 : 0;
        if (wholeGroup || placement === "--new-island")
            target.splice(group + offset, 0, members);
        else
            target[group].splice(target[group].indexOf(anchor) + offset, 0, source);
    }
    if (metrics.flat) {
        for (const name of sections())
            groups[name] = [flat(groups, name)];
    }
    const moved = wholeGroup ? members.filter(id => widths[id] > 0) : members;
    const placed = fittedBar(groups, widths, metrics)[section].ids;
    return moved.length > 0 && moved.every(id => placed.includes(id));
}
