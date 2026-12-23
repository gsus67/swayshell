// Placement geometry of the display canvas, shared with tests/unit/display_geometry.test.js.
// A rect is {name, x, y, width, height} in the logical pixels Sway reports (scale and rotation
// included). Nothing here reads or writes anything: the panel asks and the CLI applies.
const START = ["x", "y"];
const SIZE = ["width", "height"];
const DIRECTIONS = {left: [0, -1], right: [0, 1], up: [1, -1], down: [1, 1]};

// Whether two rects share a stretch of `axis` (0 is horizontal, 1 vertical).
function shares(first, second, axis) {
    const start = START[axis], size = SIZE[axis];
    return first[start] < second[start] + second[size] && second[start] < first[start] + first[size];
}

function overlaps(first, second) {
    return shares(first, second, 0) && shares(first, second, 1);
}

// Whether they lie side by side with a stretch of edge in common.
function touches(first, second) {
    return [0, 1].some(axis => shares(first, second, 1 - axis)
        && (first[START[axis]] + first[SIZE[axis]] === second[START[axis]]
            || second[START[axis]] + second[SIZE[axis]] === first[START[axis]]));
}

// Whether every rect is reached from the first through edges in common: no gaps.
function joined(rects) {
    const reached = rects.slice(0, 1);
    for (let index = 0; index < reached.length; index++) {
        for (const rect of rects) {
            if (!reached.includes(rect) && touches(reached[index], rect))
                reached.push(rect);
        }
    }
    return reached.length === rects.length;
}

// `rect` moved to the given spot, with the others in place.
function moved(rects, name, spot) {
    return rects.map(rect => rect.name === name ? Object.assign({}, rect, {x: spot.x, y: spot.y}) : rect);
}

// The spot overlaps nobody and, if the layout had no gaps, leaves none.
function valid(rects, name, spot) {
    const after = moved(rects, name, spot);
    const rect = after.find(other => other.name === name);
    return after.every(other => other === rect || !overlaps(rect, other)) && (joined(after) || !joined(rects));
}

// The coordinates along `axis` where `rect` lines up with the start, the end or the centre of another.
function lines(others, rect, axis) {
    const found = [];
    for (const other of others) {
        const start = other[START[axis]], size = other[SIZE[axis]];
        found.push(start, start + size - rect[SIZE[axis]], Math.round(start + (size - rect[SIZE[axis]]) / 2));
    }
    return found;
}

// `value`, or the target within `threshold` of it that is closest.
function snapTo(value, targets, threshold) {
    const near = targets.filter(target => Math.abs(target - value) <= threshold);
    return near.length === 0 ? value : near.reduce((best, target) => Math.abs(target - value) < Math.abs(best - value) ? target : best);
}

// Every valid spot where `name` lies against another rect, on each of its four sides. `pick` gives,
// for the axis across the contact, the coordinates to try; each is held to a stretch of contact
// (with `clamp`) or dropped when it falls outside of it.
function placements(rects, name, pick, clamp) {
    const rect = rects.find(other => other.name === name);
    const others = rects.filter(other => other !== rect);
    const found = [];
    for (const anchor of others) {
        for (const axis of [0, 1]) {
            const across = 1 - axis;
            const low = anchor[START[across]] - rect[SIZE[across]] + 1;
            const high = anchor[START[across]] + anchor[SIZE[across]] - 1;
            for (const value of pick(across, others, rect)) {
                for (const edge of [anchor[START[axis]] - rect[SIZE[axis]], anchor[START[axis]] + anchor[SIZE[axis]]]) {
                    const held = Math.min(Math.max(value, low), high);
                    if (!clamp && held !== value)
                        continue;
                    const spot = {};
                    spot[START[axis]] = edge;
                    spot[START[across]] = held;
                    found.push(spot);
                }
            }
        }
    }
    return found.filter(spot => valid(rects, name, spot));
}

// Where `name` ends up when dropped with its corner at (x, y): against the nearest rect, lined up
// with the edges and centres within `threshold`. It stays where it was if nothing is valid, and
// null when `name` is not among the rects (a monitor that went away).
function target(rects, name, x, y, threshold) {
    const rect = rects.find(other => other.name === name);
    if (rect === undefined)
        return null;
    const free = [Math.round(x), Math.round(y)];
    const spots = placements(rects, name, (across, others, current) =>
        [snapTo(free[across], lines(others, current, across), threshold)], true);
    const distance = spot => Math.pow(spot.x - free[0], 2) + Math.pow(spot.y - free[1], 2);
    return spots.reduce((best, spot) => best === null || distance(spot) < distance(best) ? spot : best, null)
        ?? {x: rect.x, y: rect.y};
}

// The spot an arrow key takes `name` to: the nearest valid one in that direction, lined up with an
// edge or centre of another, or null (also when `name` is not among the rects: a monitor that is
// off or gone). The least movement along the arrow wins, then the least aside.
function step(rects, name, direction) {
    const rect = rects.find(other => other.name === name);
    if (rect === undefined || DIRECTIONS[direction] === undefined)
        return null;
    const [axis, sign] = DIRECTIONS[direction];
    const current = [rect.x, rect.y];
    const cost = spot => [Math.abs(spot[START[axis]] - current[axis]), Math.abs(spot[START[1 - axis]] - current[1 - axis])];
    const spots = placements(rects, name, (across, others, now) => lines(others, now, across).concat([current[across]]), false)
        .filter(spot => (spot[START[axis]] - current[axis]) * sign > 0);
    return spots.reduce((best, spot) => {
        const [along, aside] = cost(spot), [bestAlong, bestAside] = best ? cost(best) : [Infinity, Infinity];
        return along < bestAlong || (along === bestAlong && aside < bestAside) ? spot : best;
    }, null);
}

// How the logical layout fits a canvas of `width` x `height`: {scale, left, top}, where a logical
// point (x, y) is at ((x - left) * scale, (y - top) * scale). One monitor of room is left on every
// side, so that a monitor can be dropped on any of them.
function fit(rects, width, height) {
    if (rects.length === 0)
        return {scale: 1, left: 0, top: 0};
    const roomX = Math.max(...rects.map(rect => rect.width)), roomY = Math.max(...rects.map(rect => rect.height));
    const left = Math.min(...rects.map(rect => rect.x)) - roomX;
    const top = Math.min(...rects.map(rect => rect.y)) - roomY;
    const spanX = Math.max(...rects.map(rect => rect.x + rect.width)) + roomX - left;
    const spanY = Math.max(...rects.map(rect => rect.y + rect.height)) + roomY - top;
    const scale = Math.min(width / spanX, height / spanY);
    return {scale, left: left - (width / scale - spanX) / 2, top: top - (height / scale - spanY) / 2};
}

if (typeof module !== "undefined")
    module.exports = {fit, joined, overlaps, step, target, touches};
