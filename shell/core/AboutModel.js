// Datos del panel «Acerca de»: parsers de /etc/os-release y /proc, y generador de la configuración de fastfetch. Funciones puras, sin efectos.

function osReleaseName(text) {
    const values = {};
    String(text).split("\n").forEach(line => {
        const match = /^([A-Z_]+)=(.*)$/.exec(line.trim());
        if (match) values[match[1]] = match[2].replace(/^["']|["']$/g, "");
    });
    return values.PRETTY_NAME || values.NAME || "";
}

function kibToText(kib) {
    const value = Number(kib);
    if (!Number.isFinite(value) || value <= 0) return "";
    if (value >= 1048576) return (value / 1048576).toFixed(1) + " GiB";
    return Math.round(value / 1024) + " MiB";
}

function memoryInfo(text) {
    const match = /^MemTotal:\s+(\d+)/m.exec(String(text));
    return match ? Number(match[1]) : 0;
}

function cpuModel(text) {
    const match = /^model name\s*:\s*(.+)$/m.exec(String(text));
    return match ? match[1].trim() : "";
}

// Filas de respaldo cuando fastfetch no está instalado. Las claves son de i18n.
function fallbackRows(info) {
    return [
        {key: "about.row.system", value: info.os || ""},
        {key: "about.row.kernel", value: info.kernel || ""},
        {key: "about.row.host", value: info.host || ""},
        {key: "about.row.uptime", value: info.uptime || ""},
        {key: "about.row.cpu", value: info.cpu || ""},
        {key: "about.row.gpu", value: info.gpu || ""},
        {key: "about.row.memory", value: kibToText(info.memory)},
        {key: "about.row.disk", value: info.disk || ""},
        {key: "about.row.resolution", value: info.resolution || ""},
        {key: "about.row.shell", value: info.shell || ""},
        {key: "about.row.wm", value: info.wm || ""},
        {key: "about.row.packages", value: info.packages ? String(info.packages) : ""}
    ].filter(row => row.value !== "");
}

function systemSections(rows) {
    const sections = {
        system: {system: "system", kernel: "firmware", host: "home", uptime: "timezone",
            shell: "tools", wm: "apps", packages: "package"},
        hardware: {cpu: "cpu", gpu: "gpu", memory: "memory", disk: "drive", resolution: "brightness"}
    };
    const values = new Map(rows.map(row => [row.key, row.value]));
    return Object.entries(sections).map(([section, icons]) => ({
        title: "about.section." + section,
        rows: Object.entries(icons).map(([id, icon]) => {
            const key = "about.row." + id;
            return {id, key, icon, value: values.get(key)};
        }).filter(row => row.value)
    })).filter(section => section.rows.length > 0);
}

function usagePercent(used, total) {
    return Number.isFinite(total) && Number.isFinite(used) && total > 0 && used >= 0 && used <= total
        ? Math.round(100 * used / total) : null;
}

// Convierte #rrggbb (o #aarrggbb) en secuencia SGR de color verdadero.
function sgrColor(hex) {
    const text = String(hex).replace(/^#/, "").slice(-6);
    if (!/^[0-9a-fA-F]{6}$/.test(text)) return "39";
    const channel = offset => parseInt(text.substr(offset, 2), 16);
    return "38;2;" + channel(0) + ";" + channel(2) + ";" + channel(4);
}

// Configuración de fastfetch con la paleta de Theme. Se escribe solo si el archivo no existe.
function fastfetchConfig(palette) {
    const accent = sgrColor(palette.accent);
    const text = sgrColor(palette.text);
    const muted = sgrColor(palette.muted);
    const config = {
        "$schema": "https://github.com/fastfetch-cli/fastfetch/raw/dev/doc/json_schema.json",
        logo: {type: "auto", padding: {top: 1, right: 3}},
        display: {separator: "  ", color: {keys: accent, title: accent, separator: muted, output: text}},
        modules: [
            "title", "separator",
            "host", "cpu", "gpu", "display", "disk", "memory", "swap",
            "break",
            "os", "kernel", "uptime", "shell", "wm", "de", "terminal", "packages", "theme", "font"
        ]
    };
    return "// Generado por swayshell; puedes editarlo. Solo se crea si no existe.\n"
        + JSON.stringify(config, null, 4) + "\n";
}
