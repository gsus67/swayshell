pragma ComponentBehavior: Bound
import QtQuick
import QtCore
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import qs.core
import "core/BarGeometry.js" as BarGeometry
import "core/DragModel.js" as DragModel
import "core/Resolved.js" as Resolved

ShellRoot {
    id: root

    // The files only change through an update, which ends in `swayshellctl restart`: no hot reload of the
    // QML (and no Quickshell "Config reloaded" popup) over a half-updated tree.
    settings.watchFiles: false

    property var runtime: ({
        lang: "es",
        bar: {position: "top", height: 26, margin: 4, look: "swayshell", style: "plano", dragReorder: true},
        layout: Resolved.emptyLayout(),
        modules: {}
    })
    readonly property var overflowEntries: Resolved.overflowEntries(root.runtime)
    property string loadedRevision: ""
    // Whether config.json declares textScale: only then does swayshell write GTK's text-scaling-factor.
    property bool textScaleDeclared: false
    property string startMenuPosition: "button"
    property var dock: ({enabled: false, position: "bottom", autohide: false})
    Binding { target: I18n; property: "language"; value: root.runtime.lang }
    readonly property var services: ({clock: minuteClock, workspaces: workspaceService, windows: windowService,
                                      taskbar: taskbarLoader.item, tray: trayLoader.item,
                                      audio: audioLoader.item, network: networkService,
                                      notifications: notificationLoader.item,
                                      cpu: cpuLoader.item, memory: memoryLoader.item,
                                      gpu: gpuLoader.item, temperature: temperatureLoader.item,
                                      battery: batteryLoader.item, powerProfiles: powerProfilesLoader.item,
                                      brightness: brightnessLoader.item,
                                      bluetooth: bluetoothLoader.item, nightlight: nightlightLoader.item,
                                      vpn: vpnLoader.item,
                                      power: powerLoader.item, appearance: appearanceWriter, settingsWriter: settingsWriter,
                                      firewall: securityWindow, lock: sessionLockScreen, packages: packageWindow,
                                      exeSaves: exeSavesWindow,
                                      windowsSetup: windowsSetupWindow,
                                      moduleManager: moduleManagerWindow,
                                      openModule: (moduleId, output) => root.openModule(moduleId, output),
                                      standsInFor: (buttonId, output) => root.standsInFor(buttonId, output),
                                      openTaskManager: () => root.openTaskManager(),
                                      launcher: taskbarLoader.item?.applications ?? menuApplications,
                                      startMenuEnabled: root.runtime.modules.startmenu !== undefined,
                                      displayEnabled: root.runtime.modules.display !== undefined,
                                      overflow: root.overflowEntries,
                                      layoutOff: elevenCopy.turnedOff.concat(crystalCopy.turnedOff),
                                      openStartPage: (page, output) => root.openStartPage(page, output)})
    signal panelRequested(string moduleId, string output)

    // The Start menu closes as soon as it asks for an application, so what launches it, and writes the recent
    // entry, lives in the shell. With the task bar, its service does both.
    ApplicationService {
        id: menuApplications
        autoScan: false
        // Delayed: every apply sets the theme before it loads or drops the task bar.
        Binding on preferencesEnabled {
            delayed: true
            value: root.loadedRevision !== "" && !taskbarLoader.item && (Theme.eleven || Theme.crystal)
        }
    }

    // Both run later: they close or replace the panel that is asking.
    function openTaskManager() {
        Qt.callLater(() => {
            panelHost.close();
            sessionMaintenance.openTaskManager();
        });
    }

    function openStartPage(page, output) {
        if (root.runtime.modules.startmenu === undefined) return;
        Qt.callLater(() => {
            root.panelRequested("startmenu", output);
            if (panelHost.entry?.id === "startmenu" && panelHost.panelItem)
                panelHost.panelItem.setPage(page);
        });
    }

    function openModule(moduleId, output) {
        if (root.runtime.modules[moduleId] === undefined) return false;
        // Later: opening it closes the panel that is asking.
        Qt.callLater(() => root.panelRequested(moduleId, output));
        return true;
    }

    // Modules with no button of their own on the bar of that screen, whose status this button shows there.
    function standsInFor(buttonId: string, output: string): var {
        const standIns = barWindows.instances.find(window => window.modelData.name === output)?.standIns ?? {};
        return Object.keys(standIns).filter(id => standIns[id] === buttonId);
    }

    // Keep the shell usable when the optional notifications plugin is absent.
    Loader {
        id: notificationLoader
        source: Qt.resolvedUrl("core/NotificationService.qml")
    }

    // A missing optional PipeWire QML plugin must not prevent the shell loading.
    Loader {
        id: audioLoader
        active: root.runtime.modules.audio !== undefined
        source: Qt.resolvedUrl("core/AudioService.qml")
    }

    NetworkService {
        id: networkService
        moduleEnabled: root.runtime.modules.network !== undefined
    }

    Loader {
        id: cpuLoader
        active: root.runtime.modules.cpu !== undefined
        sourceComponent: CpuService {
            settings: root.runtime.modules.cpu ? root.runtime.modules.cpu.settings : ({})
        }
    }

    Loader {
        id: memoryLoader
        active: root.runtime.modules.memory !== undefined
        sourceComponent: MemoryService {
            settings: root.runtime.modules.memory ? root.runtime.modules.memory.settings : ({})
        }
    }

    Loader {
        id: gpuLoader
        active: root.runtime.modules.gpu !== undefined
        sourceComponent: GpuService {
            settings: root.runtime.modules.gpu ? root.runtime.modules.gpu.settings : ({})
        }
    }

    Loader {
        id: temperatureLoader
        active: root.runtime.modules.temperature !== undefined
        sourceComponent: TemperatureService {
            settings: root.runtime.modules.temperature ? root.runtime.modules.temperature.settings : ({})
        }
    }

    Loader {
        id: batteryLoader
        active: root.runtime.modules.battery !== undefined
        sourceComponent: SysfsService { settings: root.runtime.modules.battery ? root.runtime.modules.battery.settings : ({}) }
    }

    Loader {
        id: powerProfilesLoader
        active: root.runtime.modules.battery !== undefined
        sourceComponent: PowerProfilesService {}
    }

    Loader {
        id: brightnessLoader
        active: root.runtime.modules.brightness !== undefined
        sourceComponent: SysfsService { settings: root.runtime.modules.brightness ? root.runtime.modules.brightness.settings : ({}); batteryMode: false }
    }

    Loader {
        id: bluetoothLoader
        active: root.runtime.modules.bluetooth !== undefined
        sourceComponent: BluetoothService { settings: root.runtime.modules.bluetooth ? root.runtime.modules.bluetooth.settings : ({}) }
    }

    Loader {
        id: nightlightLoader
        property bool childActive: false
        // Keep the owned child alive briefly to restore gamma on SIGTERM before destruction.
        active: root.runtime.modules.nightlight !== undefined || childActive
        sourceComponent: NightlightService {
            moduleEnabled: root.runtime.modules.nightlight !== undefined
            settings: root.runtime.modules.nightlight ? root.runtime.modules.nightlight.settings : ({})
            onActiveChanged: nightlightLoader.childActive = active
        }
    }

    Loader {
        id: vpnLoader
        active: root.runtime.modules.vpn !== undefined
        source: Qt.resolvedUrl("core/VpnService.qml")
    }

    Loader {
        id: powerLoader
        active: root.runtime.modules.power !== undefined || root.runtime.modules.startmenu !== undefined
            || root.runtime.modules.systemmenu !== undefined
        sourceComponent: PowerService {
            lockScreen: sessionLockScreen
        }
    }

    // Which loose modules an applied arrangement turned off: its undo copy is the only record of it.
    LayoutCopy { id: elevenCopy; name: "eleven-layout" }

    LayoutCopy { id: crystalCopy; name: "crystal-layout" }

    ConfigurationWriterService { id: appearanceWriter }

    ConfigurationWriterService { id: settingsWriter }

    Process {
        id: gtkTheme
        readonly property string mode: Theme.light ? "light" : "dark"
        readonly property string windowOpacity: root.loadedRevision
            ? Math.max(0.1, Math.min(1, Theme.panelAlpha)).toFixed(2) : ""
        readonly property string palette: root.loadedRevision ? JSON.stringify({
            base: "#" + String(Theme.base).slice(-6),
            surface: "#" + String(Theme.surface).slice(-6),
            text: "#" + String(Theme.text).slice(-6),
            accent: "#" + String(Theme.accent).slice(-6),
            accent_text: "#" + String(Theme.accentText).slice(-6),
            folder: "#" + String(Theme.folderColor).slice(-6)
        }) : ""
        // GTK's text-scaling-factor follows the interface text size, but only once config.json declares it
        // (or the user changes it): a value the user already had in gsettings is not overwritten.
        readonly property string textScale: root.loadedRevision && root.textScaleDeclared
            ? (Theme.textScale / 100).toFixed(2) : ""
        onTextScaleChanged: gtkRefresh.restart()
        onModeChanged: gtkRefresh.restart()
        onWindowOpacityChanged: gtkRefresh.restart()
        onPaletteChanged: gtkRefresh.restart()
        onExited: (code, status) => {
            if (code !== 0 || status !== 0) console.warn(I18n.t("shell.gtk_theme_failed"));
        }
    }

    Timer {
        id: gtkRefresh
        interval: 120
        onTriggered: {
            if (!gtkTheme.palette || !gtkTheme.windowOpacity)
                return;
            if (gtkTheme.running) {
                restart();
                return;
            }
            const envArgs = [
                "--setenv=XDG_CONFIG_HOME=" + Theme.configHome,
                "--setenv=XDG_DATA_HOME=" + (Quickshell.env("XDG_DATA_HOME") || Theme.home + "/.local/share")
            ];
            const swaySock = Quickshell.env("SWAYSOCK") || "";
            if (swaySock.startsWith("/"))
                envArgs.push("--setenv=SWAYSOCK=" + swaySock);
            gtkTheme.command = ["/usr/bin/systemd-run", "--user", "--wait", "--collect",
                "--expand-environment=no", "-p", "NoNewPrivileges=yes",
                ...envArgs,
                "--", "/usr/bin/python3", "-B", Quickshell.shellPath("../scripts/gtk-appearance.py"),
                "theme", gtkTheme.palette, gtkTheme.mode, gtkTheme.windowOpacity,
                ...(gtkTheme.textScale ? [gtkTheme.textScale] : [])];
            gtkTheme.running = true;
        }
    }

    WorkspaceService { id: workspaceService }

    WindowService { id: windowService }

    Loader {
        id: taskbarLoader
        active: root.runtime.modules.tasks !== undefined || root.dock.enabled
        sourceComponent: TaskbarService {
            grouping: root.runtime.bar.taskbarGrouping ?? "combined"
            dragReorder: root.runtime.bar.dragReorder !== false
            thumbnails: root.runtime.bar.thumbnails !== false
            locked: sessionLockScreen.locked || sessionLockScreen.lockPending
            remember: true
        }
    }

    // Loaded by URL so that nothing registers on D-Bus unless the module is enabled.
    Loader {
        id: trayLoader
        active: root.runtime.modules.tray !== undefined
        source: Qt.resolvedUrl("core/TrayService.qml")
    }

    SystemClock {
        id: minuteClock
        precision: SystemClock.Minutes
    }

    FileView {
        id: runtimeFile

        path: {
            const state = Quickshell.env("XDG_STATE_HOME") || "";
            const home = Quickshell.env("HOME") || StandardPaths.writableLocation(StandardPaths.HomeLocation);
            return (state.startsWith("/") ? state : home + "/.local/state")
                + "/swayshell/resolved.json";
        }
        watchChanges: true
        printErrors: false
        onFileChanged: reload()
        onLoaded: {
            try {
                const candidate = Resolved.sanitize(JSON.parse(text()), key => console.warn(I18n.t(key)), Theme.namedAccents);
                if (candidate === null)
                    throw new Error(I18n.t("shell.invalid_runtime"));
                Theme.palette = candidate.theme;
                Theme.source = candidate.themeSource !== undefined ? candidate.themeSource : "swayshell";
                Theme.themeName = candidate.themeName !== undefined ? candidate.themeName : "retro-terminal";
                Theme.barLook = candidate.bar.look;
                Theme.barStyle = candidate.bar.style;
                Theme.barHeight = Resolved.scaledBarHeight(candidate.bar.height, candidate.textScale);
                Theme.iconSet = candidate.bar.iconSet;
                Theme.configuredIconFont = candidate.bar.iconFont;
                Theme.configuredFont = candidate.font;
                Theme.textScale = candidate.textScale ?? 100;
                root.textScaleDeclared = candidate.textScale !== null;
                Theme.barOpacity = candidate.bar.opacity;
                Theme.panelOpacity = candidate.bar.panelOpacity;
                Theme.barColor = candidate.bar.color;
                Theme.background = candidate.bar.background ?? null;
                Theme.panelBackgroundMode = candidate.panels.background.mode;
                Theme.panelTransparency = candidate.panels.background.transparency;
                root.startMenuPosition = candidate.panels.startMenuPosition ?? "button";
                Theme.panelAnimation = candidate.panels.animation !== false;
                if (JSON.stringify(candidate.dock) !== JSON.stringify(root.dock))
                    root.dock = candidate.dock;
                Theme.panelMode = candidate.bar.panelMode;
                Theme.accentChoice = candidate.bar.accent;
                Theme.folderColorChoice = candidate.bar.folderColor;
                const nextLayout = Resolved.layoutState(candidate);
                if (JSON.stringify(nextLayout) !== JSON.stringify(root.runtime)) {
                    const openEntry = panelHost.entry;
                    const nextEntry = openEntry ? nextLayout.modules[openEntry.id] : null;
                    const sameContext = nextEntry && nextEntry.panel === openEntry.panel
                        && nextLayout.lang === root.runtime.lang
                        && nextLayout.bar.position === root.runtime.bar.position;
                    const keepEditor = panelHost.panelItem?.editingBarLayout === true && sameContext
                        && JSON.stringify(nextEntry.settings) === JSON.stringify(openEntry.settings);
                    const keepSettingsPanel = panelHost.panelItem?.keepOpenOnSettingsChange === true && sameContext
                        && (panelHost.panelItem.keepOpenOnBarChange !== false
                            || Resolved.sameBar(root.runtime, nextLayout));
                    if (keepSettingsPanel)
                        panelHost.updateEntry(nextEntry);
                    else if (!keepEditor)
                        // No exit animation: the new layout may drop the services it uses.
                        panelHost.unload();
                    root.runtime = nextLayout;
                }
                root.loadedRevision = candidate.revision;
            } catch (error) {
                console.warn(I18n.t("shell.invalid_runtime"));
            }
        }
    }

    IpcHandler {
        target: "swayshell"

        function revision(): string {
            return root.loadedRevision;
        }

        function open(moduleId: string): void {
            if (sessionLockScreen.locked)
                return;
            const screens = Quickshell.screens;
            if (screens.length === 0)
                return;
            const screen = screens.find(item => item.name === workspaceService.focusedOutput) || screens[0];
            // "firewall" keeps its old meaning; "security" opens the same window on the section
            // visited last in this session (SELinux the first time).
            if (moduleId === "firewall" || moduleId === "selinux" || moduleId === "security") {
                panelHost.close();
                securityWindow.openModule(screen, moduleId);
                return;
            }
            if (moduleId === "thispc") {
                panelHost.close();
                sessionMaintenance.openComputer();
                return;
            }
            if (moduleId === "task-manager") {
                panelHost.close();
                sessionMaintenance.openTaskManager();
                return;
            }
            if (!panelHost.isOpen || panelHost.entry.id !== moduleId || panelHost.targetScreen !== screen)
                root.panelRequested(moduleId, screen.name);
        }

        function close(): void {
            panelHost.close();
        }

        function toggleStartMenu(): void {
            if (sessionLockScreen.locked)
                return;
            if (panelHost.isOpen && panelHost.entry?.id === "startmenu")
                panelHost.close();
            else
                open("startmenu");
        }

        // Only Eleven and Crystalshell have a task view; false tells the caller nothing opened.
        function toggleTaskView(): bool {
            const screens = Quickshell.screens;
            if (sessionLockScreen.locked || screens.length === 0 || !(Theme.eleven || Theme.crystal))
                return false;
            const screen = screens.find(item => item.name === workspaceService.focusedOutput) || screens[0];
            panelHost.toggle({id: "task-view", panel: Qt.resolvedUrl("core/TaskViewPanel.qml"), settings: {}},
                             screen, 0, 0, root.runtime.bar.position);
            return true;
        }

        // The centred search palette of crystalshell: the Start panel without its home view.
        // Outside Crystalshell (or with the session locked) this returns without opening anything and
        // without telling the caller: it stays `void` on purpose, because `swayshellctl search` and the
        // $mod+p shortcut treat any answer of the IPC call as done, and a `bool` like toggleTaskView's
        // would need a new message and exit code in the CLI. tests/unit/test_startmenu_palette.py pins
        // this behaviour, so changing it is a decision, not an accident.
        function toggleSearch(): void {
            if (sessionLockScreen.locked || !Theme.crystal)
                return;
            if (panelHost.isOpen && panelHost.entry?.id === "startmenu" && panelHost.panelItem.searchPalette) {
                panelHost.close();
                return;
            }
            if (!(panelHost.isOpen && panelHost.entry?.id === "startmenu"))
                open("startmenu");
            if (panelHost.isOpen && panelHost.entry?.id === "startmenu")
                panelHost.panelItem.openPalette();
        }

        // Asked once at session start; false makes the caller try again.
        function firstSteps(): bool {
            if (sessionLockScreen.locked || Quickshell.screens.length === 0)
                return false;
            if (!(panelHost.isOpen && panelHost.entry?.id === "startmenu"))
                open("startmenu");
            if (!(panelHost.isOpen && panelHost.entry?.id === "startmenu" && panelHost.panelItem))
                return false;
            panelHost.panelItem.setPage("first-steps");
            return true;
        }

        function isOpen(): bool {
            return panelHost.isOpen;
        }

        function lock(): void {
            sessionLockScreen.lock();
        }

        function isLocked(): bool {
            return sessionLockScreen.isLocked();
        }
    }

    PanelHost {
        id: panelHost
        services: root.services
        startMenuPosition: root.startMenuPosition
    }

    MaintenanceService {
        id: sessionMaintenance
        probeOnStart: false
        onLaunchFinished: (success, files) => {
            if (!success)
                Quickshell.execDetached(["/usr/bin/notify-send", "--",
                    I18n.t(files ? "startmenu.this_pc" : "startmenu.task_manager"),
                    I18n.t(files ? "startmenu.files_failed" : "startmenu.terminal_failed")]);
        }
    }

    PackageWindow {
        id: packageWindow
        firewall: securityWindow
    }

    ExeSavesWindow { id: exeSavesWindow }

    WindowsSetupWindow { id: windowsSetupWindow }

    ModuleManagerWindow { id: moduleManagerWindow }

    SecurityWindow {
        id: securityWindow
    }

    PolkitAgentController {
        id: polkitAgent
        focusedOutput: workspaceService.focusedOutput
        blocked: sessionLockScreen.locked || sessionLockScreen.lockPending
    }

    LockScreen {
        id: sessionLockScreen
        focusedOutput: workspaceService.focusedOutput
        wallpapers: powerLoader.item?.wallpapers ?? null
        onLockRequested: {
            panelHost.close();
            securityWindow.close();
            polkitAgent.dismiss();
            for (const window of dockWindows.instances) window.closeMenu();
        }
    }

    Variants {
        id: barWindows
        model: Quickshell.screens

        PanelWindow {
            id: bar

            required property var modelData
            readonly property var options: root.runtime.bar
            readonly property string position: options.position
            readonly property bool vertical: BarGeometry.vertical(position)
            readonly property real length: vertical ? height : width
            readonly property int outerMargin: Theme.flatBar ? 0 : options.margin
            readonly property int wantedCount: Number(leftSection.wanted) + Number(centerLeftSection.wanted)
                                               + Number(centerSection.wanted) + Number(centerRightSection.wanted)
                                               + Number(rightSection.wanted)
            property bool shown: false

            // Showing the window can trigger Qt Quick to recalculate implicit widths.
            function updateShown(): void {
                shown = wantedCount > 0;
            }
            // Deferred calls of the bar are Timer children: removing its screen drops them.
            Timer {
                id: shownLater
                interval: 0
                onTriggered: bar.updateShown()
            }
            Timer {
                id: replacedLater
                interval: 0
                onTriggered: bar.applyReplaced()
            }
            onWantedCountChanged: shownLater.start()
            Component.onCompleted: shownLater.start()

            // Modules that a button of this bar already shows (ModuleHost.replaces), so they are not repeated.
            property var replacedModules: []
            // The buttons the last answer came from.
            property var replacingButtons: []
            // Module id → button of this bar that shows its status, for the modules with no button of
            // their own here: hidden by it, cut for lack of room or kept in the tray.
            property var standIns: ({})
            property bool trayShown: false
            // Decided on the bar as it would be with them already hidden, never on what is hidden now:
            // hiding them moves the limits of every section, and the answer must not undo itself.
            // A button replaces its modules only if it is on that bar.
            readonly property var replacement: {
                const sections = {left: leftSection, "center-left": centerLeftSection, center: centerSection,
                                  "center-right": centerRightSection, right: rightSection};
                const overflow = Resolved.overflowIds(root.runtime);
                const hosts = Object.values(sections).reduce((all, section) => all.concat(section.hosts(false)), []);
                let ids = [];
                const buttons = [];
                for (const host of hosts) {
                    if (!host.eligible || host.replaces.length === 0)
                        continue;
                    // Modules kept in the tray are not on the bar.
                    const candidate = ids.concat(host.replaces.filter(id => !overflow.includes(id)));
                    const shown = bar.shownWithout(sections, candidate);
                    if (buttons.concat(host.entry.id).every(id => shown.includes(id))) {
                        ids = candidate;
                        buttons.push(host.entry.id);
                    }
                }
                const shown = bar.shownWithout(sections, ids);
                const standIns = {};
                for (const host of hosts) {
                    if (!shown.includes(host.entry.id))
                        continue;
                    for (const id of host.replaces.concat(host.standsBy))
                        if (!shown.includes(id))
                            standIns[id] = host.entry.id;
                }
                return {ids: ids, buttons: buttons, standIns: standIns, trayShown: shown.includes("tray"),
                        loading: hosts.filter(host => host.loading).map(host => host.entry.id)};
            }
            // The modules that would be on the bar with those hidden.
            function shownWithout(sections: var, hidden: var): var {
                return Object.values(bar.fittedWithout(sections, hidden))
                    .reduce((all, fitted) => all.concat(fitted.ids), []);
            }
            // What would fit in each section with those modules hidden; a failed one never is.
            function fittedWithout(sections: var, hidden: var): var {
                const widths = {};
                const groups = {};
                for (const name of DragModel.sections()) {
                    groups[name] = sections[name].islandItems.map(island => island.hosts(false).map(host => {
                        if (host.eligible && (host.failed || !hidden.includes(host.entry.id)))
                            widths[host.entry.id] = bar.vertical ? host.implicitHeight : host.implicitWidth;
                        return host.entry.id;
                    }));
                }
                return DragModel.fittedBar(groups, widths, {width: bar.length, spacing: Theme.scaled(Theme.spacing),
                    padding: Theme.barPadding, controlSpacing: Theme.barControlSpacing,
                    islandSpacing: Theme.flatBar ? 0 : Theme.barPadding});
            }
            function applyReplaced(): void {
                const next = bar.replacement;
                // A rebuilt bar keeps the last answer until its buttons are back.
                if (next.loading.some(id => bar.replacingButtons.includes(id)))
                    return;
                bar.replacingButtons = next.buttons.concat(Object.values(next.standIns));
                bar.trayShown = next.trayShown;
                if (JSON.stringify(next.ids) !== JSON.stringify(bar.replacedModules))
                    bar.replacedModules = next.ids;
                if (JSON.stringify(next.standIns) !== JSON.stringify(bar.standIns))
                    bar.standIns = next.standIns;
            }
            // The module of this bar that opens the panel of one without a button: the tray for those
            // kept in it, else the button that stands in for it.
            function presenter(moduleId: string): string {
                if (bar.trayShown && Resolved.overflowIds(root.runtime).includes(moduleId))
                    return "tray";
                return bar.standIns[moduleId] ?? "";
            }
            // Run later: the sections are still being measured, or created, when it changes.
            onReplacementChanged: replacedLater.start()

            screen: modelData
            visible: shown
            anchors {
                top: bar.vertical || bar.position === "top"
                bottom: bar.vertical || bar.position === "bottom"
                left: !bar.vertical || bar.position === "left"
                right: !bar.vertical || bar.position === "right"
            }
            margins {
                top: bar.anchors.top ? bar.outerMargin : 0
                bottom: bar.anchors.bottom ? bar.outerMargin : 0
                left: bar.anchors.left ? bar.outerMargin : 0
                right: bar.anchors.right ? bar.outerMargin : 0
            }
            // The configured height scaled by the text size; the runtime keeps the unscaled one.
            implicitWidth: vertical ? Theme.barHeight : 0
            implicitHeight: vertical ? 0 : Theme.barHeight
            // Keep an alpha-capable Wayland surface across live style and opacity changes.
            surfaceFormat.opaque: false
            color: Theme.clear
            // Last module of this bar that opened its own menu.
            property Item menuHost: null
            // Keyboard focus only while a drag is in progress, so Escape can cancel it, or a module menu is open.
            WlrLayershell.keyboardFocus: barDrag.dragging || bar.menuHost?.menuOpen
                ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None

            Rectangle {
                id: flatBackground

                anchors.fill: parent
                visible: Theme.flatBar
                color: Theme.barBackground
            }

            Section {
                id: leftSection

                maxLength: DragModel.sideLimit(bar.length, Theme.scaled(Theme.spacing))
                islands: root.runtime.layout.left
                output: bar.modelData
                barWindow: bar
                dragController: barDrag
            }

            Section {
                id: centerLeftSection

                readonly property real gap: centerSection.start - leftSection.length
                start: leftSection.length + (gap - length) / 2
                maxLength: DragModel.innerLimit(gap, Theme.scaled(Theme.spacing))
                islands: root.runtime.layout["center-left"]
                output: bar.modelData
                barWindow: bar
                dragController: barDrag
            }

            Section {
                id: centerSection

                start: (bar.length - length) / 2
                // Keep the centred group inside the gap left by the wider side section.
                maxLength: DragModel.centerLimit(bar.length, leftSection.length, rightSection.length, Theme.scaled(Theme.spacing))
                islands: root.runtime.layout.center
                output: bar.modelData
                barWindow: bar
                dragController: barDrag
            }

            Section {
                id: centerRightSection

                readonly property real centerEnd: centerSection.start + centerSection.length
                readonly property real gap: rightSection.start - centerEnd
                start: centerEnd + (gap - length) / 2
                maxLength: DragModel.innerLimit(gap, Theme.scaled(Theme.spacing))
                islands: root.runtime.layout["center-right"]
                output: bar.modelData
                barWindow: bar
                dragController: barDrag
            }

            Section {
                id: rightSection

                start: bar.length - length
                maxLength: DragModel.sideLimit(bar.length, Theme.scaled(Theme.spacing))
                islands: root.runtime.layout.right
                output: bar.modelData
                barWindow: bar
                dragController: barDrag
            }

            // With no button here able to open it (cut for lack of room, or not on this bar), the
            // panel opens anyway, anchored at the end of the bar.
            Connections {
                target: root

                function onPanelRequested(moduleId, output) {
                    const target = root.runtime.modules[moduleId];
                    if (bar.modelData.name !== output || !target || target.panel === "")
                        return;
                    const presenter = bar.presenter(moduleId);
                    const sections = [leftSection, centerLeftSection, centerSection, centerRightSection,
                                      rightSection];
                    // A failed widget shows its warning but cannot open its own panel.
                    if (sections.some(section => section.hosts(false)
                            .some(host => host.visible && (host.entry.id === moduleId
                                    ? host.contractValid : host.entry.id === presenter))))
                        return;
                    const inset = (bar.vertical ? bar.width : bar.height) + bar.outerMargin + Theme.panelGap;
                    const extent = bar.vertical ? bar.modelData.width : bar.modelData.height;
                    const trailing = bar.position === "right" || bar.position === "bottom";
                    panelHost.toggle(target, bar.modelData, bar.length + bar.outerMargin,
                                     trailing ? extent - inset : inset, bar.position);
                }
            }

            BarDrag {
                id: barDrag

                runtime: root.runtime
                vertical: bar.vertical
                sections: ({left: leftSection, "center-left": centerLeftSection,
                            center: centerSection, "center-right": centerRightSection, right: rightSection})
                onDragStarted: panelHost.close()
            }

        }
    }

    Variants {
        id: dockWindows
        model: root.dock.enabled ? Quickshell.screens : []

        DockWindow {
            required property var modelData
            screen: modelData
            taskbar: taskbarLoader.item
            position: root.dock.position
            autohide: root.dock.autohide
            barMargin: Theme.flatBar ? 0 : root.runtime.bar.margin
        }
    }

    component Section: Item {
        id: section

        required property var islands
        required property var output
        required property var barWindow
        readonly property var entries: {
            const shown = Resolved.barIslands(islands, Resolved.overflowIds(root.runtime));
            const groups = Theme.flatBar && shown.length
                ? [shown.reduce((all, group) => all.concat(group), [])] : shown;
            return groups.map(group => group.map(id => root.runtime.modules[id]));
        }
        readonly property bool vertical: barWindow.vertical
        readonly property var islandItems: (vertical ? islandColumn : islandRow).children
            .filter(item => item !== islandRepeater).sort((a, b) => a.index - b.index)
        readonly property bool wanted: hosts(false).some(host => host.wanted)
        property real start: 0
        // Use fitted lengths for geometry before the positioner lays out its children.
        property real maxLength: Infinity
        // BarDrag of the bar window (null: modules are not draggable).
        property var dragController: null
        readonly property real length: {
            let used = 0;
            for (const island of islandItems) {
                const length = island.fittingLength;
                if (length > 0)
                    used += (used > 0 ? spacing : 0) + length;
            }
            return used;
        }
        readonly property real spacing: Theme.flatBar ? 0 : Theme.barPadding
        x: vertical ? 0 : start
        y: vertical ? start : 0
        width: vertical ? barWindow.width : length
        height: vertical ? length : barWindow.height
        visible: wanted

        // Include clipped modules when checking which modules would fit after a move.
        function hosts(visibleOnly = true) {
            let found = [];
            for (const island of islandItems) {
                if (!visibleOnly || island.visible)
                    found = found.concat(island.hosts(visibleOnly));
            }
            return found;
        }

        // Intent length of the preceding islands, including section spacing.
        function lengthBefore(islandIndex) {
            let used = 0;
            for (const island of islandItems) {
                if (island.index >= islandIndex)
                    break;
                const length = island.intentLength;
                if (length <= 0)
                    continue;
                used += (used > 0 ? spacing : 0) + length;
            }
            return used;
        }

        Row {
            id: islandRow
            spacing: section.spacing
        }

        Column {
            id: islandColumn
            spacing: section.spacing
        }

        Repeater {
            id: islandRepeater

            parent: section.vertical ? islandColumn : islandRow
            model: section.entries

            Rectangle {
                id: island

                required property var modelData
                required property int index
                readonly property var moduleItems: (section.vertical ? controlsColumn : controlsRow).children
                    .filter(item => item !== moduleRepeater).sort((a, b) => a.index - b.index)
                readonly property bool wanted: hosts(false).some(host => host.wanted)
                // The island shows while at least one of its modules fits; modules are
                // trimmed one by one (ModuleHost.fits), so a lone module that does not
                // fit hides its island instead of overlapping the neighbouring sections.
                readonly property real fittingLength: {
                    const items = moduleItems;
                    for (let i = items.length - 1; i >= 0; i--) {
                        if (items[i].wanted && items[i].fits)
                            return lengthThrough(items[i].index);
                    }
                    return 0;
                }
                readonly property bool fits: fittingLength > 0
                function hosts(visibleOnly) {
                    return moduleItems.filter(item => !visibleOnly || item.visible);
                }

                // Measure the prefix from implicit sizes so clipping a module
                // cannot feed back into the calculation.
                readonly property real intentLength: lengthThrough(Infinity)

                function lengthThrough(last) {
                    let used = 0;
                    let any = false;
                    for (const item of moduleItems) {
                        if (item.index > last)
                            break;
                        if (!item.wanted)
                            continue;
                        used += (any ? Theme.barControlSpacing : 0)
                            + (section.vertical ? item.implicitHeight : item.implicitWidth);
                        any = true;
                    }
                    return any ? used + 2 * Theme.barPadding : 0;
                }

                width: section.vertical ? section.width : fittingLength
                height: section.vertical ? fittingLength : section.height
                visible: wanted && fits
                radius: Theme.barRadius
                color: Theme.flatBar ? Theme.clear : Theme.barBackground
                border.width: Theme.barBorderWidth
                border.color: Theme.barBorder

                Repeater {
                    model: Theme.flatBar ? 0 : 2

                    Item {
                        required property int index
                        x: section.vertical || index === 0 ? 0 : island.width - width
                        y: !section.vertical || index === 0 ? 0 : island.height - height
                        width: section.vertical ? island.width : Theme.barPadding
                        height: section.vertical ? Theme.barPadding : island.height

                        DragSource {
                            controller: section.dragController
                            moduleId: island.modelData[0].id
                            groupItem: island
                        }
                        HoverHandler {
                            enabled: section.dragController?.allowed === true
                            cursorShape: section.dragController?.dragging ? Qt.ClosedHandCursor : Qt.OpenHandCursor
                        }
                    }
                }

                Row {
                    id: controlsRow

                    x: Theme.barPadding
                    height: parent.height
                    spacing: Theme.barControlSpacing
                }

                Column {
                    id: controlsColumn

                    y: Theme.barPadding
                    width: island.width
                    spacing: Theme.barControlSpacing
                }

                Repeater {
                    id: moduleRepeater

                    parent: section.vertical ? controlsColumn : controlsRow
                    model: island.modelData

                    ModuleHost {
                        id: module

                        required property var modelData
                        required property int index
                        readonly property Item dragIsland: island
                        // Cumulative length of preceding islands and modules must fit. No
                        // module is exempt: if even the first does not fit it is hidden.
                        readonly property bool fits: {
                            // A rebuilt bar can re-run this while the old module waits to be deleted,
                            // its island already gone (replacedModules changing makes it wanted again).
                            if (!module.wanted || !island)
                                return false;
                            const own = island.lengthThrough(module.index);
                            const before = section.lengthBefore(island.index);
                            return before + (before > 0 ? section.spacing : 0) + own <= section.maxLength;
                        }

                        replaced: section.barWindow.replacedModules.includes(modelData.id)

                        visible: wanted && fits
                        // Controls are a little shorter than the island: breathing room, not a slab.
                        vertical: section.vertical
                        barPosition: section.barWindow.position
                        barMargin: section.barWindow.outerMargin
                        width: vertical ? controlsColumn.width : implicitWidth
                        height: vertical ? implicitHeight : Math.min(controlsRow.height, Theme.controlHeight)
                        anchors.verticalCenter: parent && parent === controlsRow ? parent.verticalCenter : undefined
                        entry: modelData
                        screen: section.output
                        services: root.services
                        suppressClick: section.dragController !== null && section.dragController.suppressClick
                        onMenuOpenChanged: if (menuOpen) section.barWindow.menuHost = module

                        DragSource {
                            controller: section.dragController
                            moduleId: module.entry.id
                        }

                        // Opens the panel of an entry under this module: its own, or one kept behind it.
                        function present(target: var): void {
                            // A drag (or the click that ends one) must not open the panel.
                            if (module.suppressClick)
                                return;
                            const bar = section.barWindow;
                            bar.menuHost?.closeMenu();
                            if (typeof dockWindows !== "undefined")
                                for (const window of dockWindows.instances) window.closeMenu();
                            const center = module.mapToItem(null, module.width / 2, module.height / 2);
                            const along = (bar.vertical ? center.y : center.x) + bar.outerMargin;
                            const thickness = bar.vertical ? bar.width : bar.height;
                            const extent = bar.vertical ? module.screen.width : module.screen.height;
                            const inset = thickness + bar.outerMargin + Theme.panelGap;
                            const trailing = bar.position === "right" || bar.position === "bottom";
                            panelHost.toggle(target, module.screen, along,
                                             trailing ? extent - inset : inset, bar.position);
                        }

                        onPanelRequested: module.present(module.entry)

                        Connections {
                            target: root

                            function onPanelRequested(moduleId, output) {
                                if (module.screen.name !== output)
                                    return;
                                if (module.entry.id === moduleId) {
                                    module.openPanel();
                                } else if (module.visible
                                        && module.entry.id === section.barWindow.presenter(moduleId)) {
                                    // A module without its own button: this one opens its panel.
                                    const hidden = root.runtime.modules[moduleId];
                                    if (hidden && hidden.panel !== "")
                                        module.present(hidden);
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
