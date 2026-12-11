import QtQuick
import qs.core

BarModule {
    id: widget

    property bool registered: false
    readonly property var quickSettings: QuickSettings
    available: quickSettings.hasControls
    icon: Icons.glyph("active")
    tooltip: I18n.t("module.quicksettings.name")

    Component.onCompleted: {
        quickSettings.attach(services);
        registered = true;
    }
    onServicesChanged: if (registered) quickSettings.hostServices = services
    Component.onDestruction: if (registered && quickSettings) quickSettings.detach()
}
