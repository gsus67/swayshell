pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Io
import "NetworkModel.js" as Model

Scope {
    id: measurements

    required property bool monitoring
    required property var connection
    property bool paused: false
    property int liveInterval: 2000
    readonly property string ifname: connection && connection.name ? connection.name : ""
    readonly property string address: {
        const found = (connection && connection.address ? connection.address : []).find(Model.validAddress);
        return found ? found.split("/")[0] : "";
    }
    readonly property string gateway: (connection && connection.gateway ? connection.gateway : [])
        .find(value => value && Model.validGateway(value)) || ""
    readonly property string shownAddress: Model.shownAddress(connection && connection.address ? connection.address : [])
    readonly property string shownGateway: Model.shownGateway(connection && connection.gateway ? connection.gateway : [])
    readonly property string link: [ifname, address, gateway].join("/")
    property bool initialized: false
    readonly property bool measurable: Model.validIfname(ifname)
    readonly property bool liveReady: monitoring && measurable && gateway !== ""
    property var sample: null
    property var liveWindow: null
    readonly property var result: liveWindow
    readonly property string pingText: Model.formatLatency(liveWindow)
    readonly property string lossText: Model.formatLoss(liveWindow)
    readonly property string receivingText: Model.formatTraffic(sample, "rxRate", true)
    readonly property string sendingText: Model.formatTraffic(sample, "txRate", true)
    readonly property string downloadedText: Model.formatTraffic(sample, "rx", false)
    readonly property string uploadedText: Model.formatTraffic(sample, "tx", false)

    Component.onCompleted: initialized = true

    Component.onDestruction: {
        stopProcess(liveProbe);
    }

    onLinkChanged: {
        sample = null;
        if (initialized) {
            resetPing();
            runLiveProbe();
        }
    }

    onMonitoringChanged: {
        if (initialized && !monitoring)
            resetPing();
    }

    onPausedChanged: {
        if (initialized && paused) {
            liveProbe.link = "";
            stopProcess(liveProbe);
        }
    }

    function stopProcess(proc) {
        if (!proc || !proc.running)
            return;
        if (Number(proc.processId) > 0)
            proc.signal(9);
        else
            proc.running = false;
    }

    function resetPing() {
        liveProbe.link = "";
        stopProcess(liveProbe);
        liveWindow = null;
    }

    function runLiveProbe() {
        if (!liveReady || liveProbe.running || paused)
            return;
        const args = Model.pingArgs(ifname, gateway, 1);
        if (!args.length)
            return;
        liveProbe.link = link;
        liveProbe.output = "";
        liveProbe.command = args;
        liveProbe.running = true;
    }

    FileView {
        id: counters
        path: "/proc/net/dev"
        preload: true
        printErrors: false
        onLoaded: if (measurements.monitoring && measurements.ifname) {
            measurements.sample = Model.trafficSample(measurements.sample,
                Model.trafficCounters(text(), measurements.ifname), Date.now());
        }
        onLoadFailed: measurements.sample = null
    }

    Timer {
        interval: 1000
        repeat: true
        running: measurements.monitoring && measurements.ifname !== ""
        onTriggered: counters.reload()
    }

    Timer {
        id: liveTimer
        interval: measurements.liveInterval
        repeat: true
        triggeredOnStart: true
        running: measurements.liveReady && !measurements.paused
        onTriggered: measurements.runLiveProbe()
    }

    Process {
        id: liveProbe
        property string link: ""
        property string output: ""
        stdinEnabled: false
        environment: ({LC_ALL: "C"})
        stdout: SplitParser {
            splitMarker: ""
            onRead: data => {
                if (liveProbe.output.length + data.length <= 4096)
                    liveProbe.output += data;
            }
        }
        onExited: (code, status) => {
            if (!measurements.liveReady || link !== measurements.link || status !== 0 || code >= 2)
                return;
            const parsed = Model.pingSample(output);
            if (parsed)
                measurements.liveWindow = Model.pingWindow(measurements.liveWindow, parsed);
        }
    }
}
