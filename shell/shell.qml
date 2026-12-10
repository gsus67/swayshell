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
        bar: {position: "top", height: 34, margin: 8, style: "islands", iconSet: "unicode",
              opacity: 1.0, panelOpacity: 1.0, color: ""},
        layout: {left: [], center: [], right: []},
        modules: {}
    })
    readonly property var services: ({clock: minuteClock, workspaces: I3.workspaces,
                                      audio: audioLoader.item, network: networkService,
                                      cpu: cpuLoader.item, memory: memoryLoader.item,
                                      gpu: gpuLoader.item, temperature: temperatureLoader.item,
                                      battery: batteryLoader.item, brightness: brightnessLoader.item,
                                      bluetooth: bluetoothLoader.item, nightlight: nightlightLoader.item, power: powerLoader.item})
    signal panelRequested(string moduleId, string output)

    // A missing optional PipeWire QML plugin must not prevent the shell loading.
    Loader {
        id: audioLoader
        active: root.runtime.modules.audio !== undefined
        source: Qt.resolvedUrl("core/AudioService.qml")
    }

    NetworkService {
        id: networkService
        moduleEnabled: root.runtime.modules.network !== undefined
    }

    Loader {
        id: cpuLoader
        active: root.runtime.modules.cpu !== undefined
        sourceComponent: CpuService {
            settings: root.runtime.modules.cpu ? root.runtime.modules.cpu.settings : ({})
        }
    }

    Loader {
        id: memoryLoader
        active: root.runtime.modules.memory !== undefined
        sourceComponent: MemoryService {
            settings: root.runtime.modules.memory ? root.runtime.modules.memory.settings : ({})
        }
    }

    Loader {
        id: gpuLoader
        active: root.runtime.modules.gpu !== undefined
        sourceComponent: GpuService {
            settings: root.runtime.modules.gpu ? root.runtime.modules.gpu.settings : ({})
        }
    }

    Loader {
        id: temperatureLoader
        active: root.runtime.modules.temperature !== undefined
        sourceComponent: TemperatureService {
            settings: root.runtime.modules.temperature ? root.runtime.modules.temperature.settings : ({})
        }
    }

    Loader {
        id: batteryLoader
        active: root.runtime.modules.battery !== undefined
        sourceComponent: SysfsService { settings: root.runtime.modules.battery ? root.runtime.modules.battery.settings : ({}) }
    }

    Loader {
        id: brightnessLoader
        active: root.runtime.modules.brightness !== undefined
        sourceComponent: SysfsService { settings: root.runtime.modules.brightness ? root.runtime.modules.brightness.settings : ({}); batteryMode: false }
    }

    Loader {
        id: bluetoothLoader
        active: root.runtime.modules.bluetooth !== undefined
        sourceComponent: BluetoothService { settings: root.runtime.modules.bluetooth ? root.runtime.modules.bluetooth.settings : ({}) }
    }

    Loader {
        id: nightlightLoader
        property bool childActive: false
        // Keep the owned child alive briefly to restore gamma on SIGTERM before destruction.
        active: root.runtime.modules.nightlight !== undefined || childActive
        sourceComponent: NightlightService {
            moduleEnabled: root.runtime.modules.nightlight !== undefined
            settings: root.runtime.modules.nightlight ? root.runtime.modules.nightlight.settings : ({})
            onActiveChanged: nightlightLoader.childActive = active
        }
    }

    Loader {
        id: powerLoader
        active: root.runtime.modules.power !== undefined
        sourceComponent: PowerService {  }
    }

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
                Theme.barStyle = candidate.bar.style;
                Theme.iconSet = candidate.bar.iconSet;
                Theme.barOpacity = candidate.bar.opacity;
                Theme.panelOpacity = candidate.bar.panelOpacity;
                Theme.barColor = candidate.bar.color;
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
        services: root.services
    }

    Variants {
        model: Quickshell.screens

        PanelWindow {
            id: bar

            required property var modelData
            readonly property var options: root.runtime.bar
            readonly property bool onBottom: options.position === "bottom"
            readonly property int outerMargin: Theme.flatBar ? 0 : options.margin

            screen: modelData
            visible: leftSection.wanted || centerSection.wanted || rightSection.wanted
            anchors { top: !bar.onBottom; bottom: bar.onBottom; left: true; right: true }
            margins {
                left: bar.outerMargin
                right: bar.outerMargin
                top: bar.onBottom ? 0 : bar.outerMargin
                bottom: bar.onBottom ? bar.outerMargin : 0
            }
            implicitHeight: options.height
            color: Theme.flatBar ? Theme.barBackground : "transparent"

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
        readonly property var entries: {
            const groups = Theme.flatBar && islands.length
                ? [islands.reduce((all, group) => all.concat(group), [])] : islands;
            return groups.map(group => group.map(id => root.runtime.modules[id]));
        }
        readonly property bool wanted: children.some(child => child.wanted === true)
        height: parent.height
        spacing: Theme.flatBar ? 0 : Theme.spacing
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
                radius: Theme.barRadius
                color: Theme.flatBar ? "transparent" : Theme.barBackground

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
                                const margin = section.barWindow.outerMargin;
                                const edge = section.barWindow.height + margin + Theme.panelGap;
                                panelHost.toggle(
                                    module.entry, module.screen, center + margin,
                                    section.barWindow.onBottom ? module.screen.height - edge : edge,
                                    section.barWindow.onBottom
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
