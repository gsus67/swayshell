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
    property string themeName: "retro-terminal"
    readonly property string selectedThemeName: Resolved.canonicalThemeName(themeName)
    // The only Eleven indicator; modules read this instead of the theme name.
    readonly property bool eleven: Resolved.isEleven(selectedThemeName)
    // The only CrystalShell indicator; modules read this instead of the theme name.
    readonly property bool crystal: Resolved.isCrystal(selectedThemeName)
    // Themes with their own calendar and notification centre, history and Do not disturb included.
    readonly property bool notificationCenter: eleven || crystal
    // panels.animation; only Eleven and CrystalShell animate the entrance of panels and Dock,
    // while the fade of the thumbnail notice follows it on every theme.
    property bool panelAnimation: true
    readonly property bool entryAnimation: panelAnimation && (eleven || crystal)
    property string iconSet: "auto"
    // Exact installed family; bar.iconFont wins over the theme's, empty means auto.
    property string configuredIconFont: ""
    property string configuredFont: ""
    readonly property string iconFont: configuredIconFont || livePalette.iconFont || palette.iconFont || selectedTheme.iconFont || ""
    property string barLook: "swayshell"
    property string barStyle: "islands"
    property real barOpacity: 1.0
    property real panelOpacity: 1.0
    property string barColor: ""
    property var background: null
    property string panelBackgroundMode: "auto"
    property var panelTransparency: undefined
    property string panelMode: "dark"
    property string accentChoice: "auto"
    readonly property bool light: (panelMode === "auto" ? palette.panelMode || selectedTheme.panelMode : panelMode) === "light"
    readonly property var bundled: bundledPalette(bundledFile.text())
    readonly property bool hasResolvedTheme: Resolved.object(palette) && Resolved.own(palette, "base")
    readonly property var selectedTheme: {
        if (hasResolvedTheme)
            return bundled;
        if (Resolved.validThemeName(selectedThemeName)) {
            const userData = Resolved.parseTheme(userThemeFile.text());
            if (userData !== null)
                return userData;
            if (selectedThemeName === "retro-terminal")
                return bundled;
            const pkgData = Resolved.parseTheme(bundledThemeFile.text());
            if (pkgData !== null)
                return pkgData;
        }
        return bundledPalette(cieloFile.text());
    }
    readonly property var namedAccents: Resolved.object(palette) && Resolved.object(palette.namedAccents)
        ? palette.namedAccents
        : (Resolved.object(selectedTheme) && Resolved.object(selectedTheme.namedAccents)
            ? selectedTheme.namedAccents
            : (Resolved.object(bundled) && Resolved.object(bundled.namedAccents) ? bundled.namedAccents : ({})))
    readonly property var accentOptions: ["auto", ...Object.keys(namedAccents)]
    readonly property color clear: "transparent"
    // Config uses CSS #RRGGBBAA; QML color strings use #AARRGGBB.
    readonly property color black: "#000000"
    readonly property color white: "#ffffff"
    readonly property color barTint: background !== null
        ? (background.color === "auto" ? base : background.color === "black" ? black : background.color)
        : swayLook ? base : barColor.length === 9 ? "#" + barColor.slice(7, 9) + barColor.slice(1, 7) : (barColor || base)
    readonly property bool swayLook: barLook === "swayshell"
    readonly property color barForeground: light && contrast(text, barTint) < 4.5 ? contrastingInk(barTint) : text
    readonly property color barAccent: accent
    readonly property color barHover: Qt.rgba(barForeground.r, barForeground.g, barForeground.b, 0.15 * barAlpha)
    // Quiet fill marking the active item without taking the accent.
    readonly property color barSoftFill: Qt.rgba(barForeground.r, barForeground.g, barForeground.b, 0.09 * barAlpha)
    readonly property string effectiveBarBackgroundMode: background?.mode === "auto"
        ? palette.barBackgroundMode || selectedTheme.barBackgroundMode || "solid"
        : background?.mode ?? "solid"
    readonly property real barAlpha: background === null ? 1
        : 1 - transparencyPercent(effectiveBarBackgroundMode, background.transparency) / 100
    readonly property color barBackground: background !== null || light
        ? Qt.rgba(barTint.r, barTint.g, barTint.b, barAlpha) : swayLook ? clear
        : Qt.rgba(barTint.r, barTint.g, barTint.b, barTint.a * barOpacity)
    readonly property color barAccentFill: Qt.rgba(accent.r, accent.g, accent.b, barAlpha)
    readonly property string effectivePanelBackgroundMode: panelBackgroundMode === "auto"
        ? effectiveBarBackgroundMode : panelBackgroundMode
    // Existing panelOpacity values supply a fallback until a level is saved.
    readonly property real panelAlpha: 1 - transparencyPercent(effectivePanelBackgroundMode, panelTransparency,
        panelOpacity, true) / 100
    readonly property color panelBackground: Qt.rgba(base.r, base.g, base.b, panelAlpha)
    // Standalone surfaces carry the full opacity of the panel.
    readonly property color surfaceGlass: Qt.rgba(surface.r, surface.g, surface.b, panelAlpha)
    readonly property color accentGlass: Qt.rgba(accent.r, accent.g, accent.b, panelAlpha)
    // Inset fills blend over panelBackground. Reusing panelAlpha for both layers
    // would leave only 4% of the desktop visible at the default glass setting.
    readonly property real panelInsetAlpha: Math.pow(panelAlpha, 4)
    readonly property color panelInsetSurface: Qt.rgba(surface.r, surface.g, surface.b, panelInsetAlpha)
    readonly property color panelInsetAccent: Qt.rgba(accent.r, accent.g, accent.b, panelInsetAlpha)
    readonly property color panelInsetAccentText: contrastingInk(Qt.tint(base, panelInsetAccent))
    readonly property bool flatBar: barStyle === "plano" || barStyle === "flat" || (barStyle === "islands" && swayLook)
    readonly property int barRadius: barStyle === "gotas" ? Math.floor(barHeight / 2) : radius
    readonly property int barBorderWidth: flatBar ? 0 : borderWidth
    readonly property color barBorder: accent
    property int barHeight: 26
    readonly property int controlHeight: swayLook ? barHeight : Math.max(16, barHeight - scaled(4))
    readonly property int barPadding: swayLook ? scaled(8) : Math.max(2, scaled(spacing / 2))
    readonly property real barControlSpacing: swayLook ? 0 : Math.max(1, barPadding / 2)
    // The fixed SwaySH sizes grow with the interface text size (textScale), like the bar height does.
    // Eleven's taller bar also grows them with its height, which already includes the text size
    // (Resolved.scaledBarHeight), so the larger of the two applies: never both multiplied.
    // The bar padding follows the text size only (never barScale), so Eleven's taller bar leaves it as it was.
    // Catppuccin derives text and icons from the height; its padding also follows the text size.
    readonly property real barScale: Math.max(textScale / 100, eleven ? barHeight / 32 : 1)
    readonly property int barFontSize: eleven && swayLook ? Math.max(12, Math.round(barHeight * 0.32))
        : Math.max(10, Math.round(barHeight * 0.48))
    readonly property int barIconSlot: swayLook ? Math.round(27 * barScale) : Math.max(12, controlHeight - scaled(4))
    readonly property int barIconCanvas: swayLook ? Math.round(16 * barScale) : barIconSlot
    readonly property int barIconInk: swayLook ? Math.round(13 * barScale) : Math.max(10, Math.round(barIconSlot * 0.78))
    readonly property int barStatusSlot: swayLook ? Math.round(21 * barScale) : controlHeight
    readonly property int workspaceSlot: swayLook ? Math.round(19 * barScale) : controlHeight
    // Side of the accent square of the current workspace, which holds its number.
    readonly property int workspaceMarkerSize: swayLook ? Math.round(19 * barScale) : 0
    readonly property string barFontFamily: fontFamily
    // Eleven and Crystal float their menu and panels away from the bar, outlined in a neutral tone.
    readonly property bool floatingPanels: eleven || crystal
    readonly property int panelGap: eleven ? 12 : crystal ? 8 : flatBar ? 0 : spacing
    readonly property color panelOutline: Qt.rgba(text.r, text.g, text.b, 0.16)

    function isPanelInset(item): bool {
        for (let ancestor = item; ancestor; ancestor = ancestor.parent) {
            if (ancestor.insetPanelControls === true)
                return true;
        }
        return false;
    }

    function controlFill(item, accented = false): color {
        if (isPanelInset(item))
            return accented ? panelInsetAccent : panelInsetSurface;
        return accented ? accentGlass : surfaceGlass;
    }

    function controlAccentText(item): color {
        return isPanelInset(item) ? panelInsetAccentText : accentText;
    }

    // The widest level of each mode, cut to what the theme keeps readable (glassContrastLimit and barContrastLimit).
    function transparencyLimit(mode: string, panel: bool): int {
        return Math.min(panel ? glassContrastLimit : barContrastLimit,
                        panel ? (mode === "glass" ? 25 : mode === "transparent" ? 32 : 0)
                              : (mode === "glass" ? 80 : mode === "transparent" ? 100 : 0));
    }

    // No blur: the desktop shows through the panel glass, so a theme can only be thinned while every ink keeps
    // 4.5:1 over the panel, a card and an inset fill on a black and on a white desktop. This is the thinnest
    // level (percent, at most the widest panel limit) that does, in the current light or dark mode.
    readonly property var glassAccents: [accent, tone("accent", text),
        ...Object.keys(namedAccents).map(name => namedAccents[name][light ? 1 : 0])]
    readonly property int glassContrastLimit: glassLimit()

    function glassLimit(): int {
        let percent = 0;
        while (percent < 32 && glassFits(percent + 1))
            percent++;
        return percent;
    }

    // Front color at alpha over an opaque back color.
    function mixOver(front: color, alpha: real, back: color): color {
        return Qt.rgba(alpha * front.r + (1 - alpha) * back.r, alpha * front.g + (1 - alpha) * back.g,
                       alpha * front.b + (1 - alpha) * back.b, 1);
    }

    // The ink of a non-text mark under the pointer or the focus (the cards of a grouped icon): `ink` where it
    // keeps 3:1 over `fill` laid on `tint` at `alpha`, on a black and on a white desktop; `fallback` where not.
    function markInk(ink: color, fallback: color, tint: color, alpha: real, fill: color): color {
        for (const desktop of [black, white]) {
            if (contrast(ink, mixOver(fill, fill.a, mixOver(tint, alpha, desktop))) < 3)
                return fallback;
        }
        return ink;
    }

    // markInk for a mark painted at `opacity`: what has to keep 3:1 is the ink as blended with what is
    // under it.
    function fadedMarkInk(ink: color, fallback: color, tint: color, alpha: real, fill: color,
                          opacity: real): color {
        for (const desktop of [black, white]) {
            const under = mixOver(fill, fill.a, mixOver(tint, alpha, desktop));
            if (contrast(mixOver(ink, opacity, under), under) < 3)
                return fallback;
        }
        return ink;
    }

    function glassFits(percent: int): bool {
        const alpha = 1 - percent / 100;
        const insetAlpha = Math.pow(alpha, 4);
        const inks = [text, muted, warning, critical, statusGood, statusWarn, statusBad, ...glassAccents];
        for (const desktop of [black, white]) {
            const panel = mixOver(base, alpha, desktop);
            const backgrounds = [panel, mixOver(surface, alpha, panel), mixOver(surface, insetAlpha, panel)];
            for (const ink of inks) {
                for (const background of backgrounds) {
                    if (contrast(ink, background) < 4.5)
                        return false;
                }
            }
            // Accent fills (accentGlass and panelInsetAccent) carry their own ink.
            for (const fill of glassAccents) {
                if (contrast(contrastingInk(fill), mixOver(fill, alpha, panel)) < 4.5
                        || contrast(contrastingInk(mixOver(fill, insetAlpha, base)), mixOver(fill, insetAlpha, panel)) < 4.5)
                    return false;
            }
        }
        return true;
    }

    // The bar has no blur either. Its limit is the widest level (percent, at most 100) at which its inks (the
    // foreground, muted, warning, critical and every accent), the foreground over its hover fill and the ink of
    // an accent fill keep 4.5:1 over the bar on a black and on a white desktop. 0 means these colors allow no glass.
    readonly property int barContrastLimit: barLimit()

    function barLimit(): int {
        let percent = 0;
        while (percent < 100 && barFits(percent + 1))
            percent++;
        return percent;
    }

    function barFits(percent: int): bool {
        const alpha = 1 - percent / 100;
        const inks = [barForeground, muted, warning, critical, ...glassAccents];
        for (const desktop of [black, white]) {
            const bar = mixOver(barTint, alpha, desktop);
            for (const ink of inks) {
                if (contrast(ink, bar) < 4.5)
                    return false;
            }
            // barHover is the foreground at 15% of the bar alpha. Only the foreground is guaranteed 4.5:1 there.
            // Muted, the accents, warning and critical may lose it (Eleven's muted gives 3.55:1 on it even on an
            // opaque bar), so a bar control writes them over barHover only where barHoverFits says they read
            // (IconButton.stateInk), and marks its state with a form (double, single, dot) otherwise. The
            // Eleven taskbar draws muted, the accent and warning as non-text marks over that fill
            // (tasks/Widget.qml): these keep 3:1 (tests/unit/test_theme.py), not the 4.5:1 of text.
            if (contrast(barForeground, mixOver(barForeground, 0.15 * alpha, bar)) < 4.5)
                return false;
            // barAccentFill carries accentText (the ink the fill gets from contrastingInk).
            for (const fill of glassAccents) {
                if (contrast(contrastingInk(fill), mixOver(fill, alpha, desktop)) < 4.5)
                    return false;
            }
        }
        return true;
    }

    // Whether this ink keeps 4.5:1 over barHover (the fill of a bar control under the pointer or the focus), on
    // a black and on a white desktop. Only the bar foreground always does (barFits); the others depend on the theme.
    // An ink with no opacity (Theme.clear, the glyph a module hides) draws nothing, so there is nothing to
    // read: it fits, and barHoverInk keeps it transparent instead of replacing it with the foreground.
    function barHoverFits(ink: color): bool {
        if (ink.a === 0)
            return true;
        for (const desktop of [black, white]) {
            const bar = mixOver(barTint, barAlpha, desktop);
            if (contrast(ink, mixOver(barForeground, 0.15 * barAlpha, bar)) < 4.5)
                return false;
        }
        return true;
    }

    // The ink a bar control keeps for its state under the pointer or the focus: its own where it reads on
    // barHover, the foreground (which always does) where it does not.
    function barHoverInk(ink: color): color {
        return barHoverFits(ink) ? ink : barForeground;
    }

    function transparencyPercent(mode, value, legacyOpacity = 1, panel = false) {
        // Crystal keeps its glass thinner so that secondary text stays readable without blur.
        const defaultPercent = mode === "glass" ? (crystal ? 16 : panel ? 20 : 40)
            : mode === "transparent" ? (panel ? 28 : 70) : 0;
        const requested = value === undefined ? 100 - (100 - defaultPercent) * legacyOpacity
            : value === "auto" ? defaultPercent : value;
        return Math.min(transparencyLimit(mode, panel), requested);
    }

    readonly property color base: tone("base", light ? white : black)
    readonly property color surface: tone("surface", base)
    readonly property color text: tone("text", light ? black : white)
    readonly property color muted: tone("muted", text)
    readonly property color accent: accentColor()
    readonly property color accentText: contrastingInk(accent)
    property string folderColorChoice: "auto"
    readonly property color folderColor: Resolved.rgbColor(folderColorChoice) ? folderColorChoice : accent
    readonly property color warning: tone("warning", text)
    readonly property color critical: tone("critical", text)
    // Only fixed colors allowed (the exception to "no fixed colors"): status traffic light, never themed.
    // Each token has two literal inks, one for dark and one for light surfaces. They are never read from a
    // theme or palette. The ink with the better contrast against the real `surface` (what is painted, so a
    // theme whose surface does not follow `light`, such as Eleven in dark mode, still gets a readable one) wins.
    // The inks are also deep or pale enough to read (4.5:1) over Crystal's thin glass on a black or a white desktop.
    readonly property color statusGoodForDark: "#4ade80"
    readonly property color statusGoodForLight: "#14532d"
    readonly property color statusWarnForDark: "#facc15"
    readonly property color statusWarnForLight: "#713f12"
    readonly property color statusBadForDark: "#fca5a5"
    readonly property color statusBadForLight: "#991b1b"
    readonly property color statusGood: contrast(statusGoodForDark, surface) >= contrast(statusGoodForLight, surface) ? statusGoodForDark : statusGoodForLight
    readonly property color statusWarn: contrast(statusWarnForDark, surface) >= contrast(statusWarnForLight, surface) ? statusWarnForDark : statusWarnForLight
    readonly property color statusBad: contrast(statusBadForDark, surface) >= contrast(statusBadForLight, surface) ? statusBadForDark : statusBadForLight
    readonly property int radius: livePalette.radius ?? palette.radius ?? selectedTheme.radius ?? 0
    readonly property var shape: Resolved.resolveShape(livePalette, palette, selectedTheme, radius)
    readonly property string switchShape: shape.switchShape
    readonly property int controlRadius: shape.controlRadius
    readonly property int panelRadius: shape.panelRadius
    readonly property int borderWidth: shape.borderWidth
    readonly property string rowStyle: shape.rowStyle
    readonly property int spacing: livePalette.spacing ?? palette.spacing ?? selectedTheme.spacing ?? bundled.spacing ?? 8
    readonly property string fontFamily: configuredFont || livePalette.font || palette.font || selectedTheme.font || "JetBrainsMono Nerd Font"
    // Interface text size in percent (appearance textScale); the panels are sized from the body font.
    property int textScale: 100
    readonly property int bodyFontSize: Math.round(13 * textScale / 100)
    readonly property int labelFontSize: Math.round(11 * textScale / 100)
    // A size in pixels for the base text, grown with it: panels whose size is not derived from the text use this.
    function scaled(size: real): int { return Math.round(size * textScale / 100); }
    readonly property int glyphMeasureSize: 64
    readonly property int rowHeight: 28
    // With a notification centre the clock panel also holds the history.
    // The widths and the maximum heights of the panels grow with the interface text size.
    readonly property int clockPanelWidth: scaled(notificationCenter ? 340 : 280)
    readonly property int notificationListMaxHeight: scaled(220)
    readonly property int audioPanelWidth: scaled(360)
    readonly property int audioPanelMaxHeight: scaled(540)
    readonly property int powerPanelWidth: scaled(360)
    readonly property int quickSettingsWidth: scaled(390)
    readonly property int quickSettingsMaxHeight: scaled(440)
    readonly property int networkPanelWidth: scaled(380)
    readonly property int networkPanelMaxHeight: scaled(540)
    readonly property int audioMarkerSize: 12
    readonly property int sliderHeight: 24
    readonly property int sliderTrackHeight: 3
    readonly property int sliderHandleSize: 11
    readonly property real disabledControlOpacity: 0.55
    readonly property int fieldWidth: scaled(200)
    readonly property int lockBoxWidth: Math.round(bodyFontSize * 20)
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
    readonly property var livePalette: source === "swayshell" ? Resolved.paletteOverrides(localFile.text() || legacyFile.text())
        : ({})

    // The bundled palette supplies the same defaults and named accents used by Sway.
    FileView {
        id: bundledFile
        path: Quickshell.shellPath("../themes/retro-terminal.json")
        blockLoading: true
        printErrors: false
    }

    FileView {
        id: bundledThemeFile
        path: !theme.hasResolvedTheme && Resolved.validThemeName(theme.selectedThemeName) && theme.selectedThemeName !== "retro-terminal"
            ? Quickshell.shellPath("../themes/" + theme.selectedThemeName + ".json") : ""
        blockLoading: true
        printErrors: false
    }

    FileView {
        id: cieloFile
        path: Quickshell.shellPath("../themes/cielo.json")
        blockLoading: true
        printErrors: false
    }

    FileView {
        id: userThemeFile
        path: !theme.hasResolvedTheme && Resolved.validThemeName(theme.selectedThemeName)
            ? theme.configHome + "/swayshell/themes/" + theme.selectedThemeName + ".json" : ""
        blockLoading: true
        watchChanges: true
        printErrors: false
        onFileChanged: reload()
    }

    component PaletteFile: FileView {
        watchChanges: true
        printErrors: false
        onFileChanged: reload()
    }

    PaletteFile {
        id: localFile
        path: theme.source === "swayshell" ? theme.configHome + "/swayshell/palette.json" : ""
    }

    PaletteFile {
        id: legacyFile
        path: theme.source === "swayshell" ? theme.configHome + "/swayshell/theme.json" : ""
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
        const paletteLight = Resolved.object(palette) && Resolved.object(palette.light) ? palette.light : null;
        const selectedLight = Resolved.object(selectedTheme) && Resolved.object(selectedTheme.light) ? selectedTheme.light : null;
        const bundledLight = Resolved.object(bundled) && Resolved.object(bundled.light) ? bundled.light : null;
        const baseTone = light
            ? ((paletteLight && paletteLight[key]) || (selectedLight && selectedLight[key]) || (bundledLight && bundledLight[key]))
            : ((Resolved.object(palette) && palette[key]) || (Resolved.object(selectedTheme) && selectedTheme[key]) || (Resolved.object(bundled) && bundled[key]));
        return (Resolved.object(livePalette) && livePalette[key]) || baseTone || fallback;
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
        if (!swayLook)
            return Math.max(controlHeight, contentWidth + 2 * barPadding);
        if (workspace)
            return Math.max(workspaceSlot, contentWidth + scaled(4));
        if (hasIcon && !hasLabel)
            return barStatusSlot;
        return Math.max(hasIcon ? barIconSlot : 0, contentWidth + barPadding);
    }

    function plainText(value: string, limit: int): string {
        const clean = value.replace(/[\x00-\x1f\x7f-\x9f\u00ad\u061c\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]/g, "");
        return Array.from(clean).slice(0, limit).join("");
    }
}
