// Waits measured with Date.now() must not stretch when the wall clock is set back (issue #268).
// The QML methods and handlers run as they are written, with a clock the test moves by hand.
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const core = path.join(__dirname, '../../shell/core');
const NOW = 1_700_000_000_000;
const HOUR = 3_600_000;

function load(file, state) {
    const source = fs.readFileSync(path.join(core, file), 'utf8');
    // Numeric properties with their literal initial values, so every time mark of the service exists.
    for (const match of source.matchAll(/^    property (?:double|int) (\w+): (\d+)$/gm))
        if (!(match[1] in state)) state[match[1]] = Number(match[2]);
    const ctx = vm.createContext(state);
    ctx.service = ctx;
    ctx.clock = NOW;
    ctx.Date = {now: () => ctx.clock};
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
    ctx.clock += delay - 1;
    assert.equal(attempt(), false, 'the wait lasts its whole delay');
    ctx.clock = NOW - HOUR;
    assert.equal(attempt(), true, 'a clock set back does not stretch the wait');
    fail();
    assert.equal(attempt(), false, 'the next wait is measured with the new time');
    ctx.clock += 300000;
    assert.equal(attempt(), true);
}

test('Bluetooth does not wait for the old time after the clock is set back', () => {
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

test('NVIDIA queries do not wait for the old time after the clock is set back', () => {
    const s = load('GpuService.qml', {settings: {interval: 5}, nvidiaEnabled: true, pending: false, failed: false, output: '',
        nvidiaCards: [],Model: {interval: () => 1, nvidia: () => []},
        process: {running: false}, deadline: {restart() {}, stop() {}}});
    const attempt = () => { s.refresh(); return s.pending; };
    checkRollback(attempt, () => { s.process.running = false; s.complete(1); }, s, 30000);
    // The wait between two good samples too: it is set when the query starts.
    s.Model.nvidia = () => [{percent: 1}];
    s.process.running = false;
    s.complete(0);
    assert.equal(attempt(), false);
    s.clock -= HOUR;
    assert.equal(attempt(), true);
});

test('power profiles are read again at once after the clock is set back', () => {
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

test('a refused brightness write can be retried after the clock is set back', () => {
    let calls = 0;
    const s = load('SysfsService.qml', {available: true, writable: true, writing: false, messageKey: '',
        entries: [{name: 'intel_backlight'}], Model: {brightnessArgs: () => ['set']},
        sources: {count: 0}, missing: false,
        writerLoader: {item: {run() { calls++; return true; }}}});
    checkRollback(() => {
        const before = calls;
        s.writeBrightness(1, false);
        return calls > before;
    }, () => s.handler(/onFinished: \(code, data\) => \{([\s\S]*?)^            \}/m, {code: 1}), s, 30000);
});

function nightlight() {
    const s = load('NightlightService.qml', {moduleEnabled: true, available: true, requested: false,
        startPending: false, restartPending: false, targetTemperature: 4500,
        child: {running: false, processId: null}, stopDeadline: {running: false, stop() {}},
        startDeadline: {restart() {}, stop() {}}, wlsunset: {checked: true, exists: true},
        gammastep: {checked: true}, Quickshell: {env: () => '/run/user/1000'},
        Model: {nightlightCommand: () => ['/usr/bin/wlsunset']}});
    s.attempt = () => { s.toggle(); return s.child.running; };
    return s;
}

test('night light can start again after its process ends and the clock is set back', () => {
    const s = nightlight();
    checkRollback(s.attempt, () => {
        s.child.running = false;
        s.handler(/onExited: \(code, status\) => \{([\s\S]*?)^        \}/m, {code: 1, status: 0});
    }, s, 30000);
});

test('night light can start again after it failed to start and the clock is set back', () => {
    const s = nightlight();
    checkRollback(s.attempt, () => s.handler(
        /id: startDeadline; interval: 1500\s+onTriggered: \{([\s\S]*?)^        \}/m), s, 30000);
});

function power() {
    const ran = [];
    const s = load('PowerService.qml', {armedAction: '', busy: false, messageKey: '',
        expiry: {interval: 5000, restarts: 0, restart() { this.restarts++; }, stop() {}},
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

test('a power confirmation keeps only its 400 ms guard after the clock is set back', () => {
    const s = power();
    s.arm('reboot');
    s.clock -= HOUR;
    s.execute('reboot');
    assert.equal(s.ran.length, 0, 'the double-click guard starts again');
    assert.equal(s.armedAction, 'reboot');
    s.clock += 399;
    s.execute('reboot');
    assert.equal(s.ran.length, 0);
    s.clock += 1;
    s.execute('reboot');
    assert.equal(s.ran.length, 1);
});

test('choosing a power action again after the clock is set back arms it anew', () => {
    const s = power();
    s.arm('poweroff');
    s.clock += 100;
    s.arm('poweroff');
    assert.equal(s.expiry.restarts, 1, 'a repeated choice does not move the mark');
    s.clock -= HOUR;
    s.arm('poweroff');
    assert.equal(s.expiry.restarts, 2);
    assert.equal(s.armedAt, s.clock);
});
