import QtQuick
import Quickshell
import Quickshell.Io
import qs.core

ShellRoot {
    id: root

    // The files only change through an update, which ends in `swayshellctl restart`: no hot reload of the
    // QML (and no Quickshell "Config reloaded" popup) over a half-updated tree.
    settings.watchFiles: false

    // Private channel with the main shell: a Unix socket in the user's runtime directory, created with the
    // unit's UMask=0077 (mode 0700, owner only). No network and no processes: the shell keeps one connection open.
    readonly property string runtimeDirectory: Quickshell.env("XDG_RUNTIME_DIR") || ""
    readonly property string socketPath: runtimeDirectory.startsWith("/")
        ? runtimeDirectory + "/swayshell-polkit.sock" : ""
    // A state line is {"blocked":bool,"output":string}; the shell repeats it every second as its heartbeat, so a
    // watchdog block is lifted by the next line. Anything else is ignored.
    readonly property int maximumLine: 256

    function receive(line: string): void {
        if (line.length > maximumLine)
            return;
        let message = null;
        try {
            message = JSON.parse(line);
        } catch (error) {
            return;
        }
        if (message === null || typeof message !== "object"
                || typeof message.blocked !== "boolean" || typeof message.output !== "string")
            return;
        agent.focusedOutput = message.output;
        agent.blocked = message.blocked;
        watchdog.restart();
    }

    PolkitAgentService {
        id: agent
        // Fail closed until the shell supplies the current session-lock state.
        blocked: true
    }

    SocketServer {
        active: root.socketPath !== ""
        path: root.socketPath
        handler: Socket {
            // Fail closed at once when the shell goes away (the watchdog covers a silent but connected one).
            onConnectedChanged: {
                if (!connected)
                    agent.blocked = true;
            }
            parser: SplitParser {
                onRead: line => root.receive(line)
            }
        }
    }

    Component.onCompleted: {
        if (socketPath === "")
            console.warn("Polkit: XDG_RUNTIME_DIR no es una ruta absoluta; el agente queda bloqueado.");
    }

    // A silent or disconnected shell leaves the agent blocked: an unlocked state must be refreshed within 3 s.
    Timer {
        id: watchdog
        interval: 3000
        onTriggered: agent.blocked = true
    }
}
