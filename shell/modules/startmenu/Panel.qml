pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import qs.core
import qs.ui
import "Search.js" as Search

FocusScope {
    id: panel

    required property var settings
    required property var screen
    required property var services

    readonly property var power: services?.power
    readonly property var appearance: services?.appearance
    readonly property var wallpapers: power?.wallpapers
    property string wallpaperTarget: "desktop"
    property string wallpaperMode: "fill"
    readonly property var wallpaperPages: ({
        wallpapers: "appearance", "wallpaper-image": "wallpapers", "wallpaper-target": "wallpapers",
        "wallpaper-mode": "wallpapers", "wallpaper-file": "wallpaper-image", "wallpaper-color": "wallpaper-mode"
    })
    readonly property bool wallpaperInput: page === "wallpaper-file" || page === "wallpaper-color"
    readonly property var categories: [
        item("apps", "startmenu.apps", "apps", "Apps Applications", true, 0),
        item("install", "startmenu.install", "download", "Install Packages", true, 1),
        item("remove", "startmenu.remove", "trash", "Remove Uninstall Packages", true, 2),
        item("gaming", "startmenu.gaming", "gamepad", "Gaming Games", true, 3),
        item("update", "startmenu.update", "update", "Update Maintenance", true, 4),
        item("appearance", "startmenu.appearance", "appearance", "Appearance", true, 5),
        item("modules", "settings.modules", "setup", "Modules", true, 6),
        item("system", "startmenu.system", "system", "System", true, 7),
        item("energy", "module.power.name", "energy", "Power Energy", true, 8)
    ].sort((a, b) => a.order - b.order)
    readonly property var powerActions: [
        item("lock", "power.lock", "locked", "Lock"),
        item("suspend", "power.suspend", "suspend", "Suspend Sleep"),
        item("hibernate", "power.hibernate", "hibernate", "Hibernate"),
        item("logout", "power.logout", "logout", "Log out"),
        item("reboot", "power.reboot", "reboot", "Reboot Restart"),
        item("poweroff", "power.poweroff", "power", "Power off Shutdown")
    ]
    readonly property var maintenanceData: maintenance.data
    readonly property var defaultRoles: ["browser", "files", "terminal", "editor", "images", "video"]
    property var defaultEntries: []
    property var flatpakEntries: []
    readonly property bool showingShortcuts: page === "shortcuts"
    readonly property var defaultPages: defaultRoles.reduce((all, role) => {
        const target = "defaults-" + role;
        const recommended = maintenanceData.recommended_apps?.[role];
        all[target] = page !== target ? [] : defaultEntries.concat(recommended && !defaultsRunner.running
            && !defaultEntries.some(entry => recommended.ids.includes(entry.desktopId)) ? [{
                id: "install-default", role, label: I18n.t("startmenu.default_install", {name: recommended.name}),
                icon: "download"
            }] : []);
        return all;
    }, {})
    readonly property var messagingApps: ["telegram", "signal", "element", "whatsapp"].map(id =>
        item(id, "startmenu.messaging_" + id, id, id))
    readonly property bool nativeInstaller: Boolean(maintenanceData.native_installer)
    readonly property var installGames: [
        item("steam", "startmenu.game_steam", "steam", "Steam"),
        ...(nativeInstaller ? [item("lutris", "startmenu.game_lutris", "lutris", "Lutris")] : []),
        item("battlenet", "startmenu.game_battlenet", "gamepad", "Battle.net Blizzard Lutris"),
        item("proton-ge", "startmenu.game_proton_ge", "proton-ge", "Proton-GE")
    ]
    readonly property var themeOptions: {
        const list = configuration.data && Array.isArray(configuration.data.themes) ? configuration.data.themes : [];
        return list.length > 0 ? list : [Theme.themeName || "catppuccin-mocha"];
    }
    readonly property var choices: ({
        themes: {key: "theme", icon: "appearance", options: themeOptions},
        accents: {key: "accent", icon: "palette", options: Theme.accentOptions},
        source: {key: "theme.source", icon: "theme-source", options: ["swayshell", "builtin"]},
        style: {key: "style", icon: "bar-style", options: ["plano", "gotas"]},
        bgmode: {key: "background.mode", icon: "background-mode", options: ["transparent", "glass", "solid"]},
        bgcolor: {key: "background.color", icon: "background-color", options: ["auto", "black"]}
    })
    readonly property var optionPages: Object.keys(choices).reduce((all, id) => {
        all[id] = choices[id].options.map(value => ({
            id: value, label: optionLabel(value), icon: choices[id].icon, aliases: [I18n.fallback[optionKey(value)] ?? ""]
        }));
        return all;
    }, ({groups: [item("clear", "startmenu.clear_groups", "clear-groups", "Clear groups")]}))
    readonly property string typed: search.text.trim()
    readonly property var customEntries: typed !== "" && (page === "groups"
            || ((page === "accents" || page === "bgcolor") && /^#[0-9a-fA-F]{6}$/.test(typed)))
        ? [{id: "custom", page, label: I18n.t("startmenu.use_value", {value: typed}),
            icon: choices[page]?.icon ?? "groups", aliases: []}]
        : []
    readonly property var pages: Object.assign({
        root: categories,
        install: [
            ...(nativeInstaller ? [item("install-packages", "startmenu.packages", "package", "Official Packages")] : []),
            item("install-web-apps", "startmenu.web_apps", "web", "Web apps"),
            item("install-flatpak", "startmenu.flatpak", "flatpak", "Flatpak", true),
            ...(maintenanceData.flatpak && !maintenanceData.flathub
                ? [item("add-flathub", "startmenu.add_flathub", "flatpak", "Add Flathub")] : []),
            ...(maintenanceData.aur_supported ? [item("install-aur", "startmenu.aur", "aur", "AUR")] : []),
            item("install-messaging", "startmenu.messaging", "chat", "Messaging", true),
            item("install-gaming", "startmenu.gaming", "gamepad", "Gaming Games", true),
            item("compatibility", "startmenu.compatibility", "run-exe", "Compatibility", true),
            item("ai", "startmenu.ai", "robot", "AI", true)
        ],
        "install-flatpak": flatpakEntries,
        "install-gaming": installGames,
        ai: Object.keys(maintenanceData.ai ?? {}).filter(id => maintenanceData.ai[id] !== "startmenu.ai_installer_required"
            && maintenanceData.ai[id] !== "startmenu.ai_arch_unsupported").map(id =>
                Object.assign(item(id, "startmenu.ai_" + id, "", ""), {
                    glyph: ({antigravity: "A", claude: "C", grok: "G", codex: "X", hermes: "H", chatgpt: "O"})[id],
                    detail: maintenanceData.ai[id] === "installed" ? I18n.t("startmenu.ai_installed") : ""
                })),
        compatibility: [
            ...(nativeInstaller || maintenanceData.wine ? [Object.assign(
                item("run-exe", "startmenu.game_run_exe", "run-exe", "Run Windows exe msi"),
                {description: I18n.t("startmenu.game_run_exe_description")})] : []),
            item("proton-ge", "startmenu.game_proton_ge", "proton-ge", "Proton-GE Flathub Steam")
        ],
        remove: [
            item("remove-packages", "startmenu.packages", "package", "paquetes packages", true),
            item("remove-web-apps", "startmenu.web_apps", "web", "Web apps"),
            item("remove-flatpak", "startmenu.flatpak", "flatpak", "Flatpak"),
            item("remove-messaging", "startmenu.messaging", "chat", "Messaging", true),
            item("remove-gaming", "startmenu.gaming", "gamepad", "Gaming Games"),
            item("remove-modules", "settings.modules", "module-toggle", "Modules")
        ],
        "install-messaging": messagingApps,
        "remove-messaging": messagingApps,
        "remove-packages": [
            item("remove-user-packages", "startmenu.user_packages", "user-packages", "User installed packages"),
            item("remove-all-packages", "startmenu.all_packages", "all-packages", "All installed packages")
        ],
        apps: [
            item("thispc", "startmenu.this_pc", "folder", "Files This PC Este equipo"),
            ...apps.entries.map(entry => ({
                id: entry.id, label: entry.name, path: entry.path, aliases: [entry.generic, ...entry.keywords],
                icon: "application", iconName: entry.icon
            }))
        ],
        modules: (configuration.data?.modules ?? []).map(entry => ({
            id: entry.id, label: Theme.plainText(entry.name ?? entry.id, Theme.menuTextLimit),
            module: entry,
            reason: ["missing", "error"].includes(entry.status)
                ? Theme.plainText(entry.reason, Theme.menuTextLimit) : ""
        })),
        system: [
            item("task-manager", "startmenu.task_manager", "cpu", "Task Manager btop"),
            item("system-information", "startmenu.information", "about", "System Information Fastfetch"),
            item("shortcuts", "startmenu.shortcuts", "setup", "Keyboard Shortcuts", true),
            item("defaults", "startmenu.defaults", "apps", "Default Applications", true)
        ],
        defaults: defaultRoles.map(role => item("defaults-" + role, "startmenu.default_" + role, "apps", role, true)),
        energy: powerActions,
        appearance: [
            item("mode", "startmenu.panel_mode", "nightlight", "Theme Mode Light Dark Claro Oscuro"),
            item("accents", "startmenu.accent", "palette", "Accent", true),
            item("source", "startmenu.theme_source", "theme-source", "Theme source swayshell default builtin", true),
            item("style", "startmenu.bar_style", "bar-style", "Bar style flat pills", true),
            item("bgmode", "startmenu.background_mode", "background-mode", "Bar and panel background transparent glass solid", true),
            item("bgcolor", "startmenu.background_color", "background-color", "Background color", true),
            item("themes", "startmenu.theme", "appearance", "Theme Palette Preset Tema Paleta", true),
            item("wallpapers", "wallpaper.title", "wallpaper", "Wallpapers Backgrounds", true),
            item("groups", "startmenu.groups", "groups", "Module groups", true)
        ],
        wallpapers: [
            item("wallpaper-image", "wallpaper.image", "wallpaper", "Image", true),
            item("wallpaper-target", "wallpaper.target", "system", "Destination", true),
            item("wallpaper-mode", "wallpaper.mode", "background-mode", "Scaling mode", true),
            item("wallpaper-restore", "wallpaper.restore", "discard", "Restore default")
        ],
        "wallpaper-image": (wallpapers?.images ?? []).map((image, index) => ({
            id: "wallpaper-image-" + index, label: Theme.plainText(image.name, Theme.menuTextLimit),
            path: image.path, icon: "wallpaper"
        })).concat([item("wallpaper-file", "wallpaper.other_file", "theme-source", "Other file", true)]),
        "wallpaper-target": [
            item("desktop", "wallpaper.desktop", "system", "Desktop"),
            item("lock", "wallpaper.lock_screen", "locked", "Lock screen"),
            item("both", "wallpaper.both", "wallpaper", "Both")
        ],
        "wallpaper-mode": [
            item("fill", "wallpaper.fill", "wallpaper", "Fill"),
            item("fit", "wallpaper.fit", "wallpaper", "Fit"),
            item("center", "wallpaper.center", "wallpaper", "Center"),
            item("tile", "wallpaper.tile", "wallpaper", "Tile"),
            item("wallpaper-color", "wallpaper.solid", "background-color", "Solid color", true)
        ],
        update: [
            item("shell-update", "startmenu.update_shell", "shell-update", "Update swayshell Git"),
            item("system-upgrade", "startmenu.update_system", "system-update", "System actualizar upgrade"),
            item("timezone", "startmenu.timezone", "timezone", "Time zone timezone", true),
            item("drivers", "startmenu.drivers", "gpu", "Drivers GPU", true),
            item("firmware", "startmenu.firmware", "firmware", "fwupd fwupdmgr")
        ],
        gaming: installGames,
        timezone: (maintenanceData.zones ?? []).map(zone => ({
            id: zone, label: zone, icon: "timezone", aliases: [zone.replace(/[/_]/g, " ")]
        })),
        drivers: (maintenanceData.gpus ?? []).map((gpu, index) => ({
            id: "gpu-" + index, label: Theme.plainText(gpu, Theme.menuTextLimit), icon: "gpu", displayOnly: true
        })).concat([item("mesa", "startmenu.mesa", "mesa", "Install Update Mesa drivers AMD Intel")])
    }, optionPages, defaultPages)
    readonly property var searchIndex: Search.indexMenu(pages)
    readonly property bool filtering: Search.searchKey(search.text) !== ""
    readonly property var menuEntries: (pages[page] ?? []).map(entry => Object.assign({page}, entry))
    readonly property var matches: filtering
        ? Search.search(searchIndex, page, search.text, () => true, I18n.selectedLanguage) : []
    readonly property var visibleEntries: page === "install-flatpak" ? menuEntries.filter(entry => !filtering
        || Search.searchKey(entry.label + " " + entry.description).includes(Search.searchKey(search.text))) : wallpaperInput
        ? (page === "wallpaper-color" || search.text ? [Object.assign({page},
            item("wallpaper-apply", "settings.apply", "apply", "Apply"))] : []) : filtering
        ? (page === "groups" ? customEntries : matches.concat(customEntries)) : menuEntries
    readonly property string armedAction: power?.armedAction ?? ""
    readonly property bool confirming: armedAction !== ""
    readonly property string armedLabel: powerActions.find(action => action.id === armedAction)?.label ?? ""
    readonly property string statusMessage: {
        if (localMessage)
            return I18n.t(localMessage);
        const selected = visibleEntries[menuList.currentIndex];
        if (selected && !selected.displayOnly && unavailableReason(selected))
            return reasonText(selected);
        if ((page === "root" || page === "energy") && power?.message)
            return power.message;
        if (page in wallpaperPages) {
            if (wallpapers?.running) return I18n.t("settings.working");
            if (wallpapers?.messageKey) return I18n.t(wallpapers.messageKey);
            if (page === "wallpaper-image" && wallpapers?.loading) return I18n.t("startmenu.loading");
            if (page === "wallpaper-file") return I18n.t("wallpaper.path_hint");
            if (page === "wallpaper-color") return I18n.t("wallpaper.color_hint");
        }
        if (page === "modules" && configuration.moduleMessage)
            return I18n.t(configuration.moduleMessage);
        if (page === "appearance" || page in choices || page === "groups")
            return I18n.t(appearance?.messageKey || (configuration.failed ? "settings.load_failed"
                : ({accents: "startmenu.hex_hint", bgcolor: "startmenu.hex_hint", groups: "startmenu.groups_hint"})[page] ?? ""));
        if (page === "apps") {
            if (apps.loading) return I18n.t("startmenu.loading");
            if (apps.failed) return I18n.t("startmenu.load_failed");
            if (apps.entries.length === 0) return I18n.t("startmenu.empty");
        }
        if (page === "update" || page === "timezone" || page === "drivers" || page === "ai") {
            if (maintenance.loading) return I18n.t("startmenu.maintenance_loading");
            if (page === "timezone" && !maintenanceData.zones?.length)
                return I18n.t("startmenu.zones_unavailable");
            if (page === "drivers" && !maintenanceData.mesa)
                return maintenanceData.gpus?.length ? I18n.t("startmenu.drivers_unavailable")
                    : I18n.t("startmenu.gpus_unavailable");
        }
        if (page in defaultPages && defaultsRunner.running)
            return I18n.t("settings.working");
        if (page === "install-flatpak" && flatpakReader.running)
            return I18n.t("startmenu.loading");
        return visibleEntries.length === 0 ? I18n.t("startmenu.no_results") : "";
    }
    property string page: "root"
    property string localMessage: ""
    property bool closing: false

    readonly property real chromeHeight: 2 * Theme.menuPadding + Theme.menuHeaderHeight + Theme.menuSectionSpacing
    readonly property real rootRowsHeight: categories.reduce((total, entry) =>
        total + unscaledRowHeight(entry), (categories.length - 1) * Theme.menuRowSpacing)
    readonly property real maxHeight: (screen?.height ?? Theme.menuFallbackHeight) * Theme.menuMaxHeightRatio
    readonly property real rowScale: Math.min(1, Math.max(0, (implicitHeight - chromeHeight) / rootRowsHeight))
    readonly property real rowSpacing: Theme.menuRowSpacing * rowScale
    readonly property real dividerHeight: Theme.menuDividerHeight * rowScale

    implicitWidth: Math.min(Theme.menuWidth, screen?.width ?? Theme.menuWidth)
    implicitHeight: Math.min(maxHeight, Math.max(Theme.menuMinHeight, Theme.menuHeight))

    Component.onCompleted: {
        power?.refreshHibernate();
        configuration.reload();
        maintenance.refresh();
        search.forceActiveFocus();
    }
    onConfirmingChanged: if (!confirming) search.forceActiveFocus()
    Component.onDestruction: if (confirming && power?.armedAction) power.cancel()

    function item(id: string, key: string, icon: string, english: string, submenu = false, order = 0): var {
        return {id, label: I18n.t(key), icon, aliases: [english, I18n.fallback[key] ?? ""], submenu, order};
    }

    function optionKey(value: string): string {
        return ["startmenu.opt_" + value, "startmenu.accent_" + value].find(key => I18n.fallback[key]) ?? "";
    }

    function optionLabel(value: string): string {
        const key = optionKey(value);
        return key ? I18n.t(key) : value;
    }

    function currentChoice(level: string): string {
        if (level === "accents")
            return Theme.accentChoice;
        if (level === "themes")
            return (configuration.data && configuration.data.themeName) || Theme.themeName;
        const bar = configuration.data ? configuration.data.bar : null;
        return ({source: configuration.data ? configuration.data.themeSource : "",
            style: bar ? bar.style : "",
            bgmode: bar && bar.background ? bar.background.mode : "",
            bgcolor: bar && bar.background ? bar.background.color : ""})[level] ?? "";
    }

    function saveChoice(level: string, entry: var): void {
        const custom = entry.id === "custom";
        appearance.save(choices[level]?.key ?? "groups", custom ? typed : entry.id === "clear" ? "" : entry.id);
        if (custom)
            search.clear();
    }

    function unscaledRowHeight(entry: var): real {
        return (entry.parentLabel || entry.mode || entry.description && !entry.displayOnly
            ? Theme.menuDetailHeight : Theme.menuRowHeight)
            + (entry.divider ? Theme.menuDividerHeight : 0);
    }

    function close(): void {
        closing = true;
        panel.Window.window?.close();
    }

    function setPage(target: string, selection = 0): void {
        search.clear();
        page = target;
        localMessage = "";
        if (target === "ai")
            maintenance.refresh();
        if (target in defaultPages) {
            defaultEntries = [];
            loadDefaults(target, "");
        }
        if (target === "install-flatpak" && !flatpakReader.running) {
            flatpakEntries = [];
            flatpakReader.arguments = ["flatpak-apps"];
            flatpakReader.running = true;
        }
        if (target === "appearance" || target in choices)
            configuration.reload();
        if (target in wallpaperPages && wallpapers) {
            wallpapers.messageKey = "";
            if (target === "wallpapers" || target === "wallpaper-image")
                wallpapers.refresh();
        }
        menuList.currentIndex = Math.min(selection, visibleEntries.length - 1);
        menuList.positionViewAtIndex(Math.max(0, menuList.currentIndex), ListView.Contain);
        if (!showingShortcuts)
            search.forceActiveFocus();
    }

    function loadDefaults(target: string, desktopId: string): void {
        if (defaultsRunner.running)
            return;
        defaultsRunner.target = target;
        defaultsRunner.arguments = [desktopId ? "set" : "list", I18n.selectedLanguage,
            target.slice("defaults-".length), ...(desktopId ? [desktopId] : [])];
        defaultsRunner.running = true;
    }

    function back(): void {
        if (confirming)
            return;
        if (page === "root")
            return;
        const parent = page in defaultPages ? "defaults"
            : page in choices || page === "groups" ? "appearance" : wallpaperPages[page]
            ?? ({timezone: "update", drivers: "update", "remove-packages": "remove",
                "install-messaging": "install", "install-flatpak": "install", "install-gaming": "install",
                "remove-messaging": "remove", compatibility: "install", ai: "install",
                shortcuts: "system", defaults: "system"})[page] ?? "root";
        setPage(parent, pages[parent].findIndex(entry => entry.id === page));
    }

    function interactive(entry: var): bool {
        const reason = unavailableReason(entry);
        return !entry.displayOnly && (!reason || !!installableComponent(reason));
    }

    function installableComponent(reason: string): string {
        if (maintenance.launching)
            return "";
        if (!maintenanceData.component_install)
            return "";
        return ({
            "startmenu.flatpak_missing": "flatpak",
            "startmenu.messaging_missing": "flatpak",
            "startmenu.fastfetch_missing": "fastfetch",
            "startmenu.fzf_missing": "fzf",
            "startmenu.web_browser_missing": "chromium",
            "startmenu.firmware_missing": "fwupd"
        })[reason] ?? "";
    }

    function reasonText(entry: var): string {
        const reason = unavailableReason(entry);
        const name = ({
            "startmenu.flatpak_missing": "Flatpak", "startmenu.messaging_missing": "Flatpak",
            "startmenu.fastfetch_missing": "fastfetch", "startmenu.fzf_missing": "fzf",
            "startmenu.web_browser_missing": "Chromium", "startmenu.firmware_missing": "fwupd"
        })[reason];
        return entry.reason || (name ? I18n.t(installableComponent(reason) ? "startmenu.missing_install"
            : "startmenu.missing", {name}) : reason ? I18n.t(reason) : "");
    }

    function unavailableReason(entry: var): string {
        const level = entry.page ?? page;
        if (entry.id === "battlenet" && (level === "gaming" || level === "install-gaming")) {
            if (maintenance.loading) return "startmenu.maintenance_loading";
            if (!maintenanceData.lutris) return "startmenu.lutris_missing";
            return maintenanceData.foot ? "" : "startmenu.foot_missing";
        }
        if (["install", "install-flatpak", "install-gaming", "install-messaging", "ai", "compatibility", "gaming"].includes(level))
            return "";
        if (entry.id === "thispc" || entry.id === "task-manager") {
            if (maintenance.loading) return "startmenu.maintenance_loading";
            if (maintenance.launching) return "settings.working";
            if (entry.id === "thispc") return maintenanceData.thunar ? "" : "startmenu.thunar_missing";
            return maintenanceData.foot ? "" : "startmenu.foot_missing";
        }
        if (level === "energy") {
            if (!power?.can(entry.id))
                return entry.id === "lock" && power?.lockReason ? power.lockReason
                    : entry.id === "hibernate" ? "startmenu.hibernate_unavailable" : "startmenu.power_unavailable";
            return power.busy ? "settings.working" : "";
        }
        if (level in wallpaperPages || entry.id === "wallpapers") {
            if (!wallpapers) return "startmenu.appearance_unavailable";
            if (wallpapers.running) return "settings.working";
            if (wallpaperMode === "solid" && (level === "wallpaper-image" || level === "wallpaper-file"))
                return "wallpaper.image_mode_required";
            return "";
        }
        if (level === "modules") {
            if (configuration.canToggle(entry.module))
                return "";
            if (configuration.busy || configuration.failed)
                return configuration.moduleMessage;
            return "startmenu.module_unavailable";
        }
        if (level in choices || level === "groups" || entry.id === "mode")
            return !appearance ? "startmenu.appearance_unavailable" : appearance.running ? "settings.working" : "";
        if (level in defaultPages)
            return defaultsRunner.running ? "settings.working" : "";
        if (level === "remove-messaging" || level === "remove" || level === "remove-packages"
                || level === "update" || level === "timezone" || level === "drivers"
                || entry.id === "system-information")
            return maintenanceReason(entry, level);
        return "";
    }

    function catalogDependency(action: string): string {
        switch (action) {
        case "shell-update":
            return maintenanceData.shell_update ? "" : "startmenu.shell_update_no_git";
        case "system-information":
            return maintenanceData.fastfetch ? "" : "startmenu.fastfetch_missing";
        case "telegram":
        case "signal":
        case "element":
        case "remove-flatpak":
            return maintenanceData.flatpak ? "" : "startmenu.flatpak_missing";
        default:
            return "";
        }
    }

    function maintenanceReason(entry: var, level: string): string {
        if (maintenance.loading)
            return "startmenu.maintenance_loading";
        const dependency = catalogDependency(entry.id);
        if (dependency)
            return dependency;
        if (entry.submenu) {
            if (entry.id === "timezone" && !maintenanceData.zones?.length)
                return "startmenu.zones_unavailable";
            if (entry.id === "drivers" && !maintenanceData.gpus?.length)
                return "startmenu.gpus_unavailable";
            return "";
        }
        if (entry.id === "system-information" || entry.id === "shell-update")
            return maintenanceData.foot ? "" : "startmenu.foot_missing";
        if (level === "install-messaging" || level === "remove-messaging")
            return maintenanceData.foot ? "" : "startmenu.foot_missing";
        if (level === "install" || level === "remove" || level === "remove-packages") {
            if (!maintenanceData.foot)
                return "startmenu.foot_missing";
            if (level === "remove-packages" || entry.id === "install-packages") {
                if (!maintenanceData.native_packages)
                    return "startmenu.manager_missing";
                if (!maintenanceData.terminal)
                    return "startmenu.terminal_missing";
            }
            if (entry.id === "remove-modules" || entry.id === "remove-gaming")
                return "";
            return maintenanceData.fzf ? "" : "startmenu.fzf_missing";
        }
        if (entry.id === "system-upgrade") {
            if (maintenanceData.upgrade_reason)
                return maintenanceData.upgrade_reason;
            if (!maintenanceData.manager)
                return "startmenu.manager_missing";
        }
        if (entry.id === "firmware" && !maintenanceData.firmware)
            return "startmenu.firmware_missing";
        if (entry.id === "mesa" && !maintenanceData.mesa)
            return "startmenu.drivers_unavailable";
        if (!maintenanceData.terminal)
            return "startmenu.terminal_missing";
        return "";
    }

    function activate(entry: var): void {
        if (!entry || closing || confirming || !interactive(entry))
            return;
        const level = entry.page ?? page;
        localMessage = "";
        const installAction = entry.id === "install-default" || level === "install-flatpak"
            || entry.id === "install-flatpak" && !maintenanceData.flathub
            || !entry.submenu && ["install", "install-gaming", "gaming", "compatibility", "ai", "install-messaging"].includes(level);
        if (installAction && !maintenanceData.foot) {
            localMessage = "startmenu.foot_missing";
            return;
        }
        const component = installableComponent(unavailableReason(entry));
        if (component) {
            maintenance.run("install-component", component);
        } else if (entry.id === "install-flatpak" && !maintenanceData.flathub) {
            maintenance.run("add-flathub", "");
        } else if (entry.submenu) {
            if (entry.id === "wallpaper-color")
                wallpaperMode = "solid";
            const options = choices[entry.id]?.options;
            setPage(entry.id, options ? Math.max(0, options.indexOf(currentChoice(entry.id))) : 0);
        } else if (level === "apps") {
            if (entry.id === "thispc")
                maintenance.openComputer();
            else
                apps.launch(entry);
        } else if (entry.id === "task-manager") {
            maintenance.openTaskManager();
        } else if (entry.id === "system-information") {
            maintenance.run(entry.id, JSON.stringify({
                accent: "#" + String(Theme.accent).slice(-6),
                text: "#" + String(Theme.text).slice(-6),
                muted: "#" + String(Theme.muted).slice(-6)
            }));
        } else if (entry.id === "install-default") {
            maintenance.run(entry.id, entry.role);
        } else if (level in defaultPages) {
            loadDefaults(level, entry.desktopId);
        } else if (level === "energy") {
            if (power.needsConfirmation(entry.id))
                power.arm(entry.id);
            else
                power.execute(entry.id);
        } else if (level === "modules") {
            if (page !== level)
                setPage(level, pages[level].findIndex(row => row.id === entry.id));
            configuration.toggle(entry.module);
        } else if (level in choices || level === "groups") {
            saveChoice(level, entry);
        } else if (level in wallpaperPages) {
            if (page !== level)
                setPage(level);
            wallpapers.messageKey = "";
            if (level === "wallpaper-target")
                wallpaperTarget = entry.id;
            else if (level === "wallpaper-mode")
                wallpaperMode = entry.id;
            else if (entry.id === "wallpaper-restore")
                wallpapers.run("restore", [wallpaperTarget, wallpaperMode, ""]);
            else if (level === "wallpaper-color")
                wallpapers.run("apply", [wallpaperTarget, "solid", typed]);
            else
                wallpapers.run("apply", [wallpaperTarget, wallpaperMode, entry.path ?? search.text]);
        } else if (entry.id === "mode") {
            appearance.save("panelMode", Theme.light ? "dark" : "light");
        } else if (level === "gaming" || level === "install-gaming" || level === "compatibility") {
            maintenance.run(entry.id, "");
        } else if (level === "install-flatpak") {
            maintenance.run("install-flatpak-app", entry.ref);
        } else if (level === "ai") {
            maintenance.run("install-ai", entry.id);
        } else if (level === "install-messaging" || level === "remove-messaging") {
            maintenance.run(level, entry.id);
        } else if (level === "update" || level === "timezone" || level === "drivers"
                   || level === "install" || level === "remove" || level === "remove-packages") {
            maintenance.run(level === "timezone" ? "timezone" : entry.id, level === "timezone" ? entry.id : "");
        }
    }

    function activateSelection(event: var): void {
        if (confirming) {
            confirmation.activate(event);
        } else if (!event.isAutoRepeat && !confirmation.settling && menuList.currentIndex >= 0) {
            activate(visibleEntries[menuList.currentIndex]);
        }
    }

    function handleKey(event: var): bool {
        switch (event.key) {
        case Qt.Key_Escape:
            if (!confirming && search.preeditText)
                return true;
            if (!event.isAutoRepeat) {
                if (confirming) power.cancel();
                else if (search.text) search.clear();
                else if (page === "root") close();
                else back();
            }
            return true;
        case Qt.Key_Left:
            if (confirming || search.text || page === "root")
                return false;
            if (!event.isAutoRepeat) back();
            return true;
        case Qt.Key_Backspace:
            if (confirming || search.text || search.preeditText)
                return false;
            if (!event.isAutoRepeat) back();
            return true;
        case Qt.Key_Right:
            if (confirming || search.text)
                return false;
            if (!event.isAutoRepeat && visibleEntries[menuList.currentIndex]?.submenu)
                activateSelection(event);
            return true;
        case Qt.Key_Up:
        case Qt.Key_Down:
            if (confirming)
                return false;
            if (event.key === Qt.Key_Up) menuList.decrementCurrentIndex();
            else menuList.incrementCurrentIndex();
            if (menuList.currentIndex >= 0)
                menuList.positionViewAtIndex(menuList.currentIndex, ListView.Contain);
            return true;
        case Qt.Key_Return:
        case Qt.Key_Enter:
            activateSelection(event);
            return true;
        default: return false;
        }
    }

    // PanelHost forwards keys from the compositor's keyboard-grabbing backdrop.
    Keys.forwardTo: showingShortcuts ? (shortcutPanel.item ? [shortcutPanel.item] : [])
        : confirming ? [confirmation.focusedButton] : [search]
    Keys.onPressed: event => { if (confirming) event.accepted = handleKey(event); }

    ApplicationService {
        id: apps
        onLaunchFinished: success => {
            if (success)
                panel.close();
            else {
                panel.localMessage = "startmenu.launch_failed";
                console.warn(I18n.t("startmenu.launch_failed"));
            }
        }
    }

    ConfigurationService {
        id: configuration
        writer: panel.services?.settingsWriter ?? null
        applyOnToggle: true
    }

    Connections {
        target: panel.appearance
        function onRunningChanged(): void {
            if (!panel.appearance.running)
                configuration.reload();
        }
    }

    MaintenanceService {
        id: maintenance
        onLaunchFinished: (success, files) => {
            if (success)
                panel.close();
            else
                panel.localMessage = files ? "startmenu.files_failed" : "startmenu.terminal_failed";
        }
    }

    ScriptProcess {
        id: flatpakReader
        script: "modules/startmenu/maintenance.py"
        onExited: code => {
            if (panel.page !== "install-flatpak") return;
            if (code === 0) {
                try {
                    panel.flatpakEntries = JSON.parse(flatpakReader.text).map((app, index) => ({
                        id: "flatpak-app-" + index, label: Theme.plainText(app.name, 80),
                        description: Theme.plainText(app.summary, 140), ref: app.ref, aliases: [app.summary]
                    }));
                    return;
                } catch (error) {}
            }
            panel.localMessage = "startmenu.flathub_query_failed";
        }
    }

    ScriptProcess {
        id: defaultsRunner
        property string target: ""
        script: "modules/startmenu/default_apps.py"
        onExited: code => {
            if (panel.page !== target) {
                if (panel.page in panel.defaultPages)
                    Qt.callLater(() => { if (panel.page in panel.defaultPages) panel.loadDefaults(panel.page, ""); });
                return;
            }
            if (code === 0) {
                try {
                    panel.defaultEntries = JSON.parse(defaultsRunner.text).map(app => ({
                        id: "default-app-" + app.id, desktopId: app.id, label: app.name, iconName: app.icon,
                        current: app.current, description: app.current ? I18n.t("startmenu.default_current") : ""
                    }));
                    return;
                } catch (error) {
                    console.warn(I18n.t("startmenu.defaults_failed"));
                }
            }
            panel.localMessage = code === 3 ? "startmenu.defaults_broken_link" : "startmenu.defaults_failed";
        }
    }

    Loader {
        id: shortcutPanel
        anchors.fill: parent
        active: panel.showingShortcuts
        onLoaded: item.forceActiveFocus()
        onActiveChanged: if (active) setSource(Qt.resolvedUrl("../about/Panel.qml"), {
            settings: panel.settings, screen: panel.screen, services: panel.services,
            embedded: true, view: "shortcuts"
        })
    }

    Connections {
        target: shortcutPanel.item
        function onBackRequested(): void { panel.back(); }
    }

    Item {
        anchors.fill: parent
        anchors.margins: Theme.menuPadding
        visible: !panel.showingShortcuts

        Rectangle {
            id: header
            width: parent.width
            height: Theme.menuHeaderHeight
            visible: !panel.confirming
            color: Theme.clear
            radius: Theme.controlRadius
            border.color: Theme.accent
            border.width: Theme.borderWidth

            Text {
                anchors.fill: search
                verticalAlignment: Text.AlignVCenter
                visible: !search.text && !search.preeditText
                text: search.Accessible.name
                textFormat: Text.PlainText
                elide: Text.ElideRight
                color: Theme.muted
                font: search.font
            }

            TextInput {
                id: search
                objectName: "menuSearch"
                anchors.fill: parent
                anchors.leftMargin: Theme.menuRowInset
                anchors.rightMargin: Theme.menuRowInset
                verticalAlignment: TextInput.AlignVCenter
                clip: true
                focus: true
                selectByMouse: true
                color: Theme.text
                selectionColor: Theme.accent
                selectedTextColor: Theme.accentText
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
                Accessible.name: panel.page === "timezone" ? I18n.t("startmenu.search_zones")
                    : panel.page === "wallpaper-file" ? I18n.t("wallpaper.path")
                    : panel.page === "wallpaper-color" ? I18n.t("wallpaper.color") : I18n.t("startmenu.search")
                onTextChanged: {
                    menuList.currentIndex = panel.visibleEntries.length > 0 ? 0 : -1;
                    menuList.positionViewAtBeginning();
                    panel.localMessage = "";
                }
                Keys.onPressed: event => { event.accepted = panel.handleKey(event); }
            }
        }

        ListView {
            id: menuList
            objectName: "menuList"
            anchors { top: header.bottom; left: parent.left; right: parent.right; bottom: flatpakInstall.top }
            anchors.topMargin: Theme.menuSectionSpacing
            anchors.bottomMargin: status.height > 0 && count > 0 ? panel.rowSpacing : 0
            visible: !panel.confirming
            clip: true
            spacing: panel.rowSpacing
            boundsBehavior: Flickable.StopAtBounds
            model: panel.visibleEntries

            ScrollBar.vertical: ThemedScrollBar { id: menuScrollBar }

            onModelChanged: {
                if (panel.filtering || currentIndex < 0 || currentIndex >= panel.visibleEntries.length)
                    currentIndex = panel.visibleEntries.length > 0 ? 0 : -1;
            }
            onCurrentIndexChanged: panel.localMessage = ""
            onHeightChanged: if (currentIndex >= 0) positionViewAtIndex(currentIndex, ListView.Contain)
            onMovementEnded: selectVisibleRow()

            function selectVisibleRow(): void {
                const selected = currentItem;
                if (!selected || (selected.y >= contentY && selected.y + selected.height <= contentY + height))
                    return;
                const middle = contentY + height / 2;
                const index = indexAt(width / 2, middle);
                const visibleIndex = index < 0 ? indexAt(width / 2, middle + spacing) : index;
                if (visibleIndex >= 0)
                    currentIndex = visibleIndex;
            }

            WheelHandler {
                onWheel: event => {
                    const delta = event.pixelDelta.y || event.angleDelta.y * Theme.menuRowHeight / 120;
                    const lastY = menuList.originY + Math.max(0, menuList.contentHeight - menuList.height);
                    menuList.cancelFlick();
                    menuList.contentY = Math.max(menuList.originY, Math.min(lastY, menuList.contentY - delta));
                    menuList.selectVisibleRow();
                }
            }

            delegate: Item {
                id: cell
                required property int index
                required property var modelData
                width: menuList.width - menuScrollBar.gutterWidth
                height: panel.unscaledRowHeight(modelData) * panel.rowScale
                clip: true

                Item {
                    width: parent.width
                    height: cell.modelData.divider ? panel.dividerHeight : 0
                    visible: height > 0
                    Rectangle {
                        anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter }
                        height: Theme.borderWidth
                        color: Theme.muted
                    }
                }

                ListRow {
                    id: row
                    readonly property var entry: cell.modelData
                    readonly property bool selected: cell.ListView.isCurrentItem
                    readonly property string reason: panel.unavailableReason(entry)
                    readonly property bool interactive: panel.interactive(entry)
                    objectName: entry.id
                    anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
                    height: cell.height - (entry.divider ? panel.dividerHeight : 0)
                    menuStyle: true
                    label: entry.label
                    contextLabel: entry.mode || (entry.current ? "" : entry.description && !entry.displayOnly
                        ? entry.description : "") || entry.parentLabel || ""
                    unavailable: !entry.displayOnly && !!reason && reason !== "startmenu.ai_installed"
                    switchVisible: typeof entry.module?.enabled === "boolean"
                        || (entry.id === "mode" && entry.page === "appearance")
                    switchChecked: entry.module ? configuration.checked(entry.module) : Theme.light
                    icon: entry.glyph ?? Icons.glyph(entry.icon ?? "")
                    iconSource: apps.iconSource(entry.iconName ?? "")
                    plainDetail: !!entry.displayOnly
                    detail: {
                        if (entry.detail) return entry.detail;
                        if (entry.current) return "✓";
                        if (reason === "startmenu.ai_installed") return I18n.t(reason);
                        if (unavailable)
                            return "";
                        if (switchVisible && !entry.module)
                            return Theme.light ? I18n.t("startmenu.light") : I18n.t("startmenu.dark");
                        if ((entry.page === "wallpaper-target" && entry.id === panel.wallpaperTarget)
                                || (entry.page === "wallpaper-mode" && (entry.id === panel.wallpaperMode
                                    || (entry.id === "wallpaper-color" && panel.wallpaperMode === "solid"))))
                            return entry.submenu ? "✓  >" : "✓";
                        if (entry.submenu && entry.id in panel.choices)
                            return panel.optionLabel(panel.currentChoice(entry.id)) + "  >";
                        if (entry.submenu) return ">";
                        return entry.page in panel.choices && entry.id === panel.currentChoice(entry.page) ? "✓" : "";
                    }
                    Accessible.role: panel.page === "install-flatpak" ? Accessible.ListItem : switchVisible ? Accessible.CheckBox
                        : interactive ? Accessible.Button : Accessible.StaticText
                    Accessible.name: label
                    Accessible.description: panel.reasonText(entry) || entry.description || contextLabel
                    Accessible.onPressAction: activate()

                    function activate(): void {
                        if (!entry.displayOnly) {
                            menuList.currentIndex = cell.index;
                            panel.localMessage = "";
                            if (interactive && panel.page !== "install-flatpak")
                                panel.activate(entry);
                        }
                    }

                    Rectangle {
                        anchors.fill: parent
                        z: -1
                        radius: Theme.controlRadius
                        color: row.selected ? Theme.surfaceGlass : Theme.clear
                    }
                    HoverHandler {
                        enabled: !row.entry.displayOnly
                        cursorShape: row.interactive ? Qt.PointingHandCursor : Qt.ArrowCursor
                    }
                    TapHandler {
                        enabled: !row.entry.displayOnly
                        acceptedButtons: Qt.LeftButton
                        onTapped: row.activate()
                    }
                }
            }
        }

        IconButton {
            id: flatpakInstall
            objectName: "flatpakInstall"
            anchors { right: parent.right; bottom: status.top }
            visible: panel.page === "install-flatpak" && menuList.currentIndex >= 0 && !panel.confirming
            height: visible ? Theme.menuRowHeight : 0
            label: I18n.t("startmenu.install")
            onClicked: panel.activate(panel.visibleEntries[menuList.currentIndex])
        }

        Item {
            id: status
            anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
            height: !panel.confirming && statusText.text ? Math.min(Math.max(0,
                parent.height - header.height - Theme.menuSectionSpacing - panel.rowSpacing
                    - Theme.menuRowHeight * panel.rowScale),
                Math.max(Theme.menuRowHeight, statusText.implicitHeight)) : 0
            visible: height > 0
            clip: true

            Text {
                id: statusText
                anchors { left: parent.left; right: parent.right }
                y: Math.max(0, (parent.height - height) / 2)
                text: panel.statusMessage
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: panel.localMessage ? Theme.warning : Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
            }
        }

        Item {
            id: confirmationBody
            anchors { bottom: parent.bottom; left: parent.left; right: parent.right }
            height: confirmationText.height + confirmation.height + Theme.menuRowSpacing
            visible: panel.confirming

            Text {
                id: confirmationText
                anchors { top: parent.top; left: parent.left; right: parent.right }
                height: Theme.menuRowHeight
                verticalAlignment: Text.AlignVCenter
                text: I18n.t("startmenu.confirm_action", {action: panel.armedLabel})
                textFormat: Text.PlainText
                elide: Text.ElideRight
                color: Theme.warning
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
            }

            ConfirmationButtons {
                id: confirmation
                anchors { right: parent.right; bottom: parent.bottom }
                buttonHeight: Theme.menuRowHeight
                active: panel.confirming
                canConfirm: panel.confirming && panel.power.can(panel.armedAction) && !panel.power.busy
                onCanceled: panel.power.cancel()
                onConfirmed: panel.power.execute(panel.armedAction)
            }
        }
    }

    HoverHandler {
        acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
        property var lastPosition: null
        onPointChanged: {
            if (!hovered)
                return;
            const previous = lastPosition;
            lastPosition = point.scenePosition;
            // Delegate movement and hover on open can deliver stationary events.
            if (!previous || (previous.x === lastPosition.x && previous.y === lastPosition.y)
                    || !menuList.visible)
                return;
            const position = menuList.mapFromItem(null, lastPosition);
            if (!menuList.contains(position))
                return;
            const contentPosition = menuList.contentItem.mapFromItem(null, lastPosition);
            const index = menuList.indexAt(contentPosition.x, contentPosition.y);
            const cell = menuList.itemAtIndex(index);
            if (cell && contentPosition.y >= cell.y + (cell.modelData.divider ? panel.dividerHeight : 0)
                    && !cell.modelData.displayOnly)
                menuList.currentIndex = index;
        }
    }

    TapHandler {
        // Qt Wayland maps BTN_SIDE to BackButton and BTN_BACK to ExtraButton4.
        acceptedButtons: Qt.BackButton | Qt.ExtraButton4
        onTapped: panel.back()
    }
}
