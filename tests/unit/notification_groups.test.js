const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const model = vm.createContext({});
vm.runInContext(fs.readFileSync(path.join(__dirname, '../../shell/core/NotificationGroups.js'), 'utf8'), model);
const clean = value => JSON.parse(JSON.stringify(value));

const notice = (notificationId, app, extra) => Object.assign({notificationId, app, summary: 's' + notificationId,
    body: 'b', icon: '', critical: false, time: 1000 + notificationId}, extra);
// Newest first, as the service keeps them.
const history = [
    notice(6, 'Mail', {icon: ''}),
    notice(5, 'Chat', {icon: 'file:///avatar'}),
    notice(4, 'Mail', {icon: 'file:///mail', critical: true}),
    notice(3, '__proto__'),
    notice(2, 'Chat', {icon: 'file:///chat'}),
    notice(1, ''),
];
const original = JSON.stringify(history);

// The app with the newest notice goes first, and inside each app the newest is on top.
const groups = clean(model.groups(history));
assert.deepEqual(groups.map(group => group.app), ['Mail', 'Chat', '__proto__', '']);
assert.deepEqual(groups.map(group => group.count), [2, 2, 1, 1]);
assert.deepEqual(groups[0].entries.map(entry => entry.notificationId), [6, 4]);
assert.equal(groups[0].icon, 'file:///mail'); // The newest one that has an icon.
assert.equal(groups[0].critical, true);
assert.equal(groups[0].time, 1006);
assert.equal(groups[1].critical, false);
assert.deepEqual(clean(model.groups([])), []);

const rows = clean(model.rows(history, []));
assert.deepEqual(rows.map(row => row.rowKey),
    ['g:Mail', 'e:6', 'e:4', 'g:Chat', 'e:5', 'e:2', 'g:__proto__', 'e:3', 'g:', 'e:1']);
// A ListModel needs every row to carry the same roles with the same types.
const shape = row => Object.keys(row).sort().map(key => key + ':' + typeof row[key]).join();
assert.equal(new Set(rows.map(shape)).size, 1);
assert.deepEqual(rows[0], {rowKey: 'g:Mail', kind: 'group', app: 'Mail', notificationId: -1, summary: '',
    body: '', icon: 'file:///mail', critical: true, time: 1006, count: 2, expanded: true});
assert.equal(rows[1].kind, 'entry');
assert.equal(rows[1].summary, 's6');
// An entry only repeats an icon when it differs from the one of its group.
assert.equal(rows[2].icon, '');
assert.equal(rows[4].icon, '');
assert.equal(rows[5].icon, 'file:///chat');

const collapsed = clean(model.rows(history, ['Mail', '']));
assert.deepEqual(collapsed.map(row => row.rowKey), ['g:Mail', 'g:Chat', 'e:5', 'e:2', 'g:__proto__', 'e:3', 'g:']);
assert.equal(collapsed[0].expanded, false);
assert.equal(collapsed[0].count, 2);
assert.equal(collapsed[1].expanded, true);
assert.equal(JSON.stringify(history), original);

assert.deepEqual(clean(model.toggled([], 'Mail')), ['Mail']);
assert.deepEqual(clean(model.toggled(['Mail', 'Chat'], 'Mail')), ['Chat']);
// An app whose group is gone starts expanded the next time.
assert.deepEqual(clean(model.prune(['Mail', 'Gone'], history)), ['Mail']);
assert.deepEqual(clean(model.prune(['Mail'], [])), []);

// Replays the steps as a ListModel would, so surviving rows are never recreated.
function replay(current, wanted) {
    const keys = current.slice();
    const created = [];
    for (const step of model.steps(current, wanted)) {
        if (step.op === 'remove')
            keys.splice(step.index, 1);
        else if (step.op === 'insert') {
            keys.splice(step.index, 0, wanted[step.index]);
            created.push(wanted[step.index]);
        } else {
            assert.equal(step.op, 'move');
            assert.ok(step.from > step.to);
            keys.splice(step.to, 0, keys.splice(step.from, 1)[0]);
        }
    }
    assert.deepEqual(keys, wanted);
    return created;
}
assert.deepEqual(clean(model.steps(['a', 'b'], ['a', 'b'])), []);
assert.deepEqual(replay([], ['a', 'b']), ['a', 'b']);
assert.deepEqual(replay(['a', 'b'], []), []);
assert.deepEqual(replay(['g:A', 'e:1', 'g:B', 'e:2'], ['g:B', 'e:3', 'e:2', 'g:A', 'e:1']), ['e:3']);
assert.deepEqual(replay(['a', 'b', 'c', 'd'], ['d', 'x', 'b']), ['x']);
