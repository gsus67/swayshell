pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core
import qs.ui

Rectangle {
    id: panel

    required property var settings
    required property var screen
    required property var services

    readonly property var matches: apps.matching(search.text)
    readonly property int inset: 8
    readonly property int rowHeight: 28
    readonly property var power: services?.power
    readonly property string statusMessage: apps.loading ? I18n.t("startmenu.loading")
        : apps.failed ? I18n.t("startmenu.load_failed")
        : apps.entries.length === 0 ? I18n.t("startmenu.empty")
        : I18n.t("startmenu.no_results")
    property bool closing: false
    property bool launchFailed: false
    property int powerIndex: -1

    implicitWidth: Math.min(360, screen?.width ?? 360)
    implicitHeight: Math.min(2 * inset + searchBox.height + 6 + 9 * rowHeight
        + powerControls.implicitHeight + 6, screen?.height ?? 360)
    color: Theme.panelBackground
    border.color: Theme.muted
    border.width: 1
    Component.onDestruction: if (power?.armedAction) power.cancel()

    function launch(index: int): void {
        if (closing || apps.launchPending || index < 0 || index >= matches.length)
            return;
        launchFailed = false;
        apps.launch(matches[index]);
    }

    function stepPower(direction: int): void {
        // The backdrop retains keyboard focus on Sway. Keep the selection in
        // the panel so forwarded Tab and Enter events work in the popup.
        let index = powerIndex < 0 && direction < 0 ? powerButtons.count : powerIndex;
        for (index += direction; index >= 0 && index < powerButtons.count; index += direction) {
            if (powerButtons.itemAt(index)?.interactive) {
                powerIndex = index;
                return;
            }
        }
        powerIndex = -1;
    }

    function activateSelection(event: var): void {
        if (event.isAutoRepeat)
            return;
        if (powerIndex < 0)
            launch(results.currentIndex);
        else
            powerButtons.itemAt(powerIndex)?.clicked();
    }

    function dismiss(): void {
        closing = true;
        // Close the backing popup through its normal close path so PanelHost
        // performs dismissal and retains its visibility binding.
        panel.Window.window?.close();
    }

    // The overlay receives keyboard events on Sway and forwards them here.
    Keys.forwardTo: [search]

    Apps {
        id: apps
        onLaunchFinished: success => {
            if (success)
                panel.dismiss();
            else {
                panel.launchFailed = true;
                console.warn(I18n.t("startmenu.launch_failed"));
            }
        }
    }

    Rectangle {
        id: searchBox

        anchors.top: parent.top
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.margins: panel.inset
        height: 32
        color: "transparent"
        border.color: Theme.muted
        border.width: 1

        Text {
            anchors.fill: search
            verticalAlignment: Text.AlignVCenter
            visible: search.text.length === 0
            text: I18n.t("startmenu.search")
            textFormat: Text.PlainText
            color: Theme.muted
            font: search.font
        }

        TextInput {
            id: search

            anchors.fill: parent
            anchors.leftMargin: panel.inset
            anchors.rightMargin: panel.inset
            verticalAlignment: TextInput.AlignVCenter
            focus: true
            clip: true
            selectByMouse: true
            color: Theme.text
            selectionColor: Theme.accent
            selectedTextColor: Theme.accentText
            font.family: "monospace"
            font.pixelSize: 12
            Accessible.name: I18n.t("startmenu.search")

            Keys.onEscapePressed: panel.dismiss()
            Keys.onDownPressed: {
                panel.powerIndex = -1;
                results.incrementCurrentIndex();
            }
            Keys.onUpPressed: {
                panel.powerIndex = -1;
                results.decrementCurrentIndex();
            }
            Keys.onTabPressed: panel.stepPower(1)
            Keys.onBacktabPressed: panel.stepPower(-1)
            Keys.onReturnPressed: event => panel.activateSelection(event)
            Keys.onEnterPressed: event => panel.activateSelection(event)
            onTextEdited: panel.powerIndex = -1
        }
    }

    ListView {
        id: results

        anchors.top: searchBox.bottom
        anchors.topMargin: 6
        anchors.left: parent.left
        anchors.leftMargin: panel.inset
        anchors.right: parent.right
        anchors.rightMargin: panel.inset
        anchors.bottom: powerControls.top
        anchors.bottomMargin: 6
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        model: panel.matches
        onModelChanged: {
            currentIndex = panel.matches.length > 0 ? 0 : -1;
            positionViewAtBeginning();
        }

        delegate: Rectangle {
            id: row

            required property int index
            required property var modelData
            width: results.width
            height: panel.rowHeight
            color: (panel.powerIndex < 0 && results.currentIndex === index) || click.containsMouse
                ? Theme.surface : "transparent"
            Accessible.role: Accessible.Button
            Accessible.name: modelData.name
            Accessible.onPressAction: panel.launch(index)

            Text {
                anchors.fill: parent
                anchors.leftMargin: panel.inset
                anchors.rightMargin: panel.inset
                verticalAlignment: Text.AlignVCenter
                text: row.modelData.name
                textFormat: Text.PlainText
                elide: Text.ElideRight
                color: Theme.text
                font: search.font
            }

            MouseArea {
                id: click
                anchors.fill: parent
                hoverEnabled: true
                onClicked: panel.launch(row.index)
            }
        }

        Text {
            anchors.top: parent.top
            anchors.left: parent.left
            anchors.margins: panel.inset
            visible: results.count === 0
            text: panel.statusMessage
            textFormat: Text.PlainText
            color: Theme.muted
            font: search.font
        }
    }

    Column {
        id: powerControls

        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        anchors.margins: panel.inset
        spacing: 4

        Text {
            visible: panel.launchFailed
            width: parent.width
            wrapMode: Text.WordWrap
            text: I18n.t("startmenu.launch_failed")
            textFormat: Text.PlainText
            color: Theme.warning
            font: search.font
        }

        Row {
            spacing: 4

            Repeater {
                id: powerButtons

                model: [
                    {action: "lock", label: I18n.t("startmenu.lock")},
                    {action: "logout", label: I18n.t("startmenu.logout")},
                    {action: "poweroff", label: I18n.t("startmenu.poweroff")}
                ]

                IconButton {
                    required property int index
                    required property var modelData
                    interactive: !!panel.power?.can(modelData.action) && !panel.power.busy
                    opacity: interactive ? 1 : 0.5
                    compact: true
                    contentColor: Theme.text
                    border.width: panel.powerIndex === index ? 1 : 0
                    border.color: Theme.accent
                    height: panel.rowHeight
                    radius: 0
                    label: modelData.label
                    urgent: panel.power?.armedAction === modelData.action
                    onClicked: {
                        if (!interactive)
                            return;
                        const action = modelData.action;
                        if (action !== "lock" && panel.power.armedAction !== action)
                            panel.power.arm(action);
                        else
                            panel.power.execute(action);
                    }
                }
            }
        }

        Text {
            visible: text.length > 0
            width: parent.width
            text: panel.power?.armedAction === "logout" ? I18n.t("startmenu.confirm_logout")
                : panel.power?.armedAction === "poweroff" ? I18n.t("startmenu.confirm_poweroff")
                : (panel.power?.message ?? "")
            textFormat: Text.PlainText
            elide: Text.ElideRight
            color: Theme.muted
            font: search.font
        }
    }
}
