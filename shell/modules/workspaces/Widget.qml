pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui
import "WorkspaceModel.js" as WorkspaceModel

BarModule {
    id: widget

    // Positioners can drop their implicit size when the bar is hidden.
    readonly property size buttonSizes: {
        let width = 0;
        let height = 0;
        const positioner = vertical ? buttonColumn : buttonRow;
        for (const button of positioner.children) {
            if (button === workspaceRepeater)
                continue;
            width += (width > 0 ? Theme.barControlSpacing : 0) + button.implicitWidth;
            height += (height > 0 ? Theme.barControlSpacing : 0) + button.implicitHeight;
        }
        return Qt.size(width, height);
    }
    implicitWidth: vertical ? (available ? Theme.controlHeight : 0) : buttonSizes.width
    implicitHeight: vertical ? buttonSizes.height : Theme.controlHeight
    available: workspaceButtons.length > 0

    readonly property int count: Number.isInteger(widget.settings.count)
                                 && widget.settings.count >= 1 && widget.settings.count <= 10
                                 ? widget.settings.count : 5
    readonly property var workspaceButtons: WorkspaceModel.buttons(widget.services?.workspaces?.values ?? [],
                                                                  count, widget.screen.name)

    Row {
        id: buttonRow

        anchors.fill: parent
        spacing: Theme.barControlSpacing
    }

    Column {
        id: buttonColumn

        anchors.fill: parent
        spacing: Theme.barControlSpacing
    }

    Repeater {
        id: workspaceRepeater

        parent: widget.vertical ? buttonColumn : buttonRow
        model: widget.workspaceButtons

        IconButton {
            required property var modelData

            readonly property var workspace: modelData.workspace
            readonly property bool inUse: highlighted || occupied

            compact: true
            workspaceIndicator: true
            occupied: workspace?.occupied === true
            width: widget.vertical ? buttonColumn.width : implicitWidth
            height: widget.vertical ? implicitHeight : buttonRow.height
            elideLabel: widget.vertical
            radius: Theme.controlRadius
            label: Theme.plainText(modelData.label, 16)
            description: workspace ? Theme.plainText(workspace.name, 128) : label
            stateDescription: [highlighted ? I18n.t("workspaces.current")
                : occupied ? I18n.t("workspaces.in_use") : "",
                urgent ? I18n.t("workspaces.urgent") : ""].filter(text => text !== "").join(", ")
            highlighted: workspace !== null && workspace.active
            urgent: workspace !== null && workspace.urgent
            // This border is all that tells the current urgent one apart: a theme's borderWidth of 0 cannot
            // erase it. An accent fill does not change under the pointer or the focus: a border shows them.
            border.width: highlighted && urgent ? Math.max(1, Theme.borderWidth)
                : accentFilled && (hovered || activeFocus) ? Math.max(1, Theme.scaled(1)) : 0
            border.color: accentFilled ? Theme.accentText : focusRing
            // An empty workspace takes the muted ink, never a faded label: a faded ink would fall under the
            // 4.5:1 that the bar keeps for Theme.muted. One in use also has a line (IconButton.occupied).
            contentColor: inUse ? Theme.barForeground : Theme.muted
            onClicked: if (!widget.suppressClick)
                widget.services?.workspaces?.activate(modelData, widget.screen.name)
        }
    }
}
