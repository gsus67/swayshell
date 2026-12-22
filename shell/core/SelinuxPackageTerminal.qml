import QtQuick
import Quickshell
import Quickshell.Io
import qs.core
import "SelinuxAlerts.js" as Alerts
import "ThemedTerminal.js" as ThemedTerminal

// The terminal that installs the missing package of the denial alerts. It starts only when asked,
// runs only the one command of the official repositories that terminal_prompt.py admits, and sudo
// asks for the password there.
Scope {
    id: root

    property var selinux: null
    readonly property bool running: terminal.running
    readonly property var command: terminal.command
    // The terminal could not be opened, or ended with an error: the page says so and keeps its card.
    property bool failed: false
    property bool starting: false

    function open(suggestion: string): bool {
        if (terminal.running || suggestion !== Alerts.installHint)
            return false;
        const session = ["WAYLAND_DISPLAY", "SWAYSOCK", "DISPLAY", "XAUTHORITY", "XDG_CURRENT_DESKTOP",
            "XDG_CONFIG_HOME", "XDG_DATA_HOME"]
            .map(name => [name, Quickshell.env(name)])
            .filter(pair => pair[1])
            .map(pair => "--setenv=" + pair.join("="));
        terminal.command = ["/usr/bin/systemd-run", "--user", "--wait", "--collect", "--expand-environment=no",
            "-p", "Type=exec", ...session, "--",
            ...ThemedTerminal.command("swayshell-maintenance-selinux", I18n.t("selinux.title"), Theme),
            "--hold", "--", "/usr/bin/python3", "-B", Quickshell.shellPath("core/terminal_prompt.py"),
            I18n.selectedLanguage, suggestion];
        failed = false;
        starting = true;
        terminal.running = true;
        return true;
    }

    Process {
        id: terminal

        onStarted: root.starting = false
        // Stopped without ever starting: there is no exit to wait for.
        onRunningChanged: {
            if (!running && root.starting) {
                root.starting = false;
                root.failed = true;
            }
        }
        onExited: (exitCode, exitStatus) => {
            // 125: cancelled at the prompt (CANCELLED in terminal_prompt.py). Nothing changed.
            if (exitCode === 125 && exitStatus === 0)
                return;
            if (exitCode !== 0 || exitStatus !== 0)
                root.failed = true;
            else if (root.selinux)
                // The answer on screen is from before the installation: the next read is asked for again.
                root.selinux.clearAlerts();
        }
    }

    // A new read says for itself whether the package is there.
    Connections {
        target: root.selinux
        ignoreUnknownSignals: true

        function onAlertsLoadingChanged(): void {
            if (root.selinux.alertsLoading)
                root.failed = false;
        }
    }

    Component.onDestruction: terminal.running = false
}
