// Sway snapshots use container IDs, including floating and XWayland windows.
var TREE_OUTPUT_LIMIT = 4 * 1024 * 1024;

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

// Pins keep a stable leading slot in either presentation.
function items(values, catalog, pinnedIds, grouping = "independent") {
    const result = [];
    const groups = new Map();
    for (const id of new Set(pinnedIds)) {
        const app = catalog.find(entry => entry.id === id);
        if (!app) continue;
        const item = {application: app, window: null, windows: [], pinned: true};
        result.push(item);
        groups.set("app:" + id, item);
    }
    for (const window of values) {
        const app = application(window, catalog);
        const key = app ? "app:" + app.id : window.appId ? "id:" + window.appId.toLowerCase() : "window:" + window.id;
        let item = groups.get(key);
        if (!item || (grouping !== "combined" && item.windows.length)) {
            item = {application: app, window: null, windows: [], pinned: pinnedIds.includes(app?.id)};
            result.push(item);
            groups.set(key, item);
        }
        item.windows.push(window);
        if (!item.window || window.active) item.window = window;
    }
    return result.map(item => Object.assign(item, {
        active: item.windows.some(window => window.active),
        urgent: item.windows.some(window => window.urgent)
    }));
}

// A click on the focused group moves to its next window. Ids give a stable order:
// Sway reorders floating windows in the tree when they are focused.
function focusTarget(item) {
    const windows = item.windows ?? [];
    const current = windows.find(window => window.active);
    if (!current || windows.length < 2) return item.window;
    // Compare ids, not objects: a delegate's model data may hand out copies.
    const ids = windows.map(window => window.id).sort((a, b) => a - b);
    const next = ids[(ids.indexOf(current.id) + 1) % ids.length];
    return windows.find(window => window.id === next);
}

// Middle click opens another window of a known app that already has several; otherwise it closes.
function opensWindow(item) {
    return !!item.application && (item.windows?.length ?? 0) > 1;
}

function moveCommand(id, workspace) {
    if (!Number.isSafeInteger(id) || id <= 0) return "";
    if (Number.isSafeInteger(workspace) && workspace > 0)
        return "[con_id=" + id + "] move container to workspace number " + workspace;
    if (typeof workspace === "string" && workspace.length > 0 && workspace.length <= 128
            && !/[\x00-\x1f\x7f-\x9f]/.test(workspace))
        return "[con_id=" + id + "] move container to workspace " + JSON.stringify(workspace);
    return "";
}

function command(id, action) {
    return Number.isSafeInteger(id) && id > 0 && ["focus", "kill"].includes(action)
        ? "[con_id=" + id + "] " + action : "";
}

function iconNames(appId) {
    return typeof appId === "string" && /^[A-Za-z0-9_.+-]+$/.test(appId)
        ? [appId, appId.toLowerCase()] : [];
}
