// Sway snapshots use container IDs, including floating and XWayland windows.
var TREE_OUTPUT_LIMIT = 4 * 1024 * 1024;

function windows(tree) {
    if (tree?.type !== "root") return null;
    const result = [];
    const pending = [[tree, "", null]];
    while (pending.length) {
        const [node, inheritedOutput, inheritedWorkspace] = pending.pop();
        const output = node.type === "output" ? node.name : inheritedOutput;
        const workspace = node.type === "workspace" ? node : inheritedWorkspace;
        if ((node.type === "con" || node.type === "floating_con")
                && (node.shell || node.app_id || node.window > 0)
                && Number.isSafeInteger(node.id) && node.id > 0) {
            result.push({id: node.id, title: node.name ?? "",
                appId: node.app_id || node.window_properties?.class || node.window_properties?.instance || "",
                instance: node.window_properties?.instance ?? "", output,
                workspace: workspace?.name ?? "", workspaceNumber: workspace?.num ?? -1,
                active: node.focused === true, urgent: node.urgent === true});
        }
        const children = (node.nodes ?? []).concat(node.floating_nodes ?? []);
        for (let i = children.length - 1; i >= 0; --i) pending.push([children[i], output, workspace]);
    }
    return result;
}

// Numbered workspaces first, in order, then the named ones; the scratchpad output is not one.
function workspaces(tree) {
    const result = [];
    for (const output of tree?.nodes ?? []) {
        if (output.name === "__i3") continue;
        for (const node of output.nodes ?? []) {
            if (node.type === "workspace" && node.name) result.push({number: node.num, name: node.name});
        }
    }
    const rank = workspace => workspace.number < 0 ? Number.MAX_SAFE_INTEGER : workspace.number;
    return result.sort((a, b) => rank(a) - rank(b));
}

// Sway lets the shell capture whole outputs, not single windows: a thumbnail is the part of the
// output a window takes, so only windows on screen with no window over them have one.
// Returns window id → {output, x, y, width, height}, relative to the output.
function previews(tree) {
    const shown = [];
    const pending = [[tree, null, null]];
    while (pending.length) {
        const [node, inheritedOutput, stack] = pending.pop();
        const output = node?.type === "output" ? node : inheritedOutput;
        if (node?.visible === true && node.rect && output?.rect && Number.isSafeInteger(node.id) && node.id > 0)
            shown.push({id: node.id, output, stack, rect: node.rect});
        for (const child of node?.nodes ?? []) pending.push([child, output, stack]);
        const floating = node?.floating_nodes ?? [];
        floating.forEach((child, index) => pending.push([child, output, {list: floating, index, node: child}]));
    }
    const overlap = (a, b) => ({x: Math.max(a.x, b.x), y: Math.max(a.y, b.y),
        width: Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x),
        height: Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y)});
    const result = {};
    for (const window of shown) {
        // A rotated output is captured unrotated.
        if ((window.output.transform ?? "normal") !== "normal") continue;
        const part = overlap(window.rect, window.output.rect);
        // floating_nodes lists windows bottom first; focus alone does not raise one (focus_follows_mouse).
        // Rects are global, and two lists do not order each other: neither window is surely on top.
        const covered = shown.some(other => {
            if (other === window || !other.stack) return false;
            if (window.stack?.list === other.stack.list && other.stack.index <= window.stack.index) return false;
            // A rect leaves out the title bar above it. The floating container's own rect holds
            // every tab and stack bar of the windows inside it.
            const frame = other.stack.node, bar = frame.deco_rect?.height ?? 0;
            const common = overlap(part, {x: frame.rect.x, y: frame.rect.y - bar,
                width: frame.rect.width, height: frame.rect.height + bar});
            return common.width > 0 && common.height > 0;
        });
        if (covered || !(part.width > 0 && part.height > 0)) continue;
        result[window.id] = {output: window.output.name, x: part.x - window.output.rect.x,
            y: part.y - window.output.rect.y, width: part.width, height: part.height};
    }
    return result;
}

// Pictures kept for windows that are no longer on screen, and their largest size in pixels.
var FRAME_LIMIT = 24;
var FRAME_WIDTH = 480;
var FRAME_HEIGHT = 360;

// What to capture: for each output, the windows to cut out of it and the size of each picture.
function captureJobs(crops) {
    const outputs = new Map();
    for (const id of Object.keys(crops)) {
        const crop = crops[id];
        const factor = Math.min(1, FRAME_WIDTH / crop.width, FRAME_HEIGHT / crop.height);
        if (!outputs.has(crop.output)) outputs.set(crop.output, []);
        outputs.get(crop.output).push({id: Number(id), crop,
            width: Math.max(1, Math.round(crop.width * factor)),
            height: Math.max(1, Math.round(crop.height * factor))});
    }
    return [...outputs.keys()].map(output => ({output, windows: outputs.get(output)}));
}

// The size to ask grabToImage for: it multiplies it by the pixel ratio of the window.
function grabSize(width, height, ratio) {
    return {width: Math.max(1, Math.floor(width / ratio)), height: Math.max(1, Math.floor(height / ratio))};
}

// The newest pictures of the windows still open.
function keepFrames(frames, ids) {
    const open = ids.map(String);
    const result = {};
    Object.keys(frames).filter(id => open.includes(id))
        .sort((a, b) => frames[b].at - frames[a].at).slice(0, FRAME_LIMIT)
        .forEach(id => result[id] = frames[id]);
    return result;
}

// Task view order: numbered workspaces, then named ones, then the scratchpad.
function workspaceGroups(values) {
    const groups = new Map();
    for (const window of values) {
        const name = window.workspace ?? "";
        let group = groups.get(name);
        if (!group) {
            const scratch = name === "__i3_scratch";
            const number = window.workspaceNumber >= 0 ? window.workspaceNumber : -1;
            group = {name, scratch, rank: scratch ? 2 : number >= 0 ? 0 : 1, number, windows: []};
            groups.set(name, group);
        }
        group.windows.push(window);
    }
    return [...groups.values()].sort((a, b) => a.rank - b.rank || a.number - b.number
        || a.name.localeCompare(b.name));
}

// Under XWayland a web shortcut's window has the browser's class and, as instance, the middle of
// the chrome-<name>-<profile> name the entry declares, without its leading and trailing underscores.
function webApplication(window, catalog) {
    const instance = (window.instance ?? "").toLowerCase().replace(/^_+|_+$/g, "");
    // The class is chromium, chrome or brave, alone or after a vendor name, plus any suffix.
    const browser = /^(?:[a-z]+-)?(chromium|chrome|brave)\b/i.exec(window.appId ?? "");
    if (!instance || !browser) return null;
    const prefix = browser[1].toLowerCase() === "brave" ? "brave" : "chrome";
    const matches = catalog.filter(app => {
        const parts = /^(chrome|brave)-(.+)-[^-]+$/.exec((app.startupClass ?? "").toLowerCase());
        return parts?.[1] === prefix && parts[2].replace(/^_+|_+$/g, "") === instance;
    });
    return matches.length === 1 ? matches[0] : null;
}

function application(window, catalog) {
    // Before the exact and class matches: those give the browser's own entry.
    const web = webApplication(window, catalog);
    if (web) return web;
    const identities = [window.appId, window.instance].filter(Boolean).map(id => id.toLowerCase());
    const exact = catalog.filter(app => identities.includes(app.id.replace(/\.desktop$/, "").toLowerCase()));
    if (exact.length === 1) return exact[0];
    if (exact.length) return null;
    const matches = catalog.filter(app => app.startupClass && identities.includes(app.startupClass.toLowerCase()));
    return matches.length === 1 ? matches[0] : null;
}

// Pins keep a stable leading slot in either presentation, until the user reorders the entries.
// `key` identifies an entry across rebuilds; `slot` is the pinned id whose place the entry holds.
function items(values, catalog, pinnedIds, grouping = "independent") {
    const result = [];
    const groups = new Map();
    for (const id of new Set(pinnedIds)) {
        const app = catalog.find(entry => entry.id === id);
        if (!app) continue;
        const item = {key: "app:" + id, slot: id, application: app, window: null, windows: [], pinned: true};
        result.push(item);
        groups.set("app:" + id, item);
    }
    for (const window of values) {
        const app = application(window, catalog);
        const key = app ? "app:" + app.id : window.appId ? "id:" + window.appId.toLowerCase() : "window:" + window.id;
        let item = groups.get(key);
        if (!item || (grouping !== "combined" && item.windows.length)) {
            item = {key: grouping === "combined" ? key : "window:" + window.id,
                application: app, window: null, windows: [], pinned: pinnedIds.includes(app?.id)};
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

// Moves one entry to `index`, kept inside the list. Null when nothing moves.
function reorder(items, key, index) {
    const from = items.findIndex(item => item.key === key);
    if (from < 0 || !Number.isInteger(index)) return null;
    const to = Math.max(0, Math.min(items.length - 1, index));
    if (to === from) return null;
    const result = items.slice();
    result.splice(to, 0, ...result.splice(from, 1));
    return result;
}

// The order to remember: each entry and its windows, which keep their ids if the entry's key changes.
function orderKeys(items) {
    // QML's engine has no Array.prototype.flatMap (node does).
    return [].concat(...items.map(item => [item.key, ...item.windows.map(window => "window:" + window.id)]));
}

function pinnedOrder(items) {
    return items.filter(item => item.slot).map(item => item.slot);
}

// Applies a remembered order. A new pin goes after the pins, anything else new goes last, and the
// places the pins take keep the saved pin order.
function arrange(items, order) {
    if (!order.length) return items;
    const rank = item => {
        let found = order.indexOf(item.key);
        for (let i = 0; found < 0 && i < item.windows.length; ++i)
            found = order.indexOf("window:" + item.windows[i].id);
        return found;
    };
    const result = items.filter(item => rank(item) >= 0).sort((a, b) => rank(a) - rank(b));
    for (const item of items) {
        if (rank(item) >= 0) continue;
        if (!item.slot) { result.push(item); continue; }
        let after = result.length;
        while (after > 0 && !result[after - 1].slot) --after;
        result.splice(after, 0, item);
    }
    const pins = items.filter(item => item.slot);
    return result.map(item => item.slot ? pins.shift() : item);
}

// Forgets what is closed. The same array when nothing is.
function pruneOrder(order, items) {
    const open = new Set(orderKeys(items));
    const result = order.filter(key => open.has(key));
    return result.length === order.length ? order : result;
}

// A click on an entry that holds several windows asks which one.
function asksWindow(item) {
    return (item.windows?.length ?? 0) > 1;
}

// Keeps a ListModel of `windowId` rows in step with `ids`. The rows that stay are never rebuilt: a
// thumbnail built while its popup is shown takes no picture until the popup is shown again.
function syncRows(model, ids) {
    for (let row = model.count - 1; row >= 0; --row)
        if (!ids.includes(model.get(row).windowId)) model.remove(row);
    ids.forEach((id, index) => {
        let row = index;
        while (row < model.count && model.get(row).windowId !== id) ++row;
        if (row === model.count) model.insert(index, {windowId: id});
        else if (row !== index) model.move(row, index, 1);
    });
}

// The size of a grid, from its cards: a popup is placed by its size, which must not wait for the grid
// to lay them out. Items with no size, such as a Repeater, take no cell.
function gridSize(items, columns, gap) {
    const widths = [], heights = [];
    let cell = 0;
    for (let i = 0; i < items.length; ++i) {
        const width = items[i].implicitWidth, height = items[i].implicitHeight;
        if (!width || !height) continue;
        const column = cell % columns, row = Math.floor(cell / columns);
        widths[column] = Math.max(widths[column] ?? 0, width);
        heights[row] = Math.max(heights[row] ?? 0, height);
        ++cell;
    }
    const total = sizes => sizes.reduce((sum, size) => sum + size, 0) + gap * Math.max(0, sizes.length - 1);
    return {width: total(widths), height: total(heights)};
}

// Middle click opens another window of a known app that already has several; otherwise it closes.
function opensWindow(item) {
    return !!item.application && (item.windows?.length ?? 0) > 1;
}

// Identity of an entry, to keep its hover notice hidden: its window when every window has its own
// entry; otherwise the application, which stays while a group changes its active window.
function noticeKey(item, grouping) {
    if (item.window && grouping !== "combined") return "window:" + item.window.id;
    if (item.application) return "app:" + item.application.id;
    const appId = item.window?.appId;
    return appId ? "id:" + appId.toLowerCase() : "window:" + item.window?.id;
}

// An entry and the windows it holds, in any order: an open menu closes when this changes.
function menuKey(item, grouping) {
    const windows = item.windows ?? (item.window ? [item.window] : []);
    return [noticeKey(item, grouping), ...windows.map(window => window.id).sort((a, b) => a - b)].join(" ");
}

// Lines of the hover notice: the application and the titles of the first `limit` windows of the
// entry, plus how many windows are left out.
// `clean` is applied to each line on its own: names and titles are third-party text.
function details(item, clean, limit) {
    const windows = item.windows?.length ? item.windows : item.window ? [item.window] : [];
    const name = clean(item.application?.name || item.window?.appId || "");
    const titles = windows.slice(0, limit).map(window => clean(window.title ?? "")).filter(Boolean);
    const lines = windows.length > 1 ? titles.map(title => "\u2022 " + title) : titles.filter(title => title !== name);
    return {lines: [name, ...lines].filter(Boolean), hidden: Math.max(0, windows.length - limit)};
}

// Height of a menu: all its entries, up to `maximum` when the screen is known; the list then scrolls.
function menuHeight(menu, maximum) {
    const height = Math.ceil(Math.max(menu.implicitBackgroundHeight + menu.topInset + menu.bottomInset,
        menu.contentHeight + menu.topPadding + menu.bottomPadding));
    return maximum > 0 ? Math.min(maximum, height) : height;
}

// Width that holds the widest entry of a menu, from the style's own width up to `maximum`.
function menuWidth(menu, maximum) {
    let width = menu.implicitBackgroundWidth + menu.leftInset + menu.rightInset;
    for (let i = 0; i < menu.count; ++i)
        width = Math.max(width, (menu.itemAt(i)?.implicitWidth ?? 0) + menu.leftPadding + menu.rightPadding);
    return Math.min(maximum, Math.ceil(width));
}

// A workspace name as Sway reads it: it strips the quotes but keeps every backslash, so escaping (as
// JSON.stringify does) would name another workspace. A quote after an odd run of backslashes is literal; any
// other quote of the open kind goes inside the other kind. An odd run at the end would also keep the closing
// quote, so its last backslash goes outside.
function quoteName(name) {
    let quote = '"', text = quote, escaped = false;
    for (const character of name) {
        if (character === quote && !escaped) {
            const other = quote === '"' ? "'" : '"';
            text += quote + other;
            quote = other;
        }
        text += character;
        escaped = character === "\\" && !escaped;
    }
    return escaped ? text.slice(0, -1) + quote + "\\" : text + quote;
}

// The move commands of a group as they are sent: joined in one, as a swaymsg per window could run out of
// order. Sway keeps the ';' after a command that ends in a backslash: those go one by one.
function groupCommands(commands) {
    if (commands.some(command => command.endsWith("\\"))) return commands;
    return commands.length ? [commands.join("; ")] : [];
}

function moveCommand(id, workspace) {
    if (!Number.isSafeInteger(id) || id <= 0) return "";
    if (Number.isSafeInteger(workspace) && workspace > 0)
        return "[con_id=" + id + "] move container to workspace number " + workspace;
    if (typeof workspace === "string" && workspace.length > 0 && workspace.length <= 128
            && !/[\x00-\x1f\x7f-\x9f]/.test(workspace))
        return "[con_id=" + id + "] move container to workspace " + quoteName(workspace);
    return "";
}

function command(id, action) {
    return Number.isSafeInteger(id) && id > 0 && ["focus", "kill"].includes(action)
        ? "[con_id=" + id + "] " + action : "";
}

// swayshell's own foot windows carry a private app_id (ThemedTerminal.js, the installer scripts and the
// Windows VM shortcut) with no desktop entry: name the tool's icon, or else the terminal's. The same goes
// for ai-team, the foot window that opens that external module.
function iconNames(appId) {
    if (typeof appId !== "string" || !/^[A-Za-z0-9_.+-]+$/.test(appId)) return [];
    if (appId === "swayshell-task-manager") return ["btop"];
    if (appId === "swayshell-system-information") return ["fastfetch", "foot"];
    if (appId === "ai-team" || /^swayshell-maintenance(-[a-z-]+)?$/.test(appId)) return ["foot"];
    return [appId, appId.toLowerCase()];
}
