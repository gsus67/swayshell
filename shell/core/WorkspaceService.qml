import QtQuick
import Quickshell
import Quickshell.I3

// Publish plain workspace data and keep Sway IPC operations inside the service.
Scope {
    id: service

    property var occupiedNames: new Set()
    // Quickshell keeps the focus of a removed output, so the focused workspace is followed here.
    property var followedWorkspace: null // {id, output}: a rename keeps the id
    property int focusEvents: 0
    property int focusEventsAtRead: 0
    readonly property string focusedOutput: followedWorkspace?.output ?? "" // never I3.focusedMonitor, dangling too
    // Id of the workspace each output shows, by output name: the first of its "focus" list in the
    // tree, then the "focus" events. Quickshell's own flag reads the monitor it keeps for the workspace.
    property var shown: ({})
    property var shownDuringRead: ({}) // from the events a tree being read may not include yet
    readonly property var values: I3.workspaces.values.map(workspace => {
        const output = workspace.lastIpcObject?.output ?? "";
        const focused = followedWorkspace !== null ? workspace.lastIpcObject?.id === followedWorkspace.id : workspace.focused;
        return {
            number: workspace.number,
            name: workspace.name,
            // Never workspace.monitor: Quickshell can keep it dangling after its output is removed.
            monitor: output ? {name: output} : null,
            focused: focused,
            // Until the tree or an event names the one of its output, the listed "visible" tells.
            active: shown[output] !== undefined ? shown[output] === workspace.lastIpcObject.id
                : focused || workspace.lastIpcObject?.visible === true,
            urgent: workspace.urgent,
            occupied: occupiedNames.has(workspace.name)
        };
    })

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
            const pending = (output.nodes ?? []).map(node => [node, node.id]);
            while (pending.length > 0) {
                const [node, id] = pending.pop();
                if (node.focused)
                    return {id: id, output: output.name};
                for (const child of (node.nodes ?? []).concat(node.floating_nodes ?? []))
                    pending.push([child, id]);
            }
        }
        // A panel with keyboard focus leaves no node focused: follow the "focus" lists instead.
        const first = node => (node?.focus ?? []).map(id => (node.nodes ?? []).find(child => child.id === id))
            .find(child => child !== undefined && child.name !== "__i3");
        const output = first(tree);
        const workspace = first(output);
        return workspace ? {id: workspace.id, output: output.name} : null;
    }

    function shownWorkspaces(tree): var {
        const visible = {};
        for (const output of tree.nodes ?? []) {
            const ids = (output.nodes ?? []).map(node => node.id);
            const first = (output.focus ?? []).find(child => ids.includes(child)) ?? ids[0];
            if (first !== undefined)
                visible[output.name] = first;
        }
        return visible;
    }

    function applyTree(tree): void {
        const occupied = occupiedWorkspaceNames(tree);
        const visible = shownWorkspaces(tree);
        const focused = focusedWorkspace(tree);
        service.occupiedNames = occupied;
        // A focus event received during the read is newer than this tree.
        service.shown = Object.assign(visible, service.shownDuringRead);
        if (service.focusEvents === service.focusEventsAtRead)
            service.followedWorkspace = focused ?? service.followedWorkspace;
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
                let current;
                try {
                    current = JSON.parse(event.data).current;
                } catch (error) {
                    return;
                }
                if (current?.id && current.output) {
                    const entry = {[current.output]: current.id};
                    service.followedWorkspace = {id: current.id, output: current.output};
                    service.focusEvents++;
                    service.shown = Object.assign({}, service.shown, entry);
                    service.shownDuringRead = Object.assign({}, service.shownDuringRead, entry);
                }
            }
            // Quickshell drops the "move" of a workspace it does not know, as when an output returns,
            // and keeps the old name after a "rename": both need the workspaces listed again.
            if (event.type === "workspace" && ["move", "rename"].includes(change))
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
                // Only the workspaces: listing the monitors again makes Quickshell read the workspace
                // each one showed, which it may have deleted already (an empty one that a move closed).
                I3.refreshWorkspaces();
            }
            if (treeReader.busy)
                restart();
            else if (I3.socketPath) {
                service.focusEventsAtRead = service.focusEvents;
                service.shownDuringRead = {};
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
                if (tree?.type === "root")
                    service.applyTree(tree);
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
