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

    function saveSetting(key: string, value: string): void {
        run(["set", key, value]);
    }

    function apply(changes: var): void {
        if (changes.length > 0)
            run(["apply", ...changes]);
    }

    function saveModuleSetting(moduleId: string, key: string, value: string): void {
        run(["apply", "--setting", moduleId, key, value]);
    }

    function saveBarLayout(before: var, after: var): void {
        run(["bar-layout", JSON.stringify(before), JSON.stringify(after)]);
    }

    function saveOverflow(moduleId: string, hidden: bool): void {
        run(["overflow", hidden ? "add" : "remove", moduleId]);
    }

    function saveElevenLayout(operation: string): void {
        run(["eleven-layout", operation]);
    }

    function saveCrystalLayout(operation: string): void {
        run(["crystal-layout", operation]);
    }

    function run(args: var): void {
        if (running)
            return;
        messageKey = "";
        const environment = ["XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR", "WAYLAND_DISPLAY", "SWAYSOCK"]
            .map(name => [name, Quickshell.env(name)])
            .filter(pair => pair[1])
            .map(pair => "--setenv=" + pair[0] + "=" + pair[1]);
        process.command = ["/usr/bin/systemd-run", "--user", "--wait", "--pipe", "--quiet", "--collect",
            "--expand-environment=no", "-p", "NoNewPrivileges=yes", "-p", "UMask=0077",
            "-p", "RuntimeMaxSec=90s", ...environment, "--",
            Quickshell.shellPath("../bin/swayshellctl"), ...args];
        process.appearance = args[0] === "appearance";
        process.starting = true;
        process.running = true;
    }

    Process {
        id: process
        property bool appearance: false
        property bool starting: false
        stdinEnabled: false
        stdout: StdioCollector {}
        stderr: StdioCollector { id: diagnostics }

        onStarted: starting = false
        onRunningChanged: {
            // A launch failure stops Process without emitting exited.
            if (!running && starting) {
                starting = false;
                complete(false);
            }
        }
        onExited: (code, status) => complete(code === 0 && status === 0)

        function complete(success: bool): void {
            // The setting was saved, but swayshellctl reports on stderr what Sway did not take.
            const warningKeys = appearance ? ["cli.sway_colors_failed"]
                : ["sway.config_invalid", "sway.validate_unavailable", "sway.validate_timeout",
                    "sway.config_invalid_unrestored", "sway.validate_unavailable_unrestored",
                    "sway.validate_timeout_unrestored", "sway.interrupted", "sway.interrupted_unrestored",
                    // What failed goes before the notice that may come with it, and the
                    // generic listener warning goes after every concrete reason.
                    "sway.listener_failed", "sway.reload_failed", "sway.validate_start_failed",
                    "cli.screen_listener_failed"];
            const lines = diagnostics.text.split("\n");
            const warningKey = warningKeys.find(key => lines.includes(I18n.t(key)));
            if (!success)
                writer.messageKey = appearance ? "startmenu.appearance_failed" : "settings.apply_failed";
            else if (warningKey)
                writer.messageKey = warningKey;
            else if (!appearance)
                writer.messageKey = "settings.saved";
            writer.finished(success);
        }
    }
}
