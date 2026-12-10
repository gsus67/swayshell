import QtQuick
import qs.core
import qs.ui

Item {
    id: module

    required property var settings
    required property var screen
    required property var services

    property bool available: true
    property string icon: ""
    property string text: ""
    property string tooltip: ""
    property string visualState: ""
    property bool hasPanel: false
    readonly property bool hasContent: icon !== "" || text !== ""

    signal togglePanel()

    implicitWidth: hasContent ? defaultButton.implicitWidth : 0
    implicitHeight: defaultButton.implicitHeight

    IconButton {
        id: defaultButton

        anchors.fill: parent
        radius: Theme.barRadius
        visible: module.hasContent
        label: [module.icon, module.text].filter(value => value !== "").join(" ")
        description: module.tooltip
        interactive: module.hasPanel
        highlighted: module.visualState === "active"
        urgent: module.visualState === "warning"
        onClicked: module.togglePanel()
    }
}
