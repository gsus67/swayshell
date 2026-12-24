pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui
import "../../core/HardwareModel.js" as Hardware

// The single bar button of Eleven and Crystal: network, Bluetooth, volume and battery, each under the
// condition of its loose module (which the layout turns off), so that each icon shows exactly once.
Grid {
    id: strip

    required property var controls
    property bool vertical: false
    property bool showPercent: false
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
    readonly property int count: [statusNetwork.text, statusBluetooth.text, statusVolume.text, statusBattery.text]
        .filter(glyph => glyph !== "").length
    // The loose modules whose icon is on this button.
    readonly property var modules: [statusNetwork.text !== "" ? "network" : "",
        statusBluetooth.text !== "" ? "bluetooth" : "", statusVolume.text !== "" ? "audio" : "",
        statusBattery.text !== "" ? "battery" : ""].filter(id => id !== "")
    // Crystal uses the sizes of the other compact bar icons.
    readonly property int iconSize: Theme.crystal ? Theme.barIconCanvas
        : Math.max(12, Math.min(24, Theme.controlHeight - 8))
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
        if (statusBattery.text !== "")
            parts.push(I18n.t("quicksettings.battery", {value: battery.percent + "%"}));
        return parts.join(", ");
    }

    // A fixed column count would leave gaps for the hidden icons.
    columns: vertical ? 1 : Math.max(1, count + Number(percentShown))
    spacing: Math.round(Theme.barPadding / 2)

    component StatusGlyph: IconGlyph {
        visible: text !== ""
        color: Theme.barForeground
        monochrome: true
        slotSize: strip.iconSize
        inkSize: strip.iconInk
    }

    StatusGlyph {
        id: statusNetwork
        objectName: "statusNetwork"
        text: strip.controls.network?.available ? strip.controls.network.icon ?? "" : ""
        // The warning of the hidden network button stays visible here.
        color: strip.controls.network?.error ? Theme.critical : Theme.barForeground
    }
    StatusGlyph {
        id: statusBluetooth
        objectName: "statusBluetooth"
        // The condition of the loose Bluetooth module; the service is the one the controls already load.
        text: strip.controls.bluetooth?.available ? Icons.glyph("bluetooth") : ""
    }
    StatusGlyph {
        id: statusVolume
        objectName: "statusVolume"
        // The condition and the icon of the loose audio module.
        text: strip.controls.audio?.available ? strip.controls.audio.icon ?? "" : ""
    }
    StatusGlyph {
        id: statusBattery
        objectName: "statusBattery"
        text: strip.battery?.available
            ? Icons.batteryIcon(strip.battery.percent, strip.plugged, strip.batteryStatus) : ""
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
    }
}
