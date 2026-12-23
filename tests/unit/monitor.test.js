const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = path.resolve(__dirname, '../..');
const model = vm.createContext({});
vm.runInContext(fs.readFileSync(path.join(root, 'shell/core/MonitorModel.js'), 'utf8'), model);
const fixture = name => fs.readFileSync(path.join(root, 'tests/fixtures/monitor', name), 'utf8');
const plain = value => JSON.parse(JSON.stringify(value));

test('CPU deltas exclude guest double counting, handle hotplug and bad rows', () => {
    const before = model.cpuStat(fixture('stat-before'));
    const after = model.cpuStat(fixture('stat-after'));
    assert.equal(before.cpu.total, 1000);
    assert.deepEqual(plain(model.cpuUsage(before, after)), [
        {name: 'cpu', percent: 35}, {name: 'cpu0', percent: 40}, {name: 'cpu1', percent: 30}]);
    assert.deepEqual(plain(model.cpuUsage({}, after)), []);
    assert.deepEqual(plain(model.cpuUsage(after, before)), []);
    assert.deepEqual(plain(model.cpuUsage(before, before)), []);
    for (const input of ['', 'cpu 0 0 nope 0', 'cpu 1 0 1', 'cpu 1 0 0 99999999999999999999'])
        assert.deepEqual(plain(model.cpuStat(input)), {});
});

test('CPU clamps decreasing iowait and retains cores on invalid deltas', () => {
    const previous = {cpu: {total: 100, idle: 60}, cpu0: {total: 50, idle: 30}};
    const last = [{name: 'cpu', percent: 40}, {name: 'cpu0', percent: 40}];
    assert.deepEqual(plain(model.cpuUsage(previous,
        {cpu: {total: 110, idle: 55}, cpu0: {total: 60, idle: 50}}, last)),
        [{name: 'cpu', percent: 100}, {name: 'cpu0', percent: 0}]);
    assert.deepEqual(plain(model.cpuUsage(previous, previous, last)), last);
    assert.deepEqual(plain(model.cpuUsage(previous, {}, last)), last);
    assert.deepEqual(plain(model.cpuUsage(previous,
        {cpu: {total: 90, idle: 50}, cpu0: {total: 60, idle: 35}}, last)),
        [{name: 'cpu', percent: 40}, {name: 'cpu0', percent: 50}]);
});

test('loadavg and interval validation reject malformed input', () => {
    assert.deepEqual(plain(model.loadAverage('0.50 1.25 2.00 1/100 234')), [0.5, 1.25, 2]);
    for (const input of ['', '1 2', '-1 0 0', '0 1 NaN', '0 1 2oops'])
        assert.equal(model.loadAverage(input), null);
    for (const value of [0, 11, true, '2', null, 1.5]) assert.equal(model.interval(value), 2);
    for (const value of [1, 2, 10]) assert.equal(model.interval(value), value);
});

test('RAM uses MemAvailable; swap and optional fields are explicit', () => {
    const memory = model.memory(fixture('meminfo'));
    assert.equal(memory.used, 5000000 * 1024);
    assert.equal(memory.total, 8000000 * 1024);
    assert.equal(memory.percent, 63);
    assert.equal(memory.swapUsed, 500000 * 1024);
    assert.equal(model.memory('MemTotal: 10 kB\nMemAvailable: 10 kB').swapUsed, null);
    assert.equal(model.memory('MemTotal: 10 kB\nMemAvailable: 0 kB\nSwapTotal: 0 kB\nSwapFree: 0 kB').swapUsed, 0);
    for (const input of ['', 'MemTotal: 0 kB\nMemAvailable: 0 kB',
        'MemTotal: 1 kB\nMemAvailable: 2 kB', 'MemTotal: 10 kB',
        'MemTotal: 10 kB\nMemAvailable: NaN kB']) assert.equal(model.memory(input), null);
});

test('NVIDIA accepts multiple GPUs and optional unsupported metrics', () => {
    const cards = plain(model.nvidia(fixture('nvidia.csv')));
    assert.equal(cards.length, 3);
    assert.deepEqual(cards[0], {name: 'NVIDIA 0', percent: 43, used: 1073741824, total: 8589934592, temperature: 61});
    assert.equal(cards[1].percent, 0);
    assert.equal(cards[1].used, null);
    assert.equal(cards[1].temperature, null);
    assert.equal(cards[2].used, null);
    assert.equal(cards[2].temperature, null);
    assert.deepEqual(plain(model.nvidia('')), []);
    assert.equal(model.number('50\n', 100), 50);
    for (const raw of ['', '101', '-1', '5oops', 'NaN', '<b>5</b>'])
        assert.equal(model.number(raw, 100), null);
});

test('hwmon sensors and soft theme thresholds reject invalid readings', () => {
    for (const row of JSON.parse(fixture('hwmon.json'))) {
        assert.equal(model.temperature(row.input, 1000), row.expected);
        assert.equal(model.cpuSensor(row.name), row.name.trim() !== 'acpitz');
    }
    assert.equal(model.cpuSensor('coretemp\nmalicious'), false);
    assert.equal(model.severity(74.9), '');
    assert.equal(model.severity(75), 'warning');
    assert.equal(model.severity(90), 'critical');
    assert.equal(model.bytes(null), '—');
    assert.equal(model.bytes(1073741824), '1.0 GiB');
});

function gpuRunner() {
    const source = fs.readFileSync(path.join(root, 'shell/core/GpuService.qml'), 'utf8');
    // Exercise the QML methods with the elapsed time driven by hand; real QML loading,
    // lifecycle and discovery are covered separately in test_monitor.py.
    const matches = [...source.matchAll(/^    function (\w+)\((.*?)\): \w+ \{([\s\S]*?)^    \}/gm)];
    assert.deepEqual(matches.map(match => match[1]),
        ['refresh', 'configure', 'collect', 'complete', 'abort', 'launchFailed']);
    const methods = matches.map(match => 'function ' + match[1] + '(' + match[2].replace(/:\s*\w+/g, '') + ') {' + match[3] + '}').join('\n');
    const state = {Model: model, generation: 0, nvidiaEnabled: false, pending: false, failed: false, output: '', remaining: 0,
        settings: {interval: 1}, launched: false, backoff: 0, retryDelay: 30000, now: 1000000, wall: Date.UTC(2026, 0, 1),
        starting: false, startFailed: false,
        nvidiaCards: [], signals: [], process: {running: false, processId: 123},
        deadline: {running: false, restart() {this.running = true;}, stop() {this.running = false;}}};
    // `now` is monotonic time, read through ElapsedTimer; `wall` is the system clock, which can jump.
    const elapsedTimer = () => {
        let start = state.now;
        return {elapsedMs: () => state.now - start, restartMs() { start = state.now; }};
    };
    state.sinceLaunch = elapsedTimer();
    state.sinceFailure = elapsedTimer();
    state.Date = {now: () => state.wall};
    state.advance = ms => { state.now += ms; state.wall += ms; };
    state.process.signal = signal => state.signals.push(signal);
    vm.createContext(state);
    vm.runInContext(methods, state);
    state.reply = (code, text) => {
        state.collect(text, true); state.process.running = false; state.complete(code);
    };
    // What the QML change handler does when the module settings are applied.
    state.declare = value => { state.nvidiaEnabled = value; state.configure(); };
    return state;
}

test('NVIDIA is not launched unless the module settings declare it', () => {
    const state = gpuRunner();
    for (let i = 0; i < 5; i++) state.refresh();
    assert.equal(state.generation, 5); // sysfs sampling continues
    state.declare(false);
    assert.equal(state.process.running, false);
    assert.equal(state.deadline.running, false);
    assert.equal(state.pending, false);
});

test('withdrawing NVIDIA drops its readings and an in-flight reply without backoff', () => {
    const state = gpuRunner();
    state.declare(true); state.reply(0, '43, 1024, 8192, 61');
    state.advance(5000); state.refresh();
    state.declare(false);
    assert.deepEqual(plain(state.nvidiaCards), []);
    state.reply(0, '43, 1024, 8192, 61');
    assert.deepEqual(plain(state.nvidiaCards), []);
    assert.equal(state.pending, false);
    assert.equal(state.retryDelay, 30000);
    state.declare(true);
    state.advance(5000); state.refresh();
    assert.equal(state.process.running, true);
});

test('toggling the NVIDIA declaration never launches queries less than 5 s apart', () => {
    const state = gpuRunner();
    const launches = [];
    for (let i = 0; i < 20; i++) {
        state.declare(false); state.declare(true);
        if (state.process.running) {
            launches.push(state.now);
            state.reply(0, '10, 1, 2, 50');
        }
        state.advance(800);
    }
    assert.deepEqual(launches.map(time => time - launches[0]), [0, 5600, 11200]);
});

test('declaring NVIDIA again resets the failure backoff but keeps the launch minimum', () => {
    const state = gpuRunner();
    state.declare(true); state.reply(1, '');
    state.advance(30000); state.refresh(); state.reply(1, '');
    state.declare(false);
    state.declare(true);
    assert.equal(state.retryDelay, 30000);
    state.advance(4999); state.refresh();
    assert.equal(state.process.running, false);
    state.advance(1); state.refresh();
    assert.equal(state.process.running, true);
});

test('an executable that cannot start is not retried until NVIDIA is turned off and on', () => {
    const state = gpuRunner();
    state.declare(true);
    state.process.running = false; state.launchFailed();
    assert.equal(state.pending, false);
    assert.equal(state.deadline.running, false);
    for (let i = 0; i < 5; i++) { state.advance(300000); state.refresh(); }
    assert.equal(state.process.running, false);
    assert.equal(state.generation, 6); // sysfs sampling continues
    state.declare(false);
    state.declare(true);
    assert.equal(state.process.running, true);
});

test('shared NVIDIA runner serializes, samples at >=5 seconds and retries failures with capped backoff', () => {
    const state = gpuRunner();
    state.declare(true); state.collect('43, 1024, 8192, ', true);
    state.refresh();
    assert.equal(state.pending, true);
    assert.equal(state.output, '43, 1024, 8192, ');
    state.reply(0, '61\n');
    assert.equal(state.nvidiaCards[0].percent, 43);
    assert.equal(state.deadline.running, false);
    assert.equal(state.pending, false);
    state.refresh();
    assert.equal(state.process.running, false);
    state.advance(5000); state.refresh(); state.reply(0, '0, 0, 1024, 50');
    assert.equal(state.nvidiaCards[0].percent, 0);
    state.advance(5000); state.refresh(); state.reply(1, '');
    assert.deepEqual(plain(state.nvidiaCards), []);
    for (let i = 0; i < 5; i++) state.refresh();
    assert.equal(state.nvidiaEnabled, true);
    assert.equal(state.process.running, false);
    assert.equal(state.pending, false);
    for (const delay of [30000, 60000, 120000, 240000, 300000, 300000]) {
        state.advance(delay - 1); state.refresh();
        assert.equal(state.process.running, false);
        state.advance(1); state.refresh();
        assert.equal(state.process.running, true);
        state.reply(1, '');
    }
    state.advance(300000); state.refresh(); state.reply(0, '10, 1, 2, 50');
    assert.equal(state.retryDelay, 30000);
    state.advance(5000); state.refresh();
    assert.equal(state.process.running, true);
});

test('jumps of the system clock neither skip nor stretch the NVIDIA waits', () => {
    // [exit code, wait]: minimum between launches, failure backoff.
    for (const [code, wait] of [[0, 5000], [1, 30000]]) {
        for (const jump of [3600000, -3600000]) {
            const state = gpuRunner();
            state.declare(true); state.reply(code, '10, 1, 2, 50');
            state.wall += jump; state.refresh();
            assert.equal(state.process.running, false);
            state.advance(wait - 1); state.refresh();
            assert.equal(state.process.running, false);
            state.advance(1); state.refresh();
            assert.equal(state.process.running, true);
        }
    }
});

test('NVIDIA timeout, stderr budget, and start timeout defer retries without overlapping processes', () => {
    for (const failure of ['timeout', 'overflow', 'start']) {
        const state = gpuRunner();
        state.declare(true);
        state.collect('43, 1024, 8192, ', true);
        if (failure === 'overflow') state.collect('x'.repeat(5000), false);
        else {
            // The deadline can expire before the process reports a PID: nothing to signal.
            if (failure === 'start') state.process.processId = null;
            state.abort();
        }
        assert.equal(state.output, '');
        assert.deepEqual(plain(state.nvidiaCards), []);
        if (failure === 'start') {
            assert.deepEqual(state.signals, []);
            assert.equal(state.process.running, false);
        } else {
            assert.deepEqual(state.signals, [9]);
            state.refresh();
            assert.equal(state.failed, true); // cannot overlap the killed process before exit
            state.reply(-1, 'stale data');
        }
        assert.equal(state.pending, false);
        for (let i = 0; i < 5; i++) state.refresh();
        assert.equal(state.nvidiaEnabled, true);
        assert.equal(state.process.running, false);
        assert.equal(state.pending, false);
        assert.deepEqual(plain(state.nvidiaCards), []);
        state.advance(30000); state.refresh();
        assert.equal(state.process.running, true);
    }
});


test('NVIDIA queries leave at the first sampling tick after the minimum time', () => {
    // Seconds between queries with the interval as the key, with every tick on time.
    const apart = {1: 5, 2: 6, 3: 6, 4: 8, 5: 5, 6: 6, 7: 7, 8: 8, 9: 9, 10: 10};
    for (const [interval, seconds] of Object.entries(apart)) {
        const state = gpuRunner();
        state.settings.interval = Number(interval);
        state.declare(true);
        state.reply(0, '10, 1, 2, 50');
        const launched = [0];
        for (let tick = 1; launched.length < 4; tick++) {
            state.advance(interval * 1000);
            state.refresh();
            if (!state.process.running) continue;
            launched.push(tick);
            state.reply(0, '10, 1, 2, 50');
        }
        assert.deepEqual(launched.map(tick => tick * interval),
            [0, seconds, 2 * seconds, 3 * seconds], `${interval} s`);
    }
});

test('changing the interval during the NVIDIA wait keeps the minimum time between queries', () => {
    const state = gpuRunner();
    state.settings.interval = 5;
    state.declare(true); state.reply(0, '10, 1, 2, 50');
    // 3.6 s after the query the interval becomes 1 s: the sampling Timer starts again, out of step.
    state.advance(3600);
    state.settings.interval = 1;
    state.advance(1000); state.refresh();
    assert.equal(state.process.running, false, '4.6 s after the query');
    state.advance(1000); state.refresh();
    assert.equal(state.process.running, true, '5.6 s after the query');
});

test('a late sampling tick does not bring two NVIDIA queries closer than the minimum', () => {
    const state = gpuRunner();
    // The query leaves at a tick 450 ms late; the following ticks are back on their beat.
    state.declare(true); state.reply(0, '10, 1, 2, 50');
    for (const passed of [550, 1000, 1000, 1000, 1000]) {
        state.advance(passed); state.refresh();
        assert.equal(state.process.running, false);
    }
    // 4.55 s have gone by; the next tick is the first one past the 5 s.
    state.advance(1000); state.refresh();
    assert.equal(state.process.running, true);
});

test('NVIDIA respects longer configured intervals and retries malformed success output', () => {
    for (const interval of [1, 2, 5, 10]) {
        const state = gpuRunner();
        state.settings.interval = interval;
        state.declare(true); state.reply(0, '10, 1, 2, 50');
        const minimum = Math.max(5, interval) * 1000;
        state.advance(minimum - 1); state.refresh();
        assert.equal(state.process.running, false);
        state.advance(1); state.refresh();
        assert.equal(state.process.running, true);
        state.reply(0, 'malformed');
        assert.equal(state.backoff, 30000);
        state.advance(30000); state.refresh();
        assert.equal(state.process.running, true);
    }
});
