import QtQuick
import qs.core

// No consulta nada: el estado lo lee el panel al abrirse.
BarModule {
    id: widget
    icon: Icons.glyph("system")
    tooltip: I18n.t("display.open")
}
