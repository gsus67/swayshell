pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui

Column {
    id: details

    required property var network
    required property string deviceType
    spacing: Theme.spacing / 2

    Repeater {
        model: (details.network.connectionDetails ?? []).filter(device => device.type === details.deviceType)

        delegate: Column {
            id: connection
            required property var modelData
            width: details.width

            ListRow {
                width: parent.width
                icon: Icons.glyph(details.deviceType === "wifi" ? "wifi-high" : "ethernet")
                label: connection.modelData.connection === "--" ? connection.modelData.name
                    : connection.modelData.connection
                detail: I18n.t("common.connected")
            }

            Repeater {
                model: ["address", "gateway", "dns"].filter(field => connection.modelData[field].length > 0)

                ListRow {
                    required property string modelData
                    width: connection.width
                    label: I18n.t("network.active_" + modelData)
                    contextLabel: Theme.plainText(connection.modelData[modelData].join(", "), 256)
                    height: Theme.menuDetailHeight
                }
            }
        }
    }
}
