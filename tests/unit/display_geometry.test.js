const assert = require("node:assert/strict");
const Geometry = require("../../shell/modules/display/Geometry.js");

const rect = (name, x, y, width, height) => ({name, x, y, width, height});
const A = rect("A", 0, 0, 1920, 1080);
const B = rect("B", 1920, 0, 1280, 720);
const at = (rects, name, spot) => rects.map(item => item.name === name ? {...item, ...spot} : item);

// Dropped next to a neighbour, a monitor lines up with its edges and its centre.
assert.deepEqual(Geometry.target([A, B], "B", 1930, 10, 24), {x: 1920, y: 0});
assert.deepEqual(Geometry.target([A, B], "B", 1925, 350, 24), {x: 1920, y: 360});
assert.deepEqual(Geometry.target([A, B], "B", 1920, 175, 24), {x: 1920, y: 180});
assert.deepEqual(Geometry.target([A, B], "B", 1920, 100, 24), {x: 1920, y: 100});
assert.deepEqual(Geometry.target([A, B], "B", -1300, 10, 24), {x: -1280, y: 0});
assert.deepEqual(Geometry.target([A, B], "B", 330, 1090, 24), {x: 320, y: 1080});
assert.deepEqual(Geometry.target([A, B], "B", 5, 1100, 24), {x: 0, y: 1080});
assert.deepEqual(Geometry.target([A, B], "B", 600, -700, 0), {x: 600, y: -720});

// Far away, it is pulled against the layout: no gaps.
assert.deepEqual(Geometry.target([A, B], "B", 5000, 100, 24), {x: 1920, y: 100});
// Dropped over another monitor, it goes to the nearest free side: no overlaps.
assert.deepEqual(Geometry.target([A, B], "B", 500, 300, 24), {x: 500, y: 1080});
// A monitor that only touches by a corner is not joined, so none is picked.
for (const [x, y] of [[3000, 1200], [-2000, -2000], [1920, 1100], [900, 900]]) {
    const spot = Geometry.target([A, B], "B", x, y, 24);
    const after = at([A, B], "B", spot);
    assert.ok(Geometry.touches(after[0], after[1]), `${x},${y}`);
    assert.ok(!Geometry.overlaps(after[0], after[1]), `${x},${y}`);
}

// The monitor in the middle of a row cannot leave it without leaving a gap between the others.
const C = rect("C", 3200, 0, 1000, 700);
const row = [A, B, C];
const middle = Geometry.target(row, "B", 0, 1500, 24);
assert.deepEqual(middle, {x: 1920, y: 699});
assert.ok(Geometry.joined(at(row, "B", middle)));
// An end one can go anywhere it touches.
assert.deepEqual(Geometry.target(row, "C", 0, -1000, 24), {x: 0, y: -700});
// Where a gap already was, moving still works, and nothing is picked from a lone monitor.
assert.deepEqual(Geometry.target([A, rect("B", 3000, 0, 1280, 720)], "B", 1930, 10, 24), {x: 1920, y: 0});
assert.deepEqual(Geometry.target([A], "A", 700, 700, 24), {x: 0, y: 0});

// Mirrored monitors (on the same spot) can be pulled apart.
assert.deepEqual(Geometry.target([A, rect("B", 0, 0, 1920, 1080)], "B", 1900, 0, 24), {x: 1920, y: 0});

// Arrow keys: the nearest valid spot in that direction, lined up with edges or centres.
assert.deepEqual(Geometry.step([A, B], "B", "down"), {x: 1920, y: 180});
assert.deepEqual(Geometry.step(at([A, B], "B", {y: 180}), "B", "down"), {x: 1920, y: 360});
assert.deepEqual(Geometry.step([A, B], "B", "left"), {x: 640, y: -720});
assert.deepEqual(Geometry.step([A, B], "B", "up"), {x: 640, y: -720});
assert.equal(Geometry.step([A, B], "B", "right"), null);
assert.equal(Geometry.step([A], "A", "left"), null);
for (const direction of ["left", "right", "up", "down"]) {
    const spot = Geometry.step(row, "B", direction);
    if (spot !== null)
        assert.ok(Geometry.joined(at(row, "B", spot)), direction);
}

// A monitor that is not on the canvas (off or gone) has no spot: nothing throws, nothing moves.
assert.equal(Geometry.step([A, B], "OFF", "left"), null);
assert.equal(Geometry.step([], "OFF", "down"), null);
assert.equal(Geometry.step([A, B], "B", "sideways"), null);
assert.equal(Geometry.target([A, B], "OFF", 0, 0, 24), null);
assert.equal(Geometry.target([], "OFF", 0, 0, 24), null);

// The canvas fits the layout with a monitor of room on every side, centred.
const view = Geometry.fit([A, B], 352, 176);
assert.equal(view.scale, 0.05);
assert.ok(Math.abs(view.left + 1920) < 1e-6, String(view.left));
assert.ok(Math.abs(view.top + 1220) < 1e-6, String(view.top));
assert.deepEqual(Geometry.fit([], 100, 50), {scale: 1, left: 0, top: 0});
