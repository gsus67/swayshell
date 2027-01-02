const assert = require("node:assert/strict");
const Brightness = require("../../shell/modules/display/Brightness.js");

// A slow writer: a write stays in flight until `finish`, as with an external monitor.
function slowWriter(readings) {
    let queue = {};
    let writing = null;
    const writes = [];
    function write() {
        if (writing !== null)
            return;
        const next = Brightness.take(queue, readings);
        if (next.write !== null) {
            writing = {name: next.write.item.name, percent: next.write.percent};
            writes.push([writing.name, writing.percent]);
        }
        queue = next.queue;
    }
    return {
        writes,
        ask(name, percent) {
            queue = Brightness.ask(queue, name, percent);
            write();
        },
        finish() {
            readings.find(item => item.name === writing.name).percent = writing.percent;
            writing = null;
            write();
        },
        shown(name) {
            return Brightness.shown(queue, writing, name, readings.find(item => item.name === name).percent);
        },
    };
}

const monitors = () => [{name: "eDP-1", state: "ok", percent: 40}, {name: "HDMI-A-1", state: "ok", percent: 70}];

// The control shows the last value asked for, not the old reading, and only that one is written next.
let writer = slowWriter(monitors());
writer.ask("eDP-1", 25);
writer.ask("eDP-1", 60);
writer.ask("eDP-1", 80);
assert.equal(writer.shown("eDP-1"), 80);
writer.finish();
assert.equal(writer.shown("eDP-1"), 80);
writer.finish();
assert.equal(writer.shown("eDP-1"), 80);
assert.deepEqual(writer.writes, [["eDP-1", 25], ["eDP-1", 80]]);

// Going back to the value read before the write in flight ends is still a change.
writer = slowWriter(monitors());
writer.ask("eDP-1", 60);
writer.ask("eDP-1", 40);
assert.equal(writer.shown("eDP-1"), 40);
writer.finish();
writer.finish();
assert.deepEqual(writer.writes, [["eDP-1", 60], ["eDP-1", 40]]);

// Each monitor keeps its own last value.
writer = slowWriter(monitors());
writer.ask("eDP-1", 25);
writer.ask("HDMI-A-1", 50);
writer.ask("eDP-1", 80);
assert.equal(writer.shown("HDMI-A-1"), 50);
writer.finish();
writer.finish();
writer.finish();
assert.deepEqual(writer.writes, [["eDP-1", 25], ["HDMI-A-1", 50], ["eDP-1", 80]]);

// Nothing is written for the value already read, or for a monitor that no longer offers control.
writer = slowWriter(monitors());
writer.ask("eDP-1", 40);
assert.deepEqual(writer.writes, []);
const off = {"DP-1": 10, "eDP-1": 20};
assert.deepEqual(Brightness.take(off, [{name: "eDP-1", state: "denied"}]), {write: null, queue: {}});

// Closing the panel cuts off the write in flight: it is still owed, or the later value that replaces it.
const [laptop, external] = monitors();
const inFlight = {name: "eDP-1", percent: 25};
assert.deepEqual(Brightness.owed({}, inFlight, [laptop, external]), [{item: laptop, percent: 25}]);
assert.deepEqual(Brightness.owed({"eDP-1": 40, "HDMI-A-1": 50}, inFlight, [laptop, external]),
                 [{item: laptop, percent: 40}, {item: external, percent: 50}]);
assert.deepEqual(Brightness.owed({"HDMI-A-1": 70, "DP-1": 10}, null, [laptop, external]), []);
assert.deepEqual(Brightness.owed({"eDP-1": 20}, null, [{name: "eDP-1", state: "denied"}]), []);

// After a failed write the reading of that monitor may be wrong: nothing asked for it is dropped as matching.
const stale = {name: "eDP-1", state: "ok", percent: 40, stale: true};
assert.deepEqual(Brightness.take({"eDP-1": 40}, [stale]), {write: {item: stale, percent: 40}, queue: {}});
assert.deepEqual(Brightness.owed({"eDP-1": 40}, null, [stale]), [{item: stale, percent: 40}]);
assert.deepEqual(Brightness.owed({}, null, [stale]), []);
