import QtQuick
import qs.core

BarModule {
    id: widget
    readonly property var monitor: services?.brightness
    available: monitor !== null && monitor !== undefined && monitor.available
    icon: available ? Icons.brightnessIcon(monitor.percent) : ""
    tooltip: I18n.t("brightness.open", {percent: monitor?.percent ?? 0})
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
