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
        : families.includes("Noto Sans Symbols 2") ? "Noto Sans Symbols 2" : "sans-serif"

    readonly property var unicode: ({
        "about": "i", "keyboard": "K",
        "audio-unavailable": "V?", "audio-muted": "V0", "audio-low": "V1", "audio-medium": "V2", "audio-high": "V3",
        "ethernet": "E", "wifi-low": "◔", "wifi-medium": "◑", "wifi-high": "◕",
        "network-offline": "X", "wifi-off": "W0", "wifi-unavailable": "W?", "locked": "✱", "active": "●",
        "microphone": "◉", "microphone-muted": "M0",
        "previous": "<", "next": ">",
        "battery": "▰", "battery-empty": "▱", "battery-low": "B1", "battery-medium": "B2", "battery-high": "B3", "battery-charging": "↯", "brightness": "☀︎", "bluetooth": "BT", "nightlight": "◐", "power": "⏻",
        "cpu": "C", "memory": "▤", "gpu": "▣", "temperature": "♨︎",
        "update": "⇧", "timezone": "◷", "firmware": "▩", "apps": "▦", "setup": "✳", "install": "+", "remove": "-", "appearance": "◧",
        "suspend": "Zz", "hibernate": "▧", "logout": "⇨", "reboot": "R", "gamepad": "\uD83C\uDFAE\uFE0E"
    })
    // Nerd Fonts v3 (stable) codepoints, written as escapes so they stay auditable:
    // Font Awesome 4 (U+F000-F2E0) and Material Design (U+F0001-F1AF0, as surrogate pairs).
    readonly property var nerd: ({
        "about": "", "keyboard": "",
        "audio-unavailable": "󰝟", "audio-muted": "󰖁", "audio-low": "", "audio-medium": "", "audio-high": "",
        "ethernet": "󰈀", "wifi-low": "󰤟", "wifi-medium": "󰤢", "wifi-high": "󰤨",
        "network-offline": "󰲛", "wifi-off": "󰤭", "wifi-unavailable": "󰤮", "locked": "󰌾", "active": "●",
        "microphone": "󰍬", "microphone-muted": "󰍭",
        "previous": "‹", "next": "›",
        "battery": "", "battery-empty": "", "battery-low": "", "battery-medium": "", "battery-high": "", "battery-charging": "", "brightness": "󰃠", "bluetooth": "", "nightlight": "󰖔", "power": "󰐥",
        "cpu": "", "memory": "󰍛", "gpu": "󰢮", "temperature": "",
        "update": "", "timezone": "", "firmware": "", "apps": "", "setup": "", "install": "", "remove": "", "appearance": "",
        "suspend": "", "hibernate": "", "logout": "", "reboot": "", "gamepad": "\uF11B"
    })

    function findNerdFont(preferred: string, installed: var): string {
        // Only real Nerd families carry the PUA icons; "omarchy" and plain text fonts do not.
        // "Nerd Font" names win over the short NF/NFM/NFP forms, which may carry a style
        // suffix ("CaskaydiaMono NF Semibold").
        const nerdName = family => /\bNerd Font\b/.test(family);
        const shortName = family => /^.+ NF[MP]?( [A-Za-z]+)*$/.test(family);
        if (preferred && installed.includes(preferred) && (nerdName(preferred) || shortName(preferred)))
            return preferred;
        return installed.find(nerdName) || installed.find(shortName) || "";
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
