import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

sys.path.insert(0, str(ROOT / "lib"))
from tests.unit.probe_process import run_in_group
from tests.unit.test_panelhost import probe_host

from swayshell.config import validate_config
from swayshell.manifest import discover
from swayshell.resolve import resolve

NODE = shutil.which("node")
QS = shutil.which("quickshell") or shutil.which("qs")
MODULES = ("battery", "brightness", "bluetooth", "nightlight", "power")


class HardwareTests(unittest.TestCase):
    def test_contract_and_settings(self):
        manifests, errors = discover(ROOT / "shell/modules", official_roots=(ROOT / "shell/modules",))
        self.assertEqual(errors, {})
        defaults = json.loads((ROOT / "config/config.default.json").read_text())
        for name in MODULES:
            self.assertEqual(defaults["modules"][name]["enabled"],
                             name in {"battery", "brightness", "bluetooth", "nightlight"})
            self.assertFalse(manifests[name]["defaultEnabled"])
            settings = manifests[name]["settings"]
            cases = [(None, None, True)]
            for key, rule in settings.items():
                if rule["type"] == "bool":
                    for value in (True, False, 1, 0, "true", None):
                        cases.append((key, value, type(value) is bool))
                else:
                    for value in (rule["min"], rule["max"], rule["min"] - 1, rule["max"] + 1, True, "10", 1.5):
                        valid = type(value) is int and rule["min"] <= value <= rule["max"]
                        cases.append((key, value, valid))
            for key, value, valid in cases:
                config = validate_config({"modules": {name: {"enabled": True,
                    "settings": {} if key is None else {key: value}}}}, defaults)
                runtime, report = resolve(config, manifests, errors, {})
                self.assertEqual(name in runtime["modules"], valid, (name, key, value, report))
                if valid:
                    expected_section = "center" if name in {"brightness", "nightlight"} else "right"
                    self.assertIn([name], runtime["layout"][expected_section])
                    self.assertTrue(runtime["modules"][name]["panel"].endswith("/Panel.qml"))

    def test_bluetooth_packages_are_optional_for_the_modules_that_pair(self):
        manifests, errors = discover(ROOT / "shell/modules", official_roots=(ROOT / "shell/modules",))
        self.assertEqual(errors, {})
        for name in ("bluetooth", "quicksettings"):
            packages = manifests[name]["packages"]
            for package in ("bluez", "python3-gobject-base"):
                self.assertIn(package, packages["optional"], name)
                self.assertNotIn(package, packages.get("required", []), name)
        # Without bluez (bluetoothctl) the module stays active and the package is only reported.
        defaults = json.loads((ROOT / "config/config.default.json").read_text())
        config = validate_config({"modules": {"bluetooth": {"enabled": True}}}, defaults)
        _, report = resolve(config, manifests, errors, {}, installed=lambda package: package != "bluez")
        entry = next(row for row in report if row["id"] == "bluetooth")
        self.assertEqual((entry["status"], entry["missing"], entry["optional"]), ("active", [], ["bluez"]))

    def test_services_do_not_shadow_item_properties(self):
        forbidden = re.compile(r"\bproperty\s+\S+\s+(enabled|state|visible|opacity|focus)\s*:")
        for path in (ROOT / "shell").rglob("*Service.qml"):
            self.assertIsNone(forbidden.search(path.read_text()), str(path))

    @unittest.skipUnless(NODE, "node requerido")
    def test_node(self):
        result = subprocess.run(  # noqa: S603 - resolved Node, fixed local test
            [NODE, "--test", str(ROOT / "tests/unit/hardware.test.js")],
            capture_output=True, text=True, check=False, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def run_qml(self, qml, prepare=None):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "shell"
            root.mkdir()
            (root.parent / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            for name in ("core", "ui", "modules"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            if prepare:
                prepare(root)
            (root / "shell.qml").write_text(qml.replace("FIXTURE", json.dumps(str(root))))
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory}
            result = run_in_group(
                [QS, "-p", str(root / "shell.qml"), "--no-color"],
                env=env, timeout=12,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "is not a type",
                          "Cannot assign", "Failed to load", "Process failed to start"):
                self.assertNotIn(error, output)
            return output

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_a_probe_that_outlasts_its_deadline_is_asked_again_not_taken_for_missing(self):
        # With the machine under load `test -x` can take longer than the deadline. That decides nothing:
        # the run ends with finished(-1), `checked` stays false (so `missing` too) and the next ask looks again.
        def prepare(root):
            mock = root / "mock"
            mock.mkdir()
            source = (ROOT / "shell/core/LocalRunner.qml").read_text(encoding="utf-8")
            for old, new in (("interval: 1500", "interval: 100"),
                             ('command: ["/usr/bin/test", "-x", runner.executable]',
                              'command: runner.slow ? ["/usr/bin/sleep", "3"] : ["/usr/bin/test", "-x", runner.executable]'),
                             ("    property bool declared: false\n", "    property bool declared: false\n    property bool slow: true\n")):
                self.assertIn(old, source)
                source = source.replace(old, new, 1)
            (mock / "LocalRunner.qml").write_text(source)

        output = self.run_qml('''
import QtQuick
import Quickshell
import "mock"
ShellRoot {
    property int phase: 0
    function state(name) {
        console.log("STATE " + name + " " + JSON.stringify([runner.checked, runner.exists, runner.missing, runner.busy]));
    }
    LocalRunner {
        id: runner
        executable: "/usr/bin/true"
        onFinished: (code, data) => console.log("FINISHED " + code)
    }
    Timer {
        interval: 600; running: true
        onTriggered: {
            if (phase === 0) {
                state("slow");
                runner.slow = false;
                runner.run([]);
                phase = 1;
                restart();
            } else {
                state("fast");
                Qt.quit();
            }
        }
    }
    Component.onCompleted: runner.run([])
}
''', prepare)
        lines = [line.split("qml: ", 1)[1] for line in output.splitlines()
                 if line.split("qml: ", 1)[-1].startswith(("STATE ", "FINISHED "))]
        # The slow probe: the run ended with -1 and nothing was decided.
        self.assertEqual(lines[:2], ["FINISHED -1", "STATE slow [false,false,false,false]"], output)
        # The next run asks again, finds the tool and runs it.
        self.assertEqual(lines[2:], ["FINISHED 0", "STATE fast [true,true,false,false]"], output)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_a_probe_ended_by_a_signal_ends_the_run_at_once_and_decides_nothing(self):
        # The probe killed from outside (not by the deadline, which stays at 1500 ms here) must not leave the
        # run waiting for its own 15 s deadline, nor mark the tool as missing.
        def prepare(root):
            mock = root / "mock"
            mock.mkdir()
            source = (ROOT / "shell/core/LocalRunner.qml").read_text(encoding="utf-8")
            old = 'command: ["/usr/bin/test", "-x", runner.executable]'
            self.assertIn(old, source)
            (mock / "LocalRunner.qml").write_text(
                source.replace(old, 'command: ["/usr/bin/sh", "-c", "kill -9 $$"]', 1))

        output = self.run_qml('''
import QtQuick
import Quickshell
import "mock"
ShellRoot {
    LocalRunner {
        id: runner
        executable: "/usr/bin/true"
        onFinished: (code, data) => console.log("FINISHED " + code)
    }
    Timer {
        interval: 700; running: true
        onTriggered: {
            console.log("STATE " + JSON.stringify([runner.checked, runner.exists, runner.missing, runner.busy]));
            Qt.quit();
        }
    }
    Component.onCompleted: runner.run([])
}
''', prepare)
        lines = [line.split("qml: ", 1)[1] for line in output.splitlines()
                 if line.split("qml: ", 1)[-1].startswith(("STATE ", "FINISHED "))]
        self.assertEqual(lines, ["FINISHED -1", "STATE [false,false,false,false]"], output)

    @staticmethod
    def slow_probe_runner(interval=100):
        # LocalRunner whose existence probe sleeps while `slow` is set (and whose deadline is `interval` ms).
        source = (ROOT / "shell/core/LocalRunner.qml").read_text(encoding="utf-8")
        for old, new in (("interval: 1500", f"interval: {interval}"),
                         ('command: ["/usr/bin/test", "-x", runner.executable]',
                          'command: runner.slow ? ["/usr/bin/sleep", "3"] : ["/usr/bin/test", "-x", runner.executable]'),
                         ("    property bool declared: false\n", "    property bool declared: false\n    property bool slow: true\n")):
            if old not in source:
                raise AssertionError(old)
            source = source.replace(old, new, 1)
        return source

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_a_probe_that_decides_nothing_tells_those_who_only_wait_for_checked(self):
        # A caller that only calls check() and waits for `checked` (GammaProbe, KeybindingsService,
        # NightlightService) must hear that the probe ended without an answer, or its wait never ends.
        def prepare(root):
            (root / "mock").mkdir()
            (root / "mock" / "LocalRunner.qml").write_text(self.slow_probe_runner())

        output = self.run_qml('''
import QtQuick
import Quickshell
import "mock"
ShellRoot {
    property int ended: 0
    LocalRunner {
        id: runner
        executable: "/usr/bin/true"
        onProbeEnded: { ended++; console.log("ENDED " + ended); }
        onCheckedChanged: console.log("CHECKED " + checked)
    }
    property int phase: 0
    Timer {
        interval: 600; running: true; repeat: true
        onTriggered: {
            console.log("STATE " + JSON.stringify([runner.checked, runner.exists, runner.missing, runner.busy]));
            if (phase++ === 0) {
                runner.slow = false;
                runner.check();
            } else Qt.quit();
        }
    }
    Component.onCompleted: runner.check()
}
''', prepare)
        lines = [line.split("qml: ", 1)[1] for line in output.splitlines()
                 if line.split("qml: ", 1)[-1].startswith(("STATE ", "ENDED ", "CHECKED "))]
        # One ending for the lapsed probe (the exit that follows the signal does not report it again),
        # nothing decided; then the next check() asks again and finds the tool without a second ending.
        self.assertEqual(lines[:2], ["ENDED 1", "STATE [false,false,false,false]"], output)
        self.assertEqual(lines[2:], ["CHECKED true", "STATE [true,true,false,false]"], output)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_a_probe_ended_by_a_signal_also_tells_those_who_wait_for_checked(self):
        def prepare(root):
            (root / "mock").mkdir()
            source = (ROOT / "shell/core/LocalRunner.qml").read_text(encoding="utf-8")
            old = 'command: ["/usr/bin/test", "-x", runner.executable]'
            self.assertIn(old, source)
            (root / "mock" / "LocalRunner.qml").write_text(
                source.replace(old, 'command: ["/usr/bin/sh", "-c", "kill -9 $$"]', 1))

        output = self.run_qml('''
import QtQuick
import Quickshell
import "mock"
ShellRoot {
    LocalRunner {
        id: runner
        executable: "/usr/bin/true"
        onProbeEnded: console.log("ENDED")
    }
    Timer {
        interval: 700; running: true
        onTriggered: {
            console.log("STATE " + JSON.stringify([runner.checked, runner.exists, runner.missing, runner.busy]));
            Qt.quit();
        }
    }
    Component.onCompleted: runner.check()
}
''', prepare)
        lines = [line.split("qml: ", 1)[1] for line in output.splitlines()
                 if line.split("qml: ", 1)[-1].startswith(("STATE ", "ENDED"))]
        self.assertEqual(lines, ["ENDED", "STATE [false,false,false,false]"], output)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_a_run_asked_while_the_killed_probe_is_closing_gets_a_new_probe(self):
        # After the deadline's signal 9 the probe is still `running` until it exits. A run() in that gap
        # waits for a new probe instead of ending with finished(-1) without having checked anything.
        def prepare(root):
            (root / "mock").mkdir()
            (root / "mock" / "LocalRunner.qml").write_text(self.slow_probe_runner())

        output = self.run_qml('''
import QtQuick
import Quickshell
import "mock"
ShellRoot {
    LocalRunner {
        id: runner
        executable: "/usr/bin/true"
        onProbeEnded: { runner.slow = false; console.log("RUN " + runner.run([])); }
        onFinished: (code, data) => console.log("FINISHED " + code)
    }
    Timer {
        interval: 900; running: true
        onTriggered: {
            console.log("STATE " + JSON.stringify([runner.checked, runner.exists, runner.missing, runner.busy]));
            Qt.quit();
        }
    }
    Component.onCompleted: runner.check()
}
''', prepare)
        lines = [line.split("qml: ", 1)[1] for line in output.splitlines()
                 if line.split("qml: ", 1)[-1].startswith(("STATE ", "RUN ", "FINISHED "))]
        self.assertEqual(lines, ["RUN true", "FINISHED 0", "STATE [true,true,false,false]"], output)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_a_check_asked_while_the_killed_probe_is_closing_is_asked_again(self):
        # Same gap, but with a bare check() (nobody called run()): whoever only waits for `checked`
        # (GammaProbe.waiting, KeybindingsService.waitingForReader, NightlightService.startPending)
        # must not be left hanging because the call found the signalled probe still running.
        def prepare(root):
            (root / "mock").mkdir()
            (root / "mock" / "LocalRunner.qml").write_text(self.slow_probe_runner())

        output = self.run_qml('''
import QtQuick
import Quickshell
import "mock"
ShellRoot {
    property int ended: 0
    LocalRunner {
        id: runner
        executable: "/usr/bin/true"
        onProbeEnded: { ended++; runner.slow = false; runner.check(); console.log("ENDED " + ended); }
        onCheckedChanged: console.log("CHECKED " + checked)
    }
    Timer {
        interval: 900; running: true
        onTriggered: {
            console.log("STATE " + JSON.stringify([runner.checked, runner.exists, runner.missing, runner.busy, runner.recheck]));
            Qt.quit();
        }
    }
    Component.onCompleted: runner.check()
}
''', prepare)
        lines = [line.split("qml: ", 1)[1] for line in output.splitlines()
                 if line.split("qml: ", 1)[-1].startswith(("STATE ", "ENDED ", "CHECKED "))]
        self.assertEqual(lines, ["ENDED 1", "CHECKED true", "STATE [true,true,false,false,false]"], output)

    @staticmethod
    def slow_service_mock(root, services):
        # Mock directory with the slow-probe LocalRunner and the given services (qs.core import dropped).
        mock = root / "mock"
        mock.mkdir()
        (mock / "LocalRunner.qml").write_text(HardwareTests.slow_probe_runner())
        for name in ("HardwareModel.js", "SwayKeys.js"):
            (mock / name).symlink_to(ROOT / "shell/core" / name)
        for name in services:
            source = (ROOT / "shell/core" / f"{name}.qml").read_text(encoding="utf-8")
            (mock / f"{name}.qml").write_text(source.replace("import qs.core\n", "", 1))

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_keybindings_stops_waiting_for_the_reader_when_its_check_is_too_slow(self):
        # The keys page shows "unavailable" instead of waiting for ever, and the next refresh asks again.
        output = self.run_qml('''
import QtQuick
import Quickshell
import "mock"
ShellRoot {
    KeybindingsService { id: keys }
    Timer {
        id: report
        property int phase: 0
        interval: 700; running: true; repeat: true
        onTriggered: {
            console.log("STATE " + JSON.stringify([keys.waitingForReader, keys.messageKey, keys.busy]));
            if (phase++ === 0) {
                keys.message("");
                keys.refresh();
                console.log("WAIT " + keys.waitingForReader);
            } else Qt.quit();
        }
    }
    Component.onCompleted: keys.refresh()
}
''', lambda root: self.slow_service_mock(root, ["KeybindingsService"]))
        lines = [line.split("qml: ", 1)[1] for line in output.splitlines()
                 if line.split("qml: ", 1)[-1].startswith(("STATE ", "WAIT "))]
        unavailable = 'STATE [false,"about.keys.unavailable",false]'
        self.assertEqual(lines, [unavailable, "WAIT true", unavailable], output)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_nightlight_drops_the_pending_start_when_its_checks_are_too_slow(self):
        # The switch is not left dead: the start that waited for the probes is dropped, nothing starts,
        # and pressing it again asks again.
        output = self.run_qml('''
import QtQuick
import Quickshell
import "mock"
ShellRoot {
    NightlightService {
        id: night
        settings: ({temperature: 4500})
    }
    Timer {
        id: report
        property int phase: 0
        interval: 700; running: true; repeat: true
        onTriggered: {
            console.log("STATE " + JSON.stringify([night.startPending, night.active, night.checked]));
            if (phase++ === 0) {
                night.toggle();
                console.log("WAIT " + night.startPending);
            } else Qt.quit();
        }
    }
    Component.onCompleted: { night.toggle(); console.log("WAIT " + night.startPending); }
}
''', lambda root: self.slow_service_mock(root, ["NightlightService"]))
        lines = [line.split("qml: ", 1)[1] for line in output.splitlines()
                 if line.split("qml: ", 1)[-1].startswith(("STATE ", "WAIT "))]
        self.assertEqual(lines, ["WAIT true", "STATE [false,false,false]",
                                 "WAIT true", "STATE [false,false,false]"], output)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_gamma_probe_stops_waiting_when_its_check_is_too_slow(self):
        # QuickSettings disables the Night Light controls while GammaProbe is busy: a check that
        # outlasts its deadline must not leave `waiting` set until the panel is reopened.
        def prepare(root):
            (root / "mock").mkdir()
            (root / "mock" / "LocalRunner.qml").write_text(self.slow_probe_runner())
            gamma = (ROOT / "shell/modules/quicksettings/GammaProbe.qml").read_text(encoding="utf-8")
            self.assertIn("import qs.core\n", gamma)  # LocalRunner comes from the mock directory here
            (root / "mock" / "GammaProbe.qml").write_text(gamma.replace("import qs.core\n", "", 1))

        output = self.run_qml('''
import QtQuick
import Quickshell
import "mock"
ShellRoot {
    GammaProbe { id: gamma }
    Timer {
        interval: 700; running: true
        onTriggered: {
            console.log("STATE " + JSON.stringify([gamma.busy, gamma.waiting, gamma.supported]));
            Qt.quit();
        }
    }
}
''', prepare)
        lines = [line.split("qml: ", 1)[1] for line in output.splitlines()
                 if line.split("qml: ", 1)[-1].startswith("STATE ")]
        self.assertEqual(lines, ["STATE [false,false,true]"], output)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_power_profiles_say_so_when_the_check_is_too_slow_and_ask_again_on_the_next_request(self):
        # The first existence probe outlasts its deadline: the panel is told ("unavailable", not an
        # unanswered reading with the buttons off), and the next request checks again and reads.
        def prepare(root):
            mock = root / "mock"
            mock.mkdir()
            (mock / "HardwareModel.js").symlink_to(ROOT / "shell/core/HardwareModel.js")
            # The first probe sleeps (and is killed at the 100 ms deadline); later ones run `test`.
            probe = root / "probe.sh"
            probe.write_text('#!/bin/sh\n'
                             'marker="$(dirname "$0")/probed"\n'
                             'if [ -e "$marker" ]; then exec /usr/bin/test "$@"; fi\n'
                             ': > "$marker"\nexec /usr/bin/sleep 3\n', encoding="utf-8")
            probe.chmod(0o700)
            runner = self.slow_probe_runner()
            old = 'runner.slow ? ["/usr/bin/sleep", "3"] : ["/usr/bin/test", "-x", runner.executable]'
            self.assertIn(old, runner)
            (mock / "LocalRunner.qml").write_text(
                runner.replace(old, f'["{probe}", "-x", runner.executable]', 1), encoding="utf-8")
            script = root / "powerprofilesctl"
            script.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$(dirname "$0")/calls.log"\n'
                              'printf "* balanced:\\n    Driver: x\\n  power-saver:\\n    Driver: x\\n"\n',
                              encoding="utf-8")
            script.chmod(0o700)
            service = (ROOT / "shell/core/PowerProfilesService.qml").read_text(encoding="utf-8")
            (mock / "PowerProfilesService.qml").write_text(
                service.replace("/usr/bin/powerprofilesctl", str(script)), encoding="utf-8")

        output = self.run_qml('''
import QtQuick
import Quickshell
import "mock"
ShellRoot {
    PowerProfilesService { id: ppd }
    Timer {
        id: report
        property int phase: 0
        interval: 600; running: true; repeat: true
        onTriggered: {
            console.log("STATE " + JSON.stringify([ppd.answered, ppd.unavailable, ppd.available,
                ppd.activeProfile, ppd.busy]));
            if (phase++ === 0) ppd.refresh(true);
            else Qt.quit();
        }
    }
    Component.onCompleted: ppd.refresh(true)
}
''', prepare)
        lines = [line.split("qml: ", 1)[1] for line in output.splitlines()
                 if line.split("qml: ", 1)[-1].startswith("STATE ")]
        self.assertEqual(lines, ['STATE [true,true,false,"",false]',
                                 'STATE [true,false,true,"balanced",false]'], output)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_the_sway_reload_outlives_the_page_that_asked_for_it(self):
        def prepare(root):
            mock = root / "mock"
            mock.mkdir()
            for name in ("LocalRunner.qml", "SettingsModel.js"):
                (mock / name).symlink_to(ROOT / "shell/core" / name)
            (mock / "helper.py").write_text('import time\ntime.sleep(0.5)\nprint("sway.validate_timeout")\n')
            service = (ROOT / "shell/core/SwayReload.qml").read_text(encoding="utf-8")
            service = service.replace('Quickshell.shellPath("core/sway_reload.py")',
                                      'Quickshell.shellPath("mock/helper.py")')
            service = service.replace("Quickshell.execDetached(", "fake.execDetached(")
            (mock / "SwayReload.qml").write_text(service[:service.rindex("}")] + '''
    QtObject {
        id: fake
        function execDetached(command) { console.log("NOTIFY " + command.join("|")); }
    }
}
''')
            (mock / "I18n.qml").write_text('''pragma Singleton
import Quickshell
Singleton { function t(key) { return key; } }
''')
            (mock / "qmldir").write_text("singleton I18n 1.0 I18n.qml\nsingleton SwayReload 1.0 SwayReload.qml\n"
                                         "LocalRunner 1.0 LocalRunner.qml\n")

        output = self.run_qml('''
import QtQuick
import Quickshell
import "mock" as Mock
ShellRoot {
    property int phase: 0
    // Stands for the Sway page of Settings.
    Loader {
        id: page; active: true
        sourceComponent: Item {
            Component.onCompleted: Mock.SwayReload.viewers++
            Component.onDestruction: Mock.SwayReload.viewers--
        }
    }
    Component.onCompleted: Mock.SwayReload.run()
    Connections {
        target: Mock.SwayReload
        function onBusyChanged() { if (!Mock.SwayReload.busy) step.restart(); }
    }
    Timer {
        id: step; interval: 50
        onTriggered: {
            console.log("ANSWER " + phase + " " + Mock.SwayReload.message);
            if (++phase === 2) return Qt.quit();
            Mock.SwayReload.run();
            page.active = false; // the panel is closed while the helper is still at work
        }
    }
}
''', prepare)
        self.assertIn("ANSWER 0 sway.validate_timeout", output)
        self.assertIn("ANSWER 1 sway.validate_timeout", output)
        # Only the answer nobody was looking at is notified.
        self.assertEqual(output.count("NOTIFY "), 1, output)
        self.assertGreater(output.index("NOTIFY "), output.index("ANSWER 0"))
        self.assertIn("NOTIFY /usr/bin/notify-send|--|settings.reload_sway|sway.validate_timeout", output)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_an_answer_arriving_while_settings_closes_is_notified(self):
        def prepare(root):
            (root.parent / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            # The real core, except that the answer and the notification are in the test's hands.
            (root / "core").unlink()
            (root / "core").mkdir()
            for path in (ROOT / "shell/core").iterdir():
                if path.name != "SwayReload.qml":
                    (root / "core" / path.name).symlink_to(path, target_is_directory=path.is_dir())
            service = (ROOT / "shell/core/SwayReload.qml").read_text(encoding="utf-8")
            service = service.replace("Quickshell.execDetached(", "fake.execDetached(")
            (root / "core/SwayReload.qml").write_text(service[:service.rindex("}")] + '''
    function answer() { runner.finished(1, "sway.validate_timeout"); }
    QtObject {
        id: fake
        function execDetached(command) { console.log("NOTIFY " + command.join("|")); }
    }
}
''')
            (root / "ProbeHost.qml").write_text(probe_host(), encoding="utf-8")
            # The real panel reads its settings from the helper next to the shell.
            (root.parent / "bin").mkdir()
            helper = root.parent / "bin/swayshellctl"
            helper.write_text('#!/bin/sh\nprintf \'{"modules": []}\\n\'\n', encoding="utf-8")
            helper.chmod(0o700)

        output = self.run_qml('''
import QtQuick
import Quickshell
import qs.core
ShellRoot {
    QtObject { id: appearance; property bool running: false }
    ProbeHost { id: host; services: ({appearance}) }
    Timer {
        interval: 100; running: true
        onTriggered: {
            Theme.themeName = "crystalshell"; // the panel leaves with an animation
            // A file URL, as the manifest gives the shell: only then are SwayPage and the other siblings found.
            host.toggle({id: "settings", settings: {}, panel: "file://" + FIXTURE + "/modules/settings/Panel.qml"},
                        Quickshell.screens[0], 100, 30, "top");
            host.panelItem.page = "sway";
            shown.start();
        }
    }
    Timer {
        id: shown; interval: 300
        onTriggered: {
            console.log("OPEN " + SwayReload.viewers);
            SwayReload.answer();
            console.log("ANSWERED");
            host.close();
            console.log("LEAVING " + (host.closing && host.panelItem !== null) + " " + SwayReload.viewers);
            SwayReload.answer();
            gone.start();
        }
    }
    Timer {
        id: gone; interval: 600
        onTriggered: { console.log("GONE " + (host.panelItem === null) + " " + SwayReload.viewers); Qt.quit(); }
    }
}
''', prepare)
        self.assertIn("OPEN 1", output)
        self.assertIn("ANSWERED", output)
        self.assertIn("LEAVING true 0", output)
        self.assertIn("GONE true 0", output)
        self.assertEqual(output.count("NOTIFY "), 1, output)
        self.assertGreater(output.index("NOTIFY "), output.index("LEAVING"))

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_sysfs_fixtures_and_unavailable(self):
        fixture = json.loads((ROOT / "tests/fixtures/hardware.json").read_text())

        def prepare(root):
            for name, fields in (("BAT0", fixture["battery"]), ("BATbad", fixture["battery"]),
                                 ("AC", fixture["battery"]), ("intel_backlight", fixture["backlight"])):
                path = root / "devices" / name
                path.mkdir(parents=True)
                (root / name).symlink_to(path, target_is_directory=True)
                for field, value in fields.items():
                    (path / field).write_text(value)
            (root / "empty").mkdir()
            # A battery that is there but whose level cannot be read.
            (root / "broken/BAT0").mkdir(parents=True)
            (root / "broken/BAT0/type").write_text("Battery\n")
            (root / "broken/BAT0/present").write_text("1\n")

        output = self.run_qml('''
import QtQuick
import Quickshell
import Quickshell.Io
import qs.core
ShellRoot {
    property int baseline: 0
    property int updates: 0
    SysfsService { id: battery; settings: ({interval: 1}); directory: FIXTURE; onEntriesChanged: updates++ }
    Timer { interval: 600; running: true; onTriggered: baseline = updates }
    SysfsService { id: brightness; batteryMode: false; settings: ({interval: 1}); directory: FIXTURE }
    SysfsService { id: absent; settings: ({}); directory: FIXTURE + "/absent" }
    SysfsService { id: empty; settings: ({}); directory: FIXTURE + "/empty" }
    SysfsService { id: broken; settings: ({}); directory: FIXTURE + "/broken" }
    property var unread: null
    Component.onCompleted: unread = [battery.known, absent.known, empty.known]
    FileView { id: writer; path: FIXTURE + "/BAT0/capacity"; printErrors: false }
    Timer {
        interval: 1600; running: true
        onTriggered: {
            console.log("FIRST " + JSON.stringify({battery: battery.entries, brightness: brightness.entries, absent: absent.available}));
            console.log("STABLE " + (baseline === updates));
            console.log("KNOWN " + JSON.stringify({unread: unread, read: [battery.known, absent.known, empty.known],
                empty: empty.available}));
            console.log("UNREADABLE " + JSON.stringify({known: broken.known, available: broken.available,
                unreadable: [broken.unreadable, battery.unreadable, absent.unreadable, empty.unreadable]}));
            writer.setText("malformed");
            finish.start();
        }
    }
    Timer {
        id: finish; interval: 1500
        onTriggered: { console.log("INVALID " + battery.available + " " + battery.unreadable); Qt.quit(); }
    }
}
''', prepare)
        payload = next(line.split("FIRST ", 1)[1] for line in output.splitlines() if "FIRST " in line)
        data = json.loads(payload)
        self.assertEqual(len(data["battery"]), 1)
        self.assertEqual(data["battery"][0]["percent"], 64)
        self.assertEqual(data["brightness"], [{"name": "intel_backlight", "percent": 50}])
        self.assertFalse(data["absent"])
        # A battery that stops being readable is still there.
        self.assertIn("INVALID false true", output)
        self.assertIn("STABLE true", output)
        # Not read yet is told apart from no battery: an empty or missing directory ends up known.
        known = json.loads(next(line.split("KNOWN ", 1)[1] for line in output.splitlines() if "KNOWN " in line))
        self.assertEqual(known, {"unread": [False] * 3, "read": [True] * 3, "empty": False})
        # A battery that cannot be read is not the same as no battery.
        broken = json.loads(next(line.split("UNREADABLE ", 1)[1] for line in output.splitlines()
                                 if "UNREADABLE " in line))
        self.assertEqual(broken, {"known": True, "available": False, "unreadable": [True, False, False, False]})

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_brightness_write_error_is_visible(self):
        def prepare(root):
            mock = root / "mock"
            mock.mkdir()
            for name in ("SysfsService.qml", "HardwareModel.js"):
                (mock / name).symlink_to(ROOT / "shell/core" / name)
            (mock / "LocalRunner.qml").write_text('''import QtQuick
Item {
    required property string executable
    property bool exists: true
    readonly property bool missing: false
    signal finished(int code, string data)
    function check() {}
    function run(args) { console.log("ARGS " + args.join(" ")); finished(1, ""); return true; }
}
''')
            (root / "intel_backlight").mkdir()
            (root / "intel_backlight/brightness").write_text("50")
            (root / "intel_backlight/max_brightness").write_text("100")
        output = self.run_qml('''
import QtQuick
import Quickshell
import "mock" as Mock
ShellRoot {
    Mock.SysfsService { id: brightness; batteryMode: false; settings: ({}); directory: FIXTURE }
    Timer {
        interval: 300; running: true
        onTriggered: {
            brightness.adjust(-1);
            console.log("WRITE_ERROR " + (brightness.message !== "" && brightness.writeRetry === 60000));
            brightness.adjust(-1);
            console.log("RETRY_MESSAGE " + (brightness.message !== ""));
            brightness.endWriteWait();
            brightness.change(72);
            Qt.quit();
        }
    }
}
''', prepare)
        self.assertIn("WRITE_ERROR true", output)
        self.assertIn("RETRY_MESSAGE true", output)
        self.assertEqual(output.count("ARGS "), 2)
        self.assertIn("ARGS --device intel_backlight --min-value=1 set 5%-", output)
        self.assertIn("ARGS --device intel_backlight --min-value=1 set 72%", output)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_brightness_write_without_brightnessctl_says_the_tool_is_missing(self):
        def prepare(root):
            mock = root / "mock"
            mock.mkdir()
            for name in ("SysfsService.qml", "HardwareModel.js"):
                (mock / name).symlink_to(ROOT / "shell/core" / name)
            # The first run() looks for the tool, finds none and ends with finished(-1), as LocalRunner does.
            (mock / "LocalRunner.qml").write_text('''import QtQuick
Item {
    required property string executable
    property bool missing: false
    signal finished(int code, string data)
    function run(args) { console.log("ARGS " + args.join(" ")); missing = true; finished(-1, ""); return true; }
}
''')
            (root / "intel_backlight").mkdir()
            (root / "intel_backlight/brightness").write_text("50")
            (root / "intel_backlight/max_brightness").write_text("100")
        output = self.run_qml('''
import QtQuick
import Quickshell
import "mock" as Mock
ShellRoot {
    Mock.SysfsService { id: brightness; batteryMode: false; settings: ({}); directory: FIXTURE }
    Timer {
        interval: 300; running: true
        onTriggered: {
            brightness.adjust(-1);
            console.log("FIRST " + JSON.stringify([brightness.messageKey, brightness.writeRetry]));
            brightness.adjust(-1);
            console.log("SECOND " + JSON.stringify([brightness.messageKey, brightness.writable]));
            Qt.quit();
        }
    }
}
''', prepare)
        first = next(line.split("FIRST ", 1)[1] for line in output.splitlines() if "FIRST " in line)
        self.assertEqual(json.loads(first), ["brightness.missing", 30000])
        second = next(line.split("SECOND ", 1)[1] for line in output.splitlines() if "SECOND " in line)
        self.assertEqual(json.loads(second), ["brightness.missing", False])
        self.assertEqual(output.count("ARGS "), 1)
        for language in ("es", "en"):
            texts = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            self.assertIn("brightnessctl", texts["brightness.missing"], language)
            self.assertNotEqual(texts["brightness.missing"], texts["brightness.permission"], language)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_loose_bluetooth_runs_nothing_until_a_panel_opens(self):
        def prepare(root):
            mock = root / "mock"
            mock.mkdir()
            for name in ("BluetoothService.qml", "HardwareModel.js"):
                (mock / name).symlink_to(ROOT / "shell/core" / name)
            # Counts every look at the tool and every run: the service must ask for none of them by itself.
            (mock / "LocalRunner.qml").write_text('''import QtQuick
Item {
    id: runner
    required property string executable
    property bool checked: false
    property bool exists: false
    readonly property bool missing: checked && !exists
    property bool busy: false
    signal finished(int code, string data)
    function check() { console.log("CHECK " + executable); }
    function run(args) {
        if (busy) return false;
        console.log("RUN " + args.join(" "));
        busy = true;
        reply.start();
        return true;
    }
    Timer {
        id: reply; interval: 20
        onTriggered: {
            runner.checked = true; runner.exists = true; runner.busy = false;
            runner.finished(0, "Controller AA:BB:CC:DD:EE:FF (public)\\n\\tPowered: yes\\n");
        }
    }
}
''')
        output = self.run_qml('''
import QtQuick
import Quickshell
import "mock" as Mock
ShellRoot {
    Mock.BluetoothService { id: bluetooth; settings: ({interval: 5}) }
    Timer {
        interval: 700; running: true
        onTriggered: {
            console.log("IDLE " + JSON.stringify([bluetooth.available, bluetooth.known, bluetooth.powered]));
            // Acting before the first read must not switch anything.
            bluetooth.setPower();
            console.log("PANEL_OPENS");
            bluetooth.watch();
            after.start();
        }
    }
    Timer {
        id: after; interval: 400
        onTriggered: {
            console.log("OPEN " + JSON.stringify([bluetooth.available, bluetooth.known, bluetooth.powered]));
            bluetooth.unwatch();
            Qt.quit();
        }
    }
}
''', prepare)
        before, _, after = output.partition("PANEL_OPENS")
        self.assertNotIn("CHECK ", before)
        self.assertNotIn("RUN ", before)
        self.assertEqual(json.loads(before.split("IDLE ", 1)[1].splitlines()[0]), [True, False, False])
        self.assertEqual(after.count("RUN show"), 1)
        self.assertNotIn("RUN power", after)
        self.assertEqual(json.loads(after.split("OPEN ", 1)[1].splitlines()[0]), [True, True, True])

    def test_loose_bluetooth_is_not_started_by_the_shell_and_panels_ask_for_it(self):
        shell = (ROOT / "shell/shell.qml").read_text(encoding="utf-8")
        loader = re.search(r"id: bluetoothLoader.*?\n    \}", shell, re.DOTALL).group(0)
        self.assertNotIn("watching", loader)
        service = (ROOT / "shell/core/BluetoothService.qml").read_text(encoding="utf-8")
        self.assertRegex(service, r"property bool watching: false")
        self.assertRegex(service, r"readonly property bool available: !runner\.missing && !failed")
        self.assertRegex(
            service,
            r"running: service\.watching \|\| service\.viewers > 0 \|\| \(service\.failed && !runner\.missing\)")
        for panel in ("bluetooth", "quicksettings"):
            source = (ROOT / f"shell/modules/{panel}/Panel.qml").read_text(encoding="utf-8")
            self.assertRegex(source, r"followed\.watch\(\)", panel)
            self.assertRegex(source, r"followed\.unwatch\(\)", panel)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_brightness_icon_slider_and_missing_device(self):
        output = self.run_qml('''
import QtQuick
import QtTest
import Quickshell
import qs.core
import qs.modules.brightness as Brightness

ShellRoot {
    id: root
    readonly property var services: ({brightness: backlight})
    QtObject {
        id: backlight
        property bool available: true
        property bool writable: true
        property bool writing: false
        property bool reject: false
        property int percent: 50
        property int writes: 0
        function change(value) {
            writes++;
            if (reject)
                return false;
            percent = value;
            return true;
        }
    }

    FloatingWindow {
        id: window
        implicitWidth: 400
        implicitHeight: 100
        TestEvent { id: event }
        Brightness.Panel {
            id: panel
            settings: ({})
            screen: null
            services: root.services
        }
        ModuleHost {
            id: host
            y: 60
            height: implicitHeight
            services: root.services
            screen: null
            entry: ({id: "brightness", widget: Qt.resolvedUrl("modules/brightness/Widget.qml"),
                panel: Qt.resolvedUrl("modules/brightness/Panel.qml"), settings: {}})
        }
    }

    Timer {
        interval: 100
        repeat: true
        running: true
        onTriggered: {
            if (!host.contractValid)
                return;
            const widget = host.widget;
            Theme.iconSet = "unicode";
            const icons = [33, 34, 66, 67].map(level => {
                backlight.percent = level;
                return widget.icon;
            });
            console.log("ICONS " + JSON.stringify(icons));
            backlight.percent = 50;
            const title = panel.children[0].children[0];
            const slider = panel.children[0].children[1];
            console.log("PANEL " + JSON.stringify([title.text, slider.from, slider.to, slider.value,
                title.y + title.height <= slider.y && slider.y + slider.height < panel.implicitHeight,
                title.Accessible.role === Accessible.Heading,
                slider.Accessible.name === I18n.t("quicksettings.brightness_accessible")]));
            const y = slider.height / 2;
            event.mousePress(slider, slider.width / 2, y, Qt.LeftButton, 0, 0);
            event.mouseMove(slider, slider.width * 0.8, y, 0, Qt.LeftButton, 0);
            console.log("DRAG " + JSON.stringify([slider.pressed, backlight.writes]));
            event.mouseRelease(slider, slider.width * 0.8, y, Qt.LeftButton, 0, 0);
            console.log("RELEASE " + JSON.stringify([backlight.writes, backlight.percent, slider.value]));
            slider.forceActiveFocus();
            event.keyClick(Qt.Key_Right, 0, 0);
            console.log("KEY " + JSON.stringify([backlight.writes, backlight.percent, slider.value]));
            backlight.reject = true;
            event.keyClick(Qt.Key_Right, 0, 0);
            console.log("REJECT " + JSON.stringify([backlight.writes, backlight.percent, slider.value]));
            backlight.writable = false;
            console.log("READONLY " + JSON.stringify([host.wanted, slider.enabled]));
            backlight.available = false;
            console.log("ABSENT " + JSON.stringify([host.wanted, slider.enabled]));
            stop();
            Qt.quit();
        }
    }
}
''')
        def data(label):
            return json.loads(next(line.split(label + " ", 1)[1] for line in output.splitlines()
                                   if label + " " in line))

        low, middle, middle_again, high = data("ICONS")
        self.assertEqual(middle, middle_again)
        self.assertEqual(len({low, middle, high}), 3)
        self.assertEqual(data("PANEL"), ["Brillo", 1, 100, 50, True, True, True])
        self.assertEqual(data("DRAG"), [True, 0])
        writes, brightness, slider = data("RELEASE")
        self.assertEqual(writes, 1)
        self.assertGreater(brightness, 70)
        self.assertEqual(slider, brightness)
        self.assertEqual(data("KEY"), [2, brightness + 1, brightness + 1])
        self.assertEqual(data("REJECT"), [3, brightness + 1, brightness + 1])
        self.assertEqual(data("READONLY"), [True, False])
        self.assertEqual(data("ABSENT"), [False, False])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_nightlight_slider_changes_service_only_on_release(self):
        def prepare(root):
            mock = root / "mock"
            mock.mkdir()
            tool = root / "test-wlsunset"
            tool.write_text("#!/usr/bin/python3\nimport time\ntime.sleep(30)\n")
            tool.chmod(0o700)
            for name in ("NightlightService.qml", "HardwareModel.js"):
                source = (ROOT / "shell/core" / name).read_text()
                (mock / name).write_text(source.replace('"/usr/bin/wlsunset"', json.dumps(str(tool))))
            (mock / "LocalRunner.qml").symlink_to(ROOT / "shell/core/LocalRunner.qml")

        output = self.run_qml('''
import QtQuick
import Quickshell
import "mock" as Mock
ShellRoot {
    Mock.NightlightService { id: nightlight; settings: ({temperature: 4375}) }
    Loader {
        id: panel
        Component.onCompleted: setSource("modules/nightlight/Panel.qml", {
            settings: {temperature: 4375}, screen: null, services: {nightlight: nightlight}})
    }
    Timer {
        interval: 50; repeat: true; running: true
        property int phase: 0
        function find(item) {
            if (item.objectName === "nightlightTemperature") return item;
            for (const child of item.children) {
                const slider = find(child);
                if (slider) return slider;
            }
            return null;
        }
        onTriggered: {
            if (!nightlight.available || !panel.item) return;
            const slider = find(panel.item);
            if (!slider) { console.log("SLIDER_MISSING"); Qt.quit(); return; }
            if (phase === 0) {
                console.log("PANEL " + JSON.stringify([panel.item.implicitWidth, panel.item.implicitHeight,
                    slider.from, slider.to, slider.value]));
                nightlight.toggle();
            } else if (phase === 1 && nightlight.active) {
                slider.pressed = true;
                slider.value = 5200;
                slider.moved();
                console.log("DRAG " + nightlight.targetTemperature);
                slider.pressed = false;
                console.log("RELEASE " + nightlight.targetTemperature);
            } else if (phase === 2 && nightlight.active && !nightlight.restartPending) {
                console.log("RESTARTED " + nightlight.requested);
                nightlight.moduleEnabled = false;
            } else if (phase === 3 && !nightlight.active) {
                slider.value = 2500;
                slider.moved();
                console.log("INACTIVE " + nightlight.targetTemperature);
                Qt.quit();
            } else return;
            phase++;
        }
    }
}
''', prepare)
        self.assertIn("PANEL ", output)
        payload = next(line.split("PANEL ", 1)[1] for line in output.splitlines() if "PANEL " in line)
        width, height, *slider = json.loads(payload)
        self.assertLess(width, 320, output)
        self.assertLess(height, 140, output)
        self.assertEqual(slider, [2500, 6500, 4375], output)
        self.assertIn("DRAG 4375", output)
        self.assertIn("RELEASE 5200", output)
        self.assertIn("RESTARTED true", output)
        self.assertIn("INACTIVE 2500", output)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_services_ui_and_unload(self):
        output = self.run_qml('''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core
ShellRoot {
    id: root
    property bool enabled: true
    readonly property var services: ({battery: battery.item, brightness: brightness.item,
        bluetooth: bluetooth.item, nightlight: nightlight.item, power: power.item})
    Loader { id: battery; active: root.enabled; sourceComponent: SysfsService { settings: ({}) } }
    Loader { id: brightness; active: root.enabled; sourceComponent: SysfsService { settings: ({}); batteryMode: false } }
    Loader { id: bluetooth; active: root.enabled; sourceComponent: BluetoothService { settings: ({}) } }
    Loader { id: nightlight; active: root.enabled; sourceComponent: NightlightService { settings: ({temperature: 4500}) } }
    Loader { id: power; active: root.enabled; sourceComponent: PowerService {} }
    Repeater {
        model: ["battery", "brightness", "bluetooth", "nightlight", "power"]
        Item {
            required property string modelData
            ModuleHost {
                entry: ({id: parent.modelData, widget: "file://" + FIXTURE + "/modules/" + parent.modelData + "/Widget.qml", settings: {}})
                screen: null; services: root.services
            }
            Loader {
                id: panelLoader
                Component.onCompleted: setSource("modules/" + parent.modelData + "/Panel.qml", {settings: {}, screen: null, services: {}})
            }
            Binding { target: panelLoader.item; property: "services"; value: root.services; when: panelLoader.status === Loader.Ready }
        }
    }
    Timer { interval: 2000; running: true; onTriggered: { root.enabled = false; finish.start(); } }
    Timer {
        id: finish; interval: 100
        onTriggered: {
            console.log("UNLOADED " + [battery, brightness, bluetooth, nightlight, power].every(loader => loader.item === null));
            Qt.quit();
        }
    }
}
''')
        self.assertIn("UNLOADED true", output)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_runner_bounds_timeout_and_one_child(self):
        def prepare(root):
            script = root / "tool"
            script.write_text('''#!/usr/bin/python3
import sys
import time
if sys.argv[1] == "flood":
    sys.stdout.write("X" * 70000)
elif sys.argv[1] == "wait":
    time.sleep(5)
else:
    print("OK")
''')
            script.chmod(0o700)

        output = self.run_qml('''
import QtQuick
import Quickshell
import qs.core
ShellRoot {
    LocalRunner {
        id: runner; executable: FIXTURE + "/tool"; timeoutMs: 200
        property int phase: 0
        Component.onCompleted: check()
        onCheckedChanged: if (checked && exists) {
            runner.run(["ok"]);
            console.log("OVERLAP " + runner.run(["ok"]));
        }
        onFinished: (code, data) => {
            console.log("STEP " + phase + " " + code + " " + data.length);
            phase++;
            if (phase === 1) runner.run(["flood"]);
            else if (phase === 2) runner.run(["wait"]);
            else Qt.quit();
        }
    }
}
''', prepare)
        self.assertIn("OVERLAP false", output)
        self.assertIn("STEP 0 0 3", output)
        self.assertIn("STEP 1 -1 0", output)
        self.assertIn("STEP 2 -1 0", output)

    def power_offered_mock(self, run_body, check_body):
        # PowerService with a scripted LocalRunner: only the bodies of check() and run() change.
        def prepare(root):
            mock = root / "mock"
            mock.mkdir()
            (mock / "HardwareModel.js").symlink_to(ROOT / "shell/core/HardwareModel.js")
            service = (ROOT / "shell/core/PowerService.qml").read_text()
            service = service.replace("import Quickshell.I3\n", "").replace("I3.", "fakeI3.")
            service = service.replace("Core.WallpaperService", "WallpaperService")
            (mock / "PowerService.qml").write_text(service[:service.rindex("}")] + '''
    QtObject { id: fakeI3; readonly property string socketPath: "fake-sway.sock" }
    function release(code, data): void { hibernateProbe.release(code, data); }
}
''')
            (mock / "WallpaperService.qml").write_text('''import QtQuick
QtObject {
    property string lockReason: ""
    property bool probeLock: true
    readonly property bool running: false
    signal finished(string action, string message)
}
''')
            (mock / "LocalRunner.qml").write_text(r'''import QtQuick
Item {
    required property string executable
    property bool exists: false
    property bool checked: false
    readonly property bool missing: checked && !exists
    property bool busy: false
    property int probes: 0
    signal finished(int code, string data)
    function release(code, data) { busy = false; finished(code, data); }
    function check() { CHECK_BODY checked = true; }
    function run(args) {
        if (args[5] !== "CanHibernate") return true;
        const step = probes++;
        RUN_BODY
        return true;
    }
}
'''.replace("CHECK_BODY", check_body).replace("RUN_BODY", run_body))
        return prepare

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_power_menus_hide_hibernate_when_its_check_fails_and_keep_it_while_running(self):
        # La primera consulta sigue en curso (busy): no es un «no», así que se ofrece aunque can() sea false.
        # Una consulta que falla o agota el tiempo (finished(-1, "")) cuenta como no disponible, incluso
        # después de un «yes».
        prepare = self.power_offered_mock(
            'if (step === 0) busy = true; else finished(step === 1 ? -1 : 0, step === 1 ? "" : \'s "yes"\');',
            "exists = true;")
        output = self.run_qml('''
import QtQuick
import Quickshell
import "mock" as Mock
ShellRoot {
    Mock.PowerService { id: power }
    function state(): string {
        return [power.can("suspend"), power.offered("suspend"), power.can("hibernate"), power.offered("hibernate")].join(",");
    }
    Timer {
        interval: 100; running: true
        onTriggered: {
            power.refreshHibernate();
            console.log("RUNNING " + state());  // first check in progress
            power.release(0, 's "yes"');
            console.log("YES " + state());
            power.refreshHibernate();
            console.log("FAILED " + state());   // finished(-1, "") after a yes
            power.refreshHibernate();
            console.log("RECOVERED " + state());
            Qt.quit();
        }
    }
}
''', prepare)
        self.assertIn("RUNNING true,true,false,true", output)
        self.assertIn("YES true,true,true,true", output)
        self.assertIn("FAILED true,true,false,false", output)
        self.assertIn("RECOVERED true,true,true,true", output)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_power_menus_offer_sleep_actions_until_checked_unavailable(self):
        # «Sin comprobar» no es «no disponible»: can() es false sin comprobar, offered() no oculta hasta saberlo.
        prepare = self.power_offered_mock(
            """finished(0, step === 0 ? 's "no"' : 's "yes"');""",
            'exists = executable === "/usr/bin/busctl";')
        output = self.run_qml('''
import QtQuick
import Quickshell
import "mock" as Mock
ShellRoot {
    Mock.PowerService { id: power }
    function state(): string {
        return [power.can("suspend"), power.offered("suspend"), power.can("hibernate"), power.offered("hibernate")].join(",");
    }
    Timer {
        interval: 100; running: true
        onTriggered: {
            console.log("BEFORE " + state());  // created, nothing checked
            power.refreshHibernate();
            console.log("DENIED " + state());  // systemctl missing, hibernate answered "no"
            power.refreshHibernate();
            console.log("ALLOWED " + state()); // hibernate answered "yes"
            Qt.quit();
        }
    }
}
''', prepare)
        self.assertIn("BEFORE false,true,false,true", output)
        self.assertIn("DENIED false,false,false,false", output)
        self.assertIn("ALLOWED false,false,true,true", output)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_power_menus_offer_hibernate_again_while_a_new_check_runs_after_a_no(self):
        # Un «no» anterior no deja Hibernar oculto al volver a consultar: mientras la nueva consulta
        # sigue en curso cuenta como sin comprobar, y solo su respuesta lo decide (sin esto, reaparecería
        # con el menú abierto al llegar un «yes»).
        prepare = self.power_offered_mock(
            """if (step === 1) busy = true; else finished(0, 's "no"');""",
            "exists = true;")
        output = self.run_qml('''
import QtQuick
import Quickshell
import "mock" as Mock
ShellRoot {
    Mock.PowerService { id: power }
    function state(): string {
        return [power.can("hibernate"), power.offered("hibernate")].join(",");
    }
    Timer {
        interval: 100; running: true
        onTriggered: {
            power.refreshHibernate();
            console.log("NO " + state());          // answered "no": hidden
            power.refreshHibernate();
            console.log("RECHECK " + state());     // second query pending: unchecked again
            power.release(0, 's "yes"');
            console.log("YES " + state());
            power.refreshHibernate();
            console.log("NO_AGAIN " + state());
            Qt.quit();
        }
    }
}
''', prepare)
        self.assertIn("NO false,false", output)
        self.assertIn("RECHECK false,true", output)
        self.assertIn("YES true,true", output)
        self.assertIn("NO_AGAIN false,false", output)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_power_menus_hide_hibernate_when_busctl_is_missing_while_the_check_runs(self):
        # Sin /usr/bin/busctl Hibernar se oculta en cuanto se sabe, aunque la consulta de CanHibernate
        # siga en curso (nunca termina aquí); Suspender, con systemctl presente, se sigue ofreciendo.
        prepare = self.power_offered_mock(
            "busy = true;",
            'exists = executable === "/usr/bin/systemctl";')
        output = self.run_qml('''
import QtQuick
import Quickshell
import "mock" as Mock
ShellRoot {
    Mock.PowerService { id: power }
    function state(): string {
        return [power.offered("suspend"), power.offered("hibernate")].join(",");
    }
    Timer {
        interval: 100; running: true
        onTriggered: {
            console.log("BEFORE " + state());   // nothing checked yet
            power.refreshHibernate();
            console.log("MISSING " + state());  // busctl probed absent, CanHibernate still running
            Qt.quit();
        }
    }
}
''', prepare)
        self.assertIn("BEFORE true,true", output)
        self.assertIn("MISSING true,false", output)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_power_confirmation_without_real_commands(self):
        def prepare(root):
            mock = root / "mock"
            mock.mkdir()
            (mock / "HardwareModel.js").symlink_to(ROOT / "shell/core/HardwareModel.js")
            service = (ROOT / "shell/core/PowerService.qml").read_text()
            service = service.replace("import Quickshell.I3\n", "").replace("I3.", "fakeI3.")
            service = service.replace("Core.WallpaperService", "WallpaperService")
            (mock / "PowerService.qml").write_text(service[:service.rindex("}")] + '''
    QtObject {
        id: fakeI3
        readonly property string socketPath: "fake-sway.sock"
        function dispatch(command) { console.log("EXECUTED " + command); }
    }
}
''')
            (mock / "WallpaperService.qml").write_text('''import QtQuick
QtObject {
    property string lockReason: ""
    property bool probeLock: true
    readonly property bool running: false
    signal finished(string action, string message)
    function run(action, args) {
        console.log("EXECUTED " + action);
        finished(action, "");
    }
}
''')
            (mock / "LocalRunner.qml").write_text(r'''import QtQuick
Item {
    required property string executable
    property bool exists: true
    property bool busy: false
    property bool checked: false
    property int probes: 0
    signal finished(int code, string data)
    function check() {}
    Component.onCompleted: checked = true
    function run(args) {
        if (args[5] === "CanHibernate") {
            console.log("CAPABILITY " + executable + " " + args.join(" "));
            const replies = [[0, 's "na"'], [0, 's "no"'], [0, 's "challenge"'],
                [1, 's "yes"'], [0, 's "inhibited"'], [0, 's "yes"\nextra'], [0, 's "yes"\n']];
            const reply = replies[probes++];
            finished(reply[0], reply[1]);
        } else {
            console.log("EXECUTED " + args.join(" "));
            finished(0, "");
        }
        return true;
    }
}
''')
        output = self.run_qml('''
import QtQuick
import Quickshell
import "mock" as Mock
ShellRoot {
    Mock.PowerService { id: power }
    Timer {
        interval: 100; running: true
        onTriggered: {
            power.refreshHibernate();  // the panel opening: nothing is read when the service is created
            for (let probe = 0; probe < 6; probe++) {
                power.arm("hibernate");
                console.log("HIBERNATE_DENIED", !power.can("hibernate") && power.armedAction === "");
                power.execute("hibernate");
                power.refreshHibernate();
            }
            console.log("HIBERNATE_AVAILABLE", power.can("hibernate"));
            for (const action of ["reboot", "logout", "poweroff", "suspend", "hibernate"])
                power.execute(action);
            console.log("UNARMED");
            power.arm("reboot"); power.execute("reboot"); power.execute("reboot");
            console.log("FAST");
            confirm.start();
        }
    }
    Timer {
        id: confirm; interval: 450
        onTriggered: {
            power.execute("reboot"); power.execute("reboot");
            power.arm("logout"); power.execute("logout");
            console.log("LOGOUT_STILL_ARMED", power.armedAction === "logout");
            power.cancel(); power.execute("logout");
            power.arm("poweroff"); power.execute("poweroff");
            console.log("POWEROFF_STILL_ARMED", power.armedAction === "poweroff");
            power.cancel();
            power.arm("suspend"); power.execute("suspend");
            console.log("SUSPEND_STILL_ARMED", power.armedAction === "suspend");
            sleepConfirm.start();
        }
    }
    Timer {
        id: sleepConfirm; interval: 450
        onTriggered: {
            power.execute("suspend");
            power.arm("hibernate"); power.execute("hibernate");
            console.log("HIBERNATE_STILL_ARMED", power.armedAction === "hibernate");
            hibernateConfirm.start();
        }
    }
    Timer {
        id: hibernateConfirm; interval: 450
        onTriggered: {
            power.execute("hibernate");
            power.arm("logout");
            logoutConfirm.start();
        }
    }
    Timer {
        id: logoutConfirm; interval: 450
        onTriggered: {
            power.execute("logout"); power.execute("logout");
            power.arm("poweroff");
            expiry.start();
        }
    }
    Timer {
        id: expiry; interval: 5100
        onTriggered: {
            console.log("POWEROFF_EXPIRED", power.armedAction === "");
            power.execute("poweroff");
            power.execute("suspend"); power.execute("lock");
            Qt.quit();
        }
    }
}
''', prepare)
        commands = [line.split("EXECUTED ", 1)[1] for line in output.splitlines() if "EXECUTED " in line]
        manager = "--system call org.freedesktop.login1 /org/freedesktop/login1 org.freedesktop.login1.Manager"
        self.assertEqual(output.count("CAPABILITY /usr/bin/busctl " + manager + " CanHibernate"), 7)
        self.assertEqual(output.count("HIBERNATE_DENIED true"), 6)
        self.assertIn("HIBERNATE_AVAILABLE true", output)
        # Suspending and hibernating lock the session first (#406): the lock comes before each sleep.
        self.assertEqual(commands, ["reboot", "lock", "suspend", "lock", manager + " Hibernate b false", "exit", "lock"])
        self.assertLess(output.index("FAST"), output.index("EXECUTED"))
        self.assertIn("LOGOUT_STILL_ARMED true", output)
        self.assertIn("POWEROFF_STILL_ARMED true", output)
        self.assertIn("SUSPEND_STILL_ARMED true", output)
        self.assertIn("HIBERNATE_STILL_ARMED true", output)
        self.assertIn("POWEROFF_EXPIRED true", output)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_suspend_and_hibernate_only_run_once_the_lock_is_confirmed(self):
        # #406: the menu must not rely on a swayidle `before-sleep` listener (optional, maybe the
        # user's own). It locks first and sleeps only when the lock is confirmed.
        def prepare(root):
            mock = root / "mock"
            mock.mkdir()
            (mock / "HardwareModel.js").symlink_to(ROOT / "shell/core/HardwareModel.js")
            service = (ROOT / "shell/core/PowerService.qml").read_text()
            service = service.replace("import Quickshell.I3\n", "").replace("I3.", "fakeI3.")
            service = service.replace("Core.WallpaperService", "WallpaperService")
            self.assertIn("interval: 15000", service)
            service = service.replace("interval: 15000", "interval: 300")  # the lock timeout, shortened
            (mock / "PowerService.qml").write_text(service[:service.rindex("}")] + '''
    QtObject { id: fakeI3; readonly property string socketPath: "fake-sway.sock"; function dispatch(command) {} }
}
''')
            (mock / "WallpaperService.qml").write_text('''import QtQuick
QtObject {
    property string lockReason: ""
    property bool probeLock: true
    property string reply: ""
    property bool silent: false
    readonly property bool running: false
    signal finished(string action, string message)
    function run(action, args) {
        console.log("BACKGROUND_LOCK");
        if (!silent) finished(action, reply);
    }
}
''')
            (mock / "LocalRunner.qml").write_text(r'''import QtQuick
Item {
    required property string executable
    property bool exists: true
    property bool busy: false
    property bool checked: false
    signal finished(int code, string data)
    function check() {}
    Component.onCompleted: checked = true
    function run(args) {
        if (args[5] === "CanHibernate") {
            finished(0, 's "yes"\n');
        } else {
            console.log("EXECUTED " + args.join(" "));
            finished(0, "");
        }
        return true;
    }
}
''')
        output = self.run_qml('''
import QtQuick
import Quickshell
import "mock" as Mock
ShellRoot {
    Mock.PowerService { id: power }
    QtObject {
        id: fake
        property bool secure: false
        signal fallbackLocked()
        signal fallbackFailed(string message)
        function lock() { console.log("LOCK_CALLED"); }
    }
    property int step: 0
    readonly property var steps: [
        () => { power.lockScreen = fake; power.refreshHibernate(); power.arm("suspend"); },
        // the lock is confirmed by the compositor: it suspends
        () => { power.execute("suspend"); console.log("WAITING", power.busy); fake.secure = true;
                console.log("SECURE_DONE", !power.busy && power.messageKey === ""); },
        () => { fake.secure = false; power.arm("hibernate"); },
        // the swaylock fallback finished: it hibernates
        () => { power.execute("hibernate"); fake.fallbackLocked(); },
        () => { power.arm("suspend"); },
        // the fallback failed: it does not suspend and says why
        () => { power.execute("suspend"); fake.fallbackFailed("common.operation_failed");
                console.log("FAILED", !power.busy, power.messageKey); },
        () => { power.arm("suspend"); },
        // nobody confirms: while it waits nothing else runs, then the timeout warns and releases
        () => { power.execute("suspend"); console.log("PENDING", power.busy);
                power.arm("hibernate"); power.execute("hibernate"); power.execute("suspend"); },
        () => { console.log("TIMEOUT", !power.busy, power.messageKey); power.arm("suspend"); },
        // already locked: it sleeps without asking for another lock
        () => { fake.secure = true; power.execute("suspend"); },
        () => { fake.secure = false; power.lockScreen = null; power.wallpapers.reply = "common.operation_failed";
                power.arm("suspend"); },
        // without a native lock screen: the helper that locks must report success first
        () => { power.execute("suspend"); console.log("HELPER_FAILED", !power.busy, power.messageKey);
                power.wallpapers.reply = ""; power.arm("suspend"); },
        () => { power.execute("suspend"); console.log("HELPER_OK", !power.busy);
                power.wallpapers.silent = true; power.arm("suspend"); },
        // without a native lock screen and a helper that never reports: the timeout also applies
        () => { power.execute("suspend"); console.log("HELPER_HANGS", power.busy); },
        () => { console.log("HELPER_TIMEOUT", !power.busy, power.messageKey); Qt.quit(); }
    ]
    Timer {
        interval: 450; running: true; repeat: true
        onTriggered: steps[step++]()
    }
}
''', prepare)
        commands = [line.split("EXECUTED ", 1)[1] for line in output.splitlines() if "EXECUTED " in line]
        manager = "--system call org.freedesktop.login1 /org/freedesktop/login1 org.freedesktop.login1.Manager"
        self.assertEqual(commands, ["suspend", manager + " Hibernate b false", "suspend", "suspend"])
        self.assertIn("WAITING true", output)
        self.assertIn("SECURE_DONE true", output)
        self.assertIn("FAILED true common.operation_failed", output)
        self.assertIn("PENDING true", output)
        self.assertIn("TIMEOUT true power.lock_before_sleep_failed", output)
        self.assertIn("HELPER_FAILED true common.operation_failed", output)
        self.assertIn("HELPER_OK true", output)
        self.assertIn("HELPER_HANGS true", output)
        self.assertIn("HELPER_TIMEOUT true power.lock_before_sleep_failed", output)
        self.assertEqual(output.count("LOCK_CALLED"), 4)
        self.assertEqual(output.count("BACKGROUND_LOCK"), 3)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_bluetooth_queries_and_allowlisted_actions(self):
        def prepare(root):
            mock = root / "mock"
            mock.mkdir()
            for name in ("LocalRunner.qml", "HardwareModel.js"):
                (mock / name).symlink_to(ROOT / "shell/core" / name)
            service = (ROOT / "shell/core/BluetoothService.qml").read_text()
            (mock / "BluetoothService.qml").write_text(service.replace("/usr/bin/bluetoothctl", str(root / "tool")))
            fixture = json.loads((ROOT / "tests/fixtures/hardware.json").read_text())
            (root / "fixture.json").write_text(json.dumps(fixture))
            script = root / "tool"
            script.write_text('''#!/usr/bin/python3
import json
from pathlib import Path
import sys
root = Path(__file__).parent
fixture = json.loads((root / "fixture.json").read_text())
args = sys.argv[1:]
with (root / "calls").open("a") as log:
    log.write(json.dumps(args) + "\\n")
key = {"show": "show", "devices": "devices", "devices Paired": "paired",
       "devices Connected": "connected"}.get(" ".join(args))
if key:
    print(fixture[key])
elif args not in (["connect", "AA:BB:CC:11:22:33"], ["disconnect", "11:22:33:44:55:66"], ["power", "off"]):
    sys.exit(1)
''')
            script.chmod(0o700)

        output = self.run_qml('''
import QtQuick
import Quickshell
import Quickshell.Io
import "mock" as Mock
ShellRoot {
    Mock.BluetoothService { id: bluetooth; settings: ({interval: 300}) }
    FileView { id: log; path: FIXTURE + "/calls"; printErrors: false }
    Timer {
        interval: 50; running: true; repeat: true
        property int phase: 0
        onTriggered: {
            if (bluetooth.busy || !bluetooth.available) return;
            if (phase === 0) {
                bluetooth.refreshDevices();
            } else if (phase === 1) {
                console.log("DEVICES " + bluetooth.devices.length);
                bluetooth.toggleDevice("AA:BB:CC:11:22:33;reboot");
                bluetooth.toggleDevice("FF:FF:FF:FF:FF:FF");
                bluetooth.toggleDevice("AA:BB:CC:11:22:33");
            } else if (phase === 2) bluetooth.toggleDevice("11:22:33:44:55:66");
            else if (phase === 3) bluetooth.setPower();
            else { log.reload(); finish.start(); stop(); }
            phase++;
        }
    }
    Timer { id: finish; interval: 100; onTriggered: { console.log("CALLS " + JSON.stringify(log.text())); Qt.quit(); } }
}
''', prepare)
        self.assertIn("DEVICES 2", output)
        payload = next(line.split("CALLS ", 1)[1] for line in output.splitlines() if "CALLS " in line)
        calls = [json.loads(line) for line in json.loads(payload).splitlines()]
        self.assertEqual([call for call in calls if call[0] in ("connect", "disconnect", "power")], [
            ["connect", "AA:BB:CC:11:22:33"], ["disconnect", "11:22:33:44:55:66"], ["power", "off"],
        ])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_bluetooth_search_pair_and_forget_with_the_keyboard(self):
        def prepare(root):
            mock = root / "mock"
            mock.mkdir()
            for name in ("LocalRunner.qml", "HardwareModel.js"):
                (mock / name).symlink_to(ROOT / "shell/core" / name)
            service = (ROOT / "shell/core/BluetoothService.qml").read_text()
            (mock / "BluetoothService.qml").write_text(service.replace("/usr/bin/bluetoothctl", str(root / "tool")))
            (root / "fixture.json").write_text((ROOT / "tests/fixtures/hardware.json").read_text())
            tool = root / "tool"
            tool.write_text('''#!/usr/bin/python3
import json
from pathlib import Path
import sys
root = Path(__file__).parent
fixture = json.loads((root / "fixture.json").read_text())
args = sys.argv[1:]
with (root / "calls").open("a") as log:
    log.write(json.dumps(args) + "\\n")
key = {"show": "show", "devices": "devices", "devices Paired": "paired",
       "devices Connected": "connected"}.get(" ".join(args))
if key:
    print(fixture[key])
''')
            tool.chmod(0o700)
            (root / "helper.py").write_text('''import json
from pathlib import Path
import sys
def record(value):
    with (Path(__file__).parent / "helper_calls").open("a") as log:
        log.write(json.dumps(value) + "\\n")
def say(**event):
    print(json.dumps(event), flush=True)
record(sys.argv[1:])
if sys.argv[1] == "scan":
    say(event="searching")
    say(event="devices", devices=[{"address": "22:33:44:55:66:77", "name": "<img src=x>Pad"}])
    sys.stdin.read()
else:
    say(event="prompt", kind="confirm", id=1, code="123456")
    answer = sys.stdin.readline()
    record(answer)
    say(event="paired") if answer == "yes 1\\n" else say(event="error", code="rejected")
''')

        output = self.run_qml('''
import QtQuick
import QtTest
import Quickshell
import Quickshell.Io
import qs.core
import "mock" as Mock
ShellRoot {
    id: root
    FileView { id: toolLog; path: FIXTURE + "/calls"; printErrors: false }
    FileView { id: helperLog; path: FIXTURE + "/helper_calls"; printErrors: false }
    Timer {
        id: finish
        interval: 200
        onTriggered: {
            console.log("CALLS " + JSON.stringify(toolLog.text()));
            console.log("HELPER " + JSON.stringify(helperLog.text()));
            Qt.quit();
        }
    }
    property int phase: 0
    property int attempts: 0
    Mock.BluetoothService { id: bluetooth; settings: ({interval: 300}); helper: FIXTURE + "/helper.py" }
    FloatingWindow {
        implicitWidth: 400
        implicitHeight: 700
        TestEvent { id: event }
        BluetoothView { id: view; width: 360; monitor: bluetooth }
    }
    function find(item, name) {
        if (item.objectName === name && item.visible) return item;
        for (const child of item.children) {
            const found = find(child, name);
            if (found) return found;
        }
        return null;
    }
    function press(key) { event.keyClick(key, 0, 0); }
    function activate(name) { find(view, name).forceActiveFocus(); press(Qt.Key_Return); }
    function focused() {
        const item = view.Window.activeFocusItem;
        return item ? item.objectName || item.label || "" : "";
    }
    function note(label, value) { console.log(label + " " + JSON.stringify(value)); }
    Timer {
        interval: 100; running: true; repeat: true
        onTriggered: {
            if (++root.attempts > 90) { root.note("STUCK", root.phase); Qt.quit(); return; }
            const cancel = I18n.t("common.cancel");
            if (root.phase === 0) {
                bluetooth.watch();
                bluetooth.refreshDevices();
            } else if (root.phase === 1) {
                if (bluetooth.devices.length !== 2 || bluetooth.busy) return;
                root.note("OPENED", [bluetooth.searching, bluetooth.pairing]);
                root.activate("bluetoothSearch");
            } else if (root.phase === 2) {
                if (bluetooth.found.length !== 1) return;
                root.activate("bluetoothPair");
            } else if (root.phase === 3) {
                if (!bluetooth.prompt) return;
                const buttons = root.find(view, "bluetoothAnswer");
                root.note("PROMPT", [root.focused() === cancel, buttons.focusedButton.activeFocus,
                    root.find(view, "bluetoothPrompt").textFormat === Text.PlainText,
                    root.find(view, "bluetoothPrompt").text]);
                root.press(Qt.Key_Tab);
                root.press(Qt.Key_Return);
            } else if (root.phase === 4) {
                if (bluetooth.pairing || bluetooth.busy) return;
                root.note("PAIRED", [bluetooth.message === I18n.t("bluetooth.paired_ok"), root.focused()]);
                root.activate("bluetoothForget");
                root.note("ASKED", root.focused() === cancel);
                root.press(Qt.Key_Return);
                root.note("KEPT", root.focused());
                root.press(Qt.Key_Return);
                root.press(Qt.Key_Tab);
                root.press(Qt.Key_Return);
            } else if (root.phase === 5) {
                if (bluetooth.busy || view.settling) return;
                root.activate("bluetoothSearch");
            } else if (root.phase === 6) {
                if (bluetooth.found.length !== 1) return;
                bluetooth.unwatch();
            } else {
                if (bluetooth.searching) return;
                root.note("CLOSED", [bluetooth.found.length, bluetooth.message]);
                stop();
                toolLog.reload();
                helperLog.reload();
                finish.start();
            }
            root.phase++;
        }
    }
}
''', prepare)

        def data(label):
            return json.loads(next(line.split(label + " ", 1)[1] for line in output.splitlines()
                                   if label + " " in line))

        self.assertNotIn("STUCK", output)
        self.assertEqual(data("OPENED"), [False, False])
        cancel_focused, button_focused, plain, text = data("PROMPT")
        self.assertEqual([cancel_focused, button_focused, plain], [True, True, True])
        self.assertIn("123456", text)
        self.assertIn("<img src=x>Pad", text)
        self.assertEqual(data("PAIRED"), [True, "bluetoothSearch"])
        self.assertTrue(data("ASKED"))
        self.assertEqual(data("KEPT"), "bluetoothForget")
        self.assertEqual(data("CLOSED"), [0, ""])
        # Nothing ran that the keyboard did not ask for, and forgetting waited for its confirmation.
        helper = [json.loads(line) for line in data("HELPER").splitlines()]
        controller = "AA:BB:CC:DD:EE:FF"
        self.assertEqual(helper, [["scan", controller], ["pair", "22:33:44:55:66:77", controller], "yes 1\n",
                                  ["scan", controller]])
        removed = [call for call in map(json.loads, data("CALLS").splitlines()) if call[0] == "remove"]
        self.assertEqual(len(removed), 1)
        self.assertRegex(removed[0][1], r"^(?:[0-9A-F]{2}:){5}[0-9A-F]{2}$")

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_bluetooth_view_keeps_the_keyboard_and_names_what_it_acts_on(self):
        # The monitor answers only when the test says so, as the real helper process does.
        output = self.run_qml('''
import QtQuick
import QtTest
import Quickshell
import qs.core
ShellRoot {
    id: root
    QtObject {
        id: fake
        property var devices: [{address: "11:22:33:44:55:66", name: "Speaker", connected: false}]
        property var found: [{address: "22:33:44:55:66:77", name: "Pad"}]
        property var prompt: null
        property string targetName: "Pad"
        property string message: ""
        property bool powered: true
        property bool busy: false
        property bool searching: false
        property bool pairing: false
        property bool canPair: true
        property var log: []
        function pair(address) { log.push("pair"); }
        function answer(id, accept) { log.push("answer " + accept); prompt = null; }
        function cancelPairing() { log.push("cancel"); }
        function search() { log.push("search"); }
        function forget(address) { log.push("forget"); }
        function release() {}
    }
    FloatingWindow {
        implicitWidth: 400
        implicitHeight: 700
        TestEvent { id: event }
        BluetoothView { id: view; width: 360; monitor: fake }
    }
    property int phase: 0
    property int attempts: 0
    function find(item, name) {
        if (item.objectName === name && item.visible) return item;
        for (const child of item.children) {
            const found = find(child, name);
            if (found) return found;
        }
        return null;
    }
    function press(key) { event.keyClick(key, 0, 0); }
    function activate(name) { find(view, name).forceActiveFocus(); press(Qt.Key_Return); }
    function focused() {
        const item = view.Window.activeFocusItem;
        return item ? item.objectName || item.label || "" : "";
    }
    function named(name) { return find(view, name).Accessible.name; }
    function note(label, value) { console.log(label + " " + JSON.stringify(value)); }
    Timer {
        interval: 100; running: true; repeat: true
        onTriggered: {
            if (++root.attempts > 60) { root.note("STUCK", root.phase); Qt.quit(); return; }
            const cancel = I18n.t("common.cancel");
            if (root.phase === 0) {
                root.note("NAMES", [root.named("bluetoothToggle"), root.named("bluetoothForget"),
                    root.named("bluetoothPair")]);
                root.activate("bluetoothPair");
                root.note("ASKED_TO_PAIR", root.focused());
            } else if (root.phase === 1) {
                fake.pairing = true;
                root.note("STARTED", root.focused());
            } else if (root.phase === 2) {
                fake.prompt = {kind: "confirm", id: 1, code: "123456"};
            } else if (root.phase === 3) {
                const buttons = root.find(view, "bluetoothAnswer");
                root.note("QUESTION", [root.focused() === cancel, buttons.focusedButton.Accessible.name,
                    root.named("bluetoothPrompt")]);
                root.press(Qt.Key_Tab);
                root.press(Qt.Key_Return);
                root.press(Qt.Key_Return);
                root.note("ANSWERED", [root.focused(), fake.log.slice()]);
            } else if (root.phase === 4) {
                if (view.settling) return;
                root.find(view, "bluetoothCancelPairing").pressKey({isAutoRepeat: true});
                fake.prompt = {kind: "display", id: 2, code: "654321"};
            } else if (root.phase === 5) {
                root.note("SHOWN_PASSKEY", [root.focused(), root.named("bluetoothCancelPairing")]);
                root.find(view, "bluetoothForget").forceActiveFocus();
                fake.pairing = false;
                root.note("ELSEWHERE", root.focused());
            } else if (root.phase === 6) {
                fake.prompt = null;
                fake.pairing = true;
                root.find(view, "bluetoothCancelPairing").forceActiveFocus();
                fake.pairing = false;
                root.note("RETURNED", root.focused());
            } else if (root.phase === 7) {
                root.activate("bluetoothForget");
                const buttons = root.find(view, "bluetoothForgetConfirmation");
                root.note("FORGET", buttons.focusedButton.Accessible.name);
                root.press(Qt.Key_Tab);
                root.press(Qt.Key_Return);
                root.press(Qt.Key_Return);
            } else {
                if (view.settling) return;
                root.press(Qt.Key_Return);
                root.note("LOG", fake.log);
                Qt.quit();
            }
            root.phase++;
        }
    }
}
''')

        def data(label):
            line = next((line for line in output.splitlines() if label + " " in line), None)
            self.assertIsNotNone(line, f"{label} missing from the probe output:\n{output}")
            try:
                return json.loads(line.split(label + " ", 1)[1])
            except json.JSONDecodeError:
                self.fail(f"{label} is not JSON: {line!r}\nprobe output:\n{output}")

        self.assertNotIn("STUCK", output)
        toggle, forget, pair = data("NAMES")
        for name, device in ((toggle, "Speaker"), (forget, "Speaker"), (pair, "Pad")):
            self.assertIn(device, name)
        self.assertEqual(data("ASKED_TO_PAIR"), "bluetoothPair")
        self.assertEqual(data("STARTED"), "bluetoothCancelPairing")
        cancel_focused, answer_name, prompt_name = data("QUESTION")
        self.assertTrue(cancel_focused)
        self.assertIn("123456", answer_name)
        self.assertIn("123456", prompt_name)
        self.assertEqual(data("ANSWERED"), ["bluetoothCancelPairing", ["pair", "answer true"]])
        shown_focus, shown_name = data("SHOWN_PASSKEY")
        self.assertEqual(shown_focus, "bluetoothCancelPairing")
        self.assertIn("654321", shown_name)
        self.assertEqual(data("ELSEWHERE"), "bluetoothForget")
        self.assertEqual(data("RETURNED"), "bluetoothSearch")
        self.assertIn("Speaker", data("FORGET"))
        self.assertEqual(data("LOG"), ["pair", "answer true", "forget", "search"])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_bluetooth_view_says_a_code_is_not_valid_and_that_it_is_connecting(self):
        output = self.run_qml('''
import QtQuick
import QtTest
import Quickshell
import qs.core
ShellRoot {
    id: root
    QtObject {
        id: fake
        property var devices: [{address: "11:22:33:44:55:66", name: "Speaker", connected: false},
            {address: "AA:BB:CC:11:22:33", name: "Mouse", connected: false}]
        property var found: [{address: "22:33:44:55:66:77", name: "Pad"}]
        property var prompt: null
        property string target: "11:22:33:44:55:66"
        property string targetName: "Pad"
        property string message: ""
        property string status: ""
        property bool powered: true
        property bool busy: false
        property bool searching: false
        property bool pairing: true
        property bool connecting: false
        property bool canPair: true
        property var log: []
        function submitCode(id, value) { log.push(value); return false; }
        function cancelPairing() {}
        function release() {}
    }
    FloatingWindow {
        implicitWidth: 400
        implicitHeight: 700
        TestEvent { id: event }
        BluetoothView { id: view; width: 360; monitor: fake }
    }
    property int phase: 0
    property int attempts: 0
    function find(item, name) {
        if (item.objectName === name && item.visible) return item;
        for (const child of item.children) {
            const found = find(child, name);
            if (found) return found;
        }
        return null;
    }
    function press(key) { event.keyClick(key, 0, 0); }
    function toggles(item, found) {
        if (item.objectName === "bluetoothToggle") found.push(item.interactive);
        for (const child of item.children) toggles(child, found);
        return found;
    }
    function error() { const item = find(view, "bluetoothCodeError"); return item ? item.Accessible.name : ""; }
    function note(label, value) { console.log(label + " " + JSON.stringify(value)); }
    Timer {
        interval: 100; running: true; repeat: true
        onTriggered: {
            if (++root.attempts > 40) { root.note("STUCK", root.phase); Qt.quit(); return; }
            if (root.phase === 0) {
                fake.prompt = {kind: "passkey", id: 1, code: ""};
            } else if (root.phase === 1) {
                const field = root.find(view, "bluetoothCode");
                field.textInput.forceActiveFocus();
                root.note("UNTOUCHED", root.error());
                root.press(Qt.Key_Return);
                root.note("EMPTY", [root.error() === I18n.t("bluetooth.code_invalid_passkey"), field.invalid,
                    field.textInput.activeFocus]);
                root.press(Qt.Key_1);
                root.note("EDITED", [root.error(), field.invalid]);
                root.press(Qt.Key_Return);
                root.note("AGAIN", root.error() !== "");
                fake.prompt = {kind: "pin", id: 2, code: ""};
                root.note("NEW_QUESTION", root.error());
            } else if (root.phase === 2) {
                root.press(Qt.Key_Return);
                root.note("PIN", root.error() === I18n.t("bluetooth.code_invalid_pin"));
                fake.prompt = null;
                fake.status = "Pad…";
                root.note("BEFORE", root.toggles(view, []));
                fake.connecting = true;
                fake.pairing = false;
            } else {
                const row = root.find(view, "bluetoothStatus");
                root.note("CONNECTING", [row ? row.label : "", root.find(view, "bluetoothPair").interactive]);
                root.note("TOGGLES", root.toggles(view, []));
                root.note("LOG", fake.log);
                Qt.quit();
            }
            root.phase++;
        }
    }
}
''')

        def data(label):
            line = next((line for line in output.splitlines() if label + " " in line), None)
            self.assertIsNotNone(line, f"{label} missing from the probe output:\n{output}")
            return json.loads(line.split(label + " ", 1)[1])

        self.assertNotIn("STUCK", output)
        self.assertEqual(data("UNTOUCHED"), "")
        self.assertEqual(data("EMPTY"), [True, True, True])
        self.assertEqual(data("EDITED"), ["", False])
        self.assertTrue(data("AGAIN"))
        self.assertEqual(data("NEW_QUESTION"), "")
        self.assertTrue(data("PIN"))
        self.assertEqual(data("CONNECTING"), ["Pad…", False])
        # Only the device being connected loses its «Connect» button.
        self.assertEqual(data("BEFORE"), [True, True])
        self.assertEqual(data("TOGGLES"), [False, True])
        self.assertEqual(data("LOG"), ["", "1", ""])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_bluetooth_panel_keeps_the_focused_device_in_view(self):
        output = self.run_qml('''
import QtQuick
import Quickshell
import "modules/bluetooth" as Module
ShellRoot {
    id: root
    QtObject {
        id: fake
        property var devices: []
        property var found: Array.from({length: 20}, (_, i) =>
            ({address: "22:33:44:55:66:" + (10 + i), name: "Device " + i}))
        property var prompt: null
        property string message: ""
        property bool powered: true
        property bool available: true
        property bool busy: false
        property bool searching: false
        property bool pairing: false
        property bool canPair: true
        function watch() {}
        function unwatch() {}
        function refreshDevices() {}
        function release() {}
    }
    FloatingWindow {
        implicitWidth: 400
        implicitHeight: 600
        Module.Panel { id: panel; width: 360; height: 300; settings: ({}); screen: null; services: ({bluetooth: fake}) }
    }
    function pairButtons(item, found) {
        if (item.objectName === "bluetoothPair") found.push(item);
        for (const child of item.children) pairButtons(child, found);
        return found;
    }
    Timer {
        interval: 500; running: true
        onTriggered: {
            const buttons = root.pairButtons(panel, []);
            const last = buttons[buttons.length - 1];
            last.forceActiveFocus();
            const top = last.mapToItem(panel, 0, 0).y;
            console.log("SHOWN " + JSON.stringify([buttons.length, top >= 0 && top + last.height <= panel.height]));
            Qt.quit();
        }
    }
}
''')
        line = next(line for line in output.splitlines() if "SHOWN " in line)
        self.assertEqual(json.loads(line.split("SHOWN ", 1)[1]), [20, True])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_nightlight_owned_process_toggle_and_unload(self):
        def prepare(root):
            mock = root / "mock"
            mock.mkdir()
            (mock / "LocalRunner.qml").symlink_to(ROOT / "shell/core/LocalRunner.qml")
            for name in ("NightlightService.qml", "HardwareModel.js"):
                text = (ROOT / "shell/core" / name).read_text()
                for tool in ("wlsunset", "gammastep"):
                    text = text.replace("/usr/bin/" + tool, str(root / tool))
                (mock / name).write_text(text)
            script = root / "wlsunset"
            script.write_text('''#!/usr/bin/python3
from pathlib import Path
import signal
import time
root = Path(__file__).parent
def log(message):
    with (root / "events").open("a") as stream:
        stream.write(message + "\\n")
def stop(signum, frame):
    log("STOP")
    raise SystemExit(0)
signal.signal(signal.SIGTERM, stop)
log("START")
while True:
    time.sleep(0.05)
''')
            script.chmod(0o700)
            (root / "gammastep").symlink_to(script)

        output = self.run_qml('''
import QtQuick
import Quickshell
import Quickshell.Io
import "mock" as Mock
ShellRoot {
    id: root
    property bool enabled: true
    property int temperature: 6500
    Loader {
        id: loader
        property bool childActive: false
        active: root.enabled || childActive
        sourceComponent: Mock.NightlightService {
            moduleEnabled: root.enabled; settings: ({temperature: root.temperature})
            onActiveChanged: loader.childActive = active
        }
    }
    Mock.NightlightService { id: duplicate; settings: ({temperature: 6500}) }
    FileView { id: log; path: FIXTURE + "/events"; printErrors: false }
    Timer {
        interval: 300; repeat: true; running: true
        property int phase: 0
        onTriggered: {
            if (phase === 0 && !loader.item.available) return;
            if (phase === 0 || phase === 4) loader.item.toggle();
            else if (phase === 1) duplicate.toggle();
            else if (phase === 2) root.temperature = 4500;
            else if (phase === 3) loader.item.toggle();
            else if (phase === 5) root.enabled = false;
            else { log.reload(); finish.start(); stop(); }
            phase++;
        }
    }
    Timer { id: finish; interval: 100; onTriggered: { console.log("EVENTS " + JSON.stringify(log.text())); Qt.quit(); } }
}
''', prepare)
        payload = next(line.split("EVENTS ", 1)[1] for line in output.splitlines() if "EVENTS " in line)
        self.assertEqual(json.loads(payload).splitlines(), ["START", "STOP", "START", "STOP", "START", "STOP"])
