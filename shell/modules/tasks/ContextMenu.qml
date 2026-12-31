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
    // Height of the screen left for the menu; set by the surface that opens it.
    property real maximumHeight: 0
    implicitHeight: TaskbarModel.menuHeight(menu, maximumHeight)
    component FittedMenu: Menu {
        id: fitted
        property real maximumHeight: 0
        implicitWidth: TaskbarModel.menuWidth(fitted, Theme.scaled(420))
        implicitHeight: TaskbarModel.menuHeight(fitted, maximumHeight)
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
            maximumLineCount: 2
            elide: Text.ElideRight
            verticalAlignment: Text.AlignVCenter
        }
    }
    delegate: PlainMenuItem {}
    required property var taskbar
    property var entry: null
    readonly property var windows: entry?.windows ?? (entry?.window ? [entry.window] : [])

    // While it is open no picture is taken for later: it would be in it.
    property bool counted: false
    function countNotice(shown: bool): void {
        if (shown === counted || typeof taskbar?.notices !== "number") return;
        counted = shown;
        taskbar.notices += shown ? 1 : -1;
    }
    onVisibleChanged: countNotice(visible)
    Component.onDestruction: countNotice(false)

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
        maximumHeight: menu.maximumHeight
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
    // Without the mouse, what dragging the icon does: one place earlier or later in its list.
    readonly property int place: entry?.key
        ? (taskbar?.items ?? []).findIndex(item => item.key === entry.key) : -1
    readonly property bool movable: place >= 0 && taskbar?.dragReorder !== false
    PlainMenuItem {
        objectName: "taskbarMoveBefore"
        text: I18n.t("taskbar.move_before")
        enabled: menu.movable && menu.place > 0
        onTriggered: menu.taskbar?.reorder(menu.entry.key, menu.place - 1)
    }
    PlainMenuItem {
        objectName: "taskbarMoveAfter"
        text: I18n.t("taskbar.move_after")
        enabled: menu.movable && menu.place < menu.taskbar.items.length - 1
        onTriggered: menu.taskbar?.reorder(menu.entry.key, menu.place + 1)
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
            maximumHeight: menu.maximumHeight
            required property var modelData
            readonly property var windowEntry: ({window: modelData, windows: [modelData]})
            title: Theme.plainText(modelData.title, 512)
            PlainMenuItem {
                text: I18n.t("taskbar.activate")
                onTriggered: menu.taskbar?.activate(windowMenu.windowEntry)
            }
            FittedMenu {
                id: windowMove
                maximumHeight: menu.maximumHeight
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
        onObjectAdded: (index, object) => menu.insertMenu(index + 6, object)
        onObjectRemoved: (index, object) => menu.removeMenu(object)
    }
}
