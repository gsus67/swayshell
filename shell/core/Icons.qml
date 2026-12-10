pragma Singleton
import QtQuick
import Quickshell

Singleton {
    readonly property var families: Qt.fontFamilies()
    readonly property string nerdFont: findNerdFont(Theme.iconFont, families)
    readonly property bool useNerd: Theme.iconSet === "nerd" && nerdFont !== ""
    readonly property string iconFont: useNerd ? nerdFont
        : (Theme.iconSet === "unicode" && families.includes(Theme.iconFont) ? Theme.iconFont
           : families.includes("Noto Sans Symbols 2") ? "Noto Sans Symbols 2" : "sans-serif")

    readonly property var unicode: ({
        "audio-unavailable": "∅", "audio-muted": "🔇", "audio-low": "🔈", "audio-medium": "🔉", "audio-high": "🔊",
        "ethernet": "↔", "wifi-low": "▂", "wifi-medium": "▂▄", "wifi-high": "▂▄▆",
        "network-offline": "×", "locked": "🔒", "active": "●",
        "previous": "‹", "next": "›",
        "battery": "▰", "battery-charging": "⚡", "brightness": "☀", "bluetooth": "ᛒ", "nightlight": "☾", "power": "⏻",
        "cpu": "⚙", "memory": "▤", "gpu": "▣", "temperature": "♨"
    })
    readonly property var nerd: ({
        "audio-unavailable": "󰝟", "audio-muted": "󰝟", "audio-low": "󰕿", "audio-medium": "󰖀", "audio-high": "󰕾",
        "ethernet": "󰈀", "wifi-low": "󰤟", "wifi-medium": "󰤢", "wifi-high": "󰤨",
        "network-offline": "󰤭", "locked": "󰌾", "active": "●",
        "previous": "‹", "next": "›",
        "battery": "󰁹", "battery-charging": "󰂄", "brightness": "󰃠", "bluetooth": "󰂯", "nightlight": "󰖔", "power": "󰐥",
        "cpu": "", "memory": "", "gpu": "󰢮", "temperature": ""
    })

    function findNerdFont(preferred: string, installed: var): string {
        if (preferred && installed.includes(preferred))
            return preferred;
        return installed.find(family => /Nerd Font/.test(family)) || "";
    }

    function glyph(name: string): string {
        const set = useNerd ? nerd : unicode;
        return Object.prototype.hasOwnProperty.call(set, name) ? set[name] : "";
    }
}
