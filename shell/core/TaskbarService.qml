import QtQuick
import Quickshell
import Quickshell.I3
import qs.core
import "TaskbarModel.js" as Model

Scope {
    id: service
    property var values: []
    readonly property alias applications: applications
    readonly property var items: Model.items(values, applications.entries, applications.pinnedIds)

    ApplicationService {
        id: applications
        preferencesEnabled: true
    }

    function activate(item: var): void {
        if (item.window) dispatch(item.window.id, "focus");
        else if (item.application) applications.launch(item.application);
    }

    function close(item: var): void {
        if (item.window) dispatch(item.window.id, "kill");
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
        outputLimit: 4194304
        onCheckedChanged: if (exists) refresh.restart()
        onFinished: (code, data) => {
            if (code !== 0) return;
            try {
                const next = Model.windows(JSON.parse(data));
                if (next !== null) service.values = next;
            } catch (error) {
                // Retain the last complete snapshot on a failed IPC response.
            }
        }
    }
}
