function searchKey(text) {
    return text.normalize("NFKD").replace(/[\u0300-\u036f]/g, "").trim().toLowerCase();
}

function indexItem(entry, ancestors) {
    const label = searchKey(entry.label);
    return {entry, ancestors, label,
        fields: [label, searchKey(entry.id), ...(entry.aliases ?? []).map(searchKey)]};
}

function indexMenu(pages) {
    const index = [];

    function visit(page, ancestors, parents) {
        for (const entry of pages[page] ?? []) {
            index.push(indexItem(Object.assign({page, parentLabel: parents.join(" › ")}, entry), ancestors));
            if (entry.submenu)
                visit(entry.id, [...ancestors, page], [...parents, entry.label]);
        }
    }

    visit("root", [], []);
    return index;
}

function wordScore(field, word) {
    const at = field.indexOf(word);
    if (at === 0)
        return field === word ? 12 : 8;
    if (at > 0)
        return field.split(/[^a-z0-9]+/).some(part => part.startsWith(word)) ? 5 : 2;
    return 0;
}

function search(index, page, query, enabled = entry => !entry.disabled, locale) {
    const key = searchKey(query);
    if (!key)
        return [];
    const words = key.split(/\s+/);
    const direct = [];
    const descendants = [];

    for (const item of index) {
        const current = item.entry.page === page;
        if (!current && !item.ancestors.includes(page))
            continue;
        const scores = words.map(word => Math.max(...item.fields.map((field, index) =>
            wordScore(field, word) * (index === 0 ? 3 : 1))));
        if (scores.includes(0) || !enabled(item.entry))
            continue;
        const score = scores.reduce((total, value) => total + value, item.label === key ? 12 : 0);
        (current ? direct : descendants).push({entry: item.entry, score});
    }

    const order = (a, b) => b.score - a.score
        || a.entry.label.localeCompare(b.entry.label, locale)
        || a.entry.id.localeCompare(b.entry.id, locale);
    return [
        ...direct.sort(order).map(item => Object.assign({divider: false}, item.entry)),
        ...descendants.sort(order).map((item, index) => Object.assign({divider: index === 0 && direct.length > 0}, item.entry)),
    ];
}

// Adapts global results to what the user can do with each catalog app (entries carrying `app`).
// context: {removing, isRemoval(row), state(row) -> "installed" | "present" | "missing" | "loading" | "unknown",
//           labels: {install, open, remove, loading, installed, unknown},
//           catalogRow(row) -> catalog row of the same app | null,
//           loadingLabel(row) -> what a loading row waits for, when that is not always labels.loading (optional)}.
// Inside Remove only removal rows survive. Elsewhere one row per app offers install, open or nothing while the
// state is loading or unknown; its removal twin is dropped. A plain application row that belongs to a catalog app
// is replaced by that app's row (keeping the application id in `appId` for pinning), so each app shows once.
// Other rows without `app` are left untouched.
function contextual(rows, context) {
    const seen = new Set();
    const result = [];
    let pending = false;
    // The catalog row may rank before its application row (and then wins the dedupe), so the application ids are
    // collected first and attached to whichever row of that app survives.
    const twins = rows.map(row => !context.removing && !row.app && context.catalogRow ? context.catalogRow(row) : null);
    const appIds = new Map();
    rows.forEach((row, index) => {
        if (twins[index] && !appIds.has(twins[index].app))
            appIds.set(twins[index].app, row.id);
    });
    for (const [index, row] of rows.entries()) {
        pending = pending || row.divider;
        let next = null;
        const twin = twins[index];
        const base = twin ? Object.assign({}, twin, {divider: row.divider, parentLabel: row.parentLabel}) : row;
        const entry = base.app && appIds.has(base.app) ? Object.assign({}, base, {appId: appIds.get(base.app)}) : base;
        if (context.removing) {
            if (context.isRemoval(row))
                next = row.app && !row.displayOnly ? Object.assign({}, row, {catalogAction: "remove", detail: context.labels.remove}) : row;
        } else if (!entry.app) {
            next = row;
        } else if (!context.isRemoval(entry)) {
            const state = context.state(entry);
            const detail = state === "present" ? context.labels.installed
                : state === "loading" && context.loadingLabel ? context.loadingLabel(entry) : context.labels[state];
            // "present" means installed but with nothing to open: shown, never offered again.
            next = ["loading", "present", "unknown"].includes(state)
                ? Object.assign({}, entry, {catalogAction: "", displayOnly: true, detail})
                : Object.assign({}, entry, state === "installed"
                    ? {catalogAction: "open", detail: context.labels.open}
                    : {catalogAction: "install", detail: context.labels.install});
        }
        if (next && next.app) {
            if (seen.has(next.app))
                next = null;
            else
                seen.add(next.app);
        }
        if (next) {
            result.push(Object.assign({}, next, {divider: pending && result.length > 0}));
            pending = false;
        }
    }
    return result;
}

// "All applications": only what is installed, one row per app, sorted by name. That is the application rows plus
// the catalog rows whose app is installed (an AI CLI has no launcher of its own). Dedupe and state are the ones of
// contextual(). A catalog row that replaces an application row also takes its name and keywords, so searching for
// them still finds it.
function allApps(applications, catalog, context, locale) {
    const replaced = {};
    for (const row of applications) {
        const twin = context.catalogRow && context.catalogRow(row);
        if (twin)
            replaced[twin.app] = (replaced[twin.app] ?? []).concat(row.label, row.aliases ?? []);
    }
    return contextual(applications.concat(catalog), context)
        .filter(row => !row.app || ["installed", "present"].includes(context.state(row)))
        .map(row => Object.assign({}, row, {divider: false, parentLabel: ""},
            row.app ? {} : {detail: context.labels.installed},
            replaced[row.app] ? {aliases: (row.aliases ?? []).concat(replaced[row.app])} : {}))
        .sort((a, b) => a.label.localeCompare(b.label, locale) || a.id.localeCompare(b.id, locale));
}

// Searches a flat list of rows with the menu's own matching and ranking.
function filterRows(rows, query, locale) {
    return search(rows.map(entry => indexItem(entry, ["root"])), "root", query, undefined, locale);
}

// State of a catalog app. An installed launcher always wins, even while the system probe is still loading:
// native packages are not in the removal lists. "loading" only when there is no launcher to decide with.
// "unknown" instead of "missing" when the application list failed and the entry has launchers to look for.
// env: {loading, listing: the application list is still to be read, appsFailed, ai: {id: status}, removals,
//       launcher(entry) -> truthy when an installed .desktop matches}.
function catalogState(entry, env) {
    if (env.launcher(entry))
        return "installed";
    if (env.loading)
        return "loading";
    const [group, id] = String(entry.app).split(":");
    // Not listed elsewhere either: only a list that was read can say it is missing.
    const absent = env.appsFailed && entry.launchIds?.length ? "unknown" : "missing";
    if (group === "ai")
        return env.ai?.[id] === "installed" ? "installed" : absent;
    const removals = env.removals ?? {};
    // The Windows VM state only means there is something to remove: without our launcher the install
    // action stays offered, since repeating it resumes a cut setup or reuses the kept data.
    const listed = ["messaging", "gaming", "creation", "browsers", "cybersecurity"].includes(group) ? Boolean(removals[group]?.includes(id))
        : group === "tools" && id !== "windows_vm" ? Boolean(removals[id]) : false;
    if (listed)
        return "present";
    // "missing" needs an up to date application list, or an installed app would look installable.
    return env.listing ? "loading" : absent;
}

// Simple calculations: + - * / ^ and parentheses, with "." or "," decimals. Parsed by hand, never evaluated
// as code. Returns the result as text, or null when the text is not an operation with a finite result.
function calculate(text) {
    const source = String(text).trim().replace(/\s*=$/, "").replace(/×/g, "*").replace(/÷/g, "/");
    if (source.length > 100)
        return null;
    const comma = source.includes(",");
    const pattern = /\s*(\d+(?:[.,]\d+)?|[-+*\/^()])/y;
    const tokens = [];
    while (pattern.lastIndex < source.length) {
        const match = pattern.exec(source);
        if (!match)
            return null;
        tokens.push(match[1]);
    }
    let at = 0;
    let operations = 0;

    function binary(operators, operand, apply) {
        let value = operand();
        while (operators.includes(tokens[at])) {
            const operator = tokens[at++];
            operations++;
            value = apply(operator, value, operand());
        }
        return value;
    }

    function sum() {
        return binary(["+", "-"], product, (operator, a, b) => operator === "+" ? a + b : a - b);
    }

    function product() {
        return binary(["*", "/"], signed, (operator, a, b) => operator === "*" ? a * b : a / b);
    }

    function signed() {
        if (tokens[at] === "-" || tokens[at] === "+")
            return tokens[at++] === "-" ? -signed() : signed();
        const base = primary();
        if (tokens[at] !== "^")
            return base;
        at++;
        operations++;
        return Math.pow(base, signed());
    }

    function primary() {
        const token = tokens[at++];
        if (token === "(") {
            const value = sum();
            return tokens[at++] === ")" ? value : NaN;
        }
        return /^\d/.test(token ?? "") ? Number(token.replace(",", ".")) : NaN;
    }

    const value = sum();
    if (at !== tokens.length || operations === 0 || !Number.isFinite(value))
        return null;
    // Exact integers stay as they are; 15 digits hide binary rounding noise (0.1+0.2) in the rest.
    const result = String(Number.isSafeInteger(value) ? value : Number(value.toPrecision(15)));
    return comma ? result.replace(".", ",") : result;
}

if (typeof module !== "undefined")
    module.exports = {allApps, calculate, catalogState, contextual, filterRows, indexMenu, search, searchKey};
