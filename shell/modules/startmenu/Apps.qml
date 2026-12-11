import QtQuick
import Quickshell
import Quickshell.Io
import qs.core

Scope {
    id: apps

    property var entries: []
    property bool loading: true
    property bool failed: false
    readonly property bool launchPending: launchDeadline.running
    signal launchFinished(bool success)

    function searchKey(text: string): string {
        return text.normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
    }

    function matching(query: string): var {
        const words = searchKey(query).trim().split(/\s+/).filter(word => word !== "");
        return words.length === 0 ? entries
            : entries.filter(entry => words.every(word => entry.key.includes(word)));
    }

    function launch(entry: var): void {
        if (launchPending || launcher.running)
            return;
        launcher.command = ["/usr/bin/python3", Quickshell.shellPath("modules/startmenu/launch.py"), entry.path];
        launchDeadline.start();
        launcher.running = true;
    }

    Timer {
        id: launchDeadline
        interval: 10000
        onTriggered: {
            if (launcher.processId > 0)
                launcher.signal(9);
            launcher.running = false;
            apps.launchFinished(false);
        }
    }

    Process {
        id: launcher
        stdout: StdioCollector { id: launchOutput }
        onExited: (code, status) => {
            if (launchOutput.text.trim() === "fallback")
                console.warn(I18n.t("startmenu.launch_fallback"));
            if (!apps.launchPending)
                return;
            launchDeadline.stop();
            apps.launchFinished(code === 0 && status === 0);
        }
    }

    Timer {
        id: catalogDeadline
        interval: 5000
        running: true
        onTriggered: {
            apps.failed = true;
            apps.loading = false;
            if (catalog.processId > 0)
                catalog.signal(9);
            catalog.running = false;
        }
    }

    Process {
        id: catalog
        command: ["/usr/bin/python3", Quickshell.shellPath("modules/startmenu/apps.py"), I18n.selectedLanguage]
        running: true
        stdout: StdioCollector {
            id: output
        }
        onExited: (code, status) => {
            if (!apps.loading)
                return;
            catalogDeadline.stop();
            try {
                if (code !== 0 || status !== 0)
                    throw new Error();
                apps.entries = JSON.parse(output.text).map(entry => {
                    entry.key = apps.searchKey([entry.name, entry.generic].concat(entry.keywords).join(" "));
                    return entry;
                });
            } catch (error) {
                apps.failed = true;
            }
            apps.loading = false;
        }
    }
}
