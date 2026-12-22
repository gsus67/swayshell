pragma ComponentBehavior: Bound
import QtQuick
import qs.core as Core
import Qt.labs.folderlistmodel
import Quickshell.Io
import "HardwareModel.js" as Model

Item {
    id: service
    required property var settings
    property bool batteryMode: true
    property double nextWrite: 0
    // When nextWrite was set: a clock that reads earlier than this was set back.
    property double writeMarkedAt: 0
    property int writeRetry: 30000
    property string directory: batteryMode ? "/sys/class/power_supply" : "/sys/class/backlight"
    property string messageKey: ""
    readonly property string message: Core.I18n.t(messageKey)
    property var entries: []
    function updateEntries(): void {
        const result = [];
        for (let i = 0; i < sources.count; i++) {
            const entry = sources.itemAt(i);
            if (entry && entry.reader && entry.reader.row !== null)
                result.push(Object.assign({name: entry.fileName}, entry.reader.row));
        }
        if (JSON.stringify(entries) !== JSON.stringify(result)) entries = result;
    }
    readonly property bool available: entries.length > 0
    readonly property int percent: available ? entries[0].percent : 0
    // The brightness tool is not looked for before the first write: that run() probes it then.
    readonly property bool writable: !batteryMode && writerLoader.item !== null && !writerLoader.item.missing
    readonly property bool writing: writerLoader.item?.busy ?? false

    function adjust(direction): void {
        writeBrightness(direction, false);
    }

    function change(percent: var): bool {
        return percent !== service.percent && writeBrightness(percent, true);
    }

    function writeBrightness(value: var, absolute: bool): bool {
        if (!available || !writable || writing)
            return false;
        const name = entries[0].name;
        const args = absolute ? Model.brightnessSetArgs(name, value) : Model.brightnessArgs(name, value);
        if (args === null)
            return false;
        // Set back, the clock would stretch the wait up to the old time: drop it.
        if (Date.now() < writeMarkedAt)
            nextWrite = 0;
        if (Date.now() < nextWrite) {
            messageKey = "brightness.retry";
            return false;
        }
        if (writerLoader.item.run(args))
            return true;
        messageKey = "brightness.start_failed";
        return false;
    }
    Loader {
        id: writerLoader
        active: !service.batteryMode
        sourceComponent: LocalRunner {
            executable: "/usr/bin/brightnessctl"
            onFinished: (code, data) => {
                if (code !== 0 && missing) {
                    // The first write looked for the tool and found none: say so, with no permission wait.
                    service.messageKey = "brightness.missing";
                } else if (code !== 0) {
                    service.messageKey = "brightness.permission";
                    service.writeMarkedAt = Date.now();
                    service.nextWrite = service.writeMarkedAt + service.writeRetry;
                    service.writeRetry = Math.min(300000, service.writeRetry * 2);
                } else {
                    service.messageKey = ""; service.nextWrite = 0; service.writeRetry = 30000;
                }
                for (let i = 0; i < sources.count; i++) {
                    const entry = sources.itemAt(i);
                    if (entry && entry.reader) entry.reader.reload();
                }
            }
        }
    }
    FolderListModel {
        id: folders
        folder: "file://" + service.directory
        showFiles: false
        showDotAndDotDot: false
    }
    Repeater {
        id: sources
        model: folders
        onItemAdded: Qt.callLater(service.updateEntries)
        onItemRemoved: Qt.callLater(service.updateEntries)
        delegate: Item {
            id: entry
            required property string fileName
            readonly property var reader: loader.item
            Loader {
                id: loader
                active: Model.deviceName(entry.fileName)
                sourceComponent: Item {
                    id: source
                    readonly property string base: service.directory + "/" + entry.fileName + "/"
                    property var values: ({})
                    property var row: null
                    onValuesChanged: {
                        const percent = service.batteryMode ? null : Model.brightness(values);
                        const next = service.batteryMode ? Model.battery(values, entry.fileName)
                            : percent === null ? null : ({percent: percent});
                        if (JSON.stringify(row) !== JSON.stringify(next)) row = next;
                    }
                    onRowChanged: Qt.callLater(service.updateEntries)
                    function reload(): void {
                        for (let i = 0; i < files.count; i++) files.objectAt(i).reload();
                    }
                    Instantiator {
                        id: files
                        model: service.batteryMode ? ["type", "present", "scope", "capacity", "status", "energy_now", "energy_full", "power_now", "charge_now", "charge_full", "current_now"]
                            : ["brightness", "max_brightness"]
                        delegate: FileView {
                            required property string modelData
                            path: source.base + modelData
                            printErrors: false
                            function update(value): void {
                                if (source.values[modelData] === value) return;
                                const next = Object.assign({}, source.values);
                                next[modelData] = value;
                                source.values = next;
                            }
                            onLoaded: update(text().slice(0, 128))
                            onLoadFailed: update("")
                        }
                    }
                    Timer {
                        interval: source.row === null ? 30000 : Model.interval(service.settings.interval) * 1000
                        running: true; repeat: true
                        onTriggered: source.reload()
                    }
                }
            }
        }
    }
}
