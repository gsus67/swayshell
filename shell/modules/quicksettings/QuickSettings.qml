pragma Singleton
pragma ComponentBehavior: Bound
import QtQuick
import qs.core

Item {
    id: controls

    property int widgets: 0
    property bool running: false
    property var hostServices: ({})

    readonly property var network: hostServices.network?.moduleEnabled ? hostServices.network : networkLoader.item
    readonly property var bluetooth: hostServices.bluetooth ?? bluetoothLoader.item
    readonly property var nightlight: hostServices.nightlight ?? nightlightLoader.item
    readonly property var audio: hostServices.audio ?? audioLoader.item
    readonly property var battery: hostServices.battery ?? batteryLoader.item
    readonly property var brightness: brightnessLoader.item

    readonly property bool wifiReady: network?.available === true && network.hasWifi
    // The gamma capability is checked only after the panel opens (panelOpened).
    property bool gammaRequested: false
    property bool gammaPending: false
    readonly property bool nightlightReady: nightlight?.available === true
        && (nightlight.active || gammaLoader.item?.supported !== false)
    readonly property bool probingGamma: gammaLoader.item?.busy === true
    readonly property var outputs: audio ? audio.outputs.filter(node => node.ready && node.name !== "auto_null") : []
    readonly property var inputs: audio?.inputs ? audio.inputs.filter(node => node.ready && node.name !== "auto_null") : []
    readonly property var streams: audio?.streams ? audio.streams.filter(node => node.ready && node.audio) : []
    readonly property bool volumeReady: audio?.sinkReady === true && audio.sink?.name !== "auto_null"
    readonly property bool inputReady: audio?.sourceReady === true && audio.source?.name !== "auto_null"
    readonly property bool hasControls: !!(wifiReady || bluetooth?.available || nightlightReady || volumeReady
        || outputs.length || inputReady || inputs.length || streams.length || brightness?.available || battery?.available)

    function attach(services: var): void {
        hostServices = services;
        widgets++;
        running = true;
    }

    function detach(): void {
        widgets--;
        // A layout rebuild can replace all widgets in one turn.
        if (widgets === 0)
            Qt.callLater(controls.stopIfUnused);
    }

    // The panel calls this when it opens, however it was opened (click, IPC or shortcut), and calls
    // panelClosed when it goes away. The check runs once per opening: at once, or as soon as the Night
    // Light tool reports in while the panel is still open. It never runs on close or on a timer.
    function panelOpened(): void {
        gammaPending = true;
        checkGamma();
    }

    function panelClosed(): void {
        gammaPending = false;
    }

    // A running Night Light needs no check.
    function checkGamma(): void {
        if (!running || !gammaPending || nightlight?.available !== true)
            return;
        gammaPending = false;
        if (nightlight.active)
            return;
        if (gammaLoader.item)
            gammaLoader.item.refresh();
        else
            gammaRequested = true;
    }

    function stopIfUnused(): void {
        if (widgets !== 0)
            return;
        running = false;
        gammaRequested = false;
        gammaPending = false;
        hostServices = {};
    }

    // The Night Light tool may report in after the panel opened.
    Connections {
        target: controls.nightlight
        ignoreUnknownSignals: true
        function onAvailableChanged(): void {
            controls.checkGamma();
        }
    }

    Loader {
        id: networkLoader
        active: controls.running && !controls.hostServices.network?.moduleEnabled
        sourceComponent: NetworkService { moduleEnabled: true }
    }

    Loader {
        id: bluetoothLoader
        active: controls.running && !controls.hostServices.bluetooth
        sourceComponent: BluetoothService { settings: ({}) }
    }

    Loader {
        id: nightlightLoader
        property bool stopping: false
        readonly property bool needed: controls.running && !controls.hostServices.nightlight
        active: needed || stopping
        sourceComponent: NightlightService {
            settings: ({})
            moduleEnabled: nightlightLoader.needed
            onActiveChanged: nightlightLoader.stopping = active
        }
    }

    Loader {
        id: gammaLoader
        active: controls.running && controls.gammaRequested
        sourceComponent: GammaProbe {}
    }

    Loader {
        id: audioLoader
        active: controls.running && !controls.hostServices.audio
        // The optional PipeWire import is confined to the audio service.
        source: Qt.resolvedUrl("../../core/AudioService.qml")
    }

    Loader {
        id: batteryLoader
        active: controls.running && !controls.hostServices.battery
        sourceComponent: SysfsService { settings: ({}) }
    }

    Loader {
        id: brightnessLoader
        active: controls.running
        sourceComponent: Backlight {}
    }
}
