import QtQuick
import QtQuick.Controls.Basic
import qs.core

Slider {
    id: slider
    implicitHeight: Theme.sliderHeight
    leftPadding: Theme.spacing
    rightPadding: Theme.spacing
    opacity: enabled ? 1 : Theme.disabledControlOpacity

    background: Rectangle {
        x: slider.leftPadding
        y: (slider.height - height) / 2
        width: slider.availableWidth
        height: Theme.sliderTrackHeight
        color: Theme.surface
        radius: Theme.radius

        Rectangle {
            width: slider.visualPosition * parent.width
            height: parent.height
            color: Theme.accent
            radius: Theme.radius
        }
    }

    handle: Rectangle {
        x: slider.leftPadding + slider.visualPosition * (slider.availableWidth - width)
        y: (slider.height - height) / 2
        implicitWidth: Theme.sliderHandleSize
        implicitHeight: Theme.sliderHandleSize
        color: Theme.accent
        radius: Theme.radius
        border.width: slider.visualFocus ? Theme.borderWidth : 0
        border.color: Theme.accentText
    }
}
