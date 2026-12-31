pragma Singleton
import QtQuick
import Quickshell

// Sway commands without Quickshell's I3 singleton: using it creates its controller, which in
// Quickshell 0.2.1 crashes when the focused output is unplugged (#641). Events come from
// I3IpcListener, which does not create it.
Singleton {
    readonly property string socketPath: String(Quickshell.env("SWAYSOCK") || Quickshell.env("I3SOCK") || "")

    // One swaymsg per call: commands that must run in order go in one, separated by ";".
    function dispatch(command: string): void {
        Quickshell.execDetached(["/usr/bin/swaymsg", "--", command]);
    }
}
