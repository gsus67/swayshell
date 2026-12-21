const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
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
test('Bluetooth data stays data and operations only accept paired MACs', () => {
    const state = model.bluetooth(f.show, f.devices, f.paired, f.connected);
    assert.equal(state.powered, true);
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
    const ctx = vm.createContext({Model: model, snapshot: null, stage: '', nextAttempt: 0,
        retryDelay: 30000, messageKey: '', devicesPending: false, showOutput: '', knownOutput: '',
        pairedOutput: '', connectedOutput: '', watching: false, viewers: 0, failed: false,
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
    return ctx;
}
test('Bluetooth action failures preserve snapshot without poll backoff', () => {
    const s = bluetoothService();
    s.snapshot = model.bluetooth(f.show, f.devices, f.paired, f.connected);
    const previous = s.snapshot;
    s.setPower(); s.reply(1);
    assert.equal(s.snapshot, previous);
    assert.equal(s.nextAttempt, 0);
    assert.equal(s.messageKey, 'common.operation_failed');
    s.toggleDevice(previous.devices[0].address); s.reply(1);
    assert.equal(s.snapshot, previous);
    assert.equal(s.nextAttempt, 0);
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
    assert.ok(s.nextAttempt > Date.now());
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
    s.nextAttempt = Date.now() - 1;
    s.tick();
    assert.deepEqual(s.calls, [['show'], ['show']]);
    s.reply(0, f.show);
    assert.equal(s.available, true);
    assert.equal(s.retryDelay, 30000);
    assert.equal(s.timerRunning(), false);
    s.tick();
    assert.equal(s.calls.length, 2);
});
test('Bluetooth backs off after repeated failed retries and never retries without the tool', () => {
    const s = bluetoothService();
    s.watching = true; s.tick(); s.reply(1);
    s.watching = false;
    s.nextAttempt = 0; s.tick(); s.reply(1);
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
    s.nextAttempt = 0; const previous = s.snapshot;
    s.setPower();
    assert.equal(s.snapshot, previous);
    assert.equal(s.busy, false);
    assert.equal(s.nextAttempt, 0);
    s.runner.accept = true; s.refreshDevices(); s.runner.accept = false;
    s.reply(0, f.show);
    assert.equal(s.busy, false);
    assert.ok(s.nextAttempt > Date.now());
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
