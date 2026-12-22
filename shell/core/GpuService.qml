pragma ComponentBehavior: Bound
import QtQuick
import Qt.labs.folderlistmodel
import Quickshell.Io
import "MonitorModel.js" as Model

Item {
    id: service
    required property var settings
    property string drmDirectory: "/sys/class/drm"
    property int generation: 0
    property int retryDelay: 30000
    property var nvidiaCards: []
    property bool nvidiaEnabled: false
    property bool pending: false
    property bool failed: false
    property string output: ""
    property int remaining: 0
    readonly property var cards: {
        if (nvidiaCards.length) return nvidiaCards;
        const result = [];
        for (let i = 0; i < devices.count; i++) {
            const entry = devices.itemAt(i);
            const device = entry ? entry.card : null;
            if (device && device.percent !== null)
                result.push({name: device.fileName, percent: device.percent,
                    used: device.used, total: device.total, temperature: device.temperature});
        }
        return result;
    }
    readonly property bool available: cards.length > 0
    readonly property real percent: available ? cards.reduce((maximum, card) => Math.max(maximum, card.percent), 0) : 0

    function refresh(): void {
        generation++;
        if (!nvidiaEnabled || pending || process.running || queryWait.running) return;
        // NVIDIA queries can wake a suspended dGPU, even when sysfs is available.
        // Half a second short of the minimum, so the sampling tick due then finds the wait over.
        queryWait.interval = Math.max(5, Model.interval(settings.interval)) * 1000 - 500;
        queryWait.restart();
        pending = true;
        failed = false;
        output = "";
        remaining = 16384;
        deadline.restart();
        process.running = true;
    }
    function nvidiaChecked(code: int): void {
        nvidiaEnabled = code === 0;
        if (!nvidiaEnabled) return;
        // The first query starts on a sampling beat, like the others.
        sampling.restart();
        refresh();
    }
    function collect(data: string, stdout: bool): void {
        if (!pending || failed) return;
        remaining -= data.length * 4;
        if (remaining < 0) abort();
        else if (stdout) output += data;
    }
    function complete(code: int): void {
        if (!pending) return;
        deadline.stop();
        nvidiaCards = !failed && code === 0 ? Model.nvidia(output) : [];
        if (!nvidiaCards.length) {
            queryWait.interval = retryDelay;
            queryWait.restart();
            retryDelay = Math.min(300000, retryDelay * 2);
        } else {
            retryDelay = 30000;
        }
        pending = false;
        output = "";
    }
    function abort(): void {
        failed = true;
        output = "";
        nvidiaCards = [];
        if (process.running && Number(process.processId) > 0) process.signal(9);
        else { process.running = false; complete(-1); }
    }
    Component.onCompleted: refresh()
    Component.onDestruction: {
        if (process.running && Number(process.processId) > 0) process.signal(9);
    }
    Timer {
        id: sampling
        interval: Model.interval(service.settings.interval) * 1000
        running: true
        repeat: true
        onTriggered: service.refresh()
    }
    Timer { id: deadline; interval: 1500; onTriggered: service.abort() }
    // Counts elapsed time, so a clock set back cannot stretch the wait. It launches nothing: queries
    // only start with a sampling tick, which keeps them 6 s apart at 2 or 3 s and 8 s apart at 4 s.
    Timer { id: queryWait }
    // Probe once per service lifetime; absent NVIDIA tools must never be launched.
    Process {
        command: ["/usr/bin/test", "-x", "/usr/bin/nvidia-smi"]
        running: true
        stdinEnabled: false
        onExited: (code, status) => service.nvidiaChecked(status === 0 ? code : -1)
    }
    Process {
        id: process
        command: ["/usr/bin/nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu",
                  "--format=csv,noheader,nounits"]
        environment: ({LC_ALL: "C", LANG: "C"})
        stdinEnabled: false
        stdout: SplitParser { splitMarker: ""; onRead: data => service.collect(data, true) }
        stderr: SplitParser { splitMarker: ""; onRead: data => service.collect(data, false) }
        onExited: (code, status) => service.complete(status === 0 ? code : -1)
    }
    FolderListModel {
        id: folders
        folder: "file://" + service.drmDirectory
        nameFilters: ["card*"]
        showFiles: false
        showDotAndDotDot: false
    }
    Repeater {
        id: devices
        model: folders
        delegate: Item {
            id: entry
            required property string fileName
            readonly property var card: cardLoader.item
            // DRM also contains connector names such as card0-HDMI-A-1.
            FolderListModel {
                id: deviceFolder
                readonly property bool hasDevice: {
                    // FolderListModel nameFilters do not filter directories.
                    for (let i = 0; i < count; i++) {
                        if (get(i, "fileName") === "device") return true;
                    }
                    return false;
                }
                folder: /^card[0-9]+$/.test(entry.fileName)
                    ? "file://" + service.drmDirectory + "/" + entry.fileName : ""
                nameFilters: ["device"]
                showFiles: false
                showDotAndDotDot: false
            }
            Loader {
                id: cardLoader
                active: /^card[0-9]+$/.test(entry.fileName) && deviceFolder.hasDevice
                sourceComponent: Item {
                    id: device
                    readonly property string fileName: entry.fileName
                    readonly property string directory: service.drmDirectory + "/" + fileName + "/device"
                    property var percent: null
                    property var used: null
                    property var total: null
                    readonly property var temperature: sensors.readings.length
                        ? sensors.readings.reduce((maximum, row) => Math.max(maximum, row.temperature), 0) : null
                    FileView {
                        id: busy
                        path: device.directory ? device.directory + "/gpu_busy_percent" : ""
                        printErrors: false
                        onLoaded: device.percent = Model.number(text(), 100)
                        onLoadFailed: device.percent = null
                    }
                    FileView {
                        id: usedFile
                        path: device.directory ? device.directory + "/mem_info_vram_used" : ""
                        printErrors: false
                        onLoaded: device.used = Model.number(text(), Number.MAX_SAFE_INTEGER)
                        onLoadFailed: device.used = null
                    }
                    FileView {
                        id: totalFile
                        path: device.directory ? device.directory + "/mem_info_vram_total" : ""
                        printErrors: false
                        onLoaded: device.total = Model.number(text(), Number.MAX_SAFE_INTEGER)
                        onLoadFailed: device.total = null
                    }
                    SensorSource {
                        id: sensors
                        directory: device.directory + "/hwmon"
                        cpuOnly: false
                        generation: service.generation
                    }
                    Connections {
                        target: service
                        function onGenerationChanged() { busy.reload(); usedFile.reload(); totalFile.reload(); }
                    }
                }
            }
        }
    }
}
