import QtQuick
import Quickshell
import Quickshell.Io
import qs.core
import "AboutModel.js" as About

// Información del sistema con fastfetch y filas de respaldo locales.
Item {
    id: info

    required property string configDir
    property bool active: false
    property var screen: null
    readonly property string configPath: configDir + "/fastfetch.jsonc"
    readonly property bool hasFastfetch: fastfetch.exists
    property bool configReady: false
    property string osName: ""
    property string kernelName: ""
    property string cpuName: ""
    property real memory: 0
    property real uptimeMinutes: -1
    property var details: ({})
    readonly property var rows: About.fallbackRows({
        os: osName, kernel: kernelName, cpu: cpuName, memory: memory,
        host: details.host, gpu: details.gpu, shell: details.shell, wm: details.wm, packages: details.packages,
        uptime: uptimeMinutes >= 0 ? I18n.t("about.uptime_format", {
            days: Math.floor(uptimeMinutes / 1440), hours: Math.floor(uptimeMinutes / 60) % 24,
            minutes: uptimeMinutes % 60
        }) : "",
        disk: details.disk?.total ? I18n.t("about.disk_format", {
            used: About.kibToText(details.disk.used / 1024) || "0 MiB",
            total: About.kibToText(details.disk.total / 1024)
        }) : "",
        resolution: details.resolution || (screen?.width && screen?.height ? screen.width + " × " + screen.height : "")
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
        id: uptime
        path: "/proc/uptime"
        printErrors: false
        onLoaded: {
            const seconds = Number(text().trim().split(/\s+/, 1)[0]);
            if (Number.isFinite(seconds) && seconds >= 0)
                info.uptimeMinutes = Math.floor(seconds / 60);
        }
    }

    Timer {
        running: info.active
        triggeredOnStart: true
        repeat: true
        interval: 60000
        onTriggered: uptime.reload()
    }

    LocalRunner {
        executable: "/usr/bin/python3"
        timeoutMs: 7000
        onCheckedChanged: if (checked && info.active) runDetails()
        function runDetails(): void {
            run(["-B", Quickshell.shellPath("modules/about/system_details.py")]);
        }
        onFinished: (code, data) => {
            if (code === 0) info.details = JSON.parse(data);
        }
        id: detailsRunner
    }

    onActiveChanged: if (active && detailsRunner.checked) detailsRunner.runDetails()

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
