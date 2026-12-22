import QtQuick
import qs.core

BarModule {
    id: widget

    property bool registered: false
    readonly property var quickSettings: QuickSettings
    // Eleven and Crystal replace the generic glyph with the status icons, when there is any to show.
    readonly property bool showsStatus: (Theme.eleven || Theme.crystal) && (strip.item?.count ?? 0) > 0
    // The percentage of the battery button this one hides. It follows that module's setting, never the
    // bar's decision: the width of this button is one of the things the decision is measured on.
    readonly property bool showsPercent: !!services?.battery
        && services.battery.settings?.["show-percent"] !== false
        && !(services.overflow ?? []).some(entry => entry.id === "battery")
    available: quickSettings.hasControls
    replaces: showsStatus ? strip.item.modules : []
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
            showPercent: widget.showsPercent
        }
    }

    // The wheel and the middle click of the hidden volume button work on this one.
    MouseArea {
        objectName: "volumeGestures"
        anchors.fill: parent
        enabled: widget.replaces.includes("audio")
        acceptedButtons: Qt.MiddleButton
        onClicked: widget.quickSettings.audio?.toggleMute(widget.quickSettings.audio.sink)
        onWheel: wheel => {
            if (wheel.angleDelta.y !== 0)
                widget.quickSettings.audio?.adjust(wheel.angleDelta.y);
            wheel.accepted = true;
        }
    }

    Component.onCompleted: {
        quickSettings.attach(services);
        registered = true;
    }
    onServicesChanged: if (registered) quickSettings.hostServices = services ?? ({})
    Component.onDestruction: if (registered && quickSettings) quickSettings.detach()
}
