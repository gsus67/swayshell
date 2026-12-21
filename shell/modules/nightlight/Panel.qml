pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui

Item {
    id: panel
    required property var settings
    required property var screen
    required property var services
    readonly property var monitor: services.nightlight
    implicitWidth: Math.max(toggleRow.implicitWidth, temperatureRow.implicitWidth, 18 * Theme.bodyFontSize)
        + 2 * Theme.spacing
    implicitHeight: contents.implicitHeight + 2 * Theme.spacing
    // The tools are looked for when this panel opens, not at startup.
    Component.onCompleted: monitor?.check()

    Column {
        id: contents
        anchors.fill: parent
        anchors.margins: Theme.spacing
        spacing: Theme.spacing / 2

        ListRow {
            id: toggleRow
            width: parent.width
            label: I18n.t("module.nightlight.name")
            icon: Icons.glyph("nightlight")
            switchVisible: true
            switchChecked: !!panel.monitor?.active
            switchInteractive: !!panel.monitor?.available
            unavailable: !switchInteractive
            onSwitchRequested: panel.monitor.toggle()
        }

        ListRow {
            id: temperatureRow
            width: parent.width
            label: I18n.t("common.temperature")
            detail: Math.round(temperature.from + temperature.position * (temperature.to - temperature.from)) + " K"
        }

        ThemedSlider {
            id: temperature
            objectName: "nightlightTemperature"
            width: parent.width
            from: 2500
            to: 6500
            stepSize: 1
            value: panel.monitor?.targetTemperature ?? panel.settings.temperature ?? 4500
            live: false
            enabled: !!panel.monitor?.available
            Accessible.name: I18n.t("common.temperature")

            function apply(): void {
                if (enabled && value !== panel.monitor.targetTemperature)
                    panel.monitor.setTemperature(value);
            }

            onPressedChanged: if (!pressed) apply()
            onMoved: if (!pressed) apply()
        }
    }
}
