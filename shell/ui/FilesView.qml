pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import qs.core

Rectangle {
    id: view

    required property FilesService service
    property string selectedDevice: ""
    readonly property int selection: service.units.findIndex(unit => unit.dispositivo === selectedDevice)
    readonly property int padding: 2 * Theme.spacing
    readonly property int tileHeight: 10 * Theme.bodyFontSize
    signal dismissed()

    implicitWidth: 62 * Theme.bodyFontSize
    implicitHeight: 31 * Theme.bodyFontSize
    color: Qt.rgba(Theme.base.r, Theme.base.g, Theme.base.b, 1)
    radius: Theme.radius
    border.width: Theme.borderWidth
    border.color: Theme.accent

    function resetSelection(): void {
        selectedDevice = "";
        scroll.contentY = 0;
    }

    function select(index: int): void {
        selectedDevice = service.units[index]?.dispositivo ?? "";
        if (index < 0)
            return;
        const top = Math.floor(index / tiles.columns) * (tileHeight + tiles.spacing);
        if (top < scroll.contentY)
            scroll.contentY = top;
        else if (top + tileHeight > scroll.contentY + scroll.height)
            scroll.contentY = top + tileHeight - scroll.height;
    }

    function formatBytes(bytes: real): string {
        if (bytes >= 1e12)
            return (bytes / 1e12).toLocaleString(I18n.locale, "f", 1) + " TB";
        if (bytes >= 1e9)
            return (bytes / 1e9).toLocaleString(I18n.locale, "f", 1) + " GB";
        return (bytes / 1e6).toLocaleString(I18n.locale, "f", 1) + " MB";
    }

    Keys.onPressed: event => {
        const last = service.units.length - 1;
        const index = selection;
        switch (event.key) {
        case Qt.Key_Escape:
            dismissed();
            break;
        case Qt.Key_Left:
            if (index > 0 && index % tiles.columns !== 0)
                select(index - 1);
            break;
        case Qt.Key_Right:
            if (index < last && (index < 0 || (index + 1) % tiles.columns !== 0))
                select(index + 1);
            break;
        case Qt.Key_Up:
            select(index >= tiles.columns ? index - tiles.columns : -1);
            break;
        case Qt.Key_Down:
            if (index < 0)
                select(last >= 0 ? 0 : -1);
            else if (Math.floor(index / tiles.columns) < Math.floor(last / tiles.columns))
                select(Math.min(last, index + tiles.columns));
            break;
        case Qt.Key_Return:
        case Qt.Key_Enter:
            if (!event.isAutoRepeat) {
                if (index < 0)
                    service.openHome();
                else
                    service.openUnit(selectedDevice);
            }
            break;
        default:
            return;
        }
        event.accepted = true;
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: view.padding
        spacing: view.padding

        RowLayout {
            Layout.fillWidth: true
            spacing: Theme.spacing

            Text {
                Layout.fillWidth: true
                text: I18n.t("startmenu.this_pc")
                textFormat: Text.PlainText
                elide: Text.ElideRight
                color: Theme.text
                font.family: Theme.fontFamily
                font.pixelSize: 1.6 * Theme.bodyFontSize
                font.bold: true
            }

            Rectangle {
                id: home
                objectName: "filesHome"
                readonly property string label: I18n.t("files.home")
                implicitWidth: homeLabel.implicitWidth + 2 * Theme.spacing
                implicitHeight: homeLabel.implicitHeight + 2 * Theme.spacing
                color: Theme.surface
                radius: Theme.radius
                border.width: Theme.borderWidth
                border.color: view.selection < 0 || homeHover.hovered ? Theme.accent : Theme.clear
                Accessible.role: Accessible.Button
                Accessible.name: label
                Accessible.onPressAction: view.service.openHome()

                RowLayout {
                    id: homeLabel
                    anchors.centerIn: parent
                    spacing: Theme.spacing
                    IconGlyph { text: Icons.glyph("home"); color: Theme.accent }
                    Text {
                        text: home.label
                        textFormat: Text.PlainText
                        color: Theme.text
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.bodyFontSize
                    }
                }

                HoverHandler { id: homeHover; cursorShape: Qt.PointingHandCursor }
                TapHandler {
                    onTapped: {
                        view.select(-1);
                        view.service.openHome();
                    }
                }
            }
        }

        Flickable {
            id: scroll
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            contentWidth: width
            contentHeight: tiles.implicitHeight
            boundsBehavior: Flickable.StopAtBounds

            Grid {
                id: tiles
                width: scroll.width
                columns: Math.max(1, Math.min(3, Math.floor((width + spacing) / (18 * Theme.bodyFontSize + spacing))))
                spacing: Theme.spacing

                Repeater {
                    model: view.service.units.length

                    Rectangle {
                        id: card
                        required property int index
                        readonly property var unit: view.service.units[index]
                        readonly property string device: unit?.dispositivo ?? ""
                        readonly property real used: unit?.usado_pct ?? -1
                        readonly property string driveIcon: unit?.tipo === "optico" ? "optical-drive"
                            : unit?.tipo === "usb" ? "usb-drive" : "drive"
                        readonly property string label: Theme.plainText(unit?.label || unit?.nombre || "", Theme.menuTextLimit)
                        readonly property string capacity: !unit ? "" : unit.libre !== null
                            ? I18n.t("startmenu.disk_free", {
                                free: view.formatBytes(unit.libre), total: view.formatBytes(unit.total)
                            })
                            : I18n.t(unit.montada ? "files.capacity" : "files.unmounted", {
                                total: view.formatBytes(unit.total)
                            })
                        readonly property string usage: used < 0 ? capacity : I18n.t("files.disk_usage", {
                            capacity: capacity, percent: used.toLocaleString(I18n.locale, "f", used % 1 ? 1 : 0)
                        })
                        objectName: "filesDrive"
                        width: Math.floor((tiles.width - (tiles.columns - 1) * tiles.spacing) / tiles.columns)
                        height: view.tileHeight
                        color: Theme.surface
                        radius: Theme.radius
                        border.width: Theme.borderWidth
                        border.color: view.selectedDevice === device || cardHover.hovered ? Theme.accent : Theme.clear
                        Accessible.role: Accessible.Button
                        Accessible.name: label
                        Accessible.description: usage
                        Accessible.onPressAction: view.service.openUnit(device)

                        ColumnLayout {
                            anchors.fill: parent
                            anchors.margins: Theme.spacing
                            spacing: Theme.spacing

                            IconGlyph {
                                text: Icons.glyph(card.driveIcon)
                                color: Theme.accent
                                inkSize: 2 * Theme.bodyFontSize
                                slotSize: inkSize
                            }
                            Text {
                                Layout.fillWidth: true
                                text: card.label
                                textFormat: Text.PlainText
                                elide: Text.ElideRight
                                color: Theme.text
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.bodyFontSize
                                font.bold: true
                            }
                            Rectangle {
                                Layout.fillWidth: true
                                implicitHeight: Math.max(6, Theme.spacing)
                                radius: height / 2
                                color: Theme.barHover

                                Rectangle {
                                    objectName: "filesUsage"
                                    width: parent.width * Math.min(1, Math.max(0, card.used / 100))
                                    height: parent.height
                                    radius: parent.radius
                                    color: card.used > 90 ? Theme.critical : card.used > 75 ? Theme.warning : Theme.accent
                                }
                            }
                            Text {
                                Layout.fillWidth: true
                                text: card.usage
                                textFormat: Text.PlainText
                                wrapMode: Text.WordWrap
                                color: Theme.muted
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.labelFontSize
                            }
                        }

                        HoverHandler { id: cardHover; cursorShape: Qt.PointingHandCursor }
                        TapHandler {
                            onTapped: {
                                view.selectedDevice = card.device;
                                view.service.openUnit(card.device);
                            }
                        }
                    }
                }
            }
        }

        Text {
            readonly property string error: view.service.actionError || view.service.listError
            Layout.fillWidth: true
            visible: text !== ""
            text: I18n.t(error || (view.service.busy ? "settings.working" : view.service.loading
                ? "startmenu.loading" : view.service.units.length === 0 ? "files.empty" : ""))
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            color: error ? Theme.critical : Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
        }
    }
}
