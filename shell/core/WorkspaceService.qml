import QtQuick
import Quickshell
import Quickshell.I3

// Publish plain workspace data and keep Sway IPC operations inside the service.
Scope {
    id: service

    property var occupiedNames: new Set()
    readonly property string focusedOutput: I3.focusedMonitor?.name ?? ""
    readonly property var values: I3.workspaces.values.map(workspace => ({
        number: workspace.number,
        name: workspace.name,
        monitor: workspace.monitor ? {name: workspace.monitor.name} : null,
        focused: workspace.focused,
        active: workspace.active,
        urgent: workspace.urgent,
        occupied: occupiedNames.has(workspace.name)
    }))

    function occupiedWorkspaceNames(tree): var {
        const names = new Set();
        const pending = [[tree, null]];
        while (pending.length > 0) {
            const [node, workspace] = pending.pop();
            const name = node.type === "workspace" ? node.name : workspace;
            if (name !== null && (node.type === "con" || node.type === "floating_con")
                    && (node.shell || node.app_id || node.window > 0))
                names.add(name);
            for (const child of node.nodes ?? [])
                pending.push([child, name]);
            for (const child of node.floating_nodes ?? [])
                pending.push([child, name]);
        }
        return names;
    }

    I3IpcListener {
        subscriptions: ["window", "workspace"]
        onIpcEvent: event => {
            let change;
            try {
                change = JSON.parse(event.data).change;
            } catch (error) {
                return;
            }
            if (["new", "close", "move", "floating", "init", "empty", "rename", "reload"].includes(change))
                refresh.start();
        }
    }

    Timer {
        id: refresh

        interval: 75
        onTriggered: {
            if (treeReader.busy)
                restart();
            else if (I3.socketPath)
                treeReader.run(["--raw", "--type", "get_tree"]);
        }
    }

    LocalRunner {
        id: treeReader

        executable: "/usr/bin/swaymsg"
        outputLimit: 4194304
        // swaymsg ships with Sway: it is declared, so the first tree is read without any probe.
        declared: true
        Component.onCompleted: refresh.start()
        onFinished: (code, data) => {
            if (code !== 0)
                return;
            try {
                const tree = JSON.parse(data);
                if (tree?.type === "root")
                    service.occupiedNames = service.occupiedWorkspaceNames(tree);
            } catch (error) {
                // Keep the previous snapshot if the response is incomplete.
            }
        }
    }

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
