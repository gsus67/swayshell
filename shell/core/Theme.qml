pragma Singleton
import QtQuick
import QtCore
import Quickshell
import Quickshell.Io
import "Resolved.js" as Resolved

Singleton {
    id: theme

    property var palette: ({})
    property string source: "swayshell"
    property string iconSet: "auto"
    // Exact installed family; bar.iconFont wins over the theme's, empty means auto.
    property string configuredIconFont: ""
    readonly property string iconFont: configuredIconFont || livePalette.iconFont || palette.iconFont || ""
    property string barLook: "omarchy"
    property string barStyle: "islands"
    property real barOpacity: 1.0
    property real panelOpacity: 1.0
    property string barColor: ""
    property var background: null
    property string panelMode: "dark"
    property string accentChoice: "auto"
    readonly property bool light: panelMode === "light"
    readonly property var bundled: bundledPalette(bundledFile.text())
    readonly property var namedAccents: bundled.namedAccents ?? ({})
    readonly property var accentOptions: ["auto", ...Object.keys(namedAccents)]
    readonly property color clear: "transparent"
    readonly property int borderWidth: 1
    // Config uses CSS #RRGGBBAA; QML color strings use #AARRGGBB.
    readonly property color black: "#000000"
    readonly property color white: "#ffffff"
    readonly property color barTint: background !== null
        ? (background.color === "auto" ? base : background.color === "black" ? black : background.color)
        : omarchy ? base : barColor.length === 9 ? "#" + barColor.slice(7, 9) + barColor.slice(1, 7) : (barColor || base)
    readonly property bool omarchy: barLook === "omarchy"
    readonly property color barForeground: light && contrast(text, barTint) < 4.5 ? contrastingInk(barTint) : text
    readonly property color barAccent: accent
    readonly property color barHover: Qt.rgba(text.r, text.g, text.b, 0.15)
    readonly property color barBackground: light ? Qt.rgba(barTint.r, barTint.g, barTint.b, 1)
        : background !== null
        ? Qt.rgba(barTint.r, barTint.g, barTint.b, background.mode === "solid" ? 1 : background.mode === "glass" ? 0.5 : 0)
        : omarchy ? clear
        : Qt.rgba(barTint.r, barTint.g, barTint.b, barTint.a * barOpacity)
    readonly property color panelBackground: Qt.rgba(base.r, base.g, base.b, panelOpacity)
    readonly property bool flatBar: barStyle === "plano" || barStyle === "flat" || (barStyle === "islands" && omarchy)
    readonly property int barRadius: barStyle === "gotas" ? Math.floor(barHeight / 2) : radius
    readonly property int barBorderWidth: flatBar ? 0 : borderWidth
    readonly property color barBorder: accent
    property int barHeight: 26
    readonly property int controlHeight: omarchy ? barHeight : Math.max(16, barHeight - 4)
    readonly property int barPadding: omarchy ? 8 : Math.max(2, Math.round(spacing / 2))
    readonly property real barControlSpacing: omarchy ? 0 : Math.max(1, barPadding / 2)
    readonly property int barFontSize: Math.max(10, Math.round(barHeight * 0.48))
    readonly property int barIconSlot: omarchy ? 27 : Math.max(12, controlHeight - 4)
    readonly property int barIconCanvas: omarchy ? 16 : barIconSlot
    readonly property int barIconInk: omarchy ? 13 : Math.max(10, Math.round(barIconSlot * 0.78))
    readonly property int barStatusSlot: omarchy ? 21 : controlHeight
    readonly property int workspaceSlot: omarchy ? 19 : controlHeight
    readonly property int workspaceMarkerSize: omarchy ? 10 : 0
    readonly property real workspaceInactiveOpacity: omarchy ? 0.60 : 1
    readonly property real workspaceAbsentOpacity: omarchy ? 1 : 0.45
    readonly property string barFontFamily: fontFamily
    readonly property int panelGap: flatBar ? 0 : spacing

    readonly property color base: tone("base", light ? white : black)
    readonly property color surface: tone("surface", base)
    readonly property color text: tone("text", light ? black : white)
    readonly property color muted: tone("muted", text)
    readonly property color accent: accentColor()
    readonly property color accentText: contrastingInk(accent)
    readonly property color warning: tone("warning", text)
    readonly property color critical: tone("critical", text)
    readonly property int radius: livePalette.radius ?? palette.radius ?? 0
    readonly property int spacing: livePalette.spacing ?? palette.spacing ?? bundled.spacing ?? 8
    readonly property string fontFamily: livePalette.font ?? palette.font ?? "monospace"
    readonly property int bodyFontSize: 13
    readonly property int labelFontSize: 11
    readonly property int glyphMeasureSize: 64
    readonly property int rowHeight: 28
    readonly property int clockPanelWidth: 280
    readonly property int audioPanelWidth: 340
    readonly property int powerPanelWidth: 360
    readonly property int quickSettingsWidth: 390
    readonly property int quickSettingsMaxHeight: 440
    readonly property int networkPanelWidth: 380
    readonly property int networkPanelMaxHeight: 540
    readonly property int audioMarkerSize: 12
    readonly property int sliderHeight: 24
    readonly property int sliderTrackHeight: 3
    readonly property int sliderHandleSize: 11
    readonly property real disabledControlOpacity: 0.55
    readonly property int fieldWidth: 200
    // Start menu dimensions follow the body font and the theme's spacing.
    readonly property int menuTextLimit: 160
    readonly property int menuWidth: Math.round(bodyFontSize * 23)
    readonly property int menuHeight: Math.round(bodyFontSize * 42)
    readonly property int menuWideWidth: Math.round(bodyFontSize * 40)
    readonly property int menuFallbackHeight: menuHeight
    readonly property real menuMaxHeightRatio: 0.9
    readonly property int menuPadding: spacing + Math.round(bodyFontSize / 3)
    readonly property int menuRowInset: spacing
    readonly property int menuHeaderHeight: bodyFontSize + 2 * spacing
    readonly property int menuRowHeight: Math.max(Math.round(bodyFontSize * 3.8), bodyFontSize + 2 * spacing)
    readonly property int menuDetailGap: Math.round(spacing / 3)
    readonly property int menuDetailHeight: Math.max(Math.round(bodyFontSize * 4.45), bodyFontSize + labelFontSize + 2 * spacing + menuDetailGap)
    readonly property int menuDividerHeight: Math.round(bodyFontSize * 1.3)
    readonly property int menuRowSpacing: Math.round(spacing / 2)
    readonly property int menuSectionSpacing: spacing
    readonly property int menuMinHeight: 2 * menuPadding + menuHeaderHeight + menuSectionSpacing + menuRowHeight
    readonly property int shortcutKeyWidth: Math.round(labelFontSize * 11.5)

    readonly property string home: Quickshell.env("HOME") || StandardPaths.writableLocation(StandardPaths.HomeLocation)
    readonly property string configHome: absoluteHome("XDG_CONFIG_HOME", ".config")
    readonly property string stateHome: absoluteHome("XDG_STATE_HOME", ".local/state")
    readonly property var statePalette: source === "omarchy" ? Resolved.omarchyPalette(omarchyState.text()) : ({})
    readonly property var livePalette: source === "swayshell" ? Resolved.paletteOverrides(localFile.text() || legacyFile.text())
        : source === "omarchy" ? (Object.keys(statePalette).length ? statePalette : Resolved.omarchyPalette(omarchyConfig.text()))
        : ({})

    // The bundled palette supplies the same defaults and named accents used by Sway.
    FileView {
        id: bundledFile
        path: Quickshell.shellPath("../themes/catppuccin-mocha.json")
        blockLoading: true
        printErrors: false
    }

    component PaletteFile: FileView {
        watchChanges: true
        printErrors: false
        onFileChanged: reload()
    }

    component OmarchyFile: PaletteFile {
        id: colors
        required property string directory
        path: directory ? directory + "/theme/colors.toml" : ""

        // Omarchy replaces the whole theme directory before writing this marker.
        property FileView marker: FileView {
            path: colors.directory ? colors.directory + "/theme.name" : ""
            printErrors: false
            watchChanges: true
            onFileChanged: colors.reload()
        }
    }

    PaletteFile {
        id: localFile
        path: theme.source === "swayshell" ? theme.configHome + "/swayshell/palette.json" : ""
    }

    PaletteFile {
        id: legacyFile
        path: theme.source === "swayshell" ? theme.configHome + "/swayshell/theme.json" : ""
    }

    OmarchyFile {
        id: omarchyState
        directory: theme.source === "omarchy" ? theme.stateHome + "/omarchy/current" : ""
    }

    OmarchyFile {
        id: omarchyConfig
        directory: theme.source === "omarchy" ? theme.home + "/.config/omarchy/current" : ""
    }

    function absoluteHome(variable: string, fallback: string): string {
        const value = Quickshell.env(variable) || "";
        return value.startsWith("/") ? value : home + "/" + fallback;
    }

    function bundledPalette(value: string): var {
        try {
            const data = JSON.parse(value);
            return Resolved.object(data) ? data : {};
        } catch (error) {
            return {};
        }
    }

    function tone(key: string, fallback: color): color {
        const baseTone = light ? bundled.light?.[key] : (palette[key] ?? bundled[key]);
        return livePalette[key] ?? (baseTone || fallback);
    }

    function accentColor(): color {
        if (Resolved.rgbColor(accentChoice))
            return accentChoice;
        if (Resolved.own(namedAccents, accentChoice))
            return namedAccents[accentChoice][light ? 1 : 0];
        return tone("accent", text);
    }

    function luminance(value: color): real {
        const linear = value => value <= 0.04045 ? value / 12.92 : Math.pow((value + 0.055) / 1.055, 2.4);
        return 0.2126 * linear(value.r) + 0.7152 * linear(value.g) + 0.0722 * linear(value.b);
    }

    function contrast(first: color, second: color): real {
        const a = luminance(first) + 0.05;
        const b = luminance(second) + 0.05;
        return Math.max(a, b) / Math.min(a, b);
    }

    function contrastingInk(fill: color): color {
        return luminance(fill) > 0.179 ? black : white;
    }

    function barControlWidth(contentWidth: real, hasIcon: bool, hasLabel: bool, workspace: bool): real {
        if (!omarchy)
            return Math.max(controlHeight, contentWidth + 2 * barPadding);
        if (workspace)
            return Math.max(workspaceSlot, contentWidth + 4);
        if (hasIcon && !hasLabel)
            return barStatusSlot;
        return Math.max(hasIcon ? barIconSlot : 0, contentWidth + barPadding);
    }

    function plainText(value: string, limit: int): string {
        const clean = value.replace(/[\x00-\x1f\x7f-\x9f\u00ad\u061c\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]/g, "");
        return Array.from(clean).slice(0, limit).join("");
    }
}
