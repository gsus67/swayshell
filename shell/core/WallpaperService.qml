import QtQuick
import Quickshell
import Quickshell.Io

Scope {
    id: service

    readonly property string helper: Quickshell.shellPath("modules/startmenu/wallpapers.py")
    readonly property bool loading: catalogProcess.running
    readonly property bool running: operation.running
    property var images: []
    property var configuredCurrent: ({desktop: null, lock: null})
    readonly property var current: ({
        desktop: catalogEntry(configuredCurrent.desktop),
        lock: catalogEntry(configuredCurrent.lock)
    })
    property bool probeLock: true
    property string lockReason: "settings.working"
    property string messageKey: ""
    signal finished(string action, string message)

    function catalogEntry(entry: var): var {
        if (!entry?.path)
            return entry;
        const image = images.find(item => item.aliases?.includes(entry.path));
        return image ? Object.assign({}, entry, {path: image.path, url: image.url}) : entry;
    }

    function refresh(): void {
        if (!loading)
            catalogProcess.running = true;
    }

    function run(action: string, args: var): void {
        if (running)
            return;
        messageKey = "";
        operation.action = action;
        operation.command = ["/usr/bin/python3", "-B", helper, "session", action, ...args];
        operation.running = true;
    }

    function result(output: string, code: int, status: int): var {
        try {
            if (code === 0 && status === 0)
                return JSON.parse(output);
        } catch (error) {
            return {};
        }
        return {};
    }

    Process {
        id: probe
        command: ["/usr/bin/python3", "-B", service.helper, "probe"]
        running: service.probeLock
        stdout: StdioCollector { id: probeOutput }
        onExited: (code, status) => {
            service.lockReason = service.result(probeOutput.text, code, status).reason ?? "wallpaper.lock_failed";
        }
    }

    Process {
        id: catalogProcess
        command: ["/usr/bin/python3", "-B", service.helper, "catalog"]
        stdout: StdioCollector { id: catalogOutput }
        onExited: (code, status) => {
            const response = service.result(catalogOutput.text, code, status);
            service.images = response.images ?? [];
            if (response.current)
                service.configuredCurrent = response.current;
            if (!response.images)
                service.messageKey = response.message || "wallpaper.operation_failed";
        }
    }

    Process {
        id: operation
        property string action
        stdout: StdioCollector { id: operationOutput }
        onExited: (code, status) => {
            const response = service.result(operationOutput.text, code, status);
            const message = response.message ?? "wallpaper.operation_failed";
            if (action !== "lock") {
                service.messageKey = message;
                if (response.current)
                    service.configuredCurrent = response.current;
                if (action === "apply" || action === "restore")
                    service.refresh();
            }
            service.finished(action, message);
        }
    }
}
