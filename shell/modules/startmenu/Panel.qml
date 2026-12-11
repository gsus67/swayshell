pragma ComponentBehavior: Bound
import QtQuick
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
    readonly property var categories: [
        item("apps", "startmenu.apps", "apps", "Apps Applications", true, 0),
        item("install", "startmenu.install", "install", "Install Packages", true, 1),
        item("remove", "startmenu.remove", "remove", "Remove Uninstall Packages", true, 2),
        item("gaming", "startmenu.gaming", "gamepad", "Gaming Games", true, 3),
        item("update", "startmenu.update", "update", "Update Maintenance", true, 4),
        item("appearance", "startmenu.appearance", "appearance", "Appearance", true, 5),
        item("modules", "settings.modules", "setup", "Modules", true, 6),
        item("about", "startmenu.information", "about", "About Fastfetch Shortcuts", false, 7),
        item("system", "startmenu.system", "power", "System", true, 8)
    ].sort((a, b) => a.order - b.order)
    readonly property var systemActions: [
        item("lock", "power.lock", "locked", "Lock"),
        item("suspend", "power.suspend", "suspend", "Suspend Sleep"),
        item("hibernate", "power.hibernate", "hibernate", "Hibernate"),
        item("logout", "power.logout", "logout", "Log out"),
        item("reboot", "power.reboot", "reboot", "Reboot Restart"),
        item("poweroff", "power.poweroff", "power", "Power off Shutdown")
    ].filter(action => action.id !== "hibernate" || power?.can("hibernate") === true)
    readonly property var maintenanceData: maintenance.data
    readonly property var choices: ({
        accents: {key: "accent", options: Theme.accentOptions},
        source: {key: "theme.source", options: ["swayshell", "omarchy", "builtin"]},
        style: {key: "style", options: ["plano", "gotas"]},
        bgmode: {key: "background.mode", options: ["transparent", "glass", "solid"]},
        bgcolor: {key: "background.color", options: ["auto", "black"]}
    })
    readonly property var optionPages: Object.keys(choices).reduce((all, id) => {
        all[id] = choices[id].options.map(value => ({
            id: value, label: optionLabel(value), aliases: [I18n.fallback[optionKey(value)] ?? ""]
        }));
        return all;
    }, ({groups: [item("clear", "startmenu.clear_groups", "appearance", "Clear groups")]}))
    readonly property string typed: search.text.trim()
    readonly property var customEntries: typed !== "" && (page === "groups"
            || ((page === "accents" || page === "bgcolor") && /^#[0-9a-fA-F]{6}$/.test(typed)))
        ? [{id: "custom", page, label: I18n.t("startmenu.use_value", {value: typed}), icon: "appearance", aliases: []}]
        : []
    readonly property var pages: Object.assign({
        root: categories,
        install: [
            item("install-packages", "startmenu.packages", "install", "Official Packages dnf pacman"),
            item("install-web-apps", "startmenu.web_apps", "apps", "Web apps"),
            item("install-flatpak", "startmenu.flatpak", "install", "Flatpak Flathub"),
            ...(maintenanceData.aur ? [item("install-aur", "startmenu.aur", "install", "AUR yay paru")] : []),
            item("install-messaging", "startmenu.messaging", "apps", "Messaging")
        ],
        remove: [
            item("remove-packages", "startmenu.packages", "remove", "Packages dnf pacman", true),
            item("remove-web-apps", "startmenu.web_apps", "apps", "Web apps"),
            item("remove-flatpak", "startmenu.flatpak", "remove", "Flatpak"),
            item("remove-messaging", "startmenu.messaging", "apps", "Messaging")
        ],
        "remove-packages": [
            item("remove-user-packages", "startmenu.user_packages", "remove", "User installed packages"),
            item("remove-all-packages", "startmenu.all_packages", "remove", "All installed packages")
        ],
        apps: apps.entries.map(entry => ({
            id: entry.id, label: entry.name, path: entry.path, aliases: [entry.generic, ...entry.keywords]
        })),
        modules: (configuration.data?.modules ?? []).map(entry => ({
            id: entry.id, label: Theme.plainText(entry.name ?? entry.id, Theme.menuTextLimit), module: entry,
            reason: ["missing", "error"].includes(entry.status)
                ? Theme.plainText(entry.reason, Theme.menuTextLimit) : ""
        })),
        system: systemActions.concat(item("task-manager", "startmenu.task_manager", "cpu", "Task Manager btop")),
        appearance: [
            item("mode", "startmenu.theme", "nightlight", "Theme Light Dark Claro Oscuro"),
            item("accents", "startmenu.accent", "appearance", "Accent", true),
            item("source", "startmenu.theme_source", "appearance", "Theme source Omarchy builtin", true),
            item("style", "startmenu.bar_style", "appearance", "Bar style flat pills", true),
            item("bgmode", "startmenu.background_mode", "appearance", "Bar background transparent glass solid", true),
            item("bgcolor", "startmenu.background_color", "appearance", "Background color", true),
            item("groups", "startmenu.groups", "appearance", "Module groups", true)
        ],
        update: [
            item("system-upgrade", "startmenu.update_system", "update", "System upgrade dnf pacman"),
            item("timezone", "startmenu.timezone", "timezone", "Time zone timezone", true),
            item("drivers", "startmenu.drivers", "gpu", "Drivers GPU", true),
            item("firmware", "startmenu.firmware", "firmware", "fwupd fwupdmgr")
        ],
        gaming: [
            item("steam", "startmenu.game_steam", "install", "Steam Flatpak Flathub"),
            item("lutris", "startmenu.game_lutris", "install", "Lutris"),
            item("umu-launcher", "startmenu.game_umu_launcher", "install", "umu-launcher"),
            item("run-exe", "startmenu.game_run_exe", "apps", "Run Windows exe"),
            item("proton-ge", "startmenu.game_proton_ge", "install", "Proton-GE Flathub")
        ],
        timezone: (maintenanceData.zones ?? []).map(zone => ({
            id: zone, label: zone, aliases: [zone.replace(/[/_]/g, " ")]
        })),
        drivers: (maintenanceData.gpus ?? []).map((gpu, index) => ({
            id: "gpu-" + index, label: Theme.plainText(gpu, Theme.menuTextLimit), icon: "gpu", displayOnly: true
        })).concat(maintenanceData.mesa
            ? [item("mesa", "startmenu.mesa", "install", "Install Update Mesa drivers AMD Intel")]
            : [])
    }, optionPages)
    readonly property var searchIndex: Search.indexMenu(pages)
    readonly property bool filtering: Search.searchKey(search.text) !== ""
    readonly property var menuEntries: (page === "modules" && configuration.changes.length > 0
        ? pages.modules.concat([
            item(":discard", "settings.discard", "", "Discard"),
            item(":apply", "settings.apply", "", "Apply")
        ]) : page === "root" ? categories : pages[page] ?? []).map(entry => Object.assign({page}, entry))
    readonly property var matches: filtering
        ? Search.search(searchIndex, page, search.text, entry => interactive(entry), I18n.selectedLanguage) : []
    readonly property var visibleEntries: filtering
        ? (page === "groups" ? customEntries : matches.concat(customEntries)) : menuEntries
    readonly property string armedAction: power?.armedAction ?? ""
    readonly property bool confirming: armedAction !== ""
    readonly property string armedLabel: systemActions.find(action => action.id === armedAction)?.label ?? ""
    readonly property string statusMessage: {
        if (localMessage)
            return I18n.t(localMessage);
        if ((page === "root" || page === "system") && power?.message)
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
        const dependency = catalogDependency(visibleEntries[menuList.currentIndex]?.id ?? "");
        if (dependency)
            return I18n.t(dependency);
        return visibleEntries.length === 0 ? I18n.t("startmenu.no_results") : "";
    }
    property string page: "root"
    property string localMessage: ""
    property bool closing: false

    readonly property real listHeight: visibleEntries.reduce((total, entry) =>
        total + rowHeight(entry), Math.max(0, visibleEntries.length - 1) * Theme.menuRowSpacing)
    readonly property real bodyHeight: Math.max(listHeight, confirming ? confirmationBody.height : status.height)
        + (!confirming && listHeight > 0 && status.height > 0 ? status.height + Theme.menuRowSpacing : 0)

    implicitWidth: aboutPanel.item?.implicitWidth ?? Math.min(Theme.menuWidth, screen?.width ?? Theme.menuWidth)
    implicitHeight: aboutPanel.item?.implicitHeight ?? Math.min(Math.max(Theme.menuMinHeight,
        2 * Theme.menuPadding + Theme.menuHeaderHeight + Theme.menuSectionSpacing + bodyHeight),
        (screen?.height ?? Theme.menuFallbackHeight) * Theme.menuMaxHeightRatio)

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

    function rowHeight(entry: var): real {
        return (entry.parentLabel || entry.reason ? Theme.menuDetailHeight : Theme.menuRowHeight)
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
            : ({timezone: "update", drivers: "update", "remove-packages": "remove"})[page] ?? "root";
        setPage(parent, pages[parent].findIndex(entry => entry.id === page));
    }

    function interactive(entry: var): bool {
        const level = entry.page ?? page;
        if (entry.displayOnly)
            return false;
        if (level === "system" && entry.id !== "task-manager")
            return !!power?.can(entry.id) && !power.busy;
        if (level === "modules")
            return entry.module ? configuration.canToggle(entry.module)
                : entry.id === ":apply" ? configuration.canApply : configuration.canDiscard;
        if (level in choices || level === "groups" || entry.id === "mode")
            return !!appearance && !appearance.running;
        if (level === "gaming")
            return !maintenance.gamingLoading && !!maintenanceData.foot && !!maintenance.games[entry.id];
        return !catalogDependency(entry.id);
    }

    function catalogDependency(action: string): string {
        switch (action) {
        case "install-web-apps":
            if (maintenance.loading) return "startmenu.maintenance_loading";
            return maintenanceData.web_browser ? "" : "startmenu.web_browser_missing";
        case "install-flatpak":
        case "remove-flatpak":
        case "install-messaging":
        case "remove-messaging":
            if (maintenance.loading) return "startmenu.maintenance_loading";
            if (!maintenanceData.flatpak) return "startmenu.flatpak_missing";
            if (action === "install-flatpak" && !maintenanceData.flathub) return "startmenu.flathub_missing";
            return "";
        default:
            return "";
        }
    }

    function maintenanceReason(entry: var): string {
        if (maintenance.loading)
            return "startmenu.maintenance_loading";
        if (entry.id === "task-manager")
            return maintenanceData.foot ? "" : "startmenu.foot_missing";
        const level = entry.page ?? page;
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
        if (!maintenanceData.terminal)
            return "startmenu.terminal_missing";
        return "";
    }

    function activate(entry: var): void {
        if (closing || confirming || aboutPanel.active || !interactive(entry))
            return;
        const level = entry.page ?? page;
        localMessage = "";
        if (entry.submenu) {
            const options = choices[entry.id]?.options;
            setPage(entry.id, options ? Math.max(0, options.indexOf(currentChoice(entry.id))) : 0);
        } else if (level === "apps") {
            apps.launch(entry);
        } else if (level === "root" && entry.id === "about") {
            if (services?.openAbout)
                services.openAbout();
            else {
                aboutPanel.setSource("../about/Panel.qml", {settings: {}, screen: screen, services: services});
                aboutPanel.active = true;
            }
        } else if (level === "system" && entry.id !== "task-manager") {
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
        } else if (level === "update" || level === "timezone" || level === "drivers"
                   || level === "install" || level === "remove" || level === "remove-packages"
                   || entry.id === "task-manager") {
            localMessage = maintenanceReason(entry);
            if (!localMessage)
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

    // Load the built-in About panel when its optional bar widget is disabled.
    Loader {
        id: aboutPanel
        anchors.fill: parent
        active: false
        asynchronous: true
        onStatusChanged: if (status === Loader.Error) {
            active = false;
            panel.localMessage = "startmenu.information_unavailable";
            search.forceActiveFocus();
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
            anchors { top: header.bottom; left: parent.left; right: parent.right; bottom: status.top }
            anchors.topMargin: Theme.menuSectionSpacing
            anchors.bottomMargin: status.height > 0 && count > 0 ? Theme.menuRowSpacing : 0
            visible: !panel.confirming
            clip: true
            spacing: Theme.menuRowSpacing
            boundsBehavior: Flickable.StopAtBounds
            model: panel.visibleEntries

            onModelChanged: {
                if (panel.filtering || currentIndex < 0 || currentIndex >= panel.visibleEntries.length)
                    currentIndex = panel.visibleEntries.length > 0 ? 0 : -1;
            }

            delegate: Item {
                id: cell
                required property int index
                required property var modelData
                width: menuList.width
                height: panel.rowHeight(modelData)

                Item {
                    width: parent.width
                    height: cell.modelData.divider ? Theme.menuDividerHeight : 0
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
                    readonly property bool interactive: panel.interactive(entry)
                    objectName: entry.id
                    anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
                    height: cell.height - (entry.divider ? Theme.menuDividerHeight : 0)
                    menuStyle: true
                    label: entry.label
                    contextLabel: entry.parentLabel || entry.reason || ""
                    labelColor: interactive || entry.displayOnly ? Theme.text : Theme.muted
                    icon: Icons.glyph(entry.icon ?? "")
                    detail: {
                        if (entry.module)
                            return I18n.t(typeof entry.module.enabled !== "boolean" ? "settings.unavailable"
                                : configuration.checked(entry.module) ? "common.on" : "common.off");
                        if (entry.id === "mode") return Theme.light ? I18n.t("startmenu.light") : I18n.t("startmenu.dark");
                        if (entry.submenu && entry.id in panel.choices)
                            return panel.optionLabel(panel.currentChoice(entry.id)) + "  >";
                        if (entry.submenu) return ">";
                        if (entry.page === "gaming" && !interactive && !maintenance.gamingLoading)
                            return I18n.t("startmenu.game_unavailable");
                        if (!maintenance.loading && panel.catalogDependency(entry.id))
                            return I18n.t("startmenu.game_unavailable");
                        return entry.page in panel.choices && entry.id === panel.currentChoice(entry.page) ? "✓" : "";
                    }
                    Accessible.role: entry.module && typeof entry.module.enabled === "boolean" ? Accessible.CheckBox
                        : interactive ? Accessible.Button : Accessible.StaticText
                    Accessible.checkable: typeof entry.module?.enabled === "boolean"
                    Accessible.checked: entry.module ? configuration.checked(entry.module) : false
                    Accessible.name: label
                    Accessible.description: contextLabel || I18n.t(panel.catalogDependency(entry.id))
                        || (entry.page === "gaming" ? detail : "")
                    Accessible.onPressAction: activate()

                    function activate(): void {
                        if (interactive) {
                            menuList.currentIndex = cell.index;
                            panel.activate(entry);
                        }
                    }

                    Rectangle {
                        anchors.fill: parent
                        z: -1
                        radius: Theme.radius
                        color: (row.selected && row.interactive) || hover.hovered ? Theme.surface : Theme.clear
                    }
                    HoverHandler { id: hover; enabled: row.interactive; cursorShape: Qt.PointingHandCursor }
                    TapHandler { enabled: row.interactive; onTapped: row.activate() }
                }
            }
        }

        Item {
            id: status
            anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
            height: !panel.confirming && statusText.text ? Math.max(Theme.menuRowHeight, statusText.implicitHeight) : 0
            visible: height > 0

            Text {
                id: statusText
                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter }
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
