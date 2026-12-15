import QtQuick
import Quickshell
import Quickshell.Io

// Only IPC runs inside the hardened shell; authentication runs in its own unit.
Scope {
    id: controller
    property string focusedOutput: ""
    property bool blocked: false
    property bool pending: false

    function dismiss(): void {
        sync();
    }

    function sync(): void {
        pending = true;
        if (!sender.running) {
            pending = false;
            sender.command = ["/usr/bin/quickshell", "ipc", "-p",
                Quickshell.shellPath("polkit.qml"), "call", "polkit", "update",
                String(blocked), focusedOutput];
            sender.running = true;
        }
    }

    onBlockedChanged: sync()
    onFocusedOutputChanged: sync()
    Component.onCompleted: sync()

    Process {
        id: sender
        onExited: (code, status) => {
            if (code !== 0)
                console.warn("Polkit: no se pudo contactar con el servicio de autenticación.");
            if (controller.pending)
                controller.sync();
        }
    }

    // Reconnect after an authentication-service restart, including while locked.
    Timer {
        interval: 1000
        running: true
        repeat: true
        onTriggered: controller.sync()
    }
}
