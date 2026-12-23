pragma ComponentBehavior: Bound
import QtQuick
import Qt.labs.folderlistmodel
import Quickshell
import Quickshell.Io
import "MonitorModel.js" as Model

Item {
    id: service
    required property var settings
    property string drmDirectory: "/sys/class/drm"
    property int generation: 0
    property bool launched: false // The first query has no previous launch to wait for.
    property int backoff: 0 // Failure wait, counted by sinceFailure.
    property int retryDelay: 30000
    property int tickTolerancePercent: 10 // A timer tick may come this much of the wait before it.
    property var nvidiaCards: []
    // Declared in the module settings: nothing is executed to find out what is installed.
    readonly property bool nvidiaEnabled: settings.nvidia === true
    property bool pending: false
    property bool starting: false
    property bool startFailed: false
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

    function refresh(tick: bool): void {
        generation++;
        if (!nvidiaEnabled || startFailed || pending || process.running || sinceFailure.elapsedMs() < backoff) return;
        // NVIDIA queries can wake a suspended dGPU, even when sysfs is available.
        // Timer ticks drift (coarse timers up to 5 %, and each tick is served late by a different
        // amount): without a tolerance larger than that, a tick that lands just short of the wait
        // is skipped and the query waits for the next one (5 s become 10 s).
        // Only ticks get it; any other request keeps the full wait.
        const wait = Math.max(5, Model.interval(settings.interval)) * 1000;
        const slack = tick === true ? wait * tickTolerancePercent / 100 : 0;
        if (launched && sinceLaunch.elapsedMs() + slack < wait) return;
        launched = true;
        sinceLaunch.restartMs();
        pending = true;
        starting = true;
        failed = false;
        output = "";
        remaining = 16384;
        deadline.restart();
        process.running = true;
    }
    function configure(): void {
        if (!nvidiaEnabled) {
            nvidiaCards = [];
            return;
        }
        backoff = 0;
        retryDelay = 30000;
        startFailed = false;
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
        // The declaration can be withdrawn while a query is in flight.
        nvidiaCards = nvidiaEnabled && !failed && code === 0 ? Model.nvidia(output) : [];
        if (nvidiaEnabled && !nvidiaCards.length) {
            backoff = retryDelay;
            sinceFailure.restartMs();
            retryDelay = Math.min(300000, retryDelay * 2);
        } else {
            retryDelay = 30000;
            backoff = 0;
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
    function launchFailed(): void {
        // Missing or not executable: retrying would only repeat Quickshell's warning.
        starting = false;
        startFailed = true;
        complete(-1);
    }
    onNvidiaEnabledChanged: configure()
    Component.onCompleted: refresh()
    Component.onDestruction: {
        if (process.running && Number(process.processId) > 0) process.signal(9);
    }
    // Monotonic: setting the system clock neither skips nor stretches a wait.
    ElapsedTimer { id: sinceLaunch }
    ElapsedTimer { id: sinceFailure }
    Timer {
        interval: Model.interval(service.settings.interval) * 1000
        running: true
        repeat: true
        onTriggered: service.refresh(true)
    }
    Timer { id: deadline; interval: 1500; onTriggered: service.abort() }
    Process {
        id: process
        command: ["/usr/bin/nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu",
                  "--format=csv,noheader,nounits"]
        environment: ({LC_ALL: "C", LANG: "C"})
        stdinEnabled: false
        stdout: SplitParser { splitMarker: ""; onRead: data => service.collect(data, true) }
        stderr: SplitParser { splitMarker: ""; onRead: data => service.collect(data, false) }
        onStarted: service.starting = false
        // A launch failure stops Process without emitting exited.
        onRunningChanged: if (!running && service.starting) service.launchFailed()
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
