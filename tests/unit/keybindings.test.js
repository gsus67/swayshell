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
const catalogs = ['es', 'en'].map(lang => JSON.parse(fs.readFileSync(
    path.join(__dirname, '../../i18n', lang + '.json'), 'utf8')));
for (const [command, action] of Object.entries(ACTIONS)) {
    assert.equal(keys.shortcutAction(command), action, command);
    for (const catalog of catalogs) {
        assert.equal(typeof catalog['startmenu.shortcut_' + action], 'string', action);
        assert.ok(catalog['startmenu.shortcut_' + action].length > 0, action);
    }
}
assert.equal(keys.typedCombo(' Shift + Super + T '), 'Mod4+Shift+t');
assert.equal(keys.typedCombo('Super+Return'), 'Mod4+Return');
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
