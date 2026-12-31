pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import qs.core
import qs.ui
import "../../core/SettingsModel.js" as Model

// The settings module is retired from the bar, so nothing opens this file as a panel of its own: Start loads it
// as its Settings page (embedded), where the module list and the time zone are Start's own pages.
FocusScope {
    id: panel

    required property var settings
    required property var screen
    required property var services

    // Inside another panel: the module list and the time zone live there, and Back asks the owner to go back.
    property bool embedded: false
    signal backRequested()

    property string page: embedded ? "screen" : "modules"
    // Set by PanelHost while the closed panel animates out, or by the panel that embeds this one.
    property bool leaving: false

    implicitWidth: Math.min(Theme.menuWideWidth, screen ? screen.width - 2 * Theme.spacing : Theme.menuWideWidth)
    implicitHeight: Math.min(Theme.menuFallbackHeight, screen ? screen.height * Theme.menuMaxHeightRatio : Theme.menuFallbackHeight)

    Component.onCompleted: snapshot.reload()
    Keys.onEscapePressed: event => {
        if (panel.embedded && !event.isAutoRepeat)
            panel.backRequested();
        event.accepted = panel.embedded;
    }
    // Page Up and Page Down move the Screen page wherever the focus is in Settings, the tabs included.
    Keys.onPressed: event => {
        const step = event.key === Qt.Key_PageDown ? 1 : event.key === Qt.Key_PageUp ? -1 : 0;
        if (step === 0 || panel.page !== "screen")
            return;
        screenLoader.item?.turnPage(step);
        event.accepted = true;
    }

    ConfigurationService {
        id: snapshot
        writer: panel.services?.settingsWriter ?? null
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: Theme.spacing
        spacing: Theme.spacing

        Flow {
            Layout.fillWidth: true
            spacing: Theme.menuRowSpacing

            // Embedded in Start, whose Modules and Update → Time zone pages already do these two.
            Tab { key: "modules"; label: I18n.t("settings.modules"); visible: !panel.embedded }
            Tab { key: "screen"; label: I18n.t("settings.screen") }
            Tab { key: "timezone"; label: I18n.t("startmenu.timezone"); visible: !panel.embedded }
            Tab { key: "sway"; label: I18n.t("settings.sway") }
        }

        Item {
            Layout.fillWidth: true
            Layout.fillHeight: true

            ListView {
                anchors.fill: parent
                visible: panel.page === "modules"
                model: snapshot.data?.modules ?? []
                clip: true
                boundsBehavior: Flickable.StopAtBounds

                ScrollBar.vertical: ThemedScrollBar { id: modulesScrollBar }

                delegate: ListRow {
                    id: entry
                    required property var modelData
                    readonly property string moduleId: modelData.id
                    readonly property bool configurable: typeof modelData.enabled === "boolean"
                    width: ListView.view.width - modulesScrollBar.gutterWidth
                    height: Theme.menuRowHeight
                    label: (modelData.name ?? moduleId) + (modelData.external ? I18n.t("cli.module_external") : "")
                    contextLabel: modelData.status === "missing"
                        ? modelData.reason + ": " + (modelData.missing ?? []).join(", ")
                        : modelData.status === "error" ? modelData.reason : moduleId
                    switchVisible: configurable
                    switchChecked: snapshot.checked(modelData)
                    switchInteractive: snapshot.canToggle(modelData)
                    unavailable: !switchInteractive
                    onSwitchRequested: snapshot.toggle(modelData)
                }
            }

            Loader {
                id: screenLoader
                anchors.fill: parent
                active: panel.page === "screen"
                sourceComponent: screenPage
            }

            Loader {
                anchors.fill: parent
                active: panel.page === "timezone"
                sourceComponent: zonesPage
            }

            Loader {
                anchors.fill: parent
                active: panel.page === "sway"
                sourceComponent: SwayPage { watched: !panel.leaving }
            }
        }

        Notice {
            Layout.fillWidth: true
            text: I18n.t(snapshot.moduleMessage)
        }
        RowLayout {
            visible: snapshot.changes.length > 0
            IconButton {
                label: I18n.t("settings.discard")
                interactive: snapshot.canDiscard
                onClicked: snapshot.discard()
            }
            IconButton {
                label: I18n.t("settings.apply")
                interactive: snapshot.canApply
                highlighted: interactive
                onClicked: snapshot.apply()
            }
        }
    }

    component Tab: IconButton {
        required property string key
        objectName: "settingsTab-" + key
        highlighted: panel.page === key
        onClicked: panel.page = key
    }

    component Notice: Text {
        visible: text !== ""
        textFormat: Text.PlainText
        wrapMode: Text.WordWrap
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.bodyFontSize
    }

    Component {
        id: screenPage

        // A large text size or a low screen leave controls outside: the page scrolls.
        Flickable {
            id: scroll
            objectName: "settingsScreenScroll"
            clip: true
            // The room of the bar is always kept: the wrapped height never depends on whether it shows.
            contentWidth: width - screenScrollBar.implicitWidth - Theme.menuRowSpacing
            contentHeight: page.implicitHeight
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ThemedScrollBar { id: screenScrollBar }

            // The focused control is brought into view.
            readonly property Item focusedItem: scroll.Window.activeFocusItem
            onFocusedItemChanged: reveal(focusedItem)
            onContentHeightChanged: reveal(focusedItem)
            onHeightChanged: reveal(focusedItem)

            function moveTo(y: real): void {
                contentY = Math.max(0, Math.min(contentHeight - height, y));
            }
            // The text below the last button is read with Page Up and Page Down.
            function turnPage(step: int): void {
                moveTo(contentY + step * height * 0.8);
            }
            // A control comes with the line above that describes it (its `heading`), as far as both fit.
            function reveal(item: var): void {
                let block = item;
                while (block && block.parent !== page)
                    block = block.parent;
                if (!block)
                    return;
                const top = item.mapToItem(page, 0, 0).y;
                const lowest = top + item.height - height;
                const from = block.heading?.visible ? block.heading.y : top;
                moveTo(Math.min(top, Math.max(from, lowest), Math.max(contentY, lowest)));
            }

            ColumnLayout {
                id: page
                width: scroll.contentWidth
                readonly property int current: snapshot.data?.idle?.screenOff ?? 10
                spacing: Theme.spacing

                // The monitors themselves (layout, resolution, brightness) are set in the Displays panel.
                // The line above the button also keeps it from reading as one more tab.
                Notice {
                    id: displaysNote
                    objectName: "settingsDisplaysNote"
                    Layout.fillWidth: true
                    visible: !!panel.services?.displayEnabled
                    text: I18n.t("settings.displays_note")
                }
                IconButton {
                    readonly property Item heading: displaysNote
                    objectName: "settingsDisplays"
                    visible: !!panel.services?.displayEnabled
                    label: I18n.t("settings.open_displays")
                    onClicked: panel.services.openModule("display", panel.screen?.name ?? "")
                }
                Notice {
                    id: screenOffTitle
                    objectName: "settingsScreenOffTitle"
                    Layout.fillWidth: true
                    text: I18n.t("settings.screen_off")
                }
                Flow {
                    readonly property Item heading: screenOffTitle
                    Layout.fillWidth: true
                    spacing: Theme.menuRowSpacing

                    Repeater {
                        model: [0, 1, 5, 10, 15, 30]

                        delegate: IconButton {
                            required property var modelData
                            readonly property int minutes: modelData
                            objectName: "settingsScreenOff-" + minutes
                            width: Math.max(implicitWidth, Theme.menuRowHeight * 2)
                            label: minutes === 0 ? I18n.t("settings.screen_off_never")
                                : I18n.t("settings.screen_off_min", {minutes: minutes})
                            highlighted: page.current === minutes
                            checkable: true
                            checked: highlighted
                            groupChoice: true
                            interactive: !snapshot.busy && !!snapshot.writer && !snapshot.failed
                            onClicked: if (interactive)
                                snapshot.writer.saveSetting("screen-off", minutes === 0 ? "never" : String(minutes))
                        }
                    }
                }
                Notice {
                    Layout.fillWidth: true
                    text: I18n.t("settings.screen_off_note")
                }
                Notice {
                    id: textSizeTitle
                    objectName: "settingsTextSizeTitle"
                    Layout.fillWidth: true
                    text: I18n.t("settings.text_size")
                }
                Flow {
                    readonly property Item heading: textSizeTitle
                    Layout.fillWidth: true
                    spacing: Theme.menuRowSpacing

                    Repeater {
                        model: [100, 115, 130, 150]

                        delegate: IconButton {
                            required property var modelData
                            readonly property int percent: modelData
                            objectName: "settingsTextSize-" + percent
                            width: Math.max(implicitWidth, Theme.menuRowHeight * 2)
                            label: I18n.t(percent === 100 ? "settings.text_size_default" : "settings.text_size_percent",
                                {percent: percent})
                            highlighted: (snapshot.data?.textScale ?? 100) === percent
                            checkable: true
                            checked: highlighted
                            groupChoice: true
                            interactive: !snapshot.busy && !!snapshot.writer && !snapshot.failed
                            onClicked: if (interactive)
                                snapshot.writer.save("textScale", String(percent))
                        }
                    }
                }
                Notice {
                    Layout.fillWidth: true
                    text: I18n.t("settings.text_size_note")
                }
            }
        }
    }

    Component {
        id: zonesPage

        ColumnLayout {
            id: zonePage
            property string query: ""
            property string selected: ""
            property string launchMessage: ""
            readonly property var zones: maintenance.data.zones ?? []
            readonly property var matches: Model.matchingZones(zones, query)
            readonly property bool canLaunch: (maintenance.data.terminal ?? false)
                && !maintenance.launching && !snapshot.busy && snapshot.changes.length === 0
            spacing: Theme.spacing

            MaintenanceService {
                id: maintenance
                onLaunchFinished: success => {
                    if (success)
                        panel.Window.window?.close();
                    else
                        zonePage.launchMessage = "startmenu.terminal_failed";
                }
            }
            ThemedField {
                Layout.fillWidth: true
                placeholder: I18n.t("startmenu.search_zones")
                text: zonePage.query
                onEdited: value => {
                    zonePage.query = value;
                    zonePage.selected = "";
                }
            }
            ListView {
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                model: zonePage.matches

                ScrollBar.vertical: ThemedScrollBar { id: zonesScrollBar }

                delegate: IconButton {
                    required property string modelData
                    width: ListView.view.width - zonesScrollBar.gutterWidth
                    label: modelData
                    highlighted: zonePage.selected === modelData
                    onClicked: zonePage.selected = modelData
                }
            }
            Notice {
                Layout.fillWidth: true
                text: I18n.t(maintenance.loading ? "startmenu.maintenance_loading"
                    : zonePage.zones.length === 0 ? "startmenu.zones_unavailable"
                    : !maintenance.data.terminal ? "startmenu.terminal_missing"
                    : snapshot.changes.length > 0 ? "settings.save_before_zone"
                    : zonePage.launchMessage || (zonePage.matches.length === 0 ? "settings.no_zones" : ""))
            }
            IconButton {
                label: I18n.t("settings.change_zone")
                interactive: zonePage.canLaunch && zonePage.matches.includes(zonePage.selected)
                highlighted: interactive
                onClicked: if (interactive) {
                    zonePage.launchMessage = "";
                    maintenance.run("timezone", zonePage.selected);
                }
            }
        }
    }
}
