pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui
import "TaskbarModel.js" as Model

// Open windows grouped by workspace: icon and title only, without live thumbnails.
Item {
    id: view

    required property var settings
    required property var screen
    required property var services
    signal closeRequested()

    // The bar and the Dock already keep a snapshot; without them this panel reads its own.
    readonly property var taskbar: services?.taskbar ?? ownTaskbar.item
    readonly property var groups: Model.workspaceGroups(taskbar?.values ?? [])
    readonly property var windows: groups.reduce((list, group) => list.concat(group.windows), [])
    property int chosenId: 0
    // Keyboard selection. It starts at the first window and stays on it across refreshes:
    // this panel holds the keyboard exclusively, so Sway may report no window as focused.
    readonly property int selectedId: (windows.find(window => window.id === chosenId) ?? windows[0])?.id ?? 0
    onWindowsChanged: keepChoice()
    Component.onCompleted: keepChoice()

    function keepChoice(): void {
        if (!windows.some(window => window.id === chosenId)) chosenId = windows[0]?.id ?? 0;
    }

    readonly property int gap: Math.max(8, Theme.spacing)
    readonly property int tileWidth: Theme.scaled(168)
    readonly property int tileHeight: Theme.scaled(96)
    readonly property int columns: Math.max(1, Math.floor((flick.width + gap) / (tileWidth + gap)))

    implicitWidth: Math.min(4 * tileWidth + 5 * gap, (screen?.width ?? 1280) - 64)
    implicitHeight: Math.min(column.implicitHeight + 2 * gap, (screen?.height ?? 720) - 128)

    function activate(window: var): void {
        taskbar?.activate({window: window});
        view.closeRequested();
    }

    function step(by: int): void {
        if (windows.length === 0) return;
        const index = windows.findIndex(window => window.id === selectedId);
        chosenId = windows[Math.max(0, Math.min(windows.length - 1, index + by))].id;
    }

    function reveal(item: var): void {
        if (flick.height <= 0) return;
        const top = item.mapToItem(column, 0, 0).y;
        const wanted = Math.min(top, Math.max(flick.contentY, top + item.height - flick.height));
        flick.contentY = Math.max(0, Math.min(wanted, flick.contentHeight - flick.height));
    }

    // The host's close button, next in the Tab order after the last window and before the first one.
    property Item hostCloseButton: null

    function tabFromClose(back: bool): void {
        if (windows.length) chosenId = windows[back ? windows.length - 1 : 0].id;
    }

    Keys.onPressed: event => {
        if ((event.key === Qt.Key_Tab || event.key === Qt.Key_Backtab) && view.hostCloseButton) {
            const back = event.key === Qt.Key_Backtab || !!(event.modifiers & Qt.ShiftModifier);
            if (view.selectedId === (view.windows[back ? 0 : view.windows.length - 1]?.id ?? 0)) {
                view.hostCloseButton.forceActiveFocus(Qt.TabFocusReason);
                event.accepted = true;
                return;
            }
        }
        const moves = {[Qt.Key_Left]: -1, [Qt.Key_Backtab]: -1, [Qt.Key_Right]: 1, [Qt.Key_Tab]: 1,
                       [Qt.Key_Up]: -view.columns, [Qt.Key_Down]: view.columns};
        if (moves[event.key] !== undefined) {
            view.step(moves[event.key]);
        } else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
            const window = view.windows.find(item => item.id === view.selectedId);
            if (window) view.activate(window);
        } else {
            return;
        }
        event.accepted = true;
    }

    Loader {
        id: ownTaskbar
        active: !view.services?.taskbar
        source: Qt.resolvedUrl("TaskbarService.qml")
    }

    StableFlickable {
        id: flick
        anchors.fill: parent
        anchors.margins: view.gap
        clip: true
        contentWidth: width
        contentHeight: column.implicitHeight
        boundsBehavior: Flickable.StopAtBounds

        Column {
            id: column
            width: flick.width
            spacing: view.gap

            Text {
                objectName: "taskViewEmpty"
                width: parent.width
                visible: view.windows.length === 0
                text: I18n.t("taskview.empty")
                textFormat: Text.PlainText
                horizontalAlignment: Text.AlignHCenter
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
            }

            Repeater {
                model: view.groups

                Column {
                    id: section
                    required property var modelData
                    width: column.width
                    spacing: view.gap / 2

                    Text {
                        objectName: "taskViewWorkspace"
                        width: parent.width
                        text: section.modelData.scratch ? I18n.t("taskview.scratchpad")
                            : I18n.t("taskview.workspace", {name: Theme.plainText(section.modelData.name, 64)})
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.bodyFontSize
                    }

                    Flow {
                        width: parent.width
                        spacing: view.gap

                        Repeater {
                            model: section.modelData.windows

                            Rectangle {
                                id: tile
                                required property var modelData
                                // Not while the close button has the keyboard: only one thing is highlighted.
                                readonly property bool selected: view.selectedId === modelData.id
                                    && !view.hostCloseButton?.activeFocus
                                readonly property string title: Theme.plainText(modelData.title || modelData.appId, 256)
                                objectName: "taskViewWindow-" + modelData.id
                                width: view.tileWidth
                                height: view.tileHeight
                                radius: Theme.controlRadius
                                color: hover.hovered || selected ? Theme.controlFill(tile) : Theme.clear
                                border.width: 1
                                border.color: modelData.urgent ? Theme.warning
                                    : selected || modelData.active ? Theme.accent : Theme.panelOutline
                                // Only a keyboard choice scrolls; opening stays at the top.
                                onSelectedChanged: if (selected && view.chosenId === modelData.id) view.reveal(tile)

                                Accessible.role: Accessible.Button
                                Accessible.name: title
                                Accessible.onPressAction: view.activate(tile.modelData)

                                IconImage {
                                    anchors.top: parent.top
                                    anchors.topMargin: view.gap
                                    anchors.horizontalCenter: parent.horizontalCenter
                                    width: 40
                                    height: 40
                                    sourceSize: Qt.size(40, 40)
                                    fillMode: Image.PreserveAspectFit
                                    asynchronous: true
                                    source: view.taskbar?.icon({window: tile.modelData, application:
                                        Model.application(tile.modelData, view.taskbar.applications?.entries ?? [])}) ?? ""
                                }

                                Text {
                                    anchors.left: parent.left
                                    anchors.right: parent.right
                                    anchors.bottom: parent.bottom
                                    anchors.margins: view.gap
                                    text: tile.title
                                    textFormat: Text.PlainText
                                    horizontalAlignment: Text.AlignHCenter
                                    wrapMode: Text.Wrap
                                    maximumLineCount: 2
                                    elide: Text.ElideRight
                                    color: Theme.text
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.bodyFontSize
                                }

                                HoverHandler {
                                    id: hover
                                    cursorShape: Qt.PointingHandCursor
                                }
                                TapHandler {
                                    onTapped: view.activate(tile.modelData)
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
