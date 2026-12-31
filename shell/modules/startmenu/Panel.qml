pragma ComponentBehavior: Bound
import QtCore
import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Dialogs
import qs.core
import qs.ui
import "../../core/Resolved.js" as Resolved
import "../../ui/WebIcon.js" as WebIcon
import "Search.js" as Search
import "Requirements.js" as Requirements
import "../settings" as SettingsModule

FocusScope {
    id: panel

    required property var settings
    required property var screen
    required property var services

    // The close button is in the header row, so the panel host adds no strip for one.
    readonly property bool ownsCloseButton: true
    readonly property alias closeButton: closeButton
    readonly property bool elevenLayout: Theme.eleven
    // Eleven and Crystal replace the root list with their own home view.
    readonly property bool homeLayout: Theme.eleven || Theme.crystal
    // Search palette (Crystal): this panel centred, with the search field and its results only.
    // Not called `palette`: that name belongs to the Qt Quick Controls palette and warns "Member palette ... overrides".
    property bool searchPalette: false
    readonly property var calculation: searchPalette && !wallpaperInput ? Search.calculate(search.text) : null
    readonly property var calculationRows: calculation === null ? [] : [{
        id: "calc-result", page: "calc", label: calculation, parentLabel: typed, icon: "apply",
        detail: I18n.t("startmenu.palette_copy"), calcResult: calculation
    }]
    readonly property bool homeShown: homeLayout && !searchPalette && page === "root" && !filtering && !confirming
    readonly property bool elevenHome: elevenLayout && homeShown
    readonly property string homeStyle: Theme.crystal ? "crystal" : Theme.eleven ? "eleven" : ""
    readonly property var apps: services?.taskbar?.applications ?? localApps
    readonly property var applications: apps
    readonly property alias searchField: search
    // Installed applications, shared by the Applications page, "All applications" and the home views.
    readonly property var applicationRows: apps.entries.map(entry => ({
        page: "apps", id: entry.id, label: entry.name, path: entry.path, aliases: [entry.generic, ...entry.keywords],
        icon: "application", iconName: entry.icon, iconNames: [entry.iconFile], appIcon: true, themeFirst: true
    }))
    readonly property var elevenPinned: apps.pinnedIds.map(id => applicationRows.find(entry => entry.id === id)).filter(Boolean)
    readonly property var elevenRecommended: apps.recentIds.map(id => applicationRows.find(entry => entry.id === id))
        .filter(entry => entry && !apps.pinnedIds.includes(entry.id)).concat(applicationRows.filter(entry =>
            !apps.recentIds.includes(entry.id) && !apps.pinnedIds.includes(entry.id))).slice(0, 6)
    // The palette only exists in Crystal, so another theme falls back to the normal menu; the search field keeps focus.
    onHomeStyleChanged: { if (homeStyle !== "crystal") searchPalette = false; searchFocusLater.start(); }
    // A Timer child instead of a deferred call: it is dropped with the menu.
    Timer {
        id: searchFocusLater
        interval: 0
        onTriggered: search.forceActiveFocus()
    }

    readonly property var power: services?.power
    readonly property var appearance: services?.appearance
    readonly property bool editingBarLayout: page === "groups" && !confirming
    // A switch that rewrites the configuration must not close the menu it lives in. A switch leaves the bar
    // settings alone: height, style, overflow or grouping changes rebuild the bar and still close the menu.
    readonly property bool keepOpenOnSettingsChange: true
    readonly property bool keepOpenOnBarChange: false
    readonly property var wallpapers: power?.wallpapers
    property string wallpaperTarget: "desktop"
    property string wallpaperMode: "fill"
    property bool wallpaperDialogOpen: false
    readonly property var wallpaperPages: ({
        wallpapers: "appearance", "wallpaper-image": "wallpapers", "wallpaper-target": "wallpapers",
        "wallpaper-mode": "wallpapers", "wallpaper-file": "wallpaper-image", "wallpaper-color": "wallpaper-mode"
    })
    readonly property bool wallpaperInput: page === "wallpaper-file" || page === "wallpaper-color"
    readonly property var wallpaperImageEntries: {
        const active = wallpaperState(wallpaperTarget);
        const listed = (wallpapers?.images ?? []).map((image, index) =>
            wallpaperRow("wallpaper-image-" + index, Theme.plainText(image.name, Theme.menuTextLimit), image));
        if (active && !listed.some(entry => entry.current)) {
            if (active.path) {
                const extra = wallpaperRow("wallpaper-current", wallpaperBaseName(active.path), active);
                if (extra.current)
                    listed.push(extra);
            } else if (active.color) {
                const swatch = {
                    id: "wallpaper-current-color",
                    label: active.color,
                    path: "",
                    color: active.color,
                    icon: "background-color"
                };
                swatch.current = isCurrentWallpaper(swatch);
                if (swatch.current)
                    listed.push(swatch);
            }
        }
        listed.push(item("wallpaper-file", "wallpaper.other_file", "theme-source", "Other file", true));
        return listed;
    }
    readonly property var categories: [
        item("apps", "startmenu.apps", "apps", "Apps Applications", true, 0),
        item("install", "startmenu.install", "download", "Install Packages", true, 1),
        item("remove", "startmenu.remove", "trash", "Remove Uninstall Packages", true, 2),
        item("update", "startmenu.update", "update", "Update Maintenance", true, 3),
        item("appearance", "startmenu.appearance", "appearance", "Appearance", true, 4),
        item("modules", "settings.modules", "setup", "Modules", true, 5),
        item("system", "startmenu.system", "system", "System", true, 6),
        item("first-steps", "startmenu.first_steps", "about", "First steps", true, 7),
        item("energy", "module.power.name", "energy", "Power Energy", true, 8)
    ].sort((a, b) => a.order - b.order)
    // A short guide for someone new here: every step opens something that already exists.
    readonly property var firstStepRows: firstStepList()
    // A function too: the probe's answer can be handled before the property is rebuilt.
    function firstStepList(): var {
        const step = (id, key, icon, english, description) => Object.assign(
            item(id, key, icon, english), {description, detail: ">"});
        const rows = [
            step("step-files", "startmenu.first_steps_files", "folder", "See your files",
                I18n.t("startmenu.first_steps_files_detail")),
            step("step-theme", "startmenu.first_steps_theme", "palette", "Change the look",
                I18n.t("startmenu.first_steps_theme_detail")),
            step("step-wifi", "startmenu.first_steps_wifi", "wifi-high", "Connect to Wi-Fi",
                I18n.t("startmenu.first_steps_wifi_detail")),
            step("step-apps", "startmenu.first_steps_apps", "download", "Install applications",
                I18n.t("startmenu.first_steps_apps_detail")),
            step("step-keys", "startmenu.first_steps_keys", "keyboard", "Keyboard shortcuts",
                I18n.t("startmenu.first_steps_keys_detail")),
            step("step-quick", "startmenu.first_steps_quick", "setup", "Quick settings",
                I18n.t("startmenu.first_steps_quick_detail"))
        ];
        // The Windows machine is only mentioned where there already is one.
        // The guide reads no application list and only means our machine: the maintenance probe says whether
        // its shortcut exists, and until it answers there is nothing to open.
        const launcher = maintenance.loading ? null : maintenanceData.windows_vm_launcher;
        // Until the probe answers, the state file is the only sign of any machine: installed, half-installed or
        // removed with its data kept.
        if (launcher || removals.windows_vm || maintenance.loading && windowsState.present)
            rows.push(Object.assign(step("step-windows", "startmenu.first_steps_windows", "windows-vm",
                "Open the Windows machine", I18n.t("startmenu.first_steps_windows_detail")),
                launcher ? {catalogAction: "open", launcher} : {}));
        if (configuration.data?.firstStepsDismissed === false)
            rows.push(Object.assign(step("step-dismiss", "startmenu.first_steps_dismiss", "apply",
                "Do not show at login", I18n.t("startmenu.first_steps_dismiss_detail")), {detail: ""}));
        return rows;
    }
    // Where a step led, so that Back returns to the guide.
    property var stepOrigin: null
    // The system is asked once a section needs it: the guide that opens at login does not.
    property bool probePending: true
    property bool powerProbed: false
    // The guide step waiting for that answer.
    property string pendingStep: ""
    readonly property var powerActions: [
        item("lock", "power.lock", "locked", "Lock"),
        item("suspend", "power.suspend", "suspend", "Suspend Sleep"),
        item("hibernate", "power.hibernate", "hibernate", "Hibernate"),
        item("logout", "power.logout", "logout", "Log out"),
        item("reboot", "power.reboot", "reboot", "Reboot Restart"),
        item("poweroff", "power.poweroff", "power", "Power off Shutdown")
    ]
    readonly property var maintenanceData: maintenance.data
    readonly property var removals: maintenanceData.removals ?? ({})
    property var cleanupData: ({rows: [], folders: [], large: 0})
    property string cleanupMessage: ""
    readonly property var markedCaches: cleanupData.folders.filter(folder => folder.marked)
    readonly property real markedCacheSize: markedCaches.reduce((size, folder) => size + folder.size, 0)
    readonly property var smallCaches: cleanupData.folders.filter(folder => folder.size < cleanupData.large)
    readonly property var defaultRoles: ["browser", "files", "terminal", "editor", "images", "video"]
    readonly property var defaultRoleIcons: ({
        browser: {glyph: "web", theme: ["web-browser", "internet-web-browser"]},
        files: {glyph: "folder", theme: ["system-file-manager", "folder"]},
        terminal: {glyph: "terminal", theme: ["utilities-terminal"]},
        editor: {glyph: "text-editor", theme: ["accessories-text-editor", "text-editor"]},
        images: {glyph: "wallpaper", theme: ["image-x-generic"]},
        video: {glyph: "video", theme: ["video-x-generic", "multimedia-video-player"]}
    })
    readonly property var cleanupIcons: ({
        tmp: "trash", cache: "folder", packages: "package",
        orphans: "remove", coredumps: "warning", journal: "text-editor"
    })
    readonly property var removalParents: ({
        "remove-packages": "remove", "remove-web-apps": "remove", "remove-flatpak": "remove", "remove-aur": "remove",
        "remove-messaging": "remove", "remove-gaming": "remove", "remove-compatibility": "remove",
        "remove-tools": "remove", "remove-ai": "remove", "remove-development": "remove", "remove-modules": "remove",
        "remove-creation": "remove", "remove-browsers": "remove", "remove-cybersecurity": "remove"
    })
    // [tool, glyph] and [tool, glyph, desktop ids]. A packaged icon (shell/icons/web) goes first; without one, an
    // installed app with desktop ids shows the icon of its own launcher, and any other row keeps the glyph.
    readonly property var developmentTools: [
        ["git", "tool-git"], ["toolchain", "tool-toolchain"], ["python", "tool-python"], ["nodejs", "tool-nodejs"],
        ["neovim", "tool-neovim"], ["ripgrep", "tool-ripgrep"], ["jq", "tool-jq"], ["gh", "tool-gh"]
    ]
    readonly property var creationTools: [
        ["obs-studio", "tool-obs-studio", ["com.obsproject.Studio.desktop"]],
        ["kdenlive", "tool-kdenlive", ["org.kde.kdenlive.desktop"]],
        ["audacity", "tool-audacity", ["audacity.desktop", "org.audacityteam.Audacity.desktop"]],
        ["gimp", "tool-gimp", ["gimp.desktop", "org.gimp.GIMP.desktop"]],
        ["inkscape", "tool-inkscape", ["org.inkscape.Inkscape.desktop"]],
        ["krita", "tool-krita", ["org.kde.krita.desktop"]],
        ["blender", "tool-blender", ["blender.desktop"]],
        ["handbrake", "tool-handbrake", ["fr.handbrake.ghb.desktop", "ghb.desktop"]],
        ["ffmpeg", "tool-ffmpeg", []]
    ]
    readonly property var browserTools: [
        ["firefox", "tool-firefox", ["org.mozilla.firefox.desktop", "firefox.desktop"]],
        ["chromium", "tool-chromium", ["chromium-browser.desktop", "chromium.desktop", "org.chromium.Chromium.desktop"]],
        ["brave", "tool-brave", ["com.brave.Browser.desktop", "brave-browser.desktop"]],
        ["librewolf", "tool-librewolf", ["io.gitlab.librewolf-community.desktop", "librewolf.desktop"]],
        ["zen", "tool-zen", ["app.zen_browser.zen.desktop", "zen-browser.desktop", "zen.desktop"]],
        ["chrome", "tool-chrome", ["com.google.Chrome.desktop", "google-chrome.desktop"]],
        ["vivaldi", "tool-vivaldi", ["com.vivaldi.Vivaldi.desktop", "vivaldi-stable.desktop"]],
        ["edge", "tool-edge", ["com.microsoft.Edge.desktop", "microsoft-edge.desktop"]]
    ]
    readonly property var cybersecurityTools: [
        ["nmap", "tool-nmap", []],
        ["wireshark", "tool-wireshark", ["org.wireshark.Wireshark.desktop"]],
        ["hydra", "tool-hydra", []],
        ["medusa", "tool-medusa", []],
        ["john", "tool-john", []],
        ["arp-scan", "tool-arp-scan", []]
    ]
    property var defaultEntries: []
    readonly property bool showingShortcuts: page === "shortcuts" && !filtering && !search.preeditText
    // Settings is the panel of the retired settings module, built only once this page is opened.
    readonly property bool showingSettings: page === "settings" && !filtering && !search.preeditText
    readonly property var defaultPages: defaultRoles.reduce((all, role) => {
        const target = "defaults-" + role;
        const recommended = maintenanceData.recommended_apps?.[role];
        all[target] = page !== target ? [] : defaultEntries.concat(recommended && !defaultsRunner.running
            && (recommended.incomplete
                || !defaultEntries.some(entry => recommended.ids.includes(entry.desktopId))) ? [{
                id: "install-default", role,
                label: I18n.t(recommended.incomplete ? "startmenu.default_complete" : "startmenu.default_install",
                    {name: recommended.name}),
                icon: "download"
            }] : []);
        return all;
    }, {})
    readonly property var messagingApps: [
        messagingApp("telegram", "org.telegram.desktop", ["telegram-desktop.desktop", "telegramdesktop.desktop"], ["telegram"]),
        messagingApp("signal", "org.signal.Signal", ["signal-desktop.desktop", "signal.desktop"], ["signal-desktop"]),
        messagingApp("element", "im.riot.Riot", ["element-desktop.desktop"], ["element-desktop"]),
        catalogEntry("messaging", appItem("whatsapp", "startmenu.messaging_whatsapp", [maintenanceData.whatsapp_id],
            ["whatsapp", webIcon("whatsapp")], "WhatsApp", "whatsapp"))
    ]
    readonly property bool nativeInstaller: Boolean(maintenanceData.native_installer)
    readonly property var installGames: [
        appItem("steam", "startmenu.game_steam", ["com.valvesoftware.Steam.desktop", "steam.desktop"],
            ["com.valvesoftware.Steam", "steam", maintenanceData.steam_icon ?? "", webIcon("steam")], "Steam", "steam"),
        appItem("heroic", "startmenu.game_heroic",
            [...(maintenanceData.heroic ? [maintenanceData.heroic.id + ".desktop"] : []), "heroic.desktop"],
            [maintenanceData.heroic?.id ?? "", maintenanceData.heroic?.icon ?? "", webIcon("heroic")],
            "Epic Games Heroic Flatpak"),
        ...(nativeInstaller ? [appItem("lutris", "startmenu.game_lutris", ["net.lutris.Lutris.desktop", "lutris.desktop"],
            ["net.lutris.Lutris", "lutris", webIcon("lutris")], "Lutris", "lutris")] : []),
        appItem("battlenet", "startmenu.game_battlenet", ["net.lutris.battlenet.desktop"],
            ["battlenet", webIcon("battlenet")], "Battle.net Blizzard Lutris"),
        appItem("roblox", "startmenu.game_roblox", maintenanceData.roblox ? [maintenanceData.roblox.id + ".desktop"] : [],
            [maintenanceData.roblox?.id ?? "", maintenanceData.roblox?.icon ?? "", webIcon("roblox")], "Roblox Sober Flatpak"),
        cloudGame("xbox-cloud-gaming", "startmenu.game_xbox_cloud_gaming"),
        cloudGame("geforce-now", "startmenu.game_geforce_now"),
        iconEntry(item("proton-ge", "startmenu.game_proton_ge", "proton-ge", "Proton-GE Flathub Steam"), "proton-ge"),
        appItem("corsair-hub", "startmenu.game_corsair_hub", [maintenanceData.corsair_hub_id],
            [webIcon("corsair-hub")], "Corsair WebHID", "gamepad")
    ].map(entry => Object.assign(
        ["steam", "lutris", "heroic", "roblox", "corsair-hub", "xbox-cloud-gaming", "geforce-now"].includes(entry.id)
            ? catalogEntry("gaming", entry) : entry,
        {description: I18n.t("startmenu.game_" + entry.id.replace(/-/g, "_") + "_description")}))
    readonly property var themeOptions: {
        const list = configuration.data && Array.isArray(configuration.data.themes) ? configuration.data.themes : [];
        return list.length > 0 ? list : [Theme.selectedThemeName || "retro-terminal"];
    }
    readonly property var appearanceParents: ({
        "appearance-bar": "appearance", "appearance-panels": "appearance", "appearance-theme": "appearance",
        "appearance-fonts": "appearance", "appearance-layout": "appearance",
        "taskbar-grouping": "appearance-bar", style: "appearance-bar", bgmode: "appearance-bar",
        "panel-bgmode": "appearance-panels", "panel-mode": "appearance-panels",
        themes: "appearance-theme", accents: "appearance-theme", "folder-colors": "appearance-theme",
        "shell-font": "appearance-fonts", "bar-position": "appearance-bar", "menu-position": "appearance-bar", "dock-position": "appearance-bar"
    })
    // The arrangement that belongs to the theme in use: "eleven", "crystal" or none.
    readonly property string themeLayout: Resolved.isEleven(configuration.data?.themeName) ? "eleven"
        : Resolved.isCrystal(configuration.data?.themeName) ? "crystal" : ""
    // Applying belongs to the theme; removing is offered whenever there is a copy to go back to.
    readonly property var layoutRows: {
        const data = configuration.data;
        const rows = [];
        if (themeLayout === "eleven")
            rows.push(item("eleven-layout", "startmenu.eleven_layout", "bar-style", "Eleven layout"));
        else if (themeLayout === "crystal")
            rows.push(item("crystal-layout", "startmenu.crystal_layout", "bar-style", "Crystal layout dock"));
        if (data?.crystalLayoutUndo)
            rows.push(item("crystal-layout-undo", "startmenu.crystal_layout_undo", "discard", "Remove Crystal layout"));
        if (data?.elevenLayoutUndo)
            rows.push(item("eleven-layout-undo", "startmenu.eleven_layout_undo", "discard", "Remove Eleven layout"));
        return rows;
    }
    // Removing the last copy under a theme without a layout would leave an empty page behind.
    onLayoutRowsChanged: if (page === "appearance-layout" && configuration.data && !layoutRows.length)
        setPage("appearance")
    readonly property var fontFamilies: Icons.families.filter(family => family !== "auto" && Resolved.fontName(family))
    readonly property var backgroundModes: ["auto", "transparent", "glass", "solid"]
    readonly property var choices: ({
        themes: {key: "theme", icon: "appearance", options: themeOptions},
        accents: {key: "accent", icon: "palette", options: Theme.accentOptions},
        "folder-colors": {key: "folderColor", icon: "palette", options: Theme.accentOptions},
        style: {key: "style", icon: "bar-style", options: ["auto", "plano", "gotas"]},
        bgmode: {key: "background.mode", icon: "background-mode", options: backgroundModes},
        "panel-bgmode": {key: "panels.background.mode", icon: "background-mode", options: backgroundModes},
        "panel-mode": {key: "panelMode", icon: "nightlight", options: ["auto", "dark", "light"]},
        "shell-font": {key: "font", icon: "font", options: fontOptions(Theme.configuredFont, fontFamilies)},
        "taskbar-grouping": {key: "taskbarGrouping", icon: "application", options: ["combined", "independent"]},
        "bar-position": {key: "position", icon: "bar-style", options: Resolved.barPositions()},
        "menu-position": {key: "panels.startMenuPosition", icon: "apps", options: ["button", "center"]},
        "dock-position": {key: "dock.position", icon: "bar-style", options: Resolved.barPositions()}
    })
    readonly property var optionPages: Object.keys(choices).reduce((all, id) => {
        all[id] = choices[id].options.map(value => ({
            id: value, label: optionLabel(value), icon: choices[id].icon, aliases: [I18n.fallback[optionKey(value)] ?? ""],
            description: id === "panel-bgmode" ? I18n.t("startmenu.panel_background_" + value)
                : id === "folder-colors" && value === "auto" ? I18n.t("startmenu.folder_color_auto") : ""
        }));
        return all;
    }, {})
    readonly property string typed: search.text.trim()
    readonly property var customEntries: (page === "accents" || page === "folder-colors") && /^#[0-9a-fA-F]{6}$/.test(typed)
        ? [{id: "custom", page, label: I18n.t("startmenu.use_value", {value: typed}),
            icon: choices[page].icon, aliases: []}]
        : []
    readonly property var pages: Object.assign({
        root: categories,
        "first-steps": firstStepRows,
        install: [
            ...(nativeInstaller ? [iconEntry(item("install-packages", "startmenu.packages", "package",
                "Official Packages"), "menu-packages")] : []),
            iconEntry(item("install-web-apps", "startmenu.web_apps", "web", "Web apps"), "menu-web-apps"),
            appItem("install-flatpak", "startmenu.flatpak", [],
                ["flatpak", webIcon("install-flatpak")], "Flatpak", "flatpak"),
            ...(maintenanceData.flatpak && !maintenanceData.flathub
                ? [appItem("add-flathub", "startmenu.add_flathub", [],
                    ["flatpak", webIcon("add-flathub")], "Add Flathub", "flatpak")] : []),
            ...(maintenanceData.aur_supported ? [appItem("install-aur", "startmenu.aur", [],
                [webIcon("install-aur")], "AUR", "aur")] : []),
            iconEntry(item("install-messaging", "startmenu.messaging", "chat", "Messaging", true), "menu-messaging"),
            iconEntry(item("install-gaming", "startmenu.gaming", "gamepad", "Gaming Games", true), "menu-gaming"),
            iconEntry(item("compatibility", "startmenu.compatibility", "run-exe", "Compatibility", true),
                "menu-compatibility"),
            iconEntry(item("ai", "startmenu.ai", "robot", "AI", true), "menu-ai"),
            iconEntry(item("tools", "startmenu.tools", "tools", "Tools Herramientas", true), "menu-tools"),
            iconEntry(item("development", "startmenu.development", "setup", "Development", true),
                "menu-development"),
            iconEntry(item("creation", "startmenu.creation", "video", "Creation Streaming", true), "menu-creation"),
            iconEntry(item("browsers", "startmenu.browsers", "web", "Web browsers Navegadores", true),
                "menu-browsers"),
            iconEntry(item("cybersecurity", "startmenu.cybersecurity", "shield", "Cybersecurity Ciberseguridad", true),
                "menu-cybersecurity")
        ],
        development: [
            appItem("install-mise", "startmenu.mise", [], [webIcon("install-mise")], "mise", "package"),
            ...developmentTools.map(tool => developmentEntry(tool, false))
        ],
        creation: creationTools.map(tool => toolAppEntry("creation", tool, false)),
        browsers: browserTools.filter(tool => tool[0] !== "edge" || maintenanceData.edge_supported)
            .map(tool => toolAppEntry("browsers", tool, false)),
        cybersecurity: cybersecurityTools.map(tool => Object.assign(toolAppEntry("cybersecurity", tool, false),
            {description: I18n.t("startmenu.cybersecurity_note")})),
        tools: [
            Object.assign(localsendEntry("localsend"), {description: I18n.t("startmenu.localsend_menu_note")}),
            bitwardenEntry("bitwarden"),
            rustdeskEntry("rustdesk"),
            ...(nativeInstaller || maintenanceData.windows_vm || removals.windows_vm ? [windowsVmRow()] : []),
            ...(removals.windows_vm ? [
                item("windows-vm-settings", "startmenu.windows_vm_settings", "windows-vm", "Windows virtual machine VM Podman"),
                item("stop-windows-vm", "startmenu.stop_windows_vm", "windows-vm", "Windows virtual machine VM Podman"),
                item("repair-windows-vm", "startmenu.repair_windows_vm", "windows-vm", "Windows virtual machine VM Podman")
            ].map(entry => Object.assign(entry, {iconName: "swayshell-windows-vm"})) : [])
        ],
        "install-gaming": installGames,
        ai: Object.keys(maintenanceData.ai ?? {}).filter(id => maintenanceData.ai[id] !== "startmenu.ai_installer_required"
            && maintenanceData.ai[id] !== "startmenu.ai_arch_unsupported").map(aiEntry),
        compatibility: [
            ...(nativeInstaller || maintenanceData.umu ? [Object.assign(
                appItem("run-exe", "startmenu.game_run_exe", [],
                    [webIcon("run-exe")], "exe msi GE-Proton", "run-exe"),
                {description: I18n.t("startmenu.game_run_exe_description")})] : []),
            Object.assign(iconEntry(item("proton-ge", "startmenu.game_proton_ge", "proton-ge",
                "Proton-GE Flathub Steam"), "proton-ge"),
                {description: I18n.t("startmenu.game_proton_ge_description")})
        ],
        remove: [
            iconEntry(item("remove-packages", "startmenu.packages", "package", "paquetes packages", true),
                "menu-packages"),
            iconEntry(item("remove-web-apps", "startmenu.web_apps", "web", "Web apps", true), "menu-web-apps"),
            Object.assign(appItem("remove-flatpak", "startmenu.flatpak", [],
                ["flatpak", webIcon("install-flatpak")], "Flatpak", "flatpak"), {submenu: true}),
            ...(maintenanceData.aur_supported ? [Object.assign(appItem("remove-aur", "startmenu.aur", [],
                [webIcon("install-aur")], "AUR", "aur"), {submenu: true})] : []),
            iconEntry(item("remove-messaging", "startmenu.messaging", "chat", "Messaging", true), "menu-messaging"),
            iconEntry(item("remove-gaming", "startmenu.gaming", "gamepad", "Gaming Games", true), "menu-gaming"),
            iconEntry(item("remove-compatibility", "startmenu.compatibility", "run-exe", "Compatibility", true),
                "menu-compatibility"),
            iconEntry(item("remove-ai", "startmenu.ai", "robot", "AI", true), "menu-ai"),
            ...(removals.localsend || removals.bitwarden || removals.rustdesk || removals.windows_vm
                ? [iconEntry(item("remove-tools", "startmenu.tools", "tools", "Tools Herramientas", true),
                    "menu-tools")] : []),
            ...(removals.mise || removals.development?.length
                ? [iconEntry(item("remove-development", "startmenu.development", "setup", "Development", true),
                    "menu-development")] : []),
            ...(removals.creation?.length
                ? [iconEntry(item("remove-creation", "startmenu.creation", "video", "Creation Streaming", true),
                    "menu-creation")] : []),
            ...(removals.browsers?.length
                ? [iconEntry(item("remove-browsers", "startmenu.browsers", "web", "Web browsers Navegadores", true),
                    "menu-browsers")] : []),
            ...(removals.cybersecurity?.length
                ? [iconEntry(item("remove-cybersecurity", "startmenu.cybersecurity", "shield",
                    "Cybersecurity Ciberseguridad", true), "menu-cybersecurity")] : []),
            iconEntry(item("remove-modules", "settings.modules", "module-toggle", "Modules", true), "menu-modules")
        ],
        "install-messaging": messagingApps,
        "remove-packages": removalEntries([
            ...(removals.user_packages ? [
                iconEntry(item("remove-user-packages", "startmenu.user_packages", "user-packages",
                    "User installed packages"), "menu-user-packages")
            ] : []),
            ...(removals.packages ? [
                iconEntry(item("remove-all-packages", "startmenu.all_packages", "all-packages",
                    "All installed packages"), "menu-all-packages")
            ] : [])
        ]),
        "remove-web-apps": removalPicker("remove-web-apps", removals.web_apps, "web", webIcon("menu-web-apps")),
        "remove-flatpak": removalPicker("remove-flatpak", removals.flatpak, "flatpak", webIcon("install-flatpak")),
        "remove-aur": removalPicker("remove-aur", removals.aur, "aur", webIcon("install-aur")),
        "remove-messaging": removalEntries(messagingApps.filter(entry => removals.messaging?.includes(entry.id))),
        "remove-gaming": removalEntries(installGames.filter(entry => removals.gaming?.includes(entry.id))
            .map(entry => Object.assign({}, entry, {description: ""}))),
        "remove-compatibility": removalEntries([
            ...(removals.proton_ge ? [
                iconEntry(item("remove-proton-ge", "startmenu.game_proton_ge", "proton-ge", "Proton-GE"), "proton-ge")
            ] : []),
            ...(removals.wine ? [
                appItem("remove-wine", "startmenu.remove_wine", ["wine.desktop"],
                    ["wine", webIcon("run-exe")], "package", "package")
            ] : []),
            ...(removals.run_exe ? [
                appItem("remove-run-exe", "startmenu.remove_run_exe", [],
                    [webIcon("run-exe")], "EXE thumbnails", "run-exe")
            ] : []),
            ...(removals.umu_launcher ? [
                iconEntry(item("remove-umu-launcher", "startmenu.game_umu_launcher", "umu-launcher",
                    "umu-launcher"), "umu-launcher")
            ] : [])
        ]),
        "remove-ai": removalEntries([...(removals.ai ?? []).map(aiEntry), ...aiManualRemovals()]),
        "remove-development": removalEntries([
            ...(removals.mise ? [
                appItem("remove-mise", "startmenu.mise", [], [webIcon("install-mise")], "mise", "package")
            ] : []),
            ...developmentTools.filter(tool => removals.development?.includes(tool[0]))
                .map(tool => developmentEntry(tool, true))
        ]),
        "remove-creation": removalEntries(creationTools.filter(tool => removals.creation?.includes(tool[0]))
            .map(tool => toolAppEntry("creation", tool, true))),
        "remove-browsers": removalEntries(browserTools.filter(tool => removals.browsers?.includes(tool[0]))
            .map(tool => toolAppEntry("browsers", tool, true))),
        "remove-cybersecurity": removalEntries(cybersecurityTools
            .filter(tool => removals.cybersecurity?.includes(tool[0]))
            .map(tool => toolAppEntry("cybersecurity", tool, true))),
        "remove-tools": removalEntries([
            ...(removals.localsend ? [
                Object.assign(localsendEntry("remove-localsend"), {removalAction: "remove-localsend"})
            ] : []),
            ...(removals.bitwarden ? [
                Object.assign(bitwardenEntry("remove-bitwarden"), {removalAction: "remove-bitwarden"})
            ] : []),
            ...(removals.rustdesk ? [
                Object.assign(rustdeskEntry("remove-rustdesk"), {removalAction: "remove-rustdesk"})
            ] : []),
            ...(removals.windows_vm ? [catalogEntry("tools",
                Object.assign(item("remove-windows-vm", "startmenu.remove_windows_vm", "windows-vm",
                    "Windows virtual machine VM Podman"), {iconName: "swayshell-windows-vm"}),
                "windows_vm")] : [])
        ]),
        "remove-modules": removalEntries((removals.modules ?? []).map(entry => ({
            // With the ID: two modules may have the same name.
            id: "remove-module-" + entry.id,
            label: Theme.plainText(entry.name, Theme.menuTextLimit) + " · " + entry.id,
            glyph: Icons.moduleGlyph(entry.id), removeModule: entry.id
        }))),
        apps: [
            item("all-apps", "startmenu.all_apps", "apps", "All applications", true),
            appItem("thispc", "startmenu.this_pc",
                maintenanceData.files_nautilus ? ["org.gnome.Nautilus.desktop"]
                    : ["thunar.desktop", "org.xfce.thunar.desktop"],
                maintenanceData.files_nautilus ? ["org.gnome.Nautilus", "system-file-manager"]
                    : ["org.xfce.thunar", "thunar", "system-file-manager"], "Files This PC Este equipo", "folder"),
            ...applicationRows
        ],
        modules: [item("groups", "startmenu.groups", "groups", "Module groups", true),
            item("module-manager", "startmenu.module_manager", "package",
                "Install modules drivers Instalar módulos controladores gestionar manage"),
            ...(configuration.data?.modules ?? []).map(entry => ({
                id: entry.id, label: Theme.plainText(entry.name ?? entry.id, Theme.menuTextLimit),
                module: entry, glyph: Icons.moduleGlyph(entry.id),
                reason: ["missing", "error"].includes(entry.status)
                    ? Theme.plainText(entry.reason, Theme.menuTextLimit) : ""
            }))],
        autologin: [],
        security: [
            item("firewall", "startmenu.firewall", "firewall",
                "SELinux Enforcing Permissive Política de seguridad policy mode modo booleanos booleans contextos contexts avisos alerts setroubleshoot Firewall Cortafuegos ufw firewalld puertos ports Security Seguridad"),
            item("disks", "startmenu.disks", "drive",
                "Disks Particiones Discos Montar particiones unidades Automatic disk mounting mount automount boot startup Montaje automático discos montar al arrancar Security Seguridad", true),
            item("autologin", "startmenu.autologin", "locked",
                "Automatic login autologin Inicio de sesión automático SDDM Security Seguridad", true)
        ],
        system: [
            item("task-manager", "startmenu.task_manager", "cpu", "Task Manager"),
            item("system-information", "startmenu.information", "about", "System Information Fastfetch"),
            item("settings", "module.settings.name", "setup",
                "Settings Ajustes Screen off Apagar pantalla Text size Tamaño del texto Sway reload Recargar Sway", true),
            item("cleanup", "startmenu.cleanup", "remove", "Cleanup", true),
            item("shortcuts", "startmenu.shortcuts", "keyboard", "Keyboard Shortcuts", true),
            item("defaults", "startmenu.defaults", "apps", "Default Applications", true),
            Object.assign(item("ssh-server", "startmenu.ssh_server", "locked",
                "SSH Server sshd openssh remote shell"), {
                description: I18n.t("startmenu.ssh_menu_note"),
                detail: maintenance.loading ? ""
                    : !maintenanceData.ssh?.installed ? I18n.t("startmenu.ssh_missing")
                    : maintenanceData.ssh.active === true ? I18n.t("startmenu.ssh_active")
                    : maintenanceData.ssh.active === false ? I18n.t("startmenu.ssh_inactive")
                    : I18n.t("startmenu.ssh_unknown")
            }),
            item("exe-saves", "startmenu.game_exe_saves", "package", "EXE saves Proton"),
            item("security", "security.title", "locked", "Security Seguridad", true)
        ],
        cleanup: cleanupData.rows.map(row => {
            const title = row.title ?? row.id;
            return Object.assign(item(row.id === "cache" ? "cleanup-cache" : "cleanup-" + row.id,
                "cleanup." + title, cleanupIcons[row.id] ?? "remove", "", row.id === "cache"), {
                cleanupAction: row.id,
                description: I18n.t("cleanup.about_" + title),
                detail: row.id === "cache" ? cleanupSize(markedCacheSize) + "  >"
                    : I18n.t("cleanup.clean_size", {size: cleanupSize(row.size)})
            });
        }),
        "cleanup-cache": [
            item("cleanup-choose", "cleanup.choose", "setup", "Choose", true),
            Object.assign(item("cleanup-clean-cache", "cleanup.clean", "remove", "Clean"),
                {cleanupAction: "cache", detail: cleanupSize(markedCacheSize)})
        ],
        "cleanup-choose": cleanupData.folders.filter(folder => folder.size >= cleanupData.large)
            .map(cleanupCacheEntry).concat(smallCaches.length ? [Object.assign(
                item("cleanup-others", "cleanup.others", "apps", "Others", true), {
                    description: I18n.t("cleanup.about_others"),
                    detail: cleanupSize(smallCaches.reduce((size, folder) => size + folder.size, 0)) + "  >"
                })] : []),
        "cleanup-others": smallCaches.map(cleanupCacheEntry),
        disks: diskRows,
        defaults: defaultRoles.map(role =>
            item("defaults-" + role, "startmenu.default_" + role, defaultRoleIcons[role].glyph, role, true)
        ).concat(
            nativeInstaller || maintenanceData.umu
                ? [item("register-run-exe", "startmenu.register_run_exe", "run-exe", "exe msi GE-Proton")] : [],
            maintenanceData.exe_handler
                ? [item("unregister-run-exe", "startmenu.unregister_run_exe", "discard", "exe msi GE-Proton")] : []
        ),
        energy: powerActions,
        appearance: [
            item("appearance-bar", "startmenu.appearance_bar", "bar-style", "Bar", true),
            item("appearance-panels", "startmenu.appearance_panels", "background-mode", "Panels", true),
            item("appearance-theme", "startmenu.theme", "appearance", "Theme", true),
            item("appearance-fonts", "startmenu.appearance_fonts", "font", "Fonts", true),
            item("wallpapers", "wallpaper.title", "wallpaper", "Wallpapers Backgrounds", true)
        ].concat(layoutRows.length ? [item("appearance-layout", "startmenu.appearance_layout", "bar-style",
            "Layout" + (themeLayout === "crystal" ? " Crystal dock" : themeLayout === "eleven" ? " Eleven" : ""),
            true)] : []),
        "appearance-layout": layoutRows,
        "appearance-bar": [
            Object.assign(item("tasks", "module.tasks.name", "application", "Taskbar windows pinned apps"), {
                module: configuration.data?.modules?.find(entry => entry.id === "tasks")
            }),
            item("taskbar-grouping", "taskbar.grouping", "application", "Taskbar grouping", true),
            item("style", "startmenu.bar_style", "bar-style", "Bar style flat pills", true),
            item("bgmode", "startmenu.background_mode", "background-mode", "Bar transparency glass solid", true),
            item("bar-position", "startmenu.bar_position", "bar-style", "Bar position", true),
            item("menu-position", "startmenu.menu_position", "apps", "Start menu position", true),
            dockSwitch("enabled", "Dock enable"),
            item("dock-position", "startmenu.dock_position", "bar-style", "Dock position", true),
            dockSwitch("autohide", "Dock auto-hide")
        ],
        "appearance-panels": [
            item("panel-bgmode", "startmenu.panel_background_mode", "background-mode", "Panel transparency glass solid", true),
            item("panel-mode", "startmenu.panel_mode", "nightlight", "Panel background Light Dark Claro Oscuro", true)
        ],
        "appearance-theme": [
            item("themes", "startmenu.theme_palette", "appearance", "Theme Palette Preset Tema Paleta", true),
            item("accents", "startmenu.accent", "palette", "Accent", true),
            item("folder-colors", "startmenu.folder_color", "palette", "Folder color Thunar Nautilus Carpetas", true)
        ],
        "appearance-fonts": [
            item("shell-font", "startmenu.shell_font", "font", "Interface font", true)
        ],
        wallpapers: [
            item("wallpaper-image", "wallpaper.image", "wallpaper", "Image", true),
            item("wallpaper-target", "wallpaper.target", "system", "Destination", true),
            item("wallpaper-mode", "wallpaper.mode", "background-mode", "Scaling mode", true),
            item("wallpaper-restore", "wallpaper.restore", "discard", "Restore default")
        ],
        "wallpaper-image": wallpaperImageEntries,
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
            item("shell-update-main", "startmenu.shell_update_main", "shell-update", "Development main"),
            item("shell-rollback", "startmenu.shell_update_rollback", "shell-update", "Rollback"),
            item("system-upgrade", "startmenu.update_system", "system-update", "System actualizar upgrade"),
            item("update-mise", "startmenu.update_mise", "tools", "Tools mise Flatpak Proton-GE"),
            item("timezone", "startmenu.timezone", "timezone", "Time zone timezone", true),
            item("drivers", "startmenu.drivers", "gpu", "Drivers GPU", true),
            item("firmware", "startmenu.firmware", "firmware", "fwupd fwupdmgr")
        ],
        timezone: (maintenanceData.zones ?? []).map(zone => ({
            id: zone, label: zone, icon: "timezone", aliases: [zone.replace(/[/_]/g, " ")]
        })),
        drivers: (maintenanceData.gpus ?? []).map((gpu, index) => ({
            id: "gpu-" + index, label: Theme.plainText(gpu, Theme.menuTextLimit), icon: "gpu", displayOnly: true
        })).concat([appItem("mesa", "startmenu.mesa", [], [webIcon("mesa")],
            "Install Update Mesa drivers AMD Intel", "mesa")])
    }, optionPages, defaultPages, diskPages)
    // One row per disk, keyed by UUID (plus the device name when it has none or a clone repeats it).
    readonly property var diskRows: (maintenanceData.disks ?? []).map((disk, index, disks) => {
        const shared = !disk.uuid || disks.filter(other => other.uuid === disk.uuid).length > 1;
        return {
            id: "disk-" + [disk.uuid, shared ? disk.name : ""].filter(part => part).join("-"),
            label: Theme.plainText(disk.label || disk.name, Theme.menuTextLimit),
            icon: disk.rm ? "usb-drive" : "drive",
            aliases: [disk.name, disk.uuid],
            description: I18n.t(disk.status, disk.status_args ?? {}),
            detail: [disk.size, disk.fstype, disk.mountpoint].filter(part => part).join(" · ") + "  >",
            submenu: true,
            disk
        };
    })
    readonly property var diskPages: diskRows.reduce((all, row) => {
        all[row.id] = [["open", "startmenu.disks_open"], ["unmount", "startmenu.disks_unmount"],
            ["boot", row.disk.enabled ? "startmenu.disks_disable" : "startmenu.disks_enable"],
            ["repair", "startmenu.disks_repair"]].concat(typeof row.disk.icons === "string"
                ? [["icons", "startmenu.disks_icons"]] : []).map(([action, key]) => ({
            id: action + "-" + row.id, diskAction: action, label: I18n.t(key), icon: row.icon,
            aliases: [row.label, row.disk.name, row.disk.uuid], disk: row.disk
        }));
        return all;
    }, {})
    readonly property var searchIndex: Search.indexMenu(pages)
    readonly property string pageTitle: searchIndex.find(item => item.entry.submenu && item.entry.id === page)
        ?.entry.label ?? ""
    readonly property bool filtering: Search.searchKey(search.text) !== ""
    readonly property var menuEntries: wallpaperInput
        ? [
            ...(page === "wallpaper-color" || search.text ? [Object.assign({page},
                item("wallpaper-apply", "settings.apply", "apply", "Apply"))] : []),
            ...(page === "wallpaper-file" ? [Object.assign({page},
                item("wallpaper-browse", "wallpaper.browse", "folder", "Browse files"))] : [])
        ]
        : page === "all-apps" ? allAppsRows
        : searchPalette && page === "root" ? elevenPinned.concat(elevenRecommended)
        : (page === "remove" ? removeSections : pages[page] ?? [])
            .map(entry => catalogPageRow(Object.assign({page}, entry)))
    // Remove only offers the sections that hold something, so they show up as things get installed.
    readonly property var removeSections: removalEntries((pages.remove ?? []).filter(section => hasRemovals(section.id)))

    function hasRemovals(section: string): bool {
        return (pages[section] ?? []).some(entry => entry.id !== "nothing-to-remove");
    }
    readonly property bool removing: page === "remove" || page in removalParents
    // Installed applications, plus installed catalog apps without a launcher; only built while its page is open.
    readonly property var allAppsRows: page !== "all-apps" ? [] : Search.allApps(applicationRows,
        searchIndex.filter(item => item.entry.app && !isRemovalRow(item.entry)).map(item => item.entry),
        catalogContext(false, {
            open: I18n.t("startmenu.app_installed"), installed: I18n.t("startmenu.app_installed")
        }), I18n.selectedLanguage)
    readonly property var matches: !filtering || wallpaperInput ? []
        : page === "all-apps" ? Search.filterRows(allAppsRows, search.text, I18n.selectedLanguage)
        : Search.contextual(Search.search(searchIndex, "root", search.text,
            // The guide's steps lead to rows that search already finds, and empty Remove sections are not listed.
            entry => entry.id !== "nothing-to-remove" && entry.page !== "first-steps"
                && !(entry.page === "remove" && !hasRemovals(entry.id)), I18n.selectedLanguage)
            .map(entry => entry.parentLabel ? entry : Object.assign(entry, {
                parentLabel: I18n.t("startmenu.search_root_path")
            })), catalogContext(removing, {
                install: I18n.t("startmenu.install"), open: I18n.t("taskbar.open"),
                remove: I18n.t("startmenu.remove"),
                loading: I18n.t(maintenance.loading ? "startmenu.maintenance_loading" : "startmenu.loading"),
                installed: I18n.t("startmenu.ai_installed"), unknown: I18n.t("startmenu.state_unknown")
            })).map(entry => catalogPageRow(entry))
    readonly property var visibleEntries: !filtering || wallpaperInput ? menuEntries
        : calculationRows.concat(customEntries, matches)
    readonly property string armedAction: power?.armedAction ?? ""
    property string armedLayout: "" // "eleven" or "crystal" while its confirmation is open
    readonly property bool confirming: armedAction !== "" || armedLayout !== ""
    readonly property string armedLabel: powerActions.find(action => action.id === armedAction)?.label ?? ""
    property string diskMessage: ""
    property string diskMessageOwner: ""
    readonly property string statusMessage: {
        if (diskMessage) return I18n.t(diskMessage);
        if (localMessage)
            return I18n.t(localMessage);
        if (page.startsWith("cleanup")) {
            if (cleanupRunner.running) return I18n.t("cleanup.scanning");
            if (cleanupMarks.running) return I18n.t("settings.working");
            if (cleanupMessage) return I18n.t(cleanupMessage);
            if (page === "cleanup" && cleanupData.rows.length === 0) return I18n.t("cleanup.empty");
        }
        const selected = visibleEntries[menuList.currentIndex];
        if (selected && !selected.displayOnly && unavailableReason(selected))
            return reasonText(selected);
        if ((page === "root" || page === "energy") && power?.message)
            return power.message;
        if (page in wallpaperPages) {
            if (wallpapers?.running) return I18n.t("settings.working");
            if (wallpapers?.messageKey) return I18n.t(wallpapers.messageKey);
            if (page === "wallpaper-image" && wallpapers?.loading) return I18n.t("wallpaper.loading");
            if (wallpaperInput) return "";
        }
        if (page === "modules" && configuration.moduleMessage)
            return I18n.t(configuration.moduleMessage);
        // The selector stays off when the settings cannot be read: the footer says why.
        if (page === "timezone" && configuration.failed)
            return I18n.t("settings.load_failed");
        if ((page === "first-steps" || page === "timezone")
                && services?.settingsWriter?.messageKey === "settings.apply_failed")
            return I18n.t("settings.apply_failed");
        if (page === "appearance" || page in appearanceParents)
            return I18n.t(appearance?.messageKey || (configuration.failed ? "settings.load_failed" : ""));
        if (page === "apps" || page === "all-apps") {
            if (apps.loading) return I18n.t("startmenu.loading");
            if (apps.failed) return I18n.t("startmenu.load_failed");
            // "All applications" can still list an AI CLI when there is no launcher at all.
            if (!filtering && apps.entries.length === 0 && (page === "apps" || visibleEntries.length === 0))
                return I18n.t("startmenu.empty");
        }
        if (page === "update" || page === "timezone" || page === "drivers" || page === "ai") {
            if (maintenance.loading) return I18n.t("startmenu.maintenance_loading");
            if (page === "timezone" && !maintenanceData.zones?.length)
                return I18n.t("startmenu.zones_unavailable");
            if (page === "drivers" && !maintenanceData.mesa)
                return maintenanceData.gpus?.length ? I18n.t("startmenu.drivers_unavailable")
                    : I18n.t("startmenu.gpus_unavailable");
        }
        // Search rows of unknown state are inert: the footer is what says the list could not be read.
        if (listFailed && visibleEntries.some(entry => applicationsReason(entry) === "startmenu.apps_unknown"))
            return I18n.t("startmenu.apps_unknown");
        if (page === "autologin" || showingSettings) return "";
        if (page === "disks") {
            if (maintenance.loading) return I18n.t("startmenu.maintenance_loading");
            if (visibleEntries.length === 0) return I18n.t("startmenu.disks_empty");
        }
        if (page in defaultPages && defaultsRunner.running)
            return I18n.t("settings.working");
        if (filtering && removing && maintenance.loading && visibleEntries.length === 0)
            return I18n.t("startmenu.maintenance_loading");
        return visibleEntries.length === 0 ? I18n.t("startmenu.no_results") : "";
    }
    property string page: "root"
    property string localMessage: ""
    property bool closing: false
    // Set by PanelHost while the closed panel animates out; Settings, embedded below, is told so that it stops
    // listening for the answer of a Sway reload.
    property bool leaving: false

    readonly property real chromeHeight: 2 * Theme.menuPadding + Theme.menuHeaderHeight + Theme.menuSectionSpacing
    readonly property real rootRowsHeight: categories.reduce((total, entry) =>
        total + unscaledRowHeight(entry), (categories.length - 1) * Theme.menuRowSpacing)
    readonly property real maxHeight: (screen?.height ?? Theme.menuFallbackHeight) * Theme.menuMaxHeightRatio
    // The palette never lists the whole root, so its rows keep their size.
    readonly property real rowScale: searchPalette ? 1
        : Math.min(1, Math.max(0, (implicitHeight - chromeHeight) / rootRowsHeight))
    readonly property real rowSpacing: Theme.menuRowSpacing * rowScale
    readonly property real dividerHeight: Theme.menuDividerHeight * rowScale

    // The fixed sizes of the Eleven and Crystal menus and of the palette grow with the interface text size,
    // up to the screen (the other menu is already sized from the body font).
    implicitWidth: Math.min(searchPalette ? Theme.scaled(640) : Theme.crystal ? Theme.scaled(720)
        : elevenLayout ? Theme.scaled(640) : Theme.menuWidth, screen?.width ?? Theme.menuWidth)
    implicitHeight: Math.min(maxHeight, searchPalette ? Theme.scaled(440) : Theme.crystal ? Theme.scaled(600)
        : elevenLayout ? Theme.scaled(720) : Math.max(Theme.menuMinHeight, Theme.menuHeight))

    Component.onCompleted: {
        configuration.reload();
        search.forceActiveFocus();
        catalogueTimer.restart();
    }
    // apps.py runs when the menu shows applications, at most once per opening. The First steps guide shows
    // none, so opening it reads nothing; leaving it or searching from it does. Asked later, so that a caller
    // that opens the menu and turns to the guide at once has already done so. Through a Timer of the panel
    // and not Qt.callLater: a panel unloaded in the same turn takes the request with it.
    property bool catalogueRequested: false
    Timer {
        id: catalogueTimer
        interval: 0
        onTriggered: panel.requestCatalogue()
    }
    // An opening is an instance of this panel, which PanelHost loads anew each time. Visibility plays no part:
    // the panel hidden behind a file picker and shown again is still the same opening.
    // wanted: a step of the guide that cannot be decided without the list.
    function requestCatalogue(wanted = false) {
        if (page === "first-steps" && !filtering && !wanted)
            return;
        // Our own list may still be unread: the taskbar went away while the menu was open.
        if (catalogueRequested && !(apps === localApps && localApps.loading))
            return;
        // A scan already under way is enough: asking again would queue a second one.
        if (!apps.busy())
            apps.refresh();
        // Set afterwards: no moment in which the old list passes for the one of this opening.
        catalogueRequested = true;
    }
    onAppsChanged: catalogueTimer.restart()
    // The system probe is deferred the same way: whoever opened the menu can name its page first. The timer
    // goes away with the panel: a call queued with Qt.callLater would outlive a
    // menu closed at once and run without its functions.
    Timer {
        interval: 1
        running: true
        onTriggered: panel.probeForPage()
    }
    onPageChanged: {
        catalogueTimer.restart();
        probeForPage();
    }
    // Searching leaves behind the step that was waiting for the probe.
    onFilteringChanged: {
        pendingStep = "";
        catalogueTimer.restart();
        probeForPage();
    }
    onConfirmingChanged: if (!confirming) search.forceActiveFocus()
    onShowingShortcutsChanged: if (showingShortcuts) shortcutPanel.item?.forceActiveFocus()
    onShowingSettingsChanged: if (showingSettings) settingsPanel.item?.forceActiveFocus()
    Component.onDestruction: if (confirming && power?.armedAction) power.cancel()

    function probeForPage(): void {
        if (page !== "first-steps" || filtering)
            probeSystem();
    }

    function probeSystem(): void {
        if (!probePending)
            return;
        probePending = false;
        if (!powerProbed)
            checkPower();
        maintenance.refresh();
    }

    // The power dropdown of the Eleven and Crystal layouts asks on its own button press, so the
    // first-open check that follows does not repeat the query.
    function checkPower(): void {
        powerProbed = true;
        power?.refreshHibernate();
    }

    function webIcon(id: string): var {
        return WebIcon.select(maintenanceData.web_icons?.[id]);
    }

    // A packaged icon for a row that keeps its glyph (entry.icon) until there is a file to show.
    function iconEntry(entry: var, name: string): var {
        return Object.assign(entry, {webIcon: webIcon(name)});
    }

    function item(id, key, icon, english, submenu = false, order = 0) {
        return {id, label: I18n.t(key), icon, aliases: [english, I18n.fallback[key] ?? ""], submenu, order};
    }

    function appItem(id, key, ids, iconNames, english = id, fallbackGlyph = "application") {
        // A packaged or cached web icon goes first and no installed desktop entry is consulted: theme names such as
        // "steam" or "signal-desktop" would otherwise resolve to system icons and skip the per-theme recolouring.
        const web = iconNames.find(candidate => candidate?.source);
        const names = iconNames.map(candidate => typeof candidate === "string" ? candidate : candidate?.source ?? "");
        return Object.assign(item(id, key, fallbackGlyph, english), {
            appIcon: true, desktopIds: web ? [] : ids, launchIds: ids.filter(Boolean),
            iconNames: web ? [web.source, ...names.filter(name => name !== web.source)] : names,
            webIcon: web
        });
    }

    function toolFields(name: string, removing: bool): var {
        return {
            tool: name, toolAction: removing ? "remove-tool" : "install-tool",
            detail: !removing && maintenanceData.tools_installed?.includes(name) ? I18n.t("startmenu.ai_installed") : ""
        };
    }

    function developmentEntry(tool: var, removing: bool): var {
        const [name, glyph] = tool;
        return iconEntry(Object.assign(item((removing ? "remove-tool-" : "tool-") + name,
            "startmenu.tool_" + name.replace("-", "_"), glyph, name), toolFields(name, removing)), name);
    }

    function toolAppEntry(group: string, tool: var, removing: bool): var {
        const [name, glyph, ids] = tool;
        const entry = Object.assign(appItem((removing ? "remove-tool-" : "tool-") + name,
            "startmenu.tool_" + name.replace("-", "_"), ids, [webIcon(name)], name, glyph), toolFields(name, removing));
        // Without a launcher (FFmpeg) there is nothing to open: it stays a plain action row.
        return ids.length ? catalogEntry(group, entry, name) : entry;
    }

    function bitwardenEntry(id: string): var {
        return catalogEntry("tools", appItem(id, "startmenu.bitwarden",
            [...(maintenanceData.bitwarden ? [maintenanceData.bitwarden.id + ".desktop"] : []), "bitwarden.desktop"],
            [maintenanceData.bitwarden?.id ?? "", maintenanceData.bitwarden?.icon ?? "", webIcon("bitwarden")],
            "Bitwarden Passwords Password Manager Contraseñas"), "bitwarden");
    }

    function rustdeskEntry(id: string): var {
        return catalogEntry("tools", appItem(id, "startmenu.rustdesk",
            [...(maintenanceData.rustdesk ? [maintenanceData.rustdesk.id + ".desktop"] : []), "rustdesk.desktop"],
            [maintenanceData.rustdesk?.id ?? "", maintenanceData.rustdesk?.icon ?? "", webIcon("rustdesk")],
            "RustDesk Remote Desktop Escritorio remoto Control remoto"), "rustdesk");
    }

    function localsendEntry(id: string): var {
        return catalogEntry("tools", appItem(id, "startmenu.localsend",
            [...(maintenanceData.localsend ? [maintenanceData.localsend.id + ".desktop"] : []),
                "localsend.desktop", "localsend_app.desktop"],
            [maintenanceData.localsend?.id ?? "", maintenanceData.localsend?.icon ?? "", webIcon("localsend")],
            "LocalSend Share Transfer LAN Flatpak"), "localsend");
    }

    function windowsVmEntry(id: string): var {
        // Our own themed icon, with the Windows glyph behind it.
        const entry = appItem(id, "startmenu.windows_vm_row", ["swayshell-windows-vm.desktop"],
            [], "Windows virtual machine VM RDP Podman", "windows-vm");
        // The row label is just "Windows": search must also find it by the full name.
        const aliases = entry.aliases.concat(I18n.t("startmenu.windows_vm"), I18n.fallback["startmenu.windows_vm"] ?? "");
        return catalogEntry("tools", Object.assign(entry, {appIcon: false, aliases,
            iconName: "swayshell-windows-vm"}), "windows_vm");
    }

    // Installs (or resumes an install) until our launcher exists; then it opens the machine.
    function windowsVmRow(): var {
        const entry = windowsVmEntry("windows-vm");
        return Object.assign(entry, catalogLauncher(entry)
            ? {catalogAction: "open", detail: I18n.t("taskbar.open")}
            : {description: I18n.t("startmenu.windows_vm_description")});
    }

    function removalEntries(entries: var): var {
        return entries.length ? entries : [{
            id: "nothing-to-remove",
            label: I18n.t(maintenance.loading ? "startmenu.maintenance_loading" : "startmenu.nothing_to_remove"),
            icon: "about",
            displayOnly: true
        }];
    }

    function removalPicker(action, installed, icon, officialIcon = "") {
        return removalEntries(installed ? [Object.assign(appItem("select-" + action, "startmenu.remove_select", [],
            [officialIcon], "Choose what to remove", icon), {removalAction: action})] : []);
    }

    // What has to be picked from a list is picked in the package window, not in a terminal.
    function runRemoval(action: string): void {
        const packages = services?.packages;
        if (packages && ["remove-user-packages", "remove-all-packages", "remove-aur",
                "remove-flatpak", "remove-web-apps"].includes(action)) {
            packages.openRemoval(action, screen, maintenanceData);
            close();
        } else {
            maintenance.run(action, "");
        }
    }

    function removeModule(id: string): void {
        if (removalRunner.running)
            return;
        removalRunner.command = removalRunner.order(id);
        removalRunner.running = true;
    }

    // The menu stays open until systemd-run answers, to say here that the removal never began.
    ModuleRemoval {
        id: removalRunner
        onFinished: success => {
            if (success)
                panel.close();
            else
                panel.localMessage = "startmenu.module_remove_failed";
        }
    }

    function aiEntry(id: string): var {
        // The packaged icon goes first and no installed desktop entry is consulted: generic theme names such as
        // "pi" or "hermes" would otherwise resolve to unrelated system icons and skip the per-theme recolouring.
        const entry = appItem(id, "startmenu.ai_" + id, [],
            [webIcon(id), id, "com.openai." + id, "com.anthropic." + id]);
        // ChatGPT is a graphical app: it starts from its launcher, the other tools in a terminal.
        return Object.assign(entry, {
            app: "ai:" + id,
            launchIds: id === "chatgpt" ? ["chatgpt.desktop"] : entry.launchIds,
            detail: maintenanceData.ai?.[id] === "installed" ? I18n.t("startmenu.ai_installed") : ""
        });
    }

    // Installed CLIs without a supported uninstaller get an informative row instead of a removal.
    function aiManualRemovals(): var {
        return Object.keys(maintenanceData.ai ?? {})
            .filter(id => maintenanceData.ai[id] === "installed" && !(removals.ai ?? []).includes(id))
            .map(id => Object.assign(aiEntry(id), {
                id: "manual-" + id, displayOnly: true, detail: I18n.t("startmenu.ai_remove_manual")
            }));
    }

    function catalogEntry(group, entry, key = entry.id) {
        return Object.assign({}, entry, {app: group + ":" + key});
    }

    function messagingApp(id, appId, extraDesktopIds = [], extraIconNames = []) {
        return catalogEntry("messaging", appItem(id, "startmenu.messaging_" + id, [appId + ".desktop", ...extraDesktopIds],
            [appId, ...extraIconNames, maintenanceData.messaging_icons?.[id] ?? "", webIcon(id)], id, id));
    }

    function cloudGame(id: string, key: string): var {
        return appItem(id, key, [maintenanceData.gaming_web_ids?.[id]], [webIcon(id)]);
    }

    function wallpaperHasContent(state: var): bool {
        return Boolean(state && (state.path || Resolved.rgbColor(state.color ?? "")));
    }

    function wallpaperRow(id, label, image) {
        const entry = {id, label, path: image.path ?? "", color: image.color ?? "", icon: "wallpaper"};
        if (Resolved.localQml(image.url))
            Object.assign(entry, {appIcon: true, iconNames: [image.url], thumbnail: true});
        entry.current = isCurrentWallpaper(entry);
        return entry;
    }

    function openWallpaperPicker(): void {
        if (wallpaperDialogOpen)
            return;
        const home = StandardPaths.HomeLocation;
        let folder = StandardPaths.writableLocation(home);
        for (const name of ["Imagenes", "Imágenes", "Pictures"]) {
            const candidate = StandardPaths.locate(home, name, StandardPaths.LocateDirectory);
            if (String(candidate)) {
                folder = candidate;
                break;
            }
        }
        wallpaperFileDialog.currentFolder = folder;
        wallpaperDialogOpen = true;
        wallpaperFileDialog.open();
    }

    function finishWallpaperPicker(file = "") {
        if (!wallpaperDialogOpen)
            return;
        wallpaperFileDialog.close();
        wallpaperDialogOpen = false;
        panel.Window.window?.requestActivate();
        search.forceActiveFocus();
        if (page !== "wallpaper-file" || !file)
            return;
        const url = String(file);
        let path;
        try {
            if (Resolved.localQml(url))
                path = decodeURIComponent(url.slice("file://".length));
        } catch (error) {
            // A path with invalid URL encoding cannot be used as a local file.
        }
        if (path)
            activate({id: "wallpaper-apply", page: "wallpaper-file", path});
        else
            localMessage = "wallpaper.invalid_path";
    }

    function wallpaperState(target: string): var {
        const current = wallpapers?.current;
        if (!current)
            return null;
        if (target === "lock")
            return current.lock ?? null;
        if (target === "both")
            return wallpaperHasContent(current.desktop) ? current.desktop : (current.lock ?? null);
        return current.desktop ?? null;
    }

    function sameWallpaperColor(a: string, b: string): bool {
        return !!a && !!b && a.toLowerCase() === b.toLowerCase();
    }

    function wallpaperEntryMatchesState(entry: var, state: var): bool {
        if (!entry || !state)
            return false;
        if (entry.path)
            return !!state.path && entry.path === state.path;
        if (entry.color)
            return !state.path && sameWallpaperColor(entry.color, state.color);
        return false;
    }

    function isCurrentWallpaper(entry: var): bool {
        const current = wallpapers?.current;
        if (!current)
            return false;
        if (wallpaperTarget === "lock")
            return wallpaperEntryMatchesState(entry, current.lock);
        if (wallpaperTarget === "both") {
            const desktop = current.desktop;
            const lock = current.lock;
            if (!desktop && !lock)
                return false;
            if (lock && (lock.path || lock.color) && desktop && (desktop.path || desktop.color))
                return wallpaperEntryMatchesState(entry, desktop) && wallpaperEntryMatchesState(entry, lock);
            return wallpaperEntryMatchesState(entry, desktop || lock);
        }
        return wallpaperEntryMatchesState(entry, current.desktop);
    }

    function wallpaperBaseName(path: string): string {
        if (!path)
            return "";
        const parts = path.split("/");
        return Theme.plainText(parts[parts.length - 1] || path, Theme.menuTextLimit);
    }

    function wallpaperModeText(mode: string): string {
        const key = ({
            fill: "wallpaper.fill", fit: "wallpaper.fit", center: "wallpaper.center",
            tile: "wallpaper.tile", solid: "wallpaper.solid"
        })[mode] ?? "";
        return key ? I18n.t(key) : mode;
    }

    function wallpaperTargetText(target: string): string {
        const key = ({
            desktop: "wallpaper.desktop", lock: "wallpaper.lock_screen", both: "wallpaper.both"
        })[target] ?? "";
        return key ? I18n.t(key) : target;
    }

    function optionKey(value: string): string {
        if (value === "dark" || value === "light")
            return "startmenu." + value;
        return ["startmenu.opt_" + value, "startmenu.accent_" + value].find(key => I18n.fallback[key]) ?? "";
    }

    function optionLabel(value: string): string {
        const key = optionKey(value);
        return key ? I18n.t(key) : value;
    }

    function currentChoice(level: string): string {
        if (level === "accents")
            return Theme.accentChoice;
        if (level === "folder-colors") {
            // A named color is stored as the hex of the mode it was picked in: match either tone.
            const color = Theme.folderColorChoice;
            return Object.keys(Theme.namedAccents).find(name => Theme.namedAccents[name]
                .some(tone => tone.toLowerCase() === color.toLowerCase())) ?? color;
        }
        if (level === "themes")
            return configuration.data?.themeName || Theme.selectedThemeName;
        const bar = configuration.data?.bar;
        return ({style: configuration.data?.barStyleChoice ?? bar?.style ?? "auto", bgmode: bar?.background?.mode ?? "auto",
            "panel-mode": Theme.panelMode, "panel-bgmode": Theme.panelBackgroundMode,
            "shell-font": Theme.configuredFont || "auto",
            "taskbar-grouping": bar?.taskbarGrouping ?? "combined",
            "bar-position": bar?.position ?? "top",
            "menu-position": configuration.data?.panels?.startMenuPosition ?? "button",
            "dock-position": configuration.data?.dock?.position ?? "bottom"})[level] ?? "";
    }

    function dockSwitch(key: string, aliases: string): var {
        return Object.assign(item("dock-" + key, "startmenu.dock_" + key, "bar-style", aliases),
            {dockKey: "dock." + key, switchOn: configuration.data?.dock?.[key] === true});
    }

    function fontOptions(configured: string, families: var): var {
        return ["auto", ...(configured && !families.includes(configured) ? [configured] : []), ...families];
    }

    function saveChoice(level: string, entry: var): void {
        const custom = entry.id === "custom";
        const emptyValue = entry.id === "auto" && level === "shell-font";
        // The folder color is fixed: a named choice saves its current hex, not the name.
        const tones = level === "folder-colors" ? Theme.namedAccents[entry.id] : undefined;
        appearance.save(choices[level].key,
            custom ? typed : emptyValue ? "" : tones ? tones[Theme.light ? 1 : 0] : entry.id);
        if (custom)
            search.clear();
    }

    function unscaledRowHeight(entry: var): real {
        return (entry.parentLabel || entry.mode || entry.description && !entry.displayOnly
            ? Theme.menuDetailHeight : Theme.menuRowHeight)
            + (entry.divider ? Theme.menuDividerHeight : 0);
    }

    // Power keeps priority when both confirmations are armed.
    function cancelConfirmation(): void {
        if (armedAction !== "")
            power.cancel();
        else
            armedLayout = "";
    }

    function confirmPending(): void {
        if (armedAction !== "") {
            power.execute(armedAction);
        } else if (armedLayout !== "") {
            const layout = armedLayout;
            armedLayout = "";
            if (layout === "crystal")
                appearance.saveCrystalLayout("apply");
            else
                appearance.saveElevenLayout("apply");
        }
    }

    function openPalette(): void {
        if (confirming)
            cancelConfirmation();
        searchPalette = true;
        setPage("root");
    }

    function close(): void {
        armedLayout = "";
        closing = true;
        panel.Window.window?.close();
    }

    // Closed at once: the launcher must outlive the menu, so it is the shell's when there is one.
    function launchApp(entry: var): void {
        if ((services?.launcher ?? apps).launch(entry, "startmenu"))
            close();
        else
            localMessage = "startmenu.launch_busy";
    }

    function cleanupSize(value: real): string {
        const units = ["B", "KiB", "MiB", "GiB", "TiB"];
        let unit = 0;
        while (value >= 1024 && unit < units.length - 1) {
            value /= 1024;
            unit++;
        }
        return value.toFixed(unit ? 1 : 0) + " " + units[unit];
    }

    function cleanupCacheEntry(folder: var): var {
        return {
            id: "cleanup-folder-" + folder.name,
            label: Theme.plainText(folder.name, Theme.menuTextLimit),
            description: I18n.t("cleanup.cost_" + folder.cost),
            detail: cleanupSize(folder.size),
            cacheFolder: folder
        };
    }

    function setPage(target, selection = 0) {
        search.clear();
        armedLayout = "";
        pendingStep = "";
        page = target;
        localMessage = "";
        // A save that failed elsewhere says nothing about the clock.
        if (target === "timezone" && services?.settingsWriter?.messageKey === "settings.apply_failed")
            services.settingsWriter.messageKey = "";
        // A disk error belongs to the disk that failed: another disk's page starts clean.
        if (target.startsWith("disk-") && pages[target]?.[0]?.disk.name !== diskMessageOwner)
            diskMessage = "";
        if (target === "ai" || target === "disks")
            maintenance.refresh();
        if (target === "cleanup" && !cleanupRunner.running) {
            cleanupMessage = "";
            cleanupRunner.running = true;
        }
        if (target in defaultPages) {
            defaultEntries = [];
            loadDefaults(target, "");
        }
        if (target === "root" || target === "first-steps")
            stepOrigin = null;
        if (target === "first-steps" || target === "appearance" || target in appearanceParents)
            configuration.reload();
        if (target in wallpaperPages && wallpapers) {
            wallpapers.messageKey = "";
            if (target === "wallpapers" || target === "wallpaper-image")
                wallpapers.refresh();
        }
        const selectedIndex = Math.min(selection, visibleEntries.length - 1);
        menuList.currentIndex = selectedIndex;
        menuList.positionViewAtIndex(Math.max(0, menuList.currentIndex), ListView.Contain);
        if (!showingShortcuts && !showingSettings && !editingBarLayout)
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
        if (page === stepOrigin?.page) {
            const step = stepOrigin.id;
            setPage("first-steps", Math.max(0, firstStepRows.findIndex(entry => entry.id === step)));
            return;
        }
        const parent = page === "groups" ? "modules" : page in defaultPages ? "defaults"
            : page.startsWith("disk-") ? "disks" : page === "all-apps" ? "apps"
            : appearanceParents[page] ?? wallpaperPages[page] ?? removalParents[page]
            ?? ({timezone: "update", drivers: "update",
                "install-messaging": "install", "install-gaming": "install",
                compatibility: "install", ai: "install",
                development: "install", tools: "install", creation: "install", browsers: "install",
                cybersecurity: "install",
                shortcuts: "system", settings: "system", defaults: "system", cleanup: "system", "cleanup-cache": "cleanup",
                security: "system", firewall: "security", disks: "security",
                autologin: "security",
                "cleanup-choose": "cleanup-cache", "cleanup-others": "cleanup-choose"})[page] ?? "root";
        // A disk unplugged while its actions were open has no row left: select the first one.
        const rows = parent === "remove" ? removeSections : pages[parent];
        setPage(parent, Math.max(0, rows.findIndex(entry => entry.id === page)));
    }

    // Installed apps are opened, never reinstalled; nothing is offered until the system probe has finished, nor
    // what only the application list can tell while that list has not been read or could not be.
    function catalogState(entry: var): string {
        // Where the probe saw nothing in place of the Windows shortcut, that row does not wait for the list.
        const probed = entry.app === "tools:windows_vm" && Boolean(maintenanceData.windows_vm_launcher_gone);
        return Search.catalogState(entry, {
            loading: maintenance.loading
                || !!entry.launchIds?.length && !apps.loaded && apps.loading && !probed && !windowsVmBlocked(entry),
            listing: unlisted && !probed && !windowsVmBlocked(entry),
            appsFailed: listFailed && !probed && !windowsVmBlocked(entry), ai: maintenanceData.ai, removals, launcher: catalogLauncher
        });
    }

    // The application list could not be read the last time and has not been read well since.
    readonly property bool listFailed: Boolean(apps.failed)

    // The list of this opening is not read yet: the one in hand, if any, may predate an install. Installed apps
    // keep their row through a rescan; the others wait, as they already do for the system probe.
    readonly property bool unlisted: !catalogueRequested || Boolean(apps.loading)

    // A missing /dev/kvm explains the Windows machine by itself: it is said before an unknown application list,
    // and nothing installs the machine anyway.
    function windowsVmBlocked(entry: var): bool {
        return ["windows-vm", "repair-windows-vm", "windows-vm-settings"].includes(entry.id)
            && !maintenance.loading && !!maintenanceData.windows_vm_reason;
    }

    // The probe has answered without finding the shortcut of the Windows machine or knowing that it is gone (somebody
    // else's file has its name), and the list of this opening has not been asked for: only that list can say what
    // the file is. The step asks for it when it is chosen, in whichever order the guide's probe came.
    function stepNeedsList(entry: var): bool {
        return entry.id === "step-windows" && !entry.launcher && !probePending && !maintenance.loading
            && !catalogueRequested && !maintenanceData.windows_vm_launcher && !maintenanceData.windows_vm_launcher_gone
            && !maintenanceData.windows_vm_reason;
    }

    // Why the application list or the probe leave a row that installs or opens an app without a known state.
    // Removing does not depend on it, and Battle.net is found by its launcher although it is not a catalog app.
    // The first-steps step of the Windows machine is the machine row of Tools, so it has the same states.
    function applicationsReason(entry: var): string {
        if (entry.id === "step-windows" && !entry.catalogAction) {
            // Before the probe the guide has not asked anything: it would only say "loading" about a probe that
            // choosing the step starts. Once asked, the machine row's states apply, except while the list that
            // the probe left open is not requested: choosing the step requests it.
            if (probePending || stepNeedsList(entry))
                return "";
            return applicationsReason(Object.assign({}, windowsVmEntry("windows-vm"), {page: entry.page ?? page}));
        }
        if (isRemovalRow({page: entry.page ?? page}) || !(entry.app || entry.id === "battlenet"))
            return "";
        const state = catalogState(entry);
        if (state === "unknown")
            return "startmenu.apps_unknown";
        return state !== "loading" ? "" : loadingReason();
    }

    // What a catalog row waits for: the system probe first, then the application list. Rows and page say the same.
    function loadingReason(): string {
        return maintenance.loading ? "startmenu.maintenance_loading" : "startmenu.loading";
    }

    function catalogLauncher(entry: var): var {
        const windows = entry.app === "tools:windows_vm";
        if (windows) {
            // Until the probe answers, neither the list nor its previous answer says the shortcut is still there.
            if (maintenance.loading)
                return null;
            if (maintenanceData.windows_vm_launcher)
                return maintenanceData.windows_vm_launcher;
        }
        // A list read before the machine was removed still has our shortcut, at the place the probe found
        // empty. Any other file under that name is somebody else's and counts as for every application.
        const gone = windows ? maintenanceData.windows_vm_launcher_gone : "";
        const ids = entry.launchIds ?? [];
        return apps.entries.find(candidate => !(gone && candidate.path === gone)
            && (ids.includes(candidate.id) || ids.includes(candidate.id + ".desktop"))) ?? null;
    }

    // The application row of a catalog app (matched by its launcher) is the same app: the catalog row replaces it.
    function catalogRowFor(row: var): var {
        if (row.page !== "apps")
            return null;
        const bare = String(row.id).replace(/\.desktop$/, "");
        return searchIndex.find(item => item.entry.app && item.entry.page !== "apps" && !isRemovalRow(item.entry)
            && (item.entry.launchIds ?? []).some(id => id.replace(/\.desktop$/, "") === bare))?.entry ?? null;
    }

    function isRemovalRow(row) {
        return row.page === "remove" || row.page in removalParents;
    }

    function catalogContext(removing, labels) {
        return {removing, labels, isRemoval: isRemovalRow, state: catalogState, catalogRow: catalogRowFor,
            loadingLabel: () => I18n.t(loadingReason())};
    }

    // The uninstall row of the same catalog app. Apps without a supported uninstaller have none.
    function removalRow(entry) {
        if (!entry.app)
            return null;
        return searchIndex.find(item => item.entry.app === entry.app && !item.entry.displayOnly
            && isRemovalRow(item.entry))?.entry ?? null;
    }

    function openCatalogApp(entry: var): void {
        const [group, id] = String(entry.app).split(":");
        // A graphical app with an installed launcher (ChatGPT) starts like any other application, not in a terminal.
        const launcher = catalogLauncher(entry);
        if (launcher) {
            launchApp(launcher);
            return;
        }
        if (group === "ai") {
            if (!maintenanceData.foot) {
                localMessage = "startmenu.foot_missing";
                return;
            }
            maintenance.run("open-ai", id);
        }
    }

    // A catalog row of a page: it says Installed when it is, or that its state is unknown (Games, Messaging, AI…).
    function catalogPageRow(entry: var): var {
        if (installedGame(entry))
            return Object.assign({}, entry, {installedGame: true, detail: I18n.t("startmenu.app_installed")});
        // A page row says its state is unknown; search rows already carry it from contextual().
        return entry.catalogAction === undefined && applicationsReason(entry) === "startmenu.apps_unknown"
            ? Object.assign({}, entry, {unknownState: true, detail: I18n.t("startmenu.state_unknown")}) : entry;
    }

    // Install only installs what is missing: an installed game, or Proton-GE (also listed in Compatibility), stays
    // listed, dimmed and inert, both in its page and in search. Search rows of catalog apps carry their own catalog
    // action (Open) and keep it; Battle.net and Proton-GE are not catalog apps.
    function installedGame(entry: var): bool {
        const level = entry.page ?? page;
        if (entry.catalogAction !== undefined)
            return false;
        if (entry.id === "proton-ge" && (level === "install-gaming" || level === "compatibility"))
            return Boolean(removals.proton_ge);
        if (level !== "install-gaming")
            return false;
        if (entry.id === "battlenet")
            return !!catalogLauncher(entry);
        return !!entry.app && ["installed", "present"].includes(catalogState(entry));
    }

    function interactive(entry: var): bool {
        const reason = unavailableReason(entry);
        return !entry.displayOnly && !installedGame(entry) && (!reason
            || !((entry.page ?? page) in removalParents) && !!installableComponent(reason));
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
        return entry.reason || (name ? I18n.t(!((entry.page ?? page) in removalParents) && installableComponent(reason)
            ? "startmenu.missing_install"
            : "startmenu.missing", {name}) : reason ? I18n.t(reason, entry.disk && reason === entry.disk.status ? entry.disk.status_args ?? {} : {}) : "");
    }

    function unavailableReason(entry: var): string {
        const level = entry.page ?? page;
        // Nothing to report: an installed game is inert, not unavailable.
        if (entry.installedGame)
            return "";
        if (entry.catalogAction === "open") {
            if (!String(entry.app).startsWith("ai:") || catalogLauncher(entry))
                return "";
            return maintenance.launching ? "settings.working" : maintenanceData.foot ? "" : "startmenu.foot_missing";
        }
        // A missing /dev/kvm explains itself before an unknown state and before the generic terminal checks.
        if (windowsVmBlocked(entry))
            return maintenanceData.windows_vm_reason;
        // A running action is said before what the list or the probe leave unknown: nothing starts meanwhile.
        const applications = applicationsReason(entry);
        if (applications)
            return maintenance.launching ? "settings.working" : applications;
        if (level === "first-steps") {
            if (entry.id === "step-dismiss")
                return services?.settingsWriter && !services.settingsWriter.running ? "" : "settings.working";
            if (entry.id !== "step-files" && entry.id !== "step-windows")
                return "";
            if (maintenance.launching) return "settings.working";
            // Before the probe nothing is known against the step: choosing it asks first.
            // The application list cannot tell, as it omits hidden launchers.
            if (probePending)
                return "";
            if (maintenance.loading) return "startmenu.maintenance_loading";
            if (entry.id === "step-files")
                return maintenanceData.thunar || maintenanceData.nautilus ? "" : "startmenu.thunar_missing";
            // Without /dev/kvm nothing is installed. Without a launcher the step installs: only a list that was
            // read can say there is none.
            if (maintenanceData.windows_vm_reason)
                return maintenanceData.windows_vm_reason;
            return Requirements.actionReason("windows-vm",
                {loading: false, launching: false, foot: maintenanceData.foot,
                    terminal: maintenanceData.terminal}) || "";
        }
        if (level in removalParents) {
            if (entry.displayOnly)
                return "";
            if (maintenance.loading) return "startmenu.maintenance_loading";
            // A module is removed without a terminal.
            if (entry.removeModule) return "";
            if (maintenance.launching) return "settings.working";
            if (!maintenanceData.foot) return "startmenu.foot_missing";
            if (level === "remove-packages" || level === "remove-aur") {
                if (!maintenanceData.terminal) return "startmenu.terminal_missing";
                if (!maintenanceData.fzf) return "startmenu.fzf_missing";
            }
            return "";
        }
        if (entry.disk) {
            if (maintenance.loading) return "startmenu.maintenance_loading";
            // The disk row only opens its actions; each action explains why it is unavailable.
            if (!entry.diskAction) return "";
            if (maintenance.launching) return "settings.working";
            if (diskRunner.running) return "settings.working";
            // A label repair does not depend on who wrote the /etc/fstab line.
            if (entry.diskAction === "icons") {
                if (entry.disk.icons) return entry.disk.icons;
                if (!maintenanceData.foot) return "startmenu.foot_missing";
                return maintenanceData.terminal ? "" : "startmenu.terminal_missing";
            }
            if (entry.diskAction !== "boot" && entry.diskAction !== "repair") {
                if (entry.disk.mnt_link) return "startmenu.disks_mnt_link";
                if (entry.disk.system) return "startmenu.disks_system_partition";
                return entry.diskAction === "unmount" && !entry.disk.mountpoint ? "startmenu.disks_not_mounted" : "";
            }
            if (!entry.disk.actionable) return entry.disk.status;
            if (entry.diskAction === "repair" && !entry.disk.repair)
                return entry.disk.enabled ? "startmenu.disks_already_shown" : "startmenu.disks_show_needs_boot";
            if (!maintenanceData.foot) return "startmenu.foot_missing";
            return maintenanceData.terminal ? "" : "startmenu.terminal_missing";
        }
        if ((entry.cacheFolder || entry.cleanupAction) && (cleanupRunner.running || cleanupMarks.running))
            return "settings.working";
        if (entry.id === "cleanup-clean-cache" && markedCaches.length === 0)
            return "cleanup.mark_first";
        if (entry.id === "battlenet" && level === "install-gaming") {
            if (maintenance.loading) return "startmenu.maintenance_loading";
            if (!maintenanceData.lutris) return "startmenu.lutris_missing";
            return maintenanceData.foot ? "" : "startmenu.foot_missing";
        }
        const actionReason = Requirements.actionReason(entry.id,
            {loading: maintenance.loading, launching: maintenance.launching,
                foot: maintenanceData.foot, terminal: maintenanceData.terminal});
        if (actionReason !== null)
            return actionReason;
        if (entry.id === "install-mise")
            return maintenanceReason(entry, level);
        if (["install", "install-gaming", "install-messaging", "ai", "compatibility"].includes(level))
            return "";
        if (entry.id === "thispc" || entry.id === "task-manager") {
            if (maintenance.loading) return "startmenu.maintenance_loading";
            if (maintenance.launching) return "settings.working";
            if (entry.id === "thispc") return maintenanceData.thunar || maintenanceData.nautilus ? "" : "startmenu.thunar_missing";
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
            if (wallpaperMode === "solid" && ((level === "wallpaper-image" && !entry.color) || level === "wallpaper-file"))
                return "wallpaper.image_mode_required";
            return "";
        }
        if ((level === "modules" || entry.id === "tasks") && entry.module) {
            if (configuration.canToggle(entry.module))
                return "";
            if (configuration.busy || configuration.failed)
                return configuration.moduleMessage;
            return "startmenu.module_unavailable";
        }
        const layoutEntry = ["eleven-layout", "eleven-layout-undo", "crystal-layout", "crystal-layout-undo"]
            .includes(entry.id);
        // The command refuses Crystal while Eleven can still be undone; say why here.
        if ((entry.id === "crystal-layout" || entry.id === "crystal-layout-undo")
                && configuration.data?.elevenLayoutUndo)
            return "startmenu.crystal_layout_blocked";
        // A dock switch inverts the saved value, so it waits for a current snapshot.
        if (entry.dockKey && (!configuration.data || configuration.busy || configuration.failed))
            return configuration.busy || !configuration.failed ? "settings.working" : "settings.load_failed";
        if (level in choices || layoutEntry || entry.dockKey)
            return !appearance ? "startmenu.appearance_unavailable" : appearance.running ? "settings.working" : "";
        if (level in defaultPages)
            return defaultsRunner.running ? "settings.working" : "";
        if (level === "update" || level === "timezone" || level === "drivers"
                || entry.id === "system-information")
            return maintenanceReason(entry, level);
        return "";
    }

    function catalogDependency(action: string): string {
        switch (action) {
        case "shell-update":
        case "shell-update-main":
        case "shell-rollback":
            return maintenanceData.shell_update ? "" : "startmenu.shell_update_no_git";
        case "system-information":
            return maintenanceData.fastfetch ? "" : "startmenu.fastfetch_missing";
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
        if (["system-information", "shell-update", "shell-update-main", "shell-rollback", "install-mise", "update-mise"].includes(entry.id))
            return maintenanceData.foot ? "" : "startmenu.foot_missing";
        if (level === "install") {
            if (!maintenanceData.foot)
                return "startmenu.foot_missing";
            if (entry.id === "install-packages") {
                if (!maintenanceData.native_packages)
                    return "startmenu.manager_missing";
                if (!maintenanceData.terminal)
                    return "startmenu.terminal_missing";
            }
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

    function runFirstStep(entry: var): void {
        const show = target => {
            setPage(target);
            stepOrigin = {page: target, id: entry.id};
        };
        // Choosing any step replaces the one that was waiting for the probe.
        pendingStep = "";
        if (entry.id === "step-theme") {
            show("themes");
        } else if (entry.id === "step-apps") {
            show("install");
        } else if (entry.id === "step-keys") {
            show("shortcuts");
        } else if (entry.id === "step-wifi" || entry.id === "step-quick") {
            const module = entry.id === "step-wifi" ? "network" : "quicksettings";
            if (!(services?.openModule && services.openModule(module, screen?.name ?? ""))) {
                // Its panel is off: the module list is where it is turned on.
                show("modules");
                localMessage = "startmenu.first_steps_module_off";
            }
        } else if (entry.id === "step-dismiss") {
            services.settingsWriter.saveSetting("first-steps", "dismissed");
        } else if (entry.launcher) {
            launchApp(entry.launcher);
        } else if (probePending) {
            pendingStep = entry.id;
            probeSystem();
        } else if (stepNeedsList(entry)) {
            // The probe answered earlier in this guide: the list is read now, and resumeStep goes on when it ends.
            pendingStep = entry.id;
            requestCatalogue(true);
        } else if (entry.id === "step-files") {
            maintenance.openComputer();
        } else {
            openWindowsSetup(false);
        }
    }

    // La ventana propia instala y ajusta sin terminal; sin ella queda el instalador de siempre.
    function openWindowsSetup(settings: bool): void {
        const setup = services?.windowsSetup;
        if (setup) {
            setup.openOn(screen, settings);
            close();
        } else {
            maintenance.run("windows-vm", "");
        }
    }

    // The probe has answered, or the list a step waited for has been read: the step runs. One answer ends the
    // wait, even if the row went away with it.
    function resumeStep(): void {
        const step = firstStepList().find(entry => entry.id === pendingStep);
        if (!step) {
            pendingStep = "";
            return;
        }
        // The guide reads no application list. The Windows machine needs it only when the probe found a file under
        // the name of its shortcut that is not ours: that is an application like any other, so it is read now and
        // the step waits for it. A list of the taskbar read earlier may predate that file: it is read once per
        // opening too, even though it already names the file.
        const probeSilent = !maintenanceData.windows_vm_launcher && !maintenanceData.windows_vm_launcher_gone;
        if (step.id === "step-windows" && !step.launcher
                && (catalogState(windowsVmEntry("windows-vm")) === "loading" || probeSilent && !catalogueRequested)) {
            requestCatalogue(true);
            if (apps.busy())
                return;
        }
        pendingStep = "";
        // Composing a search has not changed its text yet, but it has moved on too.
        if (!search.preeditText)
            activate(Object.assign({page: "first-steps"}, step));
    }

    function activate(entry: var): void {
        if (!entry || closing || confirming || !interactive(entry))
            return;
        const level = entry.page ?? page;
        localMessage = "";
        if (entry.calcResult !== undefined) {
            Clipboard.copy(entry.calcResult);
            close();
            return;
        }
        if (level === "first-steps") {
            runFirstStep(entry);
            return;
        }
        if (entry.catalogAction === "open") {
            openCatalogApp(entry);
            return;
        }
        const installAction = entry.id === "install-default"
            || !entry.submenu && ["install", "install-gaming", "compatibility", "ai", "install-messaging"].includes(level);
        if (installAction && !maintenanceData.foot) {
            localMessage = "startmenu.foot_missing";
            return;
        }
        const component = installableComponent(unavailableReason(entry));
        if (component) {
            maintenance.run("install-component", component);
        } else if (entry.id === "eleven-layout") {
            armedLayout = "eleven";
        } else if (entry.id === "eleven-layout-undo") {
            appearance.saveElevenLayout("undo");
        } else if (entry.id === "crystal-layout") {
            armedLayout = "crystal";
        } else if (entry.id === "crystal-layout-undo") {
            appearance.saveCrystalLayout("undo");
        } else if (entry.dockKey) {
            appearance.save(entry.dockKey, String(!entry.switchOn));
        } else if (entry.tool) {
            maintenance.run(entry.toolAction, entry.tool);
        } else if (entry.removeModule) {
            // Also from the global search, where the level is not the one of the row.
            removeModule(entry.removeModule);
        } else if (level in removalParents) {
            if (level === "remove-ai" || level === "remove-messaging")
                maintenance.run(level, entry.id);
            else if (level === "remove-gaming")
                maintenance.run("remove-game", entry.id);
            else
                runRemoval(entry.removalAction ?? entry.id);
        } else if (entry.id === "module-manager") {
            const manager = services?.moduleManager;
            if (manager) {
                manager.openOn(screen);
                close();
            }
        } else if (entry.id === "windows-vm" || entry.id === "windows-vm-settings") {
            openWindowsSetup(entry.id === "windows-vm-settings");
        } else if (entry.id === "exe-saves") {
            const controller = services?.exeSaves;
            if (controller) {
                controller.openOn(screen);
                close();
            }
        } else if ((entry.id === "install-web-apps" || entry.id === "run-exe") && services?.packages) {
            // The name, the address or the file is given in the package window, not in a terminal.
            services.packages.openList(entry.id, screen, maintenanceData);
            close();
        } else if (entry.id === "install-flatpak" || entry.id === "install-packages"
                || ["heroic", "localsend", "bitwarden", "rustdesk"].includes(entry.id)) {
            const catalog = services?.packages;
            if (catalog) {
                catalog.openCatalog(entry.id !== "install-packages", screen, maintenanceData,
                    ["heroic", "localsend", "bitwarden", "rustdesk"].includes(entry.id) ? entry.id : "");
                close();
            }
        } else if (entry.submenu) {
            if (entry.id === "wallpaper-color")
                wallpaperMode = "solid";
            const options = choices[entry.id]?.options;
            const wallpaperSelection = entry.id === "wallpaper-image"
                ? Math.max(0, pages["wallpaper-image"].findIndex(row => row.current)) : 0;
            setPage(entry.id, options ? Math.max(0, options.indexOf(currentChoice(entry.id))) : wallpaperSelection);
            if (entry.id === "wallpaper-file")
                openWallpaperPicker();
        } else if (entry.cacheFolder) {
            cleanupMessage = "";
            cleanupMarks.arguments = ["mark", entry.cacheFolder.name, entry.cacheFolder.marked ? "off" : "on"];
            cleanupMarks.running = true;
        } else if (entry.cleanupAction) {
            maintenance.runCleanup(entry.cleanupAction);
        } else if (level === "apps") {
            if (entry.id === "thispc")
                maintenance.openComputer();
            else
                launchApp(entry);
        } else if (entry.id === "task-manager") {
            maintenance.openTaskManager();
        } else if (entry.diskAction) {
            if (entry.diskAction === "icons")
                maintenance.run("repair-icons", entry.disk.mountpoint);
            else if (entry.diskAction === "boot" || entry.diskAction === "repair")
                maintenance.run(entry.disk.enabled && entry.diskAction === "boot" ? "unmount-at-boot" : "mount-at-boot", entry.disk.uuid);
            else {
                diskMessage = "";
                diskMessageOwner = entry.disk.name;
                diskRunner.failureKey = entry.diskAction === "unmount" ? "startmenu.disks_unmount_failed"
                    : (entry.disk.mountpoint ? "startmenu.disks_open_failed" : "startmenu.disks_mount_failed");
                diskRunner.arguments = [entry.diskAction, entry.disk.name];
                diskRunner.running = true;
            }
        } else if (entry.id === "firewall") {
            const controller = services?.firewall;
            const targetScreen = panel.screen;
            if (controller) {
                panel.close();
                controller.openModule(targetScreen, "security");
            }
        } else if (entry.id === "system-information") {
            maintenance.run(entry.id, JSON.stringify({
                accent: "#" + String(Theme.accent).slice(-6),
                text: "#" + String(Theme.text).slice(-6),
                muted: "#" + String(Theme.muted).slice(-6)
            }));
        } else if (entry.id === "install-default") {
            maintenance.run(entry.id, entry.role);
        } else if (entry.id === "register-run-exe" || entry.id === "unregister-run-exe") {
            maintenance.run(entry.id, "");
        } else if (entry.id === "ssh-server") {
            maintenance.run("ssh-server", "");
        } else if (level in defaultPages) {
            loadDefaults(level, entry.desktopId);
        } else if (level === "energy") {
            if (power.needsConfirmation(entry.id))
                power.arm(entry.id);
            else
                power.execute(entry.id);
        } else if (level === "modules" || entry.id === "tasks" && entry.module) {
            if (page !== level)
                setPage(level, pages[level].findIndex(row => row.id === entry.id));
            configuration.toggle(entry.module);
        } else if (level in choices) {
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
            else if (entry.id === "wallpaper-browse")
                openWallpaperPicker();
            else if (entry.color && !entry.path)
                wallpapers.run("apply", [wallpaperTarget, "solid", entry.color]);
            else
                wallpapers.run("apply", [wallpaperTarget, wallpaperMode, entry.path ?? search.text]);
        } else if (level === "install-gaming" || level === "compatibility") {
            maintenance.run(entry.id, "");
        } else if (level === "ai") {
            maintenance.run("install-ai", entry.id);
        } else if (level === "install-messaging") {
            maintenance.run(level, entry.id);
        } else if (level === "update" || level === "timezone" || level === "drivers"
                   || level === "install" || level === "development" || level === "tools") {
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
        if (homeShown) {
            // Shift+Tab goes round through the close button; Up goes straight to the last control.
            if (event.key === Qt.Key_Backtab
                    || event.key === Qt.Key_Tab && (event.modifiers & Qt.ShiftModifier)) {
                closeButton.forceActiveFocus(Qt.BacktabFocusReason);
                return true;
            }
            if (event.key === Qt.Key_Up) {
                homeView.item?.focusLast();
                return true;
            }
            if (event.key === Qt.Key_Down || event.key === Qt.Key_Tab) {
                homeView.item?.focusFirst();
                return true;
            }
            if (event.key === Qt.Key_Left || event.key === Qt.Key_Right)
                return false;
            if (event.key === Qt.Key_PageUp || event.key === Qt.Key_PageDown) {
                homeView.item?.showPage(homeView.item.pinnedPage + (event.key === Qt.Key_PageUp ? -1 : 1));
                return true;
            }
        }
        switch (event.key) {
        case Qt.Key_Escape:
            if (!confirming && search.preeditText)
                return true;
            if (!event.isAutoRepeat) {
                if (confirming) cancelConfirmation();
                else if (searchPalette) close();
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
    Keys.forwardTo: editingBarLayout ? (barLayoutEditor.item ? [barLayoutEditor.item] : [])
        : showingShortcuts ? (shortcutPanel.item ? [shortcutPanel.item] : [])
        : showingSettings ? (settingsPanel.item ? [settingsPanel.item] : [])
        : confirming ? [confirmation.focusedButton]
        : transparencySlider.visible && transparencySlider.focus ? [transparencySlider]
        : autoTransparency.visible && autoTransparency.focus ? [autoTransparency]
        : hourFormat.visible && hourFormat.focused ? [hourFormat.focused]
        : securityLoader.item?.focused ? [securityLoader.item.focused]
        : homeShown && homeView.item?.activeFocus ? [homeView.item] : [search]
    Keys.onPressed: event => { if (confirming) event.accepted = handleKey(event); }

    Window {
        id: wallpaperPickerWindow
        // Give Qt's picker a regular window while the layer-shell overlay yields focus.
        transientParent: null
        flags: Qt.Dialog | Qt.WindowStaysOnTopHint
        visible: panel.wallpaperDialogOpen
        width: 680
        height: 480
        title: I18n.t("wallpaper.other_file")
        onClosing: panel.finishWallpaperPicker()

        FileDialog {
            id: wallpaperFileDialog
            parentWindow: wallpaperPickerWindow
            title: wallpaperPickerWindow.title
            modality: Qt.WindowModal
            fileMode: FileDialog.OpenFile
            nameFilters: [I18n.t("startmenu.default_images") + " (*.png *.jpg *.jpeg *.webp *.bmp)"]
            onAccepted: panel.finishWallpaperPicker(selectedFile)
            onRejected: panel.finishWallpaperPicker()
        }
    }

    ApplicationService {
        id: localApps
        // Read by requestCatalogue, and never while the taskbar has the list.
        autoScan: false
        preferencesEnabled: panel.homeLayout && !panel.services?.taskbar
    }

    // The shell writes the recent entry once the application has opened: this menu may have read its list before.
    Connections {
        target: panel.services?.launcher ?? null
        function onLaunchFinished(success: bool, origin: var): void {
            if (success && localApps.preferencesEnabled)
                localApps.preference("list", "");
        }
    }

    Connections {
        target: panel.apps
        // The list read for a step of the guide ends: the step goes on, if the probe has answered.
        function onLoadingChanged(): void {
            if (!panel.apps.loading && panel.pendingStep && !maintenance.loading)
                panel.resumeStep();
        }
    }

    ConfigurationService {
        id: configuration
        writer: panel.services?.settingsWriter ?? null
        applyOnToggle: true
    }

    Connections {
        // Without the service there is nothing to watch: undefined would fall back to the parent.
        target: panel.appearance ?? null
        function onRunningChanged(): void {
            if (!panel.appearance.running) {
                configuration.reload();
                transparencySlider.value = Qt.binding(() => transparency.currentPercentage);
            }
        }
    }

    ScriptProcess {
        id: diskRunner
        property string failureKey: "startmenu.disks_open_failed"
        script: "modules/startmenu/disk_actions.py"
        onExited: code => {
            try { panel.diskMessage = JSON.parse(diskRunner.text).error || (code === 0 ? "" : diskRunner.failureKey); }
            catch (error) { panel.diskMessage = diskRunner.failureKey; }
            maintenance.refresh();
        }
    }

    WindowsVmState {
        id: windowsState
    }

    MaintenanceService {
        id: maintenance
        probeOnStart: false
        onLoadingChanged: {
            if (loading)
                return;
            panel.resumeStep();
        }
        onLaunchFinished: (success, files) => {
            if (success)
                panel.close();
            else
                panel.localMessage = files ? "startmenu.files_failed" : "startmenu.terminal_failed";
        }
    }

    ScriptProcess {
        id: cleanupRunner
        script: "modules/startmenu/cleanup.py"
        arguments: ["list"]
        onExited: code => {
            if (code === 0) {
                try {
                    panel.cleanupData = JSON.parse(text);
                    if (panel.page === "cleanup" && menuList.currentIndex < 0 && panel.visibleEntries.length)
                        menuList.currentIndex = 0;
                    return;
                } catch (error) {
                    panel.cleanupMessage = "cleanup.failed";
                }
            }
            panel.cleanupMessage = "cleanup.failed";
        }
    }

    ScriptProcess {
        id: cleanupMarks
        script: "modules/startmenu/cleanup.py"
        onExited: code => {
            if (code === 0) {
                try {
                    const names = JSON.parse(text);
                    panel.cleanupData = Object.assign({}, panel.cleanupData, {
                        folders: panel.cleanupData.folders.map(folder => Object.assign({}, folder,
                            {marked: names.includes(folder.name)}))
                    });
                    return;
                } catch (error) {
                    panel.cleanupMessage = "cleanup.failed";
                }
            }
            panel.cleanupMessage = "cleanup.failed";
        }
    }

    // Reads the page now open once the previous read is over.
    Timer {
        id: defaultsLater
        interval: 0
        onTriggered: if (panel.page in panel.defaultPages) panel.loadDefaults(panel.page, "")
    }

    ScriptProcess {
        id: defaultsRunner
        property string target: ""
        script: "modules/startmenu/default_apps.py"
        onExited: code => {
            if (code === 0 && target === "defaults-files" && defaultsRunner.arguments[0] === "set")
                maintenance.refresh();
            if (panel.page !== target) {
                if (panel.page in panel.defaultPages)
                    defaultsLater.start();
                return;
            }
            if (code === 0) {
                try {
                    const role = target.slice("defaults-".length);
                    const roleIcon = panel.defaultRoleIcons[role] ?? {glyph: "application", theme: []};
                    const items = JSON.parse(defaultsRunner.text);
                    panel.defaultEntries = items.map(app => ({
                        id: "default-app-" + app.id, desktopId: app.id, desktopIds: [app.id],
                        label: app.name, icon: roleIcon.glyph, iconName: app.icon, iconNames: roleIcon.theme,
                        appIcon: true, current: app.current,
                        description: app.current ? I18n.t("startmenu.default_current") : ""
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
        active: panel.page === "shortcuts"
        visible: panel.showingShortcuts
        onLoaded: item.forceActiveFocus()
        onActiveChanged: if (active) setSource(Qt.resolvedUrl("../about/Panel.qml"), {
            settings: panel.settings, screen: panel.screen, services: panel.services,
            embedded: true, view: "shortcuts"
        })
    }

    Connections {
        target: shortcutPanel.item
        function onBackRequested(): void { panel.back(); }
        function onCloseRequested(): void { panel.close(); }
        function onMenuSearchRequested(text): void {
            if (!Search.searchKey(text))
                return;
            search.text = text;
            search.forceActiveFocus();
        }
    }

    Item {
        anchors.fill: parent
        anchors.margins: Theme.menuPadding
        visible: !panel.showingShortcuts

        CloseButton {
            id: closeButton
            objectName: "menuClose"
            anchors.right: parent.right
            anchors.verticalCenter: header.verticalCenter
            visible: !panel.confirming
            onClicked: panel.close()
            // Tab goes round the search field, the controls of the page and this button; the arrows and
            // typing go back to the list, so Enter then opens what is selected instead of closing.
            Keys.onPressed: event => {
                // The settings page and the bar editor get their keys from the panel and keep Qt's Tab order.
                if (panel.showingSettings || panel.editingBarLayout)
                    return;
                const tab = event.key === Qt.Key_Tab || event.key === Qt.Key_Backtab;
                const back = event.key === Qt.Key_Backtab || !!(event.modifiers & Qt.ShiftModifier);
                if (tab && !panel.homeShown) {
                    if (!back || !securityLoader.item?.enter(true)) {
                        const last = transparencySlider.visible && transparencySlider.enabled ? autoTransparency
                            : hourFormat.visible ? hourFormat.last : search;
                        (back ? last : search).forceActiveFocus(back ? Qt.BacktabFocusReason : Qt.TabFocusReason);
                    }
                    event.accepted = true;
                } else if (tab && back) {
                    homeView.item?.focusLast();
                    event.accepted = true;
                } else if (tab) {
                    event.accepted = panel.handleKey(event);
                } else if (event.key === Qt.Key_Up || event.key === Qt.Key_Down) {
                    search.forceActiveFocus();
                    event.accepted = panel.handleKey(event);
                } else if (event.text.trim()) {
                    // Not accepted: it goes on to the field, which types it.
                    search.forceActiveFocus();
                }
            }
        }

        Rectangle {
            id: header
            width: parent.width - closeButton.width - Theme.menuRowSpacing
            height: Theme.menuHeaderHeight
            visible: !panel.confirming
            color: Theme.clear
            radius: panel.homeLayout ? height / 2 : Theme.controlRadius
            border.color: Theme.accent
            border.width: Theme.borderWidth

            Text {
                anchors.fill: search
                verticalAlignment: Text.AlignVCenter
                visible: !(panel.wallpaperInput ? search.text : panel.filtering) && !search.preeditText
                text: panel.page === "wallpaper-color" ? "#RRGGBB"
                    : panel.wallpaperInput ? search.Accessible.name : panel.pageTitle || search.Accessible.name
                textFormat: Text.PlainText
                elide: Text.ElideRight
                color: Theme.muted
                font: search.font
                Accessible.role: panel.pageTitle && !panel.wallpaperInput ? Accessible.Heading : Accessible.StaticText
            }

            IconGlyph {
                visible: panel.homeLayout
                anchors { left: parent.left; leftMargin: Theme.menuRowInset; verticalCenter: parent.verticalCenter }
                text: "⌕"
                color: Theme.muted
                slotSize: 20
            }

            TextInput {
                id: search
                objectName: "menuSearch"
                anchors.fill: parent
                anchors.leftMargin: Theme.menuRowInset + (panel.homeLayout ? 28 : 0)
                anchors.rightMargin: Theme.menuRowInset
                verticalAlignment: TextInput.AlignVCenter
                clip: true
                enabled: !panel.editingBarLayout
                focus: true
                cursorVisible: activeFocus && (panel.page === "root" || panel.page === "all-apps" || panel.wallpaperInput
                    || panel.filtering || !!preeditText)
                selectByMouse: true
                color: Theme.text
                selectionColor: Theme.accent
                selectedTextColor: Theme.accentText
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
                Accessible.name: panel.page === "wallpaper-file" ? I18n.t("wallpaper.path")
                    : panel.page === "wallpaper-color" ? I18n.t("wallpaper.color")
                    : I18n.t(panel.searchPalette ? "startmenu.palette_search" : "startmenu.search")
                onTextChanged: {
                    menuList.currentIndex = panel.visibleEntries.length > 0 ? 0 : -1;
                    menuList.positionViewAtBeginning();
                    panel.localMessage = "";
                }
                Keys.onPressed: event => {
                    if (event.key === Qt.Key_Tab && transparencySlider.visible && transparencySlider.enabled) {
                        transparencySlider.forceActiveFocus();
                        event.accepted = true;
                    } else if (event.key === Qt.Key_Tab && hourFormat.visible) {
                        hourFormat.first.forceActiveFocus(Qt.TabFocusReason);
                        event.accepted = true;
                    } else if (event.key === Qt.Key_Tab && securityLoader.item?.enter(false)) {
                        event.accepted = true;
                    } else if ((event.key === Qt.Key_Tab || event.key === Qt.Key_Backtab)
                            && !panel.homeShown && closeButton.visible) {
                        closeButton.forceActiveFocus(event.key === Qt.Key_Tab
                            ? Qt.TabFocusReason : Qt.BacktabFocusReason);
                        event.accepted = true;
                    } else {
                        event.accepted = panel.handleKey(event);
                    }
                }
            }
        }

        Column {
            id: transparency
            readonly property bool forBar: panel.page === "appearance-bar"
            readonly property string mode: forBar ? Theme.effectiveBarBackgroundMode : Theme.effectivePanelBackgroundMode
            readonly property var savedLevel: forBar ? Theme.background?.transparency : Theme.panelTransparency
            readonly property bool automatic: savedLevel === "auto"
                || savedLevel === undefined && (forBar || Theme.panelOpacity === 1)
            readonly property int currentPercentage: Math.round(
                Theme.transparencyPercent(mode, savedLevel, forBar ? 1 : Theme.panelOpacity, !forBar))
            readonly property string key: forBar ? "background.transparency" : "panels.background.transparency"

            anchors { top: header.bottom; left: parent.left; right: parent.right }
            anchors.topMargin: visible ? Theme.menuSectionSpacing : 0
            visible: !panel.confirming && !panel.filtering
                && (forBar || panel.page === "appearance-panels") && mode !== "solid"
            height: visible ? implicitHeight : 0
            enabled: Boolean(panel.appearance) && !panel.appearance.running

            function save(value: string): void {
                if (visible && enabled && value !== String(savedLevel))
                    panel.appearance.save(key, value);
            }

            Item {
                width: parent.width
                height: Theme.rowHeight

                Text {
                    anchors { left: parent.left; right: autoTransparency.left; verticalCenter: parent.verticalCenter }
                    anchors.leftMargin: Theme.menuRowInset
                    text: I18n.t("startmenu.transparency_level", {
                        percent: transparencySlider.to > 0
                            ? Math.round(transparencySlider.position * transparencySlider.to) : 0
                    })
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    color: Theme.text
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                }

                IconButton {
                    id: autoTransparency
                    objectName: "autoTransparency"
                    anchors.right: parent.right
                    height: parent.height
                    label: I18n.t("startmenu.accent_auto")
                    description: I18n.t("startmenu.transparency_auto")
                    highlighted: transparency.automatic
                    onClicked: transparency.save("auto")
                    KeyNavigation.backtab: transparencySlider
                    Keys.onTabPressed: event => {
                        closeButton.forceActiveFocus(Qt.TabFocusReason);
                        event.accepted = true;
                    }
                    Keys.onEscapePressed: event => { event.accepted = panel.handleKey(event); }
                }
            }

            ThemedSlider {
                id: transparencySlider
                objectName: "transparencySlider"
                width: parent.width
                to: Theme.transparencyLimit(transparency.mode, !transparency.forBar)
                stepSize: 1
                value: transparency.currentPercentage
                live: false
                // With a limit of 0 the colors in use allow no glass: the slider stays off, it never spans 0 to 0.
                enabled: to > 0
                Accessible.name: I18n.t("startmenu.transparency")
                Accessible.description: to > 0 ? "" : I18n.t("startmenu.transparency_unavailable")
                onPressedChanged: if (!pressed) transparency.save(String(value))
                onMoved: if (!pressed) transparency.save(String(value))
                // Not KeyNavigation: it would also give the search field a Tab order of its own.
                Keys.onBacktabPressed: event => {
                    search.forceActiveFocus(Qt.BacktabFocusReason);
                    event.accepted = true;
                }
                KeyNavigation.tab: autoTransparency
                Keys.onEscapePressed: event => { event.accepted = panel.handleKey(event); }
            }

            Text {
                objectName: "transparencyUnavailable"
                width: parent.width
                leftPadding: Theme.menuRowInset
                rightPadding: Theme.menuRowInset
                visible: transparencySlider.to === 0
                text: I18n.t("startmenu.transparency_unavailable")
                textFormat: Text.PlainText
                wrapMode: Text.WordWrap
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
            }
        }

        Item {
            id: wallpaperSummary
            objectName: "wallpaperSummary"
            readonly property var currentState: panel.wallpaperState(panel.wallpaperTarget)
            readonly property string currentColor: Resolved.rgbColor(currentState?.color ?? "") ? currentState.color : ""
            readonly property bool hasWallpaper: Boolean(currentState && (currentState.path || currentColor))

            anchors { top: transparency.bottom; left: parent.left; right: parent.right }
            anchors.topMargin: visible ? Theme.menuSectionSpacing : 0
            visible: panel.page === "wallpapers" && !panel.confirming && !panel.filtering
            height: visible ? Theme.rowHeight : 0

            Text {
                id: currentWallpaperName
                objectName: "currentWallpaperName"
                anchors { left: parent.left; right: currentWallpaperMode.left; verticalCenter: parent.verticalCenter }
                anchors.leftMargin: Theme.menuRowInset
                anchors.rightMargin: currentWallpaperMode.visible ? Theme.menuRowSpacing : 0
                text: !wallpaperSummary.hasWallpaper ? I18n.t("wallpaper.none")
                    : wallpaperSummary.currentState.path
                        ? panel.wallpaperBaseName(wallpaperSummary.currentState.path)
                        : wallpaperSummary.currentColor
                textFormat: Text.PlainText
                elide: Text.ElideRight
                color: Theme.text
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
            }

            Text {
                id: currentWallpaperMode
                objectName: "currentWallpaperMode"
                anchors { right: parent.right; verticalCenter: parent.verticalCenter }
                anchors.rightMargin: Theme.menuRowInset
                visible: text !== ""
                text: wallpaperSummary.currentState?.mode
                    ? panel.wallpaperModeText(wallpaperSummary.currentState.mode) : ""
                textFormat: Text.PlainText
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
            }
        }

        // Heads the time zone page; Tab and Shift+Tab reach it from the search field.
        HourFormatSelector {
            id: hourFormat
            anchors { top: wallpaperSummary.bottom; left: parent.left }
            anchors.topMargin: visible ? Theme.menuSectionSpacing : 0
            visible: panel.page === "timezone" && !panel.confirming && !panel.filtering
            height: visible ? implicitHeight : 0
            snapshot: configuration
            outsideFocus: closeButton
            outsideBacktabFocus: search
            // Leaving the page must not leave the keyboard on a hidden option.
            onVisibleChanged: if (!visible && focused) search.forceActiveFocus()
            Keys.onEscapePressed: event => { event.accepted = panel.handleKey(event); }
        }

        Loader {
            id: settingsPanel
            objectName: "startSettings"
            anchors { top: wallpaperSummary.bottom; left: parent.left; right: parent.right; bottom: status.top }
            anchors.topMargin: Theme.menuSectionSpacing
            active: panel.page === "settings"
            visible: panel.showingSettings
            onLoaded: item.forceActiveFocus()
            // A component, not a URL: the page has sibling types (SwayPage), which Quickshell resolves only in a
            // directory that some file imports. Nothing is built until the page is active.
            sourceComponent: SettingsModule.Panel {
                settings: panel.settings
                screen: panel.screen
                services: panel.services
                embedded: true
            }
        }

        Binding {
            target: settingsPanel.item
            property: "leaving"
            // Also while the page is hidden by a search: nobody would see the answer of a reload then.
            value: panel.leaving || panel.closing || !panel.showingSettings
            when: settingsPanel.item !== null
        }

        Connections {
            target: settingsPanel.item
            function onBackRequested(): void { panel.back(); }
        }

        Loader {
            id: securityLoader
            objectName: "startSecurity"
            anchors { top: wallpaperSummary.bottom; left: parent.left; right: parent.right; bottom: status.top }
            active: panel.page === "autologin"
            visible: active
            sourceComponent: SecurityPage {
                outsideFocus: closeButton
                outsideBacktabFocus: search
            }
            Keys.onEscapePressed: event => { event.accepted = panel.handleKey(event); }
        }

        ListView {
            id: menuList
            objectName: "menuList"
            anchors { top: hourFormat.bottom; left: parent.left; right: parent.right; bottom: status.top }
            anchors.topMargin: Theme.menuSectionSpacing
            anchors.bottomMargin: status.height > 0 && count > 0 ? panel.rowSpacing : 0
            visible: !panel.confirming && !panel.editingBarLayout && !panel.homeShown && panel.page !== "autologin"
                && !panel.showingSettings
            clip: true
            spacing: panel.rowSpacing
            boundsBehavior: Flickable.StopAtBounds
            property var rows: []
            model: rows

            ScrollBar.vertical: ThemedScrollBar { id: menuScrollBar }

            // New data rebuilds the rows and resets the index: the selected row stays selected
            // unless the page or the search changed.
            property string rowsKey: ""
            function refreshRows(): void {
                const previous = rows[currentIndex];
                const key = panel.page + "\n" + Search.searchKey(search.text);
                const sameList = key === rowsKey;
                rowsKey = key;
                rows = panel.visibleEntries;
                if (!previous || !sameList)
                    return;
                const index = rows.findIndex(entry => entry.id === previous.id && entry.page === previous.page);
                if (index >= 0) {
                    currentIndex = index;
                    positionViewAtIndex(index, ListView.Contain);
                }
            }

            Component.onCompleted: refreshRows()

            Connections {
                target: panel
                function onVisibleEntriesChanged(): void { menuList.refreshRows(); }
            }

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
                    // A long name is cut in the middle: the ID at the end stays in sight.
                    labelElide: entry.removeModule ? Text.ElideMiddle : Text.ElideRight
                    contextLabel: entry.parentLabel || entry.mode
                        || (!entry.current && !entry.displayOnly ? entry.description ?? "" : "")
                    unavailable: !entry.displayOnly && (!!reason && reason !== "startmenu.ai_installed"
                        || panel.installedGame(entry))
                    showDetailWhenUnavailable: !!entry.installedGame || !!entry.unknownState
                    switchVisible: !!entry.cacheFolder || !!entry.dockKey || typeof entry.module?.enabled === "boolean"
                    switchChecked: entry.cacheFolder?.marked ?? entry.switchOn
                        ?? (entry.module ? configuration.checked(entry.module) : false)
                    icon: entry.glyph ?? Icons.glyph(entry.icon ?? "")
                    iconSource: entry.appIcon || entry.iconName
                        ? apps.appIcon(entry.desktopIds ?? [], [entry.iconName ?? "", ...(entry.iconNames ?? [])],
                            entry.icon === "application" ? "application-x-executable" : "", entry.themeFirst === true)
                        : entry.webIcon?.source ?? ""
                    iconTone: String(iconSource) === entry.webIcon?.source ? entry.webIcon.tone : ""
                    iconThumbnail: !!entry.thumbnail
                    plainDetail: !!entry.displayOnly
                    detail: {
                        if (entry.detail) return entry.detail;
                        if (entry.current)
                            return entry.page === "wallpaper-image"
                                ? "✓ " + I18n.t("wallpaper.current") : "✓";
                        if (reason === "startmenu.ai_installed") return I18n.t(reason);
                        if (unavailable)
                            return "";
                        if ((entry.page === "wallpaper-target" && entry.id === panel.wallpaperTarget)
                                || (entry.page === "wallpaper-mode" && (entry.id === panel.wallpaperMode
                                    || (entry.id === "wallpaper-color" && panel.wallpaperMode === "solid"))))
                            return entry.submenu ? "✓  >" : "✓";
                        if (entry.submenu && entry.id === "wallpaper-target")
                            return panel.wallpaperTargetText(panel.wallpaperTarget) + "  >";
                        if (entry.submenu && entry.id === "wallpaper-mode")
                            return panel.wallpaperModeText(panel.wallpaperMode) + "  >";
                        if (entry.submenu && entry.id in panel.choices)
                            return panel.optionLabel(panel.currentChoice(entry.id)) + "  >";
                        if (entry.submenu) return ">";
                        return entry.page in panel.choices && entry.id === panel.currentChoice(entry.page) ? "✓" : "";
                    }
                    Accessible.role: switchVisible ? Accessible.CheckBox
                        : interactive ? Accessible.Button : Accessible.StaticText
                    Accessible.name: label
                    Accessible.description: {
                        const explanation = panel.reasonText(entry) || entry.parentLabel || entry.description
                            || contextLabel || (entry.current ? I18n.t("wallpaper.current") : "");
                        // Also the painted detail, without its ✓ and > marks.
                        const painted = unavailable && !showDetailWhenUnavailable ? ""
                            : detail.replace(/^✓\s*|\s*>$/g, "");
                        return [explanation, painted].filter((part, at, parts) => part && parts.indexOf(part) === at)
                            .join(" · ");
                    }
                    Accessible.onPressAction: activate()

                    function activate(): void {
                        if (!entry.displayOnly) {
                            menuList.currentIndex = cell.index;
                            panel.localMessage = "";
                            if (interactive)
                                panel.activate(entry);
                        }
                    }

                    Rectangle {
                        anchors.fill: parent
                        z: -1
                        radius: Theme.controlRadius
                        color: row.selected ? Theme.surfaceGlass : Theme.clear
                    }
                    readonly property bool pinnable: panel.homeLayout && (row.entry.page === "apps" || !!row.entry.appId)
                        && !["thispc", "all-apps"].includes(row.entry.appId ?? row.entry.id)
                    readonly property var removal: panel.page === "all-apps" ? panel.removalRow(entry) : null
                    Menu {
                        id: applicationMenu
                        objectName: "applicationMenu"
                        MenuItem {
                            visible: row.pinnable
                            height: visible ? implicitHeight : 0
                            text: apps.pinnedIds.includes(row.entry.appId ?? row.entry.id) ? I18n.t("startmenu.unpin") : I18n.t("startmenu.pin")
                            onTriggered: apps.togglePinned({id: row.entry.appId ?? row.entry.id})
                        }
                        // The action of the Remove section: a floating terminal that asks for confirmation.
                        MenuItem {
                            objectName: "applicationRemove"
                            visible: !!row.removal
                            height: visible ? implicitHeight : 0
                            enabled: !!row.removal && panel.interactive(row.removal)
                            text: I18n.t("startmenu.remove")
                            onTriggered: panel.activate(row.removal)
                        }
                    }
                    TapHandler {
                        enabled: row.pinnable || !!row.removal
                        acceptedButtons: Qt.RightButton
                        onTapped: applicationMenu.popup()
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

        Loader {
            id: homeView
            objectName: Theme.crystal ? "crystalView" : "elevenView"
            anchors { top: header.bottom; left: parent.left; right: parent.right; bottom: parent.bottom }
            anchors.topMargin: Theme.menuSectionSpacing
            active: panel.homeLayout
            visible: panel.homeShown
            sourceComponent: Theme.crystal ? crystalHome : elevenHomeView
        }
        Component { id: elevenHomeView; ElevenLayout { controller: panel } }
        Component { id: crystalHome; CrystalLayout { controller: panel } }

        Loader {
            id: barLayoutEditor
            anchors { top: header.bottom; left: parent.left; right: parent.right; bottom: parent.bottom }
            anchors.topMargin: Theme.menuSectionSpacing
            active: panel.page === "groups"
            visible: panel.editingBarLayout
            onLoaded: item.forceActiveFocus()
            sourceComponent: BarLayoutEditor {
                snapshot: configuration
                appearance: panel.appearance
                onBackRequested: panel.back()
            }
        }

        Item {
            id: status
            anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
            height: !panel.confirming && !panel.editingBarLayout && statusText.text ? Math.min(Math.max(0,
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
                color: panel.localMessage || panel.diskMessage ? Theme.warning : Theme.muted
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
                readonly property bool longText: panel.armedAction === ""
                anchors { top: parent.top; left: parent.left; right: parent.right }
                height: longText ? Math.max(Theme.menuRowHeight, implicitHeight) : Theme.menuRowHeight
                verticalAlignment: Text.AlignVCenter
                text: !longText ? I18n.t("startmenu.confirm_action", {action: panel.armedLabel})
                    : panel.armedLayout === "crystal" ? I18n.t("startmenu.crystal_layout_confirm")
                    : I18n.t("startmenu.eleven_layout_confirm")
                textFormat: Text.PlainText
                wrapMode: longText ? Text.Wrap : Text.NoWrap
                elide: longText ? Text.ElideNone : Text.ElideRight
                color: Theme.warning
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
            }

            ConfirmationButtons {
                id: confirmation
                anchors { right: parent.right; bottom: parent.bottom }
                buttonHeight: Theme.menuRowHeight
                active: panel.confirming
                canConfirm: panel.armedAction !== ""
                    ? panel.power.can(panel.armedAction) && !panel.power.busy
                    : panel.armedLayout !== "" && !panel.appearance?.running
                onCanceled: panel.cancelConfirmation()
                onConfirmed: panel.confirmPending()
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
            if (!previous || (previous.x === lastPosition.x && previous.y === lastPosition.y))
                return;
            if (!menuList.visible)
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

    // Last child, so it is hit-tested before the list, search field and rows.
    // A TapHandler on this parent only ran after every child had passed on the press.
    // Qt Wayland maps BTN_SIDE to BackButton and BTN_BACK to ExtraButton4;
    // other buttons are rejected and reach the items below.
    MouseArea {
        objectName: "mouseBack"
        anchors.fill: parent
        acceptedButtons: Qt.BackButton | Qt.ExtraButton4
        onClicked: {
            if (panel.editingBarLayout && barLayoutEditor.item)
                barLayoutEditor.item.back();
            else if (panel.showingShortcuts && shortcutPanel.item)
                shortcutPanel.item.back();
            else
                panel.back();
        }
    }
}
