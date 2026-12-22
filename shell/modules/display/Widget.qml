import QtQuick
import qs.core

// No consulta nada: el estado lo lee el panel al abrirse.
BarModule {
    id: widget
    icon: Icons.glyph("system")
    tooltip: events.layout !== "" ? I18n.t("display.open", {layout: events.layout})
        : I18n.t("display.open_unread")

    DisplayEvents { id: events }
}
