import QtQuick
import qs.core

BarModule {
    id: widget

    property bool registered: false
    readonly property var quickSettings: QuickSettings
    // Eleven and Crystal turn the loose modules off and always draw the status icons; any other theme
    // draws only those of the modules it stands in for.
    readonly property bool tiles: Theme.eleven || Theme.crystal
    // The modules of this button the tray keeps: where the loose ones stay, they are the ones it stands
    // in for, which is what lets the bar start giving it any.
    readonly property var kept: ["network", "bluetooth", "audio", "battery"]
        .filter(id => (services?.overflow ?? []).some(entry => entry.id === id))
    // The loose modules that an applied Eleven or Crystal layout turned off, so that no button of theirs is
    // on the bar whatever the theme: the layout can be applied over any other theme. Its undo copy says
    // which ones it turned off (`services.layoutOff`), so a module the user turned off on purpose is not
    // brought back as an icon. The same conditions as the panel's lists (Panel.qml: looseNetworkOff,
    // looseBluetoothOff).
    readonly property var looseOff: ["network", "bluetooth", "audio", "battery"]
        .filter(id => (services?.layoutOff ?? []).includes(id)
            && (id === "network" ? !services?.network?.moduleEnabled : !services?.[id]))
    // Under any other theme this button stands in for what the tray keeps and for the status of those modules
    // the layout turned off that have something to show; it never stands in for a loose module that is on the
    // bar. It is worked out here and never from what the bar answers: that depends on the width of this
    // button, which depends on this, and a button that grew to a width where it no longer fits would loop.
    readonly property var declared: ["network", "bluetooth", "audio", "battery"].filter(id => kept.includes(id)
        || (looseOff.includes(id) && strip.present.includes(id)))
    // Eleven and Crystal replace the generic glyph with the status icons, when there is any to show.
    readonly property bool showsStatus: (tiles || declared.length > 0) && strip.count > 0
    // The percentage of the battery button this one hides. It follows that module's setting, never the
    // bar's decision: the width of this button is one of the things the decision is measured on.
    readonly property bool showsPercent: !!services?.battery
        && services.battery.settings?.["show-percent"] !== false
        && !(services.overflow ?? []).some(entry => entry.id === "battery")
    available: quickSettings.hasControls
    // Never reads what the bar answers: the bar derives that from this, so a read would loop.
    replaces: tiles ? strip.present : declared
    // Without a battery there is no icon to hide its button for, but its panel holds the power profiles.
    standsBy: tiles && services?.battery?.available === false ? ["battery"] : []
    icon: Icons.glyph("active")
    contentColor: showsStatus ? Theme.clear : Theme.barForeground
    minimumWidth: showsStatus && !vertical ? Math.max(Theme.scaled(44), strip.implicitWidth + 2 * Theme.barPadding) : 0
    implicitHeight: showsStatus && vertical ? strip.implicitHeight + 2 * Theme.barPadding : Theme.controlHeight
    tooltip: showsStatus ? I18n.t("quicksettings.bar_status", {status: strip.summary})
        : I18n.t("module.quicksettings.name")

    // One click on an icon opens what it shows: the panel of its module, or, with that module off (no
    // panel of its own), this one scrolled to its part.
    function openIcon(moduleId: string): void {
        // A drag (or the click that ends one) must not open a panel.
        if (suppressClick)
            return;
        if (services?.openModule?.(moduleId, screen?.name ?? ""))
            return;
        quickSettings.section = moduleId;
        togglePanel();
    }

    ElevenStatusIcons {
        id: strip
        anchors.centerIn: parent
        visible: widget.showsStatus
        controls: widget.quickSettings
        only: widget.tiles ? null : widget.declared
        vertical: widget.vertical
        showPercent: widget.showsPercent
        reach: widget.vertical ? widget.width : widget.height
        onRequested: moduleId => widget.openIcon(moduleId)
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
