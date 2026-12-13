pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Io
import "SpeedModel.js" as SpeedModel

Scope {
    id: speed

    property string ifname: ""
    property string linkKey: ""
    property int phaseTimeoutMs: 30000
    property int loadedIntervalMs: 400
    property int unloadedCount: 20
    property var downloadRamp: SpeedModel.downloadRamp()
    property var uploadRamp: SpeedModel.uploadRamp()

    // States: idle, latency, download, upload, done, error, cancelled.
    property string state: "idle"
    property string errorKey: ""
    readonly property bool running: state === "latency" || state === "download" || state === "upload"
    readonly property bool canStart: SpeedModel.validIfname(ifname)

    property var liveDownloadMbps: null
    property var liveUploadMbps: null
    property var downloadMbps: null
    property var uploadMbps: null
    property int downloadScaleMax: 100
    property int uploadScaleMax: 100
    readonly property var displayedDownloadMbps: state === "download" ? liveDownloadMbps
        : (downloadMbps !== null ? downloadMbps : liveDownloadMbps)
    readonly property var displayedUploadMbps: state === "upload" ? liveUploadMbps
        : (uploadMbps !== null ? uploadMbps : liveUploadMbps)
    readonly property string downloadSpeedText: SpeedModel.formatMbps(downloadMbps)
    readonly property string uploadSpeedText: SpeedModel.formatMbps(uploadMbps)

    property var unloadedLatency: []
    property var downloadLatency: []
    property var uploadLatency: []
    readonly property var unloadedMedianMs: SpeedModel.median(unloadedLatency)
    readonly property var unloadedJitterMs: SpeedModel.jitter(unloadedLatency)
    readonly property var downloadLatencyMedianMs: SpeedModel.median(downloadLatency)
    readonly property var downloadLatencyJitterMs: SpeedModel.jitter(downloadLatency)
    readonly property var uploadLatencyMedianMs: SpeedModel.median(uploadLatency)
    readonly property var uploadLatencyJitterMs: SpeedModel.jitter(uploadLatency)

    property var downloadTable: []
    property var uploadTable: []
    property var server: null

    property bool initialized: false
    property int runId: 0
    property bool pendingRestart: false
    property bool phaseTimedOut: false
    property int tierIndex: 0
    property int repeatIndex: 0
    property bool tierHitThreshold: false
    property var allDownloadPoints: []
    property var allUploadPoints: []

    Component.onCompleted: initialized = true
    Component.onDestruction: stopAll()

    onLinkKeyChanged: {
        if (initialized)
            reset();
    }

    function stopProcess(proc) {
        if (!proc || !proc.running)
            return;
        if (Number(proc.processId) > 0)
            proc.signal(9);
        else
            proc.running = false;
    }

    function stopAll() {
        phaseTimer.stop();
        loadedTimer.stop();
        metaProbe.runId = 0;
        metaProbe.pending = false;
        metaProbe.output = "";
        stopProcess(metaProbe);
        mainProbe.runId = 0;
        mainProbe.pending = false;
        mainProbe.phase = "";
        mainProbe.uploadBytes = 0;
        mainProbe.stdinEnabled = false;
        stopProcess(mainProbe);
        loadedProbe.runId = 0;
        loadedProbe.pending = false;
        loadedProbe.phase = "";
        stopProcess(loadedProbe);
    }

    function clearResults() {
        errorKey = "";
        liveDownloadMbps = null;
        liveUploadMbps = null;
        downloadMbps = null;
        uploadMbps = null;
        downloadScaleMax = 100;
        uploadScaleMax = 100;
        unloadedLatency = [];
        downloadLatency = [];
        uploadLatency = [];
        downloadTable = [];
        uploadTable = [];
        allDownloadPoints = [];
        allUploadPoints = [];
        server = null;
        tierIndex = 0;
        repeatIndex = 0;
        tierHitThreshold = false;
        phaseTimedOut = false;
    }

    function start() {
        if (!canStart)
            return false;
        pendingRestart = false;
        runId++;
        stopAll();
        clearResults();
        if (metaProbe.running || mainProbe.running || loadedProbe.running) {
            pendingRestart = true;
            state = "latency";
            return true;
        }
        return beginRun();
    }

    function beginRun() {
        if (!canStart) {
            state = "error";
            errorKey = "network.speed_phase_error";
            return false;
        }
        state = "latency";
        phaseTimedOut = false;
        phaseTimer.restart();
        const args = SpeedModel.metaArgs(ifname, 8);
        if (!args.length)
            return startUnloadedLatency();
        metaProbe.runId = runId;
        metaProbe.output = "";
        metaProbe.overflow = false;
        metaProbe.pending = true;
        metaProbe.command = args;
        metaProbe.running = true;
        return true;
    }

    function tryResumePendingStart() {
        if (pendingRestart && !metaProbe.running && !mainProbe.running && !loadedProbe.running) {
            pendingRestart = false;
            beginRun();
        }
    }

    function cancel() {
        pendingRestart = false;
        if (!running)
            return;
        runId++;
        stopAll();
        state = "cancelled";
    }

    function reset() {
        pendingRestart = false;
        runId++;
        stopAll();
        clearResults();
        state = "idle";
    }

    function fail(key) {
        pendingRestart = false;
        runId++;
        stopAll();
        errorKey = key || "network.speed_phase_error";
        state = "error";
    }

    function startUnloadedLatency() {
        if (state !== "latency")
            return false;
        const totalRequests = Math.max(1, Math.min(24, unloadedCount)) + 1;
        const args = SpeedModel.latencyArgs(ifname, totalRequests, 20);
        if (!args.length) {
            fail("network.speed_phase_error");
            return false;
        }
        mainProbe.runId = runId;
        mainProbe.phase = "latency";
        mainProbe.bytes = 0;
        mainProbe.warmup = 1;
        mainProbe.received = 0;
        mainProbe.bytesRead = 0;
        mainProbe.uploadBytes = 0;
        mainProbe.stdinEnabled = false;
        mainProbe.pending = true;
        mainProbe.command = args;
        mainProbe.running = true;
        return true;
    }

    function startDownloadPhase() {
        state = "download";
        phaseTimedOut = false;
        tierIndex = 0;
        tierHitThreshold = false;
        allDownloadPoints = [];
        downloadTable = [];
        phaseTimer.restart();
        loadedTimer.restart();
        runNextDownloadTier();
    }

    function runNextDownloadTier() {
        if (state !== "download")
            return;
        if (phaseTimedOut || !Array.isArray(downloadRamp) || tierIndex >= downloadRamp.length) {
            finishDownloadPhase();
            return;
        }
        const tier = downloadRamp[tierIndex];
        const args = SpeedModel.downloadArgs(ifname, tier.bytes, tier.count, 25);
        if (!args.length) {
            finishDownloadPhase();
            return;
        }
        const warmup = tier.warmup || 0;
        const measuredTarget = Math.max(1, tier.count - warmup);
        downloadTable = downloadTable.concat([{
            bytes: tier.bytes,
            label: SpeedModel.formatSize(tier.bytes),
            count: 0,
            total: measuredTarget,
            points: [],
            p90: null
        }]);
        tierHitThreshold = false;
        mainProbe.runId = runId;
        mainProbe.phase = "download";
        mainProbe.bytes = tier.bytes;
        mainProbe.warmup = warmup;
        mainProbe.received = 0;
        mainProbe.bytesRead = 0;
        mainProbe.uploadBytes = 0;
        mainProbe.stdinEnabled = false;
        mainProbe.pending = true;
        mainProbe.command = args;
        mainProbe.running = true;
    }

    function finishDownloadPhase() {
        phaseTimer.stop();
        loadedTimer.stop();
        loadedProbe.runId = 0;
        loadedProbe.phase = "";
        stopProcess(loadedProbe);
        downloadMbps = SpeedModel.percentile(allDownloadPoints, 0.9);
        if (downloadMbps !== null) {
            liveDownloadMbps = downloadMbps;
            downloadScaleMax = SpeedModel.dialScale(downloadMbps, downloadScaleMax);
        }
        startUploadPhase();
    }

    function startUploadPhase() {
        state = "upload";
        phaseTimedOut = false;
        tierIndex = 0;
        repeatIndex = 0;
        tierHitThreshold = false;
        allUploadPoints = [];
        uploadTable = [];
        phaseTimer.restart();
        loadedTimer.restart();
        runNextUploadStep();
    }

    function runNextUploadStep() {
        if (state !== "upload")
            return;
        if (phaseTimedOut || !Array.isArray(uploadRamp) || tierIndex >= uploadRamp.length) {
            finishUploadPhase();
            return;
        }
        const tier = uploadRamp[tierIndex];
        if (repeatIndex === 0) {
            tierHitThreshold = false;
            uploadTable = uploadTable.concat([{
                bytes: tier.bytes,
                label: SpeedModel.formatSize(tier.bytes),
                count: 0,
                total: tier.count,
                points: [],
                p90: null
            }]);
        }
        const args = SpeedModel.uploadArgs(ifname, tier.bytes, 20);
        if (!args.length) {
            finishUploadPhase();
            return;
        }
        mainProbe.runId = runId;
        mainProbe.phase = "upload";
        mainProbe.bytes = tier.bytes;
        mainProbe.warmup = 0;
        mainProbe.received = 0;
        mainProbe.bytesRead = 0;
        mainProbe.uploadBytes = tier.bytes;
        mainProbe.stdinEnabled = true;
        mainProbe.pending = true;
        mainProbe.command = args;
        mainProbe.running = true;
    }

    function finishUploadPhase() {
        phaseTimer.stop();
        loadedTimer.stop();
        loadedProbe.runId = 0;
        loadedProbe.phase = "";
        stopProcess(loadedProbe);
        uploadMbps = SpeedModel.percentile(allUploadPoints, 0.9);
        if (uploadMbps !== null) {
            liveUploadMbps = uploadMbps;
            uploadScaleMax = SpeedModel.dialScale(uploadMbps, uploadScaleMax);
        }
        if (unloadedLatency.length === 0 && downloadMbps === null && uploadMbps === null) {
            errorKey = "network.speed_phase_error";
            state = "error";
        } else {
            state = "done";
        }
    }

    function recordBandwidthPoint(direction, mbps) {
        if (direction === "download") {
            allDownloadPoints.push(mbps);
            liveDownloadMbps = mbps;
            downloadScaleMax = SpeedModel.dialScale(mbps, downloadScaleMax);
            const rows = downloadTable.slice();
            if (tierIndex < rows.length) {
                const row = rows[tierIndex];
                const points = row.points.concat([mbps]);
                rows[tierIndex] = {
                    bytes: row.bytes,
                    label: row.label,
                    count: points.length,
                    total: row.total,
                    points: points,
                    p90: SpeedModel.percentile(points, 0.9)
                };
                downloadTable = rows;
            }
        } else if (direction === "upload") {
            allUploadPoints.push(mbps);
            liveUploadMbps = mbps;
            uploadScaleMax = SpeedModel.dialScale(mbps, uploadScaleMax);
            const rows = uploadTable.slice();
            if (tierIndex < rows.length) {
                const row = rows[tierIndex];
                const points = row.points.concat([mbps]);
                rows[tierIndex] = {
                    bytes: row.bytes,
                    label: row.label,
                    count: points.length,
                    total: row.total,
                    points: points,
                    p90: SpeedModel.percentile(points, 0.9)
                };
                uploadTable = rows;
            }
        }
    }

    function runLoadedLatency() {
        if ((state !== "download" && state !== "upload") || loadedProbe.running)
            return;
        const args = SpeedModel.latencyArgs(ifname, 1, 5);
        if (!args.length)
            return;
        loadedProbe.runId = runId;
        loadedProbe.phase = state;
        loadedProbe.bytesRead = 0;
        loadedProbe.pending = true;
        loadedProbe.command = args;
        loadedProbe.running = true;
    }

    Timer {
        id: phaseTimer
        interval: speed.phaseTimeoutMs
        repeat: false
        onTriggered: {
            if (!speed.running)
                return;
            speed.phaseTimedOut = true;
            if (speed.state === "latency") {
                if (metaProbe.running) {
                    metaProbe.runId = 0;
                    speed.stopProcess(metaProbe);
                }
                if (mainProbe.running) {
                    speed.stopProcess(mainProbe);
                } else if (speed.unloadedLatency.length === 0) {
                    speed.fail("network.speed_phase_error");
                } else {
                    speed.startDownloadPhase();
                }
            } else if (speed.state === "download") {
                if (mainProbe.running)
                    speed.stopProcess(mainProbe);
                else
                    speed.finishDownloadPhase();
            } else if (speed.state === "upload") {
                if (mainProbe.running)
                    speed.stopProcess(mainProbe);
                else
                    speed.finishUploadPhase();
            }
        }
    }

    Timer {
        id: loadedTimer
        interval: speed.loadedIntervalMs
        repeat: true
        onTriggered: speed.runLoadedLatency()
    }

    Process {
        id: metaProbe
        property int runId: 0
        property bool pending: false
        property bool overflow: false
        property string output: ""
        stdinEnabled: false
        environment: ({LC_ALL: "C", LANG: "C"})
        stdout: SplitParser {
            splitMarker: ""
            onRead: data => {
                if (metaProbe.overflow)
                    return;
                if (metaProbe.output.length + data.length > 8192) {
                    metaProbe.overflow = true;
                    metaProbe.output = "";
                    speed.stopProcess(metaProbe);
                    return;
                }
                metaProbe.output += data;
            }
        }
        onStarted: metaProbe.pending = false
        onRunningChanged: {
            if (!running && pending) {
                pending = false;
                if (metaProbe.runId === speed.runId && speed.state === "latency")
                    speed.startUnloadedLatency();
            }
            if (!running)
                speed.tryResumePendingStart();
        }
        onExited: (code, status) => {
            const active = metaProbe.runId === speed.runId && speed.state === "latency";
            const raw = metaProbe.output;
            const overflow = metaProbe.overflow;
            metaProbe.output = "";
            metaProbe.overflow = false;
            if (!active) {
                speed.tryResumePendingStart();
                return;
            }
            if (!overflow && status === 0 && code === 0)
                speed.server = SpeedModel.parseMeta(raw);
            if (speed.phaseTimedOut)
                speed.fail("network.speed_phase_error");
            else
                speed.startUnloadedLatency();
        }
    }

    Process {
        id: mainProbe
        property int runId: 0
        property string phase: ""
        property int bytes: 0
        property int warmup: 0
        property int received: 0
        property int bytesRead: 0
        property int uploadBytes: 0
        property bool pending: false
        stdinEnabled: false
        environment: ({LC_ALL: "C", LANG: "C"})
        stdout: SplitParser {
            onRead: line => {
                if (mainProbe.runId !== speed.runId || mainProbe.phase !== speed.state)
                    return;
                mainProbe.bytesRead += line.length + 1;
                if (mainProbe.bytesRead > 16384) {
                    speed.stopProcess(mainProbe);
                    return;
                }
                const timing = SpeedModel.parseTimingLine(line);
                if (!timing)
                    return;
                mainProbe.received++;
                if (mainProbe.received <= mainProbe.warmup)
                    return;
                if (mainProbe.phase === "latency") {
                    const ms = SpeedModel.latencyFromTiming(timing);
                    if (ms !== null)
                        speed.unloadedLatency = speed.unloadedLatency.concat([ms]);
                } else if (mainProbe.phase === "download" || mainProbe.phase === "upload") {
                    const point = SpeedModel.bandwidthFromTiming(mainProbe.phase, mainProbe.bytes, timing);
                    if (!point)
                        return;
                    if (point.hitThreshold)
                        speed.tierHitThreshold = true;
                    if (point.mbps !== null)
                        speed.recordBandwidthPoint(mainProbe.phase, point.mbps);
                }
            }
        }
        onStarted: {
            mainProbe.pending = false;
            if (mainProbe.phase === "upload" && mainProbe.uploadBytes > 0) {
                const chunk = "0".repeat(65536);
                let remaining = mainProbe.uploadBytes;
                while (remaining > 0) {
                    const size = Math.min(remaining, chunk.length);
                    mainProbe.write(size === chunk.length ? chunk : chunk.slice(0, size));
                    remaining -= size;
                }
                mainProbe.stdinEnabled = false;
            }
        }
        onRunningChanged: {
            if (!running && pending) {
                pending = false;
                mainProbe.uploadBytes = 0;
                mainProbe.stdinEnabled = false;
                if (mainProbe.runId === speed.runId) {
                    if (mainProbe.phase === "latency")
                        speed.fail("network.speed_phase_error");
                    else if (mainProbe.phase === "download")
                        speed.finishDownloadPhase();
                    else if (mainProbe.phase === "upload")
                        speed.finishUploadPhase();
                }
            }
            if (!running)
                speed.tryResumePendingStart();
        }
        onExited: (code, status) => {
            const active = mainProbe.runId === speed.runId && mainProbe.phase === speed.state;
            const currentPhase = mainProbe.phase;
            mainProbe.uploadBytes = 0;
            mainProbe.stdinEnabled = false;
            if (!active) {
                speed.tryResumePendingStart();
                return;
            }
            if (currentPhase === "latency") {
                if (speed.unloadedLatency.length === 0) {
                    speed.fail("network.speed_phase_error");
                    return;
                }
                speed.startDownloadPhase();
            } else if (currentPhase === "download") {
                if (speed.phaseTimedOut || speed.tierHitThreshold
                        || (speed.allDownloadPoints.length === 0 && (status !== 0 || code !== 0))) {
                    speed.finishDownloadPhase();
                } else {
                    speed.tierIndex++;
                    speed.runNextDownloadTier();
                }
            } else if (currentPhase === "upload") {
                if (speed.phaseTimedOut
                        || (speed.tierIndex === 0 && speed.repeatIndex === 0
                            && speed.allUploadPoints.length === 0 && (status !== 0 || code !== 0))) {
                    speed.finishUploadPhase();
                    return;
                }
                const tier = speed.uploadRamp[speed.tierIndex];
                speed.repeatIndex++;
                if (tier && speed.repeatIndex < tier.count) {
                    speed.runNextUploadStep();
                } else if (speed.tierHitThreshold) {
                    speed.finishUploadPhase();
                } else {
                    speed.tierIndex++;
                    speed.repeatIndex = 0;
                    speed.runNextUploadStep();
                }
            }
        }
    }

    Process {
        id: loadedProbe
        property int runId: 0
        property string phase: ""
        property int bytesRead: 0
        property bool pending: false
        stdinEnabled: false
        environment: ({LC_ALL: "C", LANG: "C"})
        stdout: SplitParser {
            onRead: line => {
                if (loadedProbe.runId !== speed.runId || loadedProbe.phase !== speed.state)
                    return;
                loadedProbe.bytesRead += line.length + 1;
                if (loadedProbe.bytesRead > 1024) {
                    speed.stopProcess(loadedProbe);
                    return;
                }
                const timing = SpeedModel.parseTimingLine(line);
                if (!timing)
                    return;
                const ms = SpeedModel.latencyFromTiming(timing);
                if (ms === null)
                    return;
                if (loadedProbe.phase === "download")
                    speed.downloadLatency = speed.downloadLatency.concat([ms]);
                else if (loadedProbe.phase === "upload")
                    speed.uploadLatency = speed.uploadLatency.concat([ms]);
            }
        }
        onStarted: loadedProbe.pending = false
        onRunningChanged: {
            if (!running && pending)
                pending = false;
            if (!running)
                speed.tryResumePendingStart();
        }
        onExited: speed.tryResumePendingStart()
    }
}
