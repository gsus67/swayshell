import QtQuick
import QtQuick.Controls.Basic
import qs.core

ScrollBar {
    id: scrollBar

    readonly property bool overflowing: size < 1
    readonly property real gutterWidth: visible ? width + Theme.menuRowSpacing : 0

    orientation: Qt.Vertical
    implicitWidth: 8
    padding: 1
    policy: overflowing ? ScrollBar.AlwaysOn : ScrollBar.AsNeeded
    active: overflowing
    visible: overflowing

    HoverHandler {
        enabled: scrollBar.enabled && scrollBar.interactive
        cursorShape: Qt.PointingHandCursor
    }

    background: Rectangle {
        color: Theme.muted
        opacity: 0.22
        radius: width / 2
    }

    contentItem: Rectangle {
        color: Theme.accent
        radius: width / 2
    }
}
