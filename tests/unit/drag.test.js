const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const context = vm.createContext({});
vm.runInContext(fs.readFileSync(path.join(__dirname, '../../shell/core/DragModel.js'), 'utf8'), context);
const model = context;
const clean = value => JSON.parse(JSON.stringify(value));

const modules = Object.fromEntries(['clock', 'audio', 'cpu', 'tray'].map(id => [id, {id}]));
const layout = {left: [['clock']], center: [['audio', 'cpu']], right: []};

// Click versus drag: 6 px of travel, measured as a distance, not per axis.
assert.equal(model.threshold(), 6);
assert.equal(model.exceeds(10, 10, 15, 10), false);
assert.equal(model.exceeds(10, 10, 16, 10), true);
assert.equal(model.exceeds(10, 10, 14, 14), false);
assert.equal(model.exceeds(10, 10, 15, 15), true);
assert.equal(model.exceeds(0, 0, NaN, 0), false);
assert.equal(model.exceeds(0, 0, 3, 0, 2), true);

// Identifiers and sections.
for (const bad of ['', '--before', '-x', 'A', 'a b', 'a;b', 'a/b', 'a'.repeat(65), null, undefined, 1, {}, ['clock']])
    assert.equal(model.validId(bad), false, String(bad));
assert.equal(model.validId('night-light2'), true);
assert.equal(model.knownModule(modules, 'clock'), true);
assert.equal(model.knownModule(modules, 'tray2'), false);
assert.equal(model.knownModule(modules, 'constructor'), false);
assert.equal(model.knownModule(modules, '__proto__'), false);
assert.deepEqual(clean(model.sections()), ['left', 'center-left', 'center', 'center-right', 'right']);

// Asymmetric gaps divide at the midpoints between actual section spans.
const spans = {
    left: {start: 0, end: 320}, 'center-left': {start: 370, end: 370},
    center: {start: 420, end: 580}, 'center-right': {start: 715, end: 715},
    right: {start: 850, end: 1000},
};
for (const [x, section] of [[310, 'left'], [344, 'left'], [346, 'center-left'],
    [394, 'center-left'], [396, 'center'], [647, 'center'], [648, 'center-right'],
    [782, 'center-right'], [783, 'right'], [1000, 'right']])
    assert.equal(model.sectionAt(x, spans), section, String(x));
assert.equal(model.sectionAt(5, {}), 'center');

// Drop point between modules and on the original slot.
const slots = [{id: 'audio', x: 400, width: 40}, {id: 'cpu', x: 450, width: 40}, {id: 'tray', x: 500, width: 40}];
assert.deepEqual(clean(model.dropPoint('center', slots, 410, 'tray', spans.center)),
    {section: 'center', anchor: 'audio', side: 'before', edge: 400});
assert.deepEqual(clean(model.dropPoint('center', slots, 430, 'tray', spans.center)),
    {section: 'center', anchor: 'cpu', side: 'before', edge: 450});
assert.deepEqual(clean(model.dropPoint('center', slots, 520, 'tray', spans.center)),
    {section: 'center', anchor: 'tray', side: '', edge: 500});
assert.deepEqual(clean(model.dropPoint('center', slots, 900, 'tray', spans.center)),
    {section: 'center', anchor: 'cpu', side: 'after', edge: 490});
assert.deepEqual(clean(model.dropPoint('center', slots, 900, 'clock', spans.center)),
    {section: 'center', anchor: 'tray', side: 'after', edge: 540});
assert.deepEqual(clean(model.dropPoint('left', [{id: 'clock', x: 0, width: 30}], 5, 'clock', spans.left)),
    {section: 'left', anchor: 'clock', side: '', edge: 0});
for (const [section, edge] of [['center-left', 370], ['center-right', 715]])
    assert.deepEqual(clean(model.dropPoint(section, [], edge, 'clock', spans[section])),
        {section, anchor: null, side: '', edge});

// Move arguments: fixed vocabulary, validated ids, no-ops rejected.
const args = (id, target, lay = layout) => model.moveArguments(modules, lay, id, target);
assert.deepEqual(clean(args('clock', {section: 'center', anchor: 'cpu', side: 'before'})),
    ['move', 'clock', 'center', '--before', 'cpu']);
assert.deepEqual(clean(args('clock', {section: 'center', anchor: 'cpu', side: 'after'})),
    ['move', 'clock', 'center', '--after', 'cpu']);
assert.deepEqual(clean(args('clock', {section: 'right', anchor: null, side: ''})),
    ['move', 'clock', 'right']);
assert.deepEqual(clean(args('audio', {section: 'center', anchor: 'cpu', side: 'after'})),
    ['move', 'audio', 'center', '--after', 'cpu']);
// Dropping where the module already is changes nothing.
assert.equal(args('audio', {section: 'center', anchor: 'cpu', side: 'before'}), null);
assert.equal(args('audio', {section: 'center', anchor: 'audio', side: 'before'}), null);
assert.equal(args('cpu', {section: 'center', anchor: 'audio', side: 'after'}), null);
assert.equal(args('clock', {section: 'left', anchor: null, side: ''}), null);
// Rejected input.
assert.equal(args('nope', {section: 'right', anchor: null}), null);
assert.equal(args('--help', {section: 'right', anchor: null}), null);
assert.equal(args('clock', {section: 'top', anchor: null}), null);
assert.equal(args('clock', null), null);
assert.equal(args('clock', {section: 'center', anchor: 'tray', side: 'before'}), null); // not in the layout
assert.equal(args('clock', {section: 'center', anchor: '--after', side: 'before'}), null);
assert.equal(args('clock', {section: 'center', anchor: 'cpu', side: 'sideways'}), null);
// Configured modules that do not fit remain in the layout but provide no drop anchors.
const hidden = {...layout, 'center-left': [['tray']]};
assert.deepEqual(clean(args('clock', model.dropPoint('center-left', [], 370, 'clock', spans['center-left']), hidden)),
    ['move', 'clock', 'center-left', '--before', 'tray']);
assert.deepEqual(clean(args('clock', model.dropPoint('center', [], 500, 'clock', spans.center))),
    ['move', 'clock', 'center', '--before', 'audio']);
const sourceWithHidden = {...layout, left: [['tray'], ['clock']]};
assert.equal(args('clock', model.dropPoint('left', [{id: 'clock', x: 0, width: 30}], 5, 'clock', spans.left),
    sourceWithHidden), null);
assert.equal(args('clock', {section: 'center', anchor: 'cpu', side: 'before'}, {}), null);
// Several islands count as one visual order.
const islands = {left: [], center: [['audio'], ['cpu', 'tray']], right: []};
assert.deepEqual(clean(model.flat(islands, 'center')), ['audio', 'cpu', 'tray']);
assert.equal(args('audio', {section: 'center', anchor: 'cpu', side: 'before'}, islands), null);
assert.deepEqual(clean(args('tray', {section: 'center', anchor: 'audio', side: 'before'}, islands)),
    ['move', 'tray', 'center', '--before', 'audio']);

// A hidden first module cannot consume the space ahead of a fallback drop.
// Removing clock from the left also frees space for the destination.
const metrics = {width: 200, spacing: 8, padding: 4, islandSpacing: 4, controlSpacing: 2, flat: false};
const widths = {clock: 40, audio: 120, cpu: 20, tray: 140};
const beforeHidden = args('clock', {section: 'center-left', anchor: null}, hidden);
const wider = {...metrics, width: 300};
assert.equal(model.fitsMove(hidden, widths, beforeHidden, wider), true);
assert.equal(model.fitsMove(hidden, widths, beforeHidden, metrics), false);
assert.equal(model.fitsMove(hidden, widths, beforeHidden, {...wider, flat: true, islandSpacing: 0}), true);
assert.equal(model.fitsMove(hidden, widths, ['move', 'clock', 'center', '--after', 'audio'], metrics), true);
assert.equal(model.fitsMove(hidden, widths, ['move', 'clock', 'center', '--after', 'audio'],
    {...metrics, width: 185}), false);
