// Validation shared by the QML consumer and the unit tests.
function object(value) {
    return value !== null && typeof value === "object" && !Array.isArray(value);
}

function own(value, key) {
    return Object.prototype.hasOwnProperty.call(value, key);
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
            if (typeof color === "string" && color.length === 7 && /^#[0-9a-fA-F]{6}$/.test(color))
                colors[key] = color;
        }
    }
    return colors;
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

function sanitize(candidate) {
    if (!object(candidate) || candidate.version !== 1 || !object(candidate.bar)
        || !object(candidate.layout) || !object(candidate.modules) || !object(candidate.theme)
        || typeof candidate.revision !== "string")
        return null;
    const bar = candidate.bar;
    // Old resolved files remain usable until the next apply.
    const legacyStyle = ["style", "color", "opacity"].some(key => own(bar, key));
    const look = own(bar, "look") ? bar.look : (legacyStyle ? "catppuccin" : "omarchy");
    const style = own(bar, "style") ? bar.style : "islands";
    const iconSet = own(bar, "iconSet") ? bar.iconSet : "unicode";
    const iconFont = own(bar, "iconFont") ? bar.iconFont : "";
    if ((bar.position !== "top" && bar.position !== "bottom")
        || (look !== "omarchy" && look !== "catppuccin")
        || (iconSet !== "unicode" && iconSet !== "nerd" && iconSet !== "auto")
        || typeof iconFont !== "string" || !/^[A-Za-z0-9 -]{0,64}$/.test(iconFont)
        || (style !== "islands" && style !== "flat")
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
        bar: {
            position: bar.position, height: bar.height, margin: bar.margin, look: look, style: style, iconSet: iconSet,
            omarchyColors: omarchyColors(bar.omarchyColors),
            iconFont: iconFont,
            dragReorder: own(bar, "dragReorder") ? flag(bar.dragReorder) : true,
            opacity: own(bar, "opacity") ? opacity(bar.opacity) : 1,
            panelOpacity: own(bar, "panelOpacity") ? opacity(bar.panelOpacity) : 1,
            color: typeof bar.color === "string" && /^#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?$/.test(bar.color)
                ? bar.color : ""
        },
        layout: layout, modules: modules
    };
}
