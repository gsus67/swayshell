const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const context = vm.createContext({});
vm.runInContext(fs.readFileSync(path.join(__dirname, '../../shell/core/Resolved.js'), 'utf8'), context);
const candidate = () => ({version: 1, revision: 'test', theme: {},
    bar: {position: 'top', height: 26, margin: 4},
    layout: {left: [], center: [['clock'], ['workspaces']], right: []},
    modules: Object.fromEntries(['clock', 'workspaces'].map(id => [id, {
        id, name: id, settings: {}, widget: 'file:///' + id + '/Widget.qml',
        section: 'center', order: 0
    }]))});
const clean = value => JSON.parse(JSON.stringify(context.sanitize(value)));
let value = candidate();
assert.deepEqual(clean(value).layout.center, [['clock'], ['workspaces']]); // equal orders allowed
const sections = ['left', 'center-left', 'center', 'center-right', 'right'];
assert.deepEqual(Object.keys(clean(value).layout), sections);
for (const position of ['top', 'right', 'bottom', 'left']) {
    value = candidate();
    value.bar.position = position;
    const runtime = context.sanitize(value);
    assert.ok(runtime, position);
    assert.equal(context.layoutState(runtime).bar.position, position);
}
value = candidate();
value.bar.position = 'diagonal';
assert.equal(clean(value), null);
for (const section of sections) {
    value = candidate();
    value.layout = {left: [], center: [], right: []};
    value.layout[section] = [['clock', 'workspaces']];
    Object.values(value.modules).forEach(entry => { entry.section = section; });
    assert.deepEqual(clean(value).layout[section], [['clock', 'workspaces']]);
}
for (const [key, invalid] of [['section', [null, true, 1, [], {}, 'LEFT']],
                            ['order', [null, true, -1, 1.5, '1', 2147483648]]]) {
    for (const bad of invalid) {
        value = candidate(); value.modules.clock[key] = bad;
        const previous = JSON.stringify(value);
        assert.equal(clean(value), null);
        assert.equal(JSON.stringify(value), previous);
    }
}
// The schema maximum is accepted; one more is rejected (checked above).
value = candidate(); value.modules.clock.order = context.maxOrder();
assert.equal(context.maxOrder(), 2147483647);
assert.equal(clean(value).modules.clock.order, 2147483647);
value = candidate(); value.modules.clock.section = 'right';
assert.equal(clean(value), null);
value = candidate(); delete value.modules.workspaces.section; delete value.modules.workspaces.order;
value.layout.center.push(['unknown']);
assert.deepEqual(clean(value).layout.center, [['clock'], ['workspaces']]);

const editor = vm.createContext({});
vm.runInContext(fs.readFileSync(path.join(__dirname, '../../shell/modules/startmenu/BarLayout.js'), 'utf8'), editor);
const editorLayout = {left: [['memory']], center: [['clock'], ['audio', 'network']], right: [['battery', 'cpu']]};
const snapshot = JSON.stringify(editorLayout);
const editResult = result => JSON.parse(JSON.stringify(result));
assert.equal(editor.canShift(editorLayout, 'audio', -1, true), true);
assert.equal(editor.canShift(editorLayout, 'audio', -1), false);
assert.deepEqual(editResult(editor.shift(editorLayout, 'audio', -1, true)).center,
    [['audio', 'network'], ['clock']]);
assert.deepEqual(editResult(editor.relocate(editorLayout, 'network', 'center', 0, false, true)).center,
    editorLayout.center);
assert.deepEqual(editResult(editor.relocate(editorLayout, 'network', 'right', 0, false, true)),
    {left: [['memory']], center: [['clock']], right: [['battery', 'cpu'], ['audio', 'network']]});
assert.equal(JSON.stringify(editorLayout), snapshot);
