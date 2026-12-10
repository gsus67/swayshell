pragma ComponentBehavior: Bound
import QtQuick
import Qt.labs.folderlistmodel
import Quickshell.Io
import "MonitorModel.js" as Model

// Only kernel hwmon paths and tempN_input files; no commands or user supplied paths.
Item {
    id: source
    property string directory: "/sys/class/hwmon"
    property bool cpuOnly: true
    property int generation: 0
    readonly property var readings: {
        let values = [];
        for (let i = 0; i < devices.count; i++) {
            const device = devices.itemAt(i);
            if (device) values = values.concat(device.readings);
        }
        return values;
    }
    FolderListModel {
        id: folders
        folder: "file://" + source.directory
        nameFilters: ["hwmon*"]
        // Qt follows directory symlinks here, including /sys/class/hwmon.
        // Covered by synthetic-symlink and live-sysfs integration tests.
        showDirs: true
        showFiles: false
        showDotAndDotDot: false
        showHidden: false
    }
    Repeater {
        id: devices
        model: folders
        delegate: Item {
            id: device
            required property string fileName
            readonly property string directory: source.directory + "/" + fileName
            property string driver: ""
            readonly property bool accepted: !source.cpuOnly || Model.cpuSensor(driver)
            readonly property var readings: {
                const values = [];
                if (!accepted) return values;
                for (let i = 0; i < sensors.count; i++) {
                    const sensor = sensors.itemAt(i);
                    if (sensor && sensor.value !== null)
                        values.push({name: driver.trim() + " · " + sensor.fileName,
                                     temperature: sensor.value});
                }
                return values;
            }
            FileView {
                id: nameFile
                path: device.directory + "/name"
                printErrors: false
                onLoaded: device.driver = text().trim()
                onLoadFailed: device.driver = ""
            }
            Connections {
                target: source
                function onGenerationChanged() { nameFile.reload(); }
            }
            FolderListModel {
                id: inputs
                folder: device.accepted ? "file://" + device.directory : ""
                nameFilters: ["temp*_input"]
                showDirs: false
                showDotAndDotDot: false
            }
            Repeater {
                id: sensors
                model: inputs
                delegate: Item {
                    id: sensor
                    required property string fileName
                    property var value: null
                    FileView {
                        id: input
                        path: /^temp[0-9]+_input$/.test(sensor.fileName)
                              ? device.directory + "/" + sensor.fileName : ""
                        printErrors: false
                        onLoaded: sensor.value = Model.temperature(text(), 1000)
                        onLoadFailed: sensor.value = null
                    }
                    Connections {
                        target: source
                        function onGenerationChanged() { input.reload(); }
                    }
                }
            }
        }
    }
}
