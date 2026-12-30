import QtQuick
import qs.core

// The bar of a long task: a real amount when the source gives one, a moving piece otherwise.
Rectangle {
    id: track

    // 0 to 100; negative while the amount of work is unknown.
    property real percent: -1
    property bool running: false
    property bool failed: false
    property string description: ""
    readonly property bool unknown: percent < 0 && !failed
    // What assistive technology reads as the value of the bar; none while the amount is unknown.
    readonly property var value: percent < 0 ? undefined : Math.min(100, percent)
    readonly property real minimumValue: 0
    readonly property real maximumValue: 100

    implicitHeight: Theme.scaled(8)
    radius: Theme.controlRadius
    color: Qt.rgba(Theme.text.r, Theme.text.g, Theme.text.b, 0.16)
    clip: true
    Accessible.role: Accessible.ProgressBar
    Accessible.name: Theme.plainText(description, 128)
    // Said as text too: not every Qt version reads the value of a progress bar.
    Accessible.description: percent < 0 ? "" : Math.round(value) + " %"

    Rectangle {
        id: fill
        objectName: "progressFill"
        // 0 to 1 along the track: x follows the width, which may arrive after the animation starts.
        property real travel: 0
        x: track.unknown ? travel * (track.width + width) - width : 0
        width: track.unknown ? track.width / 4
            : track.percent < 0 ? track.width : track.width * Math.min(100, track.percent) / 100
        height: track.height
        radius: track.radius
        color: track.failed ? Theme.critical : Theme.accent
        visible: !track.unknown || track.running

        NumberAnimation on travel {
            running: track.unknown && track.running
            loops: Animation.Infinite
            from: 0
            to: 1
            duration: 1600
        }
    }
}
