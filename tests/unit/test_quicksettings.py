import contextlib
import io
import json
import os
import re
import runpy
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / "shell/modules/quicksettings"
QS = shutil.which("quickshell") or shutil.which("qs")
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

sys.path.insert(0, str(ROOT / "lib"))
from tests.unit.probe_process import run_in_group
from tests.unit.qml_source import bare, block_end

from swayshell.config import validate_config
from swayshell.manifest import discover
from swayshell.resolve import resolve


def without_deferred_calls(source):
    """The source, without comments or string contents, minus the Timers that are only a deferred call.

    Such a block holds nothing but an id, a zero interval and the handler: a running or repeat one stays,
    and so does one whose handler arms a Timer, which would be polling with no delay.
    """
    source = bare(source)
    header = re.compile(r"\bTimer\s*\{\s*(?:id: \w+\s+)?interval: 0\s+onTriggered:\s*")
    # From the last one, so the positions of the earlier ones stay valid.
    for match in reversed(list(header.finditer(source))):
        end = match.end()
        if source.startswith("{", end):
            end = block_end(source, end) + 1
        else:
            call = re.compile(r"[\w.?]+\([^()\n]*\)").match(source, end)
            if not call:
                continue
            end = call.end()
        if re.search(r"\b(?:start|restart|running)\b", source[match.end():end]):
            continue
        close = re.compile(r"\s*\}").match(source, end)
        if close:
            source = source[:match.start()] + source[close.end():]
    return source


class QuickSettingsTests(unittest.TestCase):
    def test_opt_in_without_required_packages_or_other_modules(self):
        manifests, errors = discover(MODULE.parent, official_roots=(MODULE.parent,))
        self.assertEqual(errors, {})
        self.assertTrue(manifests["quicksettings"]["network"])
        defaults = json.loads((ROOT / "config/config.default.json").read_text())
        runtime, _ = resolve(validate_config(defaults), manifests, errors, {})
        self.assertNotIn("quicksettings", runtime["modules"])

        config = validate_config({"modules": {"quicksettings": {"enabled": True}}}, defaults)
        runtime, report = resolve(config, manifests, errors, {}, installed=lambda _package: False)
        quicksettings = next(entry for entry in report if entry["id"] == "quicksettings")
        self.assertEqual(quicksettings["status"], "active")
        # Only searching and pairing need PyGObject: without it the rest of the panel still loads.
        self.assertIn("python3-gobject-base", quicksettings["optional"])
        self.assertIn("gammastep", manifests["quicksettings"]["packages"]["optional"])
        self.assertIn(["quicksettings"], runtime["layout"]["right"])
        entry = runtime["modules"]["quicksettings"]
        for key, filename in (("widget", "Widget.qml"), ("panel", "Panel.qml")):
            self.assertEqual(entry[key], (MODULE / filename).as_uri())
        for name in ("audio", "network", "battery", "brightness", "bluetooth", "nightlight", "power"):
            self.assertNotIn(name, runtime["modules"])

    @contextlib.contextmanager
    def run_panel(self, template, passed, backlight_present=True):
        """Run a probe against a private copy of the module; yields the fixture directory."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "quick settings"
            root.mkdir()
            for name in ("i18n", "themes"):
                (root.parent / name).symlink_to(ROOT / name, target_is_directory=True)
            for name in ("core", "ui"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            mod = root / "modules/quicksettings"
            shutil.copytree(MODULE, mod)
            # Each run of the check leaves one line, so the tests can count how many times it ran.
            (mod / "gamma_probe.py").write_text(
                "from pathlib import Path\n"
                "with Path(__file__).with_name('gamma-runs').open('a') as runs:\n"
                "    runs.write('run\\n')\n"
                "raise SystemExit(0)\n")
            # The path is always redirected; without the fake there is no brightness control.
            backlight = root / "brightnessctl"
            script = f"""#!{sys.executable}
from pathlib import Path
import json
import sys
import time
path = Path(__file__).with_name("brightness-write.json")
args = sys.argv[1:]
time.sleep(0.25)
if args[-2:-1] == ["set"]:
    path.write_text(json.dumps(args))
target = int(json.loads(path.read_text())[-1][:-1]) if path.exists() else 42
print(f"test_backlight,backlight,{{target}},{{target}}%,100")
"""
            if backlight_present:
                backlight.write_text(script)
                backlight.chmod(0o700)
            # A Timer added to the panel, whatever its interval, would fire during the waits of the probes
            # below: every interval outside Backlight.qml (shortened separately) becomes 100 ms. A zero
            # one is a deferred call started by a signal, not a schedule.
            for name in ("QuickSettings.qml", "Panel.qml", "Widget.qml", "GammaProbe.qml"):
                source = mod / name
                source.write_text(re.sub(r"interval:\s*[1-9]\d*", "interval: 100", source.read_text()))
            component = mod / "Backlight.qml"
            component.write_text(component.read_text()
                                 .replace('"/usr/bin/brightnessctl"', json.dumps(str(backlight)))
                                 .replace("interval: 10000", "interval: 100"))
            shell = root / "shell.qml"
            shell.write_text(template.replace("WIDGET_URL", json.dumps((mod / "Widget.qml").as_uri()))
                             .replace("PANEL_URL", json.dumps((mod / "Panel.qml").as_uri()))
                             .replace("GAMMA_URL", json.dumps((mod / "GammaProbe.qml").as_uri()))
                             .replace("RUNS_URL", json.dumps((mod / "gamma-runs").as_uri())))
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QML_XHR_ALLOW_FILE_READ": "1",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(shell), "--no-color"], env=env,
                timeout=20,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn(passed, output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Cannot assign", "Unable to assign"):
                self.assertNotIn(error, output)
            yield root

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_panel_interaction_visibility_and_shared_lifetime(self):
        with self.run_panel(QML_PANEL, "QUICK_SETTINGS_PASSED") as root:
            self.assertEqual(json.loads((root / "brightness-write.json").read_text()), [
                "--machine-readable", "--class=backlight", "--device", "test_backlight", "--min-value=1", "set", "1%",
            ])
            # The QML probe counts the runs as it goes (one per opening of the panel, none at startup, on
            # close or while waiting); the last step instantiates GammaProbe by itself, which adds exactly one.
            runs = (root / "modules/quicksettings/gamma-runs").read_text().splitlines()
            self.assertEqual(len(runs), 3)

    def test_the_panel_declares_no_timer_that_could_start_the_gamma_check(self):
        # Only the brightness reader polls; a Timer elsewhere would reach refresh() on a schedule.
        timer = re.compile(r"\b(?:Timer|SystemClock)\s*\{")
        # A deferred call (no delay, neither running nor repeat) is not a schedule.
        deferred = {}
        for path in sorted(MODULE.glob("*.qml")):
            with self.subTest(file=path.name):
                source = path.read_text(encoding="utf-8")
                left = timer.findall(without_deferred_calls(source))
                self.assertEqual(bool(left), path.name == "Backlight.qml")
                exempt = len(timer.findall(bare(source))) - len(left)
                if exempt:
                    deferred[path.name] = exempt
        # A handler can also arm a Timer through a function: a new deferred call is reviewed here.
        self.assertEqual(deferred, {"Backlight.qml": 1, "Panel.qml": 3})

    def test_a_zero_timer_that_arms_a_timer_is_not_taken_for_a_deferred_call(self):
        for handler in ("later.start()", "restart()", "{ controls.checkGamma(); later.restart(); }",
                        "{ controls.checkGamma(); running = true; }", "{ Qt.callLater(later.start); }"):
            source = f"Item {{ Timer {{\n id: later\n interval: 0\n onTriggered: {handler}\n }} }}"
            with self.subTest(source=source):
                self.assertEqual(without_deferred_calls(source), source)

    def test_a_zero_timer_that_runs_or_repeats_is_not_taken_for_a_deferred_call(self):
        for handler in ("onTriggered: controls.checkGamma()", "onTriggered: { controls.checkGamma(); }"):
            deferred = f"Item {{ Timer {{\n id: later\n interval: 0\n {handler}\n }} }}"
            with self.subTest(source=deferred):
                self.assertNotIn("Timer", without_deferred_calls(deferred))
            for extra in ("running: true", "repeat: true"):
                for body in (f"{extra}\n interval: 0\n {handler}", f"interval: 0\n {extra}\n {handler}",
                             f"interval: 0\n {handler}\n {extra}"):
                    source = f"Item {{ Timer {{\n {body}\n }} }}"
                    with self.subTest(source=source):
                        self.assertEqual(without_deferred_calls(source), source)

    def test_a_late_close_of_the_outgoing_panel_and_a_missing_guard_are_fixed_in_the_source(self):
        panel = (MODULE / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn("panel.controls?.panelOpened();", panel)
        self.assertNotIn("panel.controls.panelOpened", panel)
        self.assertIn("panel.controls?.panelClosed();", panel)
        controls = (MODULE / "QuickSettings.qml").read_text(encoding="utf-8")
        self.assertIn("onNightlightChanged: checkGamma()", controls)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_gamma_check_follows_a_replaced_night_light_and_a_late_panel_close(self):
        with self.run_panel(QML_GAMMA_LIFECYCLE, "GAMMA_LIFECYCLE_PASSED") as root:
            runs = (root / "modules/quicksettings/gamma-runs").read_text().splitlines()
            self.assertEqual(len(runs), 2)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_gamma_check_waits_for_the_night_light_checks_and_never_runs_without_tools(self):
        with self.run_panel(QML_GAMMA_WAITS_FOR_CHECKS, "GAMMA_WAITS_PASSED") as root:
            runs = (root / "modules/quicksettings/gamma-runs").read_text().splitlines()
            self.assertEqual(len(runs), 1)

    def test_gamma_check_source_waits_for_both_night_light_checks(self):
        controls = (MODULE / "QuickSettings.qml").read_text(encoding="utf-8")
        self.assertRegex(controls, r"nightlight\?\.checked !== true \|\| nightlight\?\.available !== true")
        self.assertRegex(controls, r"function onCheckedChanged\(\): void \{\s*controls\.checkGamma\(\);")
        service = (ROOT / "shell/core/NightlightService.qml").read_text(encoding="utf-8")
        self.assertRegex(service, r"readonly property bool checked: wlsunset\.checked && gammastep\.checked")

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_eleven_and_crystal_tiles_and_bar_status(self):
        for style in ("eleven", "crystalshell"):
            for minimal in (True, False):
                with self.subTest(style=style, minimal=minimal):
                    template = QML_ELEVEN.replace("MINIMAL", json.dumps(minimal)).replace("STYLE", json.dumps(style))
                    with self.run_panel(template, "QUICK_SETTINGS_ELEVEN_PASSED", backlight_present=not minimal):
                        pass

    # The keys, the roles, the heights and the reveal of the Wi-Fi and Bluetooth rows are checked with real
    # rows in QML_PANEL (checkLists, checkListsWhole, checkRevealStaysInside, checkRowsAnswerTheKeyboard).

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_list_row_hover_highlights_only_rows_that_can_act(self):
        # A real pointer over real rows: a row that keeps the focus highlight without being able to act
        # (a connected network, a busy service) must not light up under the pointer, as a row that can does.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "probe"
            root.mkdir()
            for name in ("i18n", "themes"):
                (root.parent / name).symlink_to(ROOT / name, target_is_directory=True)
            for name in ("core", "ui"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            (root / "shell.qml").write_text(QML_LIST_ROW_HOVER)
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=env,
                timeout=12,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("LIST_ROW_HOVER_PASSED", output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Cannot assign", "Unable to assign"):
                self.assertNotIn(error, output)

    def test_gamma_probe_uses_real_ramps_and_releases_controls(self):
        probe = SimpleNamespace(**runpy.run_path(MODULE / "gamma_probe.py"))

        def event(obj, opcode, payload=b""):
            return probe.words(obj, ((len(payload) + 8) << 16) | opcode) + payload

        def global_event(name, interface):
            length = len(interface) + 1
            return event(2, 0, probe.words(name, length) + interface.ljust((length + 3) & ~3, b"\0")
                         + probe.words(1))

        for ramp_event, expected in ((event(6, 0, probe.words(256)), True), (event(6, 1), False)):
            with self.subTest(supported=expected):
                transcript = (
                    global_event(8, probe.GAMMA_MANAGER) + global_event(9, probe.OUTPUT)
                    + event(3, 0, probe.words(0)) + ramp_event + event(7, 0, probe.words(0))
                    + event(8, 0, probe.words(0))
                )
                client = Mock()
                self.assertEqual(probe.supports_gamma(probe.Registry(client, io.BytesIO(transcript))), expected)
                commands = [call.args[0] for call in client.sendall.call_args_list]
                self.assertEqual(commands[-4], event(4, 0, probe.words(6, 5)))
                self.assertEqual(commands[-2], event(6, 1))  # destroy, no set_gamma
                self.assertEqual(commands[-1], event(1, 0, probe.words(8)))


QML_PANEL = r'''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    property bool hardware: false
    property bool wifiHardware: false
    property var calls: []
    property int opens: 0
    property int phase: -1
    property int stage: 0
    property double since: 0
    property double dragCheckedAt: 0
    property var probeInstance: null
    readonly property var services: ({network: network, bluetooth: bluetooth, nightlight: nightlight,
        audio: audio, battery: battery, power: power})

    function record(call) { calls = calls.concat([call]); }
    function find(item, name) {
        if (item.objectName === name)
            return item;
        for (const child of item.children) {
            const match = find(child, name);
            if (match)
                return match;
        }
        return null;
    }
    function require(condition, message) {
        if (!condition)
            throw new Error(message + " (fase " + phase + ")");
    }

    QtObject {
        id: network
        property bool moduleEnabled: true
        property bool available: root.hardware
        property bool hasWifi: root.wifiHardware
        property bool wifiEnabled: false
        property bool busy: false
        property string error: ""
        function setWifi(value) { wifiEnabled = value; root.record("wifi:" + value); }
    }
    QtObject {
        id: bluetooth
        property bool available: root.hardware
        property bool powered: false
        // As the real service: `known` once the adapter has been read, `stale` while a change is unread.
        property bool known: false
        property bool stale: false
        property bool busy: false
        property string message: ""
        property var devices: []
        function setPower() { powered = !powered; root.record("bluetooth"); }
        function refreshDevices() {}
    }
    QtObject {
        id: nightlight
        property bool available: root.hardware
        property bool checked: true
        property bool active: false
        // The real service looks for its tools in check(), which the controls call as a panel opens.
        property int checks: 0
        function check() { checks++; }
        function toggle() { active = !active; root.record("nightlight"); }
    }
    QtObject {
        id: audio
        readonly property QtObject dummy: QtObject {
            property string name: "auto_null"
            property string description: "Dummy Output"
            property bool ready: true
        }
        readonly property QtObject dummyInput: QtObject {
            property string name: "auto_null"
            property string description: "Dummy Input"
            property bool ready: true
        }
        readonly property QtObject device: QtObject {
            property string name: "usb"
            property string description: "<b>USB</b>\u0001"
            property bool ready: true
            property var audio: ({volume: 0.42, muted: false})
        }
        readonly property QtObject mic: QtObject {
            property string name: "usb_mic"
            property string description: "Mic USB"
            property bool ready: true
            property var audio: ({volume: 0.55, muted: false})
        }
        readonly property QtObject appStream: QtObject {
            property string name: "firefox"
            property bool ready: true
            property bool isStream: true
            property var properties: ({"application.name": "Firefox"})
            property var audio: ({volume: 0.8, muted: false})
        }
        // As the real service: the dummy device is among the nodes, but never in the lists it offers.
        function isDummy(node) { return !!node && node.name === "auto_null"; }
        readonly property var outputs: (root.hardware ? [device, dummy] : [dummy]).filter(node => !isDummy(node))
        readonly property var inputs: (root.hardware ? [mic, dummyInput] : [dummyInput]).filter(node => !isDummy(node))
        readonly property var streams: root.hardware ? [appStream] : []
        readonly property var sink: root.hardware ? device : dummy
        readonly property var source: root.hardware ? mic : dummyInput
        property real streamMaxVolume: 1.5
        // As the real service: the dummy device PipeWire puts in when there is none is no audio.
        readonly property bool sinkReady: !isDummy(sink)
        readonly property bool sourceReady: !isDummy(source)
        property int percentage: 42
        property int inputPercentage: 55
        property string icon: ""
        property string inputIcon: ""
        function setVolume(node, value) {
            if (node === device) root.record("volume:" + value);
            else if (node === mic) root.record("input_volume:" + value);
            else if (node === appStream) root.record("stream_volume:" + value);
        }
        function toggleMute(node) { root.record("mute:" + node.name); }
        function select(node, input) {
            if (node === device && !input) root.record("output");
            else if (node === mic && input) root.record("input");
        }
        function nodeLabel(node) { return node.description || node.name; }
        function streamLabel(node) { return node.properties["application.name"] || node.name; }
        function streamIcon(node) { return ""; }
        property int portRefreshes: 0
        function refreshPorts() { portRefreshes++; }
        function portsFor(node, input) {
            return node === device && !input ? [
                {port: "headphones", label: "Headphones", available: false, active: false},
                {port: "speaker", label: "Speaker", available: true, active: true}] : [];
        }
        function otherPorts(input) {
            if (!root.hardware)
                return [];
            return input ? [{port: "rear", label: "Rear", available: true, profile: "input:x"}]
                : [{port: "hdmi", label: "HDMI", detail: "Card", available: false, profile: "output:x"}];
        }
        function selectPort(entry, input) { root.record((input ? "input" : "output") + "_port:" + entry.port); }
    }
    QtObject {
        id: battery
        property bool available: root.hardware
        property int percent: 72
        property var entries: [{charging: true}]
    }
    QtObject {
        id: power
        function can(action) { return true; }
    }

    Item {
        width: 390
        height: 440
        Loader {
            id: primary
            sourceComponent: hostComponent
        }
        Loader {
            id: second
            sourceComponent: hostComponent
        }
        Loader {
            id: panel
            width: parent.width
            height: parent.height
            active: false
            function open() {
                setSource(PANEL_URL, {settings: {}, screen: null, services: root.services});
                active = true;
            }
        }
    }
    Component {
        id: hostComponent
        ModuleHost {
            entry: ({id: "quicksettings", widget: WIDGET_URL, panel: PANEL_URL, settings: {}})
            screen: null
            services: root.services
            onPanelRequested: {
                root.opens++;
                panel.open();
            }
        }
    }

    Timer {
        interval: 25
        running: true
        repeat: true
        onTriggered: {
            try {
                root.verify();
            } catch (error) {
                console.error(error);
                Qt.exit(1);
            }
        }
    }
    Timer {
        interval: 16000
        running: true
        onTriggered: {
            console.error("Tiempo agotado en fase " + root.phase);
            Qt.exit(2);
        }
    }

    function verify() {
        const widget = primary.item?.widget;
        const settings = widget?.quickSettings;
        if (phase === -1 && settings?.brightness && settings.widgets === 2) {
            require(!settings.hasControls && !primary.item.wanted && !primary.item.visible,
                "el icono debe ocultarse sin controles aunque haya energía");
            primary.item.openPanel();
            widget.togglePanel();
            require(opens === 0 && !panel.item, "sin controles no se abre el panel");
            phase++;
        } else if (phase === 0 && stage === 0 && settings?.brightness && settings.widgets === 2) {
            require(settings === second.item.widget.quickSettings, "servicios compartidos entre widgets");
            require(audio.portRefreshes === 0, "los puertos no se leen al arrancar");
            // Nothing is looked for or read before a panel opens: brightness and the Night Light tools wait.
            require(!settings.brightness.available && !settings.brightness.busy && !settings.hasControls
                && nightlight.checks === 0, "nada se busca ni se lee al arrancar");
            // Brightness is the only control here, so the bar button stays hidden until it has been read;
            // the panel opens without the button (IPC or shortcut) and reads it.
            panel.open();
            require(opens === 0 && panel.item && nightlight.checks === 1, "abrir el panel busca la luz nocturna");
            stage++;
        } else if (phase === 0 && stage === 1 && settings.brightness.available) {
            require(find(panel.item, "brightness").visible, "debe mostrar brillo válido");
            panel.active = false;
            stage++;
        } else if (phase === 0 && stage === 2) {
            // Once brightness was read the controls exist: the button appears and opens the panel through the host.
            require(settings.hasControls && primary.item.wanted && !panel.item, "con brillo el icono aparece");
            widget.togglePanel();
            require(opens === 1 && panel.item, "apertura por ModuleHost");
            require(audio.portRefreshes === 2, "cada apertura lee los puertos una vez");
            require(nightlight.checks === 2, "cada apertura busca la luz nocturna una vez");
            require(!find(panel.item, "outputOther") && !find(panel.item, "inputOther"), "puertos ficticios");
            for (const name of ["wifi", "bluetooth", "nightlight", "volume", "inputVolume", "battery"])
                require(!find(panel.item, name).visible, "control ausente visible: " + name);
            for (const name of ["lock", "logout", "poweroff"])
                require(!find(panel.item, name), "acción de energía presente: " + name);
            require(!find(panel.item, "output") && !find(panel.item, "input") && !find(panel.item, "stream"),
                "se ofreció una fuente o dispositivo ficticio");
            require(find(panel.item, "brightness").visible, "debe mostrar brillo válido");
            // The panel is open but there is no Night Light tool yet: nothing to check.
            require(!settings.gammaRequested, "sin luz nocturna no se comprueba el gamma");
            hardware = true;
            phase++;
        } else if (phase === 1 && settings.nightlightReady && !settings.probingGamma) {
            // The panel was already open when the Night Light tool reported in: the check ran then, once.
            require(settings.gammaRequested, "con los controles abiertos se comprueba el gamma");
            require(!find(panel.item, "wifi").visible, "Wi-Fi sin adaptador");
            wifiHardware = true;
            // The devices are folded on opening.
            for (const name of ["outputToggle", "inputToggle"]) {
                require(!find(panel.item, name).expanded, "dispositivos desplegados al abrir: " + name);
                find(panel.item, name).flip();
            }
            for (const name of ["wifi", "bluetooth", "nightlight", "volume", "output",
                                "inputVolume", "input", "stream", "brightness", "battery"])
                require(find(panel.item, name).visible, "control disponible oculto: " + name);
            for (const name of ["wifi", "bluetooth", "nightlight"]) {
                const toggle = find(panel.item, name);
                const before = toggle.switchChecked;
                require(toggle.switchVisible && toggle.switchInteractive, "control sin interruptor: " + name);
                toggle.switchRequested();
                require(toggle.switchChecked !== before, "el interruptor no refleja el estado: " + name);
            }
            const device = find(panel.item, "output");
            require(device.text === "<b>USB</b>" && device.contentItem.textFormat === Text.PlainText,
                "nombre de salida saneado y de texto plano");
            device.clicked();
            const volume = find(panel.item, "volume");
            volume.value = 64;
            volume.moved();
            const micDevice = find(panel.item, "input");
            require(micDevice.text === "Mic USB", "nombre de micrófono");
            micDevice.clicked();
            const inVolume = find(panel.item, "inputVolume");
            inVolume.value = 50;
            inVolume.moved();
            const streamVol = find(panel.item, "streamVolume");
            require(streamVol.to === 150, "volumen de fuente hasta 150 %");
            streamVol.value = 150;
            streamVol.moved();
            find(panel.item, "streamMute").clicked();
            const port = find(panel.item, "outputPort");
            require(port.text === I18n.t("audio.port_unplugged", {name: "Headphones"}) && port.text !== "Headphones"
                && !port.highlighted, "puerto de salida sin conectar: " + port.text);
            port.clicked();
            require(!find(panel.item, "inputPort"), "la entrada sin puertos no muestra filas");
            const otherOutput = find(panel.item, "outputOther");
            require(otherOutput.visible && otherOutput.text === I18n.t("audio.port_unplugged", {name: "HDMI · Card"}),
                "otra salida: " + otherOutput.text);
            otherOutput.clicked();
            const otherInput = find(panel.item, "inputOther");
            require(otherInput.visible && otherInput.text === "Rear", "otra entrada: " + otherInput.text);
            otherInput.clicked();
            phase++;
        } else if (phase === 2 && settings.brightness.busy) {
            const brightness = find(panel.item, "brightness");
            require(brightness.enabled, "el sondeo no deshabilita el deslizador");
            brightness.pressed = true;
            brightness.value = 73;
            require(!settings.brightness.writing, "el arrastre no escribe hasta soltar");
            phase++;
        } else if (phase === 3 && !settings.brightness.busy) {
            dragCheckedAt = Date.now();
            phase++;
        } else if (phase === 4) {
            require(!settings.brightness.busy, "no debe iniciarse otro sondeo durante el arrastre");
            if (Date.now() - dragCheckedAt < 350)
                return;
            find(panel.item, "brightness").pressed = false;
            phase++;
        } else if (phase === 5 && settings.brightness.writing) {
            require(!find(panel.item, "brightness").enabled, "la escritura deshabilita el deslizador");
            phase++;
        } else if (phase === 6 && settings.brightness.reading?.percent === 73 && settings.brightness.busy) {
            const brightness = find(panel.item, "brightness");
            brightness.pressed = true;
            brightness.value = 0;
            brightness.pressed = false;
            phase++;
        } else if (phase === 7 && settings.brightness.reading?.percent === 1) {
            find(panel.item, "brightness").pressed = true;
            require(settings.brightness.dragging, "pulsar pausa el sondeo");
            panel.active = false;
            phase++;
        } else if (phase === 8 && !settings.brightness.dragging && !settings.brightness.busy) {
            // Closing released the press, and the read that may have been under way has ended.
            require(nightlight.active && settings.running, "cerrar mantiene la luz nocturna");
            require(JSON.stringify(calls) === JSON.stringify(["wifi:true", "bluetooth", "nightlight",
                "output", "volume:0.64", "input", "input_volume:0.5", "stream_volume:1.5", "mute:firefox",
                "output_port:headphones", "output_port:hdmi", "input_port:rear"]),
                "acciones: " + calls);
            // Opening the panel checked the gamma once; closing it (phase 7) checked nothing.
            require(runs() === 1, "una sola comprobación de gamma al abrir: " + runs());
            nightlight.active = false;
            since = Date.now();
            phase++;
        } else if (phase === 9 && Date.now() - since <= 500) {
            // The brightness reader polls only while a panel is open: the closed panel starts no read.
            require(!settings.brightness.busy, "con el panel cerrado no se lee el brillo");
        } else if (phase === 9 && Date.now() - since > 500) {
            // The panel is closed and the widgets stay alive: no timer or startup path asks again.
            require(!settings.brightness.busy, "con el panel cerrado no se lee el brillo");
            require(runs() === 1, "esperar con el panel cerrado no comprueba el gamma: " + runs());
            // Opening without the bar button (IPC or shortcut) never goes through togglePanel.
            panel.open();
            since = Date.now();
            phase++;
        } else if (phase === 10 && Date.now() - since > 1200) {
            require(opens === 1, "la apertura sin botón no pasa por el widget");
            require(runs() === 2, "abrir sin botón comprueba el gamma una vez: " + runs());
            require(audio.portRefreshes === 3, "cada apertura lee los puertos una vez: " + audio.portRefreshes);
            require(nightlight.checks === 3, "cada apertura busca la luz nocturna una vez: " + nightlight.checks);
            panel.active = false;
            since = Date.now();
            phase++;
        } else if (phase === 11 && Date.now() - since > 500) {
            require(runs() === 2, "cerrar el panel no comprueba el gamma: " + runs());
            const probeComponent = Qt.createComponent(GAMMA_URL);
            require(probeComponent.status === Component.Ready, "GammaProbe carga: " + probeComponent.errorString());
            probeInstance = probeComponent.createObject(panel);
            // Only the runner's own deadline may exist below the probe; any other Timer is a schedule.
            const found = timers(probeInstance, false).filter(entry => !entry.insideRunner);
            require(found.length === 0, "GammaProbe no puede tener temporizador: " + found.length);
            since = Date.now();
            phase++;
        } else if (phase === 12 && Date.now() - since > 1200) {
            // Creating the probe by itself checked once, and nothing else did.
            require(runs() === 3, "instanciar GammaProbe comprueba una sola vez: " + runs());
            probeInstance.destroy();
            second.active = false;
            require(settings.widgets === 1 && settings.running, "quitar una pantalla conserva servicios");
            primary.active = false;
            Qt.callLater(function () {
                root.require(!settings.running && settings.widgets === 0 && !settings.brightness,
                    "descarga de servicios al quitar el último widget");
                console.log("QUICK_SETTINGS_PASSED");
                Qt.exit(0);
            });
            phase++;
        }
    }

    // Number of gamma checks so far: the fixture helper appends one line per run.
    function runs() {
        const request = new XMLHttpRequest();
        request.open("GET", RUNS_URL, false);
        request.send();
        return request.responseText.split("\n").filter(line => line !== "").length;
    }

    // Repeating or one-shot timers below item, each marked with whether it sits inside a runner (an item with
    // an executable), whose own deadline bounds its single child.
    function timers(item, insideRunner) {
        let found = [];
        for (const child of item.data) {
            const runner = insideRunner || child.executable !== undefined;
            if (typeof child.interval === "number" && child.repeat !== undefined && child.triggered !== undefined)
                found.push({timer: child, insideRunner: insideRunner});
            if (child.data)
                found = found.concat(timers(child, runner));
        }
        return found;
    }
}
'''


# The fake services of the panel probe, reused by the lifecycle probe below.
_SERVICE_MOCKS = QML_PANEL[QML_PANEL.index("    QtObject {\n        id: network"):QML_PANEL.index("    Item {\n        width: 390")]

QML_GAMMA_LIFECYCLE = r'''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    property bool hardware: false
    property bool wifiHardware: false
    property var calls: []
    property int phase: -1
    property double since: 0
    property var services: ({network: network, bluetooth: bluetooth, nightlight: nightlight,
        audio: audio, battery: battery, power: power})

    function record(call) { calls = calls.concat([call]); }
    function require(condition, message) {
        if (!condition)
            throw new Error(message + " (fase " + phase + ")");
    }
''' + _SERVICE_MOCKS + r'''
    // The Night Light object a host can swap in: it already reports itself available.
    QtObject {
        id: readyNightlight
        property bool available: true
        property bool checked: true
        property bool active: false
        function check() {}
        function toggle() {}
    }

    Item {
        width: 390
        height: 440
        Loader {
            id: primary
            sourceComponent: hostComponent
        }
        Loader {
            id: panel
            width: parent.width
            height: parent.height
            active: false
            function open() {
                setSource(PANEL_URL, {settings: {}, screen: null, services: root.services});
                active = true;
            }
        }
    }
    Component {
        id: hostComponent
        ModuleHost {
            entry: ({id: "quicksettings", widget: WIDGET_URL, panel: PANEL_URL, settings: {}})
            screen: null
            services: root.services
        }
    }

    Timer {
        interval: 25
        running: true
        repeat: true
        onTriggered: {
            try {
                root.verify();
            } catch (error) {
                console.error(error);
                Qt.exit(1);
            }
        }
    }
    Timer {
        interval: 14000
        running: true
        onTriggered: {
            console.error("Tiempo agotado en fase " + root.phase);
            Qt.exit(2);
        }
    }

    function verify() {
        const settings = primary.item?.widget?.quickSettings;
        if (phase === -1 && settings?.running && settings.widgets === 1) {
            require(settings.nightlight === nightlight && settings.nightlight.available === false,
                "la herramienta de luz nocturna aún no informa");
            panel.open();
            require(panel.item && settings.gammaPending && !settings.gammaRequested,
                "abrir sin herramienta deja la comprobación pendiente");
            // The host swaps the object for one that is already available: no availability signal follows.
            services = {network: network, bluetooth: bluetooth, nightlight: readyNightlight,
                audio: audio, battery: battery, power: power};
            since = Date.now();
            phase++;
        } else if (phase === 0 && Date.now() - since > 100) {
            require(settings.nightlight === readyNightlight, "el host sustituyó la herramienta");
            require(settings.gammaRequested && !settings.gammaPending,
                "una herramienta sustituida y ya disponible resuelve la comprobación pendiente");
            since = Date.now();
            phase++;
        } else if (phase === 1 && Date.now() - since > 1200) {
            require(runs() === 1, "la herramienta sustituida comprobó el gamma una vez: " + runs());
            // Back to the unavailable tool; the panel closes and reopens in one turn, so the outgoing one
            // is unloaded only afterwards.
            services = {network: network, bluetooth: bluetooth, nightlight: nightlight,
                audio: audio, battery: battery, power: power};
            panel.active = false;
            panel.open();
            since = Date.now();
            phase++;
        } else if (phase === 2 && Date.now() - since > 400) {
            require(panel.item, "el panel se reabrió");
            require(settings.gammaPending,
                "el cierre diferido del panel saliente no borra el pendiente de la reapertura");
            require(runs() === 1, "sin herramienta disponible no se comprueba: " + runs());
            hardware = true;
            since = Date.now();
            phase++;
        } else if (phase === 3 && Date.now() - since > 1200) {
            require(runs() === 2, "al informar la herramienta se comprueba la reapertura una vez: " + runs());
            require(!settings.gammaPending, "la comprobación consume el pendiente");
            hardware = false;
            // A second opening followed by the late close of an earlier panel: one panel is still open.
            settings.panelOpened();
            require(settings.gammaPending, "otra apertura deja la comprobación pendiente");
            settings.panelClosed();
            require(settings.gammaPending, "un cierre tardío con otro panel abierto conserva el pendiente");
            panel.active = false;
            since = Date.now();
            phase++;
        } else if (phase === 4 && Date.now() - since > 400) {
            require(!settings.gammaPending, "al cerrarse el último panel se descarta el pendiente");
            hardware = true;
            since = Date.now();
            phase++;
        } else if (phase === 5 && Date.now() - since > 800) {
            require(runs() === 2, "sin panel abierto la herramienta al informar no comprueba el gamma: " + runs());
            console.log("GAMMA_LIFECYCLE_PASSED");
            // The host and the panel go away before their services do, as on a real shutdown.
            panel.active = false;
            primary.active = false;
            phase++;
            since = Date.now();
        } else if (phase === 6 && Date.now() - since > 300) {
            Qt.exit(0);
        }
    }

    // Number of gamma checks so far: the fixture helper appends one line per run.
    function runs() {
        const request = new XMLHttpRequest();
        request.open("GET", RUNS_URL, false);
        request.send();
        return request.responseText.split("\n").filter(line => line !== "").length;
    }
}
'''


# The Night Light tool is optimistic (`available` is true until a check proves it missing), so the gamma
# check must wait for `checked`: it never runs before both tools were looked for, and never when neither exists.
_GAMMA_HEAD = QML_GAMMA_LIFECYCLE[:QML_GAMMA_LIFECYCLE.index("    function verify() {")]
_GAMMA_TAIL = QML_GAMMA_LIFECYCLE[QML_GAMMA_LIFECYCLE.index("    // Number of gamma checks so far"):]
QML_GAMMA_WAITS_FOR_CHECKS = _GAMMA_HEAD.replace(
    "        id: nightlight\n        property bool available: root.hardware\n        property bool checked: true\n",
    "        id: nightlight\n        property bool available: root.hardware\n        property bool checked: root.looked\n",
).replace("    property bool wifiHardware: false\n",
          "    property bool wifiHardware: false\n    property bool looked: false\n") + r'''    function verify() {
        const settings = primary.item?.widget?.quickSettings;
        if (phase === -1 && settings?.running && settings.widgets === 1) {
            // The tool counts as available before anything looked for it: opening the panel must not run the check.
            hardware = true;
            panel.open();
            require(panel.item && settings.gammaPending && !settings.gammaRequested,
                "abrir con la herramienta aún sin comprobar deja el gamma pendiente");
            since = Date.now();
            phase++;
        } else if (phase === 0 && Date.now() - since > 700) {
            // gammaRequested is what instantiates GammaProbe, so while it is false nothing ran (the run
            // log does not exist yet and is not read).
            require(settings.gammaPending && !settings.gammaRequested,
                "sin comprobar la herramienta no se lanza gamma_probe.py");
            looked = true;
            since = Date.now();
            phase++;
        } else if (phase === 1 && Date.now() - since > 1200) {
            require(runs() === 1 && !settings.gammaPending, "al terminar la comprobación se lanza una vez: " + runs());
            // Neither tool exists: the check is done, available is false and the probe never runs.
            panel.active = false;
            hardware = false;
            looked = false;
            panel.open();
            // gammaRequested stays true after the first check (the probe is loaded for good), so the
            // reopening is pending and, below, the run count proves nothing ran.
            require(panel.item && settings.gammaPending, "reapertura pendiente");
            looked = true;
            since = Date.now();
            phase++;
        } else if (phase === 2 && Date.now() - since > 1200) {
            require(runs() === 1 && settings.gammaPending, "sin ninguna herramienta no se lanza nunca: " + runs());
            console.log("GAMMA_WAITS_PASSED");
            panel.active = false;
            primary.active = false;
            phase++;
            since = Date.now();
        } else if (phase === 3 && Date.now() - since > 300) {
            Qt.exit(0);
        }
    }

''' + _GAMMA_TAIL


QML_ELEVEN = r'''
pragma ComponentBehavior: Bound
import QtQuick
import QtTest
import Quickshell
import qs.core

ShellRoot {
    id: root
    readonly property bool minimal: MINIMAL
    readonly property string style: STYLE
    readonly property bool crystal: style === "crystalshell"
    property bool hasNetwork: !minimal
    property bool hasWifi: !minimal
    property bool hasNightlight: !minimal
    property bool hasSound: !minimal
    property bool hasBattery: !minimal
    // The loose Bluetooth module is available with an adapter (a minimal system has one too), the audio one
    // whenever its service is loaded: with or without an output, so a minimal system shows its icon too.
    property bool hasBluetooth: true
    property bool hasAudio: true
    property var calls: []
    property int phase: 0
    property int refreshed: 0
    property int listStep: 0
    property bool genericStep: false
    // The classic phase checks what the button declares first and gives the layout a turn afterwards.
    property bool declaredChecked: false
    property string placed: ""
    property int placedTicks: 0
    property var listBackup: []
    property real grownFrom: 0
    property real scrolledTo: 0
    property bool hasPorts: false
    property var focusedPort: null
    property var opened: []
    // What the bar answers: the modules this button stands in for. Unless a test says otherwise, the ones
    // the real widget declares, as on a bar where everything fits.
    property var stoodIn: null
    readonly property var services: ({standsInFor: (button, output) =>
            button === "quicksettings" ? root.stoodIn ?? bar.item?.replaces ?? [] : [],
        network: network, bluetooth: bluetooth, nightlight: nightlight,
        audio: audio, battery: battery, power: power, notifications: minimal ? null : dnd,
        openModule: (moduleId, output) => root.opened = root.opened.concat([moduleId])})

    // The wheel and the middle click of the volume button that the bar hides behind this one.
    function checkVolumeGestures() {
        const before = calls;
        const area = find(bar.item, "volumeGestures");
        require(area.enabled, "sin gestos de volumen en el botón");
        keys.mouseClick(area, area.width / 2, area.height / 2, Qt.MiddleButton);
        keys.mouseClick(area, area.width / 2, area.height / 2, Qt.MiddleButton);
        keys.mouseWheel(area, area.width / 2, area.height / 2, 0, 120);
        require(JSON.stringify(calls.slice(before.length)) === '["mute:usb","mute:usb","adjust:120"]',
            "gestos de volumen: " + calls.slice(before.length));
        calls = before;
    }

    // One click on an icon of the button is enough: the panel of its module or, with that module off,
    // this button's panel told which part to show.
    function checkIconClicks() {
        const names = ["statusNetwork", "statusBluetooth", "statusVolume", "statusBattery"];
        const ids = ["network", "bluetooth", "audio", "battery"];
        const controls = bar.item.quickSettings;
        let toggled = 0;
        const count = () => toggled++;
        const click = name => {
            const area = find(bar.item, name + "Click");
            require(area !== null, "icono sin clic propio: " + name);
            const from = area.mapToItem(bar.item, 0, 0);
            const start = bar.item.vertical ? from.x : from.y;
            const length = bar.item.vertical ? area.width : area.height;
            require(start <= 0 && start + length >= (bar.item.vertical ? bar.item.width : bar.item.height),
                "el clic no llega al borde del botón: " + name);
            keys.mouseClick(area, area.width / 2, area.height / 2, Qt.LeftButton);
        };
        bar.item.togglePanel.connect(count);
        // As on the real bar: the button's own tap handler is active under the icons.
        const hadPanel = bar.item.hasPanel;
        bar.item.hasPanel = true;
        opened = [];
        names.forEach(click);
        require(JSON.stringify(opened) === JSON.stringify(ids) && toggled === 0,
            "un clic no abre cada panel: " + opened + ", " + toggled);
        bar.item.services = Object.assign({}, root.services, {openModule: () => false});
        names.forEach((name, index) => {
            controls.section = "";
            click(name);
            require(controls.section === ids[index] && toggled === index + 1,
                "módulo apagado sin su parte del panel: " + ids[index]);
        });
        // The click that ends a drag opens nothing.
        controls.section = "";
        bar.item.suppressClick = true;
        click(names[0]);
        require(controls.section === "" && toggled === ids.length, "un arrastre abre el panel");
        bar.item.suppressClick = false;
        bar.item.togglePanel.disconnect(count);
        bar.item.hasPanel = hadPanel;
        bar.item.services = root.services;
        opened = [];
    }

    // A panel opened for a part shows it at the top, and takes the request so the next one does not.
    function checkSection() {
        const controls = bar.item.quickSettings;
        controls.section = "network";
        const extra = Qt.createComponent(PANEL_URL).createObject(window.contentItem,
            {settings: {}, screen: null, services: root.services, width: 390, height: 200});
        require(extra !== null && controls.section === "", "el panel no toma la parte pedida");
        keys.wait(100);
        const list = find(extra, "wifiList");
        let view = list.parent;
        while (view.contentY === undefined)
            view = view.parent;
        const wanted = Math.min(list.mapToItem(view.contentItem, 0, 0).y, view.contentHeight - view.height);
        require(list.visible && wanted > 0 && Math.abs(view.contentY - wanted) < 1,
            "la lista Wi-Fi no queda a la vista: " + view.contentY + " de " + wanted);
        extra.destroy();
        // Its opening checked the gamma again: the Night Light tile waits for that.
        for (let tries = 0; tries < 100 && controls.probingGamma; tries++)
            keys.wait(50);
        keys.wait(50);
    }

    // With the list of the asked part hidden, the panel scrolls to the switch of that function.
    function checkHiddenSection() {
        const controls = bar.item.quickSettings;
        controls.section = "bluetooth";
        const extra = Qt.createComponent(PANEL_URL).createObject(window.contentItem,
            {settings: {}, screen: null, services: panel.item.services, width: 390, height: 200});
        require(extra !== null, "sin panel para la parte oculta");
        keys.wait(100);
        const control = find(extra, "bluetooth");
        let view = control.parent;
        while (view.contentY === undefined)
            view = view.parent;
        const wanted = Math.min(control.mapToItem(view.contentItem, 0, 0).y, view.contentHeight - view.height);
        require(!find(extra, "bluetoothList").visible && control.visible && wanted > 0
            && Math.abs(view.contentY - wanted) < 1,
            "el interruptor de Bluetooth no queda a la vista: " + view.contentY + " de " + wanted);
        extra.destroy();
        for (let tries = 0; tries < 100 && controls.probingGamma; tries++)
            keys.wait(50);
        keys.wait(50);
    }

    function record(call) { calls = calls.concat([call]); }
    function find(item, name) {
        if (item.objectName === name)
            return item;
        for (const child of item.children) {
            const match = find(child, name);
            if (match)
                return match;
        }
        return null;
    }
    function require(condition, message) {
        if (!condition)
            throw new Error(message + " (fase " + phase + ")");
    }

    TestCase { id: keys; when: false }

    QtObject {
        id: dnd
        property bool doNotDisturb: false
        onDoNotDisturbChanged: root.record("dnd")
    }

    QtObject {
        id: network
        property bool moduleEnabled: true
        property bool available: root.hasNetwork
        property bool hasWifi: root.hasWifi
        property bool wifiEnabled: true
        property bool busy: false
        property string error: ""
        property string icon: "N"
        property string status: "Casa"
        property var networks: []
        property var wifiProfiles: []
        function setWifi(value) { wifiEnabled = value; root.record("wifi"); }
        function refresh(scan) { root.record("refresh:" + scan); }
        function connectProfile(uuid) { root.record("connect:" + uuid); }
        function wifiSignalIcon(signal) { return "S"; }
        property string errorKey: ""
        property string joiningSsid: ""
        signal joinFinished(string ssid, bool ok, string key)
        // As the service does: the message of the last join, until the error changes.
        property string joinFailureKey: ""
        onErrorKeyChanged: joinFailureKey = ""
        onJoinFinished: (ssid, ok, key) => joinFailureKey = key
        function joinSupported(ssid, security) { return security === "" || security === "WPA2"; }
        function joinReady(ssid, security, password) { return security === "" ? password === "" : password.length >= 8; }
        function joinNetwork(ssid, security, password) { root.record("join:" + ssid); joiningSsid = ssid; return true; }
    }
    QtObject {
        id: bluetooth
        property bool available: root.hasBluetooth
        property bool powered: false
        // As the real service: `known` once the adapter has been read, `stale` while a change is unread.
        // Neither is claimed here unless a step sets it, so the state of the tooltip is only asked for there.
        property bool known: false
        property bool stale: false
        property bool busy: false
        property string message: ""
        property var devices: []
        property int refreshes: 0
        // What the manager view reads. Off by default: only the step that opens the manager needs it.
        property bool canPair: false
        property var found: []
        property var prompt: null
        property bool pairing: false
        property bool searching: false
        property int releases: 0
        function setPower() { powered = !powered; root.record("bluetooth"); }
        function refreshDevices() { refreshes++; }
        function toggleDevice(address) { root.record("device:" + address); }
        function release() { releases++; }
    }
    QtObject {
        id: nightlight
        property bool available: root.hasNightlight
        property bool checked: true
        property bool active: false
        function check() {}
        function toggle() { active = !active; root.record("nightlight"); }
    }
    QtObject {
        id: audio
        readonly property QtObject device: QtObject {
            property string name: "usb"
            property string description: "USB"
            property bool ready: true
            readonly property QtObject audio: QtObject {
                property real volume: 0.42
                property bool muted: false
            }
        }
        readonly property QtObject mic: QtObject {
            property string name: "usb_mic"
            property string description: "Mic USB"
            property bool ready: true
            readonly property QtObject audio: QtObject {
                property real volume: 0.55
                property bool muted: false
            }
        }
        readonly property QtObject appStream: QtObject {
            property string name: "firefox"
            property bool ready: true
            property var properties: ({"application.name": "Firefox"})
            property var audio: ({volume: 0.8, muted: false})
        }
        readonly property QtObject hdmiDevice: QtObject {
            property string name: "hdmi_device"
            property string description: "Pantalla"
            property bool ready: true
            readonly property QtObject audio: QtObject {
                property real volume: 0.3
                property bool muted: false
            }
        }
        readonly property QtObject webcam: QtObject {
            property string name: "webcam_mic"
            property string description: "Webcam"
            property bool ready: true
            readonly property QtObject audio: QtObject {
                property real volume: 0.3
                property bool muted: false
            }
        }
        readonly property QtObject callStream: QtObject {
            property string name: "call"
            property bool ready: true
            property var properties: ({"application.name": "Llamada"})
            property var audio: ({volume: 0.5, muted: false})
        }
        // The focus steps of the device and stream lists assign these; null keeps the usual list.
        property var outputList: null
        property var inputList: null
        property var streamList: null
        readonly property var outputs: root.hasSound ? outputList ?? [device] : []
        readonly property var inputs: root.hasSound ? inputList ?? [mic] : []
        readonly property var streams: root.hasSound ? streamList ?? [appStream] : []
        readonly property var sink: root.hasSound ? device : null
        readonly property var source: root.hasSound ? mic : null
        property real streamMaxVolume: 1.5
        readonly property bool sinkReady: root.hasSound
        readonly property bool sourceReady: root.hasSound
        // The real service is available whenever it is loaded, with or without an output.
        readonly property bool available: root.hasAudio
        property int percentage: 42
        property int inputPercentage: 55
        // The glyph of a missing output, as the real service gives it.
        readonly property string icon: root.hasSound ? "V" : "X"
        property string inputIcon: "M"
        function setVolume(node, value) { root.record("volume:" + node.name); }
        function toggleMute(node) { node.audio.muted = !node.audio.muted; root.record("mute:" + node.name); }
        function adjust(delta) { root.record("adjust:" + delta); }
        function select(node, input) {}
        function nodeLabel(node) { return node.description; }
        function streamLabel(node) { return node.name; }
        function streamIcon(node) { return ""; }
        // Ports only exist while their focus steps run, so the other checks keep their layout.
        // Each assignment of `listing` stands for a new port listing. The revision makes its entries
        // differ, as a real change does: a Repeater keeps its rows when the list it is given is equal.
        property var listing: ({revision: 0, gone: []})
        property string portError: ""
        function listPorts(gone) { listing = {revision: listing.revision + 1, gone: gone}; }
        function present(entries) {
            const current = listing;
            return entries.filter(entry => !current.gone.includes(entry.port))
                .map(entry => Object.assign({revision: current.revision}, entry));
        }
        function portsFor(node, input) {
            return root.hasPorts && node === device && !input ? present([
                {port: "headphones", label: "Headphones", available: true, active: false},
                {port: "speaker", label: "Speaker", available: true, active: true}]) : [];
        }
        function otherPorts(input) {
            return root.hasPorts && !input
                ? present([{port: "hdmi", label: "HDMI", available: true, profile: "output:x"}]) : [];
        }
        function selectPort(entry, input) { root.record("choose_port:" + entry.port); }
    }
    QtObject {
        id: battery
        property bool available: root.hasBattery
        property int percent: 72
        property var entries: [{charging: true, status: "Charging"}]
        // The setting of the loose battery module, off until checkBatteryPercent turns it on.
        property var settings: ({"show-percent": false})
    }
    QtObject {
        id: power
        function can(action) { return true; }
    }

    // The percentage of the hidden battery button is written on this one, when its setting asks for it.
    // The description names Bluetooth as on or off only when the service has really read it.
    function checkBluetoothState() {
        const on = I18n.t("module.bluetooth.name") + ": " + I18n.t("common.on");
        const off = I18n.t("module.bluetooth.name") + ": " + I18n.t("common.off");
        const was = {known: bluetooth.known, stale: bluetooth.stale, powered: bluetooth.powered};
        bluetooth.stale = false;
        bluetooth.known = false;
        bluetooth.powered = false;
        require(bar.item.tooltip.includes(I18n.t("module.bluetooth.name"))
            && !bar.item.tooltip.includes(on) && !bar.item.tooltip.includes(off),
            "estado de Bluetooth sin leer: " + bar.item.tooltip);
        bluetooth.known = true;
        require(bar.item.tooltip.includes(off) && !bar.item.tooltip.includes(on),
            "Bluetooth apagado: " + bar.item.tooltip);
        bluetooth.powered = true;
        require(bar.item.tooltip.includes(on) && !bar.item.tooltip.includes(off),
            "Bluetooth encendido: " + bar.item.tooltip);
        // A reading out of date is no state: neither on nor off is claimed.
        bluetooth.stale = true;
        require(!bar.item.tooltip.includes(on) && !bar.item.tooltip.includes(off),
            "estado de Bluetooth desactualizado: " + bar.item.tooltip);
        bluetooth.stale = was.stale;
        bluetooth.known = was.known;
        bluetooth.powered = was.powered;
    }
    function checkBatteryPercent() {
        const percent = find(bar.item, "statusPercent");
        const strip = percent.parent;
        require(!percent.visible, "porcentaje sin pedirlo");
        const narrow = bar.item.implicitWidth;
        battery.settings = {"show-percent": true};
        strip.forceLayout();
        require(percent.visible && percent.text === "72%", "porcentaje en el botón: " + percent.text);
        require(bar.item.implicitWidth > narrow, "el botón no deja sitio al porcentaje");
        const last = find(bar.item, "statusBattery");
        require(percent.x > last.x && percent.y === last.y, "porcentaje fuera de la fila");
        bar.item.vertical = true;
        require(!percent.visible, "porcentaje en una barra vertical");
        bar.item.vertical = false;
        battery.settings = {"show-percent": false};
        strip.forceLayout();
        require(!percent.visible && bar.item.implicitWidth === narrow, "porcentaje que no se retira");
    }

    Window {
        id: window
        visible: true
        width: 390
        height: 700
        Loader {
            id: panel
            width: 390
            height: 440
        }
        Loader {
            id: bar
            y: 450
            Component.onCompleted: setSource(WIDGET_URL, {settings: {}, screen: null, services: root.services})
        }
        BarModule {
            id: reference
            y: 600
            settings: ({}); screen: null; services: ({})
            icon: Icons.glyph("active")
        }
    }

    function tile(name) { return find(panel.item, "eleven-" + name); }
    function shownTiles() {
        return ["wifi", "bluetooth", "nightlight", "sound", "microphone", "display"]
            .filter(name => tile(name).visible);
    }
    function top(item) { return item.mapToItem(panel.item, 0, 0).y; }
    // Every tile is one column wide, also alone on its row; full rows end at the edge of the grid.
    function checkTileRows() {
        const grid = find(panel.item, "elevenTiles");
        const share = (grid.width - (grid.columns - 1) * grid.spacing) / grid.columns;
        const was = hasBluetooth;
        for (const adapter of [false, true]) {
            hasBluetooth = adapter;
            grid.forceLayout();
            shownTiles().map(tile).forEach((item, index) => {
                const column = index % grid.columns;
                const where = "Bluetooth " + adapter + ", mosaico " + index + ": " + item.x + " + " + item.width;
                require(Math.abs(item.width - share) <= 1, "ancho de columna, " + where);
                require(Math.abs(item.x - column * (share + grid.spacing)) <= 1, "columna, " + where);
                require(column < grid.columns - 1 || Math.abs(item.x + item.width - grid.width) < 0.5,
                    "borde de la rejilla, " + where);
            });
        }
        hasBluetooth = was;
        grid.forceLayout();
    }
    function findAll(item, name, found = []) {
        if (item.objectName === name)
            found.push(item);
        for (const child of item.children)
            findAll(child, name, found);
        return found;
    }
    // Fill both lists; the rows exist as soon as the models change.
    function checkLists() {
        network.networks = [
            {ssid: "Casa", signal: 80, secured: true, active: true},
            {ssid: "Vecino", signal: 60, secured: true, active: false, security: "WPA2 802.1X"},
            {ssid: "Cafe", signal: 50, secured: false, active: false},
            {ssid: "Hotel", signal: 40, secured: true, active: false, security: "WPA2"},
            {ssid: "Bar", signal: 30, secured: false, active: false},
        ];
        // A saved profile is recognised by its network name, whatever the profile is called.
        network.wifiProfiles = [{name: "Casa", ssid: "Casa", uuid: "u-casa"},
            {name: "Office", ssid: "Cafe", uuid: "u-cafe"}];
        bluetooth.devices = [
            {name: "Auriculares", address: "AA", connected: true},
            {name: "Raton", address: "BB", connected: false},
            {name: "Teclado", address: "CC", connected: false},
            {name: "Mando", address: "DD", connected: false},
        ];
        bluetooth.powered = true;
        require(bluetooth.refreshes >= 1, "el panel no pide los dispositivos al abrir: " + bluetooth.refreshes);
        const wifiList = find(panel.item, "wifiList");
        const btList = find(panel.item, "bluetoothList");
        require(wifiList.visible && btList.visible, "listas ocultas con mosaicos");

        const rows = findAll(wifiList, "wifiNetwork");
        require(rows.length === 5 && rows[0].label === "Casa" && rows[1].label === "Vecino", "filas Wi-Fi: " + rows.length);
        // A saved profile that is not active, or a new open or WPA personal network, can be joined.
        require(!rows[0].joinable && !rows[1].joinable && rows[2].joinable && rows[3].joinable
            && !rows[4].joinable, "filas unibles");
        // The «Connected» line and the reason a network is not supported take the taller row; the others
        // keep their own height.
        require(rows[0].height === Theme.menuDetailHeight && rows[1].height === Theme.menuDetailHeight
            && rows[2].height === rows[2].implicitHeight && rows[0].height > rows[2].height,
            "alto de las filas Wi-Fi: " + rows[0].height + " " + rows[1].height + " " + rows[2].height);
        const signal = value => I18n.t("quicksettings.wifi_signal", {value: value});
        require(rows[1].contextLabel === I18n.t("network.join_unsupported")
            && rows[1].Accessible.description === I18n.t("network.join_unsupported") + ", " + signal(60)
            && rows[0].Accessible.description === I18n.t("common.connected") + ", " + signal(80)
            && rows[2].Accessible.description === signal(50),
            "motivo y señal de las filas Wi-Fi: " + rows[1].Accessible.description);
        // Only a row that can be joined is announced as a button.
        require(rows[2].Accessible.role === Accessible.Button && rows[1].Accessible.role === Accessible.StaticText
            && rows[0].Accessible.role === Accessible.StaticText, "rol de las filas Wi-Fi");
        const before = calls.length;
        rows[0].connect();
        rows[1].connect();
        rows[4].connect();
        require(calls.length === before, "conecta sin perfil compatible o ya activa: " + calls);
        checkJoinForm(rows[3]);
        rows[2].connect();
        require(calls.length === before + 1 && calls[before] === "connect:u-cafe", "conexión al perfil: " + calls);
        find(panel.item, "wifiRefresh").clicked();
        require(calls[calls.length - 1] === "refresh:true", "actualizar Wi-Fi: " + calls);
        network.busy = true;
        require(!find(panel.item, "wifiRefresh").interactive && !rows[2].joinable, "Wi-Fi ocupado");
        rows[2].connect();
        require(calls[calls.length - 1] === "refresh:true", "conecta con la red ocupada: " + calls);
        network.busy = false;

        const devices = findAll(btList, "bluetoothDevice");
        require(devices.length === 4 && devices[0].label === "Auriculares", "filas Bluetooth: " + devices.length);
        require(devices[0].height === Theme.menuDetailHeight && devices[1].height === devices[1].implicitHeight
            && devices[0].height > devices[1].height, "alto de las filas Bluetooth: " + devices[0].height);
        require(devices[1].Accessible.role === Accessible.Button, "rol de un dispositivo disponible");
        devices[1].toggle();
        require(calls[calls.length - 1] === "device:BB", "dispositivo Bluetooth: " + calls);
        bluetooth.busy = true;
        require(!devices[1].joinable && devices[1].Accessible.role === Accessible.StaticText, "dispositivo ocupado");
        devices[1].toggle();
        require(calls[calls.length - 1] === "device:BB" && calls.filter(call => call === "device:BB").length === 1,
            "dispositivo ocupado actúa: " + calls);
        bluetooth.busy = false;
        checkRevealStaysInside();
        checkJoinNoticeWithoutWifi();
    }
    // NetworkManager goes away during a join: the form leaves with the list and the reason stays in view,
    // although any other error of an unavailable network keeps quiet.
    function checkJoinNoticeWithoutWifi() {
        const networkNotice = find(panel.item, "quickNetworkError");
        const notice = find(panel.item, "quickMessage");
        for (const [key, ok] of [["network.nmcli_unavailable", false], ["network.nmcli_unavailable", true],
                ["network.output_limit", false]]) {
            findAll(find(panel.item, "wifiList"), "wifiNetwork")[3].connect();
            const field = find(panel.item, "wifiJoinPassword");
            require(field.visible, "formulario cerrado");
            root.hasNetwork = false;
            network.errorKey = "";
            network.error = "gone";
            network.errorKey = key;
            require(!networkNotice.visible && notice.message === "", "aviso sin red ni alta: " + networkNotice.text);
            network.joinFinished("Hotel", ok, key);
            require(!field.visible && networkNotice.visible && networkNotice.text === "gone" && notice.message === "",
                "el fallo del alta se pierde sin Wi-Fi: " + networkNotice.text + " / " + notice.message);
            root.hasNetwork = true;
            require(networkNotice.visible && networkNotice.text === "gone" && notice.message === "",
                "aviso del alta al volver la red: " + networkNotice.text + " / " + notice.message);
        }
        network.error = "";
        network.errorKey = "";
        require(!networkNotice.visible, "el aviso no se retira con el error");
    }
    // A new network asks for its password under the list; Escape gives the keyboard back to its row.
    function checkJoinForm(row) {
        const before = calls.length;
        const field = find(panel.item, "wifiJoinPassword");
        require(!field.visible, "formulario abierto sin pedirlo");
        row.forceActiveFocus();
        keys.keyClick(Qt.Key_Return);
        require(field.visible && field.textInput.activeFocus && calls.length === before, "no pide la contraseña");
        for (let index = 0; index < 8; index++)
            keys.keyClick(Qt.Key_A);
        network.errorKey = "network.join_wrong_password";
        network.joinFinished("Hotel", false, network.errorKey);
        const notice = find(panel.item, "quickMessage");
        network.error = "x";
        require(notice.message === "", "error duplicado: " + notice.message);
        keys.keyClick(Qt.Key_Escape);
        require(!field.visible && row.activeFocus && calls.length === before, "Escape no vuelve a la fila");
        const networkNotice = find(panel.item, "quickNetworkError");
        require(networkNotice.visible && networkNotice.text === "x" && notice.message === "",
            "el error de la unión se pierde sin formulario: " + networkNotice.text + " / " + notice.message);
        // Any other warning is told as it is: nothing says that a Wi-Fi change failed when there was none,
        // as after a status or radio reply that could not be read.
        for (const key of ["network.read_failed", "network.timeout", "network.action_failed"]) {
            network.errorKey = "";
            network.error = I18n.t(key);
            network.errorKey = key;
            require(networkNotice.visible && networkNotice.text === I18n.t(key) && notice.message === "",
                "aviso de " + key + ": " + networkNotice.text + " / " + notice.message);
        }
        network.error = "";
        network.errorKey = "";
        // Connected but not saved: the form stays with what it has to say and nothing left to send.
        row.connect();
        for (let index = 0; index < 8; index++)
            keys.keyClick(Qt.Key_A);
        network.errorKey = "network.join_autoconnect_failed";
        network.error = I18n.t(network.errorKey);
        network.joinFinished("Hotel", true, network.errorKey);
        const status = find(panel.item, "wifiJoinStatus");
        const close = find(panel.item, "wifiJoinCancel");
        require(status.visible && status.text === network.error && !field.visible && close.activeFocus
            && !find(panel.item, "wifiJoinConnect").visible, "aviso de perfil temporal: " + status.text);
        require(notice.message === "" && !networkNotice.visible, "aviso duplicado: " + notice.message);
        keys.keyClick(Qt.Key_Return);
        require(!status.visible && row.activeFocus, "Cerrar no vuelve a la fila");
        require(networkNotice.text === network.error && notice.message === "", "el aviso se pierde al cerrar");
        network.error = "";
        network.errorKey = "";
        row.connect();
        for (let index = 0; index < 8; index++)
            keys.keyClick(Qt.Key_A);
        keys.keyClick(Qt.Key_Return);
        require(calls.length === before + 1 && calls[before] === "join:Hotel", "no conecta la red nueva: " + calls);
        require(row.contextLabel === I18n.t("network.join_connecting")
            && row.Accessible.description === I18n.t("network.join_connecting") + ", "
                + I18n.t("quicksettings.wifi_signal", {value: 40}), "sin aviso de conexión");
        keys.keyClick(Qt.Key_Escape);
        network.joiningSsid = "";
        calls.splice(before, 1);
        // The later checks start from unscrolled lists.
        panel.item.forceActiveFocus();
        panelScroll().contentY = 0;
    }
    // The panel only scrolls what it owns: a control outside its contents, in a Flickable of its own, is left alone.
    function checkRevealStaysInside() {
        const foreign = Qt.createQmlObject(
            "import QtQuick; Flickable { visible: false; width: 50; height: 20; contentHeight: 300; "
            + "Item { objectName: 'far'; y: 200; width: 10; height: 10 } }", panel);
        const far = find(foreign, "far");
        require(far !== null, "no se creó el control ajeno");
        panel.item.reveal(far);
        require(foreign.contentY === 0, "el panel desplaza un Flickable ajeno: " + foreign.contentY);
        foreign.destroy();
    }
    // Whether something below item scrolls on its own.
    function scrollsInside(item) {
        return Array.from(item.children).some(child => child.contentY !== undefined || scrollsInside(child));
    }
    // A card is a Rectangle: the Columns inside it are the ones that place the rows, inner ones first.
    function layOutColumns(item) {
        for (const child of item.children)
            layOutColumns(child);
        if (typeof item.forceLayout === "function")
            item.forceLayout();
    }
    // The lists are cards like the sound ones: they show whole, the panel has the only scroll, and the
    // title of a list is not a box of its own.
    function checkListsWhole() {
        for (const [name, rowName, header] of [["wifiList", "wifiNetwork", "wifiHeader"],
                ["bluetoothList", "bluetoothDevice", "bluetoothHeader"]]) {
            const list = find(panel.item, name);
            layOutColumns(list);
            require(!scrollsInside(list), "desplazamiento dentro del panel: " + name);
            require(list.border.width === (Theme.crystal ? 1 : 0), "tarjeta de la lista: " + name);
            require(find(find(list, header), "rowBackground").border.width === 0
                && Qt.colorEqual(find(find(list, header), "rowBackground").color, Theme.clear),
                "el título parece un botón: " + name);
            for (const row of findAll(list, rowName)) {
                const bottom = row.mapToItem(list, 0, 0).y + row.height;
                require(bottom <= list.height, "fila cortada en " + name + ": " + row.label);
                require(row.bare === Theme.crystal, "fila con caja propia en la tarjeta: " + row.label);
            }
        }
        // The sliders come before the lists, so a long list never pushes them out of view.
        for (const name of ["volume", "inputVolume", "brightness"])
            require(top(find(panel.item, name)) < top(find(panel.item, "wifiList")), "bajo la lista: " + name);
    }
    // A row below the fold, reached with the keyboard, is scrolled into view: Enter would otherwise act
    // on a row nobody can see.
    // `where` names the theme in the messages. The Wi-Fi and Bluetooth lists go through the same checks
    // in every theme, so the tiled and the classic phases both call this.
    function checkListFocusScroll(where) {
        if (!network.wifiProfiles.some(profile => profile.ssid === "Bar"))
            network.wifiProfiles = [...network.wifiProfiles, {name: "Bar", ssid: "Bar", uuid: "u-bar"}];
        const wifiRow = findAll(find(panel.item, "wifiList"), "wifiNetwork")[4];
        const deviceRow = findAll(find(panel.item, "bluetoothList"), "bluetoothDevice")[3];
        require(wifiRow.label === "Bar" && wifiRow.joinable && wifiRow.activeFocusOnTab, "fila Wi-Fi enfocable " + where);
        require(deviceRow.label === "Mando" && deviceRow.activeFocusOnTab, "fila Bluetooth enfocable " + where);
        const outer = panelScroll();
        require(outer.contentY === 0, "el panel no parte arriba " + where + ": " + outer.contentY);
        // How many rows fit depends on the theme: the panel is cut through the Wi-Fi row, so that both
        // rows start out of view.
        const height = panel.height;
        panel.height = Math.min(height, Math.floor(wifiRow.mapToItem(outer, 0, 0).y + wifiRow.height / 2
            + height - outer.height));
        for (const row of [wifiRow, deviceRow]) {
            require(row.mapToItem(outer, 0, 0).y + row.height > outer.height,
                "la fila ya se veía " + where + ": " + row.label);
            require(!row.highlighted, "la fila resaltada sin foco " + where + ": " + row.label);
            row.forceActiveFocus();
            require(row.activeFocus && row.highlighted, "la fila con foco no se resalta " + where + ": " + row.label);
            const outerY = row.mapToItem(outer, 0, 0).y;
            require(outer.contentY > 0 && outerY >= 0 && outerY + row.height <= outer.height + 1,
                "no desplaza el panel al foco " + where + ": " + row.label + " " + outerY);
            outer.contentY = 0;
            panel.item.forceActiveFocus();
        }
        panel.height = height;
    }
    // The Flickable of the panel itself: the first one above the lists.
    function panelScroll() {
        let outer = find(panel.item, "wifiList").parent;
        while (outer.contentY === undefined)
            outer = outer.parent;
        return outer;
    }
    function listKinds() {
        return {
            wifi: {name: "Wi-Fi", list: "wifiList", rows: "wifiNetwork", model: network,
                key: "networks", index: 4, label: "Bar", idle: 2, change: {signal: 31}},
            bluetooth: {name: "Bluetooth", list: "bluetoothList", rows: "bluetoothDevice",
                model: bluetooth, key: "devices", index: 3, label: "Mando", idle: 1, change: {connected: true}}
        };
    }
    function listRows(kind) { return findAll(find(panel.item, kind.list), kind.rows); }
    function requireRowInView(kind, row, where) {
        const outer = panelScroll();
        const outerY = row.mapToItem(outer, 0, 0).y;
        require(outerY >= 0 && outerY + row.height <= outer.height + 1,
            "el panel no muestra la fila enfocada " + where + ": " + outerY);
    }
    // A scan that changes some signal, or a reconnection, assigns the whole list again and the rows are
    // rebuilt. The row past the third one that had the keyboard focus must get it back, and be in view
    // once the rows are placed (the Column does that later than the rebuild); if its network or device
    // is gone, the first row takes the focus. The row that has the focus also stays highlighted and
    // reachable with Tab while the service is busy.
    // One step per tick: start* focuses the row and assigns the list, check* looks at the result.
    function startListRefocus(kind, gone) {
        const rows = listRows(kind);
        const row = rows[kind.index];
        require(rows.length === (kind.model[kind.key]).length && row.label === kind.label,
            "fila enfocable " + kind.name + ": " + rows.length);
        row.forceActiveFocus();
        require(row.activeFocus, "la fila no toma el foco: " + kind.name);
        if (!gone) {
            kind.model.busy = true;
            const idle = rows[kind.idle];
            require(!row.joinable && row.activeFocus && row.highlighted && row.activeFocusOnTab,
                "la fila enfocada pierde el resaltado o el Tab con el servicio ocupado: " + kind.name);
            require(find(row, "rowBackground").border.width === Theme.borderWidth,
                "la fila enfocada sin borde de foco con el servicio ocupado: " + kind.name);
            require(!idle.activeFocusOnTab && !idle.highlighted, "la fila sin foco sigue en el Tab ocupado: " + kind.name);
            kind.model.busy = false;
        }
        const entries = kind.model[kind.key];
        listBackup = entries;
        // The list that is assigned must differ from the current one, or the Repeater keeps its rows and
        // nothing is rebuilt: when the row is not lost, its own entry changes (a new signal, a device that
        // connects), as a scan or a reconnection does.
        kind.model[kind.key] = entries.filter((entry, index) => !gone || index !== kind.index)
            .map((entry, index) => Object.assign({}, entry, !gone && index === kind.index ? kind.change : {}));
    }
    function checkListRefocus(kind, gone) {
        const rows = listRows(kind);
        if (gone) {
            require(rows.length === listBackup.length - 1 && rows[0].activeFocus,
                "el foco no pasa a la primera fila de " + kind.name + ": " + rows.length);
            requireRowInView(kind, rows[0], "al perder la enfocada");
            kind.model[kind.key] = listBackup;
        } else {
            require(rows.length === listBackup.length && rows[kind.index].label === kind.label
                && rows[kind.index].activeFocus, "el foco no vuelve a la fila de " + kind.name);
            requireRowInView(kind, rows[kind.index], "tras asignar la lista otra vez");
            kind.model[kind.key] = listBackup;
        }
    }
    // With the focus left on a tile above and the panel scrolled down with the wheel, a refresh that
    // rebuilds the rows of a list leaves the panel where it is.
    function startScrolledRefresh(kind) {
        const outer = panelScroll();
        const above = tile("wifi");
        outer.contentY = 0;
        above.forceActiveFocus();
        outer.contentY = outer.contentHeight - outer.height;
        require(above.activeFocus && above.mapToItem(outer, 0, 0).y + above.height <= 0,
            "el mosaico enfocado sigue a la vista antes de refrescar " + kind.name);
        scrolledTo = outer.contentY;
        listBackup = kind.model[kind.key];
        kind.model[kind.key] = listBackup.map(entry => Object.assign({}, entry, kind.change));
    }
    function checkScrolledRefresh(kind) {
        require(tile("wifi").activeFocus && panelScroll().contentY === scrolledTo,
            "el refresco de " + kind.name + " mueve el panel: " + panelScroll().contentY + " de " + scrolledTo);
        kind.model[kind.key] = listBackup;
    }
    // A scan that finds more networks pushes down the Bluetooth row that has the focus: it stays in view.
    function startListGrowth() {
        const kind = listKinds().bluetooth;
        const row = listRows(kind)[3];
        // From the top the reveal leaves the row on the bottom edge: any growth above pushes it out.
        panelScroll().contentY = 0;
        row.forceActiveFocus();
        require(row.activeFocus, "la fila Bluetooth no toma el foco antes de crecer la lista Wi-Fi");
        requireRowInView(kind, row, "antes de crecer la lista Wi-Fi");
        listBackup = network.networks;
        grownFrom = row.mapToItem(panelScroll().contentItem, 0, 0).y;
        network.networks = [...listBackup, ...[1, 2, 3].map(index =>
            Object.assign({}, listBackup[0], {ssid: "Nueva " + index, active: false}))];
    }
    function checkListGrowth() {
        const kind = listKinds().bluetooth;
        const row = listRows(kind)[3];
        require(listRows(listKinds().wifi).length === 8 && row.activeFocus, "la lista Wi-Fi no crece con el foco fuera");
        require(row.mapToItem(panelScroll().contentItem, 0, 0).y > grownFrom, "la fila Bluetooth no baja");
        requireRowInView(kind, row, "al crecer la lista Wi-Fi");
        network.networks = listBackup;
    }
    // Every port refresh assigns the list again and the port rows are rebuilt, like the lists above.
    function startPortRefocus(name, index, gone) {
        const row = findAll(panel.item, name)[index];
        row.forceActiveFocus(Qt.TabFocusReason);
        require(row.activeFocus && row.visualFocus, "la fila de puerto no toma el foco: " + name);
        focusedPort = row;
        audio.listPorts(gone);
    }
    function requirePortFocus(name, index, count, where) {
        const rows = findAll(panel.item, name);
        require(rows.length === count && rows[index] !== focusedPort && rows[index].activeFocus
            && rows[index].visualFocus, "foco de puerto " + where + ": " + name + " " + rows.length);
    }
    // A change in the list of devices or streams rebuilds their rows, the port rows inside included.
    function focusControl(name, index) {
        const control = findAll(panel.item, name)[index];
        require(!!control, "control sin crear: " + name + " " + index);
        control.forceActiveFocus(Qt.TabFocusReason);
        require(control.activeFocus, "el control no toma el foco: " + name);
        focusedPort = control;
    }
    function requireFocus(name, index, count, where) {
        const controls = findAll(panel.item, name);
        require(controls.length === count && controls[index] !== focusedPort && controls[index].activeFocus,
            "foco " + where + ": " + name + " " + controls.length + " " + panel.item.Window.activeFocusItem);
    }
    function deviceSteps() {
        return [
            () => {
                audio.outputList = [audio.hdmiDevice, audio.device];
                audio.inputList = [audio.webcam, audio.mic];
            },
            () => { focusControl("output", 1); audio.outputList = [audio.device]; },
            () => {
                requireFocus("output", 0, 1, "en la salida al cambiar la lista");
                focusControl("outputPort", 1);
                for (const key of [Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter])
                    require(press(key) === 1, "tecla " + key + " en la fila de puerto: " + calls);
                audio.outputList = [audio.hdmiDevice, audio.device];
            },
            () => {
                requireFocus("outputPort", 1, 2, "en el puerto al cambiar los dispositivos");
                audio.outputList = [audio.hdmiDevice];
            },
            () => {
                requireFocus("output", 0, 1, "sin el dispositivo del puerto");
                focusControl("input", 1);
                audio.inputList = [audio.mic];
            },
            () => {
                requireFocus("input", 0, 1, "en la entrada al cambiar la lista");
                audio.inputList = [audio.webcam, audio.mic];
            },
            () => { focusControl("input", 0); audio.inputList = [audio.mic]; },
            () => {
                requireFocus("input", 0, 1, "sin la entrada enfocada");
                audio.streamList = [audio.appStream, audio.callStream];
            },
            () => { focusControl("streamMute", 1); audio.streamList = [audio.callStream]; },
            () => {
                requireFocus("streamMute", 0, 1, "en la fuente al cambiar la lista");
                focusControl("streamVolume", 0);
                audio.streamList = [audio.appStream, audio.callStream];
            },
            () => { requireFocus("streamVolume", 1, 2, "en el volumen de la fuente"); audio.streamList = [audio.appStream]; },
            () => { requireFocus("streamMute", 0, 1, "sin la fuente enfocada"); audio.streamList = []; },
            () => {
                require(panel.item.activeFocus, "sin fuentes el foco queda en el panel");
                audio.outputList = null;
                audio.inputList = null;
                audio.streamList = null;
            }
        ];
    }
    // With the focus on a row of a list and that row left out of view (or cut) with the wheel, a refresh
    // gives it the focus back without moving the panel, neither while the rows are rebuilt nor once placed.
    property real heightBackup: 0
    function contentTop(item) { return item.mapToItem(panelScroll().contentItem, 0, 0).y; }
    function farFrom(control) {
        const outer = panelScroll();
        // Just past the row, not at the end: a list that gets shorter there would move the view by itself.
        return contentTop(control) >= outer.height ? 0
            : Math.min(contentTop(control) + control.height, outer.contentHeight - outer.height);
    }
    function startUnseenRefocus(name, index, place, change) {
        const outer = panelScroll();
        const control = findAll(panel.item, name)[index];
        control.forceActiveFocus(Qt.TabFocusReason);
        outer.contentY = place(control);
        const y = control.mapToItem(outer, 0, 0).y;
        require(control.activeFocus && (y < 0 || y + control.height > outer.height),
            "la fila enfocada sigue a la vista: " + name + " " + y);
        scrolledTo = outer.contentY;
        focusedPort = control;
        change();
        require(outer.contentY === scrolledTo,
            "reconstruir " + name + " mueve el panel: " + outer.contentY + " de " + scrolledTo);
    }
    function requireUnmoved(name, index, count) {
        requireFocus(name, index, count, "con la fila fuera de la vista");
        require(panelScroll().contentY === scrolledTo,
            "el refresco de " + name + " mueve el panel: " + panelScroll().contentY + " de " + scrolledTo);
    }
    function unseenSteps() {
        const kinds = listKinds();
        // Only the focused entry changes, so the rows keep their order.
        const refresh = kind => () => {
            listBackup = kind.model[kind.key];
            kind.model[kind.key] = listBackup.map((entry, at) =>
                Object.assign({}, entry, at === kind.index ? kind.change : {}));
        };
        const lose = (kind, index) => () => {
            listBackup = kind.model[kind.key];
            kind.model[kind.key] = listBackup.filter((entry, at) => at !== index);
        };
        // Twice in one turn: the second rebuild sees rows that are not placed yet.
        const twice = kind => () => {
            refresh(kind)();
            kind.model[kind.key] = listBackup.map(entry => Object.assign({}, entry));
        };
        const bottom = () => panelScroll().contentHeight - panelScroll().height;
        const halfCut = control => contentTop(control) + control.height / 2 - panelScroll().height;
        const restore = kind => kind.model[kind.key] = listBackup;
        const rowSteps = (kind, name, index, place, change, landing, count) => [
            () => startUnseenRefocus(name, index, place, change(kind)),
            () => { requireUnmoved(name, landing, listBackup.length - count); restore(kind); }
        ];
        return [
            () => {
                heightBackup = panel.height;
                panel.height = 260;
            },
            ...rowSteps(kinds.wifi, "wifiNetwork", 4, farFrom, refresh, 4, 0),
            ...rowSteps(kinds.wifi, "wifiNetwork", 4, bottom, refresh, 4, 0),
            ...rowSteps(kinds.wifi, "wifiNetwork", 4, halfCut, twice, 4, 0),
            ...rowSteps(kinds.wifi, "wifiNetwork", 4, farFrom, kind => lose(kind, 4), 0, 1),
            ...rowSteps(kinds.bluetooth, "bluetoothDevice", 3, farFrom, refresh, 3, 0),
            ...rowSteps(kinds.bluetooth, "bluetoothDevice", 3, halfCut, twice, 3, 0),
            ...rowSteps(kinds.bluetooth, "bluetoothDevice", 3, farFrom, kind => lose(kind, 3), 0, 1),
            () => startUnseenRefocus("output", 0, farFrom,
                () => audio.outputList = [audio.hdmiDevice, audio.device]),
            () => { requireUnmoved("output", 1, 2); audio.outputList = null; },
            () => startUnseenRefocus("input", 0, farFrom, () => audio.inputList = [audio.webcam, audio.mic]),
            () => { requireUnmoved("input", 1, 2); audio.inputList = null; },
            () => startUnseenRefocus("outputPort", 1, farFrom, () => audio.listPorts([])),
            () => requireUnmoved("outputPort", 1, 2),
            () => startUnseenRefocus("outputPort", 1, farFrom, () => audio.listPorts(["speaker"])),
            () => { requireUnmoved("outputPort", 0, 1); audio.listPorts([]); },
            () => startUnseenRefocus("outputOther", 0, farFrom, () => audio.listPorts([])),
            () => requireUnmoved("outputOther", 0, 1),
            () => startUnseenRefocus("streamMute", 0, farFrom,
                () => audio.streamList = [audio.callStream, audio.appStream]),
            () => requireUnmoved("streamMute", 1, 2),
            () => startUnseenRefocus("streamMute", 1, farFrom, () => audio.streamList = [audio.callStream]),
            () => { requireUnmoved("streamMute", 0, 1); audio.streamList = null; },
            // A row that showed whole and is pushed out of view is still brought back, also when the list
            // changes twice in one turn.
            () => {
                panelScroll().contentY = 0;
                focusControl("output", 0);
                audio.outputList = [audio.hdmiDevice, audio.device];
                audio.outputList = [audio.hdmiDevice, audio.webcam, audio.device];
            },
            () => {
                requireFocus("output", 2, 3, "con la fila a la vista");
                const outer = panelScroll();
                const row = findAll(panel.item, "output")[2];
                const y = row.mapToItem(outer, 0, 0).y;
                require(y >= 0 && y + row.height <= outer.height + 1,
                    "el panel no muestra la salida enfocada al crecer la lista: " + y);
                audio.outputList = null;
                panel.height = heightBackup;
            }
        ];
    }
    function checkAudioError() {
        const error = find(panel.item, "audioError");
        require(!error.visible, "aviso de audio sin fallo");
        audio.portError = "audio.ports_failed";
        require(error.visible && error.text === I18n.t("audio.ports_failed")
            && error.textFormat === Text.PlainText, "aviso de audio: " + error.text);
        audio.portError = "";
        require(!error.visible, "el aviso de audio no se retira");
    }
    function stepListRefocus() {
        const kinds = listKinds();
        const steps = [
            () => startListRefocus(kinds.wifi, false),
            () => { checkListRefocus(kinds.wifi, false); startListRefocus(kinds.wifi, true); },
            () => { checkListRefocus(kinds.wifi, true); startListRefocus(kinds.bluetooth, false); },
            () => { checkListRefocus(kinds.bluetooth, false); startListRefocus(kinds.bluetooth, true); },
            () => checkListRefocus(kinds.bluetooth, true),
            () => startScrolledRefresh(kinds.wifi),
            () => checkScrolledRefresh(kinds.wifi),
            () => startScrolledRefresh(kinds.bluetooth),
            () => checkScrolledRefresh(kinds.bluetooth),
            () => startListGrowth(),
            () => { checkListGrowth(); hasPorts = true; },
            () => startPortRefocus("outputPort", 1, []),
            () => { requirePortFocus("outputPort", 1, 2, "al reconstruir"); startPortRefocus("outputPort", 1, ["speaker"]); },
            () => { requirePortFocus("outputPort", 0, 1, "al perder su puerto"); startPortRefocus("outputOther", 0, []); },
            () => { requirePortFocus("outputOther", 0, 1, "en otras salidas"); checkAudioError(); },
            ...deviceSteps(),
            ...unseenSteps(),
            // The lists are whole again and everything back at the top for the next phases.
            () => {
                panel.item.forceActiveFocus();
                hasPorts = false;
                audio.listPorts([]);
                panelScroll().contentY = 0;
            }
        ];
        if (listStep < steps.length)
            steps[listStep++]();
        return listStep >= steps.length;
    }
    // The border drawn around a row with the keyboard focus belongs to the rows that act on Enter or a
    // click (the Wi-Fi and Bluetooth lists); the rest keep their look.
    function checkFocusBorderOnlyOnActionableRows() {
        const toggle = find(panel.item, "wifi");
        toggle.forceActiveFocus();
        require(toggle.activeFocus && toggle.switchInteractive && !toggle.actionable && toggle.highlighted,
            "interruptor Wi-Fi sin foco");
        require(find(toggle, "rowBackground").border.width === (toggle.cardRow ? Theme.borderWidth : 0),
            "borde de foco en una fila que no actúa por sí sola: " + find(toggle, "rowBackground").border.width);
        // A row that can join, and the connected one (it cannot): both show where the keyboard focus is,
        // but only the first one reacts to the pointer (hover and hand cursor follow `actionable`).
        const rows = listRows(listKinds().wifi);
        for (const [index, joinable] of [[2, true], [0, false]]) {
            const row = rows[index];
            row.forceActiveFocus();
            require(row.activeFocus && row.joinable === joinable && row.actionable === joinable
                && row.highlighted && find(row, "rowBackground").border.width === Theme.borderWidth,
                "borde de foco en la lista Wi-Fi: " + row.label);
        }
        panelScroll().contentY = 0;
    }
    // Space, Return and Enter on the row with the focus act once each; one that cannot act now ignores them.
    function checkRowsAnswerTheKeyboard() {
        const cases = [
            [listRows(listKinds().wifi)[2], "connect:u-cafe", network],
            [listRows(listKinds().bluetooth)[1], "device:BB", bluetooth],
        ];
        for (const [row, call, model] of cases) {
            row.forceActiveFocus();
            for (const key of [Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter]) {
                const before = calls.filter(entry => entry === call).length;
                keys.keyClick(key);
                require(calls.filter(entry => entry === call).length === before + 1,
                    "tecla " + key + " en " + row.label + ": " + calls);
            }
            // A busy service blocks the row: the keys do nothing.
            model.busy = true;
            const busyCalls = calls.length;
            for (const key of [Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter])
                keys.keyClick(key);
            model.busy = false;
            require(calls.length === busyCalls, "la fila ocupada responde al teclado: " + calls);
        }
        panelScroll().contentY = 0;
    }
    function statusIcons() {
        return ["statusNetwork", "statusBluetooth", "statusVolume", "statusDisplay", "statusBattery"]
            .map(name => find(bar.item, name))
            .filter(icon => icon && icon.visible);
    }
    // Each icon once and in the order of the bar's modules; the button stands in for exactly those.
    function requireIcons(names, modules, label) {
        const shown = statusIcons().map(icon => icon.objectName);
        require(JSON.stringify(shown) === JSON.stringify(names), "iconos " + label + ": " + shown);
        require(JSON.stringify(bar.item.replaces) === JSON.stringify(modules),
            "módulos sustituidos " + label + ": " + bar.item.replaces);
    }
    function requireStrip(count, vertical) {
        const widget = bar.item;
        const icons = statusIcons();
        const label = count + (vertical ? " vertical" : " horizontal");
        require(widget.showsStatus && icons.length === count, "iconos en la barra: " + label);
        require(Qt.colorEqual(widget.contentColor, Theme.clear), "icono genérico visible: " + label);
        const strip = icons[0].parent;
        // Crystal sizes them like any compact bar icon; Eleven follows the control height.
        const slot = Theme.crystal ? Theme.barIconCanvas : Math.max(12, Math.min(24, Theme.controlHeight - 8));
        const ink = Theme.crystal ? Theme.barIconInk : Math.round(slot * 5 / 6);
        require(icons.every(icon => icon.slotSize === slot && icon.inkSize === ink), "tamaño: " + label);
        for (let i = 1; i < icons.length; i++) {
            const before = icons[i - 1];
            require(vertical ? icons[i].x === before.x && icons[i].y > before.y
                : icons[i].y === before.y && icons[i].x > before.x, "orientación: " + label);
        }
        if (vertical) {
            require(widget.implicitHeight === strip.height + 2 * Theme.barPadding, "alto: " + label);
            require(strip.width === icons[0].width, "columnas vacías: " + label);
        } else {
            require(widget.implicitWidth === Math.max(44, strip.width + 2 * Theme.barPadding), "ancho: " + label);
            require(widget.implicitHeight === Theme.controlHeight, "alto: " + label);
            const last = icons[icons.length - 1];
            require(strip.width === last.x + last.width, "columnas vacías: " + label);
        }
    }
    function requireClassic() {
        require(find(panel.item, "bluetooth").visible, "interruptor clásico oculto");
        require(!find(panel.item, "elevenTiles").visible, "rejilla visible en tema clásico");
        require(["volumeCard", "brightnessCard"].every(name => find(panel.item, name).border.width === 0
            && find(panel.item, name).inset === 0), "tarjetas en tema clásico");
        require(!bar.item.showsStatus && statusIcons().length === 0, "tira en tema clásico");
        require(bar.item.implicitWidth === reference.implicitWidth, "ancho clásico del botón");
        require(bar.item.implicitHeight === reference.implicitHeight, "alto clásico del botón");
        require(bar.item.tooltip === I18n.t("module.quicksettings.name"), "descripción clásica");
    }

    // Outside Eleven and Crystal the strip appears only for the modules this button declares it stands in
    // for (the tray's ones, or those the layout turned off), and only with their icons (the others are still
    // on the bar). What the bar answers never changes it: that depends on the width of this button, which
    // depends on this, and a button that grew to a width where it does not fit would shrink again, over and over.
    function checkStripFollowsWhatItDeclares() {
        const widget = bar.item;
        require(!widget.showsStatus && statusIcons().length === 0 && widget.replaces.length === 0,
            "tira sin declarar nada");
        for (const answer of [["bluetooth", "audio"], ["network"], []]) {
            root.stoodIn = answer;
            require(!widget.showsStatus && statusIcons().length === 0
                && widget.implicitWidth === reference.implicitWidth, "la respuesta de la barra cambia el botón: " + answer);
        }
        root.stoodIn = null;
        widget.services = Object.assign({}, root.services, {overflow: [{id: "audio"}, {id: "tray"}]});
        require(JSON.stringify(widget.replaces) === '["audio"]', "módulos de la bandeja: " + widget.replaces);
        require(widget.showsStatus && Qt.colorEqual(widget.contentColor, Theme.clear), "tira con módulos en la bandeja");
        const wide = widget.implicitWidth;
        for (const answer of [["network"], []]) {
            root.stoodIn = answer;
            const shown = statusIcons().map(icon => icon.objectName);
            require(JSON.stringify(shown) === '["statusVolume"]', "iconos de lo que declara: " + shown);
            require(widget.showsStatus && widget.implicitWidth === wide, "ancho según la barra: " + answer);
        }
        root.stoodIn = null;
        widget.services = root.services;
        require(widget.replaces.length === 0 && !widget.showsStatus, "tira tras vaciar la bandeja");
    }

    // The case of the issue: the Eleven/Crystal layout applied over a classic theme turns the loose Wi-Fi,
    // Bluetooth and volume modules off, and they are in neither the tray nor the bar. The button stands in
    // for them, so that their status does not disappear; the loose battery, still on, is not repeated.
    function checkStripStandsInForTheModulesTheLayoutTurnedOff() {
        const widget = bar.item;
        // `layoutOff` is what the undo copy of the layout says it turned off (core/LayoutCopy.qml).
        const off = Object.assign({}, root.services, {network: {moduleEnabled: false}, bluetooth: null, audio: null,
            layoutOff: ["network", "bluetooth", "audio"]});
        // LIMIT OF THIS HARNESS: in the shell the controls read their own services for what is off; here they
        // keep the mocks, so that the strip has data (and no real service starts): the widget's map changes
        // without handing it to the controls. What is checked is what the button declares from its own map.
        widget.registered = false;
        widget.services = off;
        widget.registered = true;
        require(JSON.stringify(widget.looseOff) === '["network","bluetooth","audio"]', "módulos apagados: " + widget.looseOff);
        require(JSON.stringify(widget.replaces) === '["network","bluetooth","audio"]',
            "no declara los módulos apagados: " + widget.replaces);
        require(widget.showsStatus && !widget.tiles && Qt.colorEqual(widget.contentColor, Theme.clear),
            "icono genérico con los módulos sueltos apagados");
        const shown = statusIcons().map(icon => icon.objectName);
        require(JSON.stringify(shown) === '["statusNetwork","statusBluetooth","statusVolume"]',
            "iconos con los módulos sueltos apagados: " + shown);
        require(widget.tooltip !== "" && widget.tooltip !== I18n.t("module.quicksettings.name"),
            "descripción genérica con los módulos sueltos apagados: " + widget.tooltip);
        require(find(widget, "volumeGestures").enabled, "sin gestos de volumen con el audio suelto apagado");
        // A module the user turned off on purpose is not one the layout turned off: it is not brought back
        // as an icon, whatever else is off. The loose battery is the example the user would turn off.
        const own = (layoutOff, extra) => Object.assign({}, off, {layoutOff: layoutOff}, extra ?? {});
        const apply = map => {
            widget.registered = false;
            widget.services = map;
            widget.registered = true;
        };
        apply(own(["network"]));
        require(JSON.stringify(widget.looseOff) === '["network"]' && JSON.stringify(widget.replaces) === '["network"]',
            "declara lo que apagó el usuario: " + widget.replaces);
        require(JSON.stringify(statusIcons().map(icon => icon.objectName)) === '["statusNetwork"]',
            "iconos de lo que apagó el usuario");
        require(!find(widget, "volumeGestures").enabled, "gestos de volumen con el audio apagado por el usuario");
        apply(own([]));
        require(widget.looseOff.length === 0 && widget.replaces.length === 0 && !widget.showsStatus
            && statusIcons().length === 0, "tira con todo apagado por el usuario");
        // The battery has something to show only while the harness has one (it was taken away in an earlier phase).
        const hadBattery = hasBattery;
        hasBattery = true;
        apply(own(["network", "bluetooth", "audio"], {battery: null}));
        require(JSON.stringify(widget.replaces) === '["network","bluetooth","audio"]',
            "la batería apagada por el usuario reaparece: " + widget.replaces);
        apply(own(["network", "bluetooth", "audio", "battery"], {battery: null}));
        require(JSON.stringify(widget.replaces) === '["network","bluetooth","audio","battery"]',
            "la batería apagada por la disposición no se declara: " + widget.replaces);
        hasBattery = hadBattery;
        apply(off);
        // Without anything to show from them, nothing is declared and the generic icon stays.
        hasNetwork = false;
        hasBluetooth = false;
        hasAudio = false;
        require(widget.replaces.length === 0 && !widget.showsStatus, "declara módulos apagados sin estados");
        hasNetwork = true;
        hasBluetooth = true;
        hasAudio = true;
        widget.registered = false;
        widget.services = root.services;
        widget.registered = true;
        require(widget.looseOff.length === 0 && widget.replaces.length === 0 && !widget.showsStatus
            && statusIcons().length === 0, "tira tras volver a activar los módulos sueltos");
    }

    function press(key) {
        const before = calls.length;
        keys.keyClick(key);
        return calls.length - before;
    }
    function checkKeyboard() {
        for (const name of shownTiles()) {
            const item = tile(name);
            item.forceActiveFocus();
            for (const key of [Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter]) {
                // The tile may still be busy with an earlier action.
                for (let tries = 0; tries < 60 && !item.interactive; tries++)
                    keys.wait(50);
                require(press(key) === 1, "tecla " + key + " en " + name + ": " + calls);
                require(item.activeFocus, "foco perdido en " + name);
            }
        }
        const move = (from, key, to) => {
            tile(from).forceActiveFocus();
            keys.keyClick(key);
            require(tile(to).activeFocus, "flecha " + key + " desde " + from + " hacia " + to);
        };
        move("wifi", Qt.Key_Right, "bluetooth");
        move("bluetooth", Qt.Key_Left, "wifi");
        if (crystal) {
            move("bluetooth", Qt.Key_Right, "nightlight");
            move("wifi", Qt.Key_Down, "nightlight");
            move("nightlight", Qt.Key_Up, "wifi");
            move("bluetooth", Qt.Key_Down, "sound");
            move("microphone", Qt.Key_Down, "microphone");
            // The tile alone on the last row is also reached from the column with nothing below.
            move("sound", Qt.Key_Down, "microphone");
            move("microphone", Qt.Key_Up, "nightlight");
        } else {
            move("nightlight", Qt.Key_Down, "microphone");
            move("nightlight", Qt.Key_Right, "sound");
            move("bluetooth", Qt.Key_Down, "microphone");
            move("microphone", Qt.Key_Up, "bluetooth");
            move("sound", Qt.Key_Down, "sound");
        }
        move("wifi", Qt.Key_Up, "wifi");
        move("wifi", Qt.Key_Left, "wifi");
        move("wifi", Qt.Key_Tab, "bluetooth");

        const toggle = () => {
            const before = calls.length;
            tile("wifi").Accessible.toggleAction();
            return calls.length - before;
        };
        require(toggle() === 1, "toggle accesible: " + calls);

        const volume = find(panel.item, "volume");
        volume.forceActiveFocus();
        require(press(Qt.Key_Right) === 1 && volume.activeFocus, "el deslizador pierde sus flechas");

        network.busy = true;
        const wifi = tile("wifi");
        wifi.forceActiveFocus();
        require(wifi.enabled && wifi.activeFocus && wifi.opacity < 1, "mosaico ocupado sin foco");
        require(press(Qt.Key_Return) === 0 && press(Qt.Key_Space) === 0, "mosaico ocupado actúa: " + calls);
        require(wifi.activeFocus, "mosaico ocupado pierde el foco");
        require(toggle() === 0, "toggle accesible en mosaico ocupado: " + calls);
        network.busy = false;
    }
    function checkScroll() {
        let view = find(panel.item, "elevenTiles");
        while (view.contentY === undefined)
            view = view.parent;
        const low = find(panel.item, "streamVolume");
        low.forceActiveFocus();
        const y = low.mapToItem(view, 0, 0).y;
        require(view.contentY > 0 && y >= 0 && y + low.height <= view.height + 1, "no desplaza al foco: " + y);
        tile("wifi").forceActiveFocus();
        require(view.contentY === 0, "no vuelve arriba: " + view.contentY);
    }

    Timer {
        interval: 50
        running: true
        repeat: true
        property int ticks: 0
        property var unloading: null
        onTriggered: {
            if (++ticks > 180) {
                console.error("Tiempo agotado en fase " + root.phase);
                Qt.exit(2);
                return;
            }
            // keys.* spins the event loop: stop so this handler is not re-entered midway.
            running = false;
            try {
                // Exit only once the singleton has let go of the mocks: engine teardown would
                // otherwise re-evaluate its bindings against half-destroyed objects.
                if (unloading) {
                    if (!unloading.running) {
                        console.log("QUICK_SETTINGS_ELEVEN_PASSED");
                        Qt.exit(0);
                        return;
                    }
                } else if (root.minimal ? root.verifyMinimal() : root.verifyFull()) {
                    unloading = bar.item.quickSettings;
                    if (!root.minimal)
                        root.rebuildFocusedRows();
                    panel.active = false;
                    bar.active = false;
                }
            } catch (error) {
                console.error(error);
                Qt.exit(1);
                return;
            }
            running = true;
        }
    }

    // Both lists rebuild while one of their rows has the focus, and the panel closes in the same turn:
    // what was deferred until the new rows exist must go away with it (issue #267; a TypeError or a
    // ReferenceError in the output fails the run).
    function rebuildFocusedRows() {
        for (const [list, name, model, key] of [["wifiList", "wifiNetwork", network, "networks"],
                ["bluetoothList", "bluetoothDevice", bluetooth, "devices"]]) {
            const rows = findAll(find(panel.item, list), name);
            const last = rows[rows.length - 1];
            last.forceActiveFocus();
            require(last.activeFocus, "la fila no toma el foco antes de cerrar: " + list);
            model[key] = model[key].slice(0, -1);
        }
    }

    function ready() {
        const settings = bar.item?.quickSettings;
        if (!settings?.brightness || settings.widgets !== 1)
            return false;
        // Brightness is read only once the panel opens (below), so it is not waited for here.
        if (!minimal && (!settings.nightlightReady || settings.probingGamma))
            return false;
        panel.setSource(PANEL_URL, {settings: {}, screen: null, services: panelServices(false)});
        return true;
    }

    // What the panel sees of the loose Wi-Fi and Bluetooth modules: off like in the Eleven/Crystal
    // layout, or still active.
    // LIMIT OF THIS HARNESS: in the shell the panel and the shared controls (QuickSettings) get the same
    // map, so with the loose module off the controls load their own service. Here the controls keep the
    // bar's map, with the mocks, so they have data either way, and only the panel sees this one. The
    // panel's own conditions (looseNetworkOff, looseBluetoothOff, the Bluetooth refresh) are tested
    // faithfully; what is not is the controls switching to a service of their own when the module is off.
    function panelServices(loose) {
        return Object.assign({}, services, {network: loose ? network : {moduleEnabled: false},
                                            bluetooth: loose ? bluetooth : null});
    }

    function verifyMinimal() {
        if (phase === 0) {
            if (ready())
                phase++;
        } else if (phase === 1) {
            requireClassic();
            Theme.themeName = style;
            phase++;
        } else if (phase === 2) {
            // Opening the panel looks for the tool and reads it: wait until that first read has ended.
            if (bar.item.quickSettings.brightness.busy)
                return false;
            require(!bar.item.quickSettings.brightness.available, "brillo sin brightnessctl");
            require(find(panel.item, "elevenTiles").visible, "rejilla oculta");
            require(!find(panel.item, "bluetooth").visible, "interruptor clásico con mosaicos");
            require(bluetooth.refreshes >= 1, "el panel no pide los dispositivos al abrir");
            require(JSON.stringify(shownTiles()) === '["bluetooth"]', "mosaicos: " + shownTiles());
            require(tile("bluetooth").x === 0 && tile("bluetooth").y === 0, "hueco de un mosaico ausente");
            // No hardware at all, no output either: the loose Bluetooth and audio modules are still on the
            // bar (the audio one with the glyph of a missing output), so their icons are on the button.
            requireStrip(2, false);
            requireIcons(["statusBluetooth", "statusVolume"], ["bluetooth", "audio"], "sin hardware");
            require(statusIcons()[0].text === Icons.glyph("bluetooth"), "glifo de Bluetooth");
            require(statusIcons()[1].text === "X", "glifo sin salida: " + statusIcons()[1].text);
            require(find(bar.item, "volumeGestures").enabled, "gestos sin salida");
            require(bar.item.tooltip.includes(I18n.t("module.bluetooth.name"))
                && bar.item.tooltip.includes(I18n.t("audio.no_device")), "descripción: " + bar.item.tooltip);
            require(!bar.item.tooltip.includes("42%") && !bar.item.tooltip.includes("0%"),
                "volumen inventado sin salida: " + bar.item.tooltip);
            hasNetwork = true;
            phase++;
        } else if (phase === 3) {
            require(!tile("wifi").visible, "mosaico Wi-Fi sin adaptador");
            requireStrip(3, false);
            requireIcons(["statusNetwork", "statusBluetooth", "statusVolume"],
                ["network", "bluetooth", "audio"], "con red por cable");
            require(statusIcons()[0].text === "N", "icono de red por cable");
            // Switch live to the other tiled theme.
            Theme.themeName = crystal ? "eleven" : "crystalshell";
            phase++;
        } else if (phase === 4) {
            requireStrip(3, false);
            const grid = find(panel.item, "elevenTiles");
            require(grid.visible && grid.columns === (Theme.crystal ? 2 : 3), "columnas: " + grid.columns);
            bar.item.vertical = true;
            phase++;
        } else if (phase === 5) {
            requireStrip(3, true);
            bar.item.vertical = false;
            Theme.themeName = "retro-terminal";
            phase++;
        } else if (phase === 6) {
            requireClassic();
            return true;
        }
        return false;
    }

    // The output and input devices are folded on opening; the row naming the current one unfolds them.
    function checkDeviceToggles() {
        for (const [name, row, device, key, opener] of [
                ["outputToggle", "output", "USB", "quicksettings.output_device", Qt.Key_Return],
                ["inputToggle", "input", "Mic USB", "quicksettings.input_device", Qt.Key_Space]]) {
            const toggle = find(panel.item, name);
            require(toggle.visible && !toggle.expanded && !find(panel.item, row).visible,
                "los dispositivos no salen plegados: " + name);
            require(toggle.label === I18n.t(key, {name: device}) && toggle.activeFocusOnTab
                && toggle.Accessible.role === Accessible.Button
                && toggle.Accessible.description === I18n.t("quicksettings.devices_show"),
                "fila del dispositivo actual: " + toggle.label);
            toggle.forceActiveFocus(Qt.TabFocusReason);
            require(press(opener) === 0 && toggle.expanded && find(panel.item, row).visible
                && toggle.Accessible.description === I18n.t("quicksettings.devices_hide"),
                "no despliega con el teclado: " + name);
            // Folding with the focus on a row hands it to the row that folded them.
            find(panel.item, row).forceActiveFocus(Qt.TabFocusReason);
            require(find(panel.item, row).activeFocus, "el dispositivo no toma el foco: " + row);
            toggle.flip();
            require(!toggle.expanded && toggle.activeFocus, "el foco se pierde al plegar: " + name);
            toggle.Accessible.pressAction();
            require(toggle.expanded, "la acción accesible no despliega: " + name);
        }
        panel.item.forceActiveFocus();
    }

    function verifyFull() {
        if (phase === 0) {
            if (ready())
                phase++;
        } else if (phase === 1) {
            requireClassic();
            // Classic themes keep the loose modules, so nothing stands in for their panels.
            require(!find(panel.item, "battery").actionable && !find(panel.item, "networkPanel").visible,
                "accesos a paneles en el tema clásico");
            require(bar.item.replaces.length === 0, "el tema clásico oculta módulos");
            Theme.themeName = style;
            phase++;
        } else if (phase === 2) {
            // Opening the panel read the brightness: its card appears once that read has ended.
            if (!bar.item.quickSettings.brightness.available)
                return false;
            if (!find(panel.item, "outputToggle").expanded) {
                checkDeviceToggles();
                return false;
            }
            // The column may not have placed the card that just appeared: wait until no position changes
            // for four consecutive ticks (the timer's tick limit still applies). The requires below judge them.
            const positions = JSON.stringify(["volume", "brightness", "output", "inputVolume", "input",
                "wifiList", "bluetoothList", "stream", "battery"].map(name => top(find(panel.item, name))));
            if (positions !== placed) {
                placed = positions;
                placedTicks = 0;
                return false;
            }
            if (++placedTicks < 4)
                return false;
            const grid = find(panel.item, "elevenTiles");
            require(grid.visible && shownTiles().length === 5, "mosaicos: " + shownTiles());
            // The switch lives in the notification centre of the clock panel, so the service being there
            // adds no tile here: a second control for the same state would be a duplicate.
            require(dnd.doNotDisturb === false && !find(panel.item, "eleven-dnd"), "No molestar duplicado");
            for (const name of ["wifi", "bluetooth", "nightlight"])
                require(!find(panel.item, name).visible, "interruptor clásico con mosaicos: " + name);
            const [wifi, bt, night, sound, mic] = shownTiles().map(tile);
            if (crystal) {
                require(wifi.y === bt.y && night.y === sound.y && night.y > wifi.y && mic.y > night.y, "filas");
                require(wifi.x < bt.x && night.x === wifi.x && mic.x === wifi.x && sound.x === bt.x, "columnas");
            } else {
                require(wifi.y === bt.y && bt.y === night.y && sound.y === mic.y && sound.y > wifi.y, "filas");
                require(wifi.x < bt.x && bt.x < night.x && sound.x === wifi.x && mic.x === bt.x, "columnas");
            }
            const circle = item => find(item, "tileCircle");
            require(find(wifi, "tileBackground").radius === (crystal ? Theme.controlRadius : 6), "radio");
            if (crystal) {
                require(circle(wifi).width === 32 && circle(wifi).height === 32 && circle(wifi).radius === 16,
                    "círculo del icono");
                require(!Qt.colorEqual(circle(wifi).color, circle(bt).color), "estado en el círculo");
                require(Qt.colorEqual(find(wifi, "tileBackground").color, find(bt, "tileBackground").color),
                    "mosaico activo relleno");
            } else {
                require(Qt.colorEqual(circle(wifi).color, Theme.clear), "círculo en Eleven");
            }
            for (const name of ["volumeCard", "brightnessCard"])
                require(find(panel.item, name).border.width === (crystal ? 1 : 0), "tarjeta: " + name);
            require([wifi, bt, night, sound, mic].every(item => item.x + item.width <= grid.width
                && item.height >= (crystal ? 48 : 72)), "tamaño de los mosaicos");
            checkTileRows();
            for (const name of ["volume", "volumeMute", "brightness", "output", "inputVolume", "inputMute",
                                "input", "stream", "streamMute", "streamVolume", "battery"])
                require(find(panel.item, name).visible, "control oculto: " + name);
            require(top(find(panel.item, "volume")) >= top(grid) + grid.height, "volumen sobre la rejilla");
            // The Bluetooth list is hidden while Bluetooth is off: phase 3 checks its place, with it on.
            const tops = ["volume", "output", "inputVolume", "input", "brightness", "wifiList", "stream",
                "battery"].map(name => top(find(panel.item, name)));
            require(tops.every((y, index) => index === 0 || y > tops[index - 1]), "orden del panel: " + tops);

            require(wifi.active && wifi.status === I18n.t("common.on"), "estado Wi-Fi");
            require(!bt.active && bt.status === I18n.t("common.off"), "estado Bluetooth");
            require(sound.active && sound.status === "42%", "estado del sonido");
            require(mic.active && mic.status === I18n.t("common.on"), "estado del micrófono");
            requireIcons(["statusNetwork", "statusBluetooth", "statusVolume", "statusBattery"],
                ["network", "bluetooth", "audio", "battery"], "completos");
            // The displays module, when on, is one more icon after the volume.
            bar.item.services = Object.assign({}, root.services, {displayEnabled: true});
            requireIcons(["statusNetwork", "statusBluetooth", "statusVolume", "statusDisplay", "statusBattery"],
                ["network", "bluetooth", "audio", "display", "battery"], "con pantallas");
            require(bar.item.tooltip.includes(I18n.t("quicksettings.displays")), "descripción sin pantallas");
            bar.item.services = root.services;
            checkVolumeGestures();
            checkIconClicks();
            checkSection();
            // The power profiles are only in the battery panel: the row opens it.
            const batteryLink = find(panel.item, "battery");
            require(batteryLink.actionable && batteryLink.activeFocusOnTab, "batería sin acceso a su panel");
            batteryLink.Accessible.pressAction();
            require(JSON.stringify(opened) === '["battery"]', "no abre la batería: " + opened);
            sound.clicked();
            mic.clicked();
            require(!sound.active && sound.status === I18n.t("quicksettings.muted"), "sonido silenciado");
            require(!mic.active && mic.status === I18n.t("quicksettings.muted"), "micrófono silenciado");
            require(bar.item.tooltip.includes(I18n.t("quicksettings.muted")), "descripción sin silencio");
            sound.clicked();
            mic.clicked();

            requireStrip(4, false);
            require(statusIcons()[1].text === Icons.glyph("bluetooth"), "glifo de Bluetooth");
            for (const part of ["Casa", I18n.t("module.bluetooth.name"), "42%",
                                I18n.t("quicksettings.battery", {value: "72%"})])
                require(bar.item.tooltip.includes(part), "descripción: " + bar.item.tooltip);
            require(Qt.colorEqual(statusIcons()[3].color, Theme.barForeground), "batería normal");
            checkBluetoothState();
            checkBatteryPercent();
            checkKeyboard();
            checkScroll();
            checkLists();
            // Connected: the tile names the network.
            require(tile("wifi").status === "Casa", "red en el mosaico: " + tile("wifi").status);
            battery.percent = 10;
            battery.entries = [{charging: false, status: "Discharging"}];
            phase++;
        } else if (phase === 3) {
            if (listStep === 0) {
                // The lists are now far down: phase 2 left the panel scrolled to the last focused row.
                panelScroll().contentY = 0;
                const tops = ["wifiList", "bluetoothList", "stream"].map(name => top(find(panel.item, name)));
                require(find(panel.item, "bluetoothList").visible && tops[0] < tops[1] && tops[1] < tops[2],
                    "orden de las listas: " + tops);
                checkListsWhole();
                checkListFocusScroll("en un tema con mosaicos");
                require(Qt.colorEqual(statusIcons()[3].color, Theme.critical), "batería crítica");
            }
            // The lists are assigned again a few times: each step needs the rows placed in between.
            if (!stepListRefocus())
                return;
            bar.item.vertical = true;
            phase++;
        } else if (phase === 4) {
            requireStrip(4, true);
            hasBattery = false;
            phase++;
        } else if (phase === 5) {
            requireStrip(3, true);
            requireIcons(["statusNetwork", "statusBluetooth", "statusVolume"],
                ["network", "bluetooth", "audio"], "sin batería");
            // Without a battery, a button that stands in for the power one still leads to the profiles.
            stoodIn = ["battery"];
            const powerLink = find(panel.item, "battery");
            require(powerLink.visible && powerLink.actionable
                && powerLink.icon === Icons.glyph("profile-performance")
                && powerLink.label === I18n.t("battery.power_profile"), "sin batería no hay acceso a los perfiles");
            opened = [];
            powerLink.Accessible.pressAction();
            require(JSON.stringify(opened) === '["battery"]', "no abre los perfiles: " + opened);
            stoodIn = null;
            require(!powerLink.visible, "fila de energía con su botón en la barra");
            bar.item.vertical = false;
            phase++;
        } else if (phase === 6) {
            requireStrip(3, false);
            hasSound = false;
            phase++;
        } else if (phase === 7) {
            // Without an output the loose audio module is still on the bar, with the glyph of a missing
            // output and its gestures: so is the volume icon here.
            requireStrip(3, false);
            requireIcons(["statusNetwork", "statusBluetooth", "statusVolume"],
                ["network", "bluetooth", "audio"], "sin salida de audio");
            require(statusIcons()[2].text === "X", "glifo sin salida: " + statusIcons()[2].text);
            require(find(bar.item, "volumeGestures").enabled, "gestos sin salida");
            require(bar.item.tooltip.includes(I18n.t("audio.no_device")), "descripción sin salida: " + bar.item.tooltip);
            require(!bar.item.tooltip.includes("42%") && !bar.item.tooltip.includes("0%"),
                "volumen inventado sin salida: " + bar.item.tooltip);
            require(!tile("sound").visible && !tile("microphone").visible, "mosaicos de audio sin audio");
            // The remaining tiles close the gap left by the audio ones.
            require(JSON.stringify(shownTiles()) === '["wifi","bluetooth","nightlight"]', "mosaicos sin audio");
            require(crystal ? tile("nightlight").y > tile("wifi").y && tile("nightlight").x === tile("wifi").x
                : tile("nightlight").y === tile("wifi").y && tile("nightlight").x > tile("bluetooth").x,
                "hueco sin audio");
            bar.item.vertical = true;
            hasBluetooth = false;
            phase++;
        } else if (phase === 8) {
            // No adapter: the loose module hides, so does its icon, and the button stops standing in for it.
            if (!genericStep) {
                requireStrip(2, true);
                requireIcons(["statusNetwork", "statusVolume"], ["network", "audio"], "sin adaptador");
                // Neither a connection nor the audio module (its service is not loaded): the controls
                // remain (brightness), the button has no status and shows the generic icon again.
                hasNetwork = false;
                hasAudio = false;
                bar.item.vertical = false;
                genericStep = true;
                return false;
            }
            require(!bar.item.showsStatus && statusIcons().length === 0, "tira sin estados");
            require(bar.item.replaces.length === 0, "módulos sustituidos sin estados");
            require(!find(bar.item, "volumeGestures").enabled, "gestos de volumen sin el módulo de audio");
            require(Qt.colorEqual(bar.item.contentColor, Theme.barForeground), "falta el icono genérico");
            require(bar.item.implicitWidth === reference.implicitWidth, "ancho del icono genérico");
            require(bar.item.tooltip === I18n.t("module.quicksettings.name"), "descripción genérica");
            hasNetwork = true;
            hasAudio = true;
            hasBluetooth = true;
            Theme.themeName = "retro-terminal";
            phase++;
        } else if (phase === 9) {
            requireClassic();
            if (!declaredChecked) {
                checkStripFollowsWhatItDeclares();
                // This check turns the Wi-Fi and Bluetooth services off and on again, which empties and
                // rebuilds the rows of both lists: their layout is only done on the next turn, so the
                // list checks below wait for it instead of reading rows that have not been placed yet.
                checkStripStandsInForTheModulesTheLayoutTurnedOff();
                declaredChecked = true;
                return false;
            }
            // The lists follow the loose modules, not the theme. Data is still loaded from before.
            require(network.wifiEnabled && bluetooth.powered && network.networks.length > 0
                && bluetooth.devices.length > 0, "sin datos para las listas");
            // Loose modules off (the layout turned them off) in the classic theme: the lists are the only way in.
            require(find(panel.item, "wifiList").visible && find(panel.item, "bluetoothList").visible,
                "listas ocultas con el módulo suelto apagado en el tema clásico");
            require(findAll(panel.item, "wifiNetwork").length === 5
                && findAll(panel.item, "bluetoothDevice").length === 4, "filas en el tema clásico");
            // Keyboard focus on a row past the third one scrolls its list and the panel here too.
            checkListFocusScroll("en el tema clásico");
            checkFocusBorderOnlyOnActionableRows();
            checkRowsAnswerTheKeyboard();
            // Forgetting and pairing: only where the service can pair, built only when asked for.
            const manage = find(panel.item, "bluetoothManage");
            require(!manage.visible, "gestión de Bluetooth ofrecida sin poder emparejar");
            bluetooth.canPair = true;
            require(manage.visible && manage.label === I18n.t("bluetooth.manage")
                && find(panel.item, "bluetoothSearch") === null, "botón de gestión de Bluetooth");
            manage.clicked();
            require(find(panel.item, "bluetoothSearch") !== null && !find(panel.item, "bluetoothList").visible
                && manage.label === I18n.t("bluetooth.manage_close"), "la gestión no sustituye a la lista");
            manage.clicked();
            require(find(panel.item, "bluetoothSearch") === null && find(panel.item, "bluetoothList").visible,
                "cerrar la gestión no devuelve la lista");
            // The adapter going off closes it for good: turning it on again does not reopen it.
            manage.clicked();
            bluetooth.powered = false;
            require(!manage.visible && find(panel.item, "bluetoothSearch") === null,
                "gestión de Bluetooth abierta con el adaptador apagado");
            checkHiddenSection();
            bluetooth.powered = true;
            require(manage.visible && find(panel.item, "bluetoothSearch") === null
                && manage.label === I18n.t("bluetooth.manage"), "encender el adaptador reabre la gestión");
            // Left open: turning the loose module on has to close it.
            manage.clicked();
            // The loose modules are active again: no duplicate lists, whatever the theme.
            refreshed = bluetooth.refreshes;
            panel.item.services = panelServices(true);
            phase++;
        } else if (phase === 10) {
            requireClassic();
            require(!find(panel.item, "bluetoothManage").visible && find(panel.item, "bluetoothSearch") === null,
                "gestión de Bluetooth con el módulo suelto activo");
            require(bluetooth.releases === 3,"cerrar la gestión no suelta la búsqueda: " + bluetooth.releases);
            bluetooth.canPair = false;
            require(!find(panel.item, "wifiList").visible && !find(panel.item, "bluetoothList").visible,
                "listas duplicadas con el módulo suelto activo en el tema clásico");
            require(find(panel.item, "wifiNetwork") === null && find(panel.item, "bluetoothDevice") === null,
                "filas con el módulo suelto activo en el tema clásico");
            require(!find(panel.item, "networkPanel").visible, "acceso a Red con su botón en la barra");
            // The loose Bluetooth module reads the devices itself: the panel does not ask again.
            require(bluetooth.refreshes === refreshed, "el panel pide dispositivos con el módulo suelto activo");
            Theme.themeName = crystal ? "crystalshell" : "eleven";
            phase++;
        } else if (phase === 11) {
            require(find(panel.item, "elevenTiles").visible, "rejilla oculta");
            // The bar hides the loose network and Bluetooth buttons behind this one: their lists and the
            // way to the network panel are here, and the Bluetooth devices are read again.
            require(find(panel.item, "wifiList").visible && find(panel.item, "bluetoothList").visible,
                "listas con los módulos sueltos activos en un tema con mosaicos");
            require(findAll(panel.item, "bluetoothDevice").length === 4, "dispositivos Bluetooth del botón único");
            require(bluetooth.refreshes > refreshed, "el panel no pide dispositivos al sustituir al Bluetooth suelto");
            bluetooth.canPair = true;
            require(find(panel.item, "bluetoothManage").visible, "sin gestión de Bluetooth con su botón oculto");
            bluetooth.canPair = false;
            const link = find(panel.item, "networkPanel");
            require(link.visible && link.actionable && link.activeFocusOnTab, "sin acceso al panel de Red");
            opened = [];
            link.Accessible.pressAction();
            require(JSON.stringify(opened) === '["network"]', "no abre Red: " + opened);
            // The bar keeps the loose network and battery buttons (no room for this one, or this one in
            // the tray): nothing stands in for them here, whatever the theme.
            stoodIn = ["audio"];
            phase++;
        } else if (phase === 12) {
            require(!find(panel.item, "wifiList").visible && !find(panel.item, "networkPanel").visible,
                "red duplicada con su botón en la barra");
            require(find(panel.item, "wifiNetwork") === null, "filas Wi-Fi con su botón en la barra");
            require(!find(panel.item, "bluetoothList").visible && find(panel.item, "bluetoothDevice") === null,
                "Bluetooth duplicado con su botón en la barra");
            require(!find(panel.item, "battery").actionable, "acceso a la batería con su botón en la barra");
            // Its button is on the bar (or the module is off): no tile for the displays.
            require(!tile("display").visible, "mosaico de pantallas con su botón en la barra");
            stoodIn = ["audio", "display"];
            const displays = tile("display");
            require(displays.visible && displays.text === I18n.t("quicksettings.displays")
                && displays.Accessible.role === Accessible.Button && !displays.Accessible.checkable
                && !displays.Accessible.checked && find(displays, "tileArrow").visible
                && !find(tile("wifi"), "tileArrow").visible, "mosaico de pantallas");
            // Same size as the rest, with the Displays tile alone on its row or not.
            checkTileRows();
            // Centred on the right edge, with the margin of the row arrows and clear of the text.
            const arrow = find(displays, "tileArrow");
            const at = arrow.mapToItem(displays, 0, 0);
            require(Math.abs(at.y + arrow.height / 2 - displays.height / 2) <= 1
                && Math.abs(displays.width - at.x - arrow.width - Theme.spacing) <= 1
                && displays.width - displays.rightPadding <= at.x, "flecha del mosaico de pantallas");
            opened = [];
            displays.forceActiveFocus(Qt.TabFocusReason);
            require(press(Qt.Key_Return) === 0 && JSON.stringify(opened) === '["display"]',
                "no abre Pantallas: " + opened);
            displays.Accessible.toggleAction();
            require(opened.length === 1, "Pantallas se anuncia como interruptor");
            panel.item.forceActiveFocus();
            stoodIn = null;
            // Off again, with the same tiled theme: the lists come back.
            panel.item.services = panelServices(false);
            phase++;
        } else if (phase === 13) {
            require(!find(panel.item, "networkPanel").visible, "acceso a Red sin el módulo");
            require(find(panel.item, "wifiList").visible && find(panel.item, "bluetoothList").visible,
                "listas ocultas con el módulo suelto apagado en un tema con mosaicos");
            require(findAll(panel.item, "wifiNetwork").length === 5
                && findAll(panel.item, "bluetoothDevice").length === 4, "filas en un tema con mosaicos");
            require(bluetooth.refreshes > refreshed, "el panel no pide dispositivos al apagarse el módulo suelto");
            return true;
        }
        return false;
    }
}
'''

QML_LIST_ROW_HOVER = r'''
import QtQuick
import QtTest
import Quickshell
import qs.core
import qs.ui

ShellRoot {
    id: root

    function require(condition, message) {
        if (!condition)
            throw new Error(message);
    }

    TestCase { id: pointer; when: false }

    Window {
        id: win
        visible: true
        width: 320
        height: 300
        Column {
            Repeater {
                // The last one is for checkBareRow.
                model: 5
                ListRow {
                    required property int index
                    objectName: "row" + index
                    width: 320
                    height: index === 4 ? 40 : 60
                    label: "Fila " + index
                    // 0 acts on a click, 1 keeps the focus highlight without acting, 2 is a switch, 3 is plain.
                    actionable: index === 0
                    focusHighlight: index === 1
                    switchVisible: index === 2
                    switchInteractive: index === 2
                    activeFocusOnTab: true
                }
            }
        }
    }

    function find(item, name) {
        if (item.objectName === name)
            return item;
        for (const child of item.children) {
            const match = find(child, name);
            if (match)
                return match;
        }
        return null;
    }
    function row(index) { return find(win.contentItem, "row" + index); }
    function over(index) {
        const item = row(index);
        pointer.mouseMove(item, item.width / 2, item.height / 2);
    }

    function verify() {
        const rows = [0, 1, 2, 3].map(row);
        require(rows.every(item => item && item.height === 60), "filas: " + rows);
        // The pointer sits outside every row first: nothing is highlighted.
        pointer.mouseMove(win.contentItem, 5, 290);
        require(rows.every(item => !item.highlighted), "resaltada sin puntero");
        // The pointer really tracks: the row that acts lights up.
        over(0);
        require(rows[0].highlighted, "la fila accionable no se resalta al pasar el puntero");
        require(!rows[1].highlighted && !rows[2].highlighted && !rows[3].highlighted, "resaltan otras filas");
        // A row that only keeps the focus highlight, or is plain, does not.
        over(1);
        require(!rows[0].highlighted, "la fila accionable sigue resaltada fuera del puntero");
        require(!rows[1].highlighted, "la fila con foco no accionable se resalta al pasar el puntero");
        over(3);
        require(!rows[3].highlighted, "una fila simple se resalta al pasar el puntero");
        // A row that becomes actionable while the pointer already rests on it lights up without a new move.
        over(3);
        rows[3].actionable = true;
        require(rows[3].highlighted, "la fila que pasa a ser accionable no se resalta bajo el puntero");
        rows[3].actionable = false;
        require(!rows[3].highlighted, "la fila que deja de ser accionable sigue resaltada");
        over(2);
        require(rows[2].highlighted, "la fila con interruptor no se resalta al pasar el puntero");
        // The keyboard focus still marks the row that cannot act, and the plain one stays unmarked.
        over(3);
        rows[1].forceActiveFocus();
        require(rows[1].activeFocus && rows[1].highlighted, "la fila con foco no accionable pierde el resalte del foco");
        rows[3].forceActiveFocus();
        require(rows[3].activeFocus && !rows[3].highlighted && !rows[1].highlighted, "resalte de foco en una fila simple");
        pointer.mouseMove(win.contentItem, 5, 290);
        checkBareRow();
        return true;
    }

    // On a card theme a bare row has the fill of its card: only a border shows its highlight.
    function checkBareRow() {
        Theme.themeName = "crystalshell";
        const item = row(4);
        item.bare = true;
        item.actionable = true;
        const background = find(item, "rowBackground");
        require(Theme.rowStyle === "card" && !item.highlighted && background.border.width === 0,
            "fila sin caja con borde en reposo");
        over(4);
        require(item.highlighted && background.border.width === Theme.borderWidth
            && Qt.colorEqual(background.border.color, Theme.accent), "fila sin caja sin resalte visible al pasar el puntero");
        pointer.mouseMove(win.contentItem, 5, 290);
        require(background.border.width === 0, "fila sin caja con borde tras salir el puntero");
    }

    Timer {
        interval: 100
        running: true
        repeat: true
        property int ticks: 0
        onTriggered: {
            if (++ticks > 60) {
                console.error("Tiempo agotado");
                Qt.exit(2);
                return;
            }
            if (!win.visible || ticks < 3)
                return;
            // pointer.* spins the event loop: do not re-enter.
            running = false;
            try {
                root.verify();
                console.log("LIST_ROW_HOVER_PASSED");
                Qt.exit(0);
            } catch (error) {
                console.error(error);
                Qt.exit(1);
            }
        }
    }
}
'''
