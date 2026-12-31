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
    // Set by a caller that has to know when a removal ends, to read its list again.
    property bool followRemovals: false
    // Followed removals whose unit has not started yet.
    property int starting: 0
    readonly property bool launching: terminal.running || starting > 0
    signal launchFinished(bool success, bool files)
    signal taskEnded()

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
        const followed = followRemovals && action.startsWith("remove-");
        if (command.length && (data.window_actions || []).includes(action))
            launch(windowed("maintenance", action, value,
                [...command, "--", "/usr/bin/python3", "-B", helper, entrypoint, I18n.selectedLanguage, action, value]),
                false, followed);
        else if (command.length)
            launch([...command, "--", "/usr/bin/python3", "-B", helper, entrypoint, I18n.selectedLanguage, action, value],
                false, followed);
    }

    // The progress window, for a declared action. `terminal` is what runs instead if it cannot start.
    function windowed(engine: string, action: string, value: string, terminal: var): var {
        return ["/usr/bin/python3", "-B", Quickshell.shellPath("core/task_runner.py"), engine,
            I18n.selectedLanguage, action, value, "--", ...terminal];
    }

    function openComputer(): void {
        // The script opens the chosen file manager, and itself reports that there is none.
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

    function launch(args: var, files = false, followed = false): void {
        // `launching` no cambia hasta que la unidad arranca; `terminal.running` ya es cierto al lanzar.
        if (launching || terminal.running)
            return;
        const session = ["WAYLAND_DISPLAY", "SWAYSOCK", "DISPLAY", "XAUTHORITY",
            "XDG_CURRENT_DESKTOP", "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME"]
            .map(name => [name, Quickshell.env(name)])
            .filter(pair => pair[1])
            .map(pair => "--setenv=" + pair.join("="));
        // The swayshell unit has NoNewPrivileges. Start foot in its own user unit.
        // The file manager's unit lasts while what it opened does («Open terminal here»).
        terminal.command = ["/usr/bin/systemd-run", "--user", "--collect", "--expand-environment=no",
            "-p", "Type=exec", ...(files ? ["-p", "ExitType=cgroup"] : []), ...session, "--", ...args];
        terminal.files = files;
        if (followed)
            follow(terminal.command);
        else
            terminal.running = true;
    }

    // The same launch, staying until the unit ends; on its own, so it holds back no other one.
    function follow(command: var): void {
        const unit = followedUnit.createObject(maintenance);
        unit.command = [command[0], "--wait", ...command.slice(1)];
        starting++;
        unit.running = true;
    }

    Component {
        id: followedUnit
        FollowedUnit {
            onLaunched: success => {
                maintenance.starting--;
                maintenance.launchFinished(success, false);
            }
            onEnded: maintenance.taskEnded()
        }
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
