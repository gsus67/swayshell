import QtQuick
import Quickshell
import Quickshell.Io

// swayshellctl asks Yes or No in its own window and removes the module: no terminal. It runs in a unit of
// the user so that the reload of the bar never cuts it short. Modules cannot import Quickshell: this does it
// for them.
Scope {
    id: removal
    property alias command: process.command
    property alias running: process.running
    // Whether systemd-run took the order: false also when it could not even start.
    signal finished(bool success)

    function order(id: string): var {
        const environment = ["XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR", "WAYLAND_DISPLAY", "SWAYSOCK"]
            .map(name => [name, Quickshell.env(name)])
            .filter(pair => pair[1])
            .map(pair => "--setenv=" + pair[0] + "=" + pair[1]);
        return ["/usr/bin/systemd-run", "--user", "--quiet", "--collect",
            "--expand-environment=no", "-p", "NoNewPrivileges=yes", "-p", "UMask=0077",
            // The same limit as the --window calls of shell/core/ModuleManagerWindow.qml.
            "-p", "RuntimeMaxSec=240s", ...environment, "--",
            Quickshell.shellPath("../bin/swayshellctl"), "module", "remove", "--window", "--", id];
    }

    Process {
        id: process
        property bool didStart: false
        onStarted: didStart = true
        onExited: (code, status) => removal.finished(code === 0 && status === 0)
        // A program that cannot be started never exits.
        onRunningChanged: {
            if (running)
                return;
            if (!didStart)
                removal.finished(false);
            didStart = false;
        }
    }
}
