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
    // The installation had started when it was stopped, with Ctrl+C or by closing the window: it may
    // be half done.
    property bool interrupted: false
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
        interrupted = false;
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
            // The codes of terminal_prompt.py. 125 (CANCELLED): no at the prompt or at the password, or
            // the window closed there (even before the program checked its terminal, or with the
            // terminal already hung up before the first command), or a stop that arrived as a sudo was
            // being started before any command had run (even if that launch failed); nothing ran.
            if (exitCode === 125 && exitStatus === 0)
                return;
            // 130 (INTERRUPTED): stopped while the command ran, or between two commands with none
            // running. Once the last command has ended well, a later signal of the window does not
            // change it (a finished installation stays 0).
            // 9 (KILLED): the window was closed and the program was still waiting a minute later,
            // so foot killed it; the command may still be running.
            if ((exitCode === 130 || exitCode === 9) && exitStatus === 0)
                root.interrupted = true;
            else if (exitCode !== 0 || exitStatus !== 0)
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
            if (root.selinux.alertsLoading) {
                root.failed = false;
                root.interrupted = false;
            }
        }
    }

    Component.onDestruction: terminal.running = false
}
