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

function sanitize(candidate) {
    if (!object(candidate) || candidate.version !== 1 || !object(candidate.bar)
        || !object(candidate.layout) || !object(candidate.modules) || !object(candidate.theme)
        || typeof candidate.revision !== "string")
        return null;
    const bar = candidate.bar;
    // Old resolved files remain usable until the next apply.
    const style = own(bar, "style") ? bar.style : "islands";
    const iconSet = own(bar, "iconSet") ? bar.iconSet : "unicode";
    if ((bar.position !== "top" && bar.position !== "bottom")
        || (iconSet !== "unicode" && iconSet !== "nerd")
        || (style !== "islands" && style !== "flat")
        || !Number.isInteger(bar.height) || bar.height < 24 || bar.height > 96
        || !Number.isInteger(bar.margin) || bar.margin < 0 || bar.margin > 48)
        return null;

    const modules = {};
    Object.keys(candidate.modules).forEach(id => {
        const entry = candidate.modules[id];
        if (!/^[a-z][a-z0-9-]{0,63}$/.test(id) || !object(entry) || entry.id !== id
            || typeof entry.name !== "string" || !object(entry.settings) || !localQml(entry.widget))
            return;
        modules[id] = {
            id: id, name: entry.name, settings: entry.settings, widget: entry.widget,
            panel: localQml(entry.panel) ? entry.panel : ""
        };
    });
    const layout = {left: [], center: [], right: []};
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
                placed[id] = true;
                return true;
            });
            if (valid.length)
                layout[section].push(valid);
        });
    });
    return {
        version: 1, revision: candidate.revision, theme: candidate.theme,
        bar: {
            position: bar.position, height: bar.height, margin: bar.margin, style: style, iconSet: iconSet,
            opacity: own(bar, "opacity") ? opacity(bar.opacity) : 1,
            panelOpacity: own(bar, "panelOpacity") ? opacity(bar.panelOpacity) : 1,
            color: typeof bar.color === "string" && /^#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?$/.test(bar.color)
                ? bar.color : ""
        },
        layout: layout, modules: modules
    };
}
