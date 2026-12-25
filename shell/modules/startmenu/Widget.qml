import QtQuick
import qs.core

BarModule {
    icon: Icons.glyph("apps")
    contentColor: Theme.eleven || Theme.crystal ? Theme.accent : Theme.barForeground
    minimumWidth: Theme.eleven ? Theme.scaled(44) : Theme.crystal ? Theme.scaled(40) : 0
    tooltip: I18n.t("module.startmenu.name")
}
