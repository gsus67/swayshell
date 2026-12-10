pragma ComponentBehavior: Bound
import QtQuick
import QtCore
import Quickshell
import Quickshell.I3
import Quickshell.Io
import qs.core
import "core/Resolved.js" as Resolved

ShellRoot {
    id: root

    property var runtime: ({
        revision: "",
        bar: {position: "top", height: 34, margin: 8},
        layout: {left: [], center: [], right: []},
        modules: {}
    })
    readonly property var services: ({clock: minuteClock, workspaces: I3.workspaces})
    signal panelRequested(string moduleId, string output)

    SystemClock {
        id: minuteClock
        precision: SystemClock.Minutes
    }

    FileView {
        id: runtimeFile

        path: {
            const state = Quickshell.env("XDG_STATE_HOME") || "";
            const home = Quickshell.env("HOME") || StandardPaths.writableLocation(StandardPaths.HomeLocation);
            return (state.startsWith("/") ? state : home + "/.local/state")
                + "/sway-bar/resolved.json";
        }
        watchChanges: true
        printErrors: false
        onFileChanged: reload()
        onLoaded: {
            try {
                const candidate = Resolved.sanitize(JSON.parse(text()));
                if (candidate === null)
                    throw new Error("estado inválido");
                Theme.palette = candidate.theme;
                panelHost.close();
                root.runtime = candidate;
            } catch (error) {
                console.warn("sway-bar: resolved.json inválido");
            }
        }
    }

    IpcHandler {
        target: "swaybar"

        function revision(): string {
            return root.runtime.revision || "";
        }

        function open(moduleId: string): void {
            const screens = Quickshell.screens;
            if (screens.length === 0)
                return;
            const focused = I3.focusedMonitor;
            const screen = screens.find(item => focused && item.name === focused.name) || screens[0];
            if (!panelHost.isOpen || panelHost.entry.id !== moduleId || panelHost.targetScreen !== screen)
                root.panelRequested(moduleId, screen.name);
        }

        function close(): void {
            panelHost.close();
        }

        function isOpen(): bool {
            return panelHost.isOpen;
        }
    }

    PanelHost {
        id: panelHost
    }

    Variants {
        model: Quickshell.screens

        PanelWindow {
            id: bar

            required property var modelData
            readonly property var options: root.runtime.bar
            readonly property bool onBottom: options.position === "bottom"

            screen: modelData
            visible: leftSection.wanted || centerSection.wanted || rightSection.wanted
            anchors { top: !bar.onBottom; bottom: bar.onBottom; left: true; right: true }
            margins {
                left: bar.options.margin
                right: bar.options.margin
                top: bar.onBottom ? 0 : bar.options.margin
                bottom: bar.onBottom ? bar.options.margin : 0
            }
            implicitHeight: options.height
            color: "transparent"

            Section {
                id: leftSection

                anchors.left: parent.left
                islands: root.runtime.layout.left
                output: bar.modelData
                barWindow: bar
            }

            Section {
                id: centerSection

                anchors.horizontalCenter: parent.horizontalCenter
                islands: root.runtime.layout.center
                output: bar.modelData
                barWindow: bar
            }

            Section {
                id: rightSection

                anchors.right: parent.right
                islands: root.runtime.layout.right
                output: bar.modelData
                barWindow: bar
            }
        }
    }

    component Section: Row {
        id: section

        required property var islands
        required property var output
        required property var barWindow
        readonly property var entries: islands.map(island => island.map(id => root.runtime.modules[id]))
        readonly property bool wanted: children.some(child => child.wanted === true)
        height: parent.height
        spacing: Theme.spacing
        visible: wanted

        Repeater {
            model: section.entries

            Rectangle {
                id: island

                required property var modelData
                readonly property bool wanted: controls.children.some(child => child.wanted === true)

                implicitWidth: wanted ? controls.implicitWidth + 2 * Theme.spacing : 0
                height: section.height
                visible: wanted
                radius: Theme.radius
                color: Theme.base

                Row {
                    id: controls

                    x: Theme.spacing
                    height: parent.height
                    spacing: Math.max(1, Theme.spacing / 2)

                    Repeater {
                        model: island.modelData

                        ModuleHost {
                            id: module

                            required property var modelData
                            height: controls.height
                            entry: modelData
                            screen: section.output
                            services: root.services

                            onPanelRequested: {
                                const center = module.mapToItem(null, module.width / 2, 0).x;
                                const margin = section.barWindow.options.margin;
                                const edge = section.barWindow.height + margin + Theme.spacing;
                                panelHost.toggle(
                                    module.entry, module.screen, center + margin,
                                    section.barWindow.onBottom ? module.screen.height - edge : edge,
                                    section.barWindow.onBottom, module.services
                                );
                            }

                            Connections {
                                target: root

                                function onPanelRequested(moduleId, output) {
                                    if (module.entry.id === moduleId && module.screen.name === output)
                                        module.openPanel();
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
