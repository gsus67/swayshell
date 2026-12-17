import QtQuick
import qs.core

BarModule {
    icon: Icons.glyph("apps")
    contentColor: Theme.eleven || Theme.crystal ? Theme.accent : Theme.barForeground
    minimumWidth: Theme.eleven ? 44 : Theme.crystal ? 40 : 0
    tooltip: I18n.t("module.startmenu.name")
}
