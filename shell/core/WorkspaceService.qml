import QtQuick
import Quickshell.I3

// Publish plain workspace data and keep Sway IPC operations inside the service.
QtObject {
    readonly property string focusedOutput: I3.focusedMonitor?.name ?? ""
    readonly property var values: I3.workspaces.values.map(workspace => ({
        number: workspace.number,
        name: workspace.name,
        monitor: workspace.monitor ? {name: workspace.monitor.name} : null,
        focused: workspace.focused,
        active: workspace.active,
        urgent: workspace.urgent
    }))

    function activate(entry: var, output: var): void {
        if (entry.workspace !== null) {
            I3.workspaces.values.find(workspace => workspace.name === entry.workspace.name
                && workspace.monitor?.name === output)?.activate();
        } else if (typeof output === "string" && /^[A-Za-z0-9._-]+$/.test(output)
                   && Number.isInteger(entry.number) && entry.number > 0) {
            I3.dispatch("focus output " + output);
            I3.dispatch("workspace number " + entry.number);
        }
    }
}
