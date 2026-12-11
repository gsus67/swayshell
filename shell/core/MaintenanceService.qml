import QtQuick
import Quickshell
import Quickshell.Io
import qs.core

Scope {
    id: maintenance

    readonly property string helper: Quickshell.shellPath("modules/startmenu/maintenance.py")
    property var data: ({})
    property bool loading: true
    property var games: ({})
    readonly property bool gamingLoading: gamingProbe.running
    readonly property bool launching: terminal.running
    signal terminalStarted(bool success)

    function run(action: string, value: string): void {
        if (launching || !data.foot)
            return;
        const session = ["WAYLAND_DISPLAY", "SWAYSOCK", "XDG_CURRENT_DESKTOP", "XDG_CONFIG_HOME", "XDG_DATA_HOME"]
            .map(name => [name, Quickshell.env(name)])
            .filter(pair => pair[1])
            .map(pair => "--setenv=" + pair.join("="));
        // The swayshell unit has NoNewPrivileges. Start foot in its own user unit.
        terminal.command = ["/usr/bin/systemd-run", "--user", "--collect", "--expand-environment=no",
            "-p", "Type=exec", ...session, "--",
            "/usr/bin/foot", "-a", "swayshell-maintenance", "--hold",
            "/usr/bin/python3", "-B", helper, "run", I18n.selectedLanguage, action, value];
        terminal.running = true;
    }

    function probeGames(): void {
        if (!gamingProbe.running)
            gamingProbe.running = true;
    }

    Process {
        command: ["/usr/bin/python3", "-B", maintenance.helper, "probe"]
        running: true
        stdout: StdioCollector { id: output }
        onExited: (code, status) => {
            if (code === 0 && status === 0) {
                try {
                    maintenance.data = JSON.parse(output.text);
                } catch (error) {
                    console.warn(I18n.t("startmenu.maintenance_unavailable"));
                }
            }
            maintenance.loading = false;
        }
    }

    Process {
        id: gamingProbe
        command: ["/usr/bin/python3", "-B", maintenance.helper, "gaming"]
        stdout: StdioCollector { id: gamingOutput }
        onExited: (code, status) => {
            try {
                maintenance.games = code === 0 && status === 0 ? JSON.parse(gamingOutput.text) : {};
            } catch (error) {
                maintenance.games = {};
            }
        }
    }

    Process {
        id: terminal
        onExited: (code, status) => maintenance.terminalStarted(code === 0 && status === 0)
    }
}
