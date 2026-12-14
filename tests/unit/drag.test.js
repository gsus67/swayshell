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

// A vertical bar uses y for placement and keeps the drop inside its narrow width.
const verticalSize = {width: 26, height: 1000};
const verticalSpans = {left: {start: 0, end: 32}, center: {start: 450, end: 550},
    right: {start: 980, end: 1000}};
const verticalSlots = [{id: 'audio', x: 460, width: 24, islandStart: 450, islandEnd: 550},
    {id: 'cpu', x: 490, width: 24, islandStart: 450, islandEnd: 550}];
const verticalDrop = model.dropCoordinate({x: 13, y: 487}, verticalSize, true, true);
const verticalSection = model.sectionAt(verticalDrop, verticalSpans);
assert.equal(verticalSection, 'center');
assert.deepEqual(clean(model.dropPoint(verticalSection, verticalSlots, verticalDrop, 'clock',
    verticalSpans.center, true)), {section: 'center', anchor: 'cpu', side: 'before', edge: 490, newIsland: false});
assert.deepEqual(clean(model.groupDropPoint(verticalSection, verticalSlots, verticalDrop, ['clock'],
    verticalSpans.center)), {section: 'center', anchor: 'audio', side: 'before', edge: 450});
for (const point of [{x: -1, y: 487}, {x: 27, y: 487}, {x: 13, y: -1}, {x: 13, y: 1001}]) {
    assert.equal(model.dropCoordinate(point, verticalSize, true, true), null);
    assert.equal(model.dropCoordinate(point, verticalSize, true, false), null);
}
assert.equal(model.dropCoordinate({x: 487, y: 13}, {width: 1000, height: 26}, false, true), 487);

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

const pillSlots = [
    {id: 'audio', x: 424, width: 36, islandStart: 420, islandEnd: 464},
    {id: 'cpu', x: 474, width: 36, islandStart: 470, islandEnd: 560},
    {id: 'tray', x: 520, width: 36, islandStart: 470, islandEnd: 560},
];
const pillDrop = (x, id = 'clock') => model.dropPoint('center', pillSlots, x, id, spans.center, true);
for (const x of [464, 467, 470]) {
    assert.deepEqual(clean(args('clock', pillDrop(x), islands)),
        ['move', 'clock', 'center', '--before', 'cpu', '--new-island']);
}
assert.deepEqual(clean(args('clock', pillDrop(472), islands)),
    ['move', 'clock', 'center', '--before', 'cpu']);
assert.deepEqual(clean(args('clock', pillDrop(515), islands)),
    ['move', 'clock', 'center', '--before', 'tray']);
assert.deepEqual(clean(args('clock', pillDrop(560), islands)),
    ['move', 'clock', 'center', '--after', 'tray', '--new-island']);
assert.equal(args('audio', pillDrop(467, 'audio'), islands), null);
assert.deepEqual(clean(args('audio', pillDrop(472, 'audio'), islands)),
    ['move', 'audio', 'center', '--before', 'cpu']);
assert.deepEqual(clean(args('cpu', pillDrop(467, 'cpu'), islands)),
    ['move', 'cpu', 'center', '--before', 'tray', '--new-island']);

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
const pillWidths = {audio: 40, clock: 40, cpu: 40, tray: 40};
assert.equal(model.fitsMove(islands, pillWidths, args('clock', pillDrop(467), islands),
    {...metrics, width: 108}), false);
assert.equal(model.fitsMove(islands, pillWidths, args('clock', pillDrop(450), islands),
    {...metrics, width: 108}), true);

const groupedLayout = {left: [], center: [['audio'], ['cpu', 'tray']], right: [['clock']]};
const draggedGroup = model.groupMembers(groupedLayout, 'tray');
const groupArgs = (id, target) => model.groupMoveArguments(modules, groupedLayout, id, target);
const groupDrop = x => model.groupDropPoint('center', pillSlots, x, draggedGroup, spans.center);
assert.deepEqual(clean(draggedGroup), ['cpu', 'tray']);
assert.equal(groupDrop(500), null);
assert.equal(groupArgs('tray', groupDrop(460)), null);
assert.deepEqual(clean(groupArgs('tray', groupDrop(430))),
    ['move', 'tray', 'center', '--before', 'audio', '--group']);
assert.deepEqual(clean(groupArgs('clock', model.groupDropPoint('center', pillSlots, 500, ['clock'], spans.center))),
    ['move', 'clock', 'center', '--before', 'cpu', '--group']);
assert.deepEqual(clean(groupArgs('clock', model.groupDropPoint('center', pillSlots, 550, ['clock'], spans.center))),
    ['move', 'clock', 'center', '--after', 'cpu', '--group']);
assert.equal(groupArgs('tray', {section: 'center', anchor: 'cpu', side: 'after'}), null);
assert.equal(groupArgs('tray', {section: 'right', anchor: '--help', side: 'before'}), null);
const toEmptySection = groupArgs('tray',
    model.groupDropPoint('left', [], 80, draggedGroup, spans.left));
assert.deepEqual(clean(toEmptySection), ['move', 'tray', 'left', '--group']);
assert.equal(model.fitsMove(groupedLayout, pillWidths, toEmptySection, {...metrics, width: 240}), true);
assert.equal(model.fitsMove(groupedLayout, pillWidths, toEmptySection, {...metrics, width: 140}), false);
assert.equal(model.fitsMove(groupedLayout, {...pillWidths, tray: 0}, toEmptySection,
    {...metrics, width: 140}), true);
