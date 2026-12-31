pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui

Item {
    id: calendar

    required property var settings
    required property var screen
    required property var services
    readonly property date today: services.clock.date
    property date month: firstDay(today, 0)
    readonly property int offset: (month.getDay() + 6) % 7
    readonly property int days: new Date(month.getFullYear(), month.getMonth() + 1, 0).getDate()
    readonly property bool currentMonth: month.getFullYear() === today.getFullYear()
                                         && month.getMonth() === today.getMonth()

    implicitWidth: Theme.clockPanelWidth
    implicitHeight: contents.implicitHeight + 2 * Theme.spacing

    function firstDay(date: date, delta: int): date {
        return new Date(date.getFullYear(), date.getMonth() + delta, 1);
    }

    Column {
        id: contents

        anchors.fill: parent
        anchors.margins: Theme.spacing
        spacing: Theme.spacing

        // Eleven and CrystalShell only; hidden, a block takes no room in the column of other themes.
        // CrystalShell puts the calendar first and each block on its own card.
        Repeater {
            model: Theme.crystal ? ["calendar", "notifications"] : ["notifications", "calendar"]

            Rectangle {
                id: card

                required property string modelData
                readonly property bool history: modelData === "notifications"
                readonly property int inset: Theme.crystal ? Theme.spacing : 0

                objectName: history ? "notificationCenter" : "elevenCalendar"
                width: contents.width
                height: body.implicitHeight + 2 * inset
                visible: body.active
                color: Theme.crystal ? Theme.controlFill(card) : Theme.clear
                radius: Theme.crystal ? Theme.controlRadius : 0
                border.width: Theme.crystal ? 1 : 0
                border.color: Theme.panelOutline

                Loader {
                    id: body
                    x: card.inset
                    y: card.inset
                    width: card.width - 2 * card.inset
                    active: Theme.notificationCenter && (!card.history || !!calendar.services.notifications)
                    sourceComponent: card.history ? historyView : calendarView
                }
            }
        }

        Component {
            id: historyView

            ElevenNotifications {
                notifications: calendar.services.notifications
                today: calendar.today
                twelveHour: calendar.settings["use-12-hour"] === true
            }
        }

        Component {
            id: calendarView

            ElevenCalendar { panel: calendar }
        }

        Item {
            visible: !Theme.notificationCenter
            width: parent.width
            height: previous.implicitHeight

            IconButton {
                id: previous
                anchors.left: parent.left
                width: implicitWidth
                height: implicitHeight
                icon: Icons.glyph("previous")
                description: I18n.t("clock.previous_month")
                onClicked: calendar.month = calendar.firstDay(calendar.month, -1)
            }

            Text {
                anchors.centerIn: parent
                text: Theme.plainText(calendar.month.toLocaleDateString(I18n.locale, I18n.t("clock.month_format")), 48)
                textFormat: Text.PlainText
                color: Theme.text
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
                font.bold: true
            }

            IconButton {
                anchors.right: parent.right
                width: implicitWidth
                height: implicitHeight
                icon: Icons.glyph("next")
                description: I18n.t("clock.next_month")
                onClicked: calendar.month = calendar.firstDay(calendar.month, 1)
            }
        }

        Grid {
            id: grid

            objectName: "classicCalendar"
            visible: !Theme.notificationCenter
            width: parent.width
            columns: 7
            rowSpacing: 2
            readonly property int cellHeight: 26
            height: 7 * cellHeight + 6 * rowSpacing

            Repeater {
                model: 49

                Rectangle {
                    id: cell

                    required property int index
                    readonly property int day: index - 6 - calendar.offset
                    readonly property bool isToday: index >= 7 && calendar.currentMonth
                                                    && day === calendar.today.getDate()
                    width: grid.width / 7
                    height: grid.cellHeight
                    radius: Theme.controlRadius
                    color: isToday ? Theme.accentGlass : Theme.clear

                    Text {
                        anchors.centerIn: parent
                        text: {
                            if (cell.index < 7)
                                return Theme.plainText(I18n.locale.dayName(
                                    (cell.index + 1) % 7, Locale.ShortFormat
                                ), 8);
                            return cell.day > 0 && cell.day <= calendar.days ? String(cell.day) : "";
                        }
                        textFormat: Text.PlainText
                        color: cell.isToday ? Theme.accentText : cell.index < 7 ? Theme.muted : Theme.text
                        font.family: Theme.fontFamily
                        font.pixelSize: cell.index < 7 ? Theme.labelFontSize : Theme.bodyFontSize
                        font.capitalization: cell.index < 7 ? Font.AllUppercase : Font.MixedCase
                    }
                }
            }
        }

        ListRow {
            visible: !Theme.notificationCenter
            width: parent.width
            label: I18n.t("clock.today")
            detail: calendar.today.toLocaleDateString(I18n.locale, I18n.t("clock.day_format"))
        }
    }
}
