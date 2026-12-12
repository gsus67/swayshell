pragma ComponentBehavior: Bound
import QtQuick
import qs.core

Grid {
    id: stats

    required property var connection
    readonly property alias measuring: measurements.measuring
    readonly property alias measurable: measurements.measurable

    columns: 2
    columnSpacing: Theme.spacing * 2
    rowSpacing: Theme.menuRowSpacing

    NetworkMeasurements {
        id: measurements
        monitoring: stats.visible
        connection: stats.connection
    }

    function measure() {
        measurements.measure();
    }

    function amount(value, rate) {
        if (value === null || value === undefined)
            return "";
        const units = ["B", "KiB", "MiB", "GiB", "TiB", "PiB"];
        let index = 0;
        while (value >= 1024 && index < units.length - 1) {
            value /= 1024;
            ++index;
        }
        return value.toLocaleString(Qt.locale(), "f", index ? 1 : 0) + " " + units[index] + (rate ? "/s" : "");
    }

    component Metric: Item {
        id: metric

        required property string labelKey
        property string value: ""
        width: (stats.width - stats.columnSpacing) / 2
        implicitHeight: Math.max(label.implicitHeight, reading.implicitHeight)
        opacity: value ? 1 : Theme.disabledControlOpacity

        Text {
            id: label
            anchors.left: parent.left
            anchors.right: reading.left
            anchors.rightMargin: Theme.menuRowSpacing
            anchors.verticalCenter: parent.verticalCenter
            text: I18n.t(metric.labelKey)
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
        }
        Text {
            id: reading
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            width: Math.min(implicitWidth, parent.width * 0.62)
            text: metric.value || "—"
            textFormat: Text.PlainText
            elide: Text.ElideRight
            horizontalAlignment: Text.AlignRight
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
        }
    }

    Metric {
        labelKey: "network.stat_ping"
        value: measurements.result?.latency != null ? measurements.result.latency.toLocaleString(Qt.locale(), "f", 1) + " ms" : ""
    }
    Metric {
        labelKey: "network.stat_loss"
        value: measurements.result ? measurements.result.loss.toLocaleString(Qt.locale(), "f", 0) + "%" : ""
    }
    Metric { labelKey: "network.stat_receiving"; value: stats.amount(measurements.sample?.rxRate, true) }
    Metric { labelKey: "network.stat_sending"; value: stats.amount(measurements.sample?.txRate, true) }
    Metric { labelKey: "network.stat_downloaded"; value: stats.amount(measurements.sample?.rx, false) }
    Metric { labelKey: "network.stat_uploaded"; value: stats.amount(measurements.sample?.tx, false) }
    Metric { labelKey: "network.stat_address"; value: measurements.address }
    Metric { labelKey: "network.active_gateway"; value: measurements.gateway }
}
