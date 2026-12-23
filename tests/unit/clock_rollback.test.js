// A wait must not stretch when the wall clock is set back, by any amount (issue #268).
// The QML methods and handlers run as they are written. The test moves two clocks by hand: the wall
// clock (Date.now) and the elapsed time that drives the single-shot Timers and the ElapsedTimers.
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const {fakeTimer, fakeElapsed} = require('./fake_timer.js');

const core = path.join(__dirname, '../../shell/core');
const NOW = 1_700_000_000_000;
const HOUR = 3_600_000;

function load(file, state) {
    const source = fs.readFileSync(path.join(core, file), 'utf8');
    // Numeric properties with their literal initial values, so every number of the service exists.
    for (const match of source.matchAll(/^    property (?:double|int) (\w+): (\d+)(?: \/\/.*)?$/gm))
        if (!(match[1] in state)) state[match[1]] = Number(match[2]);
    const ctx = vm.createContext(state);
    ctx.service = ctx;
    ctx.clock = NOW;
    ctx.Date = {now: () => ctx.clock};
    // Every Timer of the file with an id, unless the state gives it. It must be written in one line, with
    // at most an interval and a handler; anything else is an error, never left out.
    const timers = [];
    for (const [line, id, rest] of source.matchAll(/^    Timer \{\s*id: (\w+)(.*)$/gm)) {
        if (id in state) continue;
        const parts = rest.match(/^(?:; interval: (\d+))?(?:; onTriggered: (.+?))? \}$/);
        assert.ok(parts, 'unsupported Timer, give it in the state: ' + line);
        const [, interval, handler = ''] = parts;
        const triggered = new vm.Script('(function() {' + handler + '})()');
        ctx[id] = fakeTimer(Number(interval || 0), () => triggered.runInContext(ctx));
        timers.push(ctx[id]);
    }
    for (const [, id] of source.matchAll(/^    ElapsedTimer \{ id: (\w+) \}$/gm)) {
        ctx[id] = fakeElapsed();
        timers.push(ctx[id]);
    }
    // Time goes by: both clocks move, and the Timers that end run their handler.
    ctx.pass = ms => {
        ctx.clock += ms;
        timers.forEach(timer => timer.pass(ms));
    };
    const oneLine = /^    function (\w+)\((.*?)\): \w+ \{(.*)\}$/gm;
    const multiLine = /^    function (\w+)\((.*?)\): \w+ \{([\s\S]*?)^    \}/gm;
    const render = m => 'function ' + m[1] + '(' + m[2].replace(/:\s*\w+/g, '') + ') {' + m[3] + '}';
    vm.runInContext([...source.matchAll(oneLine)].map(render)
        .concat([...source.replace(oneLine, '').matchAll(multiLine)].map(render)).join('\n'), ctx);
    // The body of a signal handler, run with its parameters as globals.
    ctx.handler = (pattern, values = {}) => {
        const body = source.match(pattern)[1];
        Object.assign(ctx, values);
        vm.runInContext('(function() {' + body + '})()', ctx);
    };
    return ctx;
}

// `attempt()` says whether the service ran something. `fail()` ends that run and starts a wait.
function checkRollback(attempt, fail, ctx, delay) {
    assert.equal(attempt(), true);
    fail();
    assert.equal(attempt(), false, 'the wait holds while the clock is right');
    ctx.pass(delay - 1);
    assert.equal(attempt(), false, 'the wait lasts its whole delay');
    // Set back to just after the start of the wait: the time read is still later than that start.
    ctx.clock -= delay - 1000;
    ctx.pass(1);
    assert.equal(attempt(), true, 'a clock partly set back does not stretch the wait');
    fail();
    ctx.clock -= HOUR;
    ctx.pass(2 * delay - 1);
    assert.equal(attempt(), false, 'a clock set back does not cut the next, longer wait');
    ctx.pass(1);
    assert.equal(attempt(), true, 'a clock set back before the wait does not stretch it');
}

test('Bluetooth waits its delay whatever the clock does', () => {
    const calls = [];
    const s = load('BluetoothService.qml', {stage: '', busy: false, devicesUrgent: false, devicesPending: false,
        readFailed: false, messageKey: '', noticeAtRead: '', connecting: false, pairWanted: false,
        // A search in progress: failure() only schedules the retry.
        scanWanted: true,
        runner: {missing: false, run(args) { calls.push(args); return true; }}});
    checkRollback(() => {
        const before = calls.length;
        s.refresh();
        return calls.length > before;
    }, () => s.failure(), s, 30000);
});

function gpu() {
    const launches = [];
    const process = {set running(value) { if (value) launches.push(1); this.value = value; },
        get running() { return this.value === true; }};
    const s = load('GpuService.qml', {settings: {interval: 5}, nvidiaEnabled: true, pending: false, failed: false,
        launched: false, starting: false, startFailed: false, output: '', nvidiaCards: [], Model: {interval: () => 1, nvidia: () => []},
        process, deadline: {restart() {}, stop() {}}});
    s.attempt = tick => {
        const before = launches.length;
        s.refresh(tick);
        return launches.length > before;
    };
    s.launches = launches;
    s.end = code => { s.process.running = false; s.complete(code); };
    return s;
}

test('NVIDIA queries wait their delay whatever the clock does', () => {
    const s = gpu();
    checkRollback(s.attempt, () => s.end(1), s, 30000);
});

test('NVIDIA queries keep the minimum time between good samples when the clock is set back', () => {
    const s = gpu();
    s.Model.nvidia = () => [{percent: 1}];
    s.refresh();
    s.end(0);
    s.clock -= HOUR;
    s.pass(4999);
    s.refresh();
    assert.equal(s.launches.length, 1);
    s.pass(1);
    s.refresh();
    assert.equal(s.launches.length, 2);
});

test('a NVIDIA tick that lands a little early still queries, and none lands too close (#278)', () => {
    const s = gpu();
    s.Model.nvidia = () => [{percent: 1}];
    s.refresh();
    s.end(0);
    // Real ticks drift by about 250 ms: this one used to be skipped and 5 s became 10 s.
    s.pass(4750);
    assert.equal(s.attempt(), false); // anything but a tick keeps the full 5 s
    assert.equal(s.attempt(true), true);
    s.end(0);
    s.pass(4000);
    assert.equal(s.attempt(true), false);
});

test('the NVIDIA tick tolerance is a tenth of the wait, at 1, 5 and 10 s (#278)', () => {
    for (const [interval, wait] of [[1, 5000], [5, 5000], [10, 10000]]) {
        const s = gpu();
        s.Model.interval = () => interval;
        s.Model.nvidia = () => [{percent: 1}];
        s.refresh();
        s.end(0);
        s.pass(wait * 0.9 - 1);
        assert.equal(s.attempt(true), false, 'one ms short of the tolerance, interval ' + interval);
        s.pass(1);
        assert.equal(s.attempt(true), true, 'exactly at the tolerance, interval ' + interval);
        s.end(0);
        s.pass(wait - 1);
        assert.equal(s.attempt(false), false, 'a request that is not a tick keeps the whole wait, interval ' + interval);
        s.pass(1);
        assert.equal(s.attempt(false), true, 'and the whole wait is enough, interval ' + interval);
    }
});

test('the repeating NVIDIA Timer asks as a tick (#278)', () => {
    const source = fs.readFileSync(path.join(core, 'GpuService.qml'), 'utf8');
    const block = source.match(/^    Timer \{\n(?:        .*\n)+?    \}$/gm).find(text => /repeat: true/.test(text));
    const handler = block.match(/onTriggered: (.+)/)[1];
    const s = gpu();
    s.Model.nvidia = () => [{percent: 1}];
    s.refresh();
    s.end(0);
    s.pass(4500);
    const before = s.launches.length;
    vm.runInContext('(function() {' + handler + '})()', s);
    assert.equal(s.launches.length, before + 1, 'the timer handler gets the tick tolerance');
});

test('a NVIDIA query that fails after the clock is set back still starts its retry wait', () => {
    const s = gpu();
    s.refresh();
    s.pass(10);
    s.clock -= HOUR;
    s.end(1);
    // Past the wait counted from the start of the query: only the wait of the failure holds now.
    s.pass(29999);
    s.refresh();
    assert.equal(s.launches.length, 1);
    s.pass(1);
    s.refresh();
    assert.equal(s.launches.length, 2);
});

test('power profiles wait their delay whatever the clock does', () => {
    let calls = 0;
    const s = load('PowerProfilesService.qml', {snapshot: null, requested: '', stage: '', busy: false,
        wanted: false, stale: false, answered: false, commandMissing: false, messageKey: '',
        cliLoader: {item: {exists: true, run() { calls++; return true; }}}});
    checkRollback(() => {
        const before = calls;
        s.read(false);
        return calls > before;
    }, () => s.failPoll(), s, 30000);
});

test('a good power profiles reading ends the wait of a failed one', () => {
    let calls = 0;
    const s = load('PowerProfilesService.qml', {snapshot: null, requested: '', stage: '', busy: false,
        wanted: false, stale: false, answered: false, commandMissing: false, messageKey: '',
        announced: false, lastActive: null, watchers: 0,
        Model: {parsePowerProfiles: () => ({active: 'balanced'})},
        cliLoader: {item: {exists: true, run() { calls++; return true; }}}});
    s.read(false);
    s.finished(1, '');
    s.read(false);
    assert.equal(calls, 1, 'the failed reading starts a wait');
    // The panel opening reads without waiting.
    s.read(true);
    s.finished(0, '');
    s.read(false);
    assert.equal(calls, 3);
});

function brightness() {
    const s = load('SysfsService.qml', {available: true, writable: true, writing: false, messageKey: '',
        entries: [{name: 'intel_backlight'}], Model: {brightnessArgs: () => ['set']},
        sources: {count: 0}, missing: false,
        writerLoader: {item: {run() { s.calls++; return true; }}}});
    s.calls = 0;
    s.attempt = () => {
        const before = s.calls;
        s.writeBrightness(1, false);
        return s.calls > before;
    };
    s.end = code => s.handler(/onFinished: \(code, data\) => \{([\s\S]*?)^            \}/m, {code});
    return s;
}

test('a refused brightness write waits its delay whatever the clock does', () => {
    const s = brightness();
    checkRollback(s.attempt, () => s.end(1), s, 30000);
});

test('a good brightness write ends the wait of a refused one', () => {
    const s = brightness();
    s.end(1);
    assert.equal(s.attempt(), false);
    s.end(0);
    assert.equal(s.attempt(), true);
});

function nightlight() {
    const s = load('NightlightService.qml', {moduleEnabled: true, available: true, requested: false,
        startPending: false, restartPending: false, targetTemperature: 4500,
        child: {running: false, processId: null}, stopDeadline: {running: false, stop() {}},
        startDeadline: {restart() {}, stop() {}}, toggleLater: {start() {}}, wlsunset: {checked: true, exists: true},
        gammastep: {checked: true}, Quickshell: {env: () => '/run/user/1000'},
        Model: {nightlightCommand: () => ['/usr/bin/wlsunset']}});
    s.attempt = () => { s.toggle(); return s.child.running; };
    return s;
}

test('night light waits its delay after its process ends, whatever the clock does', () => {
    const s = nightlight();
    checkRollback(s.attempt, () => {
        s.child.running = false;
        s.handler(/onExited: \(code, status\) => \{([\s\S]*?)^        \}/m, {code: 1, status: 0});
    }, s, 30000);
});

test('night light waits its delay after it failed to start, whatever the clock does', () => {
    const s = nightlight();
    checkRollback(s.attempt, () => s.handler(
        /id: startDeadline; interval: 1500\s+onTriggered: \{([\s\S]*?)^        \}/m), s, 30000);
});

function power() {
    const ran = [];
    const s = load('PowerService.qml', {armedAction: '', busy: false, messageKey: '',
        Model: {powerCommand: action => ['/usr/bin/systemctl', action]}});
    const expiresAt = fs.readFileSync(path.join(core, 'PowerService.qml'), 'utf8')
        .match(/readonly property double expiresAt: (.*)$/m)[1];
    Object.defineProperty(s, 'expiresAt', {get: () => vm.runInContext(expiresAt, s)});
    s.ran = ran;
    // These replace the file's own functions, which need the probes of the real service.
    s.can = () => true;
    s.needsConfirmation = () => true;
    s.runnerFor = () => ({run(args) { ran.push(args); return true; }});
    return s;
}

for (const [name, back] of [['partly', 200], ['fully', HOUR]]) {
    test(`a power confirmation keeps only its 400 ms guard when the clock is ${name} set back`, () => {
        const s = power();
        s.arm('reboot');
        s.pass(300);
        s.clock -= back;
        s.execute('reboot');
        assert.equal(s.ran.length, 0);
        assert.equal(s.armedAction, 'reboot');
        s.pass(99);
        s.execute('reboot');
        assert.equal(s.ran.length, 0, 'the guard lasts its whole 400 ms');
        s.pass(1);
        s.execute('reboot');
        assert.equal(s.ran.length, 1);
    });
}

test('choosing a power action again does not move its guard or its expiry when the clock is set back', () => {
    const s = power();
    s.arm('poweroff');
    s.pass(4000);
    s.clock -= HOUR;
    s.arm('poweroff');
    s.pass(999);
    assert.equal(s.armedAction, 'poweroff');
    s.pass(1);
    assert.equal(s.armedAction, '', 'the confirmation expires 5 s after it was armed');
});

test('a power confirmation also expires with the wall clock, as after a suspend', () => {
    const s = power();
    s.arm('reboot');
    // Suspended: the clock moves on but the Timers do not.
    s.clock += 5000;
    s.execute('reboot');
    assert.equal(s.ran.length, 0);
    assert.equal(s.armedAction, '');
});
