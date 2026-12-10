import QtQuick
import Quickshell.Io
import "MonitorModel.js" as Model

Item {
    id: service
    required property var settings
    property var previous: ({})
    property var cores: []
    property var load: null
    readonly property bool available: cores.some(core => core.name === "cpu")
    readonly property int percent: available ? cores.find(core => core.name === "cpu").percent : 0
    FileView {
        id: stat
        path: "/proc/stat"
        printErrors: false
        onLoaded: {
            const current = Model.cpuStat(text());
            service.cores = Model.cpuUsage(service.previous, current, service.cores);
            if (Object.keys(current).length) service.previous = current;
        }
        // Keep the last sample through transient read failures.
        onLoadFailed: {}
    }
    FileView {
        id: loadFile
        path: "/proc/loadavg"
        printErrors: false
        onLoaded: service.load = Model.loadAverage(text())
        onLoadFailed: service.load = null
    }
    Timer {
        interval: Model.interval(service.settings.interval) * 1000
        running: true
        repeat: true
        onTriggered: { stat.reload(); loadFile.reload(); }
    }
}
