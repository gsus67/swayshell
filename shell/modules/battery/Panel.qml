pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import qs.core
import qs.ui
import "../../core/HardwareModel.js" as Hardware

Item {
    id: panel

    required property var settings
    required property var screen
    required property var services

    readonly property var monitor: services?.battery ?? null
    readonly property var profiles: services?.powerProfiles ?? null
    readonly property bool profilesAvailable: profiles?.available === true
    readonly property var profileOptions: Hardware.powerProfileItems([], "")
    readonly property var settingsWriter: services?.settingsWriter ?? null
    readonly property bool keepOpenOnSettingsChange: true
    property bool showPercent: settings?.["show-percent"] !== false
    property bool pendingShowPercent: false
    property string localMessageKey: ""
    readonly property string statusMessage: localMessageKey
        ? I18n.t(localMessageKey) : (profiles?.message ?? "")

    implicitWidth: Math.max(profileRow.implicitWidth, showPercentRow.implicitWidth, 22 * Theme.bodyFontSize)
        + 2 * Theme.spacing
    implicitHeight: Math.min(Theme.quickSettingsMaxHeight, contents.implicitHeight + 2 * Theme.spacing)

    onSettingsChanged: {
        if (!pendingShowPercent)
            showPercent = settings?.["show-percent"] !== false;
    }
    property var watched: null

    // The service listens for mode changes only while this panel is open.
    function watch(service): void {
        if (service === watched)
            return;
        watched?.unwatch();
        watched = service?.watch ? service : null;
        watched?.watch();
    }

    onProfilesChanged: {
        watch(profiles);
        if (profiles && profiles.refresh)
            profiles.refresh(true);
    }
    Component.onCompleted: {
        watch(profiles);
        if (profiles && profiles.refresh)
            profiles.refresh(true);
    }
    Component.onDestruction: watch(null)

    function batteryState(state): string {
        switch (state) {
        case "Charging": return I18n.t("battery.charging");
        case "Discharging": return I18n.t("battery.discharging");
        case "Not charging": return I18n.t("battery.not_charging");
        case "Full": return I18n.t("battery.full");
        default: return I18n.t("common.unknown");
        }
    }

    function toggleShowPercent(): void {
        if (!settingsWriter || settingsWriter.running)
            return;
        localMessageKey = "";
        const next = !showPercent;
        showPercent = next;
        pendingShowPercent = true;
        settingsWriter.saveModuleSetting("battery", "show-percent", next ? "true" : "false");
    }

    Connections {
        target: panel.settingsWriter
        ignoreUnknownSignals: true

        function onFinished(success: bool): void {
            if (!panel.pendingShowPercent)
                return;
            panel.pendingShowPercent = false;
            if (!success) {
                panel.showPercent = panel.settings?.["show-percent"] !== false;
                panel.localMessageKey = "settings.apply_failed";
            } else {
                panel.localMessageKey = "";
            }
        }
    }

    Column {
        id: contents
        anchors.fill: parent
        anchors.margins: Theme.spacing
        spacing: Math.round(Theme.spacing * 0.75)

        Repeater {
            model: panel.monitor ? panel.monitor.entries : []

            Column {
                id: batteryEntry
                required property var modelData
                readonly property bool plugged: modelData.plugged === true || modelData.charging === true
                    || modelData.status === "Charging" || modelData.status === "Not charging"
                    || modelData.status === "Full"
                readonly property bool critical: !plugged && Number(modelData.percent) < 15
                width: contents.width
                spacing: Math.round(Theme.spacing / 4)

                RowLayout {
                    width: parent.width
                    spacing: Theme.spacing

                    IconGlyph {
                        Layout.alignment: Qt.AlignVCenter
                        text: Icons.batteryIcon(Number(batteryEntry.modelData.percent) || 0,
                            batteryEntry.plugged, batteryEntry.modelData.status || "")
                        color: batteryEntry.critical ? Theme.critical : Theme.text
                    }

                    Text {
                        objectName: "batteryPercent"
                        Layout.alignment: Qt.AlignVCenter
                        text: Theme.plainText(String(batteryEntry.modelData.percent) + "%", 16)
                        textFormat: Text.PlainText
                        color: batteryEntry.critical ? Theme.critical : Theme.text
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.bodyFontSize
                        font.bold: true
                    }

                    Text {
                        objectName: "batteryStatus"
                        Layout.fillWidth: true
                        Layout.alignment: Qt.AlignVCenter
                        text: Theme.plainText(panel.batteryState(batteryEntry.modelData.status), 48)
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.bodyFontSize
                    }

                    Text {
                        objectName: "batteryName"
                        Layout.alignment: Qt.AlignVCenter
                        visible: panel.monitor && panel.monitor.entries.length > 1
                        text: Theme.plainText(String(batteryEntry.modelData.name || ""), 24)
                        textFormat: Text.PlainText
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.labelFontSize
                    }
                }

                ListRow {
                    objectName: "batteryTime"
                    width: parent.width
                    label: I18n.t("battery.time")
                    detail: String(batteryEntry.modelData.time || "—")
                }
            }
        }

        Column {
            id: profilesSection
            objectName: "powerProfilesSection"
            width: parent.width
            spacing: Math.round(Theme.spacing / 2)

            Text {
                width: parent.width
                text: I18n.t("battery.power_profile")
                textFormat: Text.PlainText
                elide: Text.ElideRight
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
                font.capitalization: Font.AllUppercase
            }

            RowLayout {
                id: profileRow
                width: parent.width
                spacing: Math.round(Theme.spacing / 2)

                Repeater {
                    model: panel.profileOptions

                    IconButton {
                        required property var modelData
                        readonly property var profile: panel.profilesAvailable
                            ? panel.profiles.profiles?.find(item => item.id === modelData.id) : null
                        objectName: "profile-" + modelData.id
                        Layout.fillWidth: true
                        icon: Icons.glyph(modelData.icon)
                        label: I18n.t(modelData.labelKey)
                        labelFontSize: Theme.labelFontSize
                        description: I18n.t(modelData.labelKey)
                        highlighted: profile?.active === true
                        interactive: enabled && !panel.profiles?.busy
                        enabled: profile?.available === true
                        // The profile in use is not unavailable for being the current one.
                        checkable: true
                        checked: highlighted
                        groupChoice: true
                        Accessible.role: Accessible.RadioButton
                        onClicked: if (interactive) panel.profiles.setProfile(modelData.id)
                    }
                }
            }

            Text {
                objectName: "powerProfilesUnavailable"
                width: parent.width
                // Hidden while the first reading is pending, so the panel does not jump.
                visible: !panel.profiles || panel.profiles.unavailable === true
                text: I18n.t("battery.profiles_unavailable")
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
            }
        }

        ListRow {
            id: showPercentRow
            objectName: "showPercentSwitch"
            visible: panel.monitor?.available === true || panel.monitor?.unreadable === true
            width: parent.width
            label: I18n.t("battery.show_percent")
            switchVisible: true
            switchChecked: panel.showPercent
            switchInteractive: !!panel.settingsWriter && !panel.settingsWriter.running
            unavailable: !switchInteractive
            onSwitchRequested: panel.toggleShowPercent()
        }

        Text {
            objectName: "batteryMessage"
            width: parent.width
            visible: text !== ""
            text: panel.statusMessage
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            color: Theme.warning
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
        }
    }
}
