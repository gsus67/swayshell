pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui

Item {
    id: panel
    required property var settings
    required property var screen
    required property var services
    readonly property var monitor: services.brightness
    implicitWidth: Theme.fieldWidth + 2 * Theme.spacing
    implicitHeight: contents.implicitHeight + 2 * Theme.spacing

    Column {
        id: contents
        anchors.fill: parent
        anchors.margins: Theme.spacing
        spacing: Math.round(Theme.spacing / 2)

        Text {
            width: parent.width
            text: I18n.t("brightness.title")
            textFormat: Text.PlainText
            elide: Text.ElideRight
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
            font.capitalization: Font.AllUppercase
            Accessible.role: Accessible.Heading
            Accessible.name: text
        }

        ThemedSlider {
            id: slider
            width: parent.width
            height: implicitHeight
            from: 1
            to: 100
            stepSize: 1
            live: false
            enabled: !!panel.monitor?.available && !!panel.monitor?.writable
            value: panel.monitor?.percent ?? from
            Accessible.name: I18n.t("quicksettings.brightness_accessible")

            function syncReading(): void {
                // Restore the binding to sysfs after a rejected or rounded write.
                value = Qt.binding(() => panel.monitor?.percent ?? slider.from);
            }

            function commit(): void {
                if (enabled && !panel.monitor.change(value))
                    syncReading();
            }

            onMoved: if (!pressed) commit()
            onPressedChanged: if (!pressed) commit()

            Connections {
                target: panel.monitor ?? null

                function onWritingChanged(): void {
                    if (!panel.monitor.writing && !slider.pressed)
                        slider.syncReading();
                }
            }
        }
    }
}
