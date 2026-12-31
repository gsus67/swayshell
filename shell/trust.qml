import QtQuick
import Quickshell
import qs.core

// The Yes/No authorization of an external module or removal of a module, in a process of its own that
// swayshellctl starts and waits for. The only answer is the exit code: 42 for Yes, anything else (also a
// failure to load) is No. No socket, answer file or IPC.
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
        if (data === null || typeof data !== "object" || typeof data.id !== "string")
            return null;
        // A removal carries no content to authorize.
        if (data.action === "remove" || data.action === "disable")
            return data;
        return data.action === undefined && typeof data.sha256 === "string" && /^[0-9a-f]{64}$/.test(data.sha256)
            ? data : null;
    }

    Binding { target: I18n; property: "language"; value: root.request?.lang ?? "es" }

    // The theme fields of the shell's runtime file, sent by swayshellctl. Unusable ones keep the default theme.
    ResolvedLook {
        id: sentLook
        fromFile: false
    }

    // Nothing to show, nothing to accept.
    Component.onCompleted: {
        if (request === null)
            Qt.callLater(() => Qt.exit(1));
        else
            sentLook.apply(request.look, key => console.warn(I18n.t(key)));
    }

    ModuleTrustWindow {
        request: root.request
        onAnswered: accepted => Qt.exit(accepted ? 42 : 0)
    }
}
