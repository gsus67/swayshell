pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui
import "../about" as About
import "Search.js" as Search

FocusScope {
    id: panel

    required property var settings
    required property var screen
    required property var services

    readonly property var power: services?.power
    readonly property var appearance: services?.appearance
    readonly property var categories: [
        item("apps", "startmenu.apps", "apps", "Apps Applications", true, 0),
        item("install", "startmenu.install", "download", "Install Packages", true, 1),
        item("remove", "startmenu.remove", "trash", "Remove Uninstall Packages", true, 2),
        item("gaming", "startmenu.gaming", "gamepad", "Gaming Games", true, 3),
        item("update", "startmenu.update", "update", "Update Maintenance", true, 4),
        item("appearance", "startmenu.appearance", "appearance", "Appearance", true, 5),
        item("modules", "settings.modules", "setup", "Modules", true, 6),
        item("system", "startmenu.system", "system", "System", true, 7),
        Object.assign(item("energy", "module.power.name", "energy", "Power Energy", true, 8), {divider: true})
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
    readonly property var messagingApps: ["telegram", "signal", "element", "whatsapp"].map(id =>
        item(id, "startmenu.messaging_" + id, id, id))
    readonly property var choices: ({
        accents: {key: "accent", icon: "palette", options: Theme.accentOptions},
        source: {key: "theme.source", icon: "theme-source", options: ["swayshell", "omarchy", "builtin"]},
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
            item("install-packages", "startmenu.packages", "package", "Official Packages dnf pacman"),
            item("install-web-apps", "startmenu.web_apps", "web", "Web apps"),
            item("install-flatpak", "startmenu.flatpak", "flatpak", "Flatpak Flathub"),
            ...(maintenanceData.distribution === "arch" ? [item("install-aur", "startmenu.aur", "aur", "AUR yay paru")] : []),
            item("install-messaging", "startmenu.messaging", "chat", "Messaging", true)
        ],
        remove: [
            item("remove-packages", "startmenu.packages", "package", "Packages dnf pacman", true),
            item("remove-web-apps", "startmenu.web_apps", "web", "Web apps"),
            item("remove-flatpak", "startmenu.flatpak", "flatpak", "Flatpak"),
            item("remove-messaging", "startmenu.messaging", "chat", "Messaging", true)
        ],
        "install-messaging": messagingApps,
        "remove-messaging": messagingApps,
        "remove-packages": [
            item("remove-user-packages", "startmenu.user_packages", "user-packages", "User installed packages"),
            item("remove-all-packages", "startmenu.all_packages", "all-packages", "All installed packages")
        ],
        apps: apps.entries.map(entry => ({
            id: entry.id, label: entry.name, path: entry.path, aliases: [entry.generic, ...entry.keywords],
            icon: "application", iconName: entry.icon
        })),
        modules: (configuration.data?.modules ?? []).map(entry => ({
            id: entry.id, label: Theme.plainText(entry.name ?? entry.id, Theme.menuTextLimit),
            module: entry, icon: "module-toggle",
            reason: ["missing", "error"].includes(entry.status)
                ? Theme.plainText(entry.reason, Theme.menuTextLimit) : ""
        })),
        system: [
            item("task-manager", "startmenu.task_manager", "cpu", "Task Manager btop"),
            item("about", "startmenu.information", "about", "About Fastfetch Shortcuts")
        ],
        energy: powerActions,
        appearance: [
            item("mode", "startmenu.theme", "nightlight", "Theme Light Dark Claro Oscuro"),
            item("accents", "startmenu.accent", "palette", "Accent", true),
            item("source", "startmenu.theme_source", "theme-source", "Theme source Omarchy builtin", true),
            item("style", "startmenu.bar_style", "bar-style", "Bar style flat pills", true),
            item("bgmode", "startmenu.background_mode", "background-mode", "Bar background transparent glass solid", true),
            item("bgcolor", "startmenu.background_color", "background-color", "Background color", true),
            item("groups", "startmenu.groups", "groups", "Module groups", true)
        ],
        update: [
            item("shell-update", "startmenu.update_shell", "shell-update", "Update swayshell Git"),
            item("system-upgrade", "startmenu.update_system", "system-update", "System upgrade dnf pacman"),
            item("timezone", "startmenu.timezone", "timezone", "Time zone timezone", true),
            item("drivers", "startmenu.drivers", "gpu", "Drivers GPU", true),
            item("firmware", "startmenu.firmware", "firmware", "fwupd fwupdmgr")
        ],
        gaming: [
            item("steam", "startmenu.game_steam", "steam", "Steam Flatpak Flathub"),
            item("lutris", "startmenu.game_lutris", "lutris", "Lutris"),
            item("umu-launcher", "startmenu.game_umu_launcher", "umu-launcher", "umu-launcher"),
            item("run-exe", "startmenu.game_run_exe", "run-exe", "Run Windows exe"),
            item("proton-ge", "startmenu.game_proton_ge", "proton-ge", "Proton-GE Flathub")
        ],
        timezone: (maintenanceData.zones ?? []).map(zone => ({
            id: zone, label: zone, icon: "timezone", aliases: [zone.replace(/[/_]/g, " ")]
        })),
        drivers: (maintenanceData.gpus ?? []).map((gpu, index) => ({
            id: "gpu-" + index, label: Theme.plainText(gpu, Theme.menuTextLimit), icon: "gpu", displayOnly: true
        })).concat([item("mesa", "startmenu.mesa", "mesa", "Install Update Mesa drivers AMD Intel")])
    }, optionPages)
    readonly property var searchIndex: Search.indexMenu(pages)
    readonly property bool filtering: Search.searchKey(search.text) !== ""
    readonly property var menuEntries: (page === "modules" && configuration.changes.length > 0
        ? pages.modules.concat([
            item(":discard", "settings.discard", "discard", "Discard"),
            item(":apply", "settings.apply", "apply", "Apply")
        ]) : page === "root" ? categories : pages[page] ?? []).map(entry => Object.assign({page}, entry))
    readonly property var matches: filtering
        ? Search.search(searchIndex, page, search.text, () => true, I18n.selectedLanguage) : []
    onMatchesChanged: {
        if (matches.some(entry => entry.page === "gaming") && Object.keys(maintenance.games).length === 0)
            maintenance.probeGames();
    }
    readonly property var visibleEntries: filtering
        ? (page === "groups" ? customEntries : matches.concat(customEntries)) : menuEntries
    readonly property string armedAction: power?.armedAction ?? ""
    readonly property bool confirming: armedAction !== ""
    readonly property string armedLabel: powerActions.find(action => action.id === armedAction)?.label ?? ""
    readonly property string statusMessage: {
        if (localMessage)
            return I18n.t(localMessage);
        const selected = visibleEntries[menuList.currentIndex];
        if (selected && !selected.displayOnly) {
            const reason = unavailableReason(selected);
            if (reason)
                return selected.reason || I18n.t(reason);
        }
        if ((page === "root" || page === "energy") && power?.message)
            return power.message;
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
        if (page === "update" || page === "timezone" || page === "drivers") {
            if (maintenance.loading) return I18n.t("startmenu.maintenance_loading");
            if (page === "timezone" && !maintenanceData.zones?.length)
                return I18n.t("startmenu.zones_unavailable");
            if (page === "drivers" && !maintenanceData.mesa)
                return maintenanceData.gpus?.length ? I18n.t("startmenu.drivers_unavailable")
                    : I18n.t("startmenu.gpus_unavailable");
        }
        if (page === "gaming" && (maintenance.loading || maintenance.gamingLoading))
            return I18n.t("startmenu.maintenance_loading");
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
        const bar = configuration.data?.bar;
        return ({source: configuration.data?.themeSource, style: bar?.style,
            bgmode: bar?.background?.mode, bgcolor: bar?.background?.color})[level] ?? "";
    }

    function saveChoice(level: string, entry: var): void {
        const custom = entry.id === "custom";
        appearance.save(choices[level]?.key ?? "groups", custom ? typed : entry.id === "clear" ? "" : entry.id);
        if (custom)
            search.clear();
    }

    function unscaledRowHeight(entry: var): real {
        return (entry.parentLabel ? Theme.menuDetailHeight : Theme.menuRowHeight)
            + (entry.divider ? Theme.menuDividerHeight : 0);
    }

    function close(): void {
        closing = true;
        panel.Window.window?.close();
    }

    function setPage(target: string, selection = 0): void {
        search.clear();
        page = target;
        if (target === "gaming")
            maintenance.probeGames();
        if (target === "appearance" || target in choices)
            configuration.reload();
        localMessage = "";
        menuList.currentIndex = Math.min(selection, visibleEntries.length - 1);
        menuList.positionViewAtIndex(Math.max(0, menuList.currentIndex), ListView.Contain);
        search.forceActiveFocus();
    }

    function back(): void {
        if (page === "root" || confirming)
            return;
        const parent = page in choices || page === "groups" ? "appearance"
            : ({timezone: "update", drivers: "update", "remove-packages": "remove",
                "install-messaging": "install", "remove-messaging": "remove"})[page] ?? "root";
        setPage(parent, pages[parent].findIndex(entry => entry.id === page));
    }

    function interactive(entry: var): bool {
        return !entry.displayOnly && !unavailableReason(entry);
    }

    function unavailableReason(entry: var): string {
        const level = entry.page ?? page;
        if (level === "energy") {
            if (!power?.can(entry.id))
                return entry.id === "hibernate" ? "startmenu.hibernate_unavailable" : "startmenu.power_unavailable";
            return power.busy ? "settings.working" : "";
        }
        if (level === "modules") {
            const allowed = entry.module ? configuration.canToggle(entry.module)
                : entry.id === ":apply" ? configuration.canApply : configuration.canDiscard;
            return allowed ? "" : configuration.moduleMessage || "startmenu.module_unavailable";
        }
        if (level in choices || level === "groups" || entry.id === "mode")
            return !appearance ? "startmenu.appearance_unavailable" : appearance.running ? "settings.working" : "";
        if (level === "gaming") {
            if (maintenance.loading || maintenance.gamingLoading) return "startmenu.maintenance_loading";
            if (!maintenanceData.foot) return "startmenu.foot_missing";
            if (maintenance.games[entry.id]) return "";
            if (entry.id === "steam")
                return maintenanceData.flatpak ? "startmenu.maintenance_unavailable" : "startmenu.flatpak_missing";
            if (entry.id === "proton-ge") {
                if (!maintenanceData.flatpak) return "startmenu.flatpak_missing";
                if (!maintenanceData.flathub) return "startmenu.flathub_missing";
                return "startmenu.proton_steam_missing";
            }
            return entry.id === "lutris" ? "startmenu.lutris_missing" : "startmenu.umu_missing";
        }
        if (level === "install-messaging" || level === "remove-messaging"
                || level === "install" || level === "remove" || level === "remove-packages"
                || level === "update" || level === "timezone" || level === "drivers"
                || entry.id === "task-manager")
            return maintenanceReason(entry, level);
        return "";
    }

    function catalogDependency(action: string, level: string): string {
        switch (action) {
        case "shell-update":
            return maintenanceData.shell_update ? "" : "startmenu.shell_update_no_git";
        case "task-manager":
            return maintenanceData.btop ? "" : "startmenu.btop_missing";
        case "install-web-apps":
            return maintenanceData.web_browser ? "" : "startmenu.web_browser_missing";
        case "whatsapp":
            return level === "install-messaging" && !maintenanceData.web_browser ? "startmenu.web_browser_missing" : "";
        case "install-messaging":
            if (maintenanceData.web_browser) return "";
            if (!maintenanceData.flatpak) return "startmenu.messaging_missing";
            return maintenanceData.flathub ? "" : "startmenu.flathub_missing";
        case "install-aur":
            return maintenanceData.aur ? "" : "startmenu.aur_helper_missing";
        case "telegram":
        case "signal":
        case "element":
        case "install-flatpak":
        case "remove-flatpak":
            if (!maintenanceData.flatpak) return "startmenu.flatpak_missing";
            if ((action === "install-flatpak" || level === "install-messaging") && !maintenanceData.flathub)
                return "startmenu.flathub_missing";
            return "";
        default:
            return "";
        }
    }

    function maintenanceReason(entry: var, level: string): string {
        if (maintenance.loading)
            return "startmenu.maintenance_loading";
        const dependency = catalogDependency(entry.id, level);
        if (dependency)
            return dependency;
        if (entry.submenu) {
            if (entry.id === "timezone" && !maintenanceData.zones?.length)
                return "startmenu.zones_unavailable";
            if (entry.id === "drivers" && !maintenanceData.gpus?.length)
                return "startmenu.gpus_unavailable";
            return "";
        }
        if (entry.id === "task-manager" || entry.id === "shell-update")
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
            if (entry.id === "install-web-apps")
                return "";
            return maintenanceData.fzf ? "" : "startmenu.fzf_missing";
        }
        if (entry.id === "system-upgrade") {
            if (maintenanceData.manager === "arch-external")
                return "startmenu.arch_external";
            if (maintenanceData.manager === "fedora-external")
                return "startmenu.fedora_external";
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
        if (!entry || closing || confirming || aboutPanel.active || !interactive(entry))
            return;
        const level = entry.page ?? page;
        localMessage = "";
        if (entry.submenu) {
            const options = choices[entry.id]?.options;
            setPage(entry.id, options ? Math.max(0, options.indexOf(currentChoice(entry.id))) : 0);
        } else if (level === "apps") {
            apps.launch(entry);
        } else if (level === "system" && entry.id === "about") {
            if (page !== level)
                setPage(level, pages[level].findIndex(row => row.id === entry.id));
            aboutPanel.active = true;
        } else if (level === "energy") {
            if (power.needsConfirmation(entry.id))
                power.arm(entry.id);
            else
                power.execute(entry.id);
        } else if (level === "modules") {
            if (entry.module) {
                if (page !== level)
                    setPage(level, pages[level].findIndex(row => row.id === entry.id));
                configuration.toggle(entry.module);
            } else if (entry.id === ":apply")
                configuration.apply();
            else
                configuration.discard();
        } else if (level in choices || level === "groups") {
            saveChoice(level, entry);
        } else if (entry.id === "mode") {
            appearance.save("panelMode", Theme.light ? "dark" : "light");
        } else if (level === "gaming") {
            maintenance.run(entry.id, "");
        } else if (level === "install-messaging" || level === "remove-messaging") {
            maintenance.run(level, entry.id);
        } else if (level === "update" || level === "timezone" || level === "drivers"
                   || level === "install" || level === "remove" || level === "remove-packages"
                   || entry.id === "task-manager") {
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
    Keys.forwardTo: aboutPanel.item ? [aboutPanel.item] : confirming ? [confirmation.focusedButton] : [search]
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
        onTerminalStarted: success => {
            if (success)
                panel.close();
            else
                panel.localMessage = "startmenu.terminal_failed";
        }
    }

    Loader {
        id: aboutPanel
        objectName: "menuInformation"
        anchors.fill: parent
        active: false
        onLoaded: item.forceActiveFocus()
        sourceComponent: About.Panel {
            settings: ({})
            screen: panel.screen
            services: panel.services
            embedded: true
            onBackRequested: {
                aboutPanel.active = false;
                search.forceActiveFocus();
            }
        }
    }

    Item {
        anchors.fill: parent
        anchors.margins: Theme.menuPadding
        visible: !aboutPanel.item

        Rectangle {
            id: header
            width: parent.width
            height: Theme.menuHeaderHeight
            visible: !panel.confirming
            color: Theme.clear
            radius: Theme.radius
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
                Accessible.name: panel.page === "timezone"
                    ? I18n.t("startmenu.search_zones") : I18n.t("startmenu.search")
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
            anchors { top: header.bottom; left: parent.left; right: parent.right; bottom: status.top }
            anchors.topMargin: Theme.menuSectionSpacing
            anchors.bottomMargin: status.height > 0 && count > 0 ? panel.rowSpacing : 0
            visible: !panel.confirming
            clip: true
            spacing: panel.rowSpacing
            boundsBehavior: Flickable.StopAtBounds
            model: panel.visibleEntries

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
                width: menuList.width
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
                    readonly property bool interactive: !entry.displayOnly && !reason
                    objectName: entry.id
                    anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
                    height: cell.height - (entry.divider ? panel.dividerHeight : 0)
                    menuStyle: true
                    label: entry.label
                    contextLabel: entry.parentLabel || entry.reason || ""
                    unavailable: !entry.displayOnly && !interactive
                    icon: Icons.glyph(entry.icon ?? "")
                    iconSource: apps.iconSource(entry.iconName ?? "")
                    detail: {
                        if (unavailable)
                            return I18n.t("settings.unavailable");
                        if (entry.module && typeof entry.module.enabled === "boolean")
                            return I18n.t(configuration.checked(entry.module) ? "common.on" : "common.off");
                        if (entry.id === "mode") return Theme.light ? I18n.t("startmenu.light") : I18n.t("startmenu.dark");
                        if (entry.submenu && entry.id in panel.choices)
                            return panel.optionLabel(panel.currentChoice(entry.id)) + "  >";
                        if (entry.submenu) return ">";
                        return entry.page in panel.choices && entry.id === panel.currentChoice(entry.page) ? "✓" : "";
                    }
                    Accessible.role: entry.module && typeof entry.module.enabled === "boolean" ? Accessible.CheckBox
                        : interactive ? Accessible.Button : Accessible.StaticText
                    Accessible.checkable: typeof entry.module?.enabled === "boolean"
                    Accessible.checked: entry.module ? configuration.checked(entry.module) : false
                    Accessible.name: label
                    Accessible.description: entry.reason || I18n.t(reason) || contextLabel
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
                        radius: Theme.radius
                        color: row.selected || hover.hovered ? Theme.surface : Theme.clear
                    }
                    HoverHandler {
                        id: hover
                        enabled: !row.entry.displayOnly
                        cursorShape: row.interactive ? Qt.PointingHandCursor : Qt.ArrowCursor
                    }
                    TapHandler { enabled: !row.entry.displayOnly; onTapped: row.activate() }
                }
            }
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

    // Reserve only the back button so normal clicks and scrolling reach the menu controls.
    MouseArea {
        anchors.fill: parent
        enabled: !aboutPanel.item
        acceptedButtons: Qt.BackButton
        onClicked: panel.back()
    }
}
