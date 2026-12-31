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
    // bar.thumbnails: off, no window is captured.
    property bool thumbnails: true
    // Keeps the last picture of each window for when it is off screen: for the hover notices and the window picker.
    property bool remember: false
    readonly property var frames: cache.frames
    // Hover notices, window pickers and icon menus on screen.
    property int notices: 0
    // The lock screen of the shell has the session, or is about to.
    property bool locked: false
    readonly property alias paused: cache.paused
    // Reads again after a failed one, so far.
    property int retries: 0
    readonly property alias reading: refresh.running
    readonly property alias treeReader: reader
    readonly property alias thumbnailCache: cache
    // An event that may move windows arrived after the last read was started.
    property bool moved: false

    // A Sway event: its tree is read soon.
    function swayEvent(change: var): void {
        // These move nothing: cancelling for a busy title would put off every capture.
        if (!["title", "mark", "urgent"].includes(change)) {
            moved = true;
            cache.outdated = true;
        }
        retries = 0;
        refresh.start();
    }

    // A failed read would hold every capture until the next event: read again, but only twice.
    function retry(): void {
        if (retries >= 2) return;
        retries++;
        refresh.start();
    }
    onThumbnailsChanged: {
        if (!thumbnails) previews = {};
        refresh.restart();
    }
    property string grouping: "combined"
    property var workspaces: [] // {number, name}, from the tree
    readonly property alias applications: applications
    // Keys in the order the user dragged the icons to; empty until then. It lasts while the shell runs and
    // forgets what is closed. The order of the pins is also saved with them.
    property var order: []
    property bool dragReorder: true
    readonly property var items: Model.arrange(
        Model.items(values, applications.entries, applications.pinnedIds, grouping), order)

    ApplicationService {
        id: applications
        preferencesEnabled: true
    }

    // Resizing sends no event: a hover notice asks for the current geometry.
    function refreshTree(): void {
        refresh.restart();
    }

    function activate(item: var): void {
        if (item.window) dispatch(item.window.id, "focus");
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
        const commands = (item.windows ?? (item.window ? [item.window] : []))
            .filter(window => values.some(value => value.id === window.id))
            .map(window => Model.moveCommand(window.id, workspace))
            .filter(command => command);
        for (const command of Model.groupCommands(commands)) SwayIpc.dispatch(command);
    }

    function dispatch(id: var, action: string): void {
        // Only address containers still present in the latest snapshot.
        const command = Model.command(id, action);
        if (command && values.some(window => window.id === id)) SwayIpc.dispatch(command);
    }

    function togglePinned(item: var): void {
        if (!item.application) return;
        // Once the icons have been ordered, a new pin stays where it is: save its place among the pins.
        // The pinned entry takes the application's first window, so that window's place is the one that counts.
        const first = values.find(window =>
            Model.application(window, applications.entries)?.id === item.application.id);
        const pins = !item.pinned && order.length
            ? items.filter(entry => entry.slot || entry.windows.some(window => window.id === first?.id))
                .map(entry => entry.application.id) : null;
        applications.togglePinned(item.application);
        if (pins) applications.reorderPinned(pins);
    }

    // A drag in the taskbar or the dock: the icon takes the place at `index`.
    function reorder(key: string, index: int): void {
        if (!dragReorder) return;
        const result = Model.reorder(items, key, index);
        if (!result) return;
        const pins = Model.pinnedOrder(result);
        const changed = pins.join("\n") !== Model.pinnedOrder(items).join("\n");
        order = Model.orderKeys(result);
        if (changed) applications.reorderPinned(pins);
    }

    // A new window snapshot; what it closed leaves the remembered order.
    function update(next: var): void {
        const kept = Model.pruneOrder(order,
            Model.items(next, applications.entries, applications.pinnedIds, grouping));
        if (kept.length !== order.length) order = kept;
        values = next;
    }

    function icon(item: var): string {
        return applications.appIcon(item.application ? [item.application.id] : [],
            Model.iconNames(item.window?.appId), "application-x-executable", true);
    }

    ThumbnailCache {
        id: cache
        enabled: service.remember && service.thumbnails
        crops: service.previews
        ids: service.values.map(window => window.id)
        focused: service.values.find(window => window.active)?.id ?? 0
        paused: service.notices > 0 || service.locked
    }

    I3IpcListener {
        subscriptions: ["window", "workspace", "output"]
        onIpcEvent: event => {
            let change;
            try {
                change = JSON.parse(event.data).change;
            } catch (error) {
                change = undefined;
            }
            service.swayEvent(change);
        }
    }

    Timer {
        id: refresh
        interval: 75
        onTriggered: {
            if (reader.busy) restart();
            else if (SwayIpc.socketPath) {
                service.moved = false;
                reader.run(["--raw", "--type", "get_tree"]);
            }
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
            if (code !== 0) {
                service.retry();
                return;
            }
            try {
                const tree = JSON.parse(data);
                const next = Model.windows(tree);
                if (next === null) {
                    service.retry();
                } else {
                    const workspaces = Model.workspaces(tree);
                    if (JSON.stringify(workspaces) !== JSON.stringify(service.workspaces))
                        service.workspaces = workspaces;
                    service.previews = service.thumbnails ? Model.previews(tree) : {};
                    // A new list may rebuild the buttons under the pointer, which would ask again.
                    if (JSON.stringify(next) !== JSON.stringify(service.values)) {
                        if (next.some(window => !service.values.some(previous => previous.id === window.id)))
                            applications.refresh();
                        service.update(next);
                    }
                    // Only a move during the read is missing from this tree: titles that never stop
                    // changing keep another read pending and must not hold the captures.
                    if (!service.moved) cache.outdated = false;
                    // Only after it: a tree that cannot be applied must not restart the count.
                    service.retries = 0;
                }
            } catch (error) {
                // Retain the last complete snapshot, and say why this one was dropped.
                console.warn("swayshell: taskbar: " + error);
                service.retry();
            }
        }
    }
}
