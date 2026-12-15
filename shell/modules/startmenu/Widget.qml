import QtQuick
import qs.core
import "Layout.js" as Layout

BarModule {
    icon: Icons.glyph("apps")
    contentColor: Layout.isEleven(Theme.selectedThemeName) ? Theme.accent : Theme.barForeground
    minimumWidth: Layout.isEleven(Theme.selectedThemeName) ? 44 : 0
    tooltip: I18n.t("module.startmenu.name")
}
