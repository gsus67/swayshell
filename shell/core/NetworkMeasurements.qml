pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Io
import "NetworkModel.js" as Model

Scope {
    id: measurements

    required property bool monitoring
    required property var connection
    property int liveInterval: 2000
    property int internetHoldMs: 10000
    property int speedDownloadBytes: 25000000
    property int speedUploadBytes: 5000000
    property int speedTimeoutSeconds: 10
    readonly property string ifname: connection && connection.name ? connection.name : ""
    readonly property string address: {
        const found = (connection && connection.address ? connection.address : []).find(Model.validAddress);
        return found ? found.split("/")[0] : "";
    }
    readonly property string gateway: (connection && connection.gateway ? connection.gateway : [])
        .find(value => value && Model.validGateway(value)) || ""
    readonly property string link: [ifname, address, gateway].join("/")
    property bool manualActive: false
    property bool initialized: false
    readonly property bool measuring: manualActive || probe.running
    readonly property bool measurable: Model.validIfname(ifname)
    readonly property bool liveReady: monitoring && measurable && gateway !== ""
    property var sample: null
    property var liveWindow: null
    property var routerResult: null
    property var internetResult: null
    property var downloadSpeed: null
    property var uploadSpeed: null
    readonly property var result: Model.activePingResult(internetResult, routerResult, liveWindow)
    readonly property string pingText: Model.formatLatency(Model.activePingResult(internetResult, routerResult, liveWindow))
    readonly property string lossText: Model.formatLoss(Model.activePingResult(internetResult, routerResult, liveWindow))
    readonly property string receivingText: Model.formatTraffic(sample, "rxRate", true)
    readonly property string sendingText: Model.formatTraffic(sample, "txRate", true)
    readonly property string downloadedText: Model.formatTraffic(sample, "rx", false)
    readonly property string uploadedText: Model.formatTraffic(sample, "tx", false)
    readonly property string downloadSpeedText: Model.formatSpeed(downloadSpeed)
    readonly property string uploadSpeedText: Model.formatSpeed(uploadSpeed)

    Component.onCompleted: initialized = true

    Component.onDestruction: {
        stopProcess(liveProbe);
        stopProcess(probe);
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

    function stopProcess(proc) {
        if (!proc || !proc.running)
            return;
        if (Number(proc.processId) > 0)
            proc.signal(9);
        else
            proc.running = false;
    }

    function resetPing() {
        internetHold.stop();
        manualActive = false;
        probe.pending = false;
        probe.phase = "";
        probe.uploadBytes = 0;
        probe.stdinEnabled = false;
        liveProbe.link = "";
        probe.link = "";
        stopProcess(liveProbe);
        stopProcess(probe);
        liveWindow = null;
        routerResult = null;
        internetResult = null;
        downloadSpeed = null;
        uploadSpeed = null;
    }

    function finishManual(keepPing) {
        probe.phase = "";
        probe.uploadBytes = 0;
        probe.stdinEnabled = false;
        if (!keepPing) {
            routerResult = null;
            internetResult = null;
        }
        if (liveReady && (internetResult || routerResult))
            internetHold.restart();
        manualActive = false;
    }

    function measure() {
        if (!monitoring || !measurable || measuring)
            return;
        internetHold.stop();
        manualActive = true;
        liveProbe.link = "";
        stopProcess(liveProbe);
        routerResult = null;
        internetResult = null;
        downloadSpeed = null;
        uploadSpeed = null;
        probe.link = link;
        if (!runProbe(gateway || "1.1.1.1", gateway ? "router" : "internet"))
            manualActive = false;
    }

    function runProbe(address, phase) {
        const args = Model.pingArgs(ifname, address);
        if (!args.length)
            return false;
        probe.phase = phase;
        probe.uploadBytes = 0;
        probe.stdinEnabled = false;
        probe.output = "";
        probe.pending = true;
        probe.command = args;
        probe.running = true;
        return true;
    }

    function runSpeedProbe(direction) {
        const bytes = direction === "upload" ? speedUploadBytes : speedDownloadBytes;
        const args = Model.speedArgs(ifname, direction, bytes, speedTimeoutSeconds);
        if (!args.length)
            return false;
        probe.phase = direction;
        probe.uploadBytes = direction === "upload" ? bytes : 0;
        probe.stdinEnabled = direction === "upload";
        probe.output = "";
        probe.pending = true;
        probe.command = args;
        probe.running = true;
        return true;
    }

    function runLiveProbe() {
        if (!liveReady || liveProbe.running || measuring || internetHold.running)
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
        running: measurements.liveReady && !measurements.measuring && !internetHold.running
        onTriggered: measurements.runLiveProbe()
    }

    Timer {
        id: internetHold
        interval: measurements.internetHoldMs
        repeat: false
        onTriggered: {
            measurements.internetResult = null;
            measurements.routerResult = null;
        }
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

    Process {
        id: probe
        property string phase: ""
        property int uploadBytes: 0
        property bool pending: false
        property string link: ""
        property string output: ""
        stdinEnabled: false
        environment: ({LC_ALL: "C"})
        stdout: SplitParser {
            splitMarker: ""
            onRead: data => {
                if (probe.output.length + data.length <= 4096)
                    probe.output += data;
            }
        }
        onStarted: {
            probe.pending = false;
            if (probe.phase === "upload" && probe.uploadBytes > 0) {
                probe.write("0".repeat(probe.uploadBytes));
                probe.stdinEnabled = false;
            }
        }
        onRunningChanged: if (!probe.running && probe.pending) {
            probe.pending = false;
            measurements.finishManual(probe.phase === "download" || probe.phase === "upload");
        }
        onExited: (code, status) => {
            const currentPhase = probe.phase;
            if (!measurements.monitoring || probe.link !== measurements.link || status !== 0) {
                const keepPing = measurements.monitoring && probe.link === measurements.link
                    && (currentPhase === "download" || currentPhase === "upload");
                measurements.finishManual(keepPing);
                return;
            }
            if (currentPhase === "router") {
                measurements.routerResult = code < 2 ? Model.pingSample(probe.output) : null;
                if (!measurements.runProbe("1.1.1.1", "internet"))
                    measurements.finishManual(false);
            } else if (currentPhase === "internet") {
                measurements.internetResult = code < 2 ? Model.pingSample(probe.output) : null;
                if (!measurements.runSpeedProbe("download"))
                    measurements.finishManual(true);
            } else if (currentPhase === "download") {
                const parsed = Model.speedSample(probe.output);
                if (parsed !== null && (code === 0 || (code === 28 && parsed > 0)))
                    measurements.downloadSpeed = parsed;
                if (!measurements.runSpeedProbe("upload"))
                    measurements.finishManual(true);
            } else if (currentPhase === "upload") {
                const parsed = Model.speedSample(probe.output);
                if (parsed !== null && (code === 0 || (code === 28 && parsed > 0)))
                    measurements.uploadSpeed = parsed;
                measurements.finishManual(true);
            } else {
                measurements.finishManual(false);
            }
        }
    }
}
