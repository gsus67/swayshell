import QtQuick
import Quickshell
import Quickshell.I3
import Quickshell.Wayland
import qs.core

// Publish plain open-window data and keep Wayland/Sway toplevel operations inside the service.
Scope {
    id: service

    // Plain Sway rejects "blur" and logs an error for every window; only SwayFX implements it.
    // A non-empty criteria that matches no window ("No matching node", no parse_error) is a no-op
    // on SwayFX, while plain Sway answers an unknown command with parse_error:true, so one harmless
    // probe tells them apart without telemetry. An empty criteria such as [con_id=0] is itself a
    // parse error on both, and a command without criteria would act on every window.
    property bool blurSupported: false
    readonly property var blurApps: ["swayshell-task-manager", "swayshell-system-information"]

    function blurCommand(id: int): string {
        return "[con_id=" + id + "] blur " + (Theme.panelBlur ? "enable" : "disable");
    }

    // Collect the con_id of every already-open window of ours from a get_tree reply.
    function blurTargets(tree: var): var {
        const found = [];
        const pending = [tree];
        while (pending.length > 0) {
            const node = pending.pop();
            if (!node || typeof node !== "object")
                continue;
            if (Number.isSafeInteger(node.id) && service.blurApps.includes(node.app_id))
                found.push(node.id);
            for (const key of ["nodes", "floating_nodes"]) {
                const children = node[key];
                if (Array.isArray(children))
                    for (let i = 0; i < children.length; ++i)
                        pending.push(children[i]);
            }
        }
        return found;
    }

    function blurExisting(data: string): void {
        let tree;
        try {
            tree = JSON.parse(data);
        } catch (error) {
            return;
        }
        const targets = blurTargets(tree);
        for (let i = 0; i < targets.length; ++i)
            I3.dispatch(blurCommand(targets[i]));
    }

    // One bounded swaymsg child: first the probe and then, on SwayFX only, a get_tree listing of the
    // windows that were already open, because those never raised a "new" event for the listener below.
    LocalRunner {
        id: blurProbe
        property bool listing: false
        executable: "/usr/bin/swaymsg"
        outputLimit: 4194304
        onCheckedChanged: if (exists) run(["--raw", "[con_mark=\"__swayshell_probe__\"] blur disable"])
        onFinished: (code, data) => {
            if (listing) {
                listing = false;
                if (service.blurSupported)
                    service.blurExisting(data);
                return;
            }
            let supported = false;
            try {
                const reply = JSON.parse(data);
                supported = Array.isArray(reply) && reply.length > 0
                    && reply.every(entry => entry?.parse_error !== true);
            } catch (error) {
                supported = false;
            }
            service.blurSupported = supported;
            if (supported) {
                listing = true;
                if (!run(["--raw", "-t", "get_tree"]))
                    listing = false;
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
                    || !service.blurApps.includes(window.app_id))
                return;
            I3.dispatch(service.blurCommand(window.id));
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
