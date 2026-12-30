const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const load = file => {
    const context = vm.createContext({});
    vm.runInContext(fs.readFileSync(path.join(__dirname, '../../shell/core', file), 'utf8'), context);
    return context;
};
const keys = load('SwayKeys.js');
// QML's engine lacks these two, which node has: they would only fail inside the shell.
assert.doesNotMatch(fs.readFileSync(path.join(__dirname, '../../shell/core/SwayKeys.js'), 'utf8'),
    /\.flat(Map)?\(/);
const parse = text => JSON.parse(JSON.stringify(keys.parseConfig(text)));
const combos = text => parse(text).bindings.map(binding => binding.combo);
// Los resultados de keys.* son del realm del vm; deepStrictEqual exige el mismo prototipo, así que se normalizan.
const plain = value => JSON.parse(JSON.stringify(value));

const CONFIG = [
    '# comentario',
    'set $mod Mod4',
    'set $term "foot"',
    'set $menu wofi --show drun',
    'bindsym $mod+Return exec $term',
    'bindsym --locked XF86AudioRaiseVolume exec pactl up',
    'bindsym Shift+$mod+q kill',
    'bindsym $mod+Shift+Left move left',
    'bindcode $mod+24 exec foo',
    'bindsym $mod+d exec \\',
    '  $menu',
    'bar {',
    '    bindsym button4 nop',
    '}',
    'mode "resize" {',
    '    bindsym h resize shrink width 10px',
    '    bindsym Escape mode "default"',
    '}',
    'bindsym $mod+r mode "resize"',
    'unbindsym $mod+Shift+q',
    'bindsym Mod1+Tab focus next'
].join('\n');

// --- Parser ---
{
    const parsed = parse(CONFIG);
    assert.deepEqual(parsed.variables, {mod: 'Mod4', term: 'foot', menu: 'wofi --show drun'});
    assert.deepEqual(parsed.modes, ['default', 'resize']);
    const byCombo = Object.fromEntries(parsed.bindings.map(binding => [binding.mode + ' ' + binding.combo, binding]));
    assert.equal(byCombo['default Mod4+Return'].command, 'exec $term');
    assert.equal(byCombo['default Mod4+d'].command, 'exec $menu', 'continuation lines join');
    assert.ok(byCombo['default XF86AudioRaiseVolume'].flags.includes('--locked'));
    assert.equal(byCombo['default Mod4+Shift+Left'].command, 'move left', 'modifiers are sorted, key kept');
    assert.equal(byCombo['default Mod4+24'].code, true, 'bindcode is marked');
    assert.equal(byCombo['resize h'].command, 'resize shrink width 10px', 'mode bindings keep their mode');
    assert.ok(!('default button4' in byCombo), 'bar blocks are not key modes');
    assert.equal(byCombo['default Mod4+r'].command, 'mode "resize"');
    assert.equal(byCombo['default Mod1+Tab'].command, 'focus next');
    assert.ok(!('default Mod4+Shift+q' in byCombo), 'unbindsym removes the previous binding');
    // Combinations are canonical: order of modifiers and case of single letters do not matter.
    assert.equal(keys.canonicalCombo('Shift+Mod4+Q'), 'Mod4+Shift+q');
    assert.equal(keys.canonicalCombo('Super+Ctrl+Return'), 'Mod4+Control+Return');
    assert.equal(keys.canonicalCombo('Hyper+x'), null);
    assert.equal(keys.canonicalCombo('Mod4+'), null);
    assert.equal(keys.displayCombo('Mod4+Control+q'), 'Super + Ctrl + Q');
}

assert.deepEqual(combos('exec x\nbindsym $mod+x exec y'), [], 'no variable means the combo is invalid');
assert.deepEqual(combos('set $mod Mod4\nbindsym $mod+x exec y\nbindsym'), ['Mod4+x'], 'malformed lines are skipped');
const ACTIONS = {
    'exec --no-startup-id ~/.local/bin/swayshellctl files': 'files',
    'exec --no-startup-id ~/.local/bin/swayshellctl startmenu': 'startmenu',
    'exec --no-startup-id ~/.local/bin/swayshell-keys startmenu': 'startmenu',
    'exec --no-startup-id ~/.local/bin/swayshell-keys files': 'files',
    'exec --no-startup-id ~/.local/bin/swayshell-keys search': 'search',
    'exec --no-startup-id ~/.local/bin/swayshell-keys task-view': 'task_view',
    'exec ~/.local/bin/swayshell-keys play': '',
    'exec --no-startup-id "/opt/local bin/swayshellctl" restart': 'restart',
    "exec '/usr/bin/swayshellctl' appearance theme cielo": 'appearance',
    'exec swayshellctl module validate /tmp/local': 'module',
    'exec swayshellctl list --settings': 'list',
    'exec swayshellctl enable cpu': 'enable',
    'exec swayshellctl disable cpu': 'disable',
    'exec swayshellctl move cpu right': 'move_module',
    'exec swayshellctl bar-layout left right': 'bar_layout',
    'exec swayshellctl eleven-layout apply': 'eleven_layout',
    'exec swayshellctl crystal-layout undo': 'crystal_layout',
    'exec swayshellctl apply --if-missing': 'apply',
    'exec swayshellctl set lang es': 'set',
    'exec swayshellctl doctor': 'doctor',
    'exec swayshellctl exe-saves-startup': 'exe_saves_startup',
    'exec swayshellctl constructor': '',
    'exec --no-startup-id ~/.local/bin/swayshellctl task-manager': 'task_manager',
    'exec --no-startup-id ~/.local/bin/swayshellctl task-view': 'task_view',
    'exec --no-startup-id ~/.local/bin/swayshellctl lock': 'lock',
    'exec quickshell ipc -p ~/.config/swayshell/app/shell/shell.qml call swayshell lock': 'lock',
    'exec qs ipc -p /tmp/shell.qml call swayshell lock': 'lock',
    'exec swaylock -f': 'lock',
    'exec swaynag -t warning -m "Exit?" -B "Yes" "swaymsg exit"': 'exit',
    'splith': 'splith',
    'split h': 'splith',
    'split horizontal': 'splith',
    'splitv': 'splitv',
    'split v': 'splitv',
    'split vertical': 'splitv',
    'split toggle': 'split_toggle',
    'splitt': 'split_toggle',
    'layout stacking': 'layout_stacking',
    'layout tabbed': 'layout_tabbed',
    'layout toggle split': 'layout_toggle_split',
    'layout default': 'layout_default',
    'layout toggle all': 'layout',
    'focus mode_toggle': 'focus_mode_toggle',
    'focus parent': 'focus_parent',
    'focus child': 'focus_child',
    'focus left': 'focus',
    'move scratchpad': 'move_scratchpad',
    'move container to scratchpad': 'move_scratchpad',
    'scratchpad show': 'scratchpad_show',
    'resize shrink width 10px': 'resize',
    'sticky toggle': 'sticky',
    'border pixel 2': 'border',
    'floating enable': 'floating'
};
assert.deepEqual(combos('bindsym Control+Shift+Escape exec ~/.local/bin/swayshellctl task-manager'),
    ['Control+Shift+Escape']);
assert.equal(keys.displayCombo('Control+Shift+Escape'), 'Ctrl + Shift + Escape');
const catalogs = ['es', 'en'].map(lang => JSON.parse(fs.readFileSync(
    path.join(__dirname, '../../i18n', lang + '.json'), 'utf8')));
for (const [command, action] of Object.entries(ACTIONS)) {
    assert.equal(keys.shortcutAction(command), action, command);
    if (!action) continue;
    for (const catalog of catalogs) {
        assert.equal(typeof catalog['startmenu.shortcut_' + action], 'string', action);
        assert.ok(catalog['startmenu.shortcut_' + action].length > 0, action);
    }
}

// The packaged Super shortcuts are one editable row, with a single release
// binding at the new destination and both originals recovered on restore.
{
    const config = fs.readFileSync(path.join(__dirname, '../../config/sway-base.conf'), 'utf8');
    const {bindings, variables} = keys.parseConfig(config);
    const pair = keys.startMenuPair(bindings, variables);
    const menuRows = effective => keys.shortcutRows(effective, pair, variables)
        .filter(row => row.action === 'startmenu');
    // Two Start rows: the Super pair and Super+Space.
    const superRow = effective => menuRows(effective).find(item => item.grouped);
    assert.equal(menuRows(bindings).length, 2);
    let row = superRow(bindings);
    assert.equal(row.superAlone, true);

    const clash = keys.planReassign(bindings, row.binding, 'Mod4+e', pair);
    const existing = keys.planReassign(bindings, bindings.find(binding => binding.combo === 'Mod4+f'), 'Mod4+e');
    const withExisting = keys.applyOverrides(bindings, [existing], pair);
    assert.equal(clash.conflicts.length, 0);
    assert.deepEqual(plain(keys.planReassign(withExisting, row.binding, 'Mod4+e', pair)
        .conflicts.map(binding => binding.command)), ['fullscreen']);

    const plan = keys.planReassign(bindings, row.binding, 'Control+F6', pair);
    const groupOverride = keys.upsertOverride([], plan, pair);
    const rendered = keys.renderOverrides(bindings, groupOverride, pair);
    assert.match(rendered, /^unbindsym --release Super_L$/m);
    assert.match(rendered, /^unbindsym --release Super_R$/m);
    assert.equal(rendered.match(/^bindsym --release Control\+F6 .* startmenu$/gm).length, 1);

    const saved = keys.parseOverrides(rendered);
    const effective = keys.applyOverrides(bindings, saved, pair);
    assert.deepEqual(plain(effective.filter(binding => binding.command.endsWith(' startmenu'))
        .map(binding => binding.combo)), ['Mod4+space', 'Control+F6']);
    row = superRow(effective);
    assert.equal(row.superAlone, false);
    const reset = keys.restoreOverride(saved, row.binding, pair);
    assert.deepEqual(plain(keys.applyOverrides(bindings, reset.overrides, pair)), plain(bindings));
}

// A previously saved edit on either physical Super key still belongs to the
// same row and can be restored or replaced alongside its counterpart.
{
    const config = [
        'bindsym --release Super_L exec swayshellctl startmenu',
        'bindsym --release Super_R exec --no-startup-id ~/.local/bin/swayshellctl startmenu',
        'bindsym --release Mod4+x exec swayshellctl startmenu',
        'mode "resize" {',
        '    bindsym --release Super_L exec swayshellctl startmenu',
        '    bindsym --release Super_R exec swayshellctl startmenu',
        '}',
    ].join('\n');
    const {bindings, variables} = keys.parseConfig(config);
    const pair = keys.startMenuPair(bindings, variables);
    const old = keys.planReassign(bindings, bindings[0], 'F6');
    const oldRight = keys.planReassign(bindings, bindings[1], 'F8');
    const legacy = [old, oldRight];
    const effective = keys.applyOverrides(bindings, legacy, pair);
    const rows = keys.shortcutRows(effective, pair, variables);
    const row = rows.find(item => item.members.length === 2);
    assert.deepEqual(plain(row.members.map(member => member.combo).sort()), ['F6', 'F8']);
    assert.deepEqual(plain(rows.filter(item => item !== row).map(item => item.binding.combo)),
        ['Mod4+x', 'Super_L', 'Super_R']);
    assert.equal(row.superAlone, false);
    assert.deepEqual(plain(keys.restoreOverride(legacy, row.binding, pair).overrides), []);
    const plan = keys.planReassign(effective, row.binding, 'F7', pair);
    const updated = keys.upsertOverride(legacy, plan, pair);
    assert.equal(updated.length, 1);
    assert.match(keys.renderOverrides(bindings, updated, pair), /^bindsym --release F7 exec swayshellctl startmenu$/m);

    // The base config opens Start through swayshell-keys: it is the same Super pair.
    const shipped = keys.parseConfig(config.replace(/swayshellctl/g, 'swayshell-keys'));
    assert.equal(keys.startMenuPair(shipped.bindings, shipped.variables).length, 2);

    const customized = keys.parseConfig(config.replace('Super_R exec --no-startup-id', 'Super_R exec custom'));
    assert.equal(keys.startMenuPair(customized.bindings, customized.variables).length, 0);
}
// Shipped defaults: Start on Super (alone) and Super+Space, Alt+F4 closes beside Super+Shift+Q.
{
    const shipped = keys.parseConfig(fs.readFileSync(
        path.join(__dirname, '../../config/sway-base.conf'), 'utf8'));
    const pair = keys.startMenuPair(shipped.bindings, shipped.variables);
    assert.equal(pair.length, 2);
    const rows = keys.shortcutRows(shipped.bindings, pair, shipped.variables);
    const combos = action => plain(rows.filter(row => row.action === action).map(row => row.binding.combo));
    assert.deepEqual(combos('startmenu'), ['Super_L', 'Mod4+space']);
    assert.deepEqual(combos('kill'), ['Mod4+Shift+q', 'Mod1+F4']);
    assert.deepEqual(combos('focus_mode_toggle'), ['Mod4+Control+space']);
}
assert.equal(keys.typedCombo(' Shift + Super + T '), 'Mod4+Shift+t');
assert.equal(keys.typedCombo('Super+Return'), 'Mod4+Return');
assert.equal(keys.typedCombo('q', ['Mod4']), 'Mod4+q');
assert.equal(keys.typedCombo('Q', ['Mod4', 'Shift']), 'Mod4+Shift+q');
assert.equal(keys.typedCombo('Super + q', ['Mod4']), 'Mod4+q');
assert.equal(keys.typedCombo('Super + Shift + Q', ['Mod4', 'Shift']), 'Mod4+Shift+q');
assert.equal(keys.typedCombo('q', []), 'q');
assert.equal(keys.typedCombo('Ctrl + F6', ['Mod4']), 'Mod4+Control+F6');
assert.equal(keys.typedCombo('Super+', ['Shift']), null);
for (const invalid of ['Super+', 'Hyper+T', 'Super+NotAKey', 'Super+T\nbindsym F2 exec bad', 'Super+T;']) {
    assert.equal(keys.typedCombo(invalid), null, invalid);
}

{
    const originals = keys.parseConfig('bindsym Mod4+x exec one\nbindsym Mod4+t exec two').bindings;
    const first = keys.planReassign(originals, originals[0], 'Mod4+y');
    const afterFirst = keys.applyOverrides(originals, [first]);
    const second = keys.planReassign(afterFirst, afterFirst.find(binding => binding.origin === 'Mod4+t'), 'Mod4+x');
    const reassigned = keys.applyOverrides(originals, [first, second]);
    const reset = keys.restoreOverride([first, second], reassigned.find(binding => binding.origin === 'Mod4+x'));
    assert.deepEqual(plain(reset.conflicts.map(item => item.command)), ['exec two']);
    assert.deepEqual(plain(keys.applyOverrides(originals, reset.overrides)), plain(originals));
}

// --- Planning and conflicts ---
const base = keys.parseConfig(CONFIG).bindings;
const enter = base.find(binding => binding.combo === 'Mod4+Return');
assert.deepEqual(JSON.parse(JSON.stringify(keys.planReassign(base, enter, 'Mod4+Shift+q'))).conflicts, []);
assert.equal(keys.planReassign(base, enter, 'Mod4+Return').error, 'same');
assert.equal(keys.planReassign(base, enter, 'Hyper+x').error, 'invalid');
assert.equal(keys.planReassign(base, base.find(binding => binding.code), 'Mod4+z').error, 'code');
const clash = keys.planReassign(base, enter, 'Mod4+d');
assert.equal(clash.ok, true);
assert.equal(clash.conflicts.length, 1, 'warns when the new combination is already used in the mode');
assert.equal(clash.conflicts[0].command, 'exec $menu');
assert.equal(keys.planReassign(base, enter, 'Mod4+h').conflicts.length, 0, 'other modes do not conflict');

// --- Overrides: apply, render and parse back ---
const plan = {mode: 'default', from: 'Mod4+Return', to: 'Mod4+t', command: 'exec $term', flags: []};
const overrides = keys.upsertOverride([], plan);
assert.deepEqual(JSON.parse(JSON.stringify(overrides)), [plan]);
const applied = JSON.parse(JSON.stringify(keys.applyOverrides(base, overrides)));
assert.ok(applied.some(binding => binding.combo === 'Mod4+t' && binding.origin === 'Mod4+Return'));
assert.ok(!applied.some(binding => binding.combo === 'Mod4+Return'));

const rendered = keys.renderOverrides(base, overrides);
assert.match(rendered, /^# Generado por swayshell/m);
assert.match(rendered, /^unbindsym Mod4\+Return$/m);
assert.match(rendered, /^bindsym Mod4\+t exec \$term$/m);
// parseOverrides devuelve arrays del realm del vm; se normaliza para comparar solo los datos.
assert.deepEqual(plain(keys.parseOverrides(rendered)), plain(overrides), 'the file keeps its own overrides');

// Reassigning a combination already in use replaces the other binding only after confirmation.
const conflictOverrides = keys.upsertOverride([], clash);
const conflictText = keys.renderOverrides(base, conflictOverrides);
assert.match(conflictText, /^unbindsym Mod4\+d$/m, 'the replaced binding is unbound first');
assert.match(conflictText, /^unbindsym Mod4\+Return$/m);
assert.match(conflictText, /^bindsym Mod4\+d exec \$term$/m);
const effective = keys.applyOverrides(base, conflictOverrides).map(binding => binding.combo);
assert.equal(effective.filter(combo => combo === 'Mod4+d').length, 1);

// User bindings can replace defaults from earlier includes. Press and release remain distinct.
const variants = keys.parseConfig([
    'bindsym Mod4+a exec default', 'bindsym --no-repeat Mod4+a exec custom',
    'bindsym --release Mod4+a exec on-release', 'bindsym Mod4+b exec other',
    'bindsym Mod4+c exec unused', 'bindsym --release Mod4+c exec kept', 'unbindsym Mod4+c',
].join('\n')).bindings;
assert.deepEqual(plain(variants.map(item => item.command)), ['exec custom', 'exec on-release', 'exec other', 'exec kept']);
const release = variants.find(item => item.command === 'exec on-release');
const moved = keys.upsertOverride([], keys.planReassign(variants, release, 'Mod4+b'));
assert.match(keys.renderOverrides(variants, moved), /^unbindsym --release Mod4\+a$/m);
assert.match(keys.renderOverrides(variants, moved), /^bindsym --release Mod4\+b exec on-release$/m);
assert.ok(keys.applyOverrides(variants, moved).some(item => item.combo === 'Mod4+a' && item.command === 'exec custom'));
const replaceBoth = keys.upsertOverride([], keys.planReassign(variants, variants[2], 'Mod4+a'));
assert.match(keys.renderOverrides(variants, replaceBoth), /^unbindsym --no-repeat Mod4\+a$/m);
assert.match(keys.renderOverrides(variants, replaceBoth), /^unbindsym --release Mod4\+a$/m);

// Unbinds only refer to combinations that Sway has at that point.
const reverted = keys.upsertOverride(overrides, Object.assign({}, plan, {to: 'Mod4+Return'}));
assert.deepEqual(plain(reverted), [], 'going back to the original combination removes the override');
assert.doesNotMatch(keys.renderOverrides(base, reverted), /^unbindsym/m);

// Modes wrap the statements in their own block.
const modePlan = keys.planReassign(base, base.find(binding => binding.mode === 'resize'), 'Mod4+j');
const modeText = keys.renderOverrides(base, keys.upsertOverride([], modePlan));
assert.match(modeText, /^mode "resize" \{$/m);
assert.match(modeText, /^    unbindsym h$/m);

// Invalid override data in the file is ignored, not executed.
assert.deepEqual(plain(keys.parseOverrides('# swayshell-overrides: not json')), []);
assert.deepEqual(plain(keys.parseOverrides('# swayshell-overrides: [{"mode":"default","from":"Mod4+x","to":"Mod4+y","command":"exec a\\nexec b","flags":[]}]')), []);
assert.deepEqual(plain(keys.parseOverrides('# swayshell-overrides: [{"mode":"default","from":"Mod4+x","to":"Mod4+y","command":"exec a","flags":["--bad flag"]}]')), []);

// The editor accepts a loose key and independently toggled modifiers.
const modifiers = keys.toggleModifier(keys.toggleModifier([], 'Shift'), 'Mod4');
assert.deepEqual(plain(modifiers), ['Shift', 'Mod4'], 'selection order is retained for undo');
assert.equal(keys.editedCombo(modifiers, keys.keyFromQt(0x54)), 'Mod4+Shift+t');
assert.equal(keys.editedCombo(modifiers, ''), null, 'a key is required to confirm');
assert.equal(keys.displayDraft(modifiers, ''), 'Super + Shift');
assert.deepEqual(plain(keys.toggleModifier(modifiers, 'Shift')), ['Mod4']);
assert.equal(keys.modifierFromQt(0x01000022), 'Mod4');
assert.equal(keys.modifierFromQt(0x01000020), 'Shift');
assert.equal(keys.modifierFromQt(0x01000021), 'Control');
assert.equal(keys.modifierFromQt(0x01000023), 'Mod1');

// --- Captura robusta: Super suelto→q y Super+q mantenidos dan Mod4+q ---
assert.equal(keys.modifierFromQt(0x01000053), 'Mod4', 'Qt.Key_Super_L is Super');
assert.equal(keys.modifierFromQt(0x01000054), 'Mod4', 'Qt.Key_Super_R is Super');
assert.equal(keys.modifierFromQt(0x01000110), null, 'touchpad toggle is not Alt');
assert.equal(keys.modifierFromQt(0x01001103), null, 'AltGr is not Alt');
assert.deepEqual(plain(keys.modifiersFromQt(0x40000000 | 0x08000000)), [], 'AltGr does not add Alt');
assert.equal(keys.modifierFromQt(0x51), null, 'a letter is not a modifier');
assert.deepEqual(plain(keys.modifiersFromQt(0x10000000)), ['Mod4'], 'Qt.MetaModifier is Super');
assert.deepEqual(plain(keys.modifiersFromQt(0x04000000 | 0x02000000)), ['Control', 'Shift'], 'flags keep editor order');
assert.deepEqual(plain(keys.modifiersFromQt(0)), [], 'no flags, no modifiers');

// Super suelto: se alterna al soltarlo y la siguiente tecla lo conserva.
const tapSuper = keys.mergeModifiers([], [keys.modifierFromQt(0x01000053)]);
assert.deepEqual(plain(tapSuper), ['Mod4'], 'releasing Super adds it');
assert.equal(keys.editedCombo(keys.mergeModifiers(tapSuper, keys.modifiersFromQt(0)), keys.keyFromQt(0x51)),
    'Mod4+q', 'Super tapped before q was lost');

// Super+q mantenidos a la vez: Super_R sigue pulsado cuando llega q, sin flags.
const heldSuper = keys.mergeModifiers([], [keys.modifierFromQt(0x01000054)], keys.modifiersFromQt(0));
assert.equal(keys.editedCombo(heldSuper, keys.keyFromQt(0x51)), 'Mod4+q', 'held Super was lost');

// Con flags de Qt el resultado es el mismo y los modificadores previos no se borran.
assert.equal(keys.editedCombo(keys.mergeModifiers([], keys.modifiersFromQt(0x10000000)), keys.keyFromQt(0x51)),
    'Mod4+q', 'Super from Qt flags was lost');
assert.deepEqual(plain(keys.mergeModifiers(tapSuper, keys.modifiersFromQt(0x10000000), ['Mod4'])), ['Mod4'],
    'the union never drops or duplicates captured modifiers');
const combined = keys.mergeModifiers(tapSuper, ['Shift'], keys.modifiersFromQt(0x04000000));
assert.equal(keys.editedCombo(combined, keys.keyFromQt(0x57)), 'Mod4+Control+Shift+w',
    'changing the key keeps the previous modifiers');
assert.equal(keys.editedCombo(combined, keys.keyFromQt(0x54)), 'Mod4+Control+Shift+t',
    'a second key replaces only the key');
assert.equal(keys.keyFromQt(0x01000004), null, 'Return confirms and never replaces the draft key');
assert.equal(keys.keyFromQt(0x01000000), null, 'Escape cancels');
assert.equal(keys.keyFromQt(0x01000002), null, 'Shift+Tab is a chord');
assert.equal(keys.keyFromQt(0x01000001), 'Tab');
assert.equal(keys.keyFromQt(0x01000030), 'F1');
assert.equal(keys.keyFromQt(0x2c), 'comma');
assert.equal(keys.keyFromQt(0x01100070), null);
assert.equal(keys.planReassign(base, enter, keys.editedCombo(['Mod4'], keys.keyFromQt(0x44))).conflicts.length, 1);

for (const mode of ['', 'resize"\nexec a', 'resize\\name', 'resize;exec a', 'resize $mod', 'resize\u0000']) {
    const text = '# swayshell-overrides: ' + JSON.stringify([{...plan, mode}]);
    assert.deepEqual(plain(keys.parseOverrides(text)), [], 'unsafe mode is refused');
}
assert.deepEqual(plain(keys.parseOverrides('# swayshell-overrides: ' +
    JSON.stringify([{...plan, mode: 'Cambiar tamaño'}]))).map(item => item.mode), ['Cambiar tamaño']);
assert.equal(keys.canonicalCombo('x\nexec a'), null);

// A migrated swap: the toggle waits on a free combination, and a rolled back base accepts the file.
const move = (from, to, command) => ({mode: 'default', from, to, command, flags: []});
const swapBase = keys.parseConfig(
    'bindsym Mod4+g exec mine\nbindsym Mod4+Control+space focus mode_toggle').bindings;
const swap = [move('Mod4+Control+space', 'Mod4+Control+Mod3+F35', 'focus mode_toggle'),
    move('Mod4+g', 'Mod4+Control+space', 'exec mine'),
    move('Mod4+Control+space', 'Mod4+g', 'focus mode_toggle')];
const swapped = keys.applyOverrides(swapBase, swap);
assert.deepEqual(plain(swapped).map(binding => [binding.combo, binding.command]).sort(),
    [['Mod4+Control+space', 'exec mine'], ['Mod4+g', 'focus mode_toggle']]);
swapped.forEach(binding => assert.deepEqual(plain(keys.restoreOverride(swap, binding).overrides), [],
    'restoring either side of the swap leaves nothing parked'));
const swapText = keys.renderOverrides(swapBase, swap);
assert.deepEqual(plain(keys.parseOverrides(swapText)), swap);
assert.match(swapText, /^bindsym --no-warn Mod4\+Control\+space nop\nunbindsym Mod4\+Control\+space$/m);
const bound = new Set(['Mod4+g', 'Mod4+space']); // the previous base
swapText.split('\n').forEach(line => {
    const [action, combo] = line.split(' ').filter(word => !word.startsWith('--'));
    if (action === 'bindsym') bound.add(combo);
    if (action === 'unbindsym') assert.ok(bound.delete(combo), line);
});

// A moved toggle whose new default is taken: no base binding holds it, only its override does.
const takenBase = keys.parseConfig(
    'bindsym Mod4+space exec swayshell-keys startmenu\nbindsym Mod4+Control+space exec mine').bindings;
const kept = {...move('Mod4+Control+Mod3+F34', 'Mod4+t', 'focus mode_toggle'), added: true};
const keptText = keys.renderOverrides(takenBase, [kept]);
assert.deepEqual(plain(keys.parseOverrides(keptText)), [kept]);
assert.equal(keptText.split('\n').slice(2).join('\n'), 'bindsym Mod4+t focus mode_toggle\n');
const comboCommands = list => plain(list).map(binding => [binding.combo, binding.command]).sort();
const shown = keys.applyOverrides(takenBase, [kept]);
assert.deepEqual(comboCommands(shown), [['Mod4+Control+space', 'exec mine'],
    ['Mod4+space', 'exec swayshell-keys startmenu'], ['Mod4+t', 'focus mode_toggle']]);
const toggleRow = shown.find(binding => binding.combo === 'Mod4+t');
assert.equal(keys.restoreOverride([kept], toggleRow), null, 'there is no default to go back to');
const again = keys.upsertOverride([kept], keys.planReassign(shown, toggleRow, 'Mod4+y'));
assert.deepEqual(plain(again), [{...kept, to: 'Mod4+y'}]);
assert.match(keys.renderOverrides(takenBase, again), /^bindsym Mod4\+y focus mode_toggle$/m);
// Reassigning Start neither claims the toggle nor drops it.
const startRow = shown.find(binding => binding.combo === 'Mod4+space');
const startMoved = keys.upsertOverride([kept], keys.planReassign(shown, startRow, 'Mod4+u'));
assert.deepEqual(comboCommands(keys.applyOverrides(takenBase, startMoved)), [
    ['Mod4+Control+space', 'exec mine'], ['Mod4+t', 'focus mode_toggle'],
    ['Mod4+u', 'exec swayshell-keys startmenu']]);
