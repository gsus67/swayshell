"""Battery module: compact panel, power profiles, icon states, and show-percent setting."""

import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
BATTERY_DIR = ROOT / "shell/modules/battery"
NODE = shutil.which("node")
QS = shutil.which("quickshell") or shutil.which("qs")
sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.probe_process import run_in_group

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
        host_source = (ROOT / "shell/core/ModuleHost.qml").read_text(encoding="utf-8")

        for name, source in (
            ("Panel.qml", panel_source),
            ("Widget.qml", widget_source),
            ("PowerProfilesService.qml", service_source),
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
        # #366: IconButton dims by itself what is not usable; the panel only says which profile
        # is the one in use, which stays full, and sets no opacity of its own.
        self.assertIn("interactive: enabled && !panel.profiles?.busy", panel_source)
        self.assertRegex(panel_source, r"checkable: true\n\s*checked: highlighted\b")
        self.assertNotRegex(panel_source, r"\bopacity:")
        self.assertIn("Text.PlainText", panel_source)
        self.assertIn("I18n.t(", panel_source)
        self.assertIn("Icons.glyph(", panel_source)
        self.assertIn('entry.id === "battery"', host_source)
        self.assertIn('show-percent', host_source)
        self.assertIn("/usr/bin/powerprofilesctl", service_source)
        self.assertIn("/usr/bin/gdbus", service_source)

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
            "battery.open_profiles",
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
            input=functions, text=True, capture_output=True, timeout=10, check=False,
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
            result = run_in_group(
                [QS, "-p", str(root / "shell.qml"), "--no-color"],
                env=env, timeout=15,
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
            // Not read yet: nothing is shown, neither a level nor the profile icon.
            root.batteryState = {known: false, available: false, percent: 0, entries: []};
            const unread = {wanted: shownHost.wanted, text: shownWidget.text, icon: shownWidget.icon};
            root.batteryState = {known: true, available: false, percent: 0, entries: []};
            const absent = {
                wanted: shownHost.wanted,text: shownWidget.children[0].label, icon: shownWidget.icon,
                expectedIcon: Icons.glyph("profile-performance"), tooltip: shownWidget.tooltip,
                expectedTooltip: I18n.t("battery.open_profiles"),
                normal: Qt.colorEqual(shownWidget.contentColor, Theme.barForeground)
            };
            root.batteryState = {known: true, available: false, unreadable: true, percent: 0, entries: []};
            const unreadable = {
                wanted: shownHost.wanted, text: shownWidget.text, icon: shownWidget.icon,
                expectedIcon: Icons.glyph("battery-unknown"), tooltip: shownWidget.tooltip,
                expectedTooltip: I18n.t("battery.open"),
                normal: Qt.colorEqual(shownWidget.contentColor, Theme.barForeground)
            };
            console.log("RESULT " + JSON.stringify({initial, low, plugged, unread, absent, unreadable}));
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
        self.assertEqual(data["unread"], {"wanted": False, "text": "", "icon": ""})
        # Without a battery the button stays, with the profile icon and no percentage.
        absent = data["absent"]
        self.assertTrue(absent["wanted"])
        self.assertEqual(absent["text"], "")
        self.assertTrue(absent["icon"])
        self.assertEqual(absent["icon"], absent["expectedIcon"])
        self.assertEqual(absent["tooltip"], absent["expectedTooltip"])
        self.assertNotEqual(absent["tooltip"], "battery.open_profiles")
        self.assertTrue(absent["normal"])
        # A battery that cannot be read keeps the battery button, with no level and no profile icon.
        unreadable = data["unreadable"]
        self.assertTrue(unreadable["wanted"])
        self.assertEqual(unreadable["text"], "")
        self.assertTrue(unreadable["icon"])
        self.assertEqual(unreadable["icon"], unreadable["expectedIcon"])
        self.assertEqual(unreadable["tooltip"], unreadable["expectedTooltip"])
        self.assertTrue(unreadable["normal"])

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
        property bool unavailable: false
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

            function height() {
                section.forceLayout();
                section.parent.forceLayout();
                return panel.implicitHeight;
            }
            const notice = root.find(panel, "powerProfilesUnavailable");
            const availableHeight = height();
            const availableNotice = notice.visible;
            // Nothing read yet: neither available nor reported missing.
            profilesMock.available = false;
            profilesMock.profiles = [];
            const pending = {noticeVisible: notice.visible, height: height(),
                enabled: ["power-saver", "balanced", "performance"]
                    .filter(id => root.find(panel, "profile-" + id).enabled)};
            profilesMock.unavailable = true;
            const absent = {
                height: height(),
                sectionVisible: section.visible,
                noticeVisible: root.find(panel, "powerProfilesUnavailable").visible,
                modes: ["power-saver", "balanced", "performance"].map(id => {
                    const button = root.find(panel, "profile-" + id);
                    return {enabled: button.enabled, interactive: button.interactive,
                        opacity: button.opacity, hasIcon: !!button.icon};
                })
            };
            root.find(panel, "profile-power-saver").clicked();
            // A computer without a battery has no percentage to show in the bar.
            const switchWithBattery = toggle.visible;
            root.batteryState = {available: false, percent: 0, entries: []};
            const noBattery = {switchWithBattery, switchVisible: toggle.visible, sectionVisible: section.visible};
            root.batteryState = {available: false, unreadable: true, percent: 0, entries: []};
            noBattery.switchUnreadable = toggle.visible;
            console.log("RESULT " + JSON.stringify({
                full, afterToggle, afterFailure, noPerf, availableHeight, availableNotice, pending, absent, noBattery,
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
        self.assertFalse(data["availableNotice"])
        self.assertEqual(data["pending"],
                         {"noticeVisible": False, "height": data["availableHeight"], "enabled": []})
        self.assertGreater(data["absent"]["height"], data["availableHeight"])
        self.assertEqual(data["noBattery"],
                         {"switchWithBattery": True, "switchVisible": False, "sectionVisible": True,
                          "switchUnreadable": True})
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
            (mock / "HardwareModel.js").symlink_to(ROOT / "shell/core/HardwareModel.js")
            # Every existence probe is logged, to see that none runs at startup.
            probe = root / "probe"
            probe.write_text('''#!/usr/bin/python3
import os
from pathlib import Path
import sys
with (Path(__file__).parent / "probes.log").open("a", encoding="utf-8") as log:
    log.write(sys.argv[-1] + "\\n")
os.execv("/usr/bin/test", ["test", *sys.argv[1:]])
''', encoding="utf-8")
            probe.chmod(0o700)
            runner = (ROOT / "shell/core/LocalRunner.qml").read_text(encoding="utf-8")
            (mock / "LocalRunner.qml").write_text(runner.replace("/usr/bin/test", str(probe)), encoding="utf-8")
            service = (ROOT / "shell/core/PowerProfilesService.qml").read_text(encoding="utf-8")
            (mock / "PowerProfilesService.qml").write_text(
                service.replace("/usr/bin/powerprofilesctl", str(root / "powerprofilesctl")),
                encoding="utf-8",
            )
            (mock / "AbsentPowerProfilesService.qml").write_text(
                service.replace("/usr/bin/powerprofilesctl", str(root / "missing-powerprofilesctl"))
                .replace("/usr/bin/busctl", str(root / "missing-busctl")),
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
    Mock.PowerProfilesService { id: ppd }
    Mock.AbsentPowerProfilesService { id: absent }
    FileView { id: log; path: FIXTURE + "/calls.jsonl"; printErrors: false; blockAllReads: true }
    FileView { id: probes; path: FIXTURE + "/probes.log"; printErrors: false; blockAllReads: true }
    property int phase: 0
    property bool rejectedPerf: false
    property var startup: null

    function lines(file) {
        file.reload();
        return file.text().trim().split("\\n").filter(Boolean);
    }

    // The panel opens well after the services exist: nothing may have run until then.
    Timer {
        interval: 600
        running: true
        onTriggered: {
            startup = {probes: lines(probes), calls: lines(log)};
            ppd.refresh(true);
            absent.refresh(true);
        }
    }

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
                finish.start();
                stop();
            }
        }
    }
    Timer {
        id: finish
        interval: 300
        onTriggered: {
            console.log("RESULT " + JSON.stringify({
                available: ppd.available,
                active: ppd.activeProfile,
                hasPerformance: ppd.hasPerformance,
                rejectedPerf: rejectedPerf,
                absentAvailable: absent.available,
                absentCount: absent.profiles.length,
                calls: lines(log).map(line => JSON.parse(line)),
                probes: lines(probes),
                startup: startup
            }));
            Qt.quit();
        }
    }
    Timer { interval: 5000; running: true; onTriggered: Qt.quit() }
}
''', prepare)
        payload = next(line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line)
        data = json.loads(payload)
        self.assertEqual(data["startup"], {"probes": [], "calls": []})
        self.assertEqual(sorted(Path(path).name for path in data["probes"]),
                         ["missing-busctl", "missing-powerprofilesctl", "powerprofilesctl"])
        self.assertTrue(data["available"])
        self.assertEqual(data["active"], "power-saver")
        self.assertFalse(data["hasPerformance"])
        self.assertTrue(data["rejectedPerf"])
        self.assertFalse(data["absentAvailable"])
        self.assertEqual(data["absentCount"], 0)
        self.assertEqual(data["calls"], [["list"], ["set", "power-saver"], ["list"]])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_qml_panel_reports_profiles_missing_only_once_that_is_known(self):
        def prepare(root):
            mock = root / "mock"
            mock.mkdir()
            for name in ("LocalRunner.qml", "HardwareModel.js"):
                (mock / name).symlink_to(ROOT / "shell/core" / name)
            # They take a while to answer, so the pending state is seen. The listener stays quiet.
            answers = {
                "quiet-gdbus": "time.sleep(10)",
                "slow-cli": r'print("* balanced:\n  power-saver:")',
                "broken-cli": "sys.exit(1)",
                "slow-bus": "print('s \"balanced\"')\nprint('aa{sv} 1 1 \"Profile\" s \"balanced\"')",
            }
            for name, answer in answers.items():
                script = root / name
                script.write_text("#!/usr/bin/python3\nimport sys\nimport time\ntime.sleep(0.6)\n" + answer + "\n",
                                  encoding="utf-8")
                script.chmod(0o700)
            service = (ROOT / "shell/core/PowerProfilesService.qml").read_text(encoding="utf-8")
            missing = str(root / "missing")
            for name, cli, bus in (
                ("Slow", str(root / "slow-cli"), missing),
                ("Broken", str(root / "broken-cli"), missing),
                ("Bus", missing, str(root / "slow-bus")),
                ("Absent", missing, missing),
            ):
                (mock / f"{name}Service.qml").write_text(
                    service.replace("/usr/bin/powerprofilesctl", cli).replace("/usr/bin/busctl", bus)
                    .replace("/usr/bin/gdbus", str(root / "quiet-gdbus")),
                    encoding="utf-8")

        output = self.run_qml('''
import QtQuick
import Quickshell
import qs.modules.battery as Battery
import "mock" as Mock

ShellRoot {
    id: root
    Mock.SlowService { id: slow }
    Mock.BrokenService { id: broken }
    Mock.BusService { id: bus }
    Mock.AbsentService { id: absent }
    Mock.SlowService { id: idle }
    Battery.Panel { id: slowPanel; settings: ({}); screen: null; services: ({powerProfiles: slow}) }
    Battery.Panel { id: brokenPanel; settings: ({}); screen: null; services: ({powerProfiles: broken}) }
    Battery.Panel { id: busPanel; settings: ({}); screen: null; services: ({powerProfiles: bus}) }
    Battery.Panel { id: absentPanel; settings: ({}); screen: null; services: ({powerProfiles: absent}) }
    property var seen: ({slow: [], broken: [], bus: [], absent: []})
    property var heights: ({slow: [], broken: [], bus: [], absent: []})

    function find(item, name) {
        if (!item) return null;
        if (item.objectName === name) return item;
        for (const child of item.children || []) {
            const found = find(child, name);
            if (found) return found;
        }
        return null;
    }
    // Every value the notice and the panel height go through.
    function sample() {
        const panels = {slow: slowPanel, broken: brokenPanel, bus: busPanel, absent: absentPanel};
        for (const name in panels) {
            const panel = panels[name];
            const section = find(panel, "powerProfilesSection");
            section.forceLayout();
            section.parent.forceLayout();
            const visible = find(panel, "powerProfilesUnavailable").visible;
            if (seen[name][seen[name].length - 1] !== visible)
                seen[name].push(visible);
            if (heights[name][heights[name].length - 1] !== panel.implicitHeight)
                heights[name].push(panel.implicitHeight);
        }
    }
    function report(reopened) {
        console.log("RESULT " + JSON.stringify({seen: seen, heights: heights, reopened: reopened,
            idle: {available: idle.available, unavailable: idle.unavailable === true}}));
        Qt.quit();
    }
    Component.onCompleted: sample()
    Timer {
        interval: 20
        repeat: true
        running: true
        onTriggered: {
            sample();
            if (!slow.available || !bus.available || !broken.unavailable || !absent.unavailable
                    || slow.busy || bus.busy || broken.busy)
                return;
            stop();
            // Opened again: what is already known is kept while it is read once more.
            broken.refresh(true);
            root.report({busy: broken.busy, unavailable: broken.unavailable});
        }
    }
    Timer { interval: 6000; running: true; onTriggered: root.report(null) }
}
''', prepare)
        data = json.loads(next(line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line))
        self.assertEqual(data["seen"], {"slow": [False], "bus": [False],
                                        "broken": [False, True], "absent": [False, True]})
        self.assertEqual(len(data["heights"]["slow"]), 1, data["heights"])
        self.assertEqual(len(data["heights"]["bus"]), 1, data["heights"])
        self.assertEqual(data["reopened"], {"busy": True, "unavailable": True})
        # Nobody has asked yet, so nothing is known to be missing.
        self.assertEqual(data["idle"], {"available": False, "unavailable": False})

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_qml_power_profiles_rejected_command_changes_are_reported(self):
        def prepare(root):
            mock = root / "mock"
            mock.mkdir()
            for name in ("LocalRunner.qml", "HardwareModel.js"):
                (mock / name).symlink_to(ROOT / "shell/core" / name)
            service = (ROOT / "shell/core/PowerProfilesService.qml").read_text(encoding="utf-8")
            for name in ("Refuse", "Ignore", "Lost", "Follow", "Race", "During",
                         "Killed", "Reverted", "Reopened", "Busy", "Returned", "Third"):
                script = root / f"cli-{name.lower()}"
                script.write_text(r'''#!/usr/bin/python3
from pathlib import Path
import sys
import time
me = Path(__file__)
mode = me.name.split("-", 1)[1]
written = me.with_name(me.name + ".written")
if mode == "during":
    # Another program has already changed the mode when the rejected change is read back, and
    # its announcement arrives while that reading is still running.
    if sys.argv[1] != "list":
        written.touch()
        sys.exit(1)
    active = "balanced"
    if written.exists():
        time.sleep(0.5)
        active = "power-saver"
    for name in ("balanced", "power-saver", "performance"):
        print(f"{'*' if name == active else ' '} {name}:")
    sys.exit(0)
if mode == "race":
    # Another program changes the mode while this change is rejected, and again later.
    if sys.argv[1] != "list":
        written.touch()
        sys.exit(1)
    active = "balanced"
    if written.exists():
        reads = me.with_name(me.name + ".reads")
        active = "balanced" if reads.exists() else "power-saver"
        reads.touch()
    for name in ("balanced", "power-saver", "performance"):
        print(f"{'*' if name == active else ' '} {name}:")
    sys.exit(0)
if mode == "returned":
    # The change is rejected and read back; then the service stops answering and comes back with
    # the mode changed from outside.
    if sys.argv[1] != "list":
        written.touch()
        sys.exit(1)
    active = "balanced"
    if written.exists():
        reads = me.with_name(me.name + ".reads")
        count = len(reads.read_text()) if reads.exists() else 0
        reads.write_text("x" * (count + 1))
        if count == 1:
            sys.exit(1)
        if count >= 2:
            active = "power-saver"
    for name in ("balanced", "power-saver"):
        print(f"{'*' if name == active else ' '} {name}:")
    sys.exit(0)
if mode == "third":
    # The change cannot be read back; the service returns with a mode that is neither the one
    # before the change nor the one asked for.
    if sys.argv[1] != "list":
        written.touch()
        sys.exit(0)
    active = "balanced"
    if written.exists():
        failed = me.with_name(me.name + ".failed")
        if not failed.exists():
            failed.touch()
            sys.exit(1)
        active = "performance"
    for name in ("balanced", "power-saver", "performance"):
        print(f"{'*' if name == active else ' '} {name}:")
    sys.exit(0)
if sys.argv[1] == "list":
    # The first reading after the change gets no answer; the service is back for the next one.
    if mode in ("lost", "reverted", "reopened") and written.exists():
        failed = me.with_name(me.name + ".failed")
        if not failed.exists():
            failed.touch()
            sys.exit(1)
        print("  balanced:\n* power-saver:" if mode == "lost" else "* balanced:\n  power-saver:")
        sys.exit(0)
    # The command ended with an error after the service had applied the change.
    if mode == "killed" and written.exists():
        print("  balanced:\n* power-saver:")
        sys.exit(0)
    # Something else changes the mode after the first read back.
    reads = me.with_name(me.name + ".reads")
    count = len(reads.read_text()) if reads.exists() else 0
    reads.write_text("x" * (count + 1))
    other = mode == "follow" and count >= 2
    print("  balanced:\n* power-saver:" if other else "* balanced:\n  power-saver:")
else:
    written.touch()
    sys.exit(1 if mode in ("refuse", "killed") else 0)
''', encoding="utf-8")
                script.chmod(0o700)
                (mock / f"{name}Service.qml").write_text(
                    service.replace("/usr/bin/powerprofilesctl", str(script)), encoding="utf-8")

        output = self.run_qml('''
import QtQuick
import Quickshell
import "mock" as Mock

ShellRoot {
    Mock.RefuseService { id: refuse }
    Mock.IgnoreService { id: ignore }
    Mock.LostService { id: lost }
    Mock.FollowService { id: follow }
    Mock.RaceService { id: race }
    Mock.DuringService { id: during }
    Mock.KilledService { id: killed }
    Mock.RevertedService { id: reverted }
    Mock.ReopenedService { id: reopened }
    Mock.BusyService { id: occupied }
    Mock.ReturnedService { id: returned }
    Mock.ThirdService { id: third }
    readonly property var all: [refuse, ignore, lost, follow, race, during, killed, reverted, reopened,
        occupied, returned, third]
    property int phase: 0
    property bool announcedWhileReadingBack: false
    // The notice is set just before the read back starts.
    Connections {
        target: during
        function onMessageKeyChanged() {
            if (during.messageKey !== "battery.profile_failed" || announcedWhileReadingBack)
                return;
            Qt.callLater(() => {
                announcedWhileReadingBack = during.busy;
                during.changed();
            });
        }
    }
    property var rejected: null
    property var cleared: null
    property var gone: null
    property bool announcedWhileChanging: false
    Component.onCompleted: {
        for (const service of all)
            service.refresh(true);        // the panel is opened
    }
    function state(service) {
        return {available: service.available, active: service.activeProfile, message: service.messageKey};
    }
    Timer {
        interval: 60
        repeat: true
        running: true
        onTriggered: {
            if (all.some(service => service.busy))
                return;
            if (phase === 0 && all.every(service => service.available)) {
                during.setProfile("performance");
                for (const service of [refuse, ignore, lost, follow, killed, reverted, reopened, occupied,
                        returned, third])
                    service.setProfile("power-saver");
                occupied.refresh(true);           // the panel is opened again during the change
                race.setProfile("performance");
                announcedWhileChanging = race.busy;
                race.changed();                   // announced before the change is rejected
                phase = 1;
            } else if (phase === 1) {
                rejected = {refuse: state(refuse), ignore: state(ignore), lost: state(lost),
                    follow: state(follow), race: state(race), during: state(during),
                    killed: state(killed), reverted: state(reverted), reopened: state(reopened),
                    busy: state(occupied), returned: state(returned), third: state(third)};
                returned.changed();               // the service stops answering
                lost.changed();                   // the service is back, with the mode applied
                reverted.changed();               // back, without the mode applied
                third.changed();                  // back, with a third mode
                reopened.refresh(true);           // back, and the panel is opened again
                refuse.refresh(true);             // the panel is opened again
                ignore.setProfile("balanced");    // the mode already active is pressed
                follow.changed();                 // changed from outside and announced
                race.changed();                   // and once more after the rejection
                cleared = {ignore: state(ignore)};
                phase = 2;
            } else if (phase === 2) {
                gone = state(returned);
                returned.changed();               // and comes back with another mode
                phase = 3;
            } else if (phase === 3) {
                cleared.returned = state(returned);
                cleared.refuse = state(refuse);
                cleared.follow = state(follow);
                cleared.race = state(race);
                cleared.lost = state(lost);
                cleared.reverted = state(reverted);
                cleared.reopened = state(reopened);
                cleared.third = state(third);
                console.log("RESULT " + JSON.stringify({rejected: rejected, gone: gone, cleared: cleared,
                    announcedWhileChanging: announcedWhileChanging,
                    announcedWhileReadingBack: announcedWhileReadingBack}));
                Qt.quit();
            }
        }
    }
    Timer { interval: 8000; running: true; onTriggered: Qt.quit() }
}
''', prepare)
        payload = next(line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line)
        kept = {"available": True, "active": "balanced", "message": "battery.profile_failed"}
        data = json.loads(payload)
        self.assertTrue(data["announcedWhileChanging"])
        self.assertTrue(data["announcedWhileReadingBack"])
        # The read back that follows a rejection keeps the notice, unless it finds the mode applied.
        unread = {"available": False, "active": "", "message": "battery.profile_failed"}
        self.assertEqual(data["rejected"], {
            "refuse": kept, "ignore": kept, "follow": kept,
            "race": {**kept, "active": "power-saver"},
            "during": {**kept, "active": "power-saver"},
            "lost": unread, "reverted": unread, "reopened": unread, "busy": kept,
            "killed": {"available": True, "active": "power-saver", "message": ""},
            "returned": kept, "third": unread,
        })
        # A failed reading after the rejection keeps the notice until another mode is read.
        self.assertEqual(data["gone"], unread)
        self.assertEqual(data["cleared"], {
            "refuse": {**kept, "message": ""},
            "ignore": {**kept, "message": ""},
            "follow": {**kept, "active": "power-saver", "message": ""},
            "race": {**kept, "message": ""},
            # The first reading that answers settles the notice; opening the panel forgets the change.
            "lost": {**kept, "active": "power-saver", "message": ""},
            "reverted": kept,
            # Another mode than the one asked for: the change was not applied.
            "third": {**kept, "active": "performance"},
            "reopened": {**kept, "message": ""},
            # Changed from outside while the service was not answering.
            "returned": {**kept, "active": "power-saver", "message": ""},
        })

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_qml_power_profiles_service_without_cli_reads_and_writes_the_real_service(self):
        modes = ("ok", "down", "refuse", "ignore", "external", "live", "idle", "unknown")

        def prepare(root):
            mock = root / "mock"
            mock.mkdir()
            for name in ("LocalRunner.qml", "HardwareModel.js"):
                (mock / name).symlink_to(ROOT / "shell/core" / name)
            # Announces a mode changed elsewhere, half a second after being started.
            gdbus = root / "gdbus-external"
            gdbus.write_text('''#!/usr/bin/python3
from pathlib import Path
import time
time.sleep(0.5)
Path(__file__).with_name("busctl-external.state").write_text("power-saver")
print("/org/freedesktop/UPower/PowerProfiles: org.freedesktop.DBus.Properties.PropertiesChanged (changed)",
      flush=True)
time.sleep(30)
''', encoding="utf-8")
            gdbus.chmod(0o700)
            service = (ROOT / "shell/core/PowerProfilesService.qml").read_text(encoding="utf-8")
            self.assertIn("/usr/bin/busctl", service)
            for mode in modes:
                script = root / f"busctl-{mode}"
                script.write_text(r'''#!/usr/bin/python3
import json
from pathlib import Path
import sys
me = Path(__file__)
mode = me.name.split("-", 1)[1]
state = me.with_name(me.name + ".state")
args = sys.argv[1:]
with (Path(LOG_DIR) / (mode + ".calls")).open("a", encoding="utf-8") as log:
    log.write(json.dumps(args) + "\n")
initial = {"live": "power-saver", "unknown": "unknown"}.get(mode, "balanced")
active = state.read_text() if state.exists() else initial
if mode == "down":
    sys.exit(1)
if args[1] == "get-property":
    names = ["power-saver", "balanced"] + (["performance"] if mode == "ok" else [])
    print(f's "{active}"')
    print(f"aa{{sv}} {len(names)} " + " ".join(f'1 "Profile" s "{name}"' for name in names))
elif args[1] != "set-property" or mode == "refuse":
    sys.exit(1)
elif mode != "ignore":
    state.write_text(args[-1])
'''.replace("LOG_DIR", repr(str(self.root))), encoding="utf-8")
                script.chmod(0o700)
                copy = service.replace("/usr/bin/powerprofilesctl", str(root / "missing-powerprofilesctl"))
                copy = copy.replace("/usr/bin/busctl", str(script))
                copy = copy.replace("/usr/bin/gdbus", str(root / f"gdbus-{mode}"))
                (mock / f"{mode.title()}Service.qml").write_text(copy, encoding="utf-8")

        # No system bus, so this machine is never touched.
        with patch.dict(os.environ, {"DBUS_SYSTEM_BUS_ADDRESS": "unix:path=/nonexistent/bus"}):
            output = self.run_qml('''
import QtQuick
import Quickshell
import Quickshell.Io
import "mock" as Mock

ShellRoot {
    id: root
    Mock.OkService { id: ok }
    Mock.DownService { id: down }
    Mock.RefuseService { id: refuse }
    Mock.IgnoreService { id: ignore }
    Mock.ExternalService { id: external }
    Mock.LiveService { id: live }
    Mock.IdleService { id: idle }
    Mock.UnknownService { id: unmapped }
    property int phase: 0
    property var read: null
    property var results: null
    function state(service) {
        return {available: service.available, active: service.activeProfile,
            message: service.messageKey,
            offered: service.profiles.filter(item => item.available).map(item => item.id)};
    }
    function settled() {
        return [ok, down, refuse, ignore, external, live, unmapped].every(service => !service.busy)
            && [ok, refuse, ignore, external, live, unmapped].every(service => service.available);
    }
    Timer {
        interval: 60
        repeat: true
        running: true
        onTriggered: {
            if (root.phase === 0) {
                for (const service of [ok, down, refuse, ignore, external, live, unmapped])
                    service.refresh(true);
                external.watch();
                root.phase = 1;
            } else if (root.phase === 1 && root.settled()) {
                root.read = {ok: root.state(ok), down: root.state(down), live: root.state(live),
                    idle: root.state(idle), unknown: root.state(unmapped)};
                root.results = {ok: ok.setProfile("power-saver"), down: down.setProfile("power-saver"),
                    refuse: refuse.setProfile("power-saver"), ignore: ignore.setProfile("power-saver"),
                    unknown: unmapped.setProfile("power-saver")};
                root.phase = 2;
            } else if (root.phase === 2 && root.settled() && external.activeProfile === "power-saver") {
                console.log("RESULT " + JSON.stringify({read: root.read, results: root.results,
                    ok: root.state(ok), refuse: root.state(refuse), ignore: root.state(ignore),
                    external: root.state(external), unknown: root.state(unmapped)}));
                Qt.quit();
            }
        }
    }
    Timer { interval: 10000; running: true; onTriggered: Qt.quit() }
}
''', prepare)
        payload = next(line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line)
        data = json.loads(payload)
        both = ["power-saver", "balanced"]
        self.assertEqual(data["read"]["ok"], {"available": True, "active": "balanced", "message": "",
                                              "offered": both + ["performance"]})
        # Declared or not, a service that does not answer is not shown as balanced and available.
        unavailable = {"available": False, "active": "", "message": "", "offered": []}
        self.assertEqual(data["read"]["down"], unavailable)
        self.assertEqual(data["read"]["idle"], unavailable)
        self.assertEqual(data["read"]["live"]["active"], "power-saver")
        self.assertEqual(data["results"], {"ok": True, "down": False, "refuse": True, "ignore": True,
                                           "unknown": True})
        # An answer outside the three modes leaves none marked, and one can still be chosen.
        self.assertEqual(data["read"]["unknown"], {"available": True, "active": "", "message": "",
                                                   "offered": both})
        self.assertEqual((data["unknown"]["active"], data["unknown"]["message"]), ("power-saver", ""))
        self.assertEqual((data["ok"]["active"], data["ok"]["message"]), ("power-saver", ""))
        for name in ("refuse", "ignore"):
            self.assertEqual((data[name]["active"], data[name]["message"]),
                             ("balanced", "battery.profile_failed"), name)
        self.assertEqual(data["external"]["active"], "power-saver")
        # Nothing is asked of the bus until the panel refreshes; a change is read back.
        self.assertFalse((self.root / "idle.calls").exists())
        calls = [json.loads(line) for line in (self.root / "ok.calls").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([call[1] for call in calls], ["get-property", "set-property", "get-property"])
        self.assertEqual(calls[1][-3:], ["ActiveProfile", "s", "power-saver"])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_qml_open_panel_follows_reported_modes_and_stops_listening_on_close(self):
        def prepare(root):
            mock = root / "mock"
            mock.mkdir()
            for name in ("LocalRunner.qml", "HardwareModel.js"):
                (mock / name).symlink_to(ROOT / "shell/core" / name)
            busctl = root / "busctl"
            busctl.write_text('''#!/usr/bin/python3
from pathlib import Path
state = Path(__file__).with_name("active")
print('s "%s"' % (state.read_text() if state.exists() else "balanced"))
print('aa{sv} 2 1 "Profile" s "power-saver" 1 "Profile" s "balanced"')
''', encoding="utf-8")
            # Changes the mode to one outside the three and back, announcing each change.
            gdbus = root / "gdbus"
            gdbus.write_text('''#!/usr/bin/python3
import json
from pathlib import Path
import sys
import time
me = Path(__file__)
(Path(OUT) / "gdbus.args").write_text(json.dumps(sys.argv[1:]))
print("The name org.freedesktop.UPower.PowerProfiles is owned by :1.7", flush=True)
for value in ("unknown", "balanced"):
    time.sleep(0.8)
    me.with_name("active").write_text(value)
    print("/org/freedesktop/UPower/PowerProfiles: org.freedesktop.DBus.Properties.PropertiesChanged "
          "(changed)", flush=True)
# A sign of life, to see that closing the panel ends this process.
for _ in range(300):
    with (Path(OUT) / "gdbus.alive").open("a") as alive:
        alive.write(".")
    time.sleep(0.1)
'''.replace("OUT", repr(str(self.root))), encoding="utf-8")
            for script in (busctl, gdbus):
                script.chmod(0o700)
            service = (ROOT / "shell/core/PowerProfilesService.qml").read_text(encoding="utf-8")
            (mock / "PowerProfilesService.qml").write_text(
                service.replace("/usr/bin/powerprofilesctl", str(root / "missing-powerprofilesctl"))
                .replace("/usr/bin/busctl", str(busctl)).replace("/usr/bin/gdbus", str(gdbus)),
                encoding="utf-8")

        with patch.dict(os.environ, {"DBUS_SYSTEM_BUS_ADDRESS": "unix:path=/nonexistent/bus"}):
            output = self.run_qml('''
import QtQuick
import Quickshell
import Quickshell.Io
import qs.modules.battery as Battery
import "mock" as Mock

ShellRoot {
    id: root
    property var seen: []
    property string alive: ""
    Mock.PowerProfilesService { id: ppd }
    FileView { id: beat; path: OUTPUT + "/gdbus.alive"; printErrors: false; blockLoading: true }
    Loader {
        id: host
        sourceComponent: Battery.Panel {
            settings: ({})
            screen: null
            services: ({battery: null, powerProfiles: ppd, settingsWriter: null})
        }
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
        id: watch
        interval: 40
        repeat: true
        running: true
        onTriggered: {
            if (!host.item || !ppd.available || ppd.busy)
                return;
            const marked = ["power-saver", "balanced", "performance"]
                .filter(id => root.find(host.item, "profile-" + id).highlighted).join();
            if (root.seen.length === 0 || root.seen[root.seen.length - 1] !== marked)
                root.seen = root.seen.concat([marked]);
            if (root.seen.length === 3) {
                stop();
                host.active = false;
                finish.start();
            }
        }
    }
    Timer {
        id: finish
        interval: 600
        onTriggered: {
            beat.reload();
            root.alive = beat.text();
            later.start();
        }
    }
    Timer {
        id: later
        interval: 500
        onTriggered: {
            beat.reload();
            console.log("RESULT " + JSON.stringify({seen: root.seen, watchers: ppd.watchers,
                before: root.alive.length, after: beat.text().length}));
            Qt.quit();
        }
    }
    Timer { interval: 6000; running: true; onTriggered: { watch.stop(); finish.start(); } }
}
'''.replace("OUTPUT", json.dumps(str(self.root))), prepare)
        data = json.loads(next(line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line))
        self.assertEqual(data["seen"], ["balanced", "", "balanced"])
        # Closing the panel ends the listener.
        self.assertEqual(data["watchers"], 0)
        self.assertGreater(data["before"], 0)
        self.assertEqual(data["before"], data["after"])
        self.assertEqual(json.loads((self.root / "gdbus.args").read_text(encoding="utf-8")), [
            "monitor", "--system", "--dest", "org.freedesktop.UPower.PowerProfiles",
            "--object-path", "/org/freedesktop/UPower/PowerProfiles"])


if __name__ == "__main__":
    unittest.main()
