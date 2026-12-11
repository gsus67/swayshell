import QtQuick
import Quickshell
import Quickshell.Io

// Publish outside the bar's read-only paths and keep the write alive across layout updates.
Scope {
    id: writer

    readonly property bool running: process.running
    property string messageKey: ""
    signal finished(bool success)

    function save(key: string, value: string): void {
        run(["appearance", key, value]);
    }

    function apply(changes: var): void {
        if (changes.length > 0)
            run(["apply", ...changes]);
    }

    function run(args: var): void {
        if (running)
            return;
        messageKey = "";
        const environment = ["XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR", "WAYLAND_DISPLAY", "SWAYSOCK"]
            .map(name => "--setenv=" + name + "=" + (Quickshell.env(name) || ""));
        process.command = ["/usr/bin/systemd-run", "--user", "--wait", "--pipe", "--quiet", "--collect",
            "--expand-environment=no", "-p", "NoNewPrivileges=yes", "-p", "UMask=0077",
            "-p", "RuntimeMaxSec=90s", ...environment, "--",
            Quickshell.shellPath("../bin/swayshellctl"), ...args];
        process.appearance = args[0] === "appearance";
        process.running = true;
    }

    Process {
        id: process
        property bool appearance: false
        stdinEnabled: false
        stdout: StdioCollector {}
        stderr: StdioCollector { id: diagnostics }
        onExited: (code, status) => {
            const success = code === 0 && status === 0;
            const warningKey = "cli.sway_colors_failed";
            if (!success)
                writer.messageKey = appearance ? "startmenu.appearance_failed" : "settings.apply_failed";
            else if (appearance && diagnostics.text.split("\n").includes(I18n.t(warningKey)))
                writer.messageKey = warningKey;
            else if (!appearance)
                writer.messageKey = "settings.saved";
            writer.finished(success);
        }
    }
}
