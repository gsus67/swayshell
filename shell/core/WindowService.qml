import QtQuick
import Quickshell
import Quickshell.I3
import Quickshell.Wayland
import qs.core

// Publish plain open-window data and keep Wayland/Sway toplevel operations inside the service.
Scope {
    id: service

    // Plain Sway rejects "blur" and logs an error for every window; only SwayFX implements it.
    // A criteria that matches no window is a no-op on SwayFX and a parse error on plain Sway,
    // so one harmless probe tells them apart without telemetry.
    property bool blurSupported: false

    LocalRunner {
        id: blurProbe
        executable: "/usr/bin/swaymsg"
        outputLimit: 4096
        onCheckedChanged: if (exists) run(["--raw", "[con_id=0] blur disable"])
        onFinished: (code, data) => {
            try {
                const reply = JSON.parse(data);
                service.blurSupported = Array.isArray(reply) && reply.length > 0
                    && reply.every(entry => entry?.parse_error !== true);
            } catch (error) {
                service.blurSupported = false;
            }
        }
    }

    I3IpcListener {
        subscriptions: ["window"]
        onIpcEvent: event => {
            if (!service.blurSupported)
                return;
            let payload;
            try {
                payload = JSON.parse(event.data);
            } catch (error) {
                return;
            }
            const window = payload?.container;
            if (payload?.change !== "new" || !Number.isSafeInteger(window?.id)
                    || !["swayshell-task-manager", "swayshell-system-information"].includes(window.app_id))
                return;
            I3.dispatch("[con_id=" + window.id + "] blur " + (Theme.panelBlur ? "enable" : "disable"));
        }
    }

    function appIcon(appId: string): string {
        return PackagedIcons.resolve([appId, appId.toLowerCase()]);
    }

    readonly property var values: {
        const items = ToplevelManager.toplevels?.values ?? [];
        const list = [];
        for (let i = 0; i < items.length; ++i) {
            const toplevel = items[i];
            if (!toplevel)
                continue;
            const outputs = [];
            const screens = toplevel.screens;
            if (screens && screens.length !== undefined) {
                for (let j = 0; j < screens.length; ++j) {
                    const name = screens[j]?.name ?? "";
                    if (name !== "")
                        outputs.push(name);
                }
            }
            list.push({
                index: i,
                title: toplevel.title ?? "",
                appId: toplevel.appId ?? "",
                icon: appIcon(toplevel.appId ?? ""),
                activated: Boolean(toplevel.activated),
                minimized: Boolean(toplevel.minimized),
                screens: outputs
            });
        }
        return list;
    }

    function activate(entry: var): void {
        const items = ToplevelManager.toplevels?.values ?? [];
        if (!entry || typeof entry !== "object")
            return;
        const candidate = Number.isInteger(entry.index) && entry.index >= 0 && entry.index < items.length
            ? items[entry.index] : null;
        const target = candidate && candidate.appId === entry.appId && candidate.title === entry.title
            ? candidate
            : items.find(item => item && item.appId === entry.appId && item.title === entry.title);
        target?.activate();
    }
}
