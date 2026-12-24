import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

NODE = shutil.which("node")
QS = shutil.which("quickshell") or shutil.which("qs")
sys.path.insert(0, str(ROOT / "lib"))
from tests.unit.probe_process import run_in_group

from swayshell.config import validate_config
from swayshell.manifest import discover
from swayshell.resolve import resolve

MODULES = ("cpu", "memory", "gpu", "temperature")


class MonitorContractTests(unittest.TestCase):
    def test_independent_enable_defaults_panels_and_interval_validation(self):
        modules, errors = discover(ROOT / "shell/modules", official_roots=(ROOT / "shell/modules",))
        self.assertEqual(errors, {})
        defaults = json.loads((ROOT / "config/config.default.json").read_text())
        for name in MODULES:
            self.assertEqual(defaults["modules"][name]["enabled"], name in {"cpu", "memory"})
            self.assertFalse(modules[name]["defaultEnabled"])
            for interval in (None, 1, 10, 0, 11, True, "2", 1.5):
                settings = {} if interval is None else {"interval": interval}
                config = validate_config({"modules": {name: {"enabled": True, "settings": settings}}}, defaults)
                runtime, report = resolve(config, modules, errors, {})
                valid = interval is None or type(interval) is int and 1 <= interval <= 10
                self.assertEqual(name in runtime["modules"], valid, (name, interval, report))
                self.assertFalse(set(MODULES) - {name} & runtime["modules"].keys())
                if valid:
                    entry = runtime["modules"][name]
                    self.assertEqual(entry["settings"]["interval"], interval or 2)
                    self.assertTrue(entry["panel"].endswith("/Panel.qml"))
                    self.assertIn([name], runtime["layout"]["right"])

    @unittest.skipUnless(NODE, "node requerido")
    def test_node_parsers(self):
        result = subprocess.run(  # noqa: S603 - resolved node and fixed local tests
            [NODE, "--test", str(ROOT / "tests/unit/monitor.test.js")],
            capture_output=True, text=True, timeout=10, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_services_widgets_panels_and_unloading(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("core", "ui", "modules"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            (root / "shell.qml").write_text('''
import QtQuick
import Quickshell
import qs.core
ShellRoot {
    id: root
    property bool enabled: true
    property var services: ({cpu: cpu.item, memory: memory.item, gpu: gpu.item, temperature: temperature.item})
    property var widgetServices: Object.assign({}, services, {gpu: {available: true, percent: 35}})
    Loader { id: cpu; active: root.enabled; sourceComponent: CpuService { settings: ({interval: 1}) } }
    Loader { id: memory; active: root.enabled; sourceComponent: MemoryService { settings: ({interval: 1}) } }
    Loader { id: gpu; active: root.enabled; sourceComponent: GpuService { settings: ({interval: 1}) } }
    Loader { id: temperature; active: root.enabled; sourceComponent: TemperatureService { settings: ({interval: 1}) } }
    Item {
        Repeater {
            id: widgets
            model: ["cpu", "memory", "gpu", "temperature"]
            Item {
                required property string modelData
                property alias widget: host.widget
                ModuleHost {
                    id: host
                    entry: ({id: parent.modelData, name: parent.modelData, settings: {interval: 1},
                        widget: Qt.resolvedUrl("modules/" + parent.modelData + "/Widget.qml"), panel: ""})
                    services: root.widgetServices
                    screen: null
                }
                Loader {
                    Component.onCompleted: setSource("modules/" + parent.modelData + "/Panel.qml",
                        {services: Qt.binding(() => root.services), settings: {interval: 1}, screen: null})
                }
            }
        }
    }
    Loader {
        Component.onCompleted: setSource("modules/gpu/Panel.qml", {
            services: {gpu: {cards: [{name: "<b>GPU</b>\\n", percent: 35,
                used: 1073741824, total: 8589934592, temperature: 60},
                {name: "GPU 2", percent: 0, used: null, total: null, temperature: null}]}},
            settings: {interval: 1}, screen: null})
    }
    Timer {
        interval: 2300; running: true
        onTriggered: {
            console.log("RESULT " + JSON.stringify({cpu: cpu.item.available, memory: memory.item.available,
                gpu: gpu.item.available, temperature: temperature.item.available,
                labels: [0, 1, 2, 3].map(index => widgets.itemAt(index).widget.children[0].label),
                icons: [0, 1, 2, 3].map(index => widgets.itemAt(index).widget.icon),
                percentages: [cpu.item.percent, memory.item.snapshot?.percent, 35]}));
            root.enabled = false;
            finish.start();
        }
    }
    Timer {
        id: finish; interval: 100
        onTriggered: {
            console.log("UNLOADED " + [cpu, memory, gpu, temperature].every(loader => loader.item === null));
            Qt.quit();
        }
    }
}
''', encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory}
            result = run_in_group(
                [QS, "-p", str(root / "shell.qml"), "--no-color"],
                env=env, timeout=12,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertNotIn("Process failed to start", output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "is not a type", "Cannot assign", "Failed to load"):
                self.assertNotIn(error, output)
            payload = next(line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line)
            actual = json.loads(payload)
            self.assertTrue(actual["cpu"], output)
            self.assertTrue(actual["memory"], output)
            expected = [f"{value}%" for value in actual["percentages"]] + [""]
            self.assertEqual(actual["labels"], expected)
            self.assertTrue(all(actual["icons"]), output)
            self.assertIn("UNLOADED true", output)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_hwmon_fileview_filter_reload_and_missing_sensor(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "core").symlink_to(ROOT / "shell/core", target_is_directory=True)
            hwmon = root / "hwmon"
            for index, name, value in [(0, "coretemp", "55000"), (1, "acpitz", "99000"),
                                        (2, "k10temp", "not-a-temperature")]:
                sensor = root / "devices" / f"sensor{index}"
                sensor.mkdir(parents=True)
                hwmon.mkdir(exist_ok=True)
                (hwmon / f"hwmon{index}").symlink_to(sensor, target_is_directory=True)
                (sensor / "name").write_text(name)
                (sensor / "temp1_input").write_text(value)
            (hwmon / "hwmon0/temp2_input").write_text("-1000")
            (hwmon / "hwmon0/tempbad_input").write_text("90000")
            qml = '''
import QtQuick
import Quickshell
import Quickshell.Io
import qs.core
ShellRoot {
    SensorSource { id: source; directory: DIRECTORY }
    FileView {
        id: writer
        path: INPUT
        printErrors: false
        // The reload is requested only once the write has finished, so the
        // source never re-reads a half written or still old file.
        onSaved: source.generation++
        onSaveFailed: probe.finish("saveFailed")
    }
    // Event driven probe: each phase waits until source.readings reflect the
    // expected value, with a hard deadline per phase (a failure ends at once
    // and reports what was actually read).
    Timer {
        id: probe
        interval: 25; repeat: true; running: true
        property int phase: 0
        property int waited: 0
        property var snapshots: []
        readonly property int deadline: 2500
        readonly property var expected: [[55], [65], []]
        function finish(reason) {
            running = false;
            if (reason) console.log("PROBE " + reason);
            console.log("RESULT " + JSON.stringify(snapshots));
            Qt.quit();
        }
        onTriggered: {
            const current = source.readings.map(row => row.temperature);
            waited += interval;
            if (JSON.stringify(current) !== JSON.stringify(expected[phase])) {
                if (waited >= deadline) {
                    snapshots.push(current);
                    finish("timeout in phase " + phase);
                }
                return;
            }
            snapshots.push(current);
            phase++;
            waited = 0;
            if (phase === 1) writer.setText("65000");
            else if (phase === 2) writer.setText("invalid");
            else finish("");
        }
    }
}
'''.replace("DIRECTORY", json.dumps(str(hwmon))).replace("INPUT", json.dumps(str(hwmon / "hwmon0/temp1_input")))
            (root / "shell.qml").write_text(qml)
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory}
            result = run_in_group(
                [QS, "-p", str(root / "shell.qml"), "--no-color"],
                env=env, timeout=10,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Cannot assign"):
                self.assertNotIn(error, output)
            payload = next(line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line)
            snapshots = json.loads(payload)
            self.assertEqual(snapshots, [[55], [65], []], output)


    @unittest.skipUnless(QS, "quickshell requerido")
    def test_folderlistmodel_lists_real_hwmon_symlinks(self):
        hwmon = Path("/sys/class/hwmon")
        expected = sorted(path.name for path in hwmon.glob("hwmon*") if path.is_dir())
        if not expected:
            self.skipTest("sin hwmon reales; los symlinks sintéticos se prueban aparte")
        payload = self.run_monitor_qml('''
import QtQuick
import Qt.labs.folderlistmodel
import Quickshell
ShellRoot {
    FolderListModel {
        id: folders; folder: "file:///sys/class/hwmon"
        nameFilters: ["hwmon*"]; showFiles: false; showDotAndDotDot: false
    }
    Timer {
        interval: 500; running: true
        onTriggered: {
            let names = [];
            for (let i = 0; i < folders.count; i++) names.push(folders.get(i, "fileName"));
            console.log("RESULT " + JSON.stringify(names.sort()));
            Qt.quit();
        }
    }
}
''')
        self.assertEqual(payload, expected)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_gpu_ignores_connectors_and_cards_without_device(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("card0", "card0-HDMI-A-1", "card1", "card2"):
                card = root / name
                card.mkdir()
                if name == "card1":
                    (card / "unrelated").mkdir()
                    continue
                device = root / ("pci-" + name)
                device.mkdir()
                (card / "device").symlink_to(device, target_is_directory=True)
                (device / "gpu_busy_percent").write_text("25")
                (device / "mem_info_vram_used").write_text("1024")
                (device / "mem_info_vram_total").write_text("4096")
            payload = self.run_monitor_qml('''
import QtQuick
import Quickshell
import qs.core
ShellRoot {
    GpuService {
        id: gpu; settings: ({interval: 1}); drmDirectory: DIRECTORY
    }
    Timer {
        interval: 700; running: true
        onTriggered: {
            function countSources(item) {
                let count = item.cpuOnly !== undefined ? 1 : 0;
                for (const child of item.children || []) count += countSources(child);
                return count;
            }
            console.log("RESULT " + JSON.stringify({cards: gpu.cards, sources: countSources(gpu)}));
            Qt.quit();
        }
    }
}
'''.replace("DIRECTORY", json.dumps(directory)))
            self.assertEqual(sorted(row["name"] for row in payload["cards"]), ["card0", "card2"])
            self.assertTrue(all(row["percent"] == 25 for row in payload["cards"]))
            self.assertEqual(payload["sources"], 2)

    def test_gpu_nvidia_is_declared_in_the_module_settings(self):
        modules, errors = discover(ROOT / "shell/modules", official_roots=(ROOT / "shell/modules",))
        defaults = json.loads((ROOT / "config/config.default.json").read_text())
        for declared in (None, True, False, 1, "true"):
            settings = {} if declared is None else {"nvidia": declared}
            config = validate_config({"modules": {"gpu": {"enabled": True, "settings": settings}}}, defaults)
            runtime, report = resolve(config, modules, errors, {})
            valid = declared is None or type(declared) is bool
            self.assertEqual("gpu" in runtime["modules"], valid, (declared, report))
            if valid:
                self.assertIs(runtime["modules"]["gpu"]["settings"]["nvidia"], declared is True)

    def run_gpu_with_recorded_commands(self, qml, installed=True, with_output=False):
        """Load GpuService with every command it names replaced by one that logs its launch.

        With installed=False the path that stands for nvidia-smi does not exist.
        """
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            log = root / "launched"
            shutil.copytree(ROOT / "shell/core", root / "core")
            (root / "drm").mkdir()
            service = root / "core/GpuService.qml"
            source = service.read_text(encoding="utf-8")
            for name, body in (("test", "exit 0"), ("nvidia-smi", "echo '43, 1024, 8192, 61'")):
                script = root / name
                script.write_text(f"#!/bin/sh\necho {name} >> {shlex.quote(str(log))}\n{body}\n")
                script.chmod(0o700)
                if name == "nvidia-smi" and not installed:
                    script.unlink()
                source = source.replace(f'"/usr/bin/{name}"', json.dumps(str(script)))
            self.assertNotIn('"/usr/', source)
            service.write_text(source, encoding="utf-8")
            payload = self.run_monitor_qml(qml.replace("DIRECTORY", json.dumps(str(root / "drm"))),
                                           core=root / "core", with_output=with_output)
            return payload, log.read_text().split() if log.exists() else []

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_gpu_runs_nothing_unless_the_settings_declare_nvidia(self):
        for settings in ({"interval": 1}, {"interval": 1, "nvidia": False}):
            with self.subTest(settings=settings):
                cards, launched = self.run_gpu_with_recorded_commands('''
import QtQuick
import Quickshell
import qs.core
ShellRoot {
    GpuService { id: gpu; settings: (SETTINGS); drmDirectory: DIRECTORY }
    Timer {
        interval: 1500; running: true
        onTriggered: { console.log("RESULT " + JSON.stringify(gpu.cards)); Qt.quit(); }
    }
}
'''.replace("SETTINGS", json.dumps(settings)))
                self.assertEqual(launched, [])
                self.assertEqual(cards, [])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_gpu_follows_the_nvidia_setting_while_running(self):
        result, launched = self.run_gpu_with_recorded_commands('''
import QtQuick
import Quickshell
import qs.core
ShellRoot {
    id: root
    property var settings: ({interval: 1, nvidia: true})
    GpuService { id: gpu; settings: root.settings; drmDirectory: DIRECTORY }
    Timer {
        interval: 700; repeat: true; running: true
        property var snapshots: []
        readonly property double started: Date.now()
        onTriggered: {
            snapshots.push(gpu.cards.map(card => card.percent));
            if (snapshots.length === 1) root.settings = {interval: 1, nvidia: false};
            else if (snapshots.length === 2) root.settings = {interval: 1, nvidia: true};
            else if (gpu.cards.length || snapshots.length === 12) {
                console.log("RESULT " + JSON.stringify({first: snapshots.slice(0, 3),
                    last: snapshots[snapshots.length - 1], elapsed: Date.now() - started}));
                Qt.quit();
            }
        }
    }
}
''')
        # Declaring again does not skip the 5 s minimum since the previous launch.
        self.assertEqual(result["first"], [[43], [], []])
        self.assertEqual(result["last"], [43])
        self.assertGreaterEqual(result["elapsed"], 4900)
        self.assertEqual(launched, ["nvidia-smi", "nvidia-smi"])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_gpu_warns_once_per_declaration_when_nvidia_smi_is_missing(self):
        (cards, output), launched = self.run_gpu_with_recorded_commands('''
import QtQuick
import Quickshell
import qs.core
ShellRoot {
    id: root
    property var settings: ({interval: 1, nvidia: true})
    GpuService { id: gpu; settings: root.settings; drmDirectory: DIRECTORY }
    Timer {
        interval: 300; repeat: true; running: true
        property int ticks: 0
        onTriggered: {
            ticks++;
            // Stand in for the launch minimum and the failure backoff having elapsed.
            gpu.launched = false;
            gpu.backoff = 0;
            if (ticks === 6) root.settings = {interval: 1, nvidia: false};
            else if (ticks === 7) root.settings = {interval: 1, nvidia: true};
            else if (ticks === 12) { console.log("RESULT " + JSON.stringify(gpu.cards)); Qt.quit(); }
            else gpu.refresh();
        }
    }
}
''', installed=False, with_output=True)
        # One for the initial declaration and one for declaring it again.
        self.assertEqual(output.count("Process failed to start"), 2, output)
        self.assertEqual(cards, [])
        self.assertEqual(launched, [])

    def run_monitor_qml(self, qml, core=ROOT / "shell/core", with_output=False):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "core").symlink_to(core, target_is_directory=True)
            (root / "shell.qml").write_text(qml)
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory}
            result = run_in_group(
                [QS, "-p", str(root / "shell.qml"), "--no-color"],
                env=env, timeout=10,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Cannot assign", "Failed to load"):
                self.assertNotIn(error, output)
            payload = next(line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line)
            return (json.loads(payload), output) if with_output else json.loads(payload)
