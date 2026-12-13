pragma ComponentBehavior: Bound
import QtQuick
import qs.core as Core
import qs.ui
import "SpeedModel.js" as SpeedModel

Item {
    id: view

    required property var speedTest
    property string title: ""
    property string ifname: ""

    signal closeRequested()

    readonly property string phaseText: {
        switch (speedTest ? speedTest.state : "idle") {
        case "latency": return Core.I18n.t("network.speed_phase_latency");
        case "download": return Core.I18n.t("network.speed_phase_download");
        case "upload": return Core.I18n.t("network.speed_phase_upload");
        case "done": return Core.I18n.t("network.speed_phase_done");
        case "cancelled": return Core.I18n.t("network.speed_phase_cancelled");
        case "error": return Core.I18n.t(speedTest.errorKey || "network.speed_phase_error");
        default: return Core.I18n.t("network.speed_phase_idle");
        }
    }
    readonly property color phaseColor: {
        const state = speedTest ? speedTest.state : "idle";
        if (state === "error")
            return Core.Theme.warning;
        if (state === "latency" || state === "download" || state === "upload")
            return Core.Theme.accent;
        return Core.Theme.muted;
    }
    readonly property var server: speedTest ? speedTest.server : null

    implicitWidth: 880
    implicitHeight: content.implicitHeight + 2 * Core.Theme.spacing

    component Card: Rectangle {
        radius: Core.Theme.controlRadius
        color: Core.Theme.surfaceGlass
        border.width: Core.Theme.borderWidth
        border.color: Core.Theme.muted
    }

    component LatencyCard: Card {
        id: card
        required property string heading
        property var medianMs: null
        property var jitterMs: null

        readonly property string medianText: SpeedModel.formatMs(medianMs)
        readonly property string jitterText: SpeedModel.formatMs(jitterMs)

        implicitHeight: cardColumn.implicitHeight + 2 * Core.Theme.spacing

        Column {
            id: cardColumn
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.margins: Core.Theme.spacing
            spacing: Core.Theme.menuRowSpacing

            Text {
                width: parent.width
                text: Core.Theme.plainText(card.heading, 64)
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Core.Theme.muted
                font.family: Core.Theme.fontFamily
                font.pixelSize: Core.Theme.labelFontSize
                font.bold: true
                font.capitalization: Font.AllUppercase
            }

            Row {
                width: parent.width
                spacing: Core.Theme.spacing * 2

                Column {
                    width: (parent.width - parent.spacing) / 2
                    spacing: 2

                    Text {
                        width: parent.width
                        text: Core.I18n.t("network.speed_median")
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        color: Core.Theme.muted
                        font.family: Core.Theme.fontFamily
                        font.pixelSize: Core.Theme.labelFontSize
                    }
                    Text {
                        width: parent.width
                        text: card.medianText !== "" ? card.medianText : "—"
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        color: card.medianText !== "" ? Core.Theme.text : Core.Theme.muted
                        opacity: card.medianText !== "" ? 1 : Core.Theme.disabledControlOpacity
                        font.family: Core.Theme.fontFamily
                        font.pixelSize: Core.Theme.bodyFontSize + 3
                        font.bold: true
                    }
                }

                Column {
                    width: (parent.width - parent.spacing) / 2
                    spacing: 2

                    Text {
                        width: parent.width
                        text: Core.I18n.t("network.speed_jitter")
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        color: Core.Theme.muted
                        font.family: Core.Theme.fontFamily
                        font.pixelSize: Core.Theme.labelFontSize
                    }
                    Text {
                        width: parent.width
                        text: card.jitterText !== "" ? card.jitterText : "—"
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        color: card.jitterText !== "" ? Core.Theme.text : Core.Theme.muted
                        opacity: card.jitterText !== "" ? 1 : Core.Theme.disabledControlOpacity
                        font.family: Core.Theme.fontFamily
                        font.pixelSize: Core.Theme.bodyFontSize + 3
                        font.bold: true
                    }
                }
            }
        }
    }

    component SizeSection: Column {
        id: section
        required property string heading
        required property var rows

        spacing: Core.Theme.menuRowSpacing / 2

        Text {
            width: parent.width
            text: Core.Theme.plainText(section.heading, 48)
            textFormat: Text.PlainText
            elide: Text.ElideRight
            color: Core.Theme.accent
            font.family: Core.Theme.fontFamily
            font.pixelSize: Core.Theme.labelFontSize
            font.bold: true
            font.capitalization: Font.AllUppercase
        }

        Row {
            width: parent.width
            spacing: Core.Theme.menuRowSpacing

            Text {
                width: parent.width * 0.34
                text: Core.I18n.t("network.speed_col_size")
                textFormat: Text.PlainText
                elide: Text.ElideRight
                color: Core.Theme.muted
                font.family: Core.Theme.fontFamily
                font.pixelSize: Core.Theme.labelFontSize
            }
            Text {
                width: parent.width * 0.24
                text: Core.I18n.t("network.speed_col_requests")
                textFormat: Text.PlainText
                elide: Text.ElideRight
                horizontalAlignment: Text.AlignHCenter
                color: Core.Theme.muted
                font.family: Core.Theme.fontFamily
                font.pixelSize: Core.Theme.labelFontSize
            }
            Text {
                width: Math.max(0, parent.width - parent.width * 0.58 - 2 * parent.spacing)
                text: Core.I18n.t("network.speed_col_p90")
                textFormat: Text.PlainText
                elide: Text.ElideRight
                horizontalAlignment: Text.AlignRight
                color: Core.Theme.muted
                font.family: Core.Theme.fontFamily
                font.pixelSize: Core.Theme.labelFontSize
            }
        }

        Repeater {
            model: Array.isArray(section.rows) ? section.rows : []
            Row {
                required property var modelData
                readonly property string speedText: SpeedModel.formatMbps(modelData.p90)
                width: section.width
                spacing: Core.Theme.menuRowSpacing

                Text {
                    width: parent.width * 0.34
                    text: Core.Theme.plainText(modelData.label || "", 24)
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    color: Core.Theme.text
                    font.family: Core.Theme.fontFamily
                    font.pixelSize: Core.Theme.labelFontSize
                }
                Text {
                    width: parent.width * 0.24
                    text: String(modelData.count) + "/" + String(modelData.total)
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    horizontalAlignment: Text.AlignHCenter
                    color: Core.Theme.muted
                    font.family: Core.Theme.fontFamily
                    font.pixelSize: Core.Theme.labelFontSize
                }
                Text {
                    width: Math.max(0, parent.width - parent.width * 0.58 - 2 * parent.spacing)
                    text: speedText !== "" ? speedText : "—"
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    horizontalAlignment: Text.AlignRight
                    color: speedText !== "" ? Core.Theme.text : Core.Theme.muted
                    opacity: speedText !== "" ? 1 : Core.Theme.disabledControlOpacity
                    font.family: Core.Theme.fontFamily
                    font.pixelSize: Core.Theme.labelFontSize
                    font.bold: speedText !== ""
                }
            }
        }

        Text {
            width: parent.width
            visible: !Array.isArray(section.rows) || section.rows.length === 0
            text: "—"
            textFormat: Text.PlainText
            color: Core.Theme.muted
            opacity: Core.Theme.disabledControlOpacity
            font.family: Core.Theme.fontFamily
            font.pixelSize: Core.Theme.labelFontSize
        }
    }

    component InfoRow: Rectangle {
        id: info
        required property string label
        property string value: ""
        readonly property bool cardRow: Core.Theme.rowStyle === "card"
        readonly property int insetX: cardRow ? Core.Theme.menuRowSpacing : 0
        readonly property int insetY: cardRow ? Math.round(Core.Theme.menuRowSpacing / 2) : 0

        implicitHeight: Math.max(infoLabel.implicitHeight, infoValue.implicitHeight) + 2 * insetY
        radius: Core.Theme.controlRadius
        color: cardRow ? Core.Theme.panelBackground : Core.Theme.clear
        border.width: cardRow ? Core.Theme.borderWidth : 0
        border.color: Core.Theme.muted

        Text {
            id: infoLabel
            anchors.left: parent.left
            anchors.leftMargin: info.insetX
            anchors.verticalCenter: parent.verticalCenter
            width: Math.min(implicitWidth, Math.max(0, parent.width - 2 * info.insetX) * 0.42)
            text: Core.Theme.plainText(info.label, 48)
            textFormat: Text.PlainText
            elide: Text.ElideRight
            color: Core.Theme.muted
            font.family: Core.Theme.fontFamily
            font.pixelSize: Core.Theme.labelFontSize
        }
        Text {
            id: infoValue
            anchors.left: infoLabel.right
            anchors.leftMargin: Core.Theme.spacing
            anchors.right: parent.right
            anchors.rightMargin: info.insetX
            anchors.verticalCenter: parent.verticalCenter
            text: info.value !== "" ? Core.Theme.plainText(info.value, 96) : "—"
            textFormat: Text.PlainText
            elide: Text.ElideRight
            horizontalAlignment: Text.AlignRight
            color: info.value !== "" ? Core.Theme.text : Core.Theme.muted
            opacity: info.value !== "" ? 1 : Core.Theme.disabledControlOpacity
            font.family: Core.Theme.fontFamily
            font.pixelSize: Core.Theme.labelFontSize
        }
    }

    Column {
        id: content
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: Core.Theme.spacing
        spacing: Core.Theme.spacing * 1.5

        // Header: title, interface, phase text, and action buttons.
        Item {
            width: parent.width
            implicitHeight: Math.max(headerTitles.implicitHeight, headerActions.implicitHeight)

            Column {
                id: headerTitles
                anchors.left: parent.left
                anchors.right: headerActions.left
                anchors.rightMargin: Core.Theme.spacing
                anchors.verticalCenter: parent.verticalCenter
                spacing: 2

                Row {
                    width: parent.width
                    spacing: Core.Theme.spacing

                    Text {
                        id: titleHeading
                        text: Core.I18n.t("network.speed_title")
                        textFormat: Text.PlainText
                        color: Core.Theme.text
                        font.family: Core.Theme.fontFamily
                        font.pixelSize: Core.Theme.bodyFontSize + 5
                        font.bold: true
                    }
                    Text {
                        anchors.baseline: titleHeading.baseline
                        width: Math.max(0, parent.width - titleHeading.implicitWidth - parent.spacing)
                        text: {
                            const parts = [];
                            if (view.title)
                                parts.push(Core.Theme.plainText(view.title, 48));
                            if (view.ifname)
                                parts.push(Core.Theme.plainText(view.ifname, 24));
                            return parts.join(" · ");
                        }
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        color: Core.Theme.muted
                        font.family: Core.Theme.fontFamily
                        font.pixelSize: Core.Theme.bodyFontSize
                    }
                }

                Text {
                    width: parent.width
                    text: view.phaseText
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    color: view.phaseColor
                    font.family: Core.Theme.fontFamily
                    font.pixelSize: Core.Theme.labelFontSize
                }
            }

            Row {
                id: headerActions
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                spacing: Core.Theme.menuRowSpacing

                IconButton {
                    id: retryButton
                    label: Core.I18n.t("network.speed_retry")
                    interactive: Boolean(view.speedTest && view.speedTest.canStart && !view.speedTest.running)
                    highlighted: interactive
                    color: highlighted ? Core.Theme.accentGlass : Core.Theme.surfaceGlass
                    opacity: interactive ? 1 : Core.Theme.disabledControlOpacity
                    onClicked: if (view.speedTest) view.speedTest.start()
                }
                IconButton {
                    label: "×"
                    description: Core.I18n.t("common.close_window")
                    onClicked: view.closeRequested()
                }
            }
        }

        // Download & upload semicircular gauges.
        Grid {
            id: gaugesGrid
            width: parent.width
            columns: width >= 580 ? 2 : 1
            columnSpacing: Core.Theme.spacing * 1.5
            rowSpacing: Core.Theme.spacing

            readonly property real cardWidth: columns === 1 ? width : (width - columnSpacing) / 2

            Core.SpeedGauge {
                width: gaugesGrid.cardWidth
                title: Core.I18n.t("network.speed_download")
                valueMbps: view.speedTest ? view.speedTest.displayedDownloadMbps : null
                scaleMax: view.speedTest ? view.speedTest.downloadScaleMax : 100
                active: Boolean(view.speedTest && view.speedTest.state === "download")
                modeLabel: view.speedTest && view.speedTest.state === "download"
                    ? Core.I18n.t("network.speed_live")
                    : view.speedTest && view.speedTest.downloadMbps !== null
                        ? Core.I18n.t("network.speed_p90") : ""
            }

            Core.SpeedGauge {
                width: gaugesGrid.cardWidth
                title: Core.I18n.t("network.speed_upload")
                valueMbps: view.speedTest ? view.speedTest.displayedUploadMbps : null
                scaleMax: view.speedTest ? view.speedTest.uploadScaleMax : 100
                active: Boolean(view.speedTest && view.speedTest.state === "upload")
                modeLabel: view.speedTest && view.speedTest.state === "upload"
                    ? Core.I18n.t("network.speed_live")
                    : view.speedTest && view.speedTest.uploadMbps !== null
                        ? Core.I18n.t("network.speed_p90") : ""
            }
        }

        // Three latency cards (unloaded, during download, during upload; no packet loss).
        Grid {
            id: latencyGrid
            width: parent.width
            columns: width >= 640 ? 3 : 1
            columnSpacing: Core.Theme.spacing
            rowSpacing: Core.Theme.spacing

            readonly property real cardWidth: columns === 1 ? width : (width - 2 * columnSpacing) / 3

            LatencyCard {
                width: latencyGrid.cardWidth
                heading: Core.I18n.t("network.speed_latency")
                medianMs: view.speedTest ? view.speedTest.unloadedMedianMs : null
                jitterMs: view.speedTest ? view.speedTest.unloadedJitterMs : null
            }

            LatencyCard {
                width: latencyGrid.cardWidth
                heading: Core.I18n.t("network.speed_latency_download")
                medianMs: view.speedTest ? view.speedTest.downloadLatencyMedianMs : null
                jitterMs: view.speedTest ? view.speedTest.downloadLatencyJitterMs : null
            }

            LatencyCard {
                width: latencyGrid.cardWidth
                heading: Core.I18n.t("network.speed_latency_upload")
                medianMs: view.speedTest ? view.speedTest.uploadLatencyMedianMs : null
                jitterMs: view.speedTest ? view.speedTest.uploadLatencyJitterMs : null
            }
        }

        // Measurements by size table + Server info card.
        Grid {
            id: detailsGrid
            width: parent.width
            columns: width >= 720 ? 2 : 1
            columnSpacing: Core.Theme.spacing
            rowSpacing: Core.Theme.spacing

            readonly property real cardWidth: columns === 1 ? width : (width - columnSpacing) / 2

            Card {
                width: detailsGrid.cardWidth
                implicitHeight: tableColumn.implicitHeight + 2 * Core.Theme.spacing

                Column {
                    id: tableColumn
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: Core.Theme.spacing
                    spacing: Core.Theme.spacing

                    Text {
                        width: parent.width
                        text: Core.I18n.t("network.speed_by_size")
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        color: Core.Theme.muted
                        font.family: Core.Theme.fontFamily
                        font.pixelSize: Core.Theme.labelFontSize
                        font.bold: true
                        font.capitalization: Font.AllUppercase
                    }

                    Grid {
                        id: directionTables
                        width: parent.width
                        columns: width >= 360 ? 2 : 1
                        columnSpacing: Core.Theme.spacing * 1.5
                        rowSpacing: Core.Theme.spacing

                        readonly property real colWidth: columns === 1 ? width : (width - columnSpacing) / 2

                        SizeSection {
                            width: directionTables.colWidth
                            heading: Core.I18n.t("network.speed_download")
                            rows: view.speedTest ? view.speedTest.downloadTable : []
                        }

                        SizeSection {
                            width: directionTables.colWidth
                            heading: Core.I18n.t("network.speed_upload")
                            rows: view.speedTest ? view.speedTest.uploadTable : []
                        }
                    }

                    Text {
                        width: parent.width
                        visible: text !== ""
                        text: {
                            switch (view.speedTest?.rampNote) {
                            case "limit": return Core.I18n.t("network.speed_ramp_limit");
                            case "blocked": return Core.I18n.t("network.speed_ramp_blocked");
                            default: return "";
                            }
                        }
                        textFormat: Text.PlainText
                        wrapMode: Text.WordWrap
                        color: Core.Theme.muted
                        font.family: Core.Theme.fontFamily
                        font.pixelSize: Core.Theme.labelFontSize
                    }
                }
            }

            Card {
                width: detailsGrid.cardWidth
                implicitHeight: serverColumn.implicitHeight + 2 * Core.Theme.spacing

                Column {
                    id: serverColumn
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: Core.Theme.spacing
                    spacing: Core.Theme.menuRowSpacing

                    Text {
                        width: parent.width
                        text: Core.I18n.t("network.speed_server")
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        color: Core.Theme.muted
                        font.family: Core.Theme.fontFamily
                        font.pixelSize: Core.Theme.labelFontSize
                        font.bold: true
                        font.capitalization: Font.AllUppercase
                    }

                    InfoRow {
                        width: parent.width
                        label: Core.I18n.t("network.speed_location")
                        value: view.server?.colo || ""
                    }
                    InfoRow {
                        width: parent.width
                        label: Core.I18n.t("network.speed_network")
                        value: view.server?.asn ? "AS" + view.server.asn : ""
                    }
                    InfoRow {
                        width: parent.width
                        label: Core.I18n.t("network.speed_ip")
                        value: view.server?.clientIp || ""
                    }
                    InfoRow {
                        width: parent.width
                        label: Core.I18n.t("network.speed_protocol")
                        value: view.server?.httpProtocol ? "HTTP/" + view.server.httpProtocol : ""
                    }
                }
            }
        }
    }
}
