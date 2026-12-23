import QtQuick
import qs.core
import "../../core/HardwareModel.js" as Model

Item {
    id: backlight

    // True only while a controls panel is open. Nothing runs before: neither the brightness tool is looked
    // for nor read at startup (this item exists from the start); the first refresh() probes it through run().
    property bool watching: false
    property var reading: null
    property bool dragging: false
    property bool writing: false
    property int pendingPercent: -1
    property string messageKey: ""
    readonly property string message: I18n.t(messageKey)
    readonly property bool available: reading !== null
    readonly property bool busy: runner.busy
    readonly property var options: ["--machine-readable", "--class=backlight"]

    function refresh(): void {
        if (!dragging)
            runner.run(options.concat(["info"]));
    }

    // Each opening of the panel reads once at once; the timer below repeats it while the panel stays open.
    onWatchingChanged: if (watching) refresh()

    function change(percent: real): void {
        if (!available || writing || !Number.isFinite(percent))
            return;
        pendingPercent = percent === reading.percent ? -1 : Math.max(1, Math.min(100, Math.round(percent)));
        writePending();
    }

    function writePending(): void {
        if (pendingPercent < 0 || dragging || busy)
            return;
        writing = runner.run(options.concat(["--device", reading.device, "--min-value=1", "set", pendingPercent + "%"]));
        if (writing)
            pendingPercent = -1;
    }

    onDraggingChanged: if (!dragging && pendingPercent >= 0) writeLater.start()

    // A Timer child instead of a deferred call: it is dropped with the slider's backend.
    Timer {
        id: writeLater
        interval: 0
        onTriggered: backlight.writePending()
    }

    function parse(data: string): var {
        const fields = data.trim().split(",");
        if (fields.length !== 5 || fields[1] !== "backlight" || !Model.deviceName(fields[0]))
            return null;
        const percent = Model.brightness({brightness: fields[2], max_brightness: fields[4]});
        return percent === null ? null : {device: fields[0], percent: percent};
    }

    LocalRunner {
        id: runner
        executable: "/usr/bin/brightnessctl"
        onFinished: (code, data) => {
            const next = code === 0 ? backlight.parse(data) : null;
            if (backlight.writing) {
                backlight.writing = false;
                backlight.messageKey = next === null ? "brightness.failed" : "";
                // Restore the previous slider value after a failed write.
                backlight.reading = next ?? Object.assign({}, backlight.reading);
                if (next === null)
                    backlight.refresh();
            } else if (backlight.pendingPercent >= 0) {
                // A release during a poll takes precedence over the captured reading.
                backlight.writePending();
            } else if (!backlight.dragging) {
                backlight.reading = next;
            }
        }
    }

    Timer {
        interval: 10000
        repeat: true
        running: backlight.watching && !runner.missing && !backlight.dragging
        onTriggered: backlight.refresh()
    }
}
