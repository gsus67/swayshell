import QtQuick
import Quickshell
import Quickshell.Io

// The undo copy that `swayshellctl eleven-layout` or `crystal-layout` keeps when it applies an arrangement.
// It is the only record of which loose modules the arrangement turned off, as opposed to the ones the user
// did: those it names are the ones it touched. Modules cannot import Quickshell; this adapter reads it for
// them, and does it on a change of the file, never by running anything.
//
// It is more lenient than `swayshellctl`, which only keeps and undoes a copy that passes its whole check
// (read_arrangement_snapshot, has_undo_copy). Here only the version and the shape of `modules` are checked.
// Among other things, the CLI also rejects: a version that is not an integer (`1.0` passes in JS), top-level
// keys other than version, bar, layout, modules, networkKept and dock, entries with keys outside section, order and
// enabled, copies nested too deeply, and a file that is not a regular one or is a symbolic link (a FileView
// follows links). Those copies are never written by the CLI, and the state directory is the user's own, so
// nothing is crossed by reading one; it is only a difference.
//
// A change of the file is noticed by its own watcher, which also sees the file being created or deleted
// after startup, because it watches the directory. If the directory does not exist at startup, nothing
// is noticed until the shell restarts.
FileView {
    id: copy

    // The copy's file name without its extension.
    required property string name
    // The loose status modules this arrangement turned off.
    property var turnedOff: []
    readonly property string base: Quickshell.env("XDG_STATE_HOME") || ""

    // A copy is the file `swayshellctl` writes: version 1, with `modules` an object (never a list). Anything
    // else lists nothing.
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
        if (data === null || typeof data !== "object" || data.version !== 1)
            return [];
        const modules = data.modules;
        if (modules === null || typeof modules !== "object" || Array.isArray(modules))
            return [];
        return ["network", "bluetooth", "audio", "battery"].filter(id => {
            const entry = modules[id];
            if (entry === null || typeof entry !== "object" || Array.isArray(entry))
                return false;
            // A newer copy may name the network only for its place; no arrangement turns it off now.
            if (id === "network" && data.networkKept === true)
                return false;
            return id === "battery" ? entry.enabled === true : entry.enabled !== false;
        });
    }

    readonly property string directory: (base.startsWith("/") ? base : Theme.home + "/.local/state") + "/swayshell/"

    path: directory + name + ".json"
    printErrors: false
    watchChanges: true
    onFileChanged: reload()
    onLoaded: turnedOff = parse(text())
    onLoadFailed: turnedOff = []
}
