// Capa pura de atajos de Sway: parser de `swaymsg -t get_config`, combinaciones
// canónicas, captura desde Qt y generación de keybindings.conf. Sin efectos.
// Las funciones son globales para poder cargarse en QML y en el test de node.

var SWAY_MODS = {
    mod4: "Mod4", super: "Mod4", logo: "Mod4", win: "Mod4",
    mod1: "Mod1", alt: "Mod1", control: "Control", ctrl: "Control",
    shift: "Shift", mod3: "Mod3", mod5: "Mod5"
};
var SWAY_MOD_ORDER = ["Mod4", "Control", "Mod1", "Shift", "Mod3", "Mod5"];
var SWAY_DISPLAY_MODS = {Mod4: "Super", Control: "Ctrl", Mod1: "Alt"};
var SWAY_OVERRIDES_TAG = "# swayshell-overrides: ";
var SWAY_FILE_HEADER = "# Generado por swayshell (módulo about). Se regenera al reasignar atajos; no lo edites a mano.";
var SWAY_EDITOR_MODS = ["Mod4", "Control", "Mod1", "Shift"];
// Defaults that a rolled back version does not bind: removing one needs a binding to remove.
var SWAY_NEW_DEFAULTS = ["Mod4+Control+space", "Mod1+F4"];
var SWAY_BINDING_FLAGS = ["--release", "--locked", "--inhibited", "--whole-window", "--border", "--exclude-titlebar"];
var SWAYSHELL_ACTIONS = {
    list: "list", enable: "enable", disable: "disable", move: "move_module", "bar-layout": "bar_layout",
    "eleven-layout": "eleven_layout", "crystal-layout": "crystal_layout", apply: "apply", set: "set", appearance: "appearance", doctor: "doctor", restart: "restart",
    files: "files", "task-manager": "task_manager", startmenu: "startmenu", search: "search",
    "task-view": "task_view",
    "exe-saves-startup": "exe_saves_startup", lock: "lock", module: "module"
};
// Qt::Key values that map to keysym names; letters and digits are handled by range.
var SWAY_QT_KEYS = {
    0x01000001: "Tab", 0x01000003: "BackSpace", 0x01000006: "Insert", 0x01000007: "Delete", 0x01000008: "Pause",
    0x01000009: "Print", 0x01000010: "Home", 0x01000011: "End", 0x01000012: "Left",
    0x01000013: "Up", 0x01000014: "Right", 0x01000015: "Down", 0x01000016: "Prior",
    0x01000017: "Next", 0x20: "space", 0x27: "apostrophe", 0x2c: "comma", 0x2d: "minus",
    0x2e: "period", 0x2f: "slash", 0x3b: "semicolon", 0x3d: "equal", 0x5b: "bracketleft",
    0x5c: "backslash", 0x5d: "bracketright", 0x60: "grave"
};

function swayUnquote(value) {
    const text = String(value).trim();
    const quote = text.charAt(0);
    return (quote === "\"" || quote === "'") && text.length >= 2 && text.charAt(text.length - 1) === quote
        ? text.slice(1, -1) : text;
}

// Sway continúa una línea que termina en barra invertida y omite comentarios de línea.
function swayLogicalLines(text) {
    const result = [];
    let pending = null;
    let startLine = 0;
    String(text).split(/\r?\n/).forEach((raw, index) => {
        if (pending === null) {
            pending = "";
            startLine = index + 1;
        }
        if (raw.endsWith("\\")) {
            pending += raw.slice(0, -1).trim() + " ";
            return;
        }
        result.push({text: pending + raw.trim(), line: startLine});
        pending = null;
    });
    return result;
}

function swayExpand(text, variables) {
    return String(text).replace(/\$([A-Za-z_][A-Za-z0-9_]*)/g, (match, name) =>
        Object.prototype.hasOwnProperty.call(variables, name) ? variables[name] : match);
}

// Devuelve "Mod4+Shift+q" o null si la combinación no es válida. Las letras se comparan en minúscula.
function canonicalCombo(raw) {
    const parts = String(raw).split("+");
    const key = parts.pop();
    if (!/^[A-Za-z0-9_]+$/.test(key || "")) return null;
    const mods = [];
    for (const part of parts) {
        const lower = part.toLowerCase();
        const mod = Object.prototype.hasOwnProperty.call(SWAY_MODS, lower) ? SWAY_MODS[lower] : null;
        if (!mod) return null;
        if (!mods.includes(mod)) mods.push(mod);
    }
    mods.sort((a, b) => SWAY_MOD_ORDER.indexOf(a) - SWAY_MOD_ORDER.indexOf(b));
    const name = /^[a-zA-Z]$/.test(key) ? key.toLowerCase() : key;
    return mods.concat([name]).join("+");
}

function displayCombo(combo) {
    const parts = String(combo).split("+");
    const key = parts.pop();
    const shown = parts.map(part => SWAY_DISPLAY_MODS[part] || part);
    return shown.concat([/^[a-z]$/.test(key) ? key.toUpperCase() : key]).join(" + ");
}

function parseBinding(text) {
    const head = /^(unbindsym|unbindcode|bindsym|bindcode)\s+(.*)$/.exec(text);
    if (!head) return null;
    let rest = head[2];
    const flags = [];
    const flagPattern = /^(--[a-z-]+(?:=\S+)?)\s+(.*)$/;
    let flag = flagPattern.exec(rest);
    while (flag) {
        flags.push(flag[1]);
        rest = flag[2];
        flag = flagPattern.exec(rest);
    }
    const combo = /^(\S+)(?:\s+(.+))?$/.exec(rest);
    if (!combo) return null;
    const removing = head[1].startsWith("unbind");
    const command = (combo[2] || "").trim();
    return removing || command ? {code: head[1].endsWith("code"), flags, raw: combo[1], command, removing} : null;
}

function sameBindingFlags(a, b) {
    return SWAY_BINDING_FLAGS.every(flag => a.includes(flag) === b.includes(flag))
        && a.find(flag => flag.startsWith("--input-device=")) === b.find(flag => flag.startsWith("--input-device="));
}

function matchesOrigin(binding, override) {
    return !binding.code && binding.mode === override.mode && binding.origin === override.from
        && !binding.added === !override.added && sameBindingFlags(binding.flags, override.flags);
}

// An added override has no base binding: it is its own source.
function addedBinding(override) {
    return {mode: override.mode, combo: override.to, origin: override.from, command: override.command,
        flags: override.flags, code: false, added: true};
}

// Devuelve {variables, bindings, modes}. Cada binding: {mode, combo, origin, command, flags, code, line}.
function parseConfig(text) {
    const variables = {};
    const bindings = [];
    const blocks = [];
    const currentMode = () => blocks.reduce((mode, block) => block.mode !== undefined ? block.mode : mode, "default");
    swayLogicalLines(text).forEach(entry => {
        const line = entry.text;
        if (line === "" || line.startsWith("#")) return;
        if (line === "}") {
            blocks.pop();
            return;
        }
        const modeBlock = /^mode\s+(?:--pango_markup\s+)?(.+?)\s*\{$/.exec(line);
        if (modeBlock) {
            blocks.push({mode: swayUnquote(modeBlock[1])});
            return;
        }
        if (line.endsWith("{")) {
            blocks.push({});
            return;
        }
        const inner = blocks[blocks.length - 1];
        // Bindings inside bar {} (mouse buttons) are not keyboard shortcuts.
        if (inner && inner.mode === undefined) return;
        const setting = /^set\s+\$([A-Za-z_][A-Za-z0-9_]*)\s+(.+)$/.exec(line);
        if (setting) {
            variables[setting[1]] = swayExpand(swayUnquote(setting[2]), variables);
            return;
        }
        const binding = parseBinding(line);
        if (!binding) return;
        const combo = canonicalCombo(swayExpand(binding.raw, variables));
        if (!combo) return;
        const mode = currentMode();
        const previous = bindings.findIndex(other => other.mode === mode && other.combo === combo
            && other.code === binding.code && sameBindingFlags(other.flags, binding.flags));
        if (previous >= 0) bindings.splice(previous, 1);
        if (!binding.removing)
            bindings.push({mode, combo, origin: combo, command: binding.command,
                flags: binding.flags, code: binding.code, line: entry.line});
    });
    const modes = [];
    bindings.forEach(binding => { if (!modes.includes(binding.mode)) modes.push(binding.mode); });
    return {variables, bindings, modes};
}

function bindingTitle(binding, variables) {
    return swayExpand(binding.command, variables || {});
}

function swayshellCommand(command) {
    // swayshell-keys opens the panels without Python; its other actions are not swayshell commands.
    return /^exec\s+(?:--no-startup-id\s+)?(?:"(?:[^"]*\/)?swayshellctl"|'(?:[^']*\/)?swayshellctl'|(?:[^\s"']*\/)?swayshellctl)\s+([\w-]+)(?:\s+(.*))?$/.exec(command)
        || /^exec\s+(?:--no-startup-id\s+)?(?:[^\s"']*\/)?swayshell-keys\s+(startmenu|files|search|task-view)(?:\s+(.*))?$/.exec(command);
}

function shortcutAction(expanded) {
    const text = String(expanded || "").trim();
    const swayshell = swayshellCommand(text);
    if (swayshell)
        return Object.prototype.hasOwnProperty.call(SWAYSHELL_ACTIONS, swayshell[1])
            ? SWAYSHELL_ACTIONS[swayshell[1]] : "";
    const exec = /^exec\s+(?:--no-startup-id\s+)?(?:["']?(?:[^\s"']*\/))?([^\s"']+)/.exec(text);
    if (exec) {
        if ((exec[1] === "quickshell" || exec[1] === "qs")
                && /\bipc\b.*\bcall\s+swayshell\s+lock(?:\s|$)/.test(text.slice(exec[0].length)))
            return "lock";
        if (exec[1] === "swaynag" && /\bexit\b/.test(text))
            return "exit";
        return ({
            foot: "terminal", footclient: "terminal", alacritty: "terminal", kitty: "terminal",
            wezterm: "terminal", "xdg-terminal-exec": "terminal", ghostty: "terminal",
            thunar: "files", nautilus: "files", dolphin: "files", pcmanfm: "files",
            firefox: "browser", chromium: "browser", "google-chrome-stable": "browser", brave: "browser",
            wofi: "launcher", fuzzel: "launcher", bemenu: "launcher", "bemenu-run": "launcher",
            rofi: "launcher", dmenu: "launcher", dmenu_run: "launcher", tofi: "launcher",
            swaylock: "lock", grim: "screenshot", grimshot: "screenshot"
        })[exec[1]] || "";
    }
    if (/^workspace\s/.test(text)) return "workspace";
    if (/^move\s+(?:container\s+)?to\s+workspace\s/.test(text)) return "move_workspace";
    if (/^move\s+(?:container\s+to\s+)?scratchpad$/.test(text)) return "move_scratchpad";
    if (/^scratchpad\s+show$/.test(text)) return "scratchpad_show";
    if (/^focus\s+mode_toggle$/.test(text)) return "focus_mode_toggle";
    if (/^focus\s+parent$/.test(text)) return "focus_parent";
    if (/^focus\s+child$/.test(text)) return "focus_child";
    if (/^focus\s/.test(text)) return "focus";
    if (/^move\s/.test(text)) return "move";
    if (/^fullscreen(?:\s|$)/.test(text)) return "fullscreen";
    if (/^floating(?:\s|$)/.test(text)) return "floating";
    if (/^(?:splith|split\s+(?:h|horizontal))$/.test(text)) return "splith";
    if (/^(?:splitv|split\s+(?:v|vertical))$/.test(text)) return "splitv";
    if (/^(?:splitt|split\s+toggle)$/.test(text)) return "split_toggle";
    if (/^layout\s+stacking$/.test(text)) return "layout_stacking";
    if (/^layout\s+tabbed$/.test(text)) return "layout_tabbed";
    if (/^layout\s+toggle\s+split$/.test(text)) return "layout_toggle_split";
    if (/^layout\s+default$/.test(text)) return "layout_default";
    if (/^layout\s/.test(text)) return "layout";
    if (/^resize\s/.test(text)) return "resize";
    if (/^sticky(?:\s|$)/.test(text)) return "sticky";
    if (/^border(?:\s|$)/.test(text)) return "border";
    if (/^mode\s/.test(text)) return "mode";
    return /^(kill|reload|exit)$/.test(text) ? text : "";
}

function startMenuPair(bindings, variables) {
    const pair = ["Super_L", "Super_R"].map(origin => bindings.find(binding => {
        if (binding.code || binding.mode !== "default" || binding.origin !== origin
                || binding.flags.length !== 1 || binding.flags[0] !== "--release")
            return false;
        const command = swayshellCommand(bindingTitle(binding, variables));
        return command && command[1] === "startmenu" && command[2] === undefined;
    }));
    return pair.every(Boolean) ? pair : [];
}

function inStartMenuPair(binding, pair) {
    return pair.some(source => binding.origin === source.origin && binding.mode === source.mode
        && !binding.code && sameBindingFlags(binding.flags, source.flags));
}

function shortcutRows(bindings, pair, variables) {
    const members = bindings.filter(binding => inStartMenuPair(binding, pair));
    const rows = [];
    bindings.forEach((binding, index) => {
        if (members.includes(binding)) {
            if (binding === members[0])
                rows.push({binding, index, members, action: "startmenu", grouped: true,
                    superAlone: members.length === 2 && members.every(member => member.combo === member.origin)});
        } else {
            rows.push({binding, index, members: [binding], action: shortcutAction(bindingTitle(binding, variables))});
        }
    });
    return rows;
}

function affectsBinding(override, binding, pair) {
    return override.superPair ? inStartMenuPair(binding, pair) : matchesOrigin(binding, override);
}

// Modo y combinación no vacíos; no se pueden reasignar bindcode ni bindings sin combinación.
function planReassign(bindings, binding, to, pair = []) {
    if (!binding) return {ok: false, error: "missing"};
    if (binding.code || !validMode(binding.mode)) return {ok: false, error: "code"};
    const combo = canonicalCombo(to);
    if (!combo) return {ok: false, error: "invalid"};
    const grouped = inStartMenuPair(binding, pair);
    const sources = grouped ? bindings.filter(other => inStartMenuPair(other, pair)) : [binding];
    if (sources.length === 1 && combo === binding.combo) return {ok: false, error: "same"};
    if (grouped && pair.some(source => source.origin === combo)) return {ok: false, error: "invalid"};
    const conflicts = bindings.filter(other => !other.code && other.mode === binding.mode && other.combo === combo
        && !sources.includes(other));
    const source = grouped ? pair[0] : binding;
    const plan = {ok: true, mode: source.mode, from: source.origin, to: combo, command: source.command,
        flags: source.flags, conflicts};
    if (grouped) plan.superPair = true;
    if (source.added) plan.added = true;
    return plan;
}

// Aplica las reasignaciones en orden sobre la lista base; devuelve los bindings efectivos.
function applyOverrides(bindings, overrides, pair = []) {
    let state = bindings.map(binding => Object.assign({}, binding));
    overrides.forEach(override => {
        const sources = state.filter(binding => affectsBinding(override, binding, pair));
        if (sources.length === 0 && !override.added) return;
        state = state.filter(binding => !sources.includes(binding)
            && !(!binding.code && binding.mode === override.mode && binding.combo === override.to));
        const source = override.superPair ? pair[0] : sources[0] || addedBinding(override);
        state.push(Object.assign({}, source, {combo: override.to}));
    });
    return state;
}

function upsertOverride(overrides, plan, pair = []) {
    const kept = overrides.filter(item => {
        if (plan.superPair) return !pair.some(source => affectsBinding(item, source, pair));
        return !(item.mode === plan.mode && item.from === plan.from && sameBindingFlags(item.flags, plan.flags));
    });
    if (plan.to === plan.from) return kept;
    const override = {mode: plan.mode, from: plan.from, to: plan.to, command: plan.command, flags: plan.flags};
    if (plan.superPair) override.superPair = true;
    if (plan.added) override.added = true;
    return kept.concat([override]);
}

function statement(flags, action, combo, command) {
    return [action].concat(flags, [combo], command ? [command] : []).join(" ");
}

// Genera el texto de keybindings.conf: simula Sway sobre la base para que cada unbindsym
// solo quite combinaciones que existen en ese momento (si no, Sway rechaza la recarga).
function renderOverrides(bindings, overrides, pair = []) {
    let state = bindings.map(binding => Object.assign({}, binding));
    const body = [];
    overrides.forEach(override => {
        const sources = state.filter(binding => affectsBinding(override, binding, pair));
        if (sources.length === 0 && !override.added) return;
        const source = override.superPair ? pair[0] : sources[0] || addedBinding(override);
        const replaced = state.filter(binding => !binding.code && binding.mode === override.mode && binding.combo === override.to
            && !sources.includes(binding));
        state = state.filter(binding => !sources.includes(binding));
        // QML's engine has no Array.prototype.flatMap (node does).
        const lines = [];
        const unbind = (flags, combo) => {
            if (override.mode === "default" && SWAY_NEW_DEFAULTS.includes(combo))
                lines.push(statement(["--no-warn"].concat(flags), "bindsym", combo, "nop"));
            lines.push(statement(flags, "unbindsym", combo));
        };
        sources.forEach(binding => unbind(binding.flags, binding.combo));
        replaced.forEach(binding => unbind(binding.flags, override.to));
        state = state.filter(binding => !replaced.includes(binding));
        lines.push(statement(override.flags, "bindsym", override.to, override.superPair ? source.command : override.command));
        state.push(Object.assign({}, source, {combo: override.to}));
        if (override.mode === "default") body.push(...lines);
        else body.push("mode \"" + override.mode + "\" {", ...lines.map(line => "    " + line), "}");
    });
    return [SWAY_FILE_HEADER, SWAY_OVERRIDES_TAG + JSON.stringify(overrides), ...body].join("\n") + "\n";
}

function validMode(mode) {
    return typeof mode === "string" && mode.length > 0 && mode === mode.trim()
        && !/["\\${};#\x00-\x1f\x7f\u2028\u2029]/.test(mode);
}

// Lee las reasignaciones de un keybindings.conf generado. Un archivo no válido se ignora.
function parseOverrides(text) {
    const line = String(text).split("\n").find(item => item.startsWith(SWAY_OVERRIDES_TAG));
    if (!line) return [];
    let data;
    try {
        data = JSON.parse(line.slice(SWAY_OVERRIDES_TAG.length));
    } catch (error) {
        return [];
    }
    if (!Array.isArray(data)) return [];
    const valid = data.every(item => item && validMode(item.mode) && typeof item.command === "string"
        && !/[\r\n]/.test(item.command) && typeof item.from === "string" && canonicalCombo(item.from) === item.from
        && typeof item.to === "string" && canonicalCombo(item.to) === item.to && Array.isArray(item.flags)
        && item.flags.every(flag => /^--[a-z-]+$/.test(flag))
        && (item.superPair === undefined || (item.superPair === true && item.mode === "default"
            && item.from === "Super_L" && item.flags.length === 1 && item.flags[0] === "--release"))
        && (item.added === undefined || (item.added === true && item.superPair === undefined)));
    return valid ? data : [];
}

// Qt::KeyboardModifier flags that map to Sway modifiers (Qt::MetaModifier is Super).
var QT_MODIFIER_BITS = {Mod4: 0x10000000, Control: 0x04000000, Mod1: 0x08000000, Shift: 0x02000000};
// Qt::GroupSwitchModifier marks AltGr (Qt::Key_AltGr = 0x01001103), the level-3
// shift: it is not Mod1, so the Alt flag that travels with it is not a modifier.
var QT_GROUP_SWITCH = 0x40000000;
// Qt::Key values of the modifier keys themselves. Super arrives as Key_Meta or
// Key_Super_L/R. Qt::Key_TouchpadToggle (0x01000110) and AltGr are not modifiers.
var QT_MODIFIER_KEYS = {0x01000020: "Shift", 0x01000021: "Control", 0x01000022: "Mod4",
    0x01000023: "Mod1", 0x01000053: "Mod4", 0x01000054: "Mod4"};

function modifierFromQt(key) {
    return Object.prototype.hasOwnProperty.call(QT_MODIFIER_KEYS, key) ? QT_MODIFIER_KEYS[key] : null;
}

// Sway modifiers held in a Qt key event, in editor order. AltGr is not a modifier:
// with Qt::GroupSwitchModifier set, its Alt flag does not mean Mod1.
function modifiersFromQt(mask) {
    const flags = Number(mask);
    return SWAY_EDITOR_MODS.filter(mod => (flags & QT_MODIFIER_BITS[mod]) !== 0
        && !(mod === "Mod1" && (flags & QT_GROUP_SWITCH) !== 0));
}

// Union of modifier lists without duplicates and keeping the original order:
// modifiers already captured are never dropped when a new key arrives.
function mergeModifiers(...lists) {
    const merged = [];
    lists.forEach(list => (list || []).forEach(mod => {
        if (SWAY_EDITOR_MODS.includes(mod) && !merged.includes(mod)) merged.push(mod);
    }));
    return merged;
}

function toggleModifier(modifiers, value) {
    if (!SWAY_EDITOR_MODS.includes(value)) return modifiers;
    return modifiers.includes(value) ? modifiers.filter(mod => mod !== value) : modifiers.concat([value]);
}

// --- Estado de la captura de modificadores del editor ---
// pressed: claves Qt físicas de modificador aún pulsadas (Super_L y Super_R por
// separado), held: modificadores que alguna tecla mantiene, consumed: los que ya
// se unieron al borrador desde una tecla. Las autorrepeticiones no cambian nada.

// Pulsar un modificador lo deja registrado hasta soltar la última tecla física
// que lo mantiene. Volver a pulsarlo con otra tecla del mismo modificador todavía
// pulsada es el mismo gesto: no lo devuelve a pendiente de alternar.
function pressModifier(pressed, held, consumed, key, autoRepeat) {
    const mod = modifierFromQt(key);
    if (autoRepeat || mod === null) return {pressed: pressed, held: held, consumed: consumed};
    return {
        pressed: pressed.includes(key) ? pressed : pressed.concat([key]),
        held: mergeModifiers(held, [mod]),
        consumed: held.includes(mod) ? consumed : consumed.filter(item => item !== mod),
    };
}

// Soltarlo alterna el modificador solo si era la última tecla física que lo
// mantenía pulsado y ninguna tecla lo había consumido: Super_L y Super_R juntos
// alternan una sola vez, en cualquier orden de soltado.
function releaseModifier(pressed, held, consumed, key, autoRepeat) {
    const mod = modifierFromQt(key);
    if (autoRepeat || mod === null)
        return {pressed: pressed, held: held, consumed: consumed, toggle: null};
    const rest = pressed.filter(item => item !== key);
    if (rest.some(item => modifierFromQt(item) === mod))
        return {pressed: rest, held: held, consumed: consumed, toggle: null};
    return {
        pressed: rest,
        held: held.filter(item => item !== mod),
        consumed: consumed.filter(item => item !== mod),
        toggle: held.includes(mod) && !consumed.includes(mod) ? mod : null,
    };
}

// Una tecla no modificadora solo se acepta si puede fijar la tecla del borrador.
// Aceptada, consume los modificadores pulsados; rechazada o repetida, no consume
// ni pierde nada y los modificadores siguen disponibles para la siguiente tecla.
function pressKey(held, consumed, key, autoRepeat) {
    if (autoRepeat || keyFromQt(key) === null) return {accepted: false, consumed: consumed};
    return {accepted: true, consumed: mergeModifiers(consumed, held)};
}

function editedCombo(modifiers, key) {
    return key ? canonicalCombo(modifiers.concat([key]).join("+")) : null;
}

function typedCombo(text, modifiers = []) {
    const combo = canonicalCombo(String(text).trim().split("+").map(part => part.trim()).join("+"));
    if (combo === null) return null;
    const parts = combo.split("+");
    const key = parts.pop();
    // Return and Escape are reserved by capture, but can be entered by name.
    return /^(?:[a-z0-9]|F(?:[1-9]|[12][0-9]|3[0-5])|Return|Escape)$/.test(key)
        || Object.values(SWAY_QT_KEYS).includes(key)
        ? editedCombo(mergeModifiers(modifiers, parts), key) : null;
}

function restoreOverride(overrides, binding, pair = []) {
    // Dropping an added override would remove the shortcut: it has no default to go back to.
    if (binding.added) return null;
    const sources = inStartMenuPair(binding, pair) ? pair : [binding];
    const current = overrides.filter(item => sources.some(source => affectsBinding(item, source, pair)));
    if (current.length === 0) return null;
    // If another override occupies the original combination, restoring that
    // shortcut must be confirmed before removing the override that displaced it.
    const conflicts = overrides.filter(item => !current.includes(item)
        && sources.some(source => item.mode === source.mode && item.to === source.origin));
    // A migrated swap moves one shortcut in two overrides: restoring over it drops both.
    const displaced = overrides.filter(item => conflicts.some(other => other.mode === item.mode
        && other.from === item.from && sameBindingFlags(other.flags, item.flags)));
    return {overrides: overrides.filter(item => !current.includes(item) && !displaced.includes(item)),
        conflicts};
}

function displayDraft(modifiers, key) {
    const combo = editedCombo(modifiers, key);
    return combo ? displayCombo(combo) : SWAY_EDITOR_MODS.filter(mod => modifiers.includes(mod))
        .map(mod => SWAY_DISPLAY_MODS[mod] || mod).join(" + ");
}

// A loose Qt key. Enter and Escape belong to the editor controls.
function keyFromQt(key) {
    if (key >= 0x41 && key <= 0x5a) return String.fromCharCode(key + 32);
    if (key >= 0x30 && key <= 0x39) return String.fromCharCode(key);
    if (key >= 0x01000030 && key <= 0x0100003b) return "F" + (key - 0x01000030 + 1);
    return Object.prototype.hasOwnProperty.call(SWAY_QT_KEYS, key) ? SWAY_QT_KEYS[key] : null;
}
