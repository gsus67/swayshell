import QtQuick
import qs.core

BarModule {
    id: widget
    readonly property var audio: services.audio
    available: audio !== null && audio.available
    icon: audio ? audio.icon : ""
    text: audio && audio.sinkReady ? audio.percentage + "%" : ""
    tooltip: I18n.t(audio && audio.sinkReady ? "audio.tooltip" : "audio.no_device")

    // The standard BarModule button continues to handle left click and keyboard.
    MouseArea {
        anchors.fill: parent
        acceptedButtons: Qt.MiddleButton
        onClicked: if (widget.audio) widget.audio.toggleMute(widget.audio.sink)
        onWheel: wheel => {
            if (widget.audio && wheel.angleDelta.y !== 0)
                widget.audio.adjust(wheel.angleDelta.y);
            wheel.accepted = true;
        }
    }
}
