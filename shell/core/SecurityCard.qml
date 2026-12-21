import QtQuick

// Surface shared by the Security cards. Colours come only from Theme tokens;
// the card shows content and runs nothing by itself.
Rectangle {
    radius: Theme.controlRadius
    color: Theme.surfaceGlass
    border.width: Theme.borderWidth
    border.color: Qt.alpha(Theme.muted, 0.3)
}
