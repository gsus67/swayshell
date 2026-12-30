pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui
import "../../core/HardwareModel.js" as Hardware

// The single bar button of Eleven and Crystal: network, Bluetooth, volume, displays and battery, each under
// the condition of its loose module (turned off or hidden), so that each icon shows exactly once.
Grid {
    id: strip

    required property var controls
    property bool vertical: false
    property bool showPercent: false
    // The loose modules whose icon this shows: null is all of them (Eleven and Crystal turn the loose ones
    // off), a list is only those this button stands in for, so that no icon shows twice on the bar.
    property var only: null
    // As on the loose button, a vertical bar has no room for the number.
    readonly property bool percentShown: showPercent && !vertical && statusBattery.text !== ""

    readonly property var battery: controls.battery
    readonly property var entries: battery?.available ? battery.entries ?? [] : []
    readonly property bool plugged: entries.some(entry => Hardware.batteryPlugged(entry))
    readonly property string batteryStatus: entries[0]?.status ?? ""
    // The service exposes `known` once it has read the adapter and `stale` while a controller change is unread.
    readonly property bool bluetoothStateKnown: controls.bluetooth?.known === true && controls.bluetooth?.stale !== true
    readonly property bool muted: !!controls.audio?.sink?.audio?.muted
    // Counted from the glyphs: visibility is effective and would depend on this count.
    readonly property int count: [statusNetwork.text, statusBluetooth.text, statusVolume.text, statusDisplay.text,
        statusBattery.text].filter(glyph => glyph !== "").length
    // The glyph of each loose module whenever it has one, whatever `only` says: what this button could show.
    readonly property string networkGlyph: controls.network?.available ? controls.network.icon ?? "" : ""
    readonly property string bluetoothGlyph: controls.bluetooth?.available ? Icons.glyph("bluetooth") : ""
    readonly property string volumeGlyph: controls.audio?.available ? controls.audio.icon ?? "" : ""
    // The configuration says whether the displays module is on; its own icon is the system one.
    readonly property string displayGlyph: controls.hostServices?.displayEnabled ? Icons.glyph("system") : ""
    readonly property string batteryGlyph: battery?.available ? Icons.batteryIcon(battery.percent, plugged, batteryStatus) : ""
    // The loose modules with a glyph, in the order of the bar. It never reads `only`: the bar derives that
    // from what the button declares out of this, and a dependency back would be a binding loop.
    readonly property var present: [networkGlyph !== "" ? "network" : "", bluetoothGlyph !== "" ? "bluetooth" : "",
        volumeGlyph !== "" ? "audio" : "", displayGlyph !== "" ? "display" : "",
        batteryGlyph !== "" ? "battery" : ""].filter(id => id !== "")
    // Crystal uses the sizes of the other compact bar icons.
    readonly property int iconSize: Theme.crystal ? Theme.barIconCanvas
        : Math.max(Theme.scaled(12), Math.min(Theme.scaled(24), Theme.controlHeight - Theme.scaled(8)))
    readonly property int iconInk: Theme.crystal ? Theme.barIconInk : Math.round(iconSize * 5 / 6)
    readonly property string summary: {
        const parts = [];
        if (statusNetwork.text !== "")
            parts.push(I18n.t("network.tooltip", {status: Theme.plainText(controls.network.status, 64)}));
        // On or off only once the service has read it (and not while the reading is out of date): never a guess.
        if (statusBluetooth.text !== "")
            parts.push(I18n.t("module.bluetooth.name") + (bluetoothStateKnown
                ? ": " + I18n.t(controls.bluetooth.powered === true ? "common.on" : "common.off") : ""));
        // Without an output the loose button shows the glyph of a missing one, and so does this.
        if (statusVolume.text !== "")
            parts.push(I18n.t("quicksettings.volume") + " " + (!controls.volumeReady ? I18n.t("audio.no_device")
                : muted ? I18n.t("quicksettings.muted") : controls.audio.percentage + "%"));
        if (statusDisplay.text !== "")
            parts.push(I18n.t("quicksettings.displays"));
        if (statusBattery.text !== "")
            parts.push(I18n.t("quicksettings.battery", {value: battery.percent + "%"}));
        return parts.join(", ");
    }

    function wants(id: string): bool {
        return only === null || only.includes(id);
    }

    // A fixed column count would leave gaps for the hidden icons.
    columns: vertical ? 1 : Math.max(1, count + Number(percentShown))
    spacing: Math.round(Theme.barPadding / 2)

    // A click on one icon: the id of its module.
    signal requested(string moduleId)

    // Height of the button (width on a vertical bar): each icon's click reaches its edges.
    property real reach: 0

    // Each icon takes its own click, gap around it included; the rest of the button keeps the button's.
    component IconClick: MouseArea {
        required property string moduleId
        readonly property real gap: Math.floor(strip.spacing / 2)
        readonly property real edge: Math.max(gap,
            Math.ceil((strip.reach - (strip.vertical ? parent.width : parent.height)) / 2))
        anchors.fill: parent
        anchors.leftMargin: -(strip.vertical ? edge : gap)
        anchors.rightMargin: -(strip.vertical ? edge : gap)
        anchors.topMargin: -(strip.vertical ? gap : edge)
        anchors.bottomMargin: -(strip.vertical ? gap : edge)
        cursorShape: Qt.PointingHandCursor
        onClicked: strip.requested(moduleId)
    }

    component StatusGlyph: IconGlyph {
        id: glyph
        required property string moduleId
        visible: text !== ""
        color: Theme.barForeground
        monochrome: true
        slotSize: strip.iconSize
        inkSize: strip.iconInk

        IconClick {
            objectName: glyph.objectName + "Click"
            moduleId: glyph.moduleId
        }
    }

    StatusGlyph {
        id: statusNetwork
        moduleId: "network"
        objectName: "statusNetwork"
        text: strip.wants("network") ? strip.networkGlyph : ""
        // The warning of the hidden network button stays visible here.
        color: strip.controls.network?.error ? Theme.critical : Theme.barForeground
    }
    StatusGlyph {
        id: statusBluetooth
        moduleId: "bluetooth"
        objectName: "statusBluetooth"
        // The condition of the loose Bluetooth module; the service is the one the controls already load.
        text: strip.wants("bluetooth") ? strip.bluetoothGlyph : ""
    }
    StatusGlyph {
        id: statusVolume
        moduleId: "audio"
        objectName: "statusVolume"
        // The condition and the icon of the loose audio module.
        text: strip.wants("audio") ? strip.volumeGlyph : ""
    }
    StatusGlyph {
        id: statusDisplay
        moduleId: "display"
        objectName: "statusDisplay"
        text: strip.wants("display") ? strip.displayGlyph : ""
    }
    StatusGlyph {
        id: statusBattery
        moduleId: "battery"
        objectName: "statusBattery"
        text: strip.wants("battery") ? strip.batteryGlyph : ""
        color: Hardware.batteryCritical(strip.battery?.percent, strip.batteryStatus, strip.plugged)
            ? Theme.critical : Theme.barForeground
    }
    Text {
        objectName: "statusPercent"
        visible: strip.percentShown
        height: strip.iconSize
        verticalAlignment: Text.AlignVCenter
        text: strip.percentShown ? strip.battery.percent + "%" : ""
        textFormat: Text.PlainText
        color: statusBattery.color
        font.family: Theme.barFontFamily
        // Sized from the bar, not the text scale: the bar and its slot keep their size.
        font.pixelSize: Theme.barFontSize

        IconClick {
            objectName: "statusPercentClick"
            moduleId: "battery"
        }
    }
}
