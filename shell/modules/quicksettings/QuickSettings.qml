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
    readonly property bool probeNeeded: running && nightlight?.available === true && !nightlight.active
    readonly property bool nightlightReady: nightlight?.available === true
        && (nightlight.active || gammaLoader.item?.supported === true)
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

    function stopIfUnused(): void {
        if (widgets !== 0)
            return;
        running = false;
        hostServices = {};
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
        active: controls.running
        sourceComponent: GammaProbe { needed: controls.probeNeeded }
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
