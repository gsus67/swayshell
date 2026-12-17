pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui

// The calendar of Eleven and CrystalShell; the shown month and today belong to the clock panel.
Column {
    id: view

    required property var panel
    readonly property bool weekNumbers: panel.settings["show-week-numbers"] === true
    readonly property int dayHeight: 30
    readonly property int weekdayHeight: 22
    readonly property int weekWidth: 32
    readonly property int rowGap: 2

    spacing: Theme.spacing

    function dayAt(index: int): date {
        return new Date(panel.month.getFullYear(), panel.month.getMonth(), index - panel.offset + 1);
    }

    function longDate(day: date): string {
        return Theme.plainText(day.toLocaleDateString(I18n.locale, I18n.t("clock.tooltip_format")), 64);
    }

    // ISO 8601: a week belongs to the year of its Thursday; rounding absorbs daylight saving.
    function isoWeek(monday: date): int {
        const thursday = new Date(monday.getFullYear(), monday.getMonth(), monday.getDate() + 3);
        const newYear = new Date(thursday.getFullYear(), 0, 1);
        return 1 + Math.floor(Math.round((thursday.getTime() - newYear.getTime()) / 86400000) / 7);
    }

    Text {
        objectName: "calendarDate"
        width: parent.width
        text: view.longDate(view.panel.today)
        textFormat: Text.PlainText
        elide: Text.ElideRight
        color: Theme.text
        font.family: Theme.fontFamily
        font.pixelSize: Theme.bodyFontSize
    }

    Item {
        width: parent.width
        height: todayButton.height

        Text {
            objectName: "calendarMonth"
            anchors.left: parent.left
            anchors.right: todayButton.left
            anchors.rightMargin: Theme.spacing
            anchors.verticalCenter: parent.verticalCenter
            text: Theme.plainText(view.panel.month.toLocaleDateString(I18n.locale, I18n.t("clock.month_format")), 48)
            textFormat: Text.PlainText
            elide: Text.ElideRight
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            font.bold: true
        }

        // Always pressable, so it keeps the keyboard after going back to the current month.
        IconButton {
            id: todayButton
            objectName: "calendarToday"
            anchors.right: previous.left
            width: implicitWidth
            height: implicitHeight
            label: I18n.t("clock.today")
            onClicked: view.panel.month = view.panel.firstDay(view.panel.today, 0)
        }

        IconButton {
            id: previous
            objectName: "calendarPrevious"
            anchors.right: next.left
            width: implicitWidth
            height: implicitHeight
            icon: Icons.glyph("previous")
            description: I18n.t("clock.previous_month")
            onClicked: view.panel.month = view.panel.firstDay(view.panel.month, -1)
        }

        IconButton {
            id: next
            objectName: "calendarNext"
            anchors.right: parent.right
            width: implicitWidth
            height: implicitHeight
            icon: Icons.glyph("next")
            description: I18n.t("clock.next_month")
            onClicked: view.panel.month = view.panel.firstDay(view.panel.month, 1)
        }
    }

    Row {
        width: parent.width

        Column {
            width: view.weekWidth
            visible: view.weekNumbers
            spacing: view.rowGap

            // Keeps the numbers level with their rows, below the weekday names.
            Item {
                width: parent.width
                height: view.weekdayHeight
            }

            Repeater {
                model: 6

                Text {
                    id: week

                    required property int index

                    objectName: "calendarWeek"
                    width: view.weekWidth
                    height: view.dayHeight
                    text: String(view.isoWeek(view.dayAt(index * 7)))
                    textFormat: Text.PlainText
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                    Accessible.role: Accessible.StaticText
                    Accessible.name: I18n.t("clock.week_number", {number: week.text})
                }
            }
        }

        Grid {
            id: grid

            // From the setting, not from the column's visibility, which also depends on the panel's.
            width: view.width - (view.weekNumbers ? view.weekWidth : 0)
            columns: 7
            rowSpacing: view.rowGap
            columnSpacing: 0

            Repeater {
                model: 7

                Text {
                    required property int index

                    objectName: "calendarWeekday"
                    width: grid.width / 7
                    height: view.weekdayHeight
                    text: Theme.plainText(I18n.locale.dayName((index + 1) % 7, Locale.ShortFormat), 8)
                    textFormat: Text.PlainText
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                    font.capitalization: Font.AllUppercase
                }
            }

            Repeater {
                model: 42

                Item {
                    id: cell

                    required property int index
                    readonly property date day: view.dayAt(index)
                    readonly property bool inMonth: day.getMonth() === view.panel.month.getMonth()
                    readonly property bool isToday: day.toDateString() === view.panel.today.toDateString()

                    objectName: "calendarDay"
                    width: grid.width / 7
                    height: view.dayHeight
                    Accessible.role: Accessible.StaticText
                    Accessible.name: view.longDate(day)

                    // Solid accent: accentGlass does not guarantee contrast on a translucent panel.
                    Rectangle {
                        objectName: "todayMark"
                        anchors.centerIn: parent
                        width: 28
                        height: width
                        radius: width / 2
                        color: Theme.accent
                        visible: cell.isToday
                    }

                    Text {
                        anchors.centerIn: parent
                        text: String(cell.day.getDate())
                        textFormat: Text.PlainText
                        color: cell.isToday ? Theme.accentText : cell.inMonth ? Theme.text : Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.bodyFontSize
                        Accessible.ignored: true
                    }
                }
            }
        }
    }
}
