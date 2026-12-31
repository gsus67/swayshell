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

function hexColor(value) {
    return typeof value === "string" && /^#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?$/.test(value);
}

function validThemeName(value) {
    return typeof value === "string" && /^[a-z0-9-]{1,40}$/.test(value);
}

function canonicalThemeName(value) {
    return value === "catppuccin-mocha" ? "retro-terminal" : value;
}

// Single Eleven check: presentation stays independent of palette resolution.
function isEleven(themeName) {
    return themeName === "eleven";
}

// Single CrystalShell check, same rule as above.
function isCrystal(themeName) {
    return themeName === "crystalshell";
}

function backgroundMode(value) {
    return ["solid", "glass", "transparent"].includes(value);
}

function validBackgroundTransparency(background) {
    const value = background.transparency;
    return !own(background, "transparency") || value === "auto"
        || (Number.isInteger(value) && value >= 0 && value <= 100);
}

function localQml(value) {
    return typeof value === "string" && value.startsWith("file:///");
}

function opacity(value) {
    return typeof value === "number" && Number.isFinite(value) && value >= 0 && value <= 1
        ? value : 1;
}

function parseShape(raw) {
    const shape = {};
    if (!object(raw))
        return shape;
    if (own(raw, "switch") && (raw.switch === "square" || raw.switch === "pill"))
        shape.switch = raw.switch;
    if (own(raw, "controlRadius") && Number.isInteger(raw.controlRadius)
            && raw.controlRadius >= 0 && raw.controlRadius <= 24)
        shape.controlRadius = raw.controlRadius;
    if (own(raw, "panelRadius") && Number.isInteger(raw.panelRadius)
            && raw.panelRadius >= 0 && raw.panelRadius <= 32)
        shape.panelRadius = raw.panelRadius;
    if (own(raw, "borderWidth") && Number.isInteger(raw.borderWidth)
            && raw.borderWidth >= 0 && raw.borderWidth <= 3)
        shape.borderWidth = raw.borderWidth;
    if (own(raw, "rowStyle") && (raw.rowStyle === "flat" || raw.rowStyle === "card"))
        shape.rowStyle = raw.rowStyle;
    return shape;
}

function resolveShape(live, palette, bundled, fallbackRadius) {
    const baseRadius = Number.isInteger(fallbackRadius) && fallbackRadius >= 0 ? fallbackRadius : 0;
    const merged = {};
    for (const source of [bundled, palette, live]) {
        if (!object(source) || !own(source, "shape"))
            continue;
        const parsed = parseShape(source.shape);
        for (const key of Object.keys(parsed))
            merged[key] = parsed[key];
    }
    return {
        switchShape: own(merged, "switch") ? merged.switch : "square",
        controlRadius: own(merged, "controlRadius") ? merged.controlRadius : baseRadius,
        panelRadius: own(merged, "panelRadius") ? merged.panelRadius : baseRadius,
        borderWidth: own(merged, "borderWidth") ? merged.borderWidth : 1,
        rowStyle: own(merged, "rowStyle") ? merged.rowStyle : "flat"
    };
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
        if (own(data, "shape")) {
            const shape = parseShape(data.shape);
            if (Object.keys(shape).length)
                palette.shape = shape;
        }
    } catch (error) {
        // An invalid edit or missing file uses the bundled palette.
    }
    return palette;
}

function parseTheme(text) {
    if (typeof text !== "string" || !text.length || text.length >= 65536)
        return null;
    let data;
    try {
        data = JSON.parse(text);
    } catch (error) {
        return null;
    }
    if (!object(data))
        return null;
    const colorKeys = ["base", "surface", "text", "muted", "accent", "warning", "critical"];
    const validColor = (key, value) => key === "base" ? hexColor(value) : rgbColor(value);
    const result = {};
    for (const key of colorKeys) {
        if (!own(data, key) || !validColor(key, data[key]))
            return null;
        result[key] = data[key];
    }
    if (own(data, "light")) {
        if (!object(data.light))
            return null;
        const light = {};
        for (const key of colorKeys) {
            if (own(data.light, key)) {
                if (!validColor(key, data.light[key]))
                    return null;
                light[key] = data.light[key];
            }
        }
        result.light = light;
    }
    if (own(data, "namedAccents")) {
        if (!object(data.namedAccents))
            return null;
        const keys = Object.keys(data.namedAccents);
        if (keys.length > 32)
            return null;
        const accents = {};
        for (const name of keys) {
            const pair = data.namedAccents[name];
            if (name === "auto" || !/^[a-z][a-z0-9-]{0,31}$/.test(name)
                    || !Array.isArray(pair) || pair.length !== 2
                    || !rgbColor(pair[0]) || !rgbColor(pair[1]))
                return null;
            accents[name] = [pair[0], pair[1]];
        }
        result.namedAccents = accents;
    }
    if (own(data, "shape")) {
        if (!object(data.shape))
            return null;
        const rawShape = data.shape;
        const shape = {};
        if (own(rawShape, "switch")) {
            if (rawShape.switch !== "square" && rawShape.switch !== "pill")
                return null;
            shape.switch = rawShape.switch;
        }
        if (own(rawShape, "controlRadius")) {
            if (!Number.isInteger(rawShape.controlRadius) || rawShape.controlRadius < 0 || rawShape.controlRadius > 24)
                return null;
            shape.controlRadius = rawShape.controlRadius;
        }
        if (own(rawShape, "panelRadius")) {
            if (!Number.isInteger(rawShape.panelRadius) || rawShape.panelRadius < 0 || rawShape.panelRadius > 32)
                return null;
            shape.panelRadius = rawShape.panelRadius;
        }
        if (own(rawShape, "borderWidth")) {
            if (!Number.isInteger(rawShape.borderWidth) || rawShape.borderWidth < 0 || rawShape.borderWidth > 3)
                return null;
            shape.borderWidth = rawShape.borderWidth;
        }
        if (own(rawShape, "rowStyle")) {
            if (rawShape.rowStyle !== "flat" && rawShape.rowStyle !== "card")
                return null;
            shape.rowStyle = rawShape.rowStyle;
        }
        result.shape = shape;
    }
    for (const key of ["font", "iconFont"]) {
        if (own(data, key)) {
            if (!fontName(data[key]))
                return null;
            result[key] = data[key];
        }
    }
    if (own(data, "radius")) {
        if (!Number.isInteger(data.radius) || data.radius < 0 || data.radius > 48)
            return null;
        result.radius = data.radius;
    }
    if (own(data, "spacing")) {
        if (!Number.isInteger(data.spacing) || data.spacing < 2 || data.spacing > 24)
            return null;
        result.spacing = data.spacing;
    }
    if (own(data, "barStyle")) {
        if (data.barStyle !== "plano" && data.barStyle !== "gotas")
            return null;
        result.barStyle = data.barStyle;
    }
    if (own(data, "barBackgroundMode")) {
        if (!backgroundMode(data.barBackgroundMode))
            return null;
        result.barBackgroundMode = data.barBackgroundMode;
    }
    if (own(data, "panelMode")) {
        if (!["dark", "light"].includes(data.panelMode))
            return null;
        result.panelMode = data.panelMode;
    }
    if (own(data, "barHeight")) {
        if (!Number.isInteger(data.barHeight) || data.barHeight < 24 || data.barHeight > 96)
            return null;
        result.barHeight = data.barHeight;
    }
    if (own(data, "panelOpacity")) {
        if (typeof data.panelOpacity !== "number" || !Number.isFinite(data.panelOpacity)
                || data.panelOpacity < 0 || data.panelOpacity > 1)
            return null;
        result.panelOpacity = data.panelOpacity;
    }
    return result;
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

function overflowList(value) {
    return Array.isArray(value) ? value.filter((id, index) => typeof id === "string"
        && /^[a-z][a-z0-9-]{0,63}$/.test(id) && id !== "tray" && value.indexOf(id) === index) : [];
}

// Modules shown behind the tray chevron. Without the chevron they stay on the bar.
function overflowIds(runtime) {
    if (!own(runtime.modules, "tray"))
        return [];
    return (runtime.bar.overflow ?? []).filter(id => id !== "tray" && own(runtime.modules, id));
}

function overflowEntries(runtime) {
    return overflowIds(runtime).map(id => runtime.modules[id]);
}

// The bar text is derived from the bar height, so the bar grows with the interface text size (textScale, in
// percent; null is 100) and its text is not cut: the configured height at 100 %, in proportion above, 96 at most.
// Only Theme.barHeight and the bar window use this value: the runtime and the layout state keep the configured
// height, so changing the text size does not look like a layout change (which would close the Settings panel).
function scaledBarHeight(height, textScale) {
    return Math.min(96, Math.round(height * (textScale ?? 100) / 100));
}

// The bar islands without the hidden modules; an island left empty disappears.
function barIslands(islands, hidden) {
    return islands.map(group => group.filter(id => !hidden.includes(id))).filter(group => group.length);
}

function sanitize(candidate, warn = () => {}, namedAccents = {}) {
    if (!object(candidate) || candidate.version !== 1 || !object(candidate.bar)
        || !object(candidate.layout) || !object(candidate.modules) || !object(candidate.theme)
        || typeof candidate.revision !== "string")
        return null;
    const bar = candidate.bar;
    // Old resolved files remain usable until the next apply.
    const legacyStyle = ["islands", "flat"].includes(bar.style) || ["color", "opacity"].some(key => own(bar, key));
    const look = own(bar, "look") ? bar.look : (legacyStyle ? "catppuccin" : "swayshell");
    const style = own(bar, "style") ? bar.style : "islands";
    const iconSet = own(bar, "iconSet") ? bar.iconSet : "unicode";
    const iconFont = own(bar, "iconFont") ? bar.iconFont : "";
    const panelMode = own(bar, "panelMode") ? bar.panelMode : "dark";
    const accent = own(bar, "accent") ? bar.accent : "auto";
    const folderColor = own(bar, "folderColor") ? bar.folderColor : "auto";
    const hasThemeSource = own(candidate, "themeSource");
    const source = hasThemeSource ? candidate.themeSource : "swayshell";
    const hasThemeName = own(candidate, "themeName");
    const themeName = hasThemeName ? canonicalThemeName(candidate.themeName) : "retro-terminal";
    const background = bar.background;
    const validBackground = object(background) && (background.mode === "auto" || backgroundMode(background.mode))
        && (["auto", "black"].includes(background.color) || rgbColor(background.color))
        && Object.keys(background).every(key => ["mode", "color", "transparency"].includes(key))
        && validBackgroundTransparency(background);
    const panels = candidate.panels;
    const panelBackground = panels?.background;
    const validPanels = object(panels)
        && Object.keys(panels).every(key => ["background", "startMenuPosition", "animation"].includes(key))
        && (!own(panels, "animation") || typeof panels.animation === "boolean")
        && (!own(panels, "startMenuPosition") || ["button", "center"].includes(panels.startMenuPosition))
        && object(panelBackground) && Object.keys(panelBackground).every(key => key === "mode" || key === "transparency")
        && (panelBackground.mode === "auto" || backgroundMode(panelBackground.mode))
        && validBackgroundTransparency(panelBackground);
    const font = own(candidate, "font") ? candidate.font : "";
    // null: config.json does not declare it, so the GTK text scaling factor is left alone and the text stays
    // at 100 %. An invalid value must not discard the rest of the runtime: it also falls back to that.
    const declaredTextScale = own(candidate, "textScale") ? candidate.textScale : null;
    const textScaleValid = declaredTextScale === null || [100, 115, 130, 150].includes(declaredTextScale);
    const textScale = textScaleValid ? declaredTextScale : null;
    const modeValid = ["auto", "dark", "light"].includes(panelMode);
    const themeAccents = object(candidate.theme) && object(candidate.theme.namedAccents)
        ? candidate.theme.namedAccents : {};
    const accentValid = typeof accent === "string" && (accent === "auto"
        || own(themeAccents, accent) || own(namedAccents, accent) || rgbColor(accent));
    if (!modeValid) warn("config.panel_mode_fallback");
    const folderColorValid = folderColor === "auto" || rgbColor(folderColor);
    if (!accentValid) warn("config.accent_fallback");
    if (!folderColorValid) warn("config.folder_color_fallback");
    if (!textScaleValid) warn("config.text_scale_fallback");
    if (!barPositions().includes(bar.position)
        || typeof look !== "string"
        || (iconSet !== "unicode" && iconSet !== "nerd" && iconSet !== "auto")
        || !fontName(iconFont)
        || !fontName(font)
        || !["plano", "gotas", "islands", "flat"].includes(style)
        || typeof source !== "string"
        || typeof themeName !== "string"
        || (own(bar, "background") && !validBackground)
        || (own(candidate, "panels") && !validPanels)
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
            external: entry.external === true, trusted: entry.trusted === true,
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
        themeSource: hasThemeSource ? (source === "builtin" ? source : "swayshell") : undefined,
        themeName: hasThemeName ? (validThemeName(themeName) ? themeName : "cielo") : undefined,
        panels: validPanels ? panels : {background: {mode: "auto"}}, font: font, textScale: textScale,
        dock: dockState(candidate.dock),
        bar: {
            position: bar.position, height: bar.height, margin: bar.margin,
            taskbarGrouping: bar.taskbarGrouping === "independent" ? "independent" : "combined",
            look: look === "catppuccin" ? look : "swayshell", style: style, iconSet: iconSet,
            background: validBackground ? background : undefined,
            groups: bar.groups,
            overflow: own(bar, "overflow") ? overflowList(bar.overflow) : undefined,
            iconFont: iconFont,
            panelMode: modeValid ? panelMode : "dark",
            accent: accentValid ? accent : "auto",
            folderColor: folderColorValid ? folderColor : "auto",
            dragReorder: own(bar, "dragReorder") ? flag(bar.dragReorder) : true,
            thumbnails: bar.thumbnails === false ? false : undefined,
            opacity: own(bar, "opacity") ? opacity(bar.opacity) : 1,
            panelOpacity: own(bar, "panelOpacity") ? opacity(bar.panelOpacity) : 1,
            color: typeof bar.color === "string" && /^#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?$/.test(bar.color)
                ? bar.color : ""
        },
        layout: layout, modules: modules
    };
}

// A missing or invalid dock must not discard the rest of the runtime.
function dockState(dock) {
    const value = object(dock) ? dock : {};
    return {
        enabled: value.enabled === true,
        position: barPositions().includes(value.position) ? value.position : "bottom",
        autohide: value.autohide === true
    };
}

function barPositions() {
    return ["top", "right", "bottom", "left"];
}

// Two layout states with the same bar settings differ only in which modules there are and where they go.
function sameBar(previous, next) {
    return JSON.stringify(previous.bar) === JSON.stringify(next.bar);
}

function layoutState(candidate) {
    const bar = candidate.bar;
    return {lang: candidate.lang, layout: candidate.layout, modules: candidate.modules,
        bar: {position: bar.position, height: bar.height, margin: bar.margin,
              taskbarGrouping: bar.taskbarGrouping === "independent" ? "independent" : "combined",
              dragReorder: bar.dragReorder, thumbnails: bar.thumbnails, look: bar.look, style: bar.style,
              overflow: bar.overflow}};
}
