import QtQuick
import Quickshell
import Quickshell.Io
import qs.core

ShellRoot {
    PolkitAgentService {
        id: agent
        // Fail closed until the shell supplies the current session-lock state.
        blocked: true
    }

    IpcHandler {
        target: "polkit"
        function update(blocked: bool, output: string): void {
            agent.focusedOutput = output;
            agent.blocked = blocked;
            watchdog.restart();
        }
    }

    Timer {
        id: watchdog
        interval: 3000
        onTriggered: agent.blocked = true
    }
}
