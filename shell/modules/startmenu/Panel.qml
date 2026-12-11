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
    readonly property string armedAction: power?.armedAction ?? ""
    readonly property bool confirming: armedAction === "logout" || armedAction === "poweroff"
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
    onConfirmingChanged: {
        powerIndex = -1;
        if (confirming)
            cancelButton?.forceActiveFocus();
        else
            search?.forceActiveFocus();
    }
    Component.onCompleted: if (confirming) cancelButton.forceActiveFocus()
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
        if (confirming) {
            // The popup may lack active keyboard focus when the backdrop forwards keys.
            if (confirmation.focus && confirmButton.focus)
                confirmButton.clicked();
            else if (confirmation.focus && cancelButton.focus)
                cancelButton.clicked();
        } else if (powerIndex < 0)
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
    Keys.forwardTo: [confirming ? confirmation : search]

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
            activeFocusOnPress: !panel.confirming
            clip: true
            selectByMouse: true
            color: Theme.text
            selectionColor: Theme.accent
            selectedTextColor: Theme.accentText
            font.family: "monospace"
            font.pixelSize: 12
            Accessible.name: I18n.t("startmenu.search")

            Keys.onEscapePressed: event => { if (!event.isAutoRepeat) panel.dismiss(); }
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

        Item {
            id: powerRow

            readonly property int spacing: 4
            readonly property real slotWidth: Math.max(0, (width - 2 * spacing) / 3)
            width: parent.width
            height: panel.rowHeight

            Row {
                anchors.fill: parent
                spacing: powerRow.spacing
                visible: !panel.confirming

                Repeater {
                    id: powerButtons

                    model: [
                        {action: "lock", label: I18n.t("startmenu.lock")},
                        {action: "logout", label: I18n.t("startmenu.logout")},
                        {action: "poweroff", label: I18n.t("startmenu.poweroff")}
                    ]

                    PowerButton {
                        required property int index
                        required property var modelData
                        interactive: !!panel.power?.can(modelData.action) && !panel.power.busy
                        border.width: panel.powerIndex === index ? 1 : 0
                        label: modelData.label
                        onClicked: {
                            if (!interactive || panel.confirming)
                                return;
                            const action = modelData.action;
                            if (action === "lock")
                                panel.power.execute(action);
                            else
                                panel.power.arm(action);
                        }
                    }
                }
            }

            FocusScope {
                id: confirmation

                anchors.fill: parent
                visible: panel.confirming

                function moveFocus(event: var): void {
                    if (!event.isAutoRepeat)
                        (focus && cancelButton.focus ? confirmButton : cancelButton).forceActiveFocus();
                }

                Keys.onTabPressed: event => moveFocus(event)
                Keys.onBacktabPressed: event => moveFocus(event)
                Keys.onReturnPressed: event => panel.activateSelection(event)
                Keys.onEnterPressed: event => panel.activateSelection(event)
                Keys.onEscapePressed: event => { if (!event.isAutoRepeat) cancelButton.clicked(); }

                Row {
                    anchors.fill: parent
                    spacing: powerRow.spacing

                    // Confirm occupies the Lock slot, away from both actions that open this row.
                    PowerButton {
                        id: confirmButton

                        label: I18n.t("startmenu.confirm")
                        interactive: !!panel.power?.can(panel.armedAction) && !panel.power.busy
                        urgent: true
                        Keys.enabled: false
                        border.width: confirmation.focus && focus ? 1 : 0
                        onClicked: if (interactive && panel.confirming) panel.power.execute(panel.armedAction)
                    }

                    Text {
                        width: powerRow.slotWidth
                        height: powerRow.height
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                        text: panel.armedAction === "logout" ? I18n.t("startmenu.confirm_logout")
                            : I18n.t("startmenu.confirm_poweroff")
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        color: Theme.warning
                        font: search.font
                    }

                    PowerButton {
                        id: cancelButton

                        label: I18n.t("startmenu.cancel")
                        Keys.enabled: false
                        border.width: confirmation.focus && focus ? 1 : 0
                        onClicked: if (panel.confirming) panel.power.cancel()
                    }
                }
            }
        }

        Text {
            width: parent.width
            height: Math.ceil(messageMetrics.height)
            text: panel.power?.message ?? ""
            textFormat: Text.PlainText
            elide: Text.ElideRight
            color: Theme.muted
            font: search.font
        }
    }

    FontMetrics { id: messageMetrics; font: search.font }

    component PowerButton: IconButton {
        width: powerRow.slotWidth
        height: powerRow.height
        activeFocusOnTab: false
        opacity: interactive ? 1 : 0.5
        clip: true
        compact: true
        contentColor: Theme.text
        border.color: Theme.accent
        radius: 0
    }
}
