pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import qs.core
import "../../core/TaskbarModel.js" as TaskbarModel

Menu {
    id: menu
    popupType: Popup.Window
    // The style gives every menu one width, which cut long entries: fit them, then wrap.
    implicitWidth: TaskbarModel.menuWidth(menu, Theme.scaled(420))
    component FittedMenu: Menu {
        id: fitted
        implicitWidth: TaskbarModel.menuWidth(fitted, Theme.scaled(420))
        delegate: PlainMenuItem {}
    }
    component PlainMenuItem: MenuItem {
        id: control
        contentItem: Text {
            text: control.text
            textFormat: Text.PlainText
            rightPadding: control.subMenu && control.arrow ? control.arrow.width + control.spacing : 0
            font: control.font
            color: control.palette.windowText
            wrapMode: Text.WrapAtWordBoundaryOrAnywhere
            verticalAlignment: Text.AlignVCenter
        }
    }
    delegate: PlainMenuItem {}
    required property var taskbar
    property var entry: null
    readonly property var windows: entry?.windows ?? (entry?.window ? [entry.window] : [])

    PlainMenuItem {
        objectName: "taskbarOpen"
        text: I18n.t("taskbar.open")
        enabled: !!menu.entry?.application
        onTriggered: menu.taskbar?.open(menu.entry)
    }
    PlainMenuItem {
        objectName: "taskbarPin"
        text: I18n.t(menu.entry?.pinned ? "startmenu.unpin" : "startmenu.pin")
        enabled: !!menu.entry?.application
        onTriggered: menu.taskbar?.togglePinned(menu.entry)
    }
    FittedMenu {
        id: moveMenu
        title: I18n.t("taskbar.move")
        enabled: menu.windows.length > 0 && (menu.taskbar?.workspaces?.length ?? 0) > 0
        Instantiator {
            model: menu.taskbar?.workspaces ?? []
            delegate: PlainMenuItem {
                required property var modelData
                text: Theme.plainText(modelData.name, 128)
                onTriggered: menu.taskbar?.move(menu.entry, modelData.name)
            }
            onObjectAdded: (index, object) => moveMenu.insertItem(index, object)
            onObjectRemoved: (index, object) => moveMenu.removeItem(object)
        }
    }
    PlainMenuItem {
        objectName: "taskbarClose"
        text: I18n.t(menu.windows.length > 1 ? "taskbar.close_all" : "taskbar.close")
        enabled: menu.windows.length > 0
        onTriggered: menu.taskbar?.close(menu.entry)
    }
    Instantiator {
        model: menu.windows.length > 1 ? menu.windows : []
        delegate: FittedMenu {
            id: windowMenu
            required property var modelData
            readonly property var windowEntry: ({window: modelData, windows: [modelData]})
            title: Theme.plainText(modelData.title, 512)
            PlainMenuItem {
                text: I18n.t("taskbar.activate")
                onTriggered: menu.taskbar?.activate(windowMenu.windowEntry)
            }
            FittedMenu {
                id: windowMove
                title: I18n.t("taskbar.move")
                enabled: (menu.taskbar?.workspaces?.length ?? 0) > 0
                Instantiator {
                    model: menu.taskbar?.workspaces ?? []
                    delegate: PlainMenuItem {
                        required property var modelData
                        text: Theme.plainText(modelData.name, 128)
                        onTriggered: menu.taskbar?.move(windowMenu.windowEntry, modelData.name)
                    }
                    onObjectAdded: (index, object) => windowMove.insertItem(index, object)
                    onObjectRemoved: (index, object) => windowMove.removeItem(object)
                }
            }
            PlainMenuItem {
                text: I18n.t("taskbar.close")
                onTriggered: menu.taskbar?.close(windowMenu.windowEntry)
            }
        }
        onObjectAdded: (index, object) => menu.insertMenu(index + 4, object)
        onObjectRemoved: (index, object) => menu.removeMenu(object)
    }
}
