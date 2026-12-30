import QtQuick
import qs.core
import qs.ui

Item {
    id: module

    required property var settings
    required property var screen
    required property var services

    property real minimumWidth: 0
    property bool available: true
    property string icon: ""
    // Optional image drawn instead of the glyph once it has loaded (the glyph shows until then); "dark" or "light" tints it with the ink.
    property url iconSource: ""
    property string iconTone: ""
    // The host enables the standard label for built-in modules that display values.
    property bool showText: false
    property bool vertical: false
    property string text: ""
    // Second line of the standard button, shown together with the label.
    property string detailText: ""
    // Edge of the screen holding the bar: "top", "bottom", "left" or "right".
    property string barPosition: "top"
    // Gap between the bar and its screen edge.
    property int barMargin: 0
    property string tooltip: ""
    property color contentColor: Theme.barForeground
    // What the ink means (IconButton.stateKind): "warning", "critical", "accent" or "" (no state).
    property string stateKind: ""
    property bool suppressClick: false
    property string visualState: ""
    property bool hasPanel: false
    // Ids of the loose modules whose status this one already shows: the bar hides them while it is on screen.
    property var replaces: []
    // Ids of the loose modules whose panel this one opens when they do not fit on the bar; it never hides them.
    property var standsBy: []
    readonly property bool hasContent: icon !== "" || (showText && text !== "")

    signal togglePanel()

    implicitWidth: hasContent ? Math.max(minimumWidth, defaultButton.implicitWidth) : 0
    implicitHeight: defaultButton.implicitHeight

    IconButton {
        id: defaultButton

        anchors.fill: parent
        compact: true
        radius: Theme.controlRadius
        visible: module.hasContent
        icon: module.icon
        iconSource: module.iconSource
        iconTone: module.iconTone
        label: module.showText && (!module.vertical || module.icon === "") ? module.text : ""
        elideLabel: module.vertical
        detail: module.showText && !module.vertical ? module.detailText : ""
        contentColor: module.contentColor
        stateKind: module.stateKind
        description: module.tooltip
        interactive: module.hasPanel
        staticDisplay: !module.hasPanel
        highlighted: module.visualState === "active"
        urgent: module.visualState === "warning"
        onClicked: module.togglePanel()
    }
}
