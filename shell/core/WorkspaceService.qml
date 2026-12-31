import QtQuick
import Quickshell
import Quickshell.I3
import "TaskbarModel.js" as Model

// Publish plain workspace data and keep Sway IPC operations inside the service.
Scope {
    id: service

    property var listed: [] // {id, number, name, output, urgent}, from the tree
    property var occupiedNames: new Set()
    property var followedWorkspace: null // {id, output}: a rename keeps the id
    property int focusEvents: 0
    property int focusEventsAtRead: 0
    readonly property string focusedOutput: followedWorkspace?.output ?? ""
    // Id of the workspace each output shows, by output name: the first of its "focus" list in the
    // tree, then the "focus" events.
    property var shown: ({})
    property var shownDuringRead: ({}) // from the events a tree being read may not include yet
    property var listedDuringRead: ({}) // by id, the areas of those events
    // Reads again after a failed one, so far.
    property int retries: 0
    // Never Quickshell's I3.workspaces: see SwayIpc (#641).
    readonly property var values: listed.map(workspace => ({
        number: workspace.number,
        name: workspace.name,
        monitor: {name: workspace.output},
        focused: followedWorkspace?.id === workspace.id,
        active: shown[workspace.output] === workspace.id,
        urgent: workspace.urgent,
        occupied: occupiedNames.has(workspace.name)
    }))

    // A tree node or the "current" of an event.
    function workspaceEntry(node, output): var {
        return {id: node.id, number: node.num, name: node.name, output: output, urgent: node.urgent === true};
    }

    // The area of an event is listed at once: until the next tree, none would be marked as the current one.
    function publishWorkspace(current): void {
        const entry = workspaceEntry(current, current.output);
        const known = service.listed.some(workspace => workspace.id === entry.id);
        service.listed = known ? service.listed.map(workspace => workspace.id === entry.id ? entry : workspace)
            : service.listed.concat([entry]);
        service.listedDuringRead = Object.assign({}, service.listedDuringRead, {[entry.id]: entry});
    }

    // A failed read would leave the areas as they were until the next event: read again, but only twice.
    function retry(): void {
        if (retries >= 2) return;
        retries++;
        refresh.start();
    }

    function listedWorkspaces(tree): var {
        const result = [];
        for (const output of tree.nodes ?? []) {
            if (output.name === "__i3")
                continue;
            for (const node of output.nodes ?? []) {
                if (node.type === "workspace")
                    result.push(workspaceEntry(node, output.name));
            }
        }
        return result;
    }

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
        const listed = listedWorkspaces(tree);
        const occupied = occupiedWorkspaceNames(tree);
        const visible = shownWorkspaces(tree);
        const focused = focusedWorkspace(tree);
        for (const entry of Object.values(service.listedDuringRead)) {
            if (!listed.some(workspace => workspace.id === entry.id))
                listed.push(entry);
        }
        service.listed = listed;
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
            if (event.type === "workspace" && ["init", "focus", "empty"].includes(change)) {
                let current;
                try {
                    current = JSON.parse(event.data).current;
                } catch (error) {
                    return;
                }
                if (change === "empty") {
                    // Closed during a read: the tree that does not have it is right.
                    delete service.listedDuringRead[current?.id];
                } else if (current?.id && current.output) {
                    service.publishWorkspace(current);
                    if (change === "focus") {
                        const entry = {[current.output]: current.id};
                        service.followedWorkspace = {id: current.id, output: current.output};
                        service.focusEvents++;
                        service.shown = Object.assign({}, service.shown, entry);
                        service.shownDuringRead = Object.assign({}, service.shownDuringRead, entry);
                    }
                }
            }
            if (["new", "close", "move", "floating", "init", "empty", "rename", "reload", "urgent"].includes(change)) {
                service.retries = 0;
                refresh.start();
            }
        }
    }

    Timer {
        id: refresh

        interval: 75
        onTriggered: {
            if (treeReader.busy)
                restart();
            else if (SwayIpc.socketPath) {
                service.focusEventsAtRead = service.focusEvents;
                service.shownDuringRead = {};
                service.listedDuringRead = {};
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
            if (code !== 0) {
                service.retry();
                return;
            }
            try {
                const tree = JSON.parse(data);
                if (tree?.type !== "root")
                    return service.retry();
                service.applyTree(tree);
                // Only after it: a tree that cannot be applied must not restart the count.
                service.retries = 0;
            } catch (error) {
                // Keep the previous snapshot if the response is incomplete.
                service.retry();
            }
        }
    }

    function activate(entry: var, output: var): void {
        if (entry.workspace !== null) {
            const found = service.listed.find(workspace => workspace.name === entry.workspace.name
                && workspace.output === output);
            if (found)
                SwayIpc.dispatch("workspace " + Model.quoteName(found.name));
        } else if (typeof output === "string" && /^[A-Za-z0-9._-]+$/.test(output)
                   && Number.isInteger(entry.number) && entry.number > 0) {
            // One command: two swaymsg processes could run out of order.
            SwayIpc.dispatch("focus output " + output + "; workspace number " + entry.number);
        }
    }
}
