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

    // Own monochrome icon for WireGuard tunnels (shell/icons/vpn); tinted with the ink of the control.
    readonly property url wireguardSource: Qt.resolvedUrl("../icons/vpn/wireguard.svg")
    readonly property string wireguardTone: "dark"

    readonly property var unicode: ({
        "about": "i", "keyboard": "K", "warning": "⚠\uFE0E",
        "audio-unavailable": "V?", "audio-muted": "V0", "audio-low": "V1", "audio-medium": "V2", "audio-high": "V3",
        "ethernet": "E", "wifi-low": "◔", "wifi-medium": "◑", "wifi-high": "◕",
        "network-offline": "X", "wifi-off": "W0", "wifi-unavailable": "W?", "locked": "✱", "active": "●",
        "network-qr": "▞", "network-measure": "◴",
        "microphone": "◉", "microphone-muted": "M0",
        "previous": "<", "next": ">", "chevron-up": "▴", "chevron-down": "▾",
        "battery": "▰", "battery-empty": "▱", "battery-low": "B1", "battery-medium": "B2", "battery-high": "B3", "battery-charging": "↯", "battery-unknown": "B?", "brightness": "☀︎", "bluetooth": "BT", "nightlight": "◐", "power": "⏻",
        "brightness-low": "☼", "brightness-medium": "✸", "brightness-high": "✹",
        "cpu": "▣", "memory": "▥", "gpu": "◫", "temperature": "♨︎",
        "update": "⇧", "timezone": "◷\uFE0E", "firmware": "▩", "tools": "⚒\uFE0E", "apps": "▦", "setup": "✳", "install": "+", "remove": "-", "appearance": "◧\uFE0E",
        "suspend": "Zz", "hibernate": "▧", "logout": "⇨", "reboot": "↻\uFE0E", "gamepad": "\uD83C\uDFAE\uFE0E",
        "download": "⬇\uFE0E", "trash": "🗑\uFE0E", "package": "📦\uFE0E", "web": "🌍\uFE0E",
        "flatpak": "📚\uFE0E", "chat": "🗨\uFE0E", "aur": "⌨\uFE0E", "shell-update": "🔃\uFE0E",
        "system": "🖥\uFE0E", "energy": "⚡\uFE0E", "palette": "🖌\uFE0E", "theme-source": "📂\uFE0E",
        "folder": "📁\uFE0E", "home": "⌂", "drive": "💽\uFE0E", "usb-drive": "🔌\uFE0E",
        "optical-drive": "💿\uFE0E",
        "bar-style": "☷\uFE0E", "background-mode": "◩\uFE0E", "background-color": "💧\uFE0E", "groups": "🧩\uFE0E",
        "clear-groups": "⌫\uFE0E", "user-packages": "👤\uFE0E", "all-packages": "☰\uFE0E", "steam": "🚂\uFE0E",
        "lutris": "🏆\uFE0E", "umu-launcher": "⚗\uFE0E", "run-exe": "⊞\uFE0E", "proton-ge": "🚀\uFE0E", "android": "📱\uFE0E",
        "mesa": "⚙\uFE0E", "telegram": "📨\uFE0E", "signal": "🛡\uFE0E", "element": "🔗\uFE0E",
        "whatsapp": "☎\uFE0E", "application": "↗\uFE0E", "apply": "✓\uFE0E", "discard": "✕\uFE0E",
        "checkbox-off": "☐\uFE0E", "checkbox-on": "☑\uFE0E",
        "system-update": "⤒\uFE0E", "module-toggle": "⏼\uFE0E", "wallpaper": "🖼\uFE0E", "robot": "🤖",
        "firewall": "🔥\uFE0E", "shield": "⛨\uFE0E", "port": "⇄\uFE0E", "copy": "❐\uFE0E", "vpn-active": "🔒\uFE0E", "vpn-inactive": "🔓\uFE0E", "vpn-connecting": "⏳\uFE0E",
        "profile-power-saver": "▽", "profile-balanced": "◇", "profile-performance": "△",
        "tool-git": "git", "tool-toolchain": "cc", "tool-python": "Py", "tool-nodejs": "JS", "tool-neovim": "Vi",
        "tool-ripgrep": "rg", "tool-jq": "{}", "tool-gh": "gh", "tool-obs-studio": "Ob", "tool-kdenlive": "Kd",
        "tool-audacity": "Au", "tool-gimp": "Gi", "tool-inkscape": "Is", "tool-krita": "Kr", "tool-blender": "Bl",
        "tool-handbrake": "Hb", "tool-ffmpeg": "ff",
        "tool-firefox": "Fx", "tool-chromium": "Cr", "tool-brave": "Br", "tool-librewolf": "LW",
        "tool-zen": "Ze", "tool-chrome": "Ch", "tool-vivaldi": "Va", "tool-edge": "Ed",
        "tool-nmap": "Nm", "tool-wireshark": "Ws", "tool-hydra": "Hy", "tool-medusa": "Md", "tool-john": "Jn",
        "tool-arp-scan": "Ar",
        "windows-vm": "❖\uFE0E", "terminal": ">_", "text-editor": "✎", "video": "▶\uFE0E", "font": "Aa",
        "notifications": "🔔\uFE0E", "notifications-off": "🔕\uFE0E",
        "orientation-0": "▭", "orientation-90": "↷\uFE0E", "orientation-180": "⇅\uFE0E", "orientation-270": "↶\uFE0E",
        "system-menu": "◈"
    })
    // Nerd Fonts v3 (stable) codepoints, written as escapes so they stay auditable:
    // Font Awesome 4 (U+F000-F2E0) and Material Design (U+F0001-F1AF0, as surrogate pairs).
    readonly property var nerd: ({
        "about": "", "keyboard": "", "warning": "\uF071",
        "audio-unavailable": "󰝟", "audio-muted": "󰖁",
        "audio-low": "", "audio-medium": "", "audio-high": "",
        "ethernet": "󰈀", "wifi-low": "󰤟", "wifi-medium": "󰤢", "wifi-high": "󰤨",
        "network-offline": "󰲛", "wifi-off": "󰤭", "wifi-unavailable": "󰤮", "locked": "󰌾", "active": "●",
        "network-qr": "", "network-measure": "󰓅",
        "microphone": "󰍬", "microphone-muted": "󰍭",
        "previous": "‹", "next": "›", "chevron-up": "\uF077", "chevron-down": "\uF078",
        "battery": "\uDB80\uDC79", "battery-empty": "\uDB80\uDC8E", "battery-low": "\uDB80\uDC7B", "battery-medium": "\uDB80\uDC7E", "battery-high": "\uDB80\uDC81", "battery-charging": "\uDB80\uDC84", "battery-unknown": "\uDB80\uDC91", "brightness": "󰃠", "bluetooth": "", "nightlight": "󰖔", "power": "󰐥",
        "brightness-low": "\uDB80\uDCDD", "brightness-medium": "\uDB80\uDCDE", "brightness-high": "\uDB80\uDCDF",
        "cpu": "\uDB80\uDF5B", "memory": "\uF2DB", "gpu": "\uDB82\uDCAE", "temperature": "",
        "update": "", "timezone": "", "firmware": "", "tools": "\uF0AD", "apps": "", "setup": "", "install": "", "remove": "", "appearance": "",
        "suspend": "", "hibernate": "", "logout": "", "reboot": "\uDB81\uDF09", "gamepad": "\uF11B",
        "download": "\uF019", "trash": "\uF1F8", "package": "\uF187", "web": "\uF0AC",
        "flatpak": "\uDB80\uDF28", "chat": "\uF075", "aur": "\uF120", "shell-update": "\uDB81\uDEB0",
        "system": "\uF108", "energy": "\uF1E6", "palette": "\uDB80\uDFD8", "theme-source": "\uF07C",
        "folder": "\uF07B", "home": "\uF015", "drive": "\uDB80\uDECA", "usb-drive": "\uF287",
        "optical-drive": "\uDB81\uDDEE",
        "bar-style": "\uF03A", "background-mode": "\uF24D", "background-color": "\uF043", "groups": "\uF0C0",
        "clear-groups": "\uF12D", "user-packages": "\uF007", "all-packages": "\uF0CA", "steam": "\uF1B6",
        "lutris": "\uF091", "umu-launcher": "\uF0C3", "run-exe": "\uF17A", "proton-ge": "\uF135", "android": "\uF10B",
        "mesa": "\uF085", "telegram": "\uF1D8", "signal": "\uF132", "element": "\uF0C1",
        "whatsapp": "\uF232", "application": "\uF08E", "apply": "\uF00C", "discard": "\uF00D",
        "checkbox-off": "\uF096", "checkbox-on": "\uF046",
        "system-update": "\uF093", "module-toggle": "\uF204", "wallpaper": "\uF03E", "robot": "\uDB81\uDEA9",
        "firewall": "\uF06D", "shield": "\uDB81\uDC98", "port": "\uF0E8", "copy": "\uF0C5", "vpn-active": "\uF023", "vpn-inactive": "\uF09C", "vpn-connecting": "\uF252",
        "profile-power-saver": "\uF06C", "profile-balanced": "\uF24E", "profile-performance": "\uF0E7",
        "tool-git": "\uF1D3", "tool-toolchain": "\uDB82\uDCEA", "tool-python": "\uDB80\uDF20",
        "tool-nodejs": "\uDB80\uDF99", "tool-neovim": "\uF121", "tool-ripgrep": "\uF002", "tool-jq": "\uDB81\uDE26",
        "tool-gh": "\uF09B", "tool-obs-studio": "\uF192", "tool-kdenlive": "\uF008", "tool-audacity": "\uF025",
        "tool-gimp": "\uF0D0", "tool-inkscape": "\uF040", "tool-krita": "\uF1FC", "tool-blender": "\uF1B2",
        "tool-handbrake": "\uF0EC", "tool-ffmpeg": "\uF1C8",
        "tool-firefox": "\uF269", "tool-chromium": "\uDB80\uDEAF", "tool-brave": "\uF1B0", "tool-librewolf": "\uF21B",
        "tool-zen": "\uF10C", "tool-chrome": "\uF268", "tool-vivaldi": "\uDB81\uDD9F", "tool-edge": "\uF282",
        "tool-nmap": "\uF140", "tool-wireshark": "\uF1FE", "tool-hydra": "\uF084", "tool-medusa": "\uF13E",
        "tool-john": "\uF069", "tool-arp-scan": "\uF1E0",
        "windows-vm": "\uDB81\uDDB3", "terminal": "\uDB80\uDD8D", "text-editor": "\uF15C", "video": "\uF03D", "font": "\uF031",
        "notifications": "\uF0F3", "notifications-off": "\uF1F6",
        "orientation-0": "\uF2D0", "orientation-90": "\uF01E", "orientation-180": "\uF0DC", "orientation-270": "\uF0E2",
        "system-menu": "◈"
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

    function batteryIconName(percent: real, charging: bool, status = ""): string {
        const connected = charging || status === "Charging" || status === "Not charging" || status === "Full";
        return connected ? "battery-charging" : percent <= 10 ? "battery-empty"
            : percent <= 30 ? "battery-low" : percent <= 60 ? "battery-medium"
            : percent <= 90 ? "battery-high" : "battery";
    }

    function batteryIcon(percent: real, charging: bool, status = ""): string {
        return glyph(batteryIconName(percent, charging, status));
    }

    function brightnessIcon(percent: real): string {
        return glyph(percent <= 33 ? "brightness-low" : percent <= 66 ? "brightness-medium" : "brightness-high");
    }

    function glyph(name: string): string {
        const set = useNerd ? nerd : unicode;
        return Object.prototype.hasOwnProperty.call(set, name) ? set[name] : "";
    }

    function moduleGlyph(id: string): string {
        const names = {startmenu: "apps", workspaces: "bar-style", clock: "timezone",
            audio: "audio-high", network: "wifi-high", quicksettings: "setup", vpn: "vpn-inactive",
            tray: "chevron-up"};
        const name = Object.prototype.hasOwnProperty.call(names, id) ? names[id] : id;
        return glyph(name) || glyph("module-toggle");
    }
}
