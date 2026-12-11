pragma Singleton
import QtQuick
import Quickshell

Singleton {
    property var palette: ({})
    property string iconSet: "auto"
    // Exact installed family; bar.iconFont wins over the theme's, empty means auto.
    property string iconFont: ""
    property string barLook: "omarchy"
    property var omarchyColors: ({})
    property string barStyle: "islands"
    property real barOpacity: 1.0
    property real panelOpacity: 1.0
    property string barColor: ""
    // Config uses CSS #RRGGBBAA; QML color strings use #AARRGGBB.
    readonly property color barTint: barColor.length === 9
        ? "#" + barColor.slice(7, 9) + barColor.slice(1, 7) : (barColor || base)
    readonly property bool omarchy: barLook === "omarchy"
    readonly property color barForeground: omarchy ? (omarchyColors.foreground ?? "#e8eff7") : text
    readonly property color barAccent: omarchy ? (omarchyColors.accent ?? "#ffffff") : accent
    readonly property color barHover: omarchy
        ? Qt.rgba(barForeground.r, barForeground.g, barForeground.b, 0.10) : surface
    readonly property color barBackground: omarchy ? "transparent"
        : Qt.rgba(barTint.r, barTint.g, barTint.b, barTint.a * barOpacity)
    readonly property color panelBackground: Qt.rgba(base.r, base.g, base.b, panelOpacity)
    readonly property bool flatBar: omarchy || barStyle === "flat"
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
    readonly property string barFontFamily: omarchy ? "monospace" : fontFamily
    readonly property int barRadius: flatBar ? 0 : Math.min(radius, Math.round(barHeight / 3))
    readonly property int controlRadius: omarchy ? 0 : Math.min(itemRadius, Math.round(controlHeight / 3))
    readonly property int itemRadius: radius
    readonly property int panelGap: flatBar ? 0 : spacing

    readonly property color base: palette.base ?? "transparent"
    readonly property color surface: palette.surface ?? "transparent"
    readonly property color text: palette.text ?? "white"
    readonly property color muted: palette.muted ?? text
    readonly property color accent: palette.accent ?? text
    readonly property color accentText: palette.accentText ?? "black"
    readonly property color warning: palette.warning ?? accent
    readonly property color critical: palette.critical ?? warning
    readonly property int radius: palette.radius ?? 12
    readonly property int spacing: palette.spacing ?? 8
    readonly property string fontFamily: palette.font ?? "sans-serif"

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
