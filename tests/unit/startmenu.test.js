const assert = require("node:assert/strict");
const Search = require("../../shell/modules/startmenu/Search.js");

const pages = {
    root: [{id: "apps", label: "Aplicaciones", submenu: true}, {id: "system", label: "Sistema", submenu: true},
        {id: "energy", label: "Energía", submenu: true}],
    system: [{id: "about", label: "Acerca del sistema"}, {id: "disabled", label: "Sistema", disabled: true}],
    energy: [{id: "poweroff", label: "Apagar", aliases: ["Power off"]}],
    apps: [{id: "sway-system.desktop", label: "Monitor del sistema", aliases: ["Procesos activos"]}],
};
const index = Search.indexMenu(pages);
const ids = rows => rows.map(row => row.id);

assert.deepEqual(ids(Search.search(index, "root", "sistema")), ["system", "about", "sway-system.desktop"]);
assert.deepEqual(Search.search(index, "root", "sistema").map(row => row.parentLabel), ["", "Sistema", "Aplicaciones"]);
assert.deepEqual(Search.search(index, "root", "sistema").map(row => row.divider), [false, true, false]);
assert.deepEqual(ids(Search.search(index, "system", "sistema")), ["about"]);
assert.deepEqual(ids(Search.search(index, "root", "PÓW off")), ["poweroff"]);
assert.deepEqual(ids(Search.search(index, "system", "PÓW off")), []);
assert.equal(Search.search(index, "root", "PÓW off")[0].parentLabel, "Energía");
assert.deepEqual(ids(Search.search(index, "root", "sway-system.desktop")), ["sway-system.desktop"]);
assert.deepEqual(ids(Search.search(index, "root", "PROCESOS sístema")), ["sway-system.desktop"]);
assert.deepEqual(Search.search(index, "root", "  "), []);

const labels = Search.indexMenu({root: [
    {id: "c", label: "For beta"},
    {id: "b", label: "Beta"},
    {id: "a", label: "For alpha beta"},
    {id: "d", label: "Betamax"},
    {id: "e", label: "Other", aliases: ["beta"]},
]});
assert.deepEqual(ids(Search.search(labels, "root", "beta")), ["b", "d", "a", "c", "e"]);
assert.equal(Search.search(index, "root", "system.desktop")[0].divider, false);
