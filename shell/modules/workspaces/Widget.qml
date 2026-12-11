pragma ComponentBehavior: Bound
import QtQuick
import Quickshell.I3
import qs.core
import qs.ui
import "WorkspaceModel.js" as WorkspaceModel

BarModule {
    id: widget

    // A Row can drop its implicit width when the bar window is hidden.
    implicitWidth: {
        let width = 0;
        for (const button of buttons.children) {
            if (button !== workspaceRepeater)
                width += (width > 0 ? buttons.spacing : 0) + button.implicitWidth;
        }
        return width;
    }
    available: workspaceButtons.length > 0

    readonly property int count: Number.isInteger(widget.settings.count)
                                 && widget.settings.count >= 1 && widget.settings.count <= 10
                                 ? widget.settings.count : 5
    readonly property var workspaceButtons: WorkspaceModel.buttons(widget.services.workspaces.values,
                                                                  count, widget.screen.name)

    Row {
        id: buttons

        anchors.fill: parent
        spacing: Theme.barControlSpacing

        Repeater {
            id: workspaceRepeater

            model: widget.workspaceButtons

            IconButton {
                required property var modelData

                readonly property var workspace: modelData.workspace

                compact: true
                workspaceIndicator: true
                height: buttons.height
                radius: Theme.controlRadius
                label: Theme.plainText(modelData.label, 16)
                description: workspace ? Theme.plainText(workspace.name, 128) : label
                highlighted: workspace !== null && workspace.active
                urgent: workspace !== null && workspace.urgent
                opacity: workspace !== null ? 1 : Theme.workspaceAbsentOpacity
                onClicked: {
                    if (widget.suppressClick)
                        return;
                    if (workspace !== null)
                        workspace.activate();
                    else if (typeof widget.screen.name === "string"
                             && /^[A-Za-z0-9._-]+$/.test(widget.screen.name)) {
                        I3.dispatch("focus output " + widget.screen.name);
                        I3.dispatch("workspace number " + modelData.number);
                    }
                }
            }
        }
    }
}
