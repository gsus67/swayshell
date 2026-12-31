pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui
import "../power" as Power

// Compact system menu: this computer, its settings, the task manager and the session actions.
FocusScope {
    id: panel

    required property var settings
    required property var screen
    required property var services
    property bool showingAbout: false
    readonly property var entries: [
        {id: "about", label: I18n.t("systemmenu.about")},
        {id: "settings", label: I18n.t("module.settings.name")},
        {id: "task-manager", label: I18n.t("startmenu.task_manager")}
    ]
    readonly property Item aboutPanel: aboutLoader.item as Item

    implicitWidth: showingAbout && aboutPanel ? aboutPanel.implicitWidth : Theme.powerPanelWidth
    implicitHeight: showingAbout && aboutPanel ? aboutPanel.implicitHeight
        : Theme.spacing + list.implicitHeight + session.implicitHeight

    function activate(id: string): void {
        if (id === "about") {
            showingAbout = true;
            // Only here: a Loader that keeps its source would also build the panel by itself.
            aboutLoader.setSource(Qt.resolvedUrl("../about/Panel.qml"), {
                settings: panel.settings, screen: panel.screen, services: panel.services,
                embedded: true, view: "system", ownsCloseButton: false
            });
        } else if (id === "settings")
            services.openStartPage("settings", screen?.name ?? "");
        else
            services.openTaskManager();
    }

    onShowingAboutChanged: if (!showingAbout) {
        aboutLoader.source = "";
        panel.forceActiveFocus();
    }
    Keys.forwardTo: showingAbout && aboutPanel ? [aboutPanel] : session.confirming ? [session] : []

    Column {
        id: list
        visible: !panel.showingAbout
        x: Theme.spacing
        y: Theme.spacing
        width: parent.width - 2 * Theme.spacing
        spacing: Theme.spacing

        Repeater {
            model: panel.entries
            IconButton {
                required property var modelData
                objectName: "systemmenu-" + modelData.id
                width: list.width
                // Settings is a page of Start: nothing to open while Start is off.
                visible: modelData.id !== "settings" || panel.services.startMenuEnabled === true
                label: modelData.label
                interactive: !session.confirming
                onClicked: if (interactive) panel.activate(modelData.id)
                Keys.onEnterPressed: event => { if (!event.isAutoRepeat) clicked(); }
            }
        }

        Rectangle {
            width: list.width
            height: 1
            color: Theme.muted
            opacity: 0.4
        }
    }

    // The same actions, availability and confirmation as the power module.
    Power.Panel {
        id: session
        objectName: "systemmenuSession"
        visible: !panel.showingAbout
        y: Theme.spacing + list.implicitHeight
        width: parent.width
        height: Math.max(0, panel.height - y)
        settings: panel.settings
        screen: panel.screen
        services: panel.services
    }

    Loader {
        id: aboutLoader
        objectName: "systemmenuAbout"
        anchors.fill: parent
        onLoaded: item.forceActiveFocus()
    }

    Connections {
        target: aboutLoader.item
        function onBackRequested(): void { panel.showingAbout = false; }
    }
}
