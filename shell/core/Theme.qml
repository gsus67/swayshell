pragma Singleton
import QtQuick
import Quickshell

Singleton {
    property var palette: ({})
    property string barStyle: "islands"
    readonly property bool flatBar: barStyle === "flat"
    readonly property int barRadius: flatBar ? 0 : radius
    readonly property int itemRadius: radius
    readonly property int panelGap: flatBar ? 0 : spacing

    readonly property color base: palette.base ?? "transparent"
    readonly property color surface: palette.surface ?? "transparent"
    readonly property color text: palette.text ?? "white"
    readonly property color muted: palette.muted ?? text
    readonly property color accent: palette.accent ?? text
    readonly property color accentText: palette.accentText ?? "black"
    readonly property color warning: palette.warning ?? accent
    readonly property int radius: palette.radius ?? 12
    readonly property int spacing: palette.spacing ?? 8
    readonly property string fontFamily: palette.font ?? "sans-serif"

    function plainText(value: string, limit: int): string {
        const clean = value.replace(/[\x00-\x1f\x7f-\x9f\u00ad\u061c\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]/g, "");
        return Array.from(clean).slice(0, limit).join("");
    }
}
