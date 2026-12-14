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
