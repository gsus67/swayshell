// Pure logic for grouping the notification history by application. No QML types,
// no side effects: tests/unit/notification_groups.test.js loads this file in a
// bare VM context, and ElevenNotifications.qml keeps its ListModel in step with it.

// Entries come newest first, so the app with the latest notice leads.
function groups(entries) {
    const result = [];
    const byApp = new Map();
    for (const entry of entries) {
        let group = byApp.get(entry.app);
        if (group === undefined) {
            group = {app: entry.app, icon: "", critical: false, time: entry.time, count: 0, entries: []};
            byApp.set(entry.app, group);
            result.push(group);
        }
        group.entries.push(entry);
        group.count++;
        group.icon = group.icon || entry.icon;
        group.critical = group.critical || entry.critical;
    }
    return result;
}

// One flat list of headers and entries; every row has the same roles for the ListModel.
function rows(entries, collapsed) {
    const result = [];
    for (const group of groups(entries)) {
        const expanded = collapsed.indexOf(group.app) < 0;
        result.push({rowKey: "g:" + group.app, kind: "group", app: group.app, notificationId: -1,
            summary: "", body: "", icon: group.icon, critical: group.critical, time: group.time,
            count: group.count, expanded: expanded});
        if (!expanded)
            continue;
        for (const entry of group.entries)
            result.push({rowKey: "e:" + entry.notificationId, kind: "entry", app: group.app,
                notificationId: entry.notificationId, summary: entry.summary, body: entry.body,
                icon: entry.icon === group.icon ? "" : entry.icon, critical: entry.critical,
                time: entry.time, count: 0, expanded: true});
    }
    return result;
}

function toggled(collapsed, app) {
    return collapsed.indexOf(app) < 0 ? collapsed.concat([app]) : collapsed.filter(name => name !== app);
}

function prune(collapsed, entries) {
    return collapsed.filter(app => entries.some(entry => entry.app === app));
}

// Removals, insertions and moves that turn the keys on screen into the wanted ones,
// so surviving rows keep their item, and with it the keyboard focus.
function steps(current, wanted) {
    const result = [];
    const keys = current.slice();
    const kept = new Set(wanted);
    for (let index = keys.length - 1; index >= 0; index--) {
        if (kept.has(keys[index]))
            continue;
        result.push({op: "remove", index: index});
        keys.splice(index, 1);
    }
    for (let index = 0; index < wanted.length; index++) {
        if (keys[index] === wanted[index])
            continue;
        const from = keys.indexOf(wanted[index], index + 1);
        if (from < 0) {
            result.push({op: "insert", index: index});
            keys.splice(index, 0, wanted[index]);
        } else {
            result.push({op: "move", from: from, to: index});
            keys.splice(index, 0, keys.splice(from, 1)[0]);
        }
    }
    return result;
}
