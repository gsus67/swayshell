const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const model = vm.createContext({});
vm.runInContext(fs.readFileSync(path.join(__dirname, '../../shell/core/TaskbarModel.js'), 'utf8'), model);
const clean = value => JSON.parse(JSON.stringify(value));
const tree = {type: 'root', nodes: [{type: 'output', name: 'DP-1', nodes: [
    {type: 'workspace', nodes: [{type: 'con', id: 1, nodes: [
        {type: 'con', id: 2, shell: 'xdg_shell', app_id: 'editor', name: '<b>Notes</b>', focused: true},
        {type: 'con', id: 3, shell: 'xdg_shell', app_id: 'editor', name: 'Other'}
    ]}], floating_nodes: [{type: 'floating_con', id: 4, nodes: [
        {type: 'con', id: 5, window: 123, window_properties: {class: 'LegacyEditor', instance: 'legacy'}, urgent: true}
    ]}]}]}]};
const original = JSON.stringify(tree);
const windows = clean(model.windows(tree));
assert.deepEqual(windows.map(window => window.id), [2, 3, 5]);
assert.equal(windows[0].active, true);
assert.equal(windows[0].title, '<b>Notes</b>'); // Rendering, rather than parsing, enforces PlainText.
assert.equal(windows[2].urgent, true);
assert.equal(windows[2].output, 'DP-1');
assert.equal(windows[2].appId, 'LegacyEditor');
assert.equal(JSON.stringify(tree), original);
assert.equal(model.windows(null), null);
assert.equal(model.windows({type: 'workspace'}), null);
assert.deepEqual(clean(model.windows({type: 'root'})), []);
// Workspaces for "move to" come from the tree (#641): numbered in order, then named, no scratchpad.
const area = (name, num) => ({type: 'workspace', name, num});
assert.deepEqual(clean(model.workspaces({type: 'root', nodes: [
    {type: 'output', name: '__i3', nodes: [area('__i3_scratch', -1)]},
    {type: 'output', name: 'DP-1', nodes: [area('chat', -1), area('9', 9)]},
    {type: 'output', name: 'DP-2', nodes: [area('2: web', 2)]},
]})), [{number: 2, name: '2: web'}, {number: 9, name: '9'}, {number: -1, name: 'chat'}]);
assert.deepEqual(clean(model.workspaces(null)), []);
const editor = {id: 'editor.desktop', name: 'Editor', icon: 'editor'};
const legacy = {id: 'old-editor.desktop', startupClass: 'LegacyEditor'};
const pinned = {id: 'org.example.Viewer.desktop', name: 'Viewer'};
const catalog = [editor, legacy, pinned];
assert.equal(model.application({appId: 'EDITOR'}, catalog), editor);
assert.equal(model.application({appId: 'legacyeditor'}, catalog), legacy);
assert.equal(model.application({appId: 'other', instance: 'LegacyEditor'}, catalog), legacy);
assert.equal(model.application({appId: 'EDITOR'}, [...catalog, {id: 'EDITOR.desktop'}]), null);
assert.equal(model.application({appId: 'LegacyEditor'}, [...catalog,
    {id: 'another.desktop', startupClass: 'LegacyEditor'}]), null);
assert.equal(model.application({appId: 'editor-preview'}, catalog), null);
assert.equal(model.application({appId: '__proto__'}, catalog), null);
const before = JSON.stringify([windows, catalog]);
const items = clean(model.items(windows, catalog, [pinned.id, editor.id, editor.id, 'missing.desktop']));
assert.deepEqual(items.map(item => item.window?.id ?? null), [null, 2, 3, 5]);
assert.deepEqual(items.map(item => item.pinned), [true, true, true, false]);
assert.equal(JSON.stringify([windows, catalog]), before);
assert.equal(clean(model.items([{id: 99, appId: 'unknown'}], [], []))[0].window.id, 99);
assert.equal(model.command(2, 'focus'), '[con_id=2] focus');

// Thumbnails are cut from a capture of the output: only windows the screen really shows.
const view = (id, x, y, width, height, extra = {}) => ({type: 'con', id, visible: true,
    rect: {x, y, width, height}, ...extra});
const floater = (id, x, y, width, height, extra = {}) =>
    view(id, x, y, width, height, {type: 'floating_con', ...extra});
const screen = (nodes, floating = [], extra = {}) => ({type: 'root', nodes: [{type: 'output', name: 'DP-1',
    rect: {x: 1000, y: 0, width: 800, height: 600}, ...extra,
    nodes: [{type: 'workspace', nodes, floating_nodes: floating}]}]});
const crops = value => clean(model.previews(value));
assert.deepEqual(crops(screen([view(2, 1000, 20, 400, 580), view(3, 1400, 20, 400, 580, {visible: false})])),
    {2: {output: 'DP-1', x: 0, y: 20, width: 400, height: 580}});
// A floating window covers what is under it, and is shown itself.
assert.deepEqual(Object.keys(crops(screen([view(2, 1000, 0, 400, 600), view(3, 1400, 0, 400, 600)],
    [floater(4, 1100, 100, 200, 200)]))), ['3', '4']);
// Focus does not raise a window (focus_follows_mouse): floating_nodes is the stacking order, bottom first.
assert.deepEqual(Object.keys(crops(screen([], [floater(4, 1100, 100, 200, 200, {focused: true}),
    floater(5, 1200, 200, 200, 200)]))), ['5']);
// Rects are global: a floating window of another output covers what it reaches into.
const outputs = (left, leftFloating, right, rightFloating) => {
    const root = screen(left, leftFloating);
    root.nodes.push({type: 'output', name: 'DP-2', rect: {x: 1800, y: 0, width: 800, height: 600},
        nodes: [{type: 'workspace', nodes: right, floating_nodes: rightFloating}]});
    return root;
};
assert.deepEqual(Object.keys(crops(outputs([view(2, 1000, 0, 800, 600)], [],
    [], [floater(6, 1700, 100, 400, 200)]))), ['6']);
// Only the captured part counts, and floating_nodes does not order windows of two outputs.
assert.deepEqual(Object.keys(crops(outputs([], [floater(4, 1700, 100, 400, 200)],
    [], [floater(8, 2000, 150, 50, 50)]))), ['4']);
assert.deepEqual(Object.keys(crops(outputs([], [floater(4, 1600, 100, 300, 200)],
    [], [floater(8, 1750, 150, 200, 50)]))), []);
// A rect leaves out the title bar, which is drawn above it and covers too.
const titled = {deco_rect: {x: 0, y: 0, width: 200, height: 27}};
assert.deepEqual(Object.keys(crops(screen([], [floater(4, 1100, 127, 200, 400),
    floater(5, 1100, 527, 200, 50, titled)]))), ['5']);
// A floating stacked container draws one bar per window above the shown one.
const stacked = {type: 'floating_con', id: 6, layout: 'stacked', rect: {x: 1100, y: 300, width: 200, height: 200},
    nodes: [view(7, 1100, 354, 200, 146, titled), view(8, 1100, 354, 200, 146, {...titled, visible: false})]};
assert.deepEqual(Object.keys(crops(screen([], [floater(4, 1100, 100, 200, 220), stacked]))), ['7']);
// Only the part inside the output is cut; nothing inside it means no thumbnail.
assert.deepEqual(crops(screen([], [floater(4, 900, 500, 200, 200), floater(5, 5000, 0, 10, 10)])),
    {4: {output: 'DP-1', x: 0, y: 500, width: 100, height: 100}});
// The capture of a rotated output is not turned back.
assert.deepEqual(crops(screen([view(2, 1000, 0, 400, 600)], [], {transform: '90'})), {});
assert.deepEqual(Object.keys(crops(screen([view(2, 1000, 0, 400, 600)], [], {transform: 'normal'}))), ['2']);
assert.deepEqual(crops(null), {});
assert.deepEqual(crops(tree), {});
// Pictures for later: one capture per output, never enlarged.
const cut = (output, width, height) => ({output, x: 0, y: 0, width, height});
assert.deepEqual(clean(model.captureJobs({2: cut('DP-1', 960, 540), 3: cut('DP-2', 100, 80),
    4: cut('DP-1', 400, 1440)})).map(job => [job.output,
    job.windows.map(window => [window.id, window.width, window.height])]),
    [['DP-1', [[2, 480, 270], [4, 100, 360]]], ['DP-2', [[3, 100, 80]]]]);
assert.deepEqual(clean(model.captureJobs({})), []);
// Multiplied back by the pixel ratio of the screen, a picture stays within its size.
for (const [ratio, width, height, asked] of [[1, 480, 360, [480, 360]], [2, 480, 360, [240, 180]],
    [2, 320, 333, [160, 166]], [1.25, 480, 360, [384, 288]], [1.25, 479, 359, [383, 287]], [2, 1, 1, [1, 1]]]) {
    const size = model.grabSize(width, height, ratio);
    assert.deepEqual([size.width, size.height], asked);
    assert.ok(Math.round(size.width * ratio) <= Math.max(width, ratio));
    assert.ok(Math.round(size.height * ratio) <= Math.max(height, ratio));
}
// Only of open windows, and only the newest ones.
const taken = Object.fromEntries(Array.from({length: 30}, (_, index) => [index + 1, {at: index}]));
assert.deepEqual(Object.keys(model.keepFrames(taken, [1, 2, 99])), ['1', '2']);
assert.deepEqual(Object.keys(model.keepFrames(taken, Object.keys(taken).map(Number))),
    Array.from({length: 24}, (_, index) => String(index + 7)));
assert.equal(model.command(5, 'kill'), '[con_id=5] kill');
for (const bad of [0, -1, '2', '2] kill; exec bad', NaN, Infinity, 1.5, Number.MAX_SAFE_INTEGER + 1])
    assert.equal(model.command(bad, 'focus'), '');
assert.equal(model.command(2, 'focus; exec bad'), '');
for (const bad of ['file:///tmp/icon.svg', 'https://example.invalid/icon', '../icon', '/tmp/icon', '<img>', 'a\nb'])
    assert.deepEqual(clean(model.iconNames(bad)), []);
assert.deepEqual(clean(model.iconNames('org.example.Editor')), ['org.example.Editor', 'org.example.editor']);
const combined = clean(model.items(windows, catalog, [pinned.id, editor.id], 'combined'));
assert.deepEqual(combined.map(item => item.windows.map(window => window.id)), [[], [2, 3], [5]]);
assert.equal(combined[1].active, true);
assert.equal(combined[2].urgent, true);
assert.equal(combined[1].window.id, 2);
assert.equal(clean(model.items([{id: 9, appId: 'unknown'}, {id: 10, appId: 'unknown'}], [], [], 'combined')).length, 1);
assert.equal(clean(model.items([{id: 9}, {id: 10}], [], [], 'combined')).length, 2);
assert.equal(clean(model.items([{id: 9, appId: 'editor'}, {id: 10, appId: 'editor', active: true}], catalog, [], 'combined'))[0].window.id, 10);
assert.equal(model.moveCommand(2, 3), '[con_id=2] move container to workspace number 3');
for (const bad of [0, -1, '2', '2; kill', NaN, Infinity, 1.5]) {
    assert.equal(model.moveCommand(bad, 2), '');
    if (typeof bad !== 'string') assert.equal(model.moveCommand(2, bad), '');
}
assert.equal(model.moveCommand(2, 'Notes'), '[con_id=2] move container to workspace "Notes"');
// Sway keeps backslashes and only strips quotes: nothing is escaped.
for (const [name, quoted] of [
    ['a\\b', '"a\\b"'], ['a\\\\b', '"a\\\\b"'], ['a\\', '"a"\\'], ['a\\\\', '"a\\\\"'], ['\\', '""\\'],
    ['a\\"b', '"a\\"b"'], ["a\\'b", '"a\\\'b"'], ["a'b", '"a\'b"'],
    ['Notes "draft"\\archive', '"Notes "\'"draft"\\archive\''],
    ['a"; kill; "b', '"a"\'"; kill; "b\''],
    ['a"\'b', '"a"\'"\'"\'b"'],
]) assert.equal(model.moveCommand(2, name), '[con_id=2] move container to workspace ' + quoted);
for (const bad of ['', 'a\nb', 'a\x00b', 'a'.repeat(129)]) assert.equal(model.moveCommand(2, bad), '');
// Sway reads '\;' as part of the name: an odd run of backslashes at the end gets one command per window.
const group = name => clean(model.groupCommands([2, 3].map(id => model.moveCommand(id, name))));
const sent = quoted => [2, 3].map(id => `[con_id=${id}] move container to workspace ${quoted}`);
for (const [name, quoted] of [['a\\', '"a"\\'], ['a\\\\\\', '"a\\\\"\\'], ['\\', '""\\']])
    assert.deepEqual(group(name), sent(quoted));
for (const [name, quoted] of [['a\\\\', '"a\\\\"'], ['Notes', '"Notes"']])
    assert.deepEqual(group(name), [sent(quoted).join('; ')]);
assert.deepEqual(clean(model.groupCommands([])), []);
assert.equal(JSON.stringify([windows, catalog]), before);
// A click asks which window only when the entry holds several, focused or not.
assert.equal(model.asksWindow({windows: [{id: 7, active: true}, {id: 8}]}), true);
assert.equal(model.asksWindow({windows: [{id: 7}, {id: 8}]}), true);
assert.equal(model.asksWindow({window: {id: 4}, windows: [{id: 4}]}), false);
assert.equal(model.asksWindow({window: {id: 3}}), false);
assert.equal(model.asksWindow({application: editor, window: null, windows: []}), false);
// The rows that stay are moved, never removed and added again.
const rows = [], edits = [];
const cardRows = {
    get count() { return rows.length; },
    get: row => rows[row],
    remove: row => edits.push('-' + rows.splice(row, 1)[0].windowId),
    insert: (row, value) => { edits.push('+' + value.windowId); rows.splice(row, 0, value); },
    move: (from, to) => rows.splice(to, 0, ...rows.splice(from, 1)),
};
model.syncRows(cardRows, ['2', '3']);
model.syncRows(cardRows, ['3', '2', '4']);
model.syncRows(cardRows, ['4']);
assert.deepEqual(rows.map(row => row.windowId), ['4']);
assert.deepEqual(edits, ['+2', '+3', '+4', '-2', '-3']);
// Web shortcuts: the entry really written by maintenance.py must claim the window Chromium opens.
const written = require('node:child_process').execFileSync('python3', ['-B', '-c', `
import os, runpy, sys, tempfile
from pathlib import Path
from unittest.mock import patch
root = Path(sys.argv[1])
sys.path[:0] = [str(root / "lib"), str(root / "shell/modules/startmenu")]
helper = runpy.run_path(str(root / "shell/modules/startmenu/maintenance.py"))
with tempfile.TemporaryDirectory() as directory, patch.dict(helper["web_app_mutation"].__globals__, {
        "web_app_directory": lambda: Path(directory), "available": lambda path: path == "/usr/bin/chromium"}):
    # The window class check reads the application catalog: never the one of this computer.
    os.environ.update(XDG_DATA_HOME=directory + "/data", XDG_DATA_DIRS=directory + "/system")
    url = "https://web.whatsapp.com"
    assert helper["web_app_mutation"](["create", "--", "WhatsApp", url, "/usr/bin/chromium"]) == 0
    app_id = helper["web_app_id"](url)
    print(app_id)
    print((Path(directory) / app_id).read_text(encoding="utf-8"))
`, path.join(__dirname, '../..')], {encoding: 'utf8', timeout: 10000}).split('\n');
const startupClass = written.find(line => line.startsWith('StartupWMClass='))?.slice('StartupWMClass='.length);
const webApp = {id: written[0], startupClass};
const browser = {id: 'chromium-browser.desktop', startupClass: 'Chromium-browser'};
// Chromium ignores --class for --app windows and derives their app_id from the address and profile.
const webWindow = {id: 20, appId: 'chrome-web.whatsapp.com__-Default'};
assert.equal(model.application(webWindow, [browser, webApp]), webApp);
assert.equal(model.application({appId: 'chromium-browser'}, [browser, webApp]), browser);
const separate = clean(model.items([{id: 19, appId: 'chromium-browser'}, webWindow], [browser, webApp],
    [], 'combined'));
assert.deepEqual(separate.map(item => item.application?.id), [browser.id, webApp.id]);
// Under XWayland the window carries the browser's class and only the middle of that name as instance.
const x11 = (instance, appId = 'Chromium-browser') => ({id: 22, appId, instance});
const webX11 = x11('web.whatsapp.com');
assert.equal(model.application(webX11, [browser, webApp]), webApp);
const normal = x11('chromium-browser');
assert.equal(model.application(normal, [browser, webApp]), browser);
const grouped = clean(model.items([normal, {...webX11, id: 23}], [browser, webApp], [webApp.id], 'combined'));
assert.deepEqual(grouped.map(item => [item.application?.id, item.pinned, item.windows.map(window => window.id)]),
    [[webApp.id, true, [23]], [browser.id, false, [22]]]);
// A path is joined with underscores; the ones at the ends never reach the X11 instance.
const pathApp = {id: 'path.desktop', startupClass: 'chrome-www.xbox.com__play-Default'};
const slashApp = {id: 'slash.desktop', startupClass: 'chrome-example.org__a_b_-Profile_1'};
assert.equal(model.application(x11('www.xbox.com__play'), [browser, webApp, pathApp]), pathApp);
assert.equal(model.application(x11('example.org__a_b', 'Vendor-chrome-beta'), [slashApp]), slashApp);
const braveApp = {id: 'brave.desktop', startupClass: 'brave-web.whatsapp.com__-Default'};
assert.equal(model.application(x11('web.whatsapp.com', 'Brave-browser'), [webApp, braveApp]), braveApp);
assert.equal(model.application(webX11, [browser, braveApp]), browser);
// Another program with that instance is not the web shortcut, and two candidates are not guessed.
assert.equal(model.application(x11('web.whatsapp.com', 'Other'), [browser, webApp]), null);
assert.equal(model.application(webX11, [browser, webApp, {...webApp, id: 'copy.desktop'}]), browser);
// The longest URL keeps its icon through discovery, and no second shortcut may claim the same window.
const [status, discovered] = JSON.parse(require('node:child_process').execFileSync('python3', ['-B', '-c', `
import io, json, os, runpy, sys, tempfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
root = Path(sys.argv[1])
sys.path[:0] = [str(root / "lib"), str(root / "shell/modules/startmenu")]
helper = runpy.run_path(str(root / "shell/modules/startmenu/maintenance.py"))
apps = runpy.run_path(str(root / "shell/modules/startmenu/apps.py"))
with tempfile.TemporaryDirectory() as directory, patch.dict(helper["web_app_mutation"].__globals__, {
        "web_app_directory": lambda: Path(directory) / "applications",
        "available": lambda path: path == "/usr/bin/chromium"}):
    environment = {"HOME": directory, "XDG_DATA_HOME": directory, "XDG_DATA_DIRS": directory + "/none"}
    os.environ.update(environment)
    url = "https://example.org/".ljust(2048, "a")
    create = helper["web_app_mutation"]
    assert create(["create", "--", "Long", url, "/usr/bin/chromium"]) == 0
    with redirect_stdout(io.StringIO()):
        status = create(["create", "--", "Twin", url[:-1] + "A", "/usr/bin/chromium"])
    # Discovery drops entries whose program is missing, and the test host may have no browser.
    for entry in (Path(directory) / "applications").glob("*.desktop"):
        entry.write_text(entry.read_text(encoding="utf-8").replace("Exec=/usr/bin/chromium", "Exec=/usr/bin/true"),
                         encoding="utf-8")
    print(json.dumps([status, apps["discover"](environment)]))
`, path.join(__dirname, '../..')], {encoding: 'utf8', timeout: 10000}));
assert.equal(status, 1);
assert.equal(discovered.length, 1);
const longWindow = {id: 21, appId: `chrome-example.org__${'a'.repeat(2048 - 'https://example.org/'.length)}-Default`};
assert.equal(model.application(longWindow, [browser, ...discovered]), discovered[0]);
assert.equal(model.opensWindow({application: editor, windows: [{id: 1}, {id: 2}]}), true);
assert.equal(model.opensWindow({application: editor, windows: [{id: 1}]}), false);
assert.equal(model.opensWindow({application: null, windows: [{id: 1}, {id: 2}]}), false);
assert.equal(model.opensWindow({window: {id: 1}}), false);

// Task view: windows carry their workspace; numbered first, scratchpad last.
const space = (name, num, id) => ({type: 'workspace', name, num,
    nodes: [{type: 'con', id, app_id: 'app' + id}]});
const spaced = model.windows({type: 'root', nodes: [
    {type: 'output', name: '__i3', nodes: [space('__i3_scratch', -1, 11)]},
    {type: 'output', name: 'DP-1', nodes: [space('10', 10, 12), space('web', -1, 13), space('2', 2, 14)]}]});
assert.deepEqual(clean(spaced.map(window => window.workspace)), ['__i3_scratch', '10', 'web', '2']);
assert.deepEqual(clean(model.workspaceGroups(spaced).map(group => [group.name, group.scratch,
    group.windows.map(window => window.id)])),
[['2', false, [14]], ['10', false, [12]], ['web', false, [13]], ['__i3_scratch', true, [11]]]);
assert.deepEqual(clean(model.workspaceGroups([])), []);

// Hover notice: the application and the titles of the first windows of the entry, plus how many are left.
const same = value => value;
const draft = {title: 'Report draft'}, notes = {title: '<b>Notes</b>'};
const details = (item, clearer = same) => clean(model.details(item, clearer, 2));
assert.deepEqual(details({application: editor, window: draft, windows: [draft, notes]}),
    {lines: ['Editor', '\u2022 Report draft', '\u2022 <b>Notes</b>'], hidden: 0});
assert.deepEqual(details({application: editor, window: draft, windows: [draft, notes, draft, notes, draft]}),
    {lines: ['Editor', '\u2022 Report draft', '\u2022 <b>Notes</b>'], hidden: 3});
assert.deepEqual(details({application: editor, window: draft, windows: [draft]}),
    {lines: ['Editor', 'Report draft'], hidden: 0});
assert.deepEqual(details({application: pinned, window: null, windows: []}), {lines: ['Viewer'], hidden: 0});
assert.deepEqual(details({window: {title: 'Tool', appId: 'Tool'}}), {lines: ['Tool'], hidden: 0});
assert.deepEqual(details({window: {title: '', appId: 'legacy'}}), {lines: ['legacy'], hidden: 0});
// Every third-party line goes through the cleaner the surface gives.
assert.deepEqual(details({application: editor, window: draft}, value => '[' + value + ']').lines,
    ['[Editor]', '[Report draft]']);

// Hidden hover notice: one key per window when independent, one per application when combined.
const keys = (values, grouping) => clean(model.items(values, catalog, [pinned.id], grouping)
    .map(item => model.noticeKey(item, grouping)));
const twins = [{id: 2, appId: 'editor'}, {id: 3, appId: 'editor'}, {id: 6, appId: 'Tool'},
    {id: 8, appId: 'Tool'}, {id: 7}];
const viewerKey = 'app:' + pinned.id;
assert.deepEqual(keys(twins, 'independent'),
    [viewerKey, 'window:2', 'window:3', 'window:6', 'window:8', 'window:7']);
assert.deepEqual(keys(twins, 'combined'), [viewerKey, 'app:editor.desktop', 'id:tool', 'window:7']);
// Another window of the group becoming active keeps its key.
assert.deepEqual(keys(twins.map(window => ({...window, active: window.id === 3 || window.id === 8})), 'combined'),
    keys(twins, 'combined'));

// A menu is as tall as its entries, up to the maximum; without a known screen it has no cap.
const column = height => ({contentHeight: height, implicitBackgroundHeight: 40, topInset: 0, bottomInset: 0,
    topPadding: 2, bottomPadding: 2});
assert.equal(model.menuHeight(column(10), 700), 40);
assert.equal(model.menuHeight(column(300.5), 700), 305);
assert.equal(model.menuHeight(column(2000), 700), 700);
assert.equal(model.menuHeight(column(2000), -40), 2004);

// A menu is as wide as its widest entry, between the style's own width and a maximum.
const list = widths => ({count: widths.length, implicitBackgroundWidth: 200, leftInset: 0, rightInset: 0,
    leftPadding: 1, rightPadding: 1, itemAt: index => ({implicitWidth: widths[index]})});
assert.equal(model.menuWidth(list([120]), 420), 200);
assert.equal(model.menuWidth(list([120, 300.5]), 420), 303);
assert.equal(model.menuWidth(list([900]), 420), 420);

// swayshell's own terminals have a private app_id and no desktop entry: none may show the generic icon,
// even when the icon theme knows none of them.
const load = file => {
    const context = vm.createContext({});
    vm.runInContext(fs.readFileSync(path.join(__dirname, '../../shell/core', file), 'utf8')
        .replace(/^\.pragma library\n/, ''), context);
    return context;
};
const terminals = load('ThemedTerminal.js');
const icons = load('SystemIcons.js');
const packaged = appId => icons.resolve(model.iconNames(appId),
    {base: 'file:///icons/', theme: () => '', themeFirst: true, generic: 'application-x-executable'});
assert.equal(packaged('swayshell-task-manager'), 'file:///icons/btop.svg');
assert.equal(packaged('swayshell-system-information'), 'file:///icons/foot.svg');
assert.deepEqual(clean(model.iconNames('swayshell-system-information')), ['fastfetch', 'foot']);
// 'swayshell-maintenance' without a suffix is the one scripts/install.sh and bootstrap.sh open.
const actions = vm.runInContext('Object.keys(maintenanceTitles)', terminals);
for (const appId of ['swayshell-maintenance', ...actions.map(action => 'swayshell-maintenance-' + action)])
    assert.equal(packaged(appId), 'file:///icons/foot.svg', appId);
// An external module opens its foot window with app_id ai-team: it has no icon of its own either.
assert.equal(packaged('ai-team'), 'file:///icons/foot.svg');
assert.deepEqual(clean(model.iconNames('swayshell-other')), ['swayshell-other', 'swayshell-other']);
// The Windows VM: the RDP client window and the preparation window both show its own icon.
for (const appId of ['swayshell-windows-vm', 'org.swayshell.WindowsVm'])
    assert.equal(packaged(appId), 'file:///icons/swayshell-windows-vm.svg', appId);

// Drag to reorder. Every entry has a key that survives a rebuild of the list.
{
const tool = {id: 'tool.desktop'};
const apps = [editor, pinned, tool];
const open = [{id: 7, appId: 'editor'}, {id: 8, appId: 'other'}, {id: 9, appId: 'editor'}];
const keys = list => clean(list.map(item => item.key));
const combined = model.items(open, apps, [pinned.id, tool.id], 'combined');
assert.deepEqual(keys(combined), ['app:' + pinned.id, 'app:tool.desktop', 'app:editor.desktop', 'id:other']);
assert.deepEqual(clean(combined.map(item => item.slot ?? null)), [pinned.id, tool.id, null, null]);
const loose = model.items(open, apps, [editor.id], 'independent');
assert.deepEqual(keys(loose), ['app:editor.desktop', 'window:8', 'window:9']);
assert.deepEqual(clean(loose.map(item => item.slot ?? null)), [editor.id, null, null]);
assert.deepEqual(keys(model.reorder(combined, 'id:other', 1)),
    ['app:' + pinned.id, 'id:other', 'app:tool.desktop', 'app:editor.desktop']);
assert.deepEqual(keys(model.reorder(combined, 'app:tool.desktop', 99)),
    ['app:' + pinned.id, 'app:editor.desktop', 'id:other', 'app:tool.desktop']);
assert.equal(keys(model.reorder(combined, 'id:other', -5))[0], 'id:other');
assert.equal(model.reorder(combined, 'id:other', 99), null);
assert.equal(model.reorder(combined, 'app:' + pinned.id, -1), null);
assert.equal(model.reorder(combined, 'gone', 0), null);
assert.equal(model.reorder(combined, 'id:other', NaN), null);
assert.equal(model.arrange(combined, []), combined);
const moved = model.reorder(combined, 'id:other', 0);
const order = model.orderKeys(moved);
assert.deepEqual(keys(model.arrange(combined, order)), keys(moved));
assert.deepEqual(clean(model.pinnedOrder(model.reorder(combined, 'app:tool.desktop', 0))), [tool.id, pinned.id]);
// The saved pin order wins over the session order for the pinned entries.
const saved = model.items(open, apps, [tool.id, pinned.id], 'combined');
assert.deepEqual(keys(model.arrange(saved, order)),
    ['id:other', 'app:tool.desktop', 'app:' + pinned.id, 'app:editor.desktop']);
// A new pin joins the pins; a new window goes to the end.
const more = model.items([...open, {id: 10, appId: 'new'}], [...apps, legacy], [pinned.id, tool.id, legacy.id],
    'combined');
assert.deepEqual(keys(model.arrange(more, order)),
    ['id:other', 'app:' + pinned.id, 'app:tool.desktop', 'app:old-editor.desktop', 'app:editor.desktop', 'id:new']);
// An order taken before the catalog loaded still applies, through the window ids.
const unknown = model.items(open.slice(0, 2), [], [], 'combined');
const sorted = model.orderKeys(model.reorder(unknown, 'id:other', 0));
assert.deepEqual(clean(model.arrange(model.items(open.slice(0, 2), apps, [], 'combined'), sorted)
    .map(item => item.window.id)), [8, 7]);
// Closed entries are forgotten: reopened, they go to the end.
const closed = model.items(open.filter(window => window.id !== 8), apps, [pinned.id, tool.id], 'combined');
const pruned = model.pruneOrder(order, closed);
assert.equal(pruned.includes('id:other') || pruned.includes('window:8'), false);
assert.equal(keys(model.arrange(combined, pruned)).at(-1), 'id:other');
assert.equal(model.pruneOrder(order, combined), order);
}
console.log('taskbar model: ok');
