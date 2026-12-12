pragma Singleton
import QtQuick
import Quickshell

Singleton {
    readonly property var families: Qt.fontFamilies()
    readonly property string nerdFont: findNerdFont(Theme.iconFont, families)
    // "auto" uses Nerd glyphs when a Nerd family is installed, otherwise Unicode.
    readonly property bool useNerd: Theme.iconSet !== "unicode" && nerdFont !== ""
    // Keep symbols covered by both fallback families alongside short Latin labels.
    // Qt supplies a Latin face for labels if the symbol family has no letters.
    readonly property string iconFont: useNerd ? nerdFont
        : families.includes("DejaVu Sans") ? "DejaVu Sans"
        : families.includes("Noto Sans Symbols 2") ? "Noto Sans Symbols 2"
        : families.includes("Symbola") ? "Symbola" : "sans-serif"

    readonly property var unicode: ({
        "about": "i", "keyboard": "K",
        "audio-unavailable": "V?", "audio-muted": "V0", "audio-low": "V1", "audio-medium": "V2", "audio-high": "V3",
        "ethernet": "E", "wifi-low": "◔", "wifi-medium": "◑", "wifi-high": "◕",
        "network-offline": "X", "wifi-off": "W0", "wifi-unavailable": "W?", "locked": "✱", "active": "●",
        "network-qr": "▞", "network-measure": "◴",
        "microphone": "◉", "microphone-muted": "M0",
        "previous": "<", "next": ">",
        "battery": "▰", "battery-empty": "▱", "battery-low": "B1", "battery-medium": "B2", "battery-high": "B3", "battery-charging": "↯", "brightness": "☀︎", "bluetooth": "BT", "nightlight": "◐", "power": "⏻",
        "cpu": "C", "memory": "▤", "gpu": "▣", "temperature": "♨︎",
        "update": "⇧", "timezone": "◷\uFE0E", "firmware": "▩", "apps": "▦", "setup": "✳", "install": "+", "remove": "-", "appearance": "◧\uFE0E",
        "suspend": "Zz", "hibernate": "▧", "logout": "⇨", "reboot": "↻\uFE0E", "gamepad": "\uD83C\uDFAE\uFE0E",
        "download": "⬇\uFE0E", "trash": "🗑\uFE0E", "package": "📦\uFE0E", "web": "🌍\uFE0E",
        "flatpak": "📚\uFE0E", "chat": "🗨\uFE0E", "aur": "⌨\uFE0E", "shell-update": "🔃\uFE0E",
        "system": "🖥\uFE0E", "energy": "⚡\uFE0E", "palette": "🖌\uFE0E", "theme-source": "📂\uFE0E",
        "folder": "📁\uFE0E", "home": "⌂", "drive": "💽\uFE0E", "usb-drive": "🔌\uFE0E",
        "optical-drive": "💿\uFE0E",
        "bar-style": "☷\uFE0E", "background-mode": "◩\uFE0E", "background-color": "💧\uFE0E", "groups": "🧩\uFE0E",
        "clear-groups": "⌫\uFE0E", "user-packages": "👤\uFE0E", "all-packages": "☰\uFE0E", "steam": "🚂\uFE0E",
        "lutris": "🏆\uFE0E", "umu-launcher": "⚗\uFE0E", "run-exe": "⊞\uFE0E", "proton-ge": "🚀\uFE0E",
        "mesa": "⚙\uFE0E", "telegram": "📨\uFE0E", "signal": "🛡\uFE0E", "element": "🔗\uFE0E",
        "whatsapp": "☎\uFE0E", "application": "↗\uFE0E", "apply": "✓\uFE0E", "discard": "✕\uFE0E",
        "system-update": "⤒\uFE0E", "module-toggle": "⏼\uFE0E", "wallpaper": "🖼\uFE0E", "robot": "🤖"
    })
    // Nerd Fonts v3 (stable) codepoints, written as escapes so they stay auditable:
    // Font Awesome 4 (U+F000-F2E0) and Material Design (U+F0001-F1AF0, as surrogate pairs).
    readonly property var nerd: ({
        "about": "", "keyboard": "",
        "audio-unavailable": "󰝟", "audio-muted": "󰖁",
        "audio-low": "", "audio-medium": "", "audio-high": "",
        "ethernet": "󰈀", "wifi-low": "󰤟", "wifi-medium": "󰤢", "wifi-high": "󰤨",
        "network-offline": "󰲛", "wifi-off": "󰤭", "wifi-unavailable": "󰤮", "locked": "󰌾", "active": "●",
        "network-qr": "", "network-measure": "󰓅",
        "microphone": "󰍬", "microphone-muted": "󰍭",
        "previous": "‹", "next": "›",
        "battery": "", "battery-empty": "", "battery-low": "", "battery-medium": "", "battery-high": "", "battery-charging": "", "brightness": "󰃠", "bluetooth": "", "nightlight": "󰖔", "power": "󰐥",
        "cpu": "", "memory": "󰍛", "gpu": "󰢮", "temperature": "",
        "update": "", "timezone": "", "firmware": "", "apps": "", "setup": "", "install": "", "remove": "", "appearance": "",
        "suspend": "", "hibernate": "", "logout": "", "reboot": "\uDB81\uDF09", "gamepad": "\uF11B",
        "download": "\uF019", "trash": "\uF1F8", "package": "\uF187", "web": "\uF0AC",
        "flatpak": "\uDB80\uDF28", "chat": "\uF075", "aur": "\uF120", "shell-update": "\uDB81\uDEB0",
        "system": "\uF108", "energy": "\uF1E6", "palette": "\uF1FC", "theme-source": "\uF07C",
        "folder": "\uF07B", "home": "\uF015", "drive": "\uDB80\uDECA", "usb-drive": "\uF287",
        "optical-drive": "\uDB81\uDDEE",
        "bar-style": "\uF03A", "background-mode": "\uF24D", "background-color": "\uF043", "groups": "\uF0C0",
        "clear-groups": "\uF12D", "user-packages": "\uF007", "all-packages": "\uF0CA", "steam": "\uF1B6",
        "lutris": "\uF091", "umu-launcher": "\uF0C3", "run-exe": "\uF17A", "proton-ge": "\uF135",
        "mesa": "\uF085", "telegram": "\uF1D8", "signal": "\uF132", "element": "\uF0C1",
        "whatsapp": "\uF232", "application": "\uF08E", "apply": "\uF00C", "discard": "\uF00D",
        "system-update": "\uF093", "module-toggle": "\uF204", "wallpaper": "\uF03E", "robot": "\uDB81\uDEA9"
    })

    function findNerdFont(preferred: string, installed: var): string {
        // The private-use icons require a Nerd Font family.
        // "Nerd Font" names win over the short NF/NFM/NFP forms, which may carry a style
        // suffix ("CaskaydiaMono NF Semibold"). Base short names ("Cascadia Mono NF") win
        // over styled weights when both are installed.
        const nerdName = family => /\bNerd Font\b/.test(family);
        const shortBase = family => /^.+ NF[MP]?$/.test(family);
        const shortName = family => /^.+ NF[MP]?( [A-Za-z]+)*$/.test(family);
        if (preferred && installed.includes(preferred) && (nerdName(preferred) || shortName(preferred)))
            return preferred;
        return installed.find(nerdName) || installed.find(shortBase) || installed.find(shortName) || "";
    }

    function batteryIcon(percent: real, charging: bool): string {
        return glyph(charging ? "battery-charging" : percent <= 10 ? "battery-empty"
            : percent <= 30 ? "battery-low" : percent <= 60 ? "battery-medium"
            : percent <= 90 ? "battery-high" : "battery");
    }

    function glyph(name: string): string {
        const set = useNerd ? nerd : unicode;
        return Object.prototype.hasOwnProperty.call(set, name) ? set[name] : "";
    }
}
