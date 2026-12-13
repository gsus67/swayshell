pragma ComponentBehavior: Bound
import QtQuick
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
        case "latency": return I18n.t("network.speed_phase_latency");
        case "download": return I18n.t("network.speed_phase_download");
        case "upload": return I18n.t("network.speed_phase_upload");
        case "done": return I18n.t("network.speed_phase_done");
        case "cancelled": return I18n.t("network.speed_phase_cancelled");
        case "error": return I18n.t(speedTest.errorKey || "network.speed_phase_error");
        default: return I18n.t("network.speed_phase_idle");
        }
    }
    readonly property color phaseColor: {
        const state = speedTest ? speedTest.state : "idle";
        if (state === "error")
            return Theme.warning;
        if (state === "latency" || state === "download" || state === "upload")
            return Theme.accent;
        return Theme.muted;
    }
    readonly property var server: speedTest ? speedTest.server : null

    implicitWidth: 880
    implicitHeight: content.implicitHeight + 2 * Theme.spacing

    component Card: Rectangle {
        radius: Theme.controlRadius
        color: Theme.surface
        border.width: Theme.borderWidth
        border.color: Qt.rgba(Theme.muted.r, Theme.muted.g, Theme.muted.b, 0.35)
    }

    component LatencyCard: Card {
        id: card
        required property string heading
        property var medianMs: null
        property var jitterMs: null

        readonly property string medianText: SpeedModel.formatMs(medianMs)
        readonly property string jitterText: SpeedModel.formatMs(jitterMs)

        implicitHeight: cardColumn.implicitHeight + 2 * Theme.spacing

        Column {
            id: cardColumn
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.margins: Theme.spacing
            spacing: Theme.menuRowSpacing

            Text {
                width: parent.width
                text: Theme.plainText(card.heading, 64)
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
                font.bold: true
                font.capitalization: Font.AllUppercase
            }

            Row {
                width: parent.width
                spacing: Theme.spacing * 2

                Column {
                    width: (parent.width - parent.spacing) / 2
                    spacing: 2

                    Text {
                        width: parent.width
                        text: I18n.t("network.speed_median")
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.labelFontSize
                    }
                    Text {
                        width: parent.width
                        text: card.medianText !== "" ? card.medianText : "—"
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        color: card.medianText !== "" ? Theme.text : Theme.muted
                        opacity: card.medianText !== "" ? 1 : Theme.disabledControlOpacity
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.bodyFontSize + 3
                        font.bold: true
                    }
                }

                Column {
                    width: (parent.width - parent.spacing) / 2
                    spacing: 2

                    Text {
                        width: parent.width
                        text: I18n.t("network.speed_jitter")
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.labelFontSize
                    }
                    Text {
                        width: parent.width
                        text: card.jitterText !== "" ? card.jitterText : "—"
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        color: card.jitterText !== "" ? Theme.text : Theme.muted
                        opacity: card.jitterText !== "" ? 1 : Theme.disabledControlOpacity
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.bodyFontSize + 3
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

        spacing: Theme.menuRowSpacing / 2

        Text {
            width: parent.width
            text: Theme.plainText(section.heading, 48)
            textFormat: Text.PlainText
            elide: Text.ElideRight
            color: Theme.accent
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
            font.bold: true
            font.capitalization: Font.AllUppercase
        }

        Row {
            width: parent.width
            spacing: Theme.menuRowSpacing

            Text {
                width: parent.width * 0.34
                text: I18n.t("network.speed_col_size")
                textFormat: Text.PlainText
                elide: Text.ElideRight
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
            }
            Text {
                width: parent.width * 0.24
                text: I18n.t("network.speed_col_requests")
                textFormat: Text.PlainText
                elide: Text.ElideRight
                horizontalAlignment: Text.AlignHCenter
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
            }
            Text {
                width: Math.max(0, parent.width - parent.width * 0.58 - 2 * parent.spacing)
                text: I18n.t("network.speed_col_p90")
                textFormat: Text.PlainText
                elide: Text.ElideRight
                horizontalAlignment: Text.AlignRight
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
            }
        }

        Repeater {
            model: Array.isArray(section.rows) ? section.rows : []
            Row {
                required property var modelData
                readonly property string speedText: SpeedModel.formatMbps(modelData.p90)
                width: section.width
                spacing: Theme.menuRowSpacing

                Text {
                    width: parent.width * 0.34
                    text: Theme.plainText(modelData.label || "", 24)
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    color: Theme.text
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                }
                Text {
                    width: parent.width * 0.24
                    text: String(modelData.count) + "/" + String(modelData.total)
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    horizontalAlignment: Text.AlignHCenter
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                }
                Text {
                    width: Math.max(0, parent.width - parent.width * 0.58 - 2 * parent.spacing)
                    text: speedText !== "" ? speedText : "—"
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    horizontalAlignment: Text.AlignRight
                    color: speedText !== "" ? Theme.text : Theme.muted
                    opacity: speedText !== "" ? 1 : Theme.disabledControlOpacity
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                    font.bold: speedText !== ""
                }
            }
        }

        Text {
            width: parent.width
            visible: !Array.isArray(section.rows) || section.rows.length === 0
            text: "—"
            textFormat: Text.PlainText
            color: Theme.muted
            opacity: Theme.disabledControlOpacity
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
        }
    }

    component InfoRow: Item {
        id: info
        required property string label
        property string value: ""

        implicitHeight: Math.max(infoLabel.implicitHeight, infoValue.implicitHeight)

        Text {
            id: infoLabel
            anchors.left: parent.left
            anchors.verticalCenter: parent.verticalCenter
            width: Math.min(implicitWidth, parent.width * 0.42)
            text: Theme.plainText(info.label, 48)
            textFormat: Text.PlainText
            elide: Text.ElideRight
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
        }
        Text {
            id: infoValue
            anchors.left: infoLabel.right
            anchors.leftMargin: Theme.spacing
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            text: info.value !== "" ? Theme.plainText(info.value, 96) : "—"
            textFormat: Text.PlainText
            elide: Text.ElideRight
            horizontalAlignment: Text.AlignRight
            color: info.value !== "" ? Theme.text : Theme.muted
            opacity: info.value !== "" ? 1 : Theme.disabledControlOpacity
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
        }
    }

    Column {
        id: content
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: Theme.spacing
        spacing: Theme.spacing * 1.5

        // Header: title, interface, phase text, and action buttons.
        Item {
            width: parent.width
            implicitHeight: Math.max(headerTitles.implicitHeight, headerActions.implicitHeight)

            Column {
                id: headerTitles
                anchors.left: parent.left
                anchors.right: headerActions.left
                anchors.rightMargin: Theme.spacing
                anchors.verticalCenter: parent.verticalCenter
                spacing: 2

                Row {
                    width: parent.width
                    spacing: Theme.spacing

                    Text {
                        id: titleHeading
                        text: I18n.t("network.speed_title")
                        textFormat: Text.PlainText
                        color: Theme.text
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.bodyFontSize + 5
                        font.bold: true
                    }
                    Text {
                        anchors.baseline: titleHeading.baseline
                        width: Math.max(0, parent.width - titleHeading.implicitWidth - parent.spacing)
                        text: {
                            const parts = [];
                            if (view.title)
                                parts.push(Theme.plainText(view.title, 48));
                            if (view.ifname)
                                parts.push(Theme.plainText(view.ifname, 24));
                            return parts.join(" · ");
                        }
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.bodyFontSize
                    }
                }

                Text {
                    width: parent.width
                    text: view.phaseText
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    color: view.phaseColor
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                }
            }

            Row {
                id: headerActions
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                spacing: Theme.menuRowSpacing

                IconButton {
                    id: retryButton
                    label: I18n.t("network.speed_retry")
                    interactive: Boolean(view.speedTest && view.speedTest.canStart && !view.speedTest.running)
                    highlighted: interactive
                    color: highlighted ? Theme.accent : Theme.surface
                    opacity: interactive ? 1 : Theme.disabledControlOpacity
                    onClicked: if (view.speedTest) view.speedTest.start()
                }
                IconButton {
                    id: closeButton
                    label: I18n.t("network.speed_close")
                    color: Theme.surface
                    onClicked: view.closeRequested()
                }
            }
        }

        // Download & upload semicircular gauges.
        Grid {
            id: gaugesGrid
            width: parent.width
            columns: width >= 580 ? 2 : 1
            columnSpacing: Theme.spacing * 1.5
            rowSpacing: Theme.spacing

            readonly property real cardWidth: columns === 1 ? width : (width - columnSpacing) / 2

            SpeedGauge {
                width: gaugesGrid.cardWidth
                title: I18n.t("network.speed_download")
                valueMbps: view.speedTest ? view.speedTest.displayedDownloadMbps : null
                scaleMax: view.speedTest ? view.speedTest.downloadScaleMax : 100
                active: Boolean(view.speedTest && view.speedTest.state === "download")
                modeLabel: view.speedTest && view.speedTest.state === "download"
                    ? I18n.t("network.speed_live")
                    : view.speedTest && view.speedTest.downloadMbps !== null
                        ? I18n.t("network.speed_p90") : ""
            }

            SpeedGauge {
                width: gaugesGrid.cardWidth
                title: I18n.t("network.speed_upload")
                valueMbps: view.speedTest ? view.speedTest.displayedUploadMbps : null
                scaleMax: view.speedTest ? view.speedTest.uploadScaleMax : 100
                active: Boolean(view.speedTest && view.speedTest.state === "upload")
                modeLabel: view.speedTest && view.speedTest.state === "upload"
                    ? I18n.t("network.speed_live")
                    : view.speedTest && view.speedTest.uploadMbps !== null
                        ? I18n.t("network.speed_p90") : ""
            }
        }

        // Three latency cards (unloaded, during download, during upload; no packet loss).
        Grid {
            id: latencyGrid
            width: parent.width
            columns: width >= 640 ? 3 : 1
            columnSpacing: Theme.spacing
            rowSpacing: Theme.spacing

            readonly property real cardWidth: columns === 1 ? width : (width - 2 * columnSpacing) / 3

            LatencyCard {
                width: latencyGrid.cardWidth
                heading: I18n.t("network.speed_latency")
                medianMs: view.speedTest ? view.speedTest.unloadedMedianMs : null
                jitterMs: view.speedTest ? view.speedTest.unloadedJitterMs : null
            }

            LatencyCard {
                width: latencyGrid.cardWidth
                heading: I18n.t("network.speed_latency_download")
                medianMs: view.speedTest ? view.speedTest.downloadLatencyMedianMs : null
                jitterMs: view.speedTest ? view.speedTest.downloadLatencyJitterMs : null
            }

            LatencyCard {
                width: latencyGrid.cardWidth
                heading: I18n.t("network.speed_latency_upload")
                medianMs: view.speedTest ? view.speedTest.uploadLatencyMedianMs : null
                jitterMs: view.speedTest ? view.speedTest.uploadLatencyJitterMs : null
            }
        }

        // Measurements by size table + Server info card.
        Grid {
            id: detailsGrid
            width: parent.width
            columns: width >= 720 ? 2 : 1
            columnSpacing: Theme.spacing
            rowSpacing: Theme.spacing

            readonly property real cardWidth: columns === 1 ? width : (width - columnSpacing) / 2

            Card {
                width: detailsGrid.cardWidth
                implicitHeight: tableColumn.implicitHeight + 2 * Theme.spacing

                Column {
                    id: tableColumn
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: Theme.spacing
                    spacing: Theme.spacing

                    Text {
                        width: parent.width
                        text: I18n.t("network.speed_by_size")
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.labelFontSize
                        font.bold: true
                        font.capitalization: Font.AllUppercase
                    }

                    Grid {
                        id: directionTables
                        width: parent.width
                        columns: width >= 360 ? 2 : 1
                        columnSpacing: Theme.spacing * 1.5
                        rowSpacing: Theme.spacing

                        readonly property real colWidth: columns === 1 ? width : (width - columnSpacing) / 2

                        SizeSection {
                            width: directionTables.colWidth
                            heading: I18n.t("network.speed_download")
                            rows: view.speedTest ? view.speedTest.downloadTable : []
                        }

                        SizeSection {
                            width: directionTables.colWidth
                            heading: I18n.t("network.speed_upload")
                            rows: view.speedTest ? view.speedTest.uploadTable : []
                        }
                    }

                    Text {
                        width: parent.width
                        visible: text !== ""
                        text: {
                            switch (view.speedTest?.rampNote) {
                            case "limit": return I18n.t("network.speed_ramp_limit");
                            case "blocked": return I18n.t("network.speed_ramp_blocked");
                            default: return "";
                            }
                        }
                        textFormat: Text.PlainText
                        wrapMode: Text.WordWrap
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.labelFontSize
                    }
                }
            }

            Card {
                width: detailsGrid.cardWidth
                implicitHeight: serverColumn.implicitHeight + 2 * Theme.spacing

                Column {
                    id: serverColumn
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: Theme.spacing
                    spacing: Theme.menuRowSpacing

                    Text {
                        width: parent.width
                        text: I18n.t("network.speed_server")
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.labelFontSize
                        font.bold: true
                        font.capitalization: Font.AllUppercase
                    }

                    InfoRow {
                        width: parent.width
                        label: I18n.t("network.speed_location")
                        value: view.server?.colo || ""
                    }
                    InfoRow {
                        width: parent.width
                        label: I18n.t("network.speed_network")
                        value: view.server?.asn ? "AS" + view.server.asn : ""
                    }
                    InfoRow {
                        width: parent.width
                        label: I18n.t("network.speed_ip")
                        value: view.server?.clientIp || ""
                    }
                    InfoRow {
                        width: parent.width
                        label: I18n.t("network.speed_protocol")
                        value: view.server?.httpProtocol ? "HTTP/" + view.server.httpProtocol : ""
                    }
                }
            }
        }
    }
}
