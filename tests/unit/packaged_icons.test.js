const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

// Resolution runs with the network and the icon cache unavailable: any attempt to use them throws.
globalThis.fetch = () => { throw new Error("network disabled in icon tests"); };

const root = path.join(__dirname, "../..");
const source = fs.readFileSync(path.join(root, "shell/core/SystemIcons.js"), "utf8").replace(/^\.pragma library\n/, "");
const context = vm.createContext({});
vm.runInContext(source, context);
const {resolve, FILES} = context;

const base = "file:///shell/icons/system/";
const themed = {"web-browser": "image://icon/web-browser", "steam": "image://icon/steam"};
const theme = name => themed[name] ?? "";

// Every packaged name points at a file that ships in the repository.
for (const [name, file] of Object.entries(FILES))
    assert.ok(fs.existsSync(path.join(root, "shell/icons/system", file)), `${name} -> missing ${file}`);

// Packaged first, theme after (default).
assert.equal(resolve(["web-browser"], {base, theme}), base + "web-browser.svg");
assert.equal(resolve(["steam"], {base, theme}), "image://icon/steam");

// User applications: the theme wins, the packaged file is the next choice.
assert.equal(resolve(["web-browser"], {base, theme, themeFirst: true}), "image://icon/web-browser");
assert.equal(resolve(["thunar"], {base, theme, themeFirst: true}), base + "thunar.svg");

// The generic icon only applies when nothing else matched, and never ahead of the theme.
const generic = "application-x-executable";
assert.equal(resolve(["unknown"], {base, theme, generic}), base + generic + ".svg");
assert.equal(resolve(["steam"], {base, theme, generic}), "image://icon/steam");
assert.equal(resolve(["steam"], {base, theme, generic, themeFirst: true}), "image://icon/steam");

// Packaged icons beat explicit sources; otherwise the list order decides; empty or missing names resolve to nothing.
assert.equal(resolve(["web-browser", "file:///cache/a.png"], {base, theme}), base + "web-browser.svg");
assert.equal(resolve(["unknown-app", "file:///cache/a.png"], {base, theme}), "file:///cache/a.png");
assert.equal(resolve(["steam", "file:///cache/a.png"], {base, theme}), "image://icon/steam");
assert.equal(resolve([], {base, theme}), "");
assert.equal(resolve(["", undefined, null], {base, theme}), "");
assert.equal(resolve(["steam"], {base}), "");

// A package installed after the shell started: the theme cache misses its name and the catalogue's file is next.
const installed = "file:///usr/share/icons/hicolor/48x48/apps/tigervnc.png";
assert.equal(resolve(["tigervnc", installed], {base, theme, generic, themeFirst: true}), installed);

// Every mapped id resolves to its packaged file when the theme has nothing.
for (const name of Object.keys(FILES))
    assert.equal(resolve([name], {base, theme: () => ""}), base + FILES[name], name);

console.log("packaged_icons.test.js: ok");
