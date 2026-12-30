import QtQuick
import Quickshell
import Quickshell.Io
import qs.core

Scope {
    id: apps

    property var entries: []
    // False when the owner reads the catalogue only when it asks for it with refresh().
    property bool autoScan: true
    Component.onCompleted: if (autoScan) refresh()
    // A run is under way or queued: asking again now would queue one more. A run the deadline gave up on
    // does not count, even while its process is still going away. A function, not a property:
    // catalog.running reads true at once but notifies only when the process has started, so a binding
    // would still say idle right after refresh().
    function busy(): bool {
        return loading && (catalog.running || reloadQueued.running);
    }
    property bool preferencesEnabled: false
    property var preferences: ({pinned: [], recent: []})
    property var preferenceQueue: []
    property var launchingEntry: null
    property var launchingOrigin: null
    readonly property var pinnedIds: preferences.pinned ?? []
    readonly property var recentIds: preferences.recent ?? []
    readonly property bool moreOpen: preferences.moreOpen === true
    property bool preferencesFailed: false
    property bool launchResultPending: false
    onPreferencesEnabledChanged: if (preferencesEnabled) preference("list", "")

    function preference(action: string, id: string): void {
        preferenceQueue = preferenceQueue.concat([{action, id}]);
        runNextPreference();
    }

    // The head stays queued until it runs, so a request that arrives in between cannot overtake it.
    function runNextPreference(): void {
        if (preferenceRunner.running || !preferenceQueue.length)
            return;
        const next = preferenceQueue[0];
        preferenceQueue = preferenceQueue.slice(1);
        preferenceRunner.arguments = [next.action, ...(next.id ? [next.id] : [])];
        preferenceRunner.running = true;
    }

    function togglePinned(entry: var): void {
        if (preferencesEnabled && entries.some(app => app.id === entry.id)) preference("toggle", entry.id);
    }

    // The places `ids` hold in `pinned`, filled in their new order; preferences.py applies the same rule.
    function inOrder(pinned: var, ids: var): var {
        const moving = ids.filter(id => pinned.includes(id));
        let next = 0;
        return pinned.map(id => moving.includes(id) ? moving[next++] : id);
    }

    // Applied at once so the icons do not jump back while the file is written.
    function reorderPinned(ids: var): void {
        if (!preferencesEnabled) return;
        preferences = Object.assign({}, preferences, {pinned: inOrder(pinnedIds, ids)});
        preference("reorder", JSON.stringify(ids));
    }

    // Applied at once so the menu does not wait for the file to be written.
    function setMoreOpen(open: bool): void {
        preferences = Object.assign({}, preferences, {moreOpen: open});
        if (preferencesEnabled) preference(open ? "expand" : "collapse", "");
    }

    // Deferred until the runner has finished. A Timer child is dropped with the service.
    Timer {
        id: preferenceLater
        interval: 0
        onTriggered: apps.runNextPreference()
    }

    ScriptProcess {
        id: preferenceRunner
        script: "modules/startmenu/preferences.py"
        onExited: code => {
            apps.preferencesFailed = code !== 0;
            if (code === 0) {
                try {
                    const next = JSON.parse(text);
                    // A write still waiting in the queue wins over what was just read.
                    const pending = apps.preferenceQueue.filter(item => ["expand", "collapse"].includes(item.action)).pop();
                    if (pending) next.moreOpen = pending.action === "expand";
                    const reorder = apps.preferenceQueue.filter(item => item.action === "reorder").pop();
                    if (reorder) next.pinned = apps.inOrder(next.pinned, JSON.parse(reorder.id));
                    apps.preferences = next;
                }
                catch (error) { apps.preferencesFailed = true; }
            }
            if (apps.launchResultPending && !apps.preferenceQueue.length) {
                apps.launchResultPending = false;
                apps.launchFinished(true, apps.launchingOrigin);
            }
            // Deferred: the process has fully finished by then and can start again.
            if (apps.preferenceQueue.length)
                preferenceLater.start();
        }
    }
    property bool loading: true
    // True from an error until a read ends well, also while the list is being read again: whatever it does not
    // list stays unknown, not missing, until then.
    property bool failed: false
    // True once a list has been read; until then nothing says what is installed.
    property bool loaded: false
    property bool refreshPending: false
    Timer {
        id: reloadQueued
        interval: 0
        onTriggered: apps.refresh()
    }
    function refresh(): void {
        if (catalog.running) {
            refreshPending = true;
            // The deadline gave up on this run but its process has not gone yet: the list is being read again
            // from now, and that exit starts the new run.
            if (!loading) {
                loading = true;
                catalogDeadline.restart();
            }
            return;
        }
        refreshPending = false;
        loading = true;
        catalogDeadline.restart();
        catalog.running = true;
    }
    readonly property bool launchPending: launchDeadline.running || launchResultPending
    signal launchFinished(bool success, var origin)
    // The Start menu is gone by the time its launch fails: the desktop is told instead.
    onLaunchFinished: (success, origin) => {
        if (success || origin !== "startmenu")
            return;
        console.warn(I18n.t("startmenu.launch_failed"));
        Quickshell.execDetached(["/usr/bin/notify-send", "--",
            I18n.t("startmenu.apps"), I18n.t("startmenu.launch_failed")]);
    }

    // Packaged icons come first for known entries; user applications pass themeFirst so their theme icon wins.
    function appIcon(ids: var, candidates: var, generic: string, themeFirst = false): string {
        const installed = entries.find(entry => ids.includes(entry.id) && entry.icon);
        // The file covers a package installed after the shell started, which the theme cache does not list yet.
        return PackagedIcons.resolve([installed?.icon, installed?.iconFile, ...candidates],
            {themeFirst: themeFirst, generic: generic});
    }

    // True when this request started a launch, whose end launchFinished tells.
    function launch(entry: var, origin = null, newWindow = false): bool {
        if (launchPending || launcher.running)
            return false;
        launchingEntry = entry;
        launchingOrigin = origin;
        launcher.command = ["/usr/bin/python3", Quickshell.shellPath("modules/startmenu/launch.py"),
            entry.path, ...(newWindow ? ["--new-window"] : [])];
        launchDeadline.start();
        launcher.running = true;
        return true;
    }

    Timer {
        id: launchDeadline
        interval: 10000
        onTriggered: {
            if (launcher.processId > 0)
                launcher.signal(9);
            launcher.running = false;
            apps.launchFinished(false, apps.launchingOrigin);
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
            if (code === 0 && status === 0 && apps.preferencesEnabled && apps.launchingEntry) {
                apps.launchResultPending = true;
                apps.preference("recent", apps.launchingEntry.id);
            } else {
                apps.launchFinished(code === 0 && status === 0, apps.launchingOrigin);
            }
        }
    }

    Timer {
        id: catalogDeadline
        interval: 5000
        onTriggered: {
            apps.failed = true;
            apps.loading = false;
            if (catalog.processId > 0)
                catalog.signal(9);
            catalog.running = false;
            // A queued refresh is still owed: the killed process restarts it from onExited.
        }
    }

    Process {
        id: catalog
        command: ["/usr/bin/python3", Quickshell.shellPath("modules/startmenu/apps.py"), I18n.selectedLanguage]
        stdout: StdioCollector {
            id: output
        }
        onExited: (code, status) => {
            // Past the deadline the answer is discarded (loading is already false), but not the queued refresh.
            if (apps.loading) {
                catalogDeadline.stop();
                try {
                    if (code !== 0 || status !== 0)
                        throw new Error();
                    apps.entries = JSON.parse(output.text);
                    apps.failed = false;
                    apps.loaded = true;
                } catch (error) {
                    apps.failed = true;
                }
            }
            // With another run queued the list is still being read: it may predate what asked for it.
            if (apps.refreshPending)
                reloadQueued.restart();
            else
                apps.loading = false;
        }
    }
}
