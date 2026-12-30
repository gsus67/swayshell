import QtQuick
import Quickshell
import Quickshell.I3
import qs.core
import "TaskbarModel.js" as Model

Scope {
    id: service
    property var values: []
    // Window id → part of its output that shows it. Apart from `values`: geometry never rebuilds the task list.
    property var previews: ({})
    property string grouping: "combined"
    readonly property var workspaces: I3.workspaces.values.filter(workspace => workspace.name)
        .map(workspace => ({number: workspace.number, name: workspace.name}))
    readonly property alias applications: applications
    readonly property var items: Model.items(values, applications.entries, applications.pinnedIds, grouping)

    ApplicationService {
        id: applications
        preferencesEnabled: true
    }

    // Resizing sends no event: a hover notice asks for the current geometry.
    function refreshTree(): void {
        refresh.restart();
    }

    function activate(item: var): void {
        const target = Model.focusTarget(item);
        if (target) dispatch(target.id, "focus");
        else if (item.application) applications.launch(item.application);
    }

    function secondaryActivate(item: var): void {
        if (Model.opensWindow(item)) open(item);
        else close(item);
    }

    function open(item: var): void {
        if (item.application) applications.launch(item.application, null, !!item.window);
    }

    function close(item: var): void {
        for (const window of item.windows ?? (item.window ? [item.window] : [])) dispatch(window.id, "kill");
    }

    function move(item: var, workspace: var): void {
        if (!workspaces.some(entry => entry.name === workspace)) return;
        for (const window of item.windows ?? (item.window ? [item.window] : [])) {
            const command = Model.moveCommand(window.id, workspace);
            if (command && values.some(value => value.id === window.id)) I3.dispatch(command);
        }
    }

    function dispatch(id: var, action: string): void {
        // Only address containers still present in the latest snapshot.
        const command = Model.command(id, action);
        if (command && values.some(window => window.id === id)) I3.dispatch(command);
    }

    function togglePinned(item: var): void {
        if (item.application) applications.togglePinned(item.application);
    }

    function icon(item: var): string {
        return applications.appIcon(item.application ? [item.application.id] : [],
            Model.iconNames(item.window?.appId), "application-x-executable", true);
    }

    I3IpcListener {
        subscriptions: ["window", "workspace", "output"]
        onIpcEvent: refresh.start()
    }

    Timer {
        id: refresh
        interval: 75
        onTriggered: {
            if (reader.busy) restart();
            else if (I3.socketPath) reader.run(["--raw", "--type", "get_tree"]);
        }
    }

    LocalRunner {
        id: reader
        executable: "/usr/bin/swaymsg"
        outputLimit: Model.TREE_OUTPUT_LIMIT
        // swaymsg ships with Sway: it is declared, so the first tree is read without any probe.
        declared: true
        Component.onCompleted: refresh.restart()
        onFinished: (code, data) => {
            if (code !== 0) return;
            try {
                const tree = JSON.parse(data);
                const next = Model.windows(tree);
                if (next !== null) {
                    service.previews = Model.previews(tree);
                    // A new list may rebuild the buttons under the pointer, which would ask again.
                    if (JSON.stringify(next) === JSON.stringify(service.values)) return;
                    if (next.some(window => !service.values.some(previous => previous.id === window.id)))
                        applications.refresh();
                    service.values = next;
                }
            } catch (error) {
                // Retain the last complete snapshot on a failed IPC response.
            }
        }
    }
}
