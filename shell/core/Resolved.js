// Validation shared by the QML consumer and the unit tests.
function object(value) {
    return value !== null && typeof value === "object" && !Array.isArray(value);
}

function own(value, key) {
    return Object.prototype.hasOwnProperty.call(value, key);
}

function rgbColor(value) {
    return typeof value === "string" && value.length === 7 && /^#[0-9a-fA-F]{6}$/.test(value);
}

function localQml(value) {
    return typeof value === "string" && value.startsWith("file:///");
}

function opacity(value) {
    return typeof value === "number" && Number.isFinite(value) && value >= 0 && value <= 1
        ? value : 1;
}

function omarchyColors(value) {
    const colors = {};
    if (object(value)) {
        for (const key of ["foreground", "accent"]) {
            const color = value[key];
            if (rgbColor(color))
                colors[key] = color;
        }
    }
    return colors;
}

function paletteOverrides(text) {
    const palette = {};
    if (text.length > 65536)
        return palette;
    try {
        const data = JSON.parse(text);
        if (!object(data))
            return palette;
        for (const key of ["base", "surface", "text", "muted", "accent", "warning", "critical"]) {
            if (rgbColor(data[key]))
                palette[key] = data[key];
        }
        if (typeof data.font === "string" && fontName(data.font) && data.font.length)
            palette.font = data.font;
        if (typeof data.iconFont === "string" && fontName(data.iconFont) && data.iconFont.length)
            palette.iconFont = data.iconFont;
        if (Number.isInteger(data.radius) && data.radius >= 0 && data.radius <= 48)
            palette.radius = data.radius;
        if (Number.isInteger(data.spacing) && data.spacing >= 2 && data.spacing <= 24)
            palette.spacing = data.spacing;
    } catch (error) {
        // An invalid edit or missing file uses the bundled palette.
    }
    return palette;
}

function omarchyPalette(text) {
    if (text.length > 65536)
        return {};
    const keys = {background: "base", color0: "surface", foreground: "text", color15: "muted",
                  accent: "accent", color3: "warning", color1: "critical"};
    const seen = Object.create(null);
    const palette = {};
    for (const line of text.split("\n")) {
        if (/^[ \t\r]*(?:#.*)?$/.test(line))
            continue;
        const match = /^[ \t]*([a-zA-Z0-9_-]+)[ \t]*=[ \t]*(['"])(#[0-9a-fA-F]{6})\2[ \t]*(?:#[^\r]*)?\r?$/.exec(line);
        if (!match || own(seen, match[1]))
            return {};
        seen[match[1]] = true;
        if (own(keys, match[1]))
            palette[keys[match[1]]] = match[3];
    }
    return palette;
}

function fontName(value) {
    return typeof value === "string" && !/[^A-Za-z0-9 -]/.test(value) && value.length <= 64;
}

function validGroups(groups) {
    if (!Array.isArray(groups))
        return false;
    const seen = new Set();
    for (const group of groups) {
        if (!Array.isArray(group) || !group.length)
            return false;
        for (const id of group) {
            if (typeof id !== "string" || id.length > 64 || !/^[a-z]/.test(id)
                || /[^a-z0-9-]/.test(id) || seen.has(id))
                return false;
            seen.add(id);
        }
    }
    return true;
}

// Same bound as config.py: positions are 31-bit integers.
function maxOrder() {
    return 2147483647;
}

// An old or malformed flag keeps drag-and-drop reordering on (the default).
function flag(value) {
    return typeof value === "boolean" ? value : true;
}

function emptyLayout() {
    return {left: [], "center-left": [], center: [], "center-right": [], right: []};
}

function language(value) {
    return ["es", "en"].includes(value) ? value : "es";
}

function sanitize(candidate, warn = () => {}, namedAccents = {}) {
    if (!object(candidate) || candidate.version !== 1 || !object(candidate.bar)
        || !object(candidate.layout) || !object(candidate.modules) || !object(candidate.theme)
        || typeof candidate.revision !== "string")
        return null;
    const bar = candidate.bar;
    // Old resolved files remain usable until the next apply.
    const legacyStyle = ["islands", "flat"].includes(bar.style) || ["color", "opacity"].some(key => own(bar, key));
    const look = own(bar, "look") ? bar.look : (legacyStyle ? "catppuccin" : "omarchy");
    const style = own(bar, "style") ? bar.style : "islands";
    const iconSet = own(bar, "iconSet") ? bar.iconSet : "unicode";
    const iconFont = own(bar, "iconFont") ? bar.iconFont : "";
    const panelMode = own(bar, "panelMode") ? bar.panelMode : "dark";
    const accent = own(bar, "accent") ? bar.accent : "auto";
    const source = own(candidate, "themeSource") ? candidate.themeSource : "";
    const background = bar.background;
    const validBackground = object(background) && ["transparent", "glass", "solid"].includes(background.mode)
        && (["auto", "black"].includes(background.color) || rgbColor(background.color))
        && Object.keys(background).every(key => key === "mode" || key === "color");
    const modeValid = ["dark", "light"].includes(panelMode);
    const accentValid = typeof accent === "string" && (accent === "auto" || own(namedAccents, accent) || rgbColor(accent));
    if (!modeValid) warn("config.panel_mode_fallback");
    if (!accentValid) warn("config.accent_fallback");
    if ((bar.position !== "top" && bar.position !== "bottom")
        || (look !== "omarchy" && look !== "catppuccin")
        || (iconSet !== "unicode" && iconSet !== "nerd" && iconSet !== "auto")
        || !fontName(iconFont)
        || !["plano", "gotas", "islands", "flat"].includes(style)
        || !["", "swayshell", "omarchy", "builtin"].includes(source)
        || (own(bar, "background") && !validBackground)
        || (own(bar, "groups") && !validGroups(bar.groups))
        || !Number.isInteger(bar.height) || bar.height < 24 || bar.height > 96
        || !Number.isInteger(bar.margin) || bar.margin < 0 || bar.margin > 48)
        return null;

    const modules = {};
    const layout = emptyLayout();
    let invalidPosition = false;
    Object.keys(candidate.modules).forEach(id => {
        const entry = candidate.modules[id];
        if (!/^[a-z][a-z0-9-]{0,63}$/.test(id) || !object(entry) || entry.id !== id
            || typeof entry.name !== "string" || !object(entry.settings) || !localQml(entry.widget))
            return;
        if ((own(entry, "section") && (typeof entry.section !== "string" || !own(layout, entry.section)))
            || (own(entry, "order") && (!Number.isInteger(entry.order)
                || entry.order < 0 || entry.order > maxOrder()))) {
            invalidPosition = true;
            return;
        }
        modules[id] = {
            id: id, name: entry.name, settings: entry.settings, widget: entry.widget,
            panel: localQml(entry.panel) ? entry.panel : ""
        };
        if (own(entry, "section")) modules[id].section = entry.section;
        if (own(entry, "order")) modules[id].order = entry.order;
    });
    if (invalidPosition)
        return null;
    const placed = {};
    Object.keys(layout).forEach(section => {
        const islands = candidate.layout[section];
        if (!Array.isArray(islands))
            return;
        islands.forEach(island => {
            if (!Array.isArray(island))
                return;
            const valid = island.filter(id => {
                if (typeof id !== "string" || !own(modules, id) || own(placed, id))
                    return false;
                if (own(modules[id], "section") && modules[id].section !== section) {
                    invalidPosition = true;
                    return false;
                }
                placed[id] = true;
                return true;
            });
            if (valid.length)
                layout[section].push(valid);
        });
    });
    if (invalidPosition)
        return null;
    return {
        version: 1, revision: candidate.revision, theme: candidate.theme, lang: language(candidate.lang),
        themeSource: source || undefined,
        bar: {
            position: bar.position, height: bar.height, margin: bar.margin, look: look, style: style, iconSet: iconSet,
            omarchyColors: omarchyColors(bar.omarchyColors),
            background: validBackground ? background : undefined,
            groups: bar.groups,
            iconFont: iconFont,
            panelMode: modeValid ? panelMode : "dark",
            accent: accentValid ? accent : "auto",
            dragReorder: own(bar, "dragReorder") ? flag(bar.dragReorder) : true,
            opacity: own(bar, "opacity") ? opacity(bar.opacity) : 1,
            panelOpacity: own(bar, "panelOpacity") ? opacity(bar.panelOpacity) : 1,
            color: typeof bar.color === "string" && /^#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?$/.test(bar.color)
                ? bar.color : ""
        },
        layout: layout, modules: modules
    };
}

function layoutState(candidate) {
    const bar = candidate.bar;
    return {lang: candidate.lang, layout: candidate.layout, modules: candidate.modules,
        bar: {position: bar.position, height: bar.height, margin: bar.margin,
              dragReorder: bar.dragReorder, look: bar.look, style: bar.style}};
}
