import QtQuick
import "MonitorModel.js" as Model

Item {
    id: service
    required property var settings
    readonly property var readings: sensors.readings
    readonly property bool available: readings.length > 0
    readonly property real temperature: available ? Math.max(...readings.map(row => row.temperature)) : 0
    readonly property string severity: Model.severity(temperature)
    SensorSource { id: sensors }
    Timer {
        interval: Model.interval(service.settings.interval) * 1000
        running: true
        repeat: true
        onTriggered: sensors.generation++
    }
}
