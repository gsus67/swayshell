pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import qs.core
import qs.ui

Item {
    id: panel
    required property var settings
    required property var screen
    required property var services
    readonly property var power: services.power
    readonly property string armedAction: power?.armedAction ?? ""
    readonly property bool confirming: armedAction !== ""
    readonly property var actions: [
        {id: "lock", label: I18n.t("power.lock")},
        {id: "suspend", label: I18n.t("power.suspend")},
        {id: "hibernate", label: I18n.t("power.hibernate")},
        {id: "reboot", label: I18n.t("power.reboot")},
        {id: "poweroff", label: I18n.t("power.poweroff")},
        {id: "logout", label: I18n.t("power.logout")}
    ]
    Component.onCompleted: power?.refreshHibernate()
    Component.onDestruction: if (confirming) power.cancel()
    onConfirmingChanged: if (!confirming) panel.forceActiveFocus()
    implicitWidth: Theme.powerPanelWidth
    implicitHeight: Math.min(520, contents.implicitHeight + 2 * Theme.spacing)

    Keys.forwardTo: confirming ? [confirmation.focusedButton] : []
    Keys.onEscapePressed: event => {
        event.accepted = panel.confirming;
        if (event.accepted && !event.isAutoRepeat)
            panel.power.cancel();
    }

    Flickable {
        anchors.fill: parent
        anchors.margins: Theme.spacing
        clip: true
        contentHeight: contents.implicitHeight
        boundsBehavior: Flickable.StopAtBounds

        ScrollBar.vertical: ThemedScrollBar { id: scrollBar }

        Column {
            id: contents
            width: parent.width - scrollBar.gutterWidth
            spacing: Theme.spacing
            Repeater {
                model: panel.actions.filter(action => action.id !== "hibernate" || panel.power?.can("hibernate"))
                IconButton {
                    id: actionButton
                    required property var modelData
                    width: contents.width
                    label: modelData.label
                    interactive: !panel.confirming && !!panel.power?.can(modelData.id) && !panel.power.busy
                    opacity: modelData.id === "lock" && panel.power?.lockReason ? Theme.disabledControlOpacity : 1
                    onClicked: {
                        if (!interactive)
                            return;
                        if (panel.power.needsConfirmation(modelData.id))
                            panel.power.arm(modelData.id);
                        else
                            panel.power.execute(modelData.id);
                    }
                    function activate(event: var): void {
                        if (!event.isAutoRepeat && !confirmation.settling)
                            actionButton.clicked();
                    }
                    Keys.onReturnPressed: event => activate(event)
                    Keys.onEnterPressed: event => activate(event)
                    Keys.onSpacePressed: event => activate(event)
                }
            }
            ListRow {
                width: parent.width
                label: panel.confirming ? I18n.t("power.confirm", {
                    action: panel.actions.find(entry => entry.id === panel.armedAction)?.label ?? ""
                }) : (panel.power?.message || I18n.t(panel.power?.lockReason ?? ""))
            }
            Item {
                width: parent.width
                // Reserve the footer so opening the prompt leaves all action rows in place.
                height: Theme.rowHeight
                ConfirmationButtons {
                    id: confirmation
                    anchors.right: parent.right
                    active: panel.confirming
                    canConfirm: panel.confirming && panel.power.can(panel.armedAction) && !panel.power.busy
                    onCanceled: panel.power.cancel()
                    onConfirmed: panel.power.execute(panel.armedAction)
                }
            }
        }
    }
}
