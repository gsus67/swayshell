import QtQuick
import qs.core

BarModule {
    // Eleven stacks time and date when the horizontal bar is tall enough.
    readonly property bool stacked: Theme.eleven && !vertical && Theme.controlHeight >= 30
    // The host can report its services as undefined while a widget goes away: every read tolerates it.
    readonly property var now: services?.clock?.date ?? null

    // 24 h unless 12 h is chosen on a time zone page.
    readonly property string timeFormat: settings["use-12-hour"] === true ? "h:mm Ap" : "HH:mm"

    // A reminder that popups are muted; the service only reports it with a notification centre.
    icon: services?.notifications?.silenced ? Icons.glyph("notifications-off")
        : vertical ? Icons.glyph("timezone") : ""
    text: now?.toLocaleString(I18n.locale,
        !stacked && settings["show-date"]
            ? I18n.t("clock.bar_format").replace("HH:mm", timeFormat) : timeFormat) ?? ""
    detailText: stacked ? now?.toLocaleDateString(I18n.locale,
        I18n.t(settings["show-date"] ? "clock.day_format" : "clock.date_line_format")) ?? "" : ""
    tooltip: vertical ? text : now?.toLocaleDateString(I18n.locale, I18n.t("clock.tooltip_format")) ?? ""
}
