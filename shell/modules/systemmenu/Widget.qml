import QtQuick
import qs.core

// Only CrystalShell shows it; on other themes it takes no room even if enabled.
BarModule {
    available: Theme.crystal
    icon: Icons.glyph("system-menu")
    contentColor: Theme.accent
    minimumWidth: Theme.scaled(40)
    tooltip: I18n.t("module.systemmenu.name")
}
