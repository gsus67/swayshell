import QtQuick
import qs.core

BarModule {
    id: widget

    property bool registered: false
    readonly property var quickSettings: QuickSettings
    // Eleven and Crystal replace the generic glyph with the status icons, when there is any to show.
    readonly property bool showsStatus: (Theme.eleven || Theme.crystal) && (strip.item?.count ?? 0) > 0
    available: quickSettings.hasControls
    icon: Icons.glyph("active")
    contentColor: showsStatus ? Theme.clear : Theme.barForeground
    minimumWidth: showsStatus && !vertical ? Math.max(44, strip.item.implicitWidth + 2 * Theme.barPadding) : 0
    implicitHeight: showsStatus && vertical ? strip.item.implicitHeight + 2 * Theme.barPadding : Theme.controlHeight
    tooltip: showsStatus ? I18n.t("quicksettings.bar_status", {status: strip.item.summary})
        : I18n.t("module.quicksettings.name")

    Loader {
        id: strip
        anchors.centerIn: parent
        active: Theme.eleven || Theme.crystal
        sourceComponent: ElevenStatusIcons {
            controls: widget.quickSettings
            vertical: widget.vertical
        }
    }

    Component.onCompleted: {
        quickSettings.attach(services);
        registered = true;
    }
    onTogglePanel: quickSettings.checkGamma()
    onServicesChanged: if (registered) quickSettings.hostServices = services
    Component.onDestruction: if (registered && quickSettings) quickSettings.detach()
}
