import QtQuick
import qs.core

BarModule {
    id: widget
    readonly property var monitor: services?.bluetooth ?? null
    available: monitor !== null && monitor !== undefined && monitor.available
    icon: Icons.glyph("bluetooth")
    tooltip: I18n.t("bluetooth.open")
}
