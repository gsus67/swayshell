pragma ComponentBehavior: Bound
import QtQuick
import QtQml.Models
import Quickshell
import Quickshell.Services.SystemTray
import qs.core

// StatusNotifierItem host. Loaded only when the tray module is enabled.
Scope {
    id: tray

    property var items: SystemTray.items.values
    readonly property bool attention: items.some(item => item.status === Status.NeedsAttention)

    // Item whose menu is open, and the submenu entries entered below its root.
    property var menuItem: null
    property var path: []
    readonly property int depth: menuItem ? path.length + 1 : 0
    readonly property string menuTitle: !menuItem ? ""
        : path.length ? Theme.plainText(String(path[path.length - 1]?.text ?? ""), 128) : itemName(menuItem)
    readonly property var opener: levels.count ? submenus.objectAt(levels.count - 1) : rootOpener
    readonly property var entries: menuItem ? opener?.children?.values ?? [] : []

    // An application may leave the tray while its menu is open.
    onItemsChanged: if (menuItem && !items.includes(menuItem)) closeMenu()
    onMenuItemChanged: if (!menuItem && path.length) closeMenu()

    function itemName(item: var): string {
        const name = item?.tooltipTitle || item?.title || item?.id || "";
        return Theme.plainText(String(name), 128) || I18n.t("tray.unnamed");
    }

    // Only images Quickshell already provides: a third party must not choose a path or URL to load.
    function iconSource(item: var): string {
        const source = String(item?.icon ?? "");
        return source.startsWith("image://") ? source : "";
    }

    function toggleKind(entry: var): string {
        if (entry?.buttonType === QsMenuButtonType.CheckBox)
            return "check";
        return entry?.buttonType === QsMenuButtonType.RadioButton ? "radio" : "";
    }

    // True when the application was activated, so the panel can close.
    function activate(item: var): bool {
        if (!item)
            return false;
        if (item.onlyMenu) {
            openMenu(item);
            return false;
        }
        item.activate();
        return true;
    }

    function secondary(item: var): void {
        item?.secondaryActivate();
    }

    function openMenu(item: var): void {
        if (!item?.hasMenu)
            return;
        closeMenu();
        menuItem = item;
    }

    function enterMenu(entry: var): void {
        if (!menuItem || !entry?.enabled || !entry.hasChildren)
            return;
        path = path.concat([entry]);
        levels.append({level: path.length});
    }

    function back(): void {
        if (!path.length) {
            closeMenu();
            return;
        }
        levels.remove(levels.count - 1);
        path = path.slice(0, -1);
    }

    function closeMenu(): void {
        levels.clear();
        path = [];
        menuItem = null;
    }

    function trigger(entry: var): bool {
        if (!entry || entry.isSeparator || !entry.enabled || entry.hasChildren)
            return false;
        entry.triggered();
        return true;
    }

    // One opener per open level: releasing a level may destroy the entries below it.
    QsMenuOpener {
        id: rootOpener
        menu: tray.menuItem?.menu ?? null
    }

    ListModel { id: levels }

    Instantiator {
        id: submenus
        model: levels
        delegate: QsMenuOpener {
            required property int index
            menu: tray.path[index] ?? null
        }
    }
}
