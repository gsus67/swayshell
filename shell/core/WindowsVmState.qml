import QtQuick
import Quickshell
import Quickshell.Io

// Any machine of ours (installed, half-installed or removed with its data kept) leaves its state file,
// which is the only sign of it until the maintenance probe answers.
// Modules cannot import Quickshell; this adapter looks for that file for them.
FileView {
    property bool present: false
    readonly property string base: Quickshell.env("XDG_STATE_HOME") || ""

    path: (base.startsWith("/") ? base : Theme.home + "/.local/state") + "/swayshell/windows-vm.json"
    printErrors: false
    onLoaded: present = true
    onLoadFailed: error => present = error !== FileViewError.FileNotFound
}
