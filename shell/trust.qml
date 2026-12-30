import QtQuick
import Quickshell
import qs.core

// The Yes/No authorization of an external module, in a process of its own that swayshellctl starts and waits
// for. The only answer is the exit code: 42 for Yes, anything else (also a failure to load) is No. No socket,
// answer file or IPC.
ShellRoot {
    id: root

    // The files only change through an update: no hot reload of the QML over a half-updated tree.
    settings.watchFiles: false

    readonly property var request: parse(Quickshell.env("SWAYSHELL_TRUST_REQUEST") || "")

    function parse(text: string): var {
        let data = null;
        try {
            data = JSON.parse(text);
        } catch (error) {
            return null;
        }
        return data !== null && typeof data === "object" && typeof data.id === "string"
            && typeof data.sha256 === "string" && /^[0-9a-f]{64}$/.test(data.sha256) ? data : null;
    }

    // Nothing to show, nothing to accept.
    Component.onCompleted: {
        if (request === null)
            Qt.callLater(() => Qt.exit(1));
    }

    ModuleTrustWindow {
        request: root.request
        onAnswered: accepted => Qt.exit(accepted ? 42 : 0)
    }
}
