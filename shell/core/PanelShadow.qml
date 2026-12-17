pragma ComponentBehavior: Bound
import QtQuick

// Soft shadow made of fading rings around its parent: nothing is painted behind a translucent surface.
Repeater {
    id: shadow

    property bool cast: false
    // How far the rings reach past the parent.
    readonly property int extent: 10

    model: cast ? extent : 0

    Rectangle {
        required property int index

        objectName: "panelShadow"
        anchors.fill: parent
        anchors.margins: -(index + 1)
        color: Theme.clear
        radius: Theme.panelRadius + index + 1
        border.width: 1
        border.color: Qt.rgba(0, 0, 0, 0.09 * Math.pow(1 - index / shadow.extent, 2))
    }
}
