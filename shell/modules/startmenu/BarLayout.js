function locate(layout, moduleId) {
    for (const section of Object.keys(layout)) {
        const groups = layout[section];
        const group = groups.findIndex(members => members.includes(moduleId));
        if (group >= 0)
            return {section, group, member: groups[group].indexOf(moduleId)};
    }
    return null;
}

function copy(layout) {
    const sections = {};
    for (const section of Object.keys(layout))
        sections[section] = layout[section].map(members => members.slice());
    return sections;
}

function relocate(layout, moduleId, section, group = -1, join = false, wholeGroup = false) {
    const position = locate(layout, moduleId);
    const next = copy(layout);
    const origin = next[position.section][position.group];
    const members = wholeGroup ? origin.splice(0) : origin.splice(position.member, 1);
    if (join && !wholeGroup)
        next[section][group].push(moduleId);
    else
        next[section].splice(group < 0 ? next[section].length : group + 1, 0, members);
    next[position.section] = next[position.section].filter(members => members.length > 0);
    return next;
}

function shiftTarget(layout, moduleId, wholeGroup) {
    const {section, group, member} = locate(layout, moduleId);
    const groups = layout[section];
    return !wholeGroup && groups[group].length > 1 ? {items: groups[group], index: member} : {items: groups, index: group};
}

function canShift(layout, moduleId, offset, wholeGroup = false) {
    const {items, index} = shiftTarget(layout, moduleId, wholeGroup);
    return index + offset >= 0 && index + offset < items.length;
}

function shift(layout, moduleId, offset, wholeGroup = false) {
    const next = copy(layout);
    const {items, index} = shiftTarget(next, moduleId, wholeGroup);
    if (index + offset >= 0 && index + offset < items.length)
        [items[index], items[index + offset]] = [items[index + offset], items[index]];
    return next;
}
