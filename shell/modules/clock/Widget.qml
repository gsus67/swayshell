import QtQuick
import qs.core

BarModule {
    text: services.clock.date.toLocaleString(I18n.locale, settings["show-date"] ? I18n.t("clock.bar_format") : "HH:mm")
    tooltip: services.clock.date.toLocaleDateString(I18n.locale, I18n.t("clock.tooltip_format"))
}
