const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const context = vm.createContext({});
vm.runInContext(fs.readFileSync(path.join(__dirname, '../../shell/core/SettingsModel.js'), 'utf8'), context);
const plain = value => JSON.parse(JSON.stringify(value));

assert.deepEqual(plain(context.changesFor({})), []);
assert.deepEqual(plain(context.changesFor({audio: true, clock: false})),
    ['--enable', 'audio', '--disable', 'clock']);

const zones = ['Europe/Madrid', 'America/New_York', 'America/Argentina/Buenos_Aires', 'UTC'];
assert.deepEqual(plain(context.matchingZones(zones, 'new york')), ['America/New_York']);
assert.deepEqual(plain(context.matchingZones(zones, 'AMERICA buenos')), ['America/Argentina/Buenos_Aires']);
assert.deepEqual(plain(context.matchingZones(zones, '')), zones);
assert.deepEqual(plain(context.matchingZones(zones, 'nowhere')), []);

// What the Sway reload button shows for each answer of the helper.
const reload = (code, output) => plain(context.reloadResult(code, output));
assert.deepEqual(reload(0, ''), {message: 'settings.reload_done', errors: []});
assert.deepEqual(reload(1, "sway.config_invalid\nError on line 3 'a'\nError on line 4 'b'\n"),
    {message: 'settings.reload_invalid', errors: ["Error on line 3 'a'", "Error on line 4 'b'"]});
assert.deepEqual(reload(1, 'sway.reload_failed\n'), {message: 'settings.reload_failed', errors: []});
assert.deepEqual(reload(1, 'sway.busy\n'), {message: 'settings.reload_busy', errors: []});
assert.deepEqual(reload(1, 'sway.validate_timeout\n'), {message: 'sway.validate_timeout', errors: []});
assert.deepEqual(reload(0, 'sway.validate_start_failed\n'), {message: 'sway.validate_start_failed', errors: []});
// Killed at its deadline, not started, or ended by a traceback: nothing on stdout.
assert.deepEqual(reload(-1, ''), {message: 'settings.reload_unconfirmed', errors: []});
assert.deepEqual(reload(1, ''), {message: 'settings.reload_unconfirmed', errors: []});

vm.runInContext(fs.readFileSync(path.join(__dirname, '../../shell/modules/startmenu/BarLayout.js'), 'utf8'), context);
const layout = {left: [['startmenu'], ['workspaces']], center: [['clock']], right: [['audio', 'network'], ['battery']]};
const grouped = plain(context.relocate(layout, 'workspaces', 'center', 0, true));
assert.deepEqual(grouped, {...layout, left: [['startmenu']], center: [['clock', 'workspaces']]});
assert.deepEqual(plain(context.shift(grouped, 'workspaces', -1)).center, [['workspaces', 'clock']]);
assert.deepEqual(plain(context.relocate(grouped, 'workspaces', 'center', 0, false)).center,
    [['clock'], ['workspaces']]);
assert.deepEqual(plain(context.relocate(layout, 'battery', 'left')).right, [['audio', 'network']]);
assert.deepEqual(plain(context.shift(layout, 'workspaces', -1)).left, [['workspaces'], ['startmenu']]);
assert.deepEqual(layout.left, [['startmenu'], ['workspaces']]);
