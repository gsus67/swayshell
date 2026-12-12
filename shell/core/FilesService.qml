import QtQuick
import Quickshell
import qs.core

Scope {
    id: files

    property bool active: false
    property var units: []
    property string listError: ""
    property string actionError: ""
    readonly property bool loading: !loaded && reader.running
    readonly property bool busy: mounter.running || maintenance.launching || maintenance.loading
    property bool loaded: false
    signal opened()

    function refresh(): void {
        if (!reader.running)
            reader.running = true;
    }

    function prepareOpen(): bool {
        if (busy)
            return false;
        actionError = "";
        if (maintenance.data.thunar)
            return true;
        if (maintenance.data.component_install && maintenance.data.foot)
            maintenance.run("install-component", "thunar");
        else
            actionError = "startmenu.thunar_missing";
        return false;
    }

    function launchFiles(path: string): void {
        if (!maintenance.openFiles(path))
            actionError = "startmenu.launch_failed";
    }

    function openHome(): void {
        if (prepareOpen())
            launchFiles("");
    }

    function openUnit(device: string): void {
        const unit = units.find(entry => entry.dispositivo === device);
        if (!loaded || !unit || !prepareOpen())
            return;
        if (unit.montada && unit.montaje) {
            launchFiles(unit.montaje);
        } else {
            mounter.device = device;
            mounter.running = true;
        }
    }

    onActiveChanged: {
        if (active) {
            loaded = false;
            listError = "";
            actionError = "";
            maintenance.refresh();
            refresh();
        }
    }

    Timer {
        interval: 2000
        repeat: true
        running: files.active
        onTriggered: files.refresh()
    }

    ScriptProcess {
        id: reader
        script: "../lib/swayshell/disks.py"
        arguments: ["list"]
        onExited: code => {
            try {
                const next = code === 0 ? JSON.parse(reader.text) : null;
                if (!Array.isArray(next)) {
                    files.listError = "startmenu.disks_failed";
                    return;
                }
                if (JSON.stringify(next) !== JSON.stringify(files.units))
                    files.units = next;
                files.loaded = true;
                files.listError = "";
            } catch (error) {
                files.listError = "startmenu.disks_failed";
            }
        }
    }

    ScriptProcess {
        id: mounter
        property string device: ""
        script: "../lib/swayshell/disks.py"
        arguments: ["mount", device]
        onExited: code => {
            let path = "";
            try {
                if (code === 0)
                    path = JSON.parse(mounter.text).montaje ?? "";
            } catch (error) {
                path = "";
            }
            if (path)
                files.launchFiles(path);
            else
                files.actionError = "startmenu.disk_mount_failed";
            files.refresh();
        }
    }

    MaintenanceService {
        id: maintenance
        probeOnStart: false
        onLaunchFinished: (success, isFiles) => {
            if (success)
                files.opened();
            else
                files.actionError = isFiles ? "startmenu.launch_failed" : "startmenu.terminal_failed";
        }
    }
}
