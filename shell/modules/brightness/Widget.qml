import QtQuick
import qs.core

BarModule {
    id: widget
    readonly property var monitor: services.brightness
    available: monitor !== null && monitor !== undefined && monitor.available
    icon: Icons.glyph("brightness")
    text: available ? (monitor.percent + "%") : ""
    tooltip: "Brillo · clic para abrir"
    MouseArea {
        anchors.fill: parent
        acceptedButtons: Qt.NoButton
        onWheel: wheel => {
            if (widget.monitor && wheel.angleDelta.y !== 0)
                widget.monitor.adjust(wheel.angleDelta.y > 0 ? 1 : -1);
            wheel.accepted = true;
        }
    }
}
