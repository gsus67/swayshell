import QtQuick
import Quickshell
import Quickshell.Io

// An install of the Windows machine that never finished only leaves its state file.
// Modules cannot import Quickshell; this adapter looks for that file for them.
FileView {
    property bool present: false
    readonly property string base: Quickshell.env("XDG_STATE_HOME") || ""

    path: (base.startsWith("/") ? base : Theme.home + "/.local/state") + "/swayshell/windows-vm.json"
    printErrors: false
    onLoaded: present = true
    onLoadFailed: error => present = error !== FileViewError.FileNotFound
}
