import QtQuick
import Quickshell
import Quickshell.Io
import qs.core

ShellRoot {
    id: root

    // Private channel with the main shell: a Unix socket in the user's runtime directory, created with the
    // unit's UMask=0077 (mode 0600). No network and no processes: the shell keeps one connection open.
    readonly property string runtimeDirectory: Quickshell.env("XDG_RUNTIME_DIR") || ""
    readonly property string socketPath: runtimeDirectory.startsWith("/")
        ? runtimeDirectory + "/swayshell-polkit.sock" : ""
    // A state line is {"blocked":bool,"output":string}; "ping" is the shell's heartbeat. Anything else is ignored.
    readonly property int maximumLine: 256

    function receive(line: string): void {
        if (line.length > maximumLine)
            return;
        if (line === "ping") {
            watchdog.restart();
            return;
        }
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
