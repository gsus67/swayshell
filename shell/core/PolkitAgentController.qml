import QtQuick
import Quickshell
import Quickshell.Io

// Keeps the separate authentication unit informed over one persistent private Unix socket in the user's runtime
// directory (no processes are launched). A state line {"blocked":bool,"output":string} is written when the
// connection is made, whenever a value changes and every second as the heartbeat, so the agent can tell a
// hung shell from a quiet one and recovers on its own at the next heartbeat after it blocked itself. The agent
// blocks itself when the lines stop. While disconnected the socket is retried every two seconds and the
// outage is logged once.
Scope {
    id: controller
    property string focusedOutput: ""
    property bool blocked: false
    property bool outageReported: false
    property bool attempted: false

    readonly property string runtimeDirectory: Quickshell.env("XDG_RUNTIME_DIR") || ""
    readonly property string socketPath: runtimeDirectory.startsWith("/")
        ? runtimeDirectory + "/swayshell-polkit.sock" : ""

    function dismiss(): void {
        send(JSON.stringify({ blocked: blocked, output: focusedOutput }));
    }

    function send(line: string): void {
        if (!socket.connected)
            return;
        socket.write(line + "\n");
        socket.flush();
    }

    onBlockedChanged: dismiss()
    onFocusedOutputChanged: dismiss()

    Socket {
        id: socket
        path: controller.socketPath
        onConnectedChanged: {
            if (!connected)
                return;
            controller.outageReported = false;
            controller.attempted = false;
            controller.dismiss();
        }
    }

    // Heartbeat over the open socket: the full current state, never a bare keep-alive.
    Timer {
        interval: 1000
        running: socket.connected
        repeat: true
        onTriggered: controller.dismiss()
    }

    // Reconnect after an authentication-service restart, including while locked. It only acts while disconnected.
    Timer {
        interval: 2000
        running: true
        repeat: true
        triggeredOnStart: true
        onTriggered: {
            if (socket.connected)
                return;
            if (controller.socketPath === "") {
                if (!controller.outageReported)
                    console.warn("Polkit: XDG_RUNTIME_DIR no es una ruta absoluta.");
                controller.outageReported = true;
                return;
            }
            if (controller.attempted && !controller.outageReported) {
                console.warn("Polkit: no se pudo contactar con el servicio de autenticación.");
                controller.outageReported = true;
            }
            controller.attempted = true;
            socket.connected = true;
        }
    }
}
