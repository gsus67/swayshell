const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const context = vm.createContext({});
vm.runInContext(fs.readFileSync(path.join(__dirname, '../../shell/core/AboutModel.js'), 'utf8'), context);
const about = context;

assert.equal(about.osReleaseName('NAME="Fedora Linux"\nPRETTY_NAME="Fedora Linux 43 (Workstation Edition)"\nID=fedora\n'),
    'Fedora Linux 43 (Workstation Edition)');
assert.equal(about.osReleaseName('NAME=Arch\n'), 'Arch');
assert.equal(about.osReleaseName(''), '');

assert.deepEqual(JSON.parse(JSON.stringify(about.memoryInfo(
    'MemTotal:       16384000 kB\nMemAvailable:   8000000 kB\nSwapTotal:       2097148 kB\nSwapFree: 1 kB\n'))),
16384000);
assert.equal(about.kibToText(16384000), '15.6 GiB');
assert.equal(about.kibToText(2097148), '2.0 GiB');
assert.equal(about.kibToText(512000), '500 MiB');
assert.equal(about.kibToText(0), '');

assert.equal(about.cpuModel('processor : 0\nmodel name\t: AMD Ryzen 7 5800X 8-Core Processor\n'),
    'AMD Ryzen 7 5800X 8-Core Processor');
assert.equal(about.cpuModel('no model here'), '');

const rows = JSON.parse(JSON.stringify(about.fallbackRows({
    os: 'Fedora Linux 43', kernel: '6.14.0', cpu: '', memory: 16384000, swap: 2097148
})));
assert.deepEqual(rows.map(row => row.key), ['about.row.system', 'about.row.kernel', 'about.row.memory']);
assert.equal(rows[2].value, '15.6 GiB', 'empty values are dropped');

const details = about.fallbackRows({
    host: 'desk', uptime: '2d 4h 8m', gpu: 'GPU', disk: '10 GiB used of 20 GiB',
    resolution: '1920 × 1080', shell: 'bash', wm: 'Sway', packages: 123
});
assert.deepEqual(Array.from(details, row => row.value),
    ['desk', '2d 4h 8m', 'GPU', '10 GiB used of 20 GiB', '1920 × 1080', 'bash', 'Sway', '123']);
const sections = about.systemSections([...rows, ...details]);
assert.deepEqual(Array.from(sections, section => section.title), ['about.section.system', 'about.section.hardware']);
assert.deepEqual(Array.from(sections[0].rows, row => row.icon), ['system', 'firmware', 'home', 'timezone', 'tools', 'apps', 'package']);
assert.deepEqual(Array.from(sections[1].rows, row => row.icon), ['gpu', 'memory', 'drive', 'brightness']);
assert.equal(about.systemSections([]).length, 0);
assert.equal(about.usagePercent(22, 30), 73);
assert.equal(about.usagePercent(0, 30), 0);
assert.equal(about.usagePercent(31, 30), null);
assert.equal(about.usagePercent(undefined, 30), null);
assert.equal(about.usagePercent(0, 0), null);

// Configuración de fastfetch: JSONC con la paleta de Theme y los módulos pedidos.
assert.equal(about.sgrColor('#89b4fa'), '38;2;137;180;250');
assert.equal(about.sgrColor('#ff89b4fa'), '38;2;137;180;250', 'alpha prefix is ignored');
assert.equal(about.sgrColor('no'), '39');
const text = about.fastfetchConfig({accent: '#89b4fa', text: '#cdd6f4', muted: '#a6adc8'});
const json = text.split('\n').filter(line => !line.startsWith('//')).join('\n');
const config = JSON.parse(json);
assert.equal(config.logo.type, 'auto');
assert.equal(config.display.color.keys, '38;2;137;180;250');
for (const module of ['host', 'cpu', 'gpu', 'display', 'disk', 'memory', 'swap', 'os', 'kernel', 'wm', 'de',
    'terminal', 'packages', 'theme', 'font']) {
    assert.ok(config.modules.includes(module), module);
}
