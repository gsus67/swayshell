import QtQuick
import Quickshell
import Quickshell.Io
import "SettingsModel.js" as Model

// A configuration snapshot and module draft shared by the Start menu and Settings.
Scope {
    id: snapshot

    property var writer: null
    property var data: null
    property bool failed: false
    readonly property bool loading: reader.running
    readonly property bool busy: loading || writer?.running === true
    readonly property var changes: Model.changesFor(moduleEdits)
    readonly property bool canDiscard: !busy && changes.length > 0
    readonly property bool canApply: canDiscard && !!writer && !failed
    readonly property string moduleMessage: busy ? "settings.working"
        : failed ? "settings.load_failed" : writer?.messageKey ?? ""
    property var moduleEdits: ({})
    property bool saving: false

    function reload(): void {
        if (!reader.running)
            reader.running = true;
    }

    function canToggle(entry: var): bool {
        return !!writer && !busy && !failed && typeof entry.enabled === "boolean";
    }

    function checked(entry: var): bool {
        return Object.prototype.hasOwnProperty.call(moduleEdits, entry.id)
            ? moduleEdits[entry.id] : entry.enabled === true;
    }

    function toggle(entry: var): void {
        if (!canToggle(entry))
            return;
        const next = Object.assign({}, moduleEdits);
        if (Object.prototype.hasOwnProperty.call(next, entry.id))
            delete next[entry.id];
        else
            next[entry.id] = !entry.enabled;
        moduleEdits = next;
    }

    function discard(): void {
        if (canDiscard)
            moduleEdits = {};
    }

    function apply(): void {
        if (canApply) {
            saving = true;
            writer.apply(changes);
        }
    }

    Connections {
        target: snapshot.writer
        function onFinished(success: bool): void {
            if (success) {
                if (snapshot.saving)
                    snapshot.moduleEdits = {};
                snapshot.reload();
            }
            snapshot.saving = false;
        }
    }

    Process {
        id: reader

        command: [Quickshell.shellPath("../bin/swayshellctl"), "list", "--settings"]
        stdinEnabled: false
        stdout: StdioCollector { id: output }
        stderr: StdioCollector {}
        onExited: (code, status) => {
            snapshot.failed = true;
            if (code === 0 && status === 0) {
                try {
                    snapshot.data = JSON.parse(output.text);
                    snapshot.failed = false;
                } catch (error) {}
            }
        }
    }
}
