.pragma library

// Icons packaged in shell/icons/system (see shell/icons/CREDITS). Keys are theme icon names or swayshell
// entry ids; values are file names in that folder. Apps without an icon in that folder (fastfetch, firefox) and
// the font glyphs of the Icons singleton are not listed: they use the system theme or the glyph.
var FILES = {
    "thunar": "thunar.svg", "org.xfce.thunar": "thunar.svg",
    "mousepad": "mousepad.svg", "org.xfce.mousepad": "mousepad.svg",
    "mpv": "mpv.svg", "foot": "foot.svg", "imv": "imv.png", "btop": "btop.svg", "chromium": "chromium.png",
    "system-file-manager": "system-file-manager.svg", "utilities-terminal": "utilities-terminal.svg",
    "accessories-text-editor": "accessories-text-editor.svg",
    "web-browser": "web-browser.svg", "internet-web-browser": "web-browser.svg",
    "image-x-generic": "image-x-generic.svg",
    "video-x-generic": "video-x-generic.svg", "multimedia-video-player": "video-x-generic.svg",
    "computer": "computer.svg",
    "swayshell-windows-vm": "swayshell-windows-vm.svg", "org.swayshell.windowsvm": "swayshell-windows-vm.svg",
    "application-x-executable": "application-x-executable.svg",
    "swayshell-android": "swayshell-android.svg"
};

// Near-black colour icons, by packaged file or theme name: they vanish on a dark panel without a fill behind
// them. Not every icon gets it: a fill lowers the contrast of a mid-tone logo, and the monochrome marks are
// inked with the text colour instead (IconImage).
var DARK = ["inkscape", "org.inkscape.Inkscape", "obs-studio", "com.obsproject.Studio"];

// source: an icon URL (file:///…/name.png or image://icon/name).
function needsFill(source) {
    const path = String(source ?? "").split("?")[0];
    const name = path.slice(path.lastIndexOf("/") + 1).replace(/\.(png|svg|xpm)$/, "");
    return DARK.indexOf(name) >= 0;
}

function packagedFile(name) {
    return typeof name === "string" && Object.prototype.hasOwnProperty.call(FILES, name) ? FILES[name] : "";
}

// names: icon names or file:/// sources, most specific first. options.base is the URL of shell/icons/system/,
// options.theme(name) returns a theme icon source or "", options.themeFirst lets the theme and explicit sources
// win over packaged icons (user applications), and options.generic is a packaged name used only when nothing
// else matched. Explicit sources and theme names keep their order. Nothing here reaches the network or storage.
function resolve(names, options) {
    const settings = options ?? {};
    const list = (Array.isArray(names) ? names : [names])
        .filter(name => typeof name === "string" && name !== "");
    const packaged = name => packagedFile(name) ? settings.base + packagedFile(name) : "";
    const positional = name => name.startsWith("file:///") ? name
        : settings.theme ? settings.theme(name) || "" : "";
    const tiers = settings.themeFirst ? [positional, packaged] : [packaged, positional];
    for (const tier of tiers) {
        for (const name of list) {
            const source = tier(name);
            if (source)
                return source;
        }
    }
    const generic = settings.generic ?? "";
    return generic ? packaged(generic) || positional(generic) : "";
}
