// Sway snapshots use container IDs, including floating and XWayland windows.
function windows(tree) {
    if (tree?.type !== "root") return null;
    const result = [];
    const pending = [[tree, ""]];
    while (pending.length) {
        const [node, inheritedOutput] = pending.pop();
        const output = node.type === "output" ? node.name : inheritedOutput;
        if ((node.type === "con" || node.type === "floating_con")
                && (node.shell || node.app_id || node.window > 0)
                && Number.isSafeInteger(node.id) && node.id > 0) {
            result.push({id: node.id, title: node.name ?? "",
                appId: node.app_id || node.window_properties?.class || node.window_properties?.instance || "",
                instance: node.window_properties?.instance ?? "", output,
                active: node.focused === true, urgent: node.urgent === true});
        }
        const children = (node.nodes ?? []).concat(node.floating_nodes ?? []);
        for (let i = children.length - 1; i >= 0; --i) pending.push([children[i], output]);
    }
    return result;
}

function application(window, catalog) {
    const identities = [window.appId, window.instance].filter(Boolean).map(id => id.toLowerCase());
    const exact = catalog.filter(app => identities.includes(app.id.replace(/\.desktop$/, "").toLowerCase()));
    if (exact.length === 1) return exact[0];
    if (exact.length) return null;
    const matches = catalog.filter(app => app.startupClass && identities.includes(app.startupClass.toLowerCase()));
    return matches.length === 1 ? matches[0] : null;
}

// A pin occupies its first window's slot; further windows retain separate buttons.
function items(values, catalog, pinnedIds) {
    const remaining = values.map(window => ({window, application: application(window, catalog)}));
    const result = [];
    for (const id of new Set(pinnedIds)) {
        const app = catalog.find(entry => entry.id === id);
        if (!app) continue;
        const index = remaining.findIndex(item => item.application?.id === id);
        const item = index < 0 ? {application: app, window: null} : remaining.splice(index, 1)[0];
        result.push(Object.assign({pinned: true}, item));
    }
    return result.concat(remaining.map(item => Object.assign({pinned: pinnedIds.includes(item.application?.id)}, item)));
}

function command(id, action) {
    return Number.isSafeInteger(id) && id > 0 && ["focus", "kill"].includes(action)
        ? "[con_id=" + id + "] " + action : "";
}

function iconNames(appId) {
    return typeof appId === "string" && /^[A-Za-z0-9_.+-]+$/.test(appId)
        ? [appId, appId.toLowerCase()] : [];
}
