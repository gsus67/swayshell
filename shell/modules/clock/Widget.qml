import QtQuick
import qs.core

BarModule {
    text: Qt.formatDateTime(services.clock.date, settings["show-date"] ? "ddd d MMM · HH:mm" : "HH:mm")
    tooltip: Qt.locale().toString(services.clock.date, "dddd d MMMM yyyy")
}
