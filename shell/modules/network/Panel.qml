pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui

Item {
    id: panel
    required property var settings
    required property var screen
    required property var services
    readonly property var network: services.network
    implicitWidth: 380
    implicitHeight: Math.min(540, contents.implicitHeight + 2 * Theme.spacing)

    Flickable {
        anchors.fill: parent
        anchors.margins: Theme.spacing
        clip: true
        contentHeight: contents.implicitHeight
        boundsBehavior: Flickable.StopAtBounds

        Column {
            id: contents
            width: parent.width
            spacing: Theme.spacing

            ListRow { width: parent.width; label: "NetworkManager"; detail: panel.network.status }
            Repeater {
                model: panel.network.devices
                ListRow {
                    required property var modelData
                    width: contents.width
                    label: Theme.plainText(modelData.name, 48)
                    detail: Theme.plainText(modelData.connection + " · " + modelData.state, 64)
                }
            }
            IconButton {
                width: parent.width
                visible: panel.network.hasWifi
                label: panel.network.wifiEnabled ? "Desactivar Wi-Fi" : "Activar Wi-Fi"
                icon: Icons.glyph(panel.network.wifiEnabled ? "wifi-high" : "wifi-off")
                interactive: panel.network.available && !panel.network.busy
                onClicked: panel.network.setWifi(!panel.network.wifiEnabled)
            }
            IconButton {
                width: parent.width
                visible: panel.network.hasWifi
                label: panel.network.busy ? "Consultando…" : "Buscar redes / refrescar"
                interactive: !panel.network.busy
                onClicked: panel.network.refresh(true)
            }
            Text {
                width: parent.width
                text: Theme.plainText(panel.network.error, 256)
                visible: text !== ""
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.warning
                font.family: Theme.fontFamily
            }
            ListRow { width: parent.width; visible: panel.network.devicesKnown && !panel.network.hasWifi; label: "Sin Wi-Fi"; icon: Icons.glyph("wifi-unavailable") }
            ListRow { width: parent.width; visible: panel.network.hasWifi; label: "Redes Wi-Fi"; detail: "Señal · seguridad" }
            Repeater {
                model: panel.network.hasWifi ? panel.network.networks : []
                ListRow {
                    required property var modelData
                    width: contents.width
                    label: Theme.plainText(modelData.ssid, 48)
                    detail: modelData.signal + "% " + (modelData.secured ? "" : "Abierta")
                    icon: Icons.glyph(modelData.active ? "active"
                        : modelData.signal < 34 ? "wifi-low" : modelData.signal < 67 ? "wifi-medium" : "wifi-high")
                    detailIcon: modelData.secured ? Icons.glyph("locked") : ""
                }
            }
            ListRow { width: parent.width; visible: panel.network.hasWifi; label: "Conectar perfil guardado" }
            Repeater {
                model: panel.network.hasWifi ? panel.network.profiles : []
                IconButton {
                    required property var modelData
                    width: contents.width
                    label: Theme.plainText(modelData.name, 48)
                    interactive: panel.network.available && panel.network.wifiEnabled && !panel.network.busy
                    onClicked: panel.network.connectProfile(modelData.uuid)
                }
            }
            Text {
                width: parent.width
                visible: panel.network.hasWifi
                text: "Solo perfiles guardados. Configura redes nuevas o sus contraseñas fuera de la barra. No se solicitan ni guardan claves aquí."
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.muted
                font.family: Theme.fontFamily
            }
        }
    }
}
