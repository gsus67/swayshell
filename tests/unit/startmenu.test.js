const assert = require("node:assert/strict");
const Search = require("../../shell/modules/startmenu/Search.js");
const Requirements = require("../../shell/modules/startmenu/Requirements.js");

const pages = {
    root: [{id: "apps", label: "Aplicaciones", submenu: true}, {id: "system", label: "Sistema", submenu: true},
        {id: "energy", label: "Energía", submenu: true}],
    system: [{id: "about", label: "Acerca del sistema"}, {id: "disabled", label: "Sistema", disabled: true}],
    energy: [{id: "poweroff", label: "Apagar", aliases: ["Power off"]}],
    apps: [{id: "sway-system.desktop", label: "Monitor del sistema", aliases: ["Procesos activos"]}],
};
const index = Search.indexMenu(pages);
const ids = rows => rows.map(row => row.id);

assert.deepEqual(ids(Search.search(index, "root", "sistema")), ["system", "about", "sway-system.desktop"]);
assert.deepEqual(Search.search(index, "root", "sistema").map(row => row.parentLabel), ["", "Sistema", "Aplicaciones"]);
assert.deepEqual(Search.search(index, "root", "sistema").map(row => row.divider), [false, true, false]);
assert.deepEqual(ids(Search.search(index, "system", "sistema")), ["about"]);
assert.deepEqual(ids(Search.search(index, "root", "PÓW off")), ["poweroff"]);
assert.deepEqual(ids(Search.search(index, "system", "PÓW off")), []);
assert.equal(Search.search(index, "root", "PÓW off")[0].parentLabel, "Energía");
assert.deepEqual(ids(Search.search(index, "root", "sway-system.desktop")), ["sway-system.desktop"]);
assert.deepEqual(ids(Search.search(index, "root", "PROCESOS sístema")), ["sway-system.desktop"]);
assert.deepEqual(Search.search(index, "root", "  "), []);

// Simple calculations of the search palette: no eval, and only real operations answer.
const results = [["2+2", "4"], [" 2 + 3 * 4 ", "14"], ["(2+3)*4", "20"], ["-3+10/4", "-0.5"], ["2^3^2", "512"],
    ["-2^2", "-4"], ["0.1+0.2", "0.3"], ["10/4", "2.5"], ["1,5+1", "2,5"], ["6×7", "42"], ["9÷3=", "3"],
    ["2+2 =", "4"], ["0*-1", "0"], ["1234567890123+1", "1234567890124"],
    ["9007199254740990+1", "9007199254740991"], ["1234567890123+0.5", "1234567890123.5"]];
for (const [text, result] of results)
    assert.equal(Search.calculate(text), result, text);
for (const text of ["", "5", "-5", "(5)", "2+", "1/0", "sistema", "7-zip", "2 3+1", "1..2+1", "2+2;x",
        "constructor", "9^9999", "(".repeat(500) + "1+1" + ")".repeat(500)])
    assert.equal(Search.calculate(text), null, text);

const ready = {loading: false, launching: false, foot: true, terminal: true};
assert.equal(Requirements.actionReason("ssh-server", ready), "");
assert.equal(Requirements.actionReason("localsend", ready), "");
assert.equal(Requirements.actionReason("bitwarden", ready), "");
assert.equal(Requirements.actionReason("bitwarden", {...ready, foot: false}), "startmenu.foot_missing");
assert.equal(Requirements.actionReason("rustdesk", ready), "");
assert.equal(Requirements.actionReason("remove-rustdesk", {...ready, foot: false}), "startmenu.foot_missing");
for (const action of ["windows-vm", "stop-windows-vm", "repair-windows-vm", "remove-windows-vm"]) {
    assert.equal(Requirements.actionReason(action, ready), "", action);
    assert.equal(Requirements.actionReason(action, {...ready, foot: false}), "startmenu.foot_missing", action);
}
for (const action of ["install-android", "install-android-gapps", "update-android"]) {
    assert.equal(Requirements.actionReason(action, ready), "", action);
    assert.equal(Requirements.actionReason(action, {...ready, launching: true}), "settings.working", action);
    assert.equal(Requirements.actionReason(action, {...ready, foot: false}), "startmenu.foot_missing", action);
}
assert.equal(Requirements.actionReason("tool-git", ready), "");
assert.equal(Requirements.actionReason("tool-gimp", {...ready, foot: false}), "startmenu.foot_missing");
assert.equal(Requirements.actionReason("task-manager", ready), null);
for (const [removals, state] of [[{}, "missing"], [{creation: ["gimp"]}, "present"]])
    assert.equal(Search.catalogState({app: "creation:gimp"}, {removals, launcher: () => null}), state);
for (const [removals, state] of [[{}, "missing"], [{browsers: ["brave"]}, "present"]])
    assert.equal(Search.catalogState({app: "browsers:brave"}, {removals, launcher: () => null}), state);
assert.equal(Requirements.actionReason("ssh-server", Object.assign({}, ready, {terminal: false})),
    "startmenu.terminal_missing");
assert.equal(Requirements.actionReason("localsend", Object.assign({}, ready, {terminal: false})), "");
assert.equal(Requirements.actionReason("ssh-server", Object.assign({}, ready, {foot: false})),
    "startmenu.foot_missing");
assert.equal(Requirements.actionReason("ssh-server", Object.assign({}, ready, {loading: true})),
    "startmenu.maintenance_loading");
assert.equal(Requirements.actionReason("ssh-server", Object.assign({}, ready, {launching: true})),
    "settings.working");

const labels = Search.indexMenu({root: [
    {id: "c", label: "For beta"},
    {id: "b", label: "Beta"},
    {id: "a", label: "For alpha beta"},
    {id: "d", label: "Betamax"},
    {id: "e", label: "Other", aliases: ["beta"]},
]});
assert.deepEqual(ids(Search.search(labels, "root", "beta")), ["b", "d", "a", "c", "e"]);
assert.equal(Search.search(index, "root", "system.desktop")[0].divider, false);

// Contextual search: one row per catalog app and the action that makes sense for its state.
const catalogLabels = {install: "Instalar", open: "Abrir", remove: "Eliminar", loading: "Cargando", installed: "Instalado"};
const catalogPages = {
    root: [{id: "install", label: "Instalar", submenu: true}, {id: "remove", label: "Eliminar", submenu: true}],
    install: [{id: "ai", label: "IA", submenu: true}],
    ai: [{id: "claude", label: "Claude", app: "ai:claude"}, {id: "codex", label: "Codex", app: "ai:codex"}],
    remove: [{id: "remove-ai", label: "IA", submenu: true}],
    "remove-ai": [
        {id: "codex", label: "Codex", app: "ai:codex"},
        {id: "manual-claude", label: "Claude", app: "ai:claude", displayOnly: true, detail: "manual"},
    ],
};
const catalogIndex = Search.indexMenu(catalogPages);
const isRemoval = row => row.page === "remove" || row.page === "remove-ai";
function catalogRows(query, states, {removing = false} = {}) {
    return Search.contextual(Search.search(catalogIndex, "root", query), {
        removing, isRemoval, state: row => states[row.app] ?? "missing", labels: catalogLabels,
    });
}
const action = rows => rows.map(row => [row.id, row.page, row.catalogAction, row.detail]);

// Not installed: offer to install, a single row.
assert.deepEqual(action(catalogRows("claude", {})), [["claude", "ai", "install", "Instalar"]]);
// Installed: offer to open, never to reinstall; the removal twin is hidden.
assert.deepEqual(action(catalogRows("claude", {"ai:claude": "installed"})), [["claude", "ai", "open", "Abrir"]]);
assert.deepEqual(action(catalogRows("codex", {"ai:codex": "installed"})), [["codex", "ai", "open", "Abrir"]]);
// Installed but with nothing to open: shown without any action.
const present = catalogRows("claude", {"ai:claude": "present"});
assert.deepEqual(action(present), [["claude", "ai", "", "Instalado"]]);
assert.equal(present[0].displayOnly, true);
// Loading: neither install nor open is offered before the state is known.
const loadingRows = Search.contextual(Search.search(catalogIndex, "root", "claude"), {
    removing: false, isRemoval, state: () => "loading", labels: catalogLabels,
});
assert.deepEqual(action(loadingRows), [["claude", "ai", "", "Cargando"]]);
assert.equal(loadingRows[0].displayOnly, true);
// A row says what it waits for: the label of the context decides, not always the system probe's.
const waitingRows = Search.contextual(Search.search(catalogIndex, "root", "claude"), {
    removing: false, isRemoval, state: () => "loading", labels: catalogLabels, loadingLabel: () => "Cargando aplicaciones",
});
assert.deepEqual(action(waitingRows), [["claude", "ai", "", "Cargando aplicaciones"]]);
// Remove section: only removals of what is installed; a CLI without uninstaller gets an informative row.
assert.deepEqual(action(catalogRows("codex", {"ai:codex": "installed"}, {removing: true})),
    [["codex", "remove-ai", "remove", "Eliminar"]]);
const manual = catalogRows("claude", {"ai:claude": "installed"}, {removing: true});
assert.deepEqual(action(manual), [["manual-claude", "remove-ai", undefined, "manual"]]);
assert.equal(manual[0].displayOnly, true);
assert.deepEqual(catalogRows("claude", {}, {removing: true}).map(row => row.id), ["manual-claude"]);
// Removal context drops install rows and plain menu rows; other contexts keep rows without an app untouched.
assert.deepEqual(catalogRows("ia", {}, {removing: true}).map(row => row.id), ["remove-ai"]);
assert.deepEqual(catalogRows("ia", {}).map(row => row.id), ["ai", "remove-ai"]);
// Duplicates collapse to one row per app and the divider moves to the next surviving row.
const duplicates = Search.contextual([
    {id: "a", app: "x:a", page: "ai", divider: false}, {id: "a", app: "x:a", page: "remove-ai", divider: true},
    {id: "a2", app: "x:a", page: "tools", divider: false}, {id: "b", app: "x:b", page: "remove-ai", divider: false},
], {removing: false, isRemoval, state: () => "missing", labels: catalogLabels});
assert.deepEqual(duplicates.map(row => row.id), ["a"]);
const dividers = Search.contextual([
    {id: "a", page: "ai", divider: false}, {id: "gone", app: "x:z", page: "remove-ai", divider: true},
    {id: "b", page: "ai", divider: false},
], {removing: false, isRemoval, state: () => "missing", labels: catalogLabels});
assert.deepEqual(dividers.map(row => [row.id, row.divider]), [["a", false], ["b", true]]);

// Native apps are not in the removal lists: an installed launcher alone makes them "open", never "install".
const installedLaunchers = new Set(["steam.desktop", "signal.desktop", "rustdesk.desktop", "web-corsair.desktop"]);
const stateOf = (entry, env = {}) => Search.catalogState(entry, {
    loading: false, ai: {}, removals: {}, launcher: row => (row.launchIds ?? []).some(id => installedLaunchers.has(id)), ...env,
});
const steam = {id: "steam", label: "Steam", app: "gaming:steam", launchIds: ["com.valvesoftware.Steam.desktop", "steam.desktop"]};
const signal = {id: "signal", label: "Signal", app: "messaging:signal", launchIds: ["signal-desktop.desktop", "signal.desktop"]};
const rustdesk = {id: "rustdesk", label: "RustDesk", app: "tools:rustdesk", launchIds: ["rustdesk.desktop"]};
const corsair = {id: "corsair-hub", label: "Corsair Hub", app: "gaming:corsair-hub", launchIds: ["web-corsair.desktop"]};
for (const entry of [steam, signal, rustdesk, corsair]) assert.equal(stateOf(entry), "installed", entry.app);
assert.equal(stateOf({...steam, launchIds: ["nope.desktop"]}), "missing");
// Leftover Windows VM state without a launcher still offers install, which resumes and reuses the data.
const windowsVm = {id: "windows-vm", app: "tools:windows_vm", launchIds: ["swayshell-windows-vm.desktop"]};
assert.equal(stateOf(windowsVm, {removals: {windows_vm: true}, launcher: () => null}), "missing");
assert.equal(stateOf(windowsVm, {removals: {windows_vm: true}, launcher: () => true}), "installed");
assert.equal(stateOf(steam, {launcher: () => null, removals: {gaming: ["steam"]}}), "present");
// Loading only matters when no launcher can decide: an installed launcher wins and the row is activable at once.
assert.equal(stateOf({...steam, launchIds: ["nope.desktop"]}, {loading: true}), "loading");
assert.equal(stateOf(steam, {loading: true}), "installed");
// An application list not read yet cannot say "missing"; what the probe or the removal lists know still counts.
const unread = {launcher: () => null, listing: true};
assert.equal(stateOf(steam, unread), "loading");
assert.equal(stateOf(steam, {...unread, removals: {gaming: ["steam"]}}), "present");
assert.equal(stateOf({id: "claude", app: "ai:claude"}, {...unread, ai: {claude: ""}}), "missing");
assert.equal(stateOf(steam, {listing: true}), "installed");
assert.equal(stateOf({id: "claude", app: "ai:claude"}, {ai: {claude: "installed"}, launcher: () => null}), "installed");
assert.equal(stateOf({id: "claude", app: "ai:claude"}, {ai: {claude: ""}, launcher: () => null}), "missing");

// apps.py failed: what has launchers to look for and is listed nowhere is unknown, never missing.
const failed = {appsFailed: true, launcher: () => null};
const chatgpt = {id: "chatgpt", app: "ai:chatgpt", launchIds: ["chatgpt.desktop"]};
for (const entry of [steam, signal, rustdesk, corsair, windowsVm, chatgpt])
    assert.equal(stateOf(entry, failed), "unknown", entry.app);
// What another source answers stays as it was: a launcher of a previous list, the removal lists, the AI probe,
// an entry with no launchers, and the probe that is still running.
assert.equal(stateOf(steam, {appsFailed: true}), "installed");
assert.equal(stateOf(steam, {...failed, removals: {gaming: ["steam"]}}), "present");
assert.equal(stateOf(chatgpt, {...failed, ai: {chatgpt: "installed"}}), "installed");
assert.equal(stateOf({id: "claude", app: "ai:claude", launchIds: []}, failed), "missing");
assert.equal(stateOf(steam, {...failed, loading: true}), "loading");

// An unknown app is listed, inert, and says so: neither Open nor Install.
const unknownRows = Search.contextual([steam].map(entry => ({...entry, page: "install-gaming"})), {
    removing: false, isRemoval: () => false, state: entry => stateOf(entry, failed),
    labels: {...catalogLabels, unknown: "Desconocido"},
});
assert.deepEqual(unknownRows.map(row => [row.catalogAction, row.displayOnly, row.detail]),
    [["", true, "Desconocido"]]);

const appPages = {
    root: [{id: "apps", label: "Aplicaciones", submenu: true}, {id: "install", label: "Instalar", submenu: true},
        {id: "remove", label: "Eliminar", submenu: true}],
    apps: [{id: "steam.desktop", label: "Steam"}, {id: "rustdesk", label: "RustDesk"}, {id: "gimp.desktop", label: "Gimp Steam"}],
    install: [{id: "tools", label: "Herramientas", submenu: true}, {id: "install-gaming", label: "Juegos", submenu: true}],
    tools: [rustdesk],
    "install-gaming": [steam, corsair],
    remove: [{id: "remove-tools", label: "Herramientas", submenu: true}],
    "remove-tools": [{...rustdesk, id: "remove-rustdesk"}],
};
const appIndex = Search.indexMenu(appPages);
const appRemoval = row => row.page === "remove" || row.page === "remove-tools";
const catalogOf = row => row.page !== "apps" ? null : appIndex.find(item => item.entry.app && !appRemoval(item.entry)
    && item.entry.launchIds.some(id => id.replace(/\.desktop$/, "") === row.id.replace(/\.desktop$/, "")))?.entry ?? null;
function appRows(query, {withTwin = true} = {}) {
    return Search.contextual(Search.search(appIndex, "root", query), {
        removing: false, isRemoval: appRemoval, state: stateOf, labels: catalogLabels,
        catalogRow: withTwin ? catalogOf : undefined,
    });
}
// An installed native app shows once, as "open", whether it comes from Aplicaciones or from the catalog.
const steamRows = appRows("steam");
assert.deepEqual(steamRows.filter(row => row.app === "gaming:steam").map(row => row.catalogAction), ["open"]);
assert.equal(steamRows.filter(row => row.id === "steam.desktop" || row.app === "gaming:steam").length, 1);
// RustDesk installed: its catalog row, its removal twin and its application row collapse into one "open" row.
const rustRows = appRows("rustdesk");
assert.deepEqual(rustRows.map(row => [row.app, row.catalogAction, row.detail]), [["tools:rustdesk", "open", "Abrir"]]);
// Corsair with only its web launcher installed: open.
assert.deepEqual(appRows("corsair").map(row => [row.id, row.catalogAction]), [["corsair-hub", "open"]]);
// Probe still loading with the launcher present: "open" at once. The substitute row keeps the application id so the
// Eleven right-click can still pin/unpin it.
const loadingSteam = Search.contextual(Search.search(appIndex, "root", "steam"), {
    removing: false, isRemoval: appRemoval, labels: catalogLabels, catalogRow: catalogOf,
    state: row => stateOf(row, {loading: true}),
});
const loadingOpen = loadingSteam.filter(row => row.app === "gaming:steam");
assert.deepEqual(loadingOpen.map(row => [row.catalogAction, row.displayOnly]), [["open", undefined]]);
assert.equal(loadingOpen[0].appId, "steam.desktop");
assert.deepEqual(appRows("rustdesk").map(row => row.appId), ["rustdesk"]);
assert.ok(appRows("gimp").every(row => row.appId === undefined));
assert.ok(require("node:fs").readFileSync(require("node:path").join(__dirname, "../../shell/modules/startmenu/Panel.qml"), "utf8")
    .includes('(row.entry.page === "apps" || !!row.entry.appId)'));
// Applications outside the catalog survive untouched, one row each.
const gimp = appRows("gimp");
assert.deepEqual(gimp.map(row => [row.id, row.catalogAction]), [["gimp.desktop", undefined]]);
// Without a resolver the duplicate would stay: the lookup is what removes it.
assert.ok(appRows("steam", {withTwin: false}).filter(row => row.id === "steam.desktop" || row.app === "gaming:steam").length > 1);
// The removal section still lists only removal rows and never offers the application twin.
assert.deepEqual(Search.contextual(Search.search(appIndex, "root", "rustdesk"), {
    removing: true, isRemoval: appRemoval, state: stateOf, labels: catalogLabels, catalogRow: catalogOf,
}).map(row => [row.id, row.catalogAction]), [["remove-rustdesk", "remove"]]);

// All applications: only what is installed, one row per app, sorted by name, each saying so.
const everything = Search.allApps(appPages.apps.map(entry => ({...entry, page: "apps"})),
    appIndex.filter(item => item.entry.app && !appRemoval(item.entry)).map(item => item.entry), {
        removing: false, isRemoval: appRemoval, catalogRow: catalogOf,
        state: row => stateOf(row, {launcher: entry => entry.app !== "gaming:corsair-hub"}),
        labels: {open: "Instalada", installed: "Instalada"},
    }, "es");
assert.deepEqual(everything.map(row => [row.id, row.catalogAction, row.detail]), [
    ["gimp.desktop", undefined, "Instalada"], ["rustdesk", "open", "Instalada"], ["steam", "open", "Instalada"],
]);
// Nothing that is still unknown or missing slips in.
for (const state of ["missing", "loading", "unknown"])
    assert.deepEqual(Search.allApps([], [steam], {
        removing: false, isRemoval: () => false, state: () => state, labels: catalogLabels,
    }, "es"), [], state);
assert.ok(everything.every(row => row.divider === false && row.parentLabel === ""));
assert.deepEqual(ids(Search.filterRows(everything, "steam", "es")), ["steam", "gimp.desktop"]);
assert.deepEqual(ids(Search.filterRows(everything, "rust", "es")), ["rustdesk"]);
assert.deepEqual(Search.filterRows(everything, "", "es"), []);
// The catalog row that replaces an installed app keeps its name and keywords searchable.
const telegramRow = {page: "install-messaging", id: "telegram", label: "Telegram", aliases: ["Telegram"],
    app: "messaging:telegram"};
const telegram = Search.allApps(
    [{page: "apps", id: "telegram.desktop", label: "Telegram Desktop", aliases: ["Messenger", "chat"]}],
    [telegramRow], {
        removing: false, isRemoval: () => false, state: () => "installed",
        catalogRow: row => row.page === "apps" ? telegramRow : null,
        labels: {open: "Instalada", installed: "Instalada"},
    }, "es");
assert.deepEqual(ids(telegram), ["telegram"]);
for (const query of ["messenger", "chat", "desktop", "telegram"])
    assert.deepEqual(ids(Search.filterRows(telegram, query, "es")), ["telegram"], query);
assert.ok(require("node:fs").readFileSync(require("node:path").join(__dirname, "../../shell/modules/startmenu/ElevenLayout.qml"), "utf8")
    .includes('setPage("all-apps")'));

// Only Eleven answers to isEleven.
const fs = require("node:fs");
const path = require("node:path");
const resolved = require("node:vm").createContext({});
require("node:vm").runInContext(fs.readFileSync(path.join(__dirname, "../../shell/core/Resolved.js"), "utf8"), resolved);
for (const filename of fs.readdirSync(path.join(__dirname, "../../themes")).filter(name => name.endsWith(".json"))) {
    const name = filename.slice(0, -5);
    assert.equal(resolved.isEleven(name), name === "eleven", name);
}
for (const name of [undefined, null, "", "Eleven", "eleven-copy", "custom"]) assert.equal(resolved.isEleven(name), false);
assert.equal(resolved.isEleven("eleven"), true);
const panel = fs.readFileSync(path.join(__dirname, "../../shell/modules/startmenu/Panel.qml"), "utf8");
for (const id of ["apps", "install", "remove", "update", "system", "energy", "firewall", "ssh-server", "suspend", "hibernate"]) {
    assert.ok(panel.includes('item("' + id + '"'), id);
}
// The panel wires the contextual search to the open action and keeps the shell out of it.
assert.ok(panel.includes("Search.contextual("));
assert.ok(panel.includes('maintenance.run("open-ai", id)'));
assert.ok(panel.includes('app: "ai:" + id'));
assert.ok(panel.includes("Search.catalogState(entry"));
assert.ok(panel.includes("catalogRow: catalogRowFor"));
// Search rows and the page footer name the same wait, from one function.
assert.ok(panel.includes("loadingLabel: () => I18n.t(loadingReason())"));
assert.ok(panel.includes('return state !== "loading" ? "" : loadingReason();'));
assert.ok(panel.includes('"signal.desktop"') && panel.includes('"heroic.desktop"'));
assert.ok(panel.includes("[maintenanceData.corsair_hub_id]"));
assert.ok(panel.includes('catalogEntry("tools", appItem(id, "startmenu.rustdesk"'));
// ChatGPT is graphical: it starts from its launcher and never from the terminal runner.
assert.ok(panel.includes('id === "chatgpt" ? ["chatgpt.desktop"]'));
assert.ok(/const launcher = catalogLauncher\(entry\);\s+if \(launcher\) \{\s+launchApp\(launcher\);\s+return;\s+\}\s+if \(group === "ai"\)/.test(panel));
assert.ok(/function launchApp\(entry: var\): void \{\s+if \(\(services\?\.launcher \?\? apps\)\.launch\(entry, "startmenu"\)\)\s+close\(\);/.test(panel));
assert.ok(panel.includes('"startmenu.ai_remove_manual"'));
// Games only under Install; Remove lists what has content; switches keep the menu open.
assert.ok(!panel.includes('item("gaming"') && panel.includes('item("install-gaming"'));
assert.ok(panel.includes("function catalogPageRow(") && panel.includes("function hasRemovals("));
assert.ok(panel.includes("readonly property bool keepOpenOnSettingsChange: true"));
assert.ok(panel.includes("readonly property bool keepOpenOnBarChange: false"));
// Runs the shell's own reload branch: a switch keeps the menu open, a change to the bar itself closes it.
const shell = fs.readFileSync(path.join(__dirname, "../../shell/shell.qml"), "utf8");
const reloadStart = shell.indexOf("const nextLayout = Resolved.layoutState(candidate);");
const reloadEnd = shell.indexOf("root.loadedRevision", reloadStart);
assert.ok(reloadStart > 0 && reloadEnd > reloadStart);
const shellModules = Object.fromEntries(["startmenu", "battery", "clock"].map(id =>
    [id, {panel: id + "/Panel.qml", settings: {}, enabled: true}]));
const base = {lang: "es", layout: {right: ["clock"]}, modules: shellModules,
    bar: {position: "top", height: 30, margin: 0, taskbarGrouping: "always", dragReorder: true,
        look: "flat", style: "full", overflow: []}};
function reload(change, panelItem, moduleName = "startmenu") {
    const calls = [];
    const candidate = structuredClone(base);
    change(candidate);
    require("node:vm").runInNewContext(shell.slice(reloadStart, reloadEnd), {
        Resolved: {layoutState: state => state, sameBar: (a, b) => resolved.sameBar(a, b)},
        candidate, I18n: {selectedLanguage: "es"},
        root: {runtime: structuredClone(base), loadedRevision: "1"},
        panelHost: {entry: {id: moduleName, ...shellModules[moduleName]}, panelItem,
            updateEntry: () => calls.push("update"), unload: () => calls.push("close")},
    });
    return calls;
}
const menu = {keepOpenOnSettingsChange: true, keepOpenOnBarChange: false};
assert.deepEqual(reload(next => { next.modules.clock.enabled = false; next.layout.right = []; }, menu), ["update"]);
for (const [key, value] of [["height", 40], ["style", "floating"], ["overflow", ["clock"]],
    ["taskbarGrouping", "never"], ["position", "bottom"]])
    assert.deepEqual(reload(next => { next.bar[key] = value; }, menu), ["close"], key);
// The battery panel declares only the first property, so it stays open as before.
assert.deepEqual(reload(next => { next.bar.height = 40; }, {keepOpenOnSettingsChange: true}, "battery"), ["update"]);
assert.deepEqual(reload(next => { next.modules.clock.enabled = false; }, {}, "battery"), ["close"]);
const service = fs.readFileSync(path.join(__dirname, "../../shell/core/MaintenanceService.qml"), "utf8");
assert.ok(service.includes('"open-ai"'));
const eleven = fs.readFileSync(path.join(__dirname, "../../shell/modules/startmenu/ElevenLayout.qml"), "utf8");
for (const model of ["elevenPinned", "elevenRecommended", "categories", "powerActions"]) assert.ok(eleven.includes("controller." + model));
// The menu keeps a fixed list (a check only toggles `visible`): no model that is filtered again.
assert.ok(eleven.includes('controller.power?.offered(modelData.id) === true') && eleven.includes("enabled: listed && ") && !eleven.includes('controller.power?.can('));
assert.ok(eleven.includes("model: layout.controller.powerActions\n") && !/powerActions\s*\.filter/.test(eleven));
assert.ok(eleven.includes("controller.checkPower()"));
const crystal = fs.readFileSync(path.join(__dirname, "../../shell/modules/startmenu/CrystalLayout.qml"), "utf8");
assert.ok(crystal.includes('controller.power?.offered(modelData.id) === true') && crystal.includes("enabled: listed && ") && !crystal.includes('controller.power?.can('));
assert.ok(crystal.includes("model: layout.controller.powerActions\n") && !/powerActions\s*\.filter/.test(crystal));
assert.ok(crystal.includes("controller.checkPower()"));
// Eleven Start: three pinned rows per page, subtitled recommendations and categories behind "More options".
assert.ok(eleven.includes("readonly property int pinnedRows: 3"));
assert.ok(eleven.includes('objectName: "elevenPage" + index'));
assert.ok(eleven.includes('I18n.t("startmenu.recommended_subtitle")') && eleven.includes("subtitle:"));
assert.ok(eleven.includes('objectName: "elevenMoreOptions"') && eleven.includes("visible: layout.moreOpen"));
