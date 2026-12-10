import QtQuick
import Quickshell.Io
import "MonitorModel.js" as Model

Item {
    id: service
    required property var settings
    property var snapshot: null
    readonly property bool available: snapshot !== null
    FileView {
        id: memoryFile
        path: "/proc/meminfo"
        printErrors: false
        onLoaded: service.snapshot = Model.memory(text())
        onLoadFailed: service.snapshot = null
    }
    Timer {
        interval: Model.interval(service.settings.interval) * 1000
        running: true
        repeat: true
        onTriggered: memoryFile.reload()
    }
}
