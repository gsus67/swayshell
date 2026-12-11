function searchKey(text) {
    return text.normalize("NFKD").replace(/[\u0300-\u036f]/g, "").trim().toLowerCase();
}

function indexMenu(pages) {
    const index = [];

    function visit(page, ancestors, parents) {
        for (const entry of pages[page] ?? []) {
            const label = searchKey(entry.label);
            index.push({
                entry: Object.assign({page, parentLabel: parents.join(" › ")}, entry),
                ancestors,
                label,
                fields: [label, searchKey(entry.id), ...(entry.aliases ?? []).map(searchKey)],
            });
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

if (typeof module !== "undefined")
    module.exports = {indexMenu, search, searchKey};
