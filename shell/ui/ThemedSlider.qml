import QtQuick
import QtQuick.Controls.Basic
import qs.core

Slider {
    id: slider
    // A slider on a card needs a track that differs from the card fill.
    property color trackColor: Theme.controlFill(slider)
    implicitHeight: Theme.sliderHeight
    leftPadding: Theme.spacing
    rightPadding: Theme.spacing
    opacity: enabled ? 1 : Theme.disabledControlOpacity

    HoverHandler {
        enabled: slider.enabled
        cursorShape: Qt.PointingHandCursor
    }

    background: Rectangle {
        x: slider.leftPadding
        y: (slider.height - height) / 2
        width: slider.availableWidth
        height: Theme.sliderTrackHeight
        color: slider.trackColor
        radius: Theme.controlRadius

        Rectangle {
            width: slider.visualPosition * parent.width
            height: parent.height
            color: Theme.accent
            radius: Theme.controlRadius
        }
    }

    handle: Rectangle {
        x: slider.leftPadding + slider.visualPosition * (slider.availableWidth - width)
        y: (slider.height - height) / 2
        implicitWidth: Theme.sliderHandleSize
        implicitHeight: Theme.sliderHandleSize
        color: Theme.accent
        radius: Theme.controlRadius
        border.width: slider.visualFocus ? Theme.borderWidth : 0
        border.color: Theme.accentText
    }
}
