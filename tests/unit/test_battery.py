"""Battery module: compact panel, power profiles, icon states, and show-percent setting."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
BATTERY_DIR = ROOT / "shell/modules/battery"
NODE = shutil.which("node")
QS = shutil.which("quickshell") or shutil.which("qs")
sys.path.insert(0, str(ROOT / "lib"))

from swayshell.config import ConfigError, validate_config
from swayshell.manifest import discover
from swayshell.resolve import resolve


CLI = runpy.run_path(str(ROOT / "bin/swayshellctl"))
GLOBALS = CLI["publish"].__globals__


class BatteryModuleTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.env = {
            "XDG_STATE_HOME": str(self.root / "state"),
            "XDG_CONFIG_HOME": str(self.root / "config"),
        }

    def run_cli(self, *args):
        output, err = StringIO(), StringIO()
        with (
            patch.dict(os.environ, self.env, clear=True),
            patch("sys.argv", ["swayshellctl", *args]),
            patch.dict(GLOBALS, service_active=lambda: False, revision=lambda *a: None,
                       package_installed=lambda _: True),
            patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0)),
            redirect_stdout(output),
            redirect_stderr(err),
        ):
            try:
                code = CLI["main"]()
            except (ConfigError, SystemExit) as error:
                err.write(str(error))
                code = error.code if isinstance(error, SystemExit) and error.code else 1
        return code, output.getvalue(), err.getvalue()

    def test_manifest_declares_show_percent_enabled_by_default(self):
        manifests, errors = discover(ROOT / "shell/modules", official_roots=(ROOT / "shell/modules",))
        self.assertEqual(errors, {})
        battery_settings = manifests["battery"]["settings"]
        self.assertEqual(battery_settings["show-percent"], {"type": "bool", "default": True})
        defaults = json.loads((ROOT / "config/config.default.json").read_text(encoding="utf-8"))

        for requested, expected_valid, expected_value in (
            ({}, True, True),
            ({"show-percent": True}, True, True),
            ({"show-percent": False}, True, False),
            ({"show-percent": "true"}, False, None),
            ({"show-percent": 1}, False, None),
            ({"show-percent": None}, False, None),
        ):
            with self.subTest(requested=requested):
                config = validate_config(
                    {"modules": {"battery": {"enabled": True, "settings": requested}}},
                    defaults,
                )
                runtime, _report = resolve(config, manifests, errors, {})
                self.assertEqual("battery" in runtime["modules"], expected_valid)
                if expected_valid:
                    self.assertIs(runtime["modules"]["battery"]["settings"]["show-percent"], expected_value)

    def test_cli_setting_persists_show_percent_and_preserves_other_settings(self):
        config_path = self.root / "config/swayshell/config.json"
        state_path = self.root / "state/swayshell/resolved.json"
        config_path.parent.mkdir(parents=True)
        config_path.write_text(json.dumps({
            "version": 1,
            "modules": {"battery": {"enabled": True, "settings": {"interval": 20}}},
        }), encoding="utf-8")

        code, _, err = self.run_cli("apply", "--setting", "battery", "show-percent", "false")
        self.assertEqual(code, 0, err)
        saved = json.loads(config_path.read_text(encoding="utf-8"))
        runtime = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["modules"]["battery"]["settings"], {"interval": 20, "show-percent": False})
        self.assertIs(runtime["modules"]["battery"]["settings"]["show-percent"], False)
        self.assertEqual(runtime["modules"]["battery"]["settings"]["interval"], 20)

        code, _, err = self.run_cli("apply", "--setting", "battery", "show-percent", "true")
        self.assertEqual(code, 0, err)
        self.assertIs(
            json.loads(config_path.read_text(encoding="utf-8"))["modules"]["battery"]["settings"]["show-percent"],
            True,
        )
        self.assertIs(
            json.loads(state_path.read_text(encoding="utf-8"))["modules"]["battery"]["settings"]["show-percent"],
            True,
        )

        before = (config_path.read_bytes(), state_path.read_bytes())
        for bad_args in (
            ("battery", "show-percent", "yes"),
            ("battery", "show-percent", "1"),
            ("battery", "unknown-key", "true"),
            ("no-such-module", "show-percent", "true"),
        ):
            with self.subTest(bad_args=bad_args):
                code, _, _ = self.run_cli("apply", "--setting", *bad_args)
                self.assertNotEqual(code, 0)
                self.assertEqual((config_path.read_bytes(), state_path.read_bytes()), before)

    def test_structural_theme_tokens_and_safety(self):
        panel_source = (BATTERY_DIR / "Panel.qml").read_text(encoding="utf-8")
        widget_source = (BATTERY_DIR / "Widget.qml").read_text(encoding="utf-8")
        service_source = (ROOT / "shell/core/PowerProfilesService.qml").read_text(encoding="utf-8")
        adapter_source = (ROOT / "shell/core/UPowerProfilesAdapter.qml").read_text(encoding="utf-8")
        host_source = (ROOT / "shell/core/ModuleHost.qml").read_text(encoding="utf-8")

        for name, source in (
            ("Panel.qml", panel_source),
            ("Widget.qml", widget_source),
            ("PowerProfilesService.qml", service_source),
            ("UPowerProfilesAdapter.qml", adapter_source),
        ):
            with self.subTest(file=name):
                self.assertIsNone(re.search(r'"#[0-9a-fA-F]{3,8}"', source))
                self.assertIsNone(re.search(r'font\.family:\s*"', source))
                self.assertIsNone(re.search(r'(?:radius|border\.width|pixelSize):\s*\d', source))
                self.assertNotRegex(source, r'\b(?:sh|bash)\s+-c\b')
                self.assertNotIn("sudo", source)

        self.assertIn("Theme.critical", widget_source)
        self.assertIn("Theme.barForeground", widget_source)
        self.assertIn("Icons.batteryIcon", widget_source)
        self.assertIn("Theme.critical", panel_source)
        self.assertIn("Theme.disabledControlOpacity", panel_source)
        self.assertIn("Text.PlainText", panel_source)
        self.assertIn("I18n.t(", panel_source)
        self.assertIn("Icons.glyph(", panel_source)
        self.assertIn('entry.id === "battery"', host_source)
        self.assertIn('show-percent', host_source)
        self.assertIn("/usr/bin/powerprofilesctl", service_source)
        self.assertIn("Quickshell.Services.UPower", adapter_source)

    def test_i18n_parity_for_battery_keys(self):
        spanish = json.loads((ROOT / "i18n/es.json").read_text(encoding="utf-8"))
        english = json.loads((ROOT / "i18n/en.json").read_text(encoding="utf-8"))
        required = {
            "battery.charging",
            "battery.discharging",
            "battery.full",
            "battery.not_charging",
            "battery.open",
            "battery.power_profile",
            "battery.profile_power_saver",
            "battery.profile_balanced",
            "battery.profile_performance",
            "battery.profile_failed",
            "battery.profiles_unavailable",
            "battery.show_percent",
            "battery.time",
            "cli.apply_setting_help",
        }
        for lang, catalog in (("es", spanish), ("en", english)):
            with self.subTest(lang=lang):
                self.assertFalse(required - catalog.keys(), sorted(required - catalog.keys()))
                for key in required:
                    self.assertTrue(isinstance(catalog[key], str) and catalog[key].strip(), key)

        for path in BATTERY_DIR.glob("*.qml"):
            literals = set(re.findall(r'I18n\.t\("([^"]+)"', path.read_text(encoding="utf-8")))
            self.assertFalse(literals - spanish.keys(), sorted(literals - spanish.keys()))
            self.assertFalse(literals - english.keys(), sorted(literals - english.keys()))

    @unittest.skipUnless(NODE, "node requerido")
    def test_logic_icon_levels_critical_and_profiles_in_node(self):
        icons_source = (ROOT / "shell/core/Icons.qml").read_text(encoding="utf-8")
        functions = icons_source[icons_source.index("    function findNerdFont"):icons_source.rfind("}")]
        functions = re.sub(r": (?:string|var|real|bool)", "", functions)
        script = r"""
            const assert = require('node:assert/strict');
            const fs = require('node:fs');
            const vm = require('node:vm');
            const [modelPath] = process.argv.slice(1);
            const iconFunctions = fs.readFileSync(0, 'utf8');

            const model = vm.createContext({});
            vm.runInContext(fs.readFileSync(modelPath, 'utf8'), model);

            const icons = vm.createContext({useNerd: false, unicode: {}, nerd: {}});
            vm.runInContext(iconFunctions, icons);
            icons.glyph = name => name;

            // Level thresholds while discharging
            assert.equal(icons.batteryIcon(0, false, 'Discharging'), 'battery-empty');
            assert.equal(icons.batteryIcon(10, false, 'Discharging'), 'battery-empty');
            assert.equal(icons.batteryIcon(11, false, 'Discharging'), 'battery-low');
            assert.equal(icons.batteryIcon(30, false, 'Discharging'), 'battery-low');
            assert.equal(icons.batteryIcon(31, false, 'Discharging'), 'battery-medium');
            assert.equal(icons.batteryIcon(60, false, 'Discharging'), 'battery-medium');
            assert.equal(icons.batteryIcon(61, false, 'Discharging'), 'battery-high');
            assert.equal(icons.batteryIcon(90, false, 'Discharging'), 'battery-high');
            assert.equal(icons.batteryIcon(91, false, 'Discharging'), 'battery');
            assert.equal(icons.batteryIcon(100, false, 'Discharging'), 'battery');

            // Charging or plugged in selects charging variant
            for (const status of ['Charging', 'Not charging', 'Full'])
                assert.equal(icons.batteryIcon(45, false, status), 'battery-charging');

            // Critical state (< 15% only when not charging/plugged)
            assert.equal(model.batteryCritical(14, 'Discharging', false), true);
            assert.equal(model.batteryCritical(15, 'Discharging', false), false);
            assert.equal(model.batteryCritical(10, 'Charging', true), false);
            assert.equal(model.batteryCritical(10, 'Not charging', false), false);

            // Profiles: active, unavailable performance, absent service
            const full = model.powerProfileState(model.parsePowerProfiles(
                '  performance:\n* balanced:\n  power-saver:\n'));
            assert.equal(full.available, true);
            assert.equal(full.active, 'balanced');
            assert.equal(full.items.find(i => i.id === 'balanced').active, true);
            assert.equal(full.items.find(i => i.id === 'performance').available, true);

            const limited = model.powerProfileState(model.parsePowerProfiles(
                '* power-saver:\n  balanced:\n'));
            assert.equal(limited.available, true);
            assert.equal(limited.hasPerformance, false);
            assert.equal(limited.items.find(i => i.id === 'performance').available, false);
            assert.equal(model.powerProfileArgs('performance', ['power-saver', 'balanced']), null);

            const absent = model.powerProfileState(null);
            assert.equal(absent.available, false);
            assert.equal(absent.items.length, 0);
        """
        result = subprocess.run(  # noqa: S603 - resolved node, local model verification
            [NODE, "-e", script, str(ROOT / "shell/core/HardwareModel.js")],
            input=functions, text=True, capture_output=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def run_qml(self, qml, prepare=None):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "shell"
            root.mkdir()
            (root.parent / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            (root.parent / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            for name in ("core", "ui", "modules"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            if prepare:
                prepare(root)
            (root / "shell.qml").write_text(qml.replace("FIXTURE", json.dumps(str(root))), encoding="utf-8")
            env = {
                **os.environ,
                "QT_QPA_PLATFORM": "offscreen",
                "QT_QPA_PLATFORMTHEME": "generic",
                "QT_QUICK_BACKEND": "software",
                "XDG_RUNTIME_DIR": directory,
                "XDG_CACHE_HOME": directory,
                "XDG_CONFIG_HOME": directory,
            }
            env.pop("WAYLAND_DISPLAY", None)
            result = subprocess.run(  # noqa: S603 - resolved Quickshell and fixed local test QML
                [QS, "-p", str(root / "shell.qml"), "--no-color"],
                env=env, text=True, capture_output=True, timeout=15,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "is not a type",
                          "Cannot assign", "Failed to load", "Process failed to start"):
                self.assertNotIn(error, output)
            return output

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_qml_widget_show_percent_icon_and_critical_color(self):
        output = self.run_qml('''
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    property var batteryState: ({
        available: true,
        percent: 64,
        entries: [{name: "BAT0", percent: 64, status: "Discharging", charging: false, plugged: false, critical: false, time: "4 h 0 min"}]
    })
    readonly property var services: ({battery: batteryState})

    ModuleHost {
        id: shownHost
        entry: ({id: "battery", widget: Qt.resolvedUrl("modules/battery/Widget.qml"),
            panel: Qt.resolvedUrl("modules/battery/Panel.qml"), settings: {"show-percent": true}})
        screen: null
        services: root.services
    }

    ModuleHost {
        id: hiddenHost
        entry: ({id: "battery", widget: Qt.resolvedUrl("modules/battery/Widget.qml"),
            panel: Qt.resolvedUrl("modules/battery/Panel.qml"), settings: {"show-percent": false}})
        screen: null
        services: root.services
    }

    Timer {
        interval: 50
        repeat: true
        running: true
        onTriggered: {
            if (!shownHost.contractValid || !hiddenHost.contractValid)
                return;
            stop();
            const shownWidget = shownHost.widget;
            const hiddenWidget = hiddenHost.widget;
            const initial = {
                shownText: shownWidget.children[0].label,
                hiddenText: hiddenWidget.children[0].label,
                shownIcon: shownWidget.icon,
                hiddenIcon: hiddenWidget.icon,
                initialCritical: Qt.colorEqual(shownWidget.contentColor, Theme.critical),
                initialNormal: Qt.colorEqual(shownWidget.contentColor, Theme.barForeground),
                wanted: shownHost.wanted
            };
            root.batteryState = {
                available: true, percent: 12,
                entries: [{name: "BAT0", percent: 12, status: "Discharging", charging: false, plugged: false, critical: true, time: "0 h 25 min"}]
            };
            const low = {
                text: shownWidget.children[0].label,
                icon: shownWidget.icon,
                critical: Qt.colorEqual(shownWidget.contentColor, Theme.critical)
            };
            root.batteryState = {
                available: true, percent: 12,
                entries: [{name: "BAT0", percent: 12, status: "Not charging", charging: false, plugged: true, critical: false, time: "—"}]
            };
            const plugged = {
                icon: shownWidget.icon,
                expectedCharging: Icons.glyph("battery-charging"),
                critical: Qt.colorEqual(shownWidget.contentColor, Theme.critical),
                normal: Qt.colorEqual(shownWidget.contentColor, Theme.barForeground)
            };
            root.batteryState = {available: false, percent: 0, entries: []};
            console.log("RESULT " + JSON.stringify({initial, low, plugged, absentWanted: shownHost.wanted}));
            Qt.quit();
        }
    }
}
''')
        payload = next(line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line)
        data = json.loads(payload)
        self.assertEqual(data["initial"]["shownText"], "64%")
        self.assertEqual(data["initial"]["hiddenText"], "")
        self.assertTrue(data["initial"]["shownIcon"])
        self.assertEqual(data["initial"]["shownIcon"], data["initial"]["hiddenIcon"])
        self.assertFalse(data["initial"]["initialCritical"])
        self.assertTrue(data["initial"]["initialNormal"])
        self.assertTrue(data["initial"]["wanted"])
        self.assertEqual(data["low"]["text"], "12%")
        self.assertTrue(data["low"]["critical"])
        self.assertNotEqual(data["low"]["icon"], data["initial"]["shownIcon"])
        self.assertEqual(data["plugged"]["icon"], data["plugged"]["expectedCharging"])
        self.assertFalse(data["plugged"]["critical"])
        self.assertTrue(data["plugged"]["normal"])
        self.assertFalse(data["absentWanted"])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_qml_panel_compact_profiles_and_show_percent_switch(self):
        output = self.run_qml('''
import QtQuick
import Quickshell
import qs.core
import qs.modules.battery as Battery

ShellRoot {
    id: root
    property var profileCalls: []
    property var writerCalls: []
    property var batteryState: ({
        available: true, percent: 64,
        entries: [{name: "BAT0", percent: 64, status: "Discharging", charging: false, plugged: false, critical: false, time: "4 h 0 min"}]
    })
    QtObject {
        id: profilesMock
        property bool available: true
        property bool busy: false
        property string message: ""
        property var profiles: [
            {id: "power-saver", icon: "profile-power-saver", labelKey: "battery.profile_power_saver", available: true, active: false},
            {id: "balanced", icon: "profile-balanced", labelKey: "battery.profile_balanced", available: true, active: true},
            {id: "performance", icon: "profile-performance", labelKey: "battery.profile_performance", available: true, active: false}
        ]
        function refresh() {}
        function setProfile(name) { root.profileCalls.push(name); return true; }
    }
    QtObject {
        id: writerMock
        property bool running: false
        signal finished(bool success)
        function saveModuleSetting(modId, key, val) {
            root.writerCalls.push([modId, key, val]);
        }
    }

    Battery.Panel {
        id: panel
        settings: ({"show-percent": true})
        screen: null
        services: ({battery: root.batteryState, powerProfiles: profilesMock, settingsWriter: writerMock})
    }

    function find(item, name) {
        if (!item) return null;
        if (item.objectName === name) return item;
        for (const child of item.children || []) {
            const found = find(child, name);
            if (found) return found;
        }
        return null;
    }

    Timer {
        interval: 80
        running: true
        onTriggered: {
            const section = root.find(panel, "powerProfilesSection");
            const saver = root.find(panel, "profile-power-saver");
            const balanced = root.find(panel, "profile-balanced");
            const perf = root.find(panel, "profile-performance");
            const toggle = root.find(panel, "showPercentSwitch");
            const msg = root.find(panel, "batteryMessage");
            saver.clicked();
            const full = {
                width: panel.implicitWidth,
                height: panel.implicitHeight,
                sectionVisible: section.visible,
                balancedActive: balanced.highlighted,
                perfEnabled: perf.enabled,
                toggleCheckedBefore: toggle.switchChecked
            };
            toggle.switchRequested();
            const afterToggle = toggle.switchChecked;
            writerMock.finished(false);
            const afterFailure = {checked: toggle.switchChecked, messageVisible: msg.visible};

            profilesMock.profiles = [
                {id: "power-saver", icon: "profile-power-saver", labelKey: "battery.profile_power_saver", available: true, active: true},
                {id: "balanced", icon: "profile-balanced", labelKey: "battery.profile_balanced", available: true, active: false},
                {id: "performance", icon: "profile-performance", labelKey: "battery.profile_performance", available: false, active: false}
            ];
            const noPerf = {
                perfEnabled: root.find(panel, "profile-performance").enabled,
                perfInteractive: root.find(panel, "profile-performance").interactive,
                perfOpacity: root.find(panel, "profile-performance").opacity
            };

            profilesMock.available = false;
            profilesMock.profiles = [];
            const absent = {
                sectionVisible: section.visible,
                noticeVisible: root.find(panel, "powerProfilesUnavailable").visible,
                modes: ["power-saver", "balanced", "performance"].map(id => {
                    const button = root.find(panel, "profile-" + id);
                    return {enabled: button.enabled, interactive: button.interactive,
                        opacity: button.opacity, hasIcon: !!button.icon};
                })
            };
            root.find(panel, "profile-power-saver").clicked();
            console.log("RESULT " + JSON.stringify({
                full, afterToggle, afterFailure, noPerf, absent,
                profileCalls: root.profileCalls, writerCalls: root.writerCalls
            }));
            Qt.quit();
        }
    }
}
''')
        payload = next(line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line)
        data = json.loads(payload)
        self.assertLessEqual(data["full"]["height"], 260)
        self.assertTrue(data["full"]["sectionVisible"])
        self.assertTrue(data["full"]["balancedActive"])
        self.assertTrue(data["full"]["perfEnabled"])
        self.assertTrue(data["full"]["toggleCheckedBefore"])
        self.assertFalse(data["afterToggle"])
        self.assertTrue(data["afterFailure"]["checked"])
        self.assertTrue(data["afterFailure"]["messageVisible"])
        self.assertFalse(data["noPerf"]["perfEnabled"])
        self.assertFalse(data["noPerf"]["perfInteractive"])
        self.assertAlmostEqual(data["noPerf"]["perfOpacity"], 0.55, places=2)
        self.assertTrue(data["absent"]["sectionVisible"])
        self.assertTrue(data["absent"]["noticeVisible"])
        for mode in data["absent"]["modes"]:
            self.assertTrue(mode["hasIcon"])
            self.assertFalse(mode["enabled"])
            self.assertFalse(mode["interactive"])
            self.assertAlmostEqual(mode["opacity"], 0.55, places=2)
        self.assertEqual(data["profileCalls"], ["power-saver"])
        self.assertEqual(data["writerCalls"], [["battery", "show-percent", "false"]])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_qml_power_profiles_service_cli_fallback_and_absent(self):
        def prepare(root):
            mock = root / "mock"
            mock.mkdir()
            for name in ("LocalRunner.qml", "HardwareModel.js"):
                (mock / name).symlink_to(ROOT / "shell/core" / name)
            service = (ROOT / "shell/core/PowerProfilesService.qml").read_text(encoding="utf-8")
            (mock / "PowerProfilesService.qml").write_text(
                service.replace("/usr/bin/powerprofilesctl", str(root / "powerprofilesctl")),
                encoding="utf-8",
            )
            (mock / "AbsentPowerProfilesService.qml").write_text(
                service.replace("/usr/bin/powerprofilesctl", str(root / "missing-powerprofilesctl")),
                encoding="utf-8",
            )
            script = root / "powerprofilesctl"
            script.write_text('''#!/usr/bin/python3
import json
from pathlib import Path
import sys
root = Path(__file__).parent
state_file = root / "active.txt"
active = state_file.read_text().strip() if state_file.exists() else "balanced"
args = sys.argv[1:]
with (root / "calls.jsonl").open("a", encoding="utf-8") as log:
    log.write(json.dumps(args) + "\\n")
if args == ["list"]:
    for name in ("balanced", "power-saver"):
        prefix = "*" if name == active else " "
        print(f"{prefix} {name}:")
        print("    Driver: placeholder")
elif len(args) == 2 and args[0] == "set" and args[1] in ("balanced", "power-saver"):
    state_file.write_text(args[1], encoding="utf-8")
else:
    sys.exit(1)
''', encoding="utf-8")
            script.chmod(0o700)

        output = self.run_qml('''
import QtQuick
import Quickshell
import Quickshell.Io
import "mock" as Mock

ShellRoot {
    Mock.PowerProfilesService { id: ppd; nativeEnabled: false }
    Mock.AbsentPowerProfilesService { id: absent; nativeEnabled: false }
    FileView { id: log; path: FIXTURE + "/calls.jsonl"; printErrors: false }
    property int phase: 0
    property bool rejectedPerf: false

    Timer {
        interval: 60
        repeat: true
        running: true
        onTriggered: {
            if (phase === 0 && ppd.available && !ppd.busy) {
                rejectedPerf = !ppd.setProfile("performance");
                ppd.setProfile("power-saver");
                phase = 1;
            } else if (phase === 1 && !ppd.busy && ppd.activeProfile === "power-saver") {
                log.reload();
                finish.start();
                stop();
            }
        }
    }
    Timer {
        id: finish
        interval: 100
        onTriggered: {
            console.log("RESULT " + JSON.stringify({
                available: ppd.available,
                active: ppd.activeProfile,
                hasPerformance: ppd.hasPerformance,
                rejectedPerf: rejectedPerf,
                absentAvailable: absent.available,
                absentCount: absent.profiles.length,
                calls: log.text().trim().split("\\n").filter(Boolean).map(line => JSON.parse(line))
            }));
            Qt.quit();
        }
    }
    Timer { interval: 5000; running: true; onTriggered: Qt.quit() }
}
''', prepare)
        payload = next(line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line)
        data = json.loads(payload)
        self.assertTrue(data["available"])
        self.assertEqual(data["active"], "power-saver")
        self.assertFalse(data["hasPerformance"])
        self.assertTrue(data["rejectedPerf"])
        self.assertFalse(data["absentAvailable"])
        self.assertEqual(data["absentCount"], 0)
        self.assertEqual(data["calls"], [["list"], ["set", "power-saver"], ["list"]])


if __name__ == "__main__":
    unittest.main()
