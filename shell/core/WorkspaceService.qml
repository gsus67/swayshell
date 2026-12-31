import QtQuick
import Quickshell
import Quickshell.I3

// Publish plain workspace data and keep Sway IPC operations inside the service.
Scope {
    id: service

    property var occupiedNames: new Set()
    // Quickshell keeps the focus of a removed output, so the focused workspace is followed here.
    property var focus: null // {name, output}
    property int focusEvents: 0
    property int focusEventsAtRead: 0
    readonly property string focusedOutput: focus?.output ?? "" // never I3.focusedMonitor, dangling too
    readonly property var values: I3.workspaces.values.map(workspace => ({
        number: workspace.number,
        name: workspace.name,
        // Never workspace.monitor: Quickshell can keep it dangling after its output is removed.
        monitor: workspace.lastIpcObject?.output ? {name: workspace.lastIpcObject.output} : null,
        focused: focus !== null ? workspace.name === focus.name : workspace.focused,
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

    function focusedWorkspace(tree): var {
        for (const output of tree.nodes ?? []) {
            const pending = (output.nodes ?? []).map(node => [node, node.name]);
            while (pending.length > 0) {
                const [node, name] = pending.pop();
                if (node.focused)
                    return {name: name, output: output.name};
                for (const child of (node.nodes ?? []).concat(node.floating_nodes ?? []))
                    pending.push([child, name]);
            }
        }
        // A panel with keyboard focus leaves no node focused: follow the "focus" lists instead.
        const first = node => (node?.focus ?? []).map(id => (node.nodes ?? []).find(child => child.id === id))
            .find(child => child !== undefined && child.name !== "__i3");
        const output = first(tree);
        const workspace = first(output);
        return workspace ? {name: workspace.name, output: output.name} : null;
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
            if (event.type === "workspace" && change === "focus") {
                const current = JSON.parse(event.data).current;
                if (current?.name && current.output) {
                    service.focus = {name: current.name, output: current.output};
                    service.focusEvents++;
                }
            }
            // Quickshell drops the "move" of a workspace it does not know, as when an output returns.
            if (event.type === "workspace" && change === "move")
                refresh.relist = true;
            if (["new", "close", "move", "floating", "init", "empty", "rename", "reload"].includes(change))
                refresh.start();
        }
    }

    Timer {
        id: refresh

        property bool relist: false

        interval: 75
        onTriggered: {
            if (relist) {
                relist = false;
                I3.refreshWorkspaces();
                I3.refreshMonitors();
            }
            if (treeReader.busy)
                restart();
            else if (I3.socketPath) {
                service.focusEventsAtRead = service.focusEvents;
                treeReader.run(["--raw", "--type", "get_tree"]);
            }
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
                if (tree?.type === "root") {
                    service.occupiedNames = service.occupiedWorkspaceNames(tree);
                    // A focus event received during the read is newer than this tree.
                    if (service.focusEvents === service.focusEventsAtRead)
                        service.focus = service.focusedWorkspace(tree) ?? service.focus;
                }
            } catch (error) {
                // Keep the previous snapshot if the response is incomplete.
            }
        }
    }

    function activate(entry: var, output: var): void {
        if (entry.workspace !== null) {
            I3.workspaces.values.find(workspace => workspace.name === entry.workspace.name
                && workspace.lastIpcObject?.output === output)?.activate();
        } else if (typeof output === "string" && /^[A-Za-z0-9._-]+$/.test(output)
                   && Number.isInteger(entry.number) && entry.number > 0) {
            I3.dispatch("focus output " + output);
            I3.dispatch("workspace number " + entry.number);
        }
    }
}
