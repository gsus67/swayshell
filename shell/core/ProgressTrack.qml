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

    implicitHeight: Theme.scaled(8)
    radius: Theme.controlRadius
    color: Qt.rgba(Theme.text.r, Theme.text.g, Theme.text.b, 0.16)
    clip: true
    Accessible.role: Accessible.ProgressBar
    Accessible.name: Theme.plainText(description, 128)

    Rectangle {
        id: fill
        objectName: "progressFill"
        width: track.unknown ? track.width / 4
            : track.percent < 0 ? track.width : track.width * Math.min(100, track.percent) / 100
        height: track.height
        radius: track.radius
        color: track.failed ? Theme.critical : Theme.accent
        visible: !track.unknown || track.running

        NumberAnimation on x {
            running: track.unknown && track.running
            loops: Animation.Infinite
            from: -track.width / 4
            to: track.width
            duration: 1600
            // The animation leaves x where it stopped; a known amount starts at the left edge.
            onRunningChanged: if (!running) fill.x = 0
        }
    }
}
