import QtQuick
import qs.core

// Chevron that opens the panel with the hidden tray icons and the modules moved behind it.
BarModule {
    id: widget

    readonly property var tray: services?.tray ?? null

    // The chevron points away from the bar.
    icon: Icons.glyph(barPosition === "bottom" ? "chevron-up" : barPosition === "top" ? "chevron-down"
        : barPosition === "left" ? "next" : "previous")
    tooltip: I18n.t("tray.show_hidden")
    available: (tray?.items.length ?? 0) > 0 || (services?.overflow?.length ?? 0) > 0
    visualState: tray?.attention ? "warning" : ""
}
