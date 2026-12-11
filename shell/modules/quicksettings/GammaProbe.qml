import QtQuick
import qs.core

Item {
    id: probe

    required property bool needed
    property bool supported: false
    readonly property bool busy: runner.busy
    readonly property url helper: Qt.resolvedUrl("gamma_probe.py")

    function refresh(): void {
        const url = helper.toString();
        if (needed && url.startsWith("file:///"))
            runner.run(["-I", decodeURIComponent(url.slice(7))]);
    }

    onNeededChanged: refresh()

    LocalRunner {
        id: runner
        executable: "/usr/bin/python3"
        timeoutMs: 2500
        onCheckedChanged: if (checked && exists) probe.refresh()
        onFinished: code => probe.supported = code === 0
    }

    Timer {
        interval: 30000
        repeat: true
        running: probe.needed && runner.exists
        onTriggered: probe.refresh()
    }
}
