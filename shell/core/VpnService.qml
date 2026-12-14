pragma ComponentBehavior: Bound
import QtQuick
import qs.core

Item {
    id: service

    property var snapshot: ({ tunnels: [], active: null })
    property string launchError: ""
    readonly property bool busy: reader.running || maintenance.launching
    readonly property string iconState: snapshot.active === true ? "active"
        : snapshot.active === false ? "inactive" : "unknown"

    function run(action: string, value = ""): void {
        if (busy)
            return;
        launchError = "";
        reader.arguments = action === "list" ? [action] : [action, value];
        reader.running = true;
    }

    function install(): void {
        if (!busy && snapshot.installable) {
            launchError = "";
            maintenance.run("install-component", "wireguard");
        }
    }

    MaintenanceService {
        id: maintenance
        probeOnStart: false
        data: ({ foot: service.snapshot.installable })
        onLaunchFinished: success => {
            if (!success)
                service.launchError = "startmenu.terminal_failed";
        }
    }

    ScriptProcess {
        id: reader
        script: "../lib/swayshell/vpn.py"
        onExited: code => {
            if (code === 0) {
                try {
                    service.snapshot = JSON.parse(reader.text);
                    return;
                } catch (error) {}
            }
            service.snapshot = { tunnels: [], active: null, message: "vpn.list_failed" };
        }
    }
}
