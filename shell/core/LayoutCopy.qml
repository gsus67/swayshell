import QtQuick
import Quickshell
import Quickshell.Io

// The undo copy that `swayshellctl eleven-layout` or `crystal-layout` keeps when it applies an arrangement.
// It is the only record of which loose modules the arrangement turned off, as opposed to the ones the user
// did: those it names are the ones it touched. Modules cannot import Quickshell; this adapter reads it for
// them, and does it on a change of the file, never by running anything.
FileView {
    id: copy

    // The copy's file name without its extension.
    required property string name
    // The loose status modules this arrangement turned off.
    property var turnedOff: []
    readonly property string base: Quickshell.env("XDG_STATE_HOME") || ""

    // A copy that names a module with no switch, or with a switch that was on, had it on before: the
    // arrangement is what turned it off. One saved as off was already off by the user's choice. The battery
    // is none of the arrangement's own switches: only an older version turned it off, and left its old one.
    function parse(content: string): var {
        let data = null;
        try {
            data = JSON.parse(content);
        } catch (error) {
            return [];
        }
        const modules = data?.modules;
        if (modules === null || typeof modules !== "object")
            return [];
        return ["network", "bluetooth", "audio", "battery"].filter(id => {
            const entry = modules[id];
            if (entry === null || typeof entry !== "object" || Array.isArray(entry))
                return false;
            return id === "battery" ? entry.enabled === true : entry.enabled !== false;
        });
    }

    readonly property string directory: (base.startsWith("/") ? base : Theme.home + "/.local/state") + "/swayshell/"

    // An arrangement keeps its undo copy and then publishes the resolved configuration: a copy made after the
    // shell started has nothing to watch yet, so the copy is read again when that file changes. Nothing is
    // read from it here.
    readonly property FileView published: FileView {
        path: copy.directory + "resolved.json"
        watchChanges: true
        printErrors: false
        onFileChanged: copy.reload()
    }

    path: directory + name + ".json"
    printErrors: false
    watchChanges: true
    onFileChanged: reload()
    onLoaded: turnedOff = parse(text())
    onLoadFailed: turnedOff = []
}
