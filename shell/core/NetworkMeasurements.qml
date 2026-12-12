pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Io
import "NetworkModel.js" as Model

Scope {
    id: measurements

    required property bool monitoring
    required property var connection
    readonly property string ifname: connection?.name || ""
    readonly property string address: (connection?.address || []).find(Model.validAddress)?.split("/")[0] || ""
    readonly property string gateway: (connection?.gateway || []).find(value => value && Model.validGateway(value)) || ""
    readonly property string link: [ifname, address, gateway].join("/")
    readonly property bool measuring: probe.running
    readonly property bool measurable: Model.validIfname(ifname)
    property var sample: null
    property var routerResult: null
    property var internetResult: null
    readonly property var result: internetResult || routerResult

    onLinkChanged: {
        sample = null;
        routerResult = null;
        internetResult = null;
    }

    function measure() {
        if (!measurable || measuring)
            return;
        routerResult = null;
        internetResult = null;
        probe.link = link;
        runProbe(gateway || "1.1.1.1", !gateway);
    }

    function runProbe(address, internet) {
        probe.internet = internet;
        probe.output = "";
        probe.command = Model.pingArgs(ifname, address);
        probe.running = true;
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

    Process {
        id: probe
        property bool internet: false
        property string link: ""
        property string output: ""
        environment: ({LC_ALL: "C"})
        stdout: SplitParser {
            splitMarker: ""
            onRead: data => {
                if (probe.output.length + data.length <= 4096)
                    probe.output += data;
            }
        }
        onExited: (code, status) => {
            if (link !== measurements.link || status !== 0)
                return;
            const result = code < 2 ? Model.pingSample(output) : null;
            if (internet)
                measurements.internetResult = result;
            else {
                measurements.routerResult = result;
                measurements.runProbe("1.1.1.1", true);
            }
        }
    }
}
