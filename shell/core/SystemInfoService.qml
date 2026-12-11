import QtQuick
import Quickshell
import Quickshell.Io
import qs.core
import "AboutModel.js" as About

// Información del sistema con fastfetch y filas de respaldo locales.
Item {
    id: info

    required property string configDir
    readonly property string configPath: configDir + "/fastfetch.jsonc"
    readonly property bool hasFastfetch: fastfetch.exists
    property bool configReady: false
    property string osName: ""
    property string kernelName: ""
    property string cpuName: ""
    property real memory: 0
    readonly property var rows: About.fallbackRows({
        os: osName, kernel: kernelName, cpu: cpuName, memory: memory
    })

    function open(): bool {
        if (!hasFastfetch) return false;
        const command = ["/usr/bin/foot", "-a", "swayshell-about", "--hold", "/usr/bin/fastfetch"];
        Quickshell.execDetached(configReady ? command.concat(["-c", configPath]) : command);
        return true;
    }

    FileView {
        id: fastfetchFile

        path: info.configPath
        preload: true
        printErrors: false
        onLoaded: info.configReady = true
        onSaved: info.configReady = true
        onLoadFailed: error => {
            info.configReady = false;
            if (error === FileViewError.FileNotFound)
                Qt.callLater(() => {
                    if (!info.configReady)
                        setText(About.fastfetchConfig({
                            accent: String(Theme.accent), text: String(Theme.text), muted: String(Theme.muted)
                        }));
                });
        }
    }

    FileView {
        id: osRelease

        path: "/etc/os-release"
        preload: true
        printErrors: false
        onLoaded: info.osName = About.osReleaseName(text())
    }

    FileView {
        id: kernel

        path: "/proc/sys/kernel/osrelease"
        preload: true
        printErrors: false
        onLoaded: info.kernelName = text().trim()
    }

    FileView {
        id: cpuinfo

        path: "/proc/cpuinfo"
        preload: true
        printErrors: false
        onLoaded: info.cpuName = About.cpuModel(text())
    }

    FileView {
        id: meminfo

        path: "/proc/meminfo"
        preload: true
        printErrors: false
        onLoaded: info.memory = About.memoryInfo(text())
    }

    LocalRunner { id: fastfetch; executable: "/usr/bin/fastfetch" }
}
