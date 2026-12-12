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

    component Metric: Item {
        id: metric

        required property string labelKey
        property string value: ""
        width: (stats.width - stats.columnSpacing) / 2
        implicitHeight: Math.max(label.implicitHeight, reading.implicitHeight)
        opacity: metric.value !== "" ? 1 : Theme.disabledControlOpacity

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
            text: metric.value !== "" ? metric.value : "—"
            textFormat: Text.PlainText
            elide: Text.ElideRight
            horizontalAlignment: Text.AlignRight
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
        }
    }

    Metric { labelKey: "network.stat_ping"; value: measurements.pingText }
    Metric { labelKey: "network.stat_loss"; value: measurements.lossText }
    Metric { labelKey: "network.stat_receiving"; value: measurements.receivingText }
    Metric { labelKey: "network.stat_sending"; value: measurements.sendingText }
    Metric { labelKey: "network.stat_downloaded"; value: measurements.downloadedText }
    Metric { labelKey: "network.stat_uploaded"; value: measurements.uploadedText }
    Metric { labelKey: "network.stat_address"; value: measurements.address }
    Metric { labelKey: "network.active_gateway"; value: measurements.gateway }
    Metric { labelKey: "network.stat_download_speed"; value: measurements.downloadSpeedText }
    Metric { labelKey: "network.stat_upload_speed"; value: measurements.uploadSpeedText }
}
