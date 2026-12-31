import QtQuick
import qs.core

// No consulta nada: el estado lo lee el panel al abrirse.
BarModule {
    id: widget
    icon: Icons.glyph("keyboard")
    tooltip: events.layout !== "" ? I18n.t("keyboard.open", {layout: events.layout})
        : I18n.t("keyboard.open_unread")

    DisplayEvents { id: events }
}
