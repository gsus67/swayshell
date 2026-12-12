import QtQuick
import Quickshell
import Quickshell.Io
import qs.core

Scope {
    id: maintenance

    readonly property string helper: Quickshell.shellPath("modules/startmenu/maintenance.py")
    property bool probeOnStart: true
    property var data: ({})
    property bool loading: true
    property var games: ({})
    readonly property bool gamingLoading: gamingProbe.running
    readonly property bool launching: terminal.running
    signal launchFinished(bool success, bool files)

    function run(action: string, value: string): void {
        if (!data.foot)
            return;
        const entrypoint = action === "install-ai" ? "run-floating" : "run";
        launch(["/usr/bin/foot", "-a", "swayshell-maintenance",
            "/usr/bin/python3", "-B", helper, entrypoint, I18n.selectedLanguage, action, value]);
    }

    function openFiles(path: string): bool {
        if (launching || !data.files_launch || !data.thunar)
            return false;
        const args = ["/usr/bin/python3", "-B", Quickshell.shellPath("../scripts/gtk-appearance.py"), "files"];
        if (path)
            args.push(path);
        launch(args, true);
        return true;
    }

    function launch(args: var, files = false): void {
        if (launching)
            return;
        const session = ["WAYLAND_DISPLAY", "SWAYSOCK", "DISPLAY", "XAUTHORITY",
            "XDG_CURRENT_DESKTOP", "XDG_CONFIG_HOME", "XDG_DATA_HOME"]
            .map(name => [name, Quickshell.env(name)])
            .filter(pair => pair[1])
            .map(pair => "--setenv=" + pair.join("="));
        // The swayshell unit has NoNewPrivileges. Start foot in its own user unit.
        terminal.command = ["/usr/bin/systemd-run", "--user", "--collect", "--expand-environment=no",
            "-p", "Type=exec", ...session, "--", ...args];
        terminal.files = files;
        terminal.running = true;
    }

    function probeGames(): void {
        if (!gamingProbe.running)
            gamingProbe.running = true;
    }

    // Relaunch the data probe so maintenance.data (btop/thunar...) reflects installs made since startup.
    function refresh(): void {
        if (!dataProbe.running) {
            loading = true;
            dataProbe.running = true;
        }
    }

    Process {
        id: dataProbe
        command: ["/usr/bin/python3", "-B", maintenance.helper, "probe"]
        running: maintenance.probeOnStart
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
        property bool files: false
        onExited: (code, status) => maintenance.launchFinished(code === 0 && status === 0, files)
    }
}
