import QtQuick
import Quickshell
import Quickshell.Io
import qs.core
import "ThemedTerminal.js" as ThemedTerminal

Scope {
    id: maintenance

    readonly property string helper: Quickshell.shellPath("modules/startmenu/maintenance.py")
    property bool probeOnStart: true
    property var data: ({})
    property bool loading: true
    readonly property bool launching: terminal.running
    signal launchFinished(bool success, bool files)

    function run(action: string, value: string): void {
        if (!data.foot)
            return;
        const entrypoint = ["install-ai", "remove-ai", "open-ai", "install-mise", "update-mise", "corsair-hub", "run-exe",
            "register-run-exe", "unregister-run-exe", "install-tool", "remove-tool",
            "xbox-cloud-gaming", "geforce-now", "heroic", "roblox", "bitwarden", "remove-bitwarden", "rustdesk", "remove-rustdesk", "localsend", "remove-localsend",
            "remove-game", "remove-mise", "remove-proton-ge", "remove-run-exe", "remove-umu-launcher", "remove-windows-vm", "remove-wine", "windows-vm", "stop-windows-vm", "open-windows-vm", "repair-windows-vm"].includes(action)
            || (action === "install-component" && ["wireguard", "windows-vm", "umu", "exe-desktop"].includes(value))
            ? "run-floating" : "run";
        if (action === "system-information") {
            launch([...ThemedTerminal.systemInformation(Theme, I18n.t("about.menu.system")), "--",
                "/usr/bin/python3", "-B", helper, entrypoint, I18n.selectedLanguage, action, value]);
            return;
        }
        const command = ThemedTerminal.maintenance(action, Theme, I18n);
        if (command.length && (data.window_actions || []).includes(action))
            launch(windowed("maintenance", action, value,
                [...command, "--", "/usr/bin/python3", "-B", helper, entrypoint, I18n.selectedLanguage, action, value]));
        else if (command.length)
            launch([...command, "--", "/usr/bin/python3", "-B", helper, entrypoint, I18n.selectedLanguage, action, value]);
    }

    // The progress window, for a declared action. `terminal` is what runs instead if it cannot start.
    function windowed(engine: string, action: string, value: string, terminal: var): var {
        return ["/usr/bin/python3", "-B", Quickshell.shellPath("core/task_runner.py"), engine,
            I18n.selectedLanguage, action, value, "--", ...terminal];
    }

    function openComputer(): void {
        // Super+E reaches here without the menu's check, and the script's own failure is not reported back.
        if (data.thunar === false && data.nautilus === false) {
            launchFinished(false, true);
            return;
        }
        // The script opens the chosen file manager and applies Thunar's settings first.
        launch(["/usr/bin/python3", "-B", Quickshell.shellPath("../scripts/gtk-appearance.py"), "files", "computer:///"], true);
    }

    function openTaskManager(): void {
        launch([...ThemedTerminal.command("swayshell-task-manager", I18n.t("startmenu.task_manager"), Theme),
            "-W", "100x32", "--", "/usr/bin/python3", "-B", helper, "run", I18n.selectedLanguage,
            "task-manager", ThemedTerminal.taskManagerPalette(Theme)]);
    }

    function runCleanup(action: string): void {
        if (!["tmp", "cache", "packages", "orphans", "coredumps", "journal"].includes(action))
            return;
        const command = ThemedTerminal.command("swayshell-maintenance-cleanup", I18n.t("startmenu.cleanup"), Theme);
        const terminal = [...command, "--hold", "--", "/usr/bin/python3", "-B",
            Quickshell.shellPath("modules/startmenu/cleanup.py"), "terminal", I18n.selectedLanguage, action];
        launch((data.window_cleanup || []).includes(action) ? windowed("cleanup", action, "", terminal) : terminal);
    }

    function launch(args: var, files = false): void {
        if (launching)
            return;
        const session = ["WAYLAND_DISPLAY", "SWAYSOCK", "DISPLAY", "XAUTHORITY",
            "XDG_CURRENT_DESKTOP", "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME"]
            .map(name => [name, Quickshell.env(name)])
            .filter(pair => pair[1])
            .map(pair => "--setenv=" + pair.join("="));
        // The swayshell unit has NoNewPrivileges. Start foot in its own user unit.
        terminal.command = ["/usr/bin/systemd-run", "--user", "--collect", "--expand-environment=no",
            "-p", "Type=exec", ...session, "--", ...args];
        terminal.files = files;
        terminal.running = true;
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
        id: terminal
        property bool files: false
        onExited: (code, status) => maintenance.launchFinished(code === 0 && status === 0, files)
    }
}
