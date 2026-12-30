const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const {fakeTimer} = require('./fake_timer.js');
const model = {};
vm.createContext(model);
vm.runInContext(fs.readFileSync(path.join(__dirname, '../../shell/core/HardwareModel.js'), 'utf8'), model);
const f = require('../fixtures/hardware.json');
test('sysfs values and optional time', () => {
    assert.equal(model.battery(f.battery).percent, 64);
    assert.equal(model.battery(f.battery).time, '4 h 0 min');
    assert.equal(model.battery({...f.battery, power_now: '0'}).time, '—');
    assert.equal(model.battery({...f.battery, status: 'Charging', energy_full: '48000000'}).time, '2 h 0 min');
    assert.equal(model.battery({...f.battery, status: 'Charging'}).time, '—');
    assert.equal(model.battery({...f.battery, capacity: '101'}), null);
    assert.equal(model.battery({...f.battery, status: '<b>Charging</b>'}), null);
    assert.equal(model.brightness(f.backlight), 50);
    for (const value of ['-1', 'NaN', '1; reboot', '', 'Infinity'])
        assert.equal(model.brightness({brightness: value, max_brightness: '300'}), null);
    assert.equal(model.brightness({brightness: '4', max_brightness: '0'}), null);
    assert.equal(model.brightness({brightness: '301', max_brightness: '300'}), null);
});
test('sysfs accepts system batteries by type and excludes absent and peripheral batteries', () => {
    const battery = {...f.battery, type: 'Battery\n', present: '1\n'};
    assert.equal(model.battery(battery, 'CMB1').percent, 64);
    assert.equal(model.battery(f.battery, 'BAT0').percent, 64);
    assert.equal(model.battery({...battery, present: '0'}, 'BAT0'), null);
    assert.equal(model.battery({...battery, scope: 'Device'}, 'BAT0'), null);
    assert.equal(model.battery({...battery, type: 'Mains'}, 'BAT0'), null);
    assert.equal(model.battery(f.battery, 'AC'), null);
});
test('a present but unreadable system battery is still a system battery', () => {
    const broken = {type: 'Battery\n', present: '1\n', capacity: '', status: ''};
    assert.equal(model.battery(broken, 'BAT0'), null);
    assert.equal(model.systemBattery(broken, 'BAT0'), true);
    assert.equal(model.systemBattery(broken, 'CMB1'), true);
    assert.equal(model.systemBattery({capacity: ''}, 'BAT1'), true);
    assert.equal(model.systemBattery({...broken, present: '0'}, 'BAT0'), false);
    assert.equal(model.systemBattery({...broken, scope: 'Device'}, 'BAT0'), false);
    assert.equal(model.systemBattery({...broken, type: 'Mains'}, 'BAT0'), false);
    assert.equal(model.systemBattery({}, 'AC'), false);
});
test('Bluetooth data stays data and operations only accept paired MACs', () => {
    const state = model.bluetooth(f.show, f.devices, f.paired, f.connected);
    assert.equal(state.powered, true);
    assert.equal(state.adapter, 'AA:BB:CC:DD:EE:FF');
    assert.equal(state.devices.length, 2);
    assert.equal(state.devices[0].connected, true);
    assert.equal(state.devices[1].name.includes('<'), true);
    assert.equal(model.bluetooth('garbage', '', '', ''), null);
    for (const address of ['11:22:33:44:55:66;reboot', 'aa:bb:cc:dd:ee:ff', '$(id)', ''])
        assert.equal(model.deviceArgs('connect', address, state.devices), null);
    assert.equal(model.deviceArgs('pair', '11:22:33:44:55:66', state.devices), null);
    assert.equal(model.deviceArgs('connect', 'FF:FF:FF:FF:FF:FF', state.devices), null);
    assert.equal(model.deviceArgs('connect', state.devices[1].address, state.devices).join('|'), 'connect|AA:BB:CC:11:22:33');
    assert.equal(model.bluetooth(f.show, f.devices, '', f.connected).devices.length, 0);
});
test('settings and action allowlists', () => {
    assert.equal(model.interval(true), 10);
    assert.equal(model.interval(1), 1);
    assert.equal(model.interval(301), 10);
    assert.equal(model.temperature('2500'), 4500);
    assert.equal(model.temperature(6500), 6500);
    assert.equal(model.temperature(2499), 4500);
    assert.equal(model.brightnessArgs('../bad', 1), null);
    assert.equal(model.brightnessArgs('intel_backlight', 1).join('|'), '--device|intel_backlight|--min-value=1|set|5%+');
    assert.equal(model.brightnessSetArgs('intel_backlight', 64.5).join('|'),
        '--device|intel_backlight|--min-value=1|set|65%');
    for (const value of [-1, 101, NaN, Infinity, '75', '1%;echo']) {
        assert.equal(model.brightnessSetArgs('intel_backlight', value), null);
    }
    assert.equal(model.brightnessSetArgs('intel_backlight', 0).at(-1), '1%');
    assert.equal(model.brightnessSetArgs('../bad', 70), null);
    assert.equal(model.powerCommand('reboot;id'), null);
    assert.equal(model.powerCommand('constructor'), null);
    for (const value of [2500, 6500, true, '4000;reboot']) {
        const args = model.nightlightCommand(true, value);
        const day = Number(args[2]), night = Number(args[4]);
        assert.ok(day <= 6500 && night >= 2500 && day > night);
        assert.equal(model.nightlightCommand(false, value)[7], '-r');
    }
});

test('charge/current fallback keeps units paired', () => {
    const charge = {status: 'Discharging', charge_now: '3000', charge_full: '5000', current_now: '1000'};
    assert.equal(model.battery(charge).percent, 60);
    assert.equal(model.battery(charge).time, '3 h 0 min');
    assert.equal(model.battery({...charge, status: 'Charging'}).time, '2 h 0 min');
    assert.equal(model.battery({...charge, energy_now: '9000000'}).time, '3 h 0 min');
    assert.equal(model.battery({...charge, capacity: '101'}), null);
    assert.equal(model.battery({...charge, current_now: '0'}).time, '—');
});
test('labels retain literal markup and strip invisible controls with MAC fallback', () => {
    assert.equal(model.label('<b>Headset</b>'), '<b>Headset</b>');
    const hidden = String.fromCharCode(...Array.from({length: 5}, (_, i) => 0x202a + i),
        ...Array.from({length: 4}, (_, i) => 0x2066 + i),
        ...Array.from({length: 5}, (_, i) => 0x200b + i), 0x2028, 0x2029, 0, 0x7f, 0x9f);
    assert.equal(model.label(hidden + 'Name'), 'Name');
    assert.equal(model.devices('Device AA:BB:CC:DD:EE:FF ' + hidden)[0].name, 'AA:BB:CC:DD:EE:FF');
});

function bluetoothService() {
    const source = fs.readFileSync(path.join(__dirname, '../../shell/core/BluetoothService.qml'), 'utf8');
    const calls = [];
    const ctx = vm.createContext({Model: model, snapshot: null, stage: '', retryWait: fakeTimer(),
        retryDelay: 30000, messageKey: '', devicesPending: false, devicesUrgent: false, connecting: false,
        listsAdapter: '', listsPowered: false, stale: false, readFailed: false, noticeAtRead: '',
        Core: {I18n: {t: key => key}}, showOutput: '', knownOutput: '',
        pairedOutput: '', connectedOutput: '', watching: false, viewers: 0, failed: false,
        helper: 'helper', found: [], prompt: null, target: '', targetName: '', scanWanted: false,
        pairWanted: false, scanner: {running: false, command: []},
        pairer: {running: false, command: [], written: [], write(data) { this.written.push(data); }},
        runner: {missing: false, busy: false,
            run(args) { calls.push(Array.from(args)); return this.accept !== false; }}});
    ctx.service = ctx;
    Object.defineProperties(ctx, {
        busy: {get() {return this.runner.busy || this.stage !== '';}},
        available: {get() {return !this.runner.missing && !this.failed;}},
        known: {get() {return this.snapshot !== null;}},
        powered: {get() {return this.known && this.snapshot.powered;}},
        devices: {get() {return this.known ? this.snapshot.devices : [];}}
    });
    // One-line functions (`function f(): void { ...; }`) are taken first and removed, so the lazy
    // multi-line pattern cannot swallow the methods that follow them.
    const oneLine = /^    function (\w+)\((.*?)\): \w+ \{(.*)\}$/gm;
    const multiLine = /^    function (\w+)\((.*?)\): \w+ \{([\s\S]*?)^    \}/gm;
    const render = m => 'function ' + m[1] + '(' + m[2] + ') {' + m[3] + '}';
    const methods = [...source.matchAll(oneLine)].map(render)
        .concat([...source.replace(oneLine, '').matchAll(multiLine)].map(render)).join('\n');
    vm.runInContext(methods, ctx);
    const handler = source.match(/onFinished: \(code, data\) => \{([\s\S]*?)^        \}/m)[1];
    ctx.reply = (code, data = '') => {ctx.code = code; ctx.data = data;
        vm.runInContext('(function() {' + handler + '})()', ctx);};
    ctx.calls = calls;
    // The sampling Timer: `running` is the expression of the QML file and a tick calls refresh().
    const running = source.match(/Timer \{[\s\S]*?running: (.*?)\n\s+repeat/)[1];
    ctx.timerRunning = () => vm.runInContext('(' + running + ')', ctx);
    ctx.tick = () => { if (ctx.timerRunning()) ctx.refresh(); };
    const status = source.match(/readonly property string status: ([\s\S]*?)\n\s+property bool scanWanted/)[1];
    ctx.shownStatus = () => vm.runInContext('(' + status + ')', ctx);
    return ctx;
}
test('Bluetooth action failures preserve snapshot without poll backoff', () => {
    const s = bluetoothService();
    s.snapshot = model.bluetooth(f.show, f.devices, f.paired, f.connected);
    const previous = s.snapshot;
    s.setPower(); s.reply(1);
    assert.equal(s.snapshot, previous);
    assert.equal(s.retryWait.running, false);
    assert.equal(s.messageKey, 'common.operation_failed');
    s.toggleDevice(previous.devices[0].address); s.reply(1);
    assert.equal(s.snapshot, previous);
    assert.equal(s.retryWait.running, false);
});
test('Bluetooth polls only show and publishes only changed snapshots', () => {
    const s = bluetoothService();
    s.refresh(); s.reply(0, f.show);
    const previous = s.snapshot;
    s.refresh(); s.reply(0, f.show);
    assert.equal(s.snapshot, previous);
    assert.deepEqual(s.calls, [['show'], ['show']]);
    s.refreshDevices(); s.reply(0, f.show); s.reply(0, f.devices);
    s.reply(0, f.paired); s.reply(0, f.connected);
    assert.equal(s.devices.length, 2);
    assert.deepEqual(s.calls.slice(2), [['show'], ['devices'], ['devices', 'Paired'], ['devices', 'Connected']]);
    s.refresh(); s.reply(1);
    assert.equal(s.snapshot, null);
    assert.equal(s.retryWait.running, true);
});
test('Bluetooth retries after a failed read once the wait has passed and shows the widget again', () => {
    const s = bluetoothService();
    assert.equal(s.available, true);
    s.watching = true; s.tick(); s.reply(1);
    s.watching = false;
    assert.equal(s.available, false);
    assert.equal(s.timerRunning(), true);
    s.tick();
    assert.deepEqual(s.calls, [['show']]);
    s.retryWait.pass(30000);
    s.tick();
    assert.deepEqual(s.calls, [['show'], ['show']]);
    s.reply(0, f.show);
    assert.equal(s.available, true);
    assert.equal(s.retryDelay, 30000);
    assert.equal(s.timerRunning(), false);
    s.tick();
    assert.equal(s.calls.length, 2);
});
test('A good Bluetooth reading ends the wait of a failed one', () => {
    const s = bluetoothService();
    s.refresh(); s.reply(1);
    s.refresh();
    assert.deepEqual(s.calls, [['show']], 'the failed reading starts a wait');
    // The reading that follows a pairing does not wait.
    s.rereadAfterPairing();
    for (const output of [f.show, f.devices, f.paired, f.connected]) s.reply(0, output);
    const before = s.calls.length;
    s.refresh();
    assert.equal(s.calls.length, before + 1);
});
test('Bluetooth backs off after repeated failed retries and never retries without the tool', () => {
    const s = bluetoothService();
    s.watching = true; s.tick(); s.reply(1);
    s.watching = false;
    s.retryWait.stop(); s.tick(); s.reply(1);
    assert.equal(s.retryDelay, 120000);
    assert.equal(s.timerRunning(), true);
    s.runner.missing = true;
    assert.equal(s.timerRunning(), false);
});
test('Bluetooth runs nothing without a watcher or a previous failure', () => {
    const s = bluetoothService();
    assert.equal(s.timerRunning(), false);
    s.tick(); s.tick();
    assert.deepEqual(s.calls, []);
    s.watch();
    assert.equal(s.timerRunning(), true);
    s.unwatch();
    assert.equal(s.timerRunning(), false);
});
test('Bluetooth runner rejection clears stage for polls, actions and chained queries', () => {
    const s = bluetoothService();
    s.runner.accept = false; s.refresh();
    assert.equal(s.busy, false);
    s.snapshot = model.bluetooth(f.show, f.devices, f.paired, f.connected);
    s.retryWait.stop(); const previous = s.snapshot;
    s.setPower();
    assert.equal(s.snapshot, previous);
    assert.equal(s.busy, false);
    assert.equal(s.retryWait.running, false);
    s.runner.accept = true; s.refreshDevices(); s.runner.accept = false;
    s.reply(0, f.show);
    assert.equal(s.busy, false);
    assert.equal(s.retryWait.running, true);
});

test('battery plugged and critical state thresholds', () => {
    const lowDischarging = model.battery({...f.battery, capacity: '14', status: 'Discharging'});
    assert.equal(lowDischarging.plugged, false);
    assert.equal(lowDischarging.critical, true);
    const edgeDischarging = model.battery({...f.battery, capacity: '15', status: 'Discharging'});
    assert.equal(edgeDischarging.critical, false);
    for (const status of ['Charging', 'Not charging', 'Full']) {
        const entry = model.battery({...f.battery, capacity: '10', status});
        assert.equal(entry.plugged, true);
        assert.equal(entry.critical, false);
        assert.equal(model.batteryPlugged(entry), true);
        assert.equal(model.batteryCritical(10, status, false), false);
    }
    assert.equal(model.batteryCritical(0, 'Discharging', false), true);
    assert.equal(model.batteryCritical(14, 'Unknown', false), true);
    assert.equal(model.batteryCritical(14, 'Discharging', true), false);
    assert.equal(model.batteryCritical(15, 'Discharging', false), false);
});

test('power profiles parser, allowlist args, UI state and bus parsing', () => {
    const fullOutput = [
        '  performance:',
        '    CpuDriver:  amd_pstate',
        '    Degraded:   no',
        '',
        '* balanced:',
        '    CpuDriver:  amd_pstate',
        '',
        '  power-saver:',
        '    CpuDriver:  amd_pstate',
    ].join('\n');
    const full = model.parsePowerProfiles(fullOutput);
    assert.equal(full.active, 'balanced');
    assert.equal(full.hasPerformance, true);
    assert.deepEqual(Array.from(full.profiles), ['power-saver', 'balanced', 'performance']);

    const noPerfOutput = '* power-saver:\n    Driver: placeholder\n\n  balanced:\n    Driver: placeholder\n';
    const noPerf = model.parsePowerProfiles(noPerfOutput);
    assert.equal(noPerf.active, 'power-saver');
    assert.equal(noPerf.hasPerformance, false);
    assert.deepEqual(Array.from(noPerf.profiles), ['power-saver', 'balanced']);

    for (const bad of ['', 'Failed to communicate with daemon', '  balanced:\n  power-saver:\n'])
        assert.equal(model.parsePowerProfiles(bad), null);

    assert.deepEqual(Array.from(model.powerProfileArgs('balanced', full.profiles)), ['set', 'balanced']);
    assert.deepEqual(Array.from(model.powerProfileArgs('performance', full.profiles)), ['set', 'performance']);
    assert.equal(model.powerProfileArgs('performance', noPerf.profiles), null);
    for (const bad of ['turbo', 'balanced;id', '$(reboot)', '', null])
        assert.equal(model.powerProfileArgs(bad, full.profiles), null);

    const absent = model.powerProfileState(null);
    assert.equal(absent.available, false);
    assert.equal(absent.items.length, 0);

    const stateNoPerf = model.powerProfileState(noPerf);
    assert.equal(stateNoPerf.available, true);
    assert.equal(stateNoPerf.active, 'power-saver');
    assert.equal(stateNoPerf.hasPerformance, false);
    assert.equal(stateNoPerf.items.length, 3);
    assert.equal(stateNoPerf.items[0].active, true);
    assert.equal(stateNoPerf.items[2].id, 'performance');
    assert.equal(stateNoPerf.items[2].available, false);

    const listed = names => 'aa{sv} ' + names.length + ' '
        + names.map(name => '2 "Profile" s "' + name + '" "Driver" s "placeholder"').join(' ');
    const bus = model.parsePowerProfilesBus(
        's "balanced"\n' + listed(['power-saver', 'balanced', 'performance']) + '\n');
    assert.equal(bus.active, 'balanced');
    assert.equal(bus.hasPerformance, true);
    assert.deepEqual(Array.from(bus.profiles), ['power-saver', 'balanced', 'performance']);
    const busNoPerf = model.parsePowerProfilesBus('s "power-saver"\n' + listed(['power-saver', 'balanced']));
    assert.equal(busNoPerf.hasPerformance, false);
    for (const bad of ['', 's "balanced"\n', listed(['balanced']), 's "unknown"\naa{sv} 0',
        's "performance"\n' + listed(['balanced']), 'Failed to get property: not running\n'])
        assert.equal(model.parsePowerProfilesBus(bad), null);
    // tuned-ppd answers "unknown" when TuneD runs a profile outside its map: none is active.
    for (const name of ['unknown', 'turbo']) {
        const unmapped = model.parsePowerProfilesBus('s "' + name + '"\n' + listed(['power-saver', 'balanced']));
        assert.equal(unmapped.active, '');
        assert.deepEqual(Array.from(unmapped.profiles), ['power-saver', 'balanced']);
        assert.equal(model.powerProfileState(unmapped).available, true);
    }
    assert.deepEqual(Array.from(model.powerProfileBusArgs('set-property', ['ActiveProfile', 's', 'balanced'])),
        ['--system', 'set-property', 'org.freedesktop.UPower.PowerProfiles',
            '/org/freedesktop/UPower/PowerProfiles', 'org.freedesktop.UPower.PowerProfiles',
            'ActiveProfile', 's', 'balanced']);
});

test('Bluetooth helper events are rebuilt from closed lists', () => {
    const event = line => JSON.stringify(model.bluetoothEvent(line));
    assert.equal(event('{"event":"paired","extra":"x"}'), '{"event":"paired"}');
    for (const line of ['', 'nope', 'null', '1', '{"event":"reboot"}', '{"event":"devices","devices":"x"}',
        '{"event":"prompt","kind":"run","id":1,"code":""}', '{"event":"prompt","kind":"confirm","id":"1","code":""}',
        '{"event":"prompt","kind":"confirm","id":1}', '{"event":"prompt","kind":"confirm","id":1,"code":"<b>"}'])
        assert.equal(model.bluetoothEvent(line), null, line);
    assert.equal(event('{"event":"error","code":"<img>"}'), '{"event":"error","code":"failed"}');
    const rows = model.bluetoothEvent(JSON.stringify({event: 'devices', devices: [
        {address: 'AA:BB:CC:DD:EE:FF', name: '\u202e<b>Pad</b>'}, {address: 'AA:BB:CC:DD:EE:FF', name: 'again'},
        {address: '1;reboot', name: 'bad'}, {address: '11:22:33:44:55:66', name: 7}, null]})).devices;
    assert.equal(JSON.stringify(rows), JSON.stringify([{address: 'AA:BB:CC:DD:EE:FF', name: '<b>Pad</b>'},
        {address: '11:22:33:44:55:66', name: '11:22:33:44:55:66'}]));
});

const FOUND = '22:33:44:55:66:77';
function pairingService() {
    const s = bluetoothService();
    s.snapshot = model.bluetooth(f.show, f.devices, f.paired, f.connected);
    s.listsPowered = true;
    return s;
}
function search(s) {
    s.search();
    s.scanLine(JSON.stringify({event: 'devices', devices: [{address: FOUND, name: 'Pad'}]}));
}
const ask = (s, kind, id) => s.pairLine(JSON.stringify({event: 'prompt', kind, id, code: '123456'}));

test('Bluetooth searches and pairs only on request, with an address the search returned', () => {
    const s = pairingService();
    assert.equal(s.scanner.running, false);
    search(s);
    assert.deepEqual(Array.from(s.scanner.command),
        ['/usr/bin/python3', '-B', 'helper', 'scan', 'AA:BB:CC:DD:EE:FF']);
    for (const address of [FOUND + ';reboot', 'FF:FF:FF:FF:FF:FF', '']) s.pair(address);
    assert.equal(s.pairer.running, false);
    s.pair(FOUND);
    assert.equal(s.scanner.running, false);
    assert.equal(s.targetName, 'Pad');
    assert.deepEqual(Array.from(s.pairer.command),
        ['/usr/bin/python3', '-B', 'helper', 'pair', FOUND, 'AA:BB:CC:DD:EE:FF']);
});

test('Bluetooth confirms nothing without an answer to the question on screen', () => {
    const s = pairingService();
    search(s);
    s.pair(FOUND);
    ask(s, 'confirm', 1);
    assert.deepEqual(s.pairer.written, []);
    s.answer(2, true);
    s.answer(1, true);
    s.answer(1, true);
    assert.deepEqual(s.pairer.written, ['yes 1\n']);
    ask(s, 'pin', 2);
    s.answer(2, true);
    for (const code of ['', 'a b', '0000\nyes 2', 'x'.repeat(17)]) assert.equal(s.submitCode(2, code), false);
    assert.equal(s.submitCode(2, '0000'), true);
    ask(s, 'passkey', 3);
    assert.equal(s.submitCode(3, '12a'), false);
    ask(s, 'display', 4);
    s.answer(4, true);
    ask(s, 'authorize', 5);
    s.answer(5, false);
    assert.deepEqual(s.pairer.written, ['yes 1\n', 'code 2 0000\n', 'no 5\n']);
    s.pairLine('{"event":"paired"}');
    assert.equal(s.messageKey, 'bluetooth.paired_ok');
    assert.equal(s.found.length, 0);
    assert.deepEqual(s.calls, [['show']]);
});

test('Bluetooth search and pairing stop when nobody looks, and a dead helper is an error', () => {
    const s = pairingService();
    s.watch();
    search(s);
    s.unwatch();
    assert.equal(s.scanner.running, false);
    assert.equal(s.found.length, 0);
    search(s);
    s.pair(FOUND);
    s.release();
    assert.equal(s.pairer.running, false);
    ask(s, 'confirm', 1);
    assert.equal(s.prompt, null);
    assert.equal(s.messageKey, '');
    search(s);
    s.scanner.running = false;
    s.scanEnded();
    assert.equal(s.messageKey, 'bluetooth.error_failed');
    search(s);
    s.scanLine('{"event":"error","code":"powered_off"}');
    s.scanEnded();
    assert.equal(s.messageKey, 'bluetooth.error_powered_off');
});

const pairFound = s => { search(s); s.pair(FOUND); };
const paired = s => s.pairLine('{"event":"paired"}');
const ended = s => { s.pairer.running = false; s.pairEnded(); };

test('The devices are read again however the pairing helper ends', () => {
    for (const stop of [s => s.cancelPairing(), s => s.release(), () => {},
        s => s.pairLine('{"event":"error","code":"failed"}')]) {
        const s = pairingService();
        pairFound(s);
        stop(s);
        ended(s);
        assert.deepEqual(s.calls, [['show']]);
    }
});

test('A paired device keeps its helper connecting: nothing to cancel, and another search is possible', () => {
    const s = pairingService();
    pairFound(s);
    paired(s);
    assert.equal(s.shownStatus(), 'bluetooth.connecting');
    s.cancelPairing();
    s.release();
    assert.equal(s.pairer.running, true);
    s.search();
    assert.equal(s.scanner.running, true);
    s.scanLine(JSON.stringify({event: 'devices', devices: [{address: FOUND, name: 'Pad'}]}));
    s.pair(FOUND);
    assert.equal(s.scanner.running, true);
    ended(s);
    assert.equal(s.connecting, false);
    assert.equal(s.shownStatus(), '');
});

test('A failed read before the pairing answer does not delay the reading that follows it', () => {
    const s = pairingService();
    pairFound(s);
    s.refresh();
    s.reply(1);
    paired(s);
    assert.deepEqual(s.calls, [['show'], ['show']]);
});

test('A device list that fails after pairing stays pending and hides nothing', () => {
    for (const answered of [1, 2, 3]) {
        const s = pairingService();
        pairFound(s);
        paired(s);
        for (const output of [f.show, f.devices, f.paired].slice(0, answered)) s.reply(0, output);
        s.reply(1);
        assert.equal(s.available, true, String(answered));
        assert.notEqual(s.snapshot, null);
        assert.equal(s.devicesPending, true);
        s.retryWait.stop();
        s.refresh();
        s.reply(0, f.show);
        assert.deepEqual(s.calls.at(-1), ['devices']);
    }
});

test('Acting on another device leaves the pairing status on screen', () => {
    const s = pairingService();
    pairFound(s);
    s.toggleDevice(s.devices[1].address);
    s.reply(0);
    assert.equal(s.pairWanted, true);
    assert.equal(s.shownStatus(), 'bluetooth.pairing');
    assert.equal(s.messageKey, '');
});

test('A device that turns out paired leaves the found ones', () => {
    const s = pairingService();
    search(s);
    Object.assign(s, {showOutput: f.show, knownOutput: f.devices + '\nDevice ' + FOUND + ' Pad',
        pairedOutput: f.paired + '\nDevice ' + FOUND + ' Pad', connectedOutput: f.connected});
    s.publish();
    assert.equal(s.found.length, 0);
});

test('A failed bluetoothctl read does not silently cancel a search or a pairing', () => {
    for (const [start, helper] of [[search, 'scanner'], [pairFound, 'pairer']]) {
        const s = pairingService();
        const previous = s.snapshot;
        start(s);
        s.refresh();
        s.reply(1);
        assert.equal(s[helper].running, true, helper);
        assert.equal(s.snapshot, previous);
        assert.equal(s.available, true);
        assert.equal(s.busy, false);
        assert.equal(s.retryWait.running, true);
    }
    const idle = pairingService();
    search(idle);
    idle.stopSearch();
    idle.refresh();
    idle.reply(1);
    assert.equal(idle.available, false);
    assert.equal(idle.snapshot, null);
    assert.equal(idle.found.length, 0);
});

test('Turning the adapter off stops a search or a pairing and says why', () => {
    for (const [start, helper] of [[search, 'scanner'], [pairFound, 'pairer']]) {
        const s = pairingService();
        start(s);
        Object.assign(s, {showOutput: f.show.replace('Powered: yes', 'Powered: no'), knownOutput: f.devices,
            pairedOutput: f.paired, connectedOutput: f.connected});
        s.publish();
        assert.equal(s.powered, false);
        assert.equal(s[helper].running, false, helper);
        assert.equal(s.found.length, 0);
        assert.equal(s.messageKey, 'bluetooth.error_powered_off');
        s.publish();
        assert.equal(s.messageKey, 'bluetooth.error_powered_off');
    }
});

const OTHER_SHOW = 'Controller 66:55:44:33:22:11 Dongle\n\tPowered: yes\n';
const lists = (s, show) => { for (const output of [show, f.devices, f.paired, f.connected]) s.reply(0, output); };
function readService() {
    const s = pairingService();
    s.refreshDevices();
    lists(s, f.show);
    return s;
}

test('Another controller reads the lists again and stops what was started on the old one', () => {
    for (const [begin, helper] of [[search, 'scanner'], [pairFound, 'pairer']]) {
        const s = readService();
        begin(s);
        s.refresh();
        s.reply(0, OTHER_SHOW);
        assert.equal(s[helper].running, false, helper);
        assert.equal(s.scanWanted || s.pairWanted, false);
        assert.equal(s.found.length, 0);
        assert.equal(s.messageKey, 'bluetooth.error_adapter_changed');
        assert.deepEqual(s.calls.at(-1), ['devices']);
        // Nothing new starts on the old controller while its lists are still published.
        assert.equal(s.snapshot.adapter, 'AA:BB:CC:DD:EE:FF');
        s.search();
        assert.equal(s.scanner.running, false);
        s.reply(0, f.devices); s.reply(0, f.paired); s.reply(0, f.connected);
        assert.equal(s.snapshot.adapter, '66:55:44:33:22:11');
        assert.equal(s.messageKey, 'bluetooth.error_adapter_changed');
        s.search();
        assert.equal(s.scanner.command.at(-1), '66:55:44:33:22:11');
    }
});

test('Another controller that is off keeps saying why the search stopped', () => {
    const s = readService();
    search(s);
    s.refresh();
    lists(s, OTHER_SHOW.replace('yes', 'no'));
    assert.equal(s.snapshot.powered, false);
    assert.equal(s.messageKey, 'bluetooth.error_adapter_changed');
});

test('Another controller after a hidden adapter does not publish the old lists', () => {
    const s = readService();
    s.refresh(); s.reply(1);
    assert.equal(s.snapshot, null);
    s.retryWait.stop();
    s.refresh();
    s.reply(0, OTHER_SHOW);
    assert.equal(s.snapshot, null);
    assert.deepEqual(s.calls.at(-1), ['devices']);
});

test('The error reported before the poll becomes why everything went away', () => {
    for (const [begin, end] of [[search, s => s.scanLine('{"event":"error","code":"failed"}')],
        [pairFound, s => { s.pairLine('{"event":"error","code":"failed"}'); ended(s); }]]) {
        const s = readService();
        begin(s);
        end(s);
        assert.equal(s.messageKey, 'bluetooth.error_failed');
        if (!s.busy) s.refresh();
        lists(s, OTHER_SHOW);
        assert.equal(s.found.length, 0);
        assert.equal(s.messageKey, 'bluetooth.error_adapter_changed');
    }
});

test('Turning the adapter off keeps an error reported before the poll explained', () => {
    const s = readService();
    pairFound(s);
    s.pairLine('{"event":"error","code":"failed"}');
    ended(s);
    lists(s, f.show.replace('Powered: yes', 'Powered: no'));
    assert.equal(s.found.length, 0);
    assert.equal(s.messageKey, 'bluetooth.error_powered_off');
});

test('A failed read does not lose why a search or a pairing ended', () => {
    for (const [begin, stopped] of [[search, () => {}], [pairFound, ended]]) {
        // The reading that fails: `devices`, `devices Paired` or `devices Connected`.
        for (const answered of [0, 1, 2]) {
            const s = readService();
            begin(s);
            s.refresh();
            s.reply(0, OTHER_SHOW);
            stopped(s);
            for (const output of [f.devices, f.paired, f.connected].slice(0, answered)) s.reply(0, output);
            s.reply(1);
            // The retries: the one a pairing makes at once, or else the one after the wait.
            if (!s.busy) { s.retryWait.stop(); s.refresh(); }
            lists(s, OTHER_SHOW);
            assert.equal(s.snapshot.adapter, '66:55:44:33:22:11', String(answered));
            assert.equal(s.messageKey, 'bluetooth.error_adapter_changed', String(answered));
        }
    }
});

test('A helper error survives a failed read of an unchanged controller', () => {
    const s = readService();
    search(s);
    s.scanLine('{"event":"error","code":"failed"}');
    s.refresh();
    s.reply(1);
    assert.equal(s.snapshot, null);
    assert.equal(s.messageKey, 'bluetooth.error_failed');
    s.retryWait.stop();
    s.refresh();
    s.reply(0, f.show);
    assert.notEqual(s.snapshot, null);
    assert.equal(s.messageKey, 'bluetooth.error_failed');
    s.release();
    assert.equal(s.messageKey, '');

    const off = f.show.replace('Powered: yes', 'Powered: no');
    const read = (service, show) => { service.retryWait.stop(); service.refresh(); service.reply(0, show); };
    const endSearch = (service, code) => {
        search(service);
        service.scanLine('{"event":"error","code":"' + code + '"}');
        service.scanner.running = false;
        service.scanEnded();
    };
    const hide = service => { service.refresh(); service.reply(1); assert.equal(service.snapshot, null); };
    // The state of the adapter is no longer news once it is read on again, after being hidden or off.
    for (const code of ['no_adapter', 'unavailable', 'powered_off']) {
        const hidden = readService();
        endSearch(hidden, code);
        hide(hidden);
        assert.equal(hidden.messageKey, 'bluetooth.error_' + code);
        read(hidden, f.show);
        assert.equal(hidden.messageKey, '', code);
    }
    // Turned off and on again from outside the panel.
    const toggled = readService();
    search(toggled);
    read(toggled, off);
    assert.equal(toggled.messageKey, 'bluetooth.error_powered_off');
    read(toggled, off);
    assert.equal(toggled.messageKey, 'bluetooth.error_powered_off');
    read(toggled, f.show);
    assert.equal(toggled.messageKey, '');
    // What explains an attempt stays.
    const changed = readService();
    search(changed);
    changed.refresh();
    lists(changed, OTHER_SHOW.replace('yes', 'no'));
    read(changed, OTHER_SHOW);
    assert.equal(changed.powered, true);
    assert.equal(changed.messageKey, 'bluetooth.error_adapter_changed');
    // Turned off while the reading was failing: it was on when last published.
    const gone = readService();
    endSearch(gone, 'failed');
    hide(gone);
    read(gone, off);
    assert.equal(gone.powered, false);
    assert.equal(gone.messageKey, 'bluetooth.error_powered_off');
    read(gone, f.show);
    assert.equal(gone.messageKey, '');
});

test('A state notice ends with the next reading after one that failed during a search or a pairing', () => {
    for (const [start, line, finish] of [[search, 'scanLine', 'scanEnded'], [pairFound, 'pairLine', 'pairEnded']]) {
        for (const code of ['no_adapter', 'unavailable', 'powered_off']) {
            const s = readService();
            const end = () => {
                s[line]('{"event":"error","code":"' + code + '"}');
                (finish === 'scanEnded' ? s.scanner : s.pairer).running = false;
            };
            start(s);
            s.refresh();
            s.reply(1);
            // The failed read hid nothing, and then the helper reports its own error.
            assert.equal(s.powered, true);
            end();
            s[finish]();
            // The reading a pairing asks for at once, or else the one after the wait.
            if (!s.busy) {
                assert.equal(s.messageKey, 'bluetooth.error_' + code);
                s.retryWait.stop();
                s.refresh();
            }
            lists(s, f.show);
            assert.equal(s.messageKey, '', finish + ' ' + code);
            // One failed read is spent on one good one: a later notice waits for its own.
            start(s);
            end();
            s.retryWait.stop();
            s.refresh();
            lists(s, f.show);
            assert.equal(s.messageKey, 'bluetooth.error_' + code, finish + ' ' + code);
        }
    }
});

test('A state notice that arrives while a reading runs outlives that reading', () => {
    for (const [start, line, helper, finish] of [[search, 'scanLine', 'scanner', 'scanEnded'],
        [pairFound, 'pairLine', 'pairer', 'pairEnded']]) {
        for (const code of ['no_adapter', 'unavailable', 'powered_off']) {
            // Nothing on screen when the reading starts, or the same notice, which a new attempt replaces.
            for (const shown of [false, true]) {
                const s = readService();
                const end = () => {
                    s[line]('{"event":"error","code":"' + code + '"}');
                    s[helper].running = false;
                    s[finish]();
                };
                // A pairing that ends asks for a reading at once; else it is the one after the wait.
                const read = () => { if (!s.busy) { s.retryWait.stop(); s.refresh(); } };
                start(s);
                s.refresh();
                s.reply(1);
                if (shown) {
                    end();
                    read();
                    start(s);
                } else read();
                assert.equal(s.stage, 'show');
                end();
                lists(s, f.show);
                assert.equal(s.messageKey, 'bluetooth.error_' + code, [finish, code, shown].join(' '));
            }
        }
    }
});

test('Nothing acts on the lists of a controller that is gone', () => {
    const s = readService();
    s.refresh();
    s.reply(0, OTHER_SHOW);
    // Still connecting after a pairing: the failed read hides nothing.
    s.connecting = true;
    s.reply(1);
    assert.equal(s.stale, true);
    assert.equal(s.busy, false);
    assert.notEqual(s.snapshot, null);
    s.calls.length = 0;
    s.forget(s.devices[0].address);
    s.toggleDevice(s.devices[1].address);
    s.setPower();
    s.search();
    assert.deepEqual(s.calls, []);
    assert.equal(s.scanner.running, false);
    s.retryWait.stop();
    s.refresh();
    lists(s, OTHER_SHOW);
    assert.equal(s.stale, false);
    s.calls.length = 0;
    s.setPower();
    assert.deepEqual(s.calls, [['power', 'off']]);
});

test('Every Bluetooth control is unavailable while the lists belong to another controller', () => {
    const read = file => fs.readFileSync(path.join(__dirname, '../../shell', file), 'utf8');
    const view = read('core/BluetoothView.qml');
    assert.match(view, /property bool idle: !!monitor && !monitor\.busy && !monitor\.stale\n/);
    assert.match(view, /interactive: view\.powered && !view\.monitor\?\.stale && !view\.pairing && !view\.settling\n/);
    assert.match(read('modules/bluetooth/Panel.qml'),
        /switchInteractive: !!panel\.monitor\?\.available && !panel\.monitor\.busy && !panel\.monitor\.stale\n/);
    const quick = read('modules/quicksettings/Panel.qml');
    assert.match(quick, /switchInteractive: visible && !panel\.bluetooth\.busy && !panel\.bluetooth\.stale\n/);
    assert.match(quick, /interactive: !panel\.bluetooth\?\.busy && !panel\.bluetooth\?\.stale\n/);
    assert.match(quick, /property bool joinable: !panel\.bluetooth\?\.busy && !panel\.bluetooth\?\.stale\n/);
});

test('A second connect to the device being connected is rejected', () => {
    const s = pairingService();
    pairFound(s);
    paired(s);
    s.snapshot = model.bluetooth(f.show, f.devices, f.paired + '\nDevice ' + FOUND + ' Pad', f.connected);
    s.stage = '';
    s.calls.length = 0;
    s.toggleDevice(FOUND);
    assert.deepEqual(s.calls, []);
    s.toggleDevice('AA:BB:CC:11:22:33');
    assert.deepEqual(s.calls, [['connect', 'AA:BB:CC:11:22:33']]);
    s.stage = '';
    ended(s);
    s.stage = '';
    s.calls.length = 0;
    s.toggleDevice(FOUND);
    assert.deepEqual(s.calls, [['connect', FOUND]]);
});

test('Bluetooth forgets only a paired address and reads the list again', () => {
    const s = pairingService();
    s.forget('FF:FF:FF:FF:FF:FF');
    s.forget(s.devices[0].address + ';reboot');
    assert.deepEqual(s.calls, []);
    const address = s.devices[0].address;
    s.forget(address);
    assert.deepEqual(s.calls, [['remove', address]]);
    s.reply(0);
    assert.deepEqual(s.calls.slice(1), [['show']]);
});
