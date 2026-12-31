"""Panel Ajustes: lectura/guardado por swayshellctl, validación de color, i18n y tema."""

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
from typing import ClassVar
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

SETTINGS = ROOT / "shell/modules/settings"
CLI = runpy.run_path(str(ROOT / "bin/swayshellctl"))
GLOBALS = CLI["publish"].__globals__
ConfigError = CLI["ConfigError"]
change_appearance = CLI["change_appearance"]
change_screen_off = CLI["change_screen_off"]
validate_config = CLI["validate_config"]
from swayshell.config import remove_module_references, screen_off_minutes
from swayshell.i18n import catalog


class SettingsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.env = {"XDG_STATE_HOME": str(self.root / "state"), "XDG_CONFIG_HOME": str(self.root / "config")}

    def run_cli(self, *args, refresh=None):
        output, self.err = StringIO(), StringIO()
        # Package probes depend on the host and would share the color-refresh subprocess mock.
        with patch.dict(os.environ, self.env, clear=True), patch("sys.argv", ["swayshellctl", *args]), \
                patch.dict(GLOBALS, service_active=lambda: False, revision=lambda *a: None,
                           package_installed=lambda _: False), \
                patch("subprocess.run", side_effect=refresh, return_value=subprocess.CompletedProcess([], 0)) as runner, \
                redirect_stdout(output), redirect_stderr(self.err):
            try:
                code = CLI["main"]()
            except (ConfigError, SystemExit) as error:
                self.err.write(str(error))
                code = error.code if isinstance(error, SystemExit) and error.code else 1
        self.refresh_calls = runner.call_args_list
        return code, output.getvalue()

    def config(self):
        return json.loads((self.root / "config/swayshell/config.json").read_text())

    def test_list_settings_reads_bar_theme_and_all_modules(self):
        code, out = self.run_cli("list", "--settings")
        data = json.loads(out)
        self.assertEqual(code, 0)
        self.assertTrue({"bar", "themeSource", "themeName", "themes", "modules"} <= data.keys())
        self.assertEqual(data["themeName"], "retro-terminal")
        self.assertTrue({"retro-terminal", "cielo"} <= set(data["themes"]))
        ids = {row["id"] for row in data["modules"]}
        self.assertIn("clock", ids)
        self.assertFalse({"about", "settings"} & ids)

    def test_bar_section_lists_set_groups_and_positions(self):
        path = self.root / "config/swayshell/config.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"bar": {"style": "gotas", "groups": [], "left": [["startmenu", "workspaces"]],
                                          "center": [["clock"]], "right": []}}))
        code, output = self.run_cli("list", "--settings")
        self.assertEqual(code, 0, self.err.getvalue())
        layout = json.loads(output)["barLayout"]
        self.assertEqual(layout["left"], [["startmenu", "workspaces"], ["systemmenu"], ["tasks"]])
        self.assertEqual(layout["center"], [["clock"]])

    def bar_layout(self):
        code, output = self.run_cli("list", "--settings")
        self.assertEqual(code, 0, self.err.getvalue())
        return json.loads(output)["barLayout"]

    def save_bar_layout(self, before, after):
        return self.run_cli("bar-layout", json.dumps(before), json.dumps(after))[0]

    def test_bar_layout_moves_groups_and_restores(self):
        self.assertEqual(self.run_cli("appearance", "style", "gotas")[0], 0)
        before = self.bar_layout()
        state = self.root / "state/swayshell/resolved.json"
        initial_runtime = json.loads(state.read_text())["layout"]
        after = json.loads(json.dumps(before))
        after["left"] = [["startmenu"], ["systemmenu"], ["tasks"]]
        after["center"] = [["brightness"], ["nightlight"], ["clock", "workspaces"]]

        self.assertEqual(self.save_bar_layout(before, after), 0, self.err.getvalue())
        self.assertEqual(self.bar_layout(), after)
        self.assertEqual(json.loads(state.read_text())["layout"]["center"],
                         [["brightness"], ["nightlight"], ["clock", "workspaces"]])
        self.assertEqual(self.save_bar_layout(after, before), 0, self.err.getvalue())
        self.assertEqual(self.bar_layout(), before)
        self.assertEqual(json.loads(state.read_text())["layout"], initial_runtime)

    def test_invalid_or_stale_bar_layout_preserves_config_and_runtime(self):
        self.assertEqual(self.run_cli("appearance", "style", "gotas")[0], 0)
        previous = self.bar_layout()
        config = self.root / "config/swayshell/config.json"
        state = self.root / "state/swayshell/resolved.json"
        originals = config.read_bytes(), state.read_bytes()
        invalid_left_sections = [[], [[]], [["startmenu"], ["startmenu"]], [["unknown"]],
                                 [[{"id": "startmenu"}]], ["startmenu"]]
        for left in invalid_left_sections:
            with self.subTest(left=left):
                self.assertNotEqual(self.save_bar_layout(previous, {**previous, "left": left}), 0)
                self.assertEqual((config.read_bytes(), state.read_bytes()), originals)
        stale = {**previous, "left": [["startmenu", "workspaces"]]}
        self.assertNotEqual(self.save_bar_layout(stale, previous), 0)
        self.assertEqual((config.read_bytes(), state.read_bytes()), originals)

    def eleven(self, operation):
        return self.run_cli("eleven-layout", operation)[0]

    def write_config(self, data):
        path = self.root / "config/swayshell/config.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))

    def settings_data(self):
        code, output = self.run_cli("list", "--settings")
        self.assertEqual(code, 0, self.err.getvalue())
        return json.loads(output)

    def enabled_modules(self):
        return {row["id"]: row["enabled"] for row in self.settings_data()["modules"]}

    # The quicksettings panel already shows these as tiles, so the layouts turn the loose modules off.
    tiles_off = dict.fromkeys(("bluetooth", "nightlight", "audio"), False)

    def test_eleven_layout_places_the_bar_and_keeps_every_module(self):
        self.write_config({"version": 1, "bar": {"style": "gotas", "position": "left", "margin": 6, "height": 30,
                                                 "accent": "blue", "groups": [["cpu", "memory", "clock"]]},
                           "modules": {"gpu": {"enabled": False}}})
        before, enabled = self.bar_layout(), self.enabled_modules()

        self.assertEqual(self.eleven("apply"), 0, self.err.getvalue())

        self.assertEqual(self.config()["bar"], {
            "style": "gotas", "position": "bottom", "margin": 0, "height": 30, "accent": "blue",
            "background": {"mode": "auto", "color": "auto"}})
        after = self.bar_layout()
        self.assertEqual(after, self.islands(
            left="cpu memory gpu temperature workspaces systemmenu", center="startmenu tasks",
            right="vpn bluetooth nightlight display keyboard brightness audio network battery tray quicksettings clock power"))

        def members(layout):
            return sorted(key for islands in layout.values() for island in islands for key in island)

        self.assertEqual(members(after), members(before))
        self.assertEqual(self.enabled_modules(),
                         {**enabled, **self.tiles_off, "tasks": True, "quicksettings": True, "tray": True})

    def islands(self, **sections):
        """A bar layout with one island per module, as a preset places the ones it knows."""
        return {section: [[key] for key in sections.get(section.replace("-", "_"), "").split()]
                for section in ("left", "center-left", "center", "center-right", "right")}

    def test_layouts_keep_user_modules_and_their_islands_next_to_the_center(self):
        for module_id in ("extra", "other"):
            directory = self.root / "config/swayshell/modules" / module_id
            directory.mkdir(parents=True)
            (directory / "Widget.qml").write_text("import QtQuick\nItem {}\n")
            (directory / "module.json").write_text(json.dumps({
                "schema": 1, "id": module_id, "name": module_id, "widget": "Widget.qml", "network": False,
                "defaultEnabled": False, "defaultSection": "center", "settings": {}}))
        original = {"version": 1, "layout": {"left": [["extra", "clock", "other"]]}}
        for operation, section, position in ((self.eleven, "left", -1), (self.crystal, "right", 0)):
            with self.subTest(section=section):
                self.write_config(original)
                self.assertEqual(operation("apply"), 0, self.err.getvalue())
                after = self.bar_layout()
                self.assertEqual(after[section][position], ["extra", "other"])
                members = [key for islands in after.values() for island in islands for key in island]
                self.assertEqual(len(members), len(set(members)))
                self.assertIn("clock", members)
                self.assertEqual(operation("undo"), 0, self.err.getvalue())
                self.assertEqual(self.config(), original)

    def test_layout_presets_order_every_built_in_module_once(self):
        retired = {"about", "settings"}  # shipped as panels, never placed on the bar
        built_in = sorted({path.parent.name for path in (ROOT / "shell/modules").glob("*/module.json")} - retired)
        for name, preset in GLOBALS["ARRANGEMENTS"].items():
            with self.subTest(preset=name):
                self.assertEqual(sorted(key for ids in preset.order.values() for key in ids), built_in)

    def test_eleven_layout_undo_restores_the_previous_keys(self):
        cases = {
            "no config": None,
            "layout": {"version": 1, "layout": {"left": [["startmenu", "workspaces"]], "right": [["clock"]]},
                       "bar": {"position": "right", "background": {"mode": "glass", "color": "auto"}},
                       "modules": {"quicksettings": {"enabled": True}}},
            "legacy": {"version": 1, "bar": {"left": [["startmenu", "workspaces"]], "center": [["clock"]],
                                             "right": [], "groups": [["startmenu", "workspaces"]], "margin": 8},
                       "modules": {"cpu": {"enabled": True, "section": "left", "order": 3},
                                   "tasks": {"enabled": False}}},
            "tray already on": {"version": 1, "modules": {"tray": {"enabled": True}}},
        }
        config = self.root / "config/swayshell/config.json"
        for name, original in cases.items():
            with self.subTest(case=name):
                if original is None:
                    config.unlink(missing_ok=True)
                else:
                    self.write_config(original)
                before, enabled = self.bar_layout(), self.enabled_modules()
                self.assertEqual(self.eleven("apply"), 0, self.err.getvalue())
                self.assertNotEqual(self.bar_layout(), before)
                self.assertEqual(self.eleven("undo"), 0, self.err.getvalue())
                self.assertEqual(self.bar_layout(), before)
                self.assertEqual(self.enabled_modules(), enabled)
                if original is not None:
                    self.assertEqual(self.config(), original)

    def test_the_clock_format_is_saved_and_listed(self):
        self.write_config({"version": 1})
        for value, expected in ((None, False), ("true", True), ("false", False)):
            if value is not None:
                code, output = self.run_cli("apply", "--setting", "clock", "use-12-hour", value)
                self.assertEqual(code, 0, output)
            code, output = self.run_cli("list", "--settings")
            self.assertEqual(code, 0, output)
            self.assertIs(json.loads(output)["twelveHourClock"], expected)

    def test_eleven_layout_undo_keeps_later_theme_settings_and_modules(self):
        self.write_config({"version": 1})
        self.assertEqual(self.eleven("apply"), 0, self.err.getvalue())
        self.choose_theme("cielo", "--keep-layout")
        self.assertEqual(self.run_cli("apply", "--setting", "clock", "show-date", "true",
                                      "--enable", "gpu")[0], 0, self.err.getvalue())

        self.assertEqual(self.eleven("undo"), 0, self.err.getvalue())

        saved = self.config()
        self.assertEqual(saved["theme"]["name"], "cielo")
        self.assertEqual(saved["modules"], {"clock": {"settings": {"show-date": True}}, "gpu": {"enabled": True}})
        self.assertNotIn("position", saved.get("bar", {}))

    def test_eleven_layout_tiles_migrates_an_arrangement_applied_before_them(self):
        original = {"version": 1, "modules": {key: {"enabled": True} for key in self.tiles_off}}
        self.write_config(original)
        self.assertEqual(self.eleven("apply"), 0, self.err.getvalue())
        # What an older apply left: the tiles untouched, and a copy that does not know them.
        copy = self.root / "state/swayshell/eleven-layout.json"
        config_path = self.root / "config/swayshell/config.json"
        config = self.config()
        for key in self.tiles_off:
            config["modules"][key] = {"enabled": True}
        config_path.write_text(json.dumps(config))
        saved = json.loads(copy.read_text())
        for key in ("network", "bluetooth", "nightlight", "audio"):
            saved["modules"].pop(key, None)
        copy.write_text(json.dumps(saved))
        layout, enabled = self.bar_layout(), self.enabled_modules()
        self.assertTrue(all(enabled[key] for key in self.tiles_off))

        self.assertEqual(self.eleven("tiles"), 0, self.err.getvalue())

        self.assertEqual(self.bar_layout(), layout)
        self.assertEqual(self.enabled_modules(), {**enabled, **self.tiles_off})
        migrated = self.config()
        self.assertEqual({key: value for key, value in migrated.items() if key != "modules"},
                         {key: value for key, value in config.items() if key != "modules"})
        self.assertEqual({key: value for key, value in migrated["modules"].items() if key not in self.tiles_off},
                         {key: value for key, value in config["modules"].items() if key not in self.tiles_off})
        # Running it again changes nothing, and the old switch of a tile is kept for the undo.
        again = config_path.read_bytes()
        self.assertEqual(self.eleven("tiles"), 0, self.err.getvalue())
        self.assertEqual(config_path.read_bytes(), again)
        self.assertEqual(json.loads(copy.read_text())["modules"].get("audio"), {"enabled": True})
        self.assertEqual(self.eleven("undo"), 0, self.err.getvalue())
        self.assertEqual(self.config(), original)

    def forget_tile_switches(self, copy, **switches):
        """Leave an arrangement as an older apply did: the tiles untouched in the config, unknown to the copy."""
        saved = json.loads(copy.read_text())
        for key in self.tiles_off:
            saved["modules"].pop(key, None)
        copy.write_text(json.dumps(saved))
        config = self.config()
        for key in self.tiles_off:
            config["modules"].pop(key, None)
        config["modules"].update({key: {"enabled": value} for key, value in switches.items()})
        self.write_config(config)

    def test_layout_leaves_network_on_and_marks_a_copy_that_only_places_it(self):
        original = {"version": 1, "modules": {"network": {"enabled": True, "section": "left", "order": 2}}}
        for layout in ("eleven-layout", "crystal-layout"):
            with self.subTest(layout=layout):
                shutil.rmtree(self.root / "state", ignore_errors=True)
                self.write_config(original)
                self.assertEqual(self.run_cli(layout, "apply")[0], 0, self.err.getvalue())
                copy = self.root / f"state/swayshell/{layout}.json"
                saved = json.loads(copy.read_text())
                self.assertIs(saved["networkKept"], True)
                self.assertEqual(saved["modules"]["network"], {"section": "left", "order": 2})
                self.assertTrue(self.enabled_modules()["network"])
                # The user turns it off afterwards: that switch is theirs, `undo` leaves it.
                self.assertEqual(self.run_cli("disable", "network")[0], 0, self.err.getvalue())
                self.assertEqual(self.run_cli(layout, "undo")[0], 0, self.err.getvalue())
                self.assertEqual(self.config()["modules"]["network"],
                                 {"enabled": False, "section": "left", "order": 2})

    def test_layout_undo_of_an_older_copy_returns_the_network_switch(self):
        # Older versions turned network off with the tiles; their copy has no `networkKept`.
        for before in ({"enabled": True}, {}):
            for layout in ("eleven-layout", "crystal-layout"):
                with self.subTest(layout=layout, before=before):
                    shutil.rmtree(self.root / "state", ignore_errors=True)
                    original = {"version": 1, "modules": {"audio": {"enabled": True}}}
                    if before:
                        original["modules"]["network"] = before
                    self.write_config(original)
                    self.assertEqual(self.run_cli(layout, "apply")[0], 0, self.err.getvalue())
                    copy = self.root / f"state/swayshell/{layout}.json"
                    saved = json.loads(copy.read_text())
                    saved["modules"]["network"] = dict(before)
                    copy.write_text(json.dumps(saved))
                    self.assertEqual(self.run_cli("disable", "network")[0], 0, self.err.getvalue())

                    self.assertEqual(self.run_cli(layout, "undo")[0], 0, self.err.getvalue())

                    self.assertEqual(self.config(), original)

    def test_layout_undo_returns_an_explicit_false_and_a_missing_switch_of_the_tiles(self):
        original = {"version": 1, "modules": {"network": {"enabled": True}, "audio": {"enabled": True},
                                              "bluetooth": {"enabled": False}}}
        for layout in ("eleven-layout", "crystal-layout"):
            with self.subTest(layout=layout):
                shutil.rmtree(self.root / "state", ignore_errors=True)
                self.write_config(original)
                self.assertEqual(self.run_cli(layout, "apply")[0], 0, self.err.getvalue())
                copy = self.root / f"state/swayshell/{layout}.json"
                modules = json.loads(copy.read_text())["modules"]
                self.assertEqual(modules, {"bluetooth": {"enabled": False}, "nightlight": {},
                                           "audio": {"enabled": True}})
                self.assertTrue(self.enabled_modules()["network"])
                self.assertEqual(self.run_cli(layout, "undo")[0], 0, self.err.getvalue())
                self.assertEqual(self.config(), original)

    def test_layout_tiles_keeps_the_original_switch_of_each_tile_for_the_undo(self):
        for layout in ("eleven-layout", "crystal-layout"):
            with self.subTest(layout=layout):
                shutil.rmtree(self.root / "state", ignore_errors=True)
                original = {"version": 1, "modules": {"network": {"enabled": False}, "audio": {"enabled": True}}}
                self.write_config(original)
                self.assertEqual(self.run_cli(layout, "apply")[0], 0, self.err.getvalue())
                copy = self.root / f"state/swayshell/{layout}.json"
                self.forget_tile_switches(copy, network=False, audio=True)

                self.assertEqual(self.run_cli(layout, "tiles")[0], 0, self.err.getvalue())

                modules = json.loads(copy.read_text())["modules"]
                self.assertEqual(modules, {"bluetooth": {}, "nightlight": {}, "audio": {"enabled": True}})
                # The user turns one back on and runs it again: the `false` it wrote on bluetooth and
                # nightlight is its own, not an original switch.
                self.assertEqual(self.run_cli("enable", "audio")[0], 0, self.err.getvalue())
                self.assertEqual(self.run_cli(layout, "tiles")[0], 0, self.err.getvalue())
                self.assertEqual(json.loads(copy.read_text())["modules"],
                                 {"bluetooth": {}, "nightlight": {}, "audio": {"enabled": True}})
                self.assertEqual(self.run_cli(layout, "undo")[0], 0, self.err.getvalue())
                self.assertEqual(self.config(), original)

    def test_tiles_snapshot_does_not_take_a_false_for_the_original_when_the_copy_has_no_switch(self):
        # The copy names the tile with only section and order: it does not say whether the tile had a
        # switch, so a `false` in raw may be one an earlier run of `tiles` wrote and is not remembered.
        tiles_snapshot = CLI["tiles_snapshot"]
        saved = {"version": 1, "modules": {"network": {"section": "right", "order": 3},
                                           "bluetooth": {"section": "left", "order": 1}}}
        result = tiles_snapshot(saved, {"modules": {"network": {"enabled": False}, "bluetooth": {"enabled": True}}})

        self.assertEqual(result["modules"]["network"], {"section": "right", "order": 3})
        # A `true` cannot be that run's own: it is the user's switch and it is remembered.
        self.assertEqual(result["modules"]["bluetooth"], {"section": "left", "order": 1, "enabled": True})
        # The copy given is not changed in place.
        self.assertEqual(saved["modules"]["bluetooth"], {"section": "left", "order": 1})

    def test_tiles_snapshot_leaves_the_empty_entry_alone_even_when_raw_has_a_switch_on(self):
        # The empty entry says the tile had no switch. Later the user turns it on: that `true` is theirs
        # now, not the tile's original, and the copy still says "no switch" so `undo` removes it.
        tiles_snapshot = CLI["tiles_snapshot"]
        saved = {"version": 1, "modules": {"audio": {}, "nightlight": {}, "network": {"enabled": False}}}
        raw = {"modules": {"audio": {"enabled": True}, "nightlight": {"enabled": False},
                           "network": {"enabled": True}}}
        result = tiles_snapshot(saved, raw)

        self.assertEqual(result["modules"]["audio"], {})
        self.assertEqual(result["modules"]["nightlight"], {})
        # A copy that already has the switch keeps it too.
        self.assertEqual(result["modules"]["network"], {"enabled": False})
        # What no entry knows is completed: its switch, or an empty entry when it had none.
        result = tiles_snapshot({"version": 1, "modules": {}},
                                {"modules": {"bluetooth": {"enabled": False}, "audio": {"enabled": True}}})
        self.assertEqual(result["modules"], {"bluetooth": {"enabled": False}, "audio": {"enabled": True},
                                             "nightlight": {}})

    def test_layout_tiles_keeps_a_tile_without_switch_empty_after_the_user_turns_it_on(self):
        for layout in ("eleven-layout", "crystal-layout"):
            with self.subTest(layout=layout):
                shutil.rmtree(self.root / "state", ignore_errors=True)
                original = {"version": 1, "modules": {"network": {"enabled": False}}}
                self.write_config(original)
                self.assertEqual(self.run_cli(layout, "apply")[0], 0, self.err.getvalue())
                copy = self.root / f"state/swayshell/{layout}.json"
                self.forget_tile_switches(copy, network=False)
                self.assertEqual(self.run_cli(layout, "tiles")[0], 0, self.err.getvalue())

                # Bluetooth had no switch; `tiles` turned it off; the user turns it on and runs `tiles` again.
                self.assertEqual(self.run_cli("enable", "bluetooth")[0], 0, self.err.getvalue())
                self.assertEqual(self.run_cli(layout, "tiles")[0], 0, self.err.getvalue())

                self.assertEqual(json.loads(copy.read_text())["modules"].get("bluetooth"), {})
                self.assertEqual(self.run_cli(layout, "undo")[0], 0, self.err.getvalue())
                self.assertEqual(self.config(), original)

    def test_layout_tiles_completes_the_copy_even_when_the_tiles_are_already_off(self):
        original = {"version": 1, "modules": {key: {"enabled": False} for key in self.tiles_off}}
        for layout in ("eleven-layout", "crystal-layout"):
            with self.subTest(layout=layout):
                shutil.rmtree(self.root / "state", ignore_errors=True)
                self.write_config(original)
                self.assertEqual(self.run_cli(layout, "apply")[0], 0, self.err.getvalue())
                copy = self.root / f"state/swayshell/{layout}.json"
                self.forget_tile_switches(copy, **self.tiles_off)
                config = self.config()

                self.assertEqual(self.run_cli(layout, "tiles")[0], 0, self.err.getvalue())

                self.assertEqual(self.config(), config)
                modules = json.loads(copy.read_text())["modules"]
                self.assertEqual({key: modules.get(key) for key in self.tiles_off},
                                 {key: {"enabled": False} for key in self.tiles_off})
                self.assertEqual(self.run_cli(layout, "undo")[0], 0, self.err.getvalue())
                self.assertEqual(self.config(), original)

    def stale_tile_switches(self, copy):
        """Add to an undo copy the old switch of battery and brightness, as an unpublished version saved it."""
        saved = json.loads(copy.read_text())
        saved["modules"]["battery"] = {"enabled": True}
        saved["modules"]["brightness"] = {"enabled": True}
        copy.write_text(json.dumps(saved))

    def test_layout_undo_ignores_switches_of_modules_that_are_no_longer_tiles(self):
        original = {"version": 1, "modules": {key: {"enabled": True} for key in self.tiles_off}}
        for layout in ("eleven-layout", "crystal-layout"):
            with self.subTest(layout=layout):
                self.write_config(original)
                self.assertEqual(self.run_cli(layout, "apply")[0], 0, self.err.getvalue())
                copy = self.root / f"state/swayshell/{layout}.json"
                self.stale_tile_switches(copy)
                self.assertEqual(self.run_cli(layout, "undo")[0], 0, self.err.getvalue())
                self.assertEqual(self.config(), original)
                self.assertFalse(copy.exists())

    def test_layout_undo_turns_back_on_retired_tiles_the_copy_had_on_and_the_config_left_off(self):
        original = {"version": 1, "modules": {key: {"enabled": True} for key in self.tiles_off}}
        for layout in ("eleven-layout", "crystal-layout"):
            with self.subTest(layout=layout):
                self.write_config(original)
                self.assertEqual(self.run_cli(layout, "apply")[0], 0, self.err.getvalue())
                copy = self.root / f"state/swayshell/{layout}.json"
                self.stale_tile_switches(copy)
                # What the intermediate version left behind: both modules off for good.
                config = self.config()
                config["modules"].update({"battery": {"enabled": False}, "brightness": {"enabled": False}})
                self.write_config(config)

                self.assertEqual(self.run_cli(layout, "undo")[0], 0, self.err.getvalue())

                self.assertEqual(self.config(), {**original, "modules": {
                    **original["modules"], "battery": {"enabled": True}, "brightness": {"enabled": True}}})
                self.assertIn("battery, brightness", self.err.getvalue())
                self.assertFalse(copy.exists())

    def test_layout_undo_leaves_a_retired_tile_alone_when_the_copy_did_not_have_it_on(self):
        self.write_config({"version": 1})
        self.assertEqual(self.eleven("apply"), 0, self.err.getvalue())
        copy = self.root / "state/swayshell/eleven-layout.json"
        saved = json.loads(copy.read_text())
        saved["modules"]["battery"] = {"enabled": False}
        copy.write_text(json.dumps(saved))
        config = self.config()
        config["modules"]["battery"] = {"enabled": False}
        config["modules"]["brightness"] = {"enabled": False}
        self.write_config(config)

        self.assertEqual(self.eleven("undo"), 0, self.err.getvalue())

        self.assertEqual(self.config()["modules"], {"battery": {"enabled": False}, "brightness": {"enabled": False}})

    def test_eleven_layout_tiles_turns_back_on_retired_tiles_the_copy_had_on(self):
        self.write_config({"version": 1, "modules": {key: {"enabled": True} for key in self.tiles_off}})
        self.assertEqual(self.eleven("apply"), 0, self.err.getvalue())
        copy = self.root / "state/swayshell/eleven-layout.json"
        self.stale_tile_switches(copy)
        config = self.config()
        config["modules"].update({"battery": {"enabled": False}, "brightness": {"enabled": False}})
        self.write_config(config)

        self.assertEqual(self.eleven("tiles"), 0, self.err.getvalue())

        modules = self.config()["modules"]
        self.assertEqual(modules["battery"], {"enabled": True})
        self.assertEqual(modules["brightness"], {"enabled": True})
        self.assertIn("battery, brightness", self.err.getvalue())

    def layout_with_stale_tiles_off(self, layout):
        """Apply `layout` and leave its copy remembering battery and brightness on, with both off in the config.

        Returns the paths of the copy, the config and the published state, to compare after a failure.
        Starts from a clean state: a layout left applied by a previous subTest (Eleven stays on top of Crystal)
        would make this apply refuse to run."""
        shutil.rmtree(self.root / "state", ignore_errors=True)
        original = {"version": 1, "modules": {key: {"enabled": True} for key in self.tiles_off}}
        self.write_config(original)
        self.assertEqual(self.run_cli(layout, "apply")[0], 0, self.err.getvalue())
        copy = self.root / f"state/swayshell/{layout}.json"
        self.stale_tile_switches(copy)
        config = self.config()
        config["modules"].update({"battery": {"enabled": False}, "brightness": {"enabled": False}})
        self.write_config(config)
        return copy, self.root / "config/swayshell/config.json", self.root / "state/swayshell/resolved.json"

    def test_a_theme_change_reports_the_tiles_turned_back_on_once_it_is_published(self):
        # Changing the theme undoes the other layout, whose copy the intermediate version left stale.
        for layout, theme in (("crystal-layout", "eleven"), ("eleven-layout", "crystalshell")):
            with self.subTest(layout=layout, theme=theme):
                copy, _, _ = self.layout_with_stale_tiles_off(layout)
                self.choose_theme(theme)
                self.assertIn("battery, brightness", self.err.getvalue())
                self.assertFalse(copy.exists())
                modules = self.config()["modules"]
                self.assertEqual(modules["battery"], {"enabled": True})
                self.assertEqual(modules["brightness"], {"enabled": True})

    def test_a_theme_change_that_fails_to_publish_does_not_report_turned_back_on_tiles(self):
        def failing(*args, **kwargs):
            raise ConfigError("publish failed")

        for layout, theme in (("crystal-layout", "eleven"), ("eleven-layout", "crystalshell")):
            with self.subTest(layout=layout, theme=theme):
                copy, config, state = self.layout_with_stale_tiles_off(layout)
                originals = [path.read_bytes() for path in (copy, config, state)]
                # The tiles were already worked out and recorded when publishing stops: the message waits.
                with patch.dict(GLOBALS, publish=failing):
                    self.assertNotEqual(self.run_cli("appearance", "theme", theme)[0], 0)
                self.assertIn("publish failed", self.err.getvalue())
                self.assertNotIn("battery, brightness", self.err.getvalue())
                self.assertEqual([path.read_bytes() for path in (copy, config, state)], originals)

    def test_layout_tiles_reports_the_tiles_turned_back_on_only_when_it_is_published(self):
        def failing(*args, **kwargs):
            raise ConfigError("publish failed")

        for layout in ("eleven-layout", "crystal-layout"):
            with self.subTest(layout=layout):
                copy, config, state = self.layout_with_stale_tiles_off(layout)
                originals = [path.read_bytes() for path in (copy, config, state)]
                with patch.dict(GLOBALS, publish=failing):
                    self.assertNotEqual(self.run_cli(layout, "tiles")[0], 0)
                self.assertNotIn("battery, brightness", self.err.getvalue())
                self.assertEqual([path.read_bytes() for path in (copy, config, state)], originals)

                self.assertEqual(self.run_cli(layout, "tiles")[0], 0, self.err.getvalue())
                self.assertIn("battery, brightness", self.err.getvalue())
                self.assertEqual(self.config()["modules"]["battery"], {"enabled": True})

    def test_eleven_layout_tiles_drops_switches_of_modules_that_are_no_longer_tiles(self):
        original = {"version": 1, "modules": {key: {"enabled": True} for key in self.tiles_off}}
        self.write_config(original)
        self.assertEqual(self.eleven("apply"), 0, self.err.getvalue())
        copy = self.root / "state/swayshell/eleven-layout.json"
        self.stale_tile_switches(copy)
        # The tiles are on again, so this step has something to turn off and rewrites the copy.
        config = self.config()
        config["modules"].update({key: {"enabled": True} for key in self.tiles_off})
        self.write_config(config)
        self.assertEqual(self.eleven("tiles"), 0, self.err.getvalue())
        cleaned = json.loads(copy.read_text())["modules"]
        self.assertNotIn("battery", cleaned)
        self.assertNotIn("brightness", cleaned)
        self.assertEqual(self.eleven("undo"), 0, self.err.getvalue())
        self.assertEqual(self.config(), original)

    def test_layout_undo_still_rejects_an_enabled_switch_on_a_module_it_never_toggled(self):
        self.write_config({"version": 1})
        self.assertEqual(self.eleven("apply"), 0, self.err.getvalue())
        copy = self.root / "state/swayshell/eleven-layout.json"
        saved = json.loads(copy.read_text())
        saved["modules"]["cpu"] = {"enabled": True}
        copy.write_text(json.dumps(saved))
        self.assertNotEqual(self.eleven("undo"), 0)
        self.assertTrue(copy.exists())

    def test_layout_undo_rejects_a_network_marker_that_is_not_true(self):
        for marker in (False, 1, "true", None):
            with self.subTest(marker=marker):
                shutil.rmtree(self.root / "state", ignore_errors=True)
                self.write_config({"version": 1})
                self.assertEqual(self.eleven("apply"), 0, self.err.getvalue())
                copy = self.root / "state/swayshell/eleven-layout.json"
                saved = json.loads(copy.read_text())
                saved["networkKept"] = marker
                copy.write_text(json.dumps(saved))
                self.assertNotEqual(self.eleven("undo"), 0)
                self.assertTrue(copy.exists())

    def test_layout_tiles_needs_an_applied_arrangement_and_leaves_the_config_alone(self):
        self.write_config({"version": 1})
        config_path = self.root / "config/swayshell/config.json"
        before = config_path.read_bytes()
        for layout in ("eleven-layout", "crystal-layout"):
            with self.subTest(layout=layout):
                self.assertNotEqual(self.run_cli(layout, "tiles")[0], 0)
                self.assertEqual(config_path.read_bytes(), before)

    def test_layout_tiles_without_an_applied_arrangement_names_its_own_operation(self):
        self.write_config({"version": 1})
        for layout in ("eleven-layout", "crystal-layout"):
            with self.subTest(layout=layout):
                self.assertNotEqual(self.run_cli(layout, "tiles")[0], 0)
                self.assertIn("aplícala primero", self.err.getvalue())
                self.assertNotIn("disposición anterior", self.err.getvalue())
                # Undoing nothing keeps its own message.
                self.assertNotEqual(self.run_cli(layout, "undo")[0], 0)
                self.assertIn("no hay una disposición anterior que recuperar", self.err.getvalue())

    def test_layout_tiles_skips_a_tile_module_that_is_not_installed_as_apply_does(self):
        discover = GLOBALS["discover"]

        def without_bluetooth(*args, **kwargs):
            modules, errors = discover(*args, **kwargs)
            return {key: value for key, value in modules.items() if key != "bluetooth"}, errors

        for layout in ("eleven-layout", "crystal-layout"):
            with self.subTest(layout=layout), patch.dict(GLOBALS, discover=without_bluetooth):
                self.write_config({"version": 1})
                self.assertEqual(self.run_cli(layout, "apply")[0], 0, self.err.getvalue())
                self.assertNotIn("bluetooth", self.config().get("modules", {}))
                config = self.config()
                for key in ("network", "nightlight", "audio"):
                    config["modules"][key] = {"enabled": True}
                self.write_config(config)

                self.assertEqual(self.run_cli(layout, "tiles")[0], 0, self.err.getvalue())

                modules = self.config()["modules"]
                self.assertEqual({key: modules[key] for key in ("network", "nightlight", "audio")},
                                 {"network": {"enabled": True}, "nightlight": {"enabled": False},
                                  "audio": {"enabled": False}})
                self.assertNotIn("bluetooth", modules)
                # The next layout starts from no copy, as Crystal waits while Eleven's exists.
                (self.root / f"state/swayshell/{layout}.json").unlink()

    def discover_without(self, *ids, broken=False):
        """A `discover` that lacks `ids`: absent, or listed in errors as a module with a broken manifest."""
        discover = GLOBALS["discover"]

        def patched(*args, **kwargs):
            modules, errors = discover(*args, **kwargs)
            lost = {key: modules[key] for key in ids if key in modules}
            return ({key: value for key, value in modules.items() if key not in ids},
                    {**errors, **({key: "manifiesto roto" for key in lost} if broken else {})})

        return patched

    def test_layout_tiles_rejects_the_whole_run_when_a_retired_tile_module_is_absent(self):
        # A retired tile that comes back leaves its switch in the config, and `resolve` refuses a config that names
        # a module nobody discovered. So an absent module can never be skipped quietly: the run fails as a whole,
        # before anything is written (this is why the code that filtered "skipped" tiles was removed as unreachable).
        for layout in ("eleven-layout", "crystal-layout"):
            with self.subTest(layout=layout):
                copy, config, state = self.layout_with_stale_tiles_off(layout)
                originals = [path.read_bytes() for path in (copy, config, state)]

                with patch.dict(GLOBALS, discover=self.discover_without("battery")):
                    self.assertNotEqual(self.run_cli(layout, "tiles")[0], 0)
                self.assertIn("módulo desconocido: battery", self.err.getvalue())
                self.assertNotIn("módulos vueltos a activar", self.err.getvalue())
                self.assertNotIn("battery, brightness", self.err.getvalue())
                self.assertEqual([path.read_bytes() for path in (copy, config, state)], originals)

    def test_layout_tiles_does_not_drop_the_switch_of_a_retired_tile_whose_manifest_is_broken(self):
        for layout in ("eleven-layout", "crystal-layout"):
            with self.subTest(layout=layout):
                copy, config, state = self.layout_with_stale_tiles_off(layout)
                originals = [path.read_bytes() for path in (copy, config, state)]

                with patch.dict(GLOBALS, discover=self.discover_without("battery", broken=True)):
                    self.assertNotEqual(self.run_cli(layout, "tiles")[0], 0)
                self.assertIn("manifiesto roto", self.err.getvalue())
                self.assertNotIn("módulos vueltos a activar", self.err.getvalue())
                # Nothing was rewritten: the copy still remembers both switches for the next run or the undo.
                self.assertEqual([path.read_bytes() for path in (copy, config, state)], originals)

                self.assertEqual(self.run_cli(layout, "tiles")[0], 0, self.err.getvalue())
                self.assertIn("battery, brightness", self.err.getvalue())
                self.assertEqual(self.config()["modules"]["battery"], {"enabled": True})

    def test_layout_tiles_reports_only_the_retired_tiles_it_turned_back_on(self):
        for layout in ("eleven-layout", "crystal-layout"):
            with self.subTest(layout=layout):
                self.layout_with_stale_tiles_off(layout)
                # The copy remembers battery and brightness on, but battery is already on in the config
                # (a config that still names a module this install lacks is rejected as a whole, so the
                # case cannot be built with an absent module): only brightness is turned back on.
                config = self.config()
                config["modules"]["battery"] = {"enabled": True}
                self.write_config(config)
                self.assertEqual(self.run_cli(layout, "tiles")[0], 0, self.err.getvalue())
                self.assertIn("brightness", self.err.getvalue())
                self.assertNotIn("battery", self.err.getvalue())
                modules = self.config()["modules"]
                self.assertEqual(modules["brightness"], {"enabled": True})
                self.assertEqual(modules["battery"], {"enabled": True})

    def test_an_unknown_module_is_only_skipped_by_layout_tiles(self):
        # The optional toggles belong to `tiles`: anywhere else a module that is not there is an error.
        self.write_config({"version": 1})
        for module in ("battery", "network"):
            for action in ("enable", "disable"):
                for broken in (False, True):
                    with self.subTest(module=module, action=action, broken=broken), \
                            patch.dict(GLOBALS, discover=self.discover_without(module, broken=broken)):
                        self.assertNotEqual(self.run_cli(action, module)[0], 0)
                        self.assertIn(module, self.err.getvalue())
        self.assertEqual(self.config(), {"version": 1})

    def test_layout_undo_rejects_a_non_boolean_switch_of_a_retired_tile(self):
        original = {"version": 1, "modules": {key: {"enabled": True} for key in self.tiles_off}}
        for layout in ("eleven-layout", "crystal-layout"):
            for value in ("yes", 1, None, [], {}):
                with self.subTest(layout=layout, value=value):
                    shutil.rmtree(self.root / "state", ignore_errors=True)
                    copy = self.root / f"state/swayshell/{layout}.json"
                    self.write_config(original)
                    self.assertEqual(self.run_cli(layout, "apply")[0], 0, self.err.getvalue())
                    saved = json.loads(copy.read_text())
                    saved["modules"]["battery"] = {"enabled": value}
                    copy.write_text(json.dumps(saved))
                    config_path = self.root / "config/swayshell/config.json"
                    before = config_path.read_bytes()

                    # The validation rejects it, as for any other key a copy cannot hold; nothing is undone.
                    self.assertNotEqual(self.run_cli(layout, "undo")[0], 0)
                    self.assertIn("la copia de la disposición anterior no es válida", self.err.getvalue())
                    self.assertTrue(copy.exists())
                    self.assertEqual(config_path.read_bytes(), before)

    def test_eleven_layout_applied_twice_still_undoes_to_the_original(self):
        original = {"version": 1, "bar": {"position": "left"}}
        self.write_config(original)
        self.assertEqual(self.eleven("apply"), 0, self.err.getvalue())
        self.assertEqual(self.eleven("apply"), 0, self.err.getvalue())
        self.assertEqual(self.eleven("undo"), 0, self.err.getvalue())
        self.assertEqual(self.config(), original)

    def test_eleven_layout_undo_rejects_a_missing_or_invalid_copy(self):
        self.write_config({"version": 1})
        self.assertEqual(self.run_cli("apply")[0], 0, self.err.getvalue())
        config = self.root / "config/swayshell/config.json"
        state = self.root / "state/swayshell/resolved.json"
        copy = self.root / "state/swayshell/eleven-layout.json"
        originals = config.read_bytes(), state.read_bytes()
        target = self.root / "elsewhere.json"
        target.write_text(json.dumps({"version": 1, "modules": {}}))
        cases = (None, "{", "[]", '{"version": 2, "modules": {}}', '{"version": 1}',
                 '{"version": 1, "modules": {}, "theme": "cielo"}',
                 '{"version": 1, "modules": {"clock": {"settings": {}}}}',
                 '{"version": 1, "modules": {}, "bar": {"height": 40}}',
                 '{"version": 1, "modules": {}, "bar": {"position": "nowhere"}}', target)
        for content in cases:
            with self.subTest(content=content):
                copy.unlink(missing_ok=True)
                if content is target:
                    copy.symlink_to(target)
                elif content is not None:
                    copy.write_text(content)
                self.assertNotEqual(self.eleven("undo"), 0)
                self.assertTrue(self.err.getvalue())
                self.assertEqual((config.read_bytes(), state.read_bytes()), originals)

    def test_reapplying_over_an_older_arrangement_keeps_the_original_copy(self):
        copy = self.root / "state/swayshell/eleven-layout.json"
        config = self.root / "config/swayshell/config.json"
        self.write_config({"version": 1})
        self.assertEqual(self.eleven("apply"), 0, self.err.getvalue())
        original = copy.read_bytes()
        # An earlier version left the bar arranged differently, so applying changes it again.
        older = json.loads(config.read_text(encoding="utf-8"))
        older["bar"]["position"] = "top"
        self.write_config(older)
        self.assertEqual(self.eleven("apply"), 0, self.err.getvalue())
        self.assertEqual(copy.read_bytes(), original)

    def test_eleven_layout_keeps_the_right_copy_when_publishing_fails(self):
        copy = self.root / "state/swayshell/eleven-layout.json"
        self.write_config({"version": 1})

        def failing(*args, **kwargs):
            raise ConfigError("publish failed")

        with patch.dict(GLOBALS, publish=failing):
            self.assertNotEqual(self.eleven("apply"), 0)
        self.assertFalse(copy.exists())
        self.assertEqual(self.eleven("apply"), 0, self.err.getvalue())
        previous = copy.read_bytes()
        self.assertEqual(self.run_cli("appearance", "position", "top")[0], 0, self.err.getvalue())
        with patch.dict(GLOBALS, publish=failing):
            self.assertNotEqual(self.eleven("apply"), 0)
            self.assertEqual(copy.read_bytes(), previous)
            self.assertNotEqual(self.eleven("undo"), 0)
        self.assertEqual(copy.read_bytes(), previous)

    def test_eleven_layout_undo_handles_modules_removed_or_installed_later(self):
        def install(module_id):
            directory = self.root / "config/swayshell/modules" / module_id
            directory.mkdir(parents=True)
            (directory / "Widget.qml").write_text("import QtQuick\nItem {}\n")
            (directory / "module.json").write_text(json.dumps({
                "schema": 1, "id": module_id, "name": module_id, "widget": "Widget.qml", "network": False,
                "defaultEnabled": False, "defaultSection": "right", "settings": {}}))
            return directory

        gone = install("gone")
        self.write_config({"version": 1, "layout": {"left": [["startmenu", "gone"]]},
                           "bar": {"groups": [["gone", "workspaces"]]}, "modules": {"gone": {"order": 0}}})
        self.assertEqual(self.eleven("apply"), 0, self.err.getvalue())
        shutil.rmtree(gone)
        self.write_config(remove_module_references(self.config(), ["gone"]))
        install("later")

        self.assertEqual(self.eleven("undo"), 0, self.err.getvalue())

        saved = self.config()
        self.assertEqual(saved["layout"], {"left": [["startmenu"]]})
        self.assertEqual(saved["bar"]["groups"], [["workspaces"]])
        self.assertNotIn("gone", saved.get("modules", {}))
        self.assertIn(["later"], self.bar_layout()["right"])

    def test_eleven_layout_copy_is_private_and_reported(self):
        copy = self.root / "state/swayshell/eleven-layout.json"
        self.assertIs(self.settings_data()["elevenLayoutUndo"], False)
        self.assertEqual(self.eleven("apply"), 0, self.err.getvalue())
        self.assertEqual(copy.stat().st_mode & 0o777, 0o600)
        self.assertIs(self.settings_data()["elevenLayoutUndo"], True)
        self.assertEqual(self.eleven("undo"), 0, self.err.getvalue())
        self.assertFalse(copy.exists())
        self.assertIs(self.settings_data()["elevenLayoutUndo"], False)

    def choose_theme(self, name, *options):
        self.assertEqual(self.run_cli("appearance", "theme", name, *options)[0], 0, self.err.getvalue())

    def layout_copies(self):
        return sorted(path.name for path in (self.root / "state/swayshell").glob("*-layout.json"))

    def config_without_theme(self):
        saved = self.config()
        saved.pop("theme", None)
        return saved

    def test_choosing_a_theme_applies_its_layout(self):
        original = {"version": 1, "bar": {"position": "left", "margin": 6}}
        for theme, operation, copy in (("eleven", self.eleven, "eleven-layout.json"),
                                       ("crystalshell", self.crystal, "crystal-layout.json")):
            with self.subTest(theme=theme):
                self.write_config(original)
                self.assertEqual(operation("apply"), 0, self.err.getvalue())
                expected = self.config(), self.bar_layout()
                self.assertEqual(operation("undo"), 0, self.err.getvalue())

                self.choose_theme(theme)

                self.assertEqual((self.config_without_theme(), self.bar_layout()), expected)
                self.assertEqual(self.layout_copies(), [copy])
                self.assertEqual(operation("undo"), 0, self.err.getvalue())
                self.assertEqual(self.config_without_theme(), original)

    def test_switching_between_layout_themes_undoes_the_other_one_first(self):
        original = {"version": 1, "bar": {"position": "left"}, "dock": {"autohide": True}}
        self.write_config(original)
        self.choose_theme("eleven")
        eleven = self.bar_layout()

        self.choose_theme("crystalshell")
        self.assertEqual(self.layout_copies(), ["crystal-layout.json"])
        self.assertEqual(self.config()["bar"]["position"], "top")
        self.assertEqual(self.config()["dock"], {"autohide": True, "enabled": True, "position": "bottom"})
        self.assertIs(self.enabled_modules()["tasks"], False)

        self.choose_theme("eleven")
        self.assertEqual(self.layout_copies(), ["eleven-layout.json"])
        self.assertEqual(self.bar_layout(), eleven)
        self.assertEqual(self.config()["dock"], {"autohide": True})
        self.assertEqual(self.eleven("undo"), 0, self.err.getvalue())
        self.assertEqual(self.config_without_theme(), original)

    def test_choosing_the_theme_of_an_applied_layout_keeps_its_undo_copy(self):
        for theme in ("eleven", "crystalshell"):
            with self.subTest(theme=theme):
                for path in (self.root / "state/swayshell").glob("*-layout.json"):
                    path.unlink()
                self.write_config({"version": 1})
                self.choose_theme(theme)
                copy = self.root / "state/swayshell" / self.layout_copies()[0]
                previous = copy.read_bytes()
                self.assertEqual(self.run_cli("appearance", "position", "left")[0], 0, self.err.getvalue())

                self.choose_theme(theme)

                self.assertEqual(self.config()["bar"]["position"], "left")
                self.assertEqual(copy.read_bytes(), previous)

    def test_choosing_the_crystal_theme_uncovers_it_from_under_eleven(self):
        self.write_config({"version": 1})
        self.assertEqual(self.crystal("apply"), 0, self.err.getvalue())
        crystal = self.config()
        self.assertEqual(self.eleven("apply"), 0, self.err.getvalue())

        self.choose_theme("crystalshell")

        self.assertEqual(self.config_without_theme(), crystal)
        self.assertEqual(self.layout_copies(), ["crystal-layout.json"])

    def test_other_themes_without_a_layout_and_keep_layout_leave_the_bar_alone(self):
        original = {"version": 1, "bar": {"position": "left", "margin": 6}}
        for theme, *options in (("cielo",), ("eleven", "--keep-layout"), ("crystalshell", "--keep-layout")):
            with self.subTest(theme=theme):
                self.write_config(original)
                self.choose_theme(theme, *options)
                self.assertEqual(self.config_without_theme(), original)
                self.assertEqual(self.layout_copies(), [])

        self.choose_theme("eleven")
        arranged = self.bar_layout()
        self.choose_theme("cielo", "--keep-layout")
        self.assertEqual(self.bar_layout(), arranged)
        self.assertEqual(self.layout_copies(), ["eleven-layout.json"])

    def test_a_theme_without_layout_removes_the_applied_ones(self):
        original = {"version": 1, "bar": {"position": "left", "overflow": ["cpu"]}}
        self.write_config(original)
        self.assertEqual(self.crystal("apply"), 0, self.err.getvalue())
        self.assertEqual(self.eleven("apply"), 0, self.err.getvalue())

        self.choose_theme("cielo")

        self.assertEqual(self.config_without_theme(), original)
        self.assertEqual(self.layout_copies(), [])

    def test_a_damaged_layout_copy_does_not_block_another_theme(self):
        self.write_config({"version": 1})
        self.choose_theme("eleven")
        arranged = self.bar_layout()
        copy = self.root / "state/swayshell/eleven-layout.json"
        config = (self.root / "config/swayshell/config.json").read_bytes()
        damaged = {"not JSON": "{",
                   "invalid content": json.dumps({"version": 1, "modules": {}, "bar": {"position": "nowhere"}})}
        for name, content in damaged.items():
            with self.subTest(copy=name):
                (self.root / "config/swayshell/config.json").write_bytes(config)
                copy.write_text(content)

                self.choose_theme("cielo")
                # Each run_cli() replaces self.err: keep the warning before reading the bar back.
                warning = self.err.getvalue()

                self.assertEqual(self.config()["theme"]["name"], "cielo")
                self.assertEqual(self.bar_layout(), arranged)
                self.assertEqual(copy.read_text(), content)
                self.assertIn("eleven-layout.json", warning)

    def test_an_unreadable_layout_copy_does_not_block_another_theme(self):
        self.write_config({"version": 1})
        self.choose_theme("eleven")
        arranged = self.bar_layout()
        copy = self.root / "state/swayshell/eleven-layout.json"
        content = copy.read_bytes()
        load_json = GLOBALS["load_json"]

        def unreadable(path):
            if path == copy:
                raise PermissionError(13, "Permission denied", str(path))
            return load_json(path)

        with patch.dict(GLOBALS, load_json=unreadable):
            self.choose_theme("cielo")
        warning = self.err.getvalue()

        self.assertEqual(self.config()["theme"]["name"], "cielo")
        self.assertEqual(self.bar_layout(), arranged)
        self.assertEqual(copy.read_bytes(), content)
        self.assertIn("eleven-layout.json", warning)

    def test_a_damaged_eleven_copy_also_keeps_the_crystal_copy_underneath(self):
        self.write_config({"version": 1, "bar": {"position": "left"}})
        self.assertEqual(self.crystal("apply"), 0, self.err.getvalue())
        self.assertEqual(self.eleven("apply"), 0, self.err.getvalue())
        arranged = self.bar_layout()
        state = self.root / "state/swayshell"
        crystal = (state / "crystal-layout.json").read_bytes()
        (state / "eleven-layout.json").write_text("{")

        self.choose_theme("cielo")

        self.assertEqual(self.bar_layout(), arranged)
        self.assertEqual((state / "crystal-layout.json").read_bytes(), crystal)
        self.assertEqual(self.layout_copies(), ["crystal-layout.json", "eleven-layout.json"])

    # Ways a copy can be unusable: unreadable, rejected by the configuration and nested so deep that
    # copying it would exhaust the interpreter's stack.
    damaged_copies: ClassVar[dict[str, str]] = {
        "not JSON": "{",
        "invalid content": json.dumps({"version": 1, "modules": {}, "bar": {"position": "nowhere"}}),
        "nested too deep": '{"version": 1, "modules": {}, "layout": {"left": ' + "[" * 2000 + "]" * 2000 + "}}",
    }

    def test_a_damaged_eleven_copy_does_not_block_choosing_crystal(self):
        self.write_config({"version": 1})
        self.choose_theme("eleven")
        arranged = self.bar_layout()
        copy = self.root / "state/swayshell/eleven-layout.json"
        config = (self.root / "config/swayshell/config.json").read_bytes()
        for name, content in self.damaged_copies.items():
            with self.subTest(copy=name):
                (self.root / "config/swayshell/config.json").write_bytes(config)
                copy.write_text(content)

                self.choose_theme("crystalshell")
                warning = self.err.getvalue()

                self.assertEqual(self.config()["theme"]["name"], "crystalshell")
                # Eleven's copy unwinds first: Crystal cannot be arranged on top of it.
                self.assertEqual(self.bar_layout(), arranged)
                self.assertEqual(copy.read_text(), content)
                self.assertEqual(self.layout_copies(), ["eleven-layout.json"])
                self.assertIn("eleven-layout.json", warning)

    def test_a_damaged_eleven_copy_over_a_crystal_copy_does_not_block_choosing_crystal(self):
        self.write_config({"version": 1})
        self.assertEqual(self.crystal("apply"), 0, self.err.getvalue())
        self.assertEqual(self.eleven("apply"), 0, self.err.getvalue())
        arranged = self.bar_layout()
        state = self.root / "state/swayshell"
        crystal = (state / "crystal-layout.json").read_bytes()
        (state / "eleven-layout.json").write_text("{")

        self.choose_theme("crystalshell")
        warning = self.err.getvalue()

        self.assertEqual(self.config()["theme"]["name"], "crystalshell")
        self.assertEqual(self.bar_layout(), arranged)
        self.assertEqual((state / "crystal-layout.json").read_bytes(), crystal)
        self.assertEqual((state / "eleven-layout.json").read_text(), "{")
        self.assertIn("eleven-layout.json", warning)

    def test_a_damaged_crystal_copy_does_not_block_choosing_eleven(self):
        self.write_config({"version": 1})
        self.choose_theme("crystalshell")
        copy = self.root / "state/swayshell/crystal-layout.json"
        config = (self.root / "config/swayshell/config.json").read_bytes()
        for name, content in self.damaged_copies.items():
            with self.subTest(copy=name):
                (self.root / "config/swayshell/config.json").write_bytes(config)
                (self.root / "state/swayshell/eleven-layout.json").unlink(missing_ok=True)
                copy.write_text(content)

                self.choose_theme("eleven")
                warning = self.err.getvalue()

                self.assertEqual(self.config()["theme"]["name"], "eleven")
                # Eleven goes on top of Crystal, so it can still be arranged.
                self.assertEqual(self.config()["bar"]["position"], "bottom")
                self.assertEqual(copy.read_text(), content)
                self.assertEqual(self.layout_copies(), ["crystal-layout.json", "eleven-layout.json"])
                self.assertIn("crystal-layout.json", warning)

    def test_unwinding_stops_at_a_damaged_crystal_copy_after_undoing_eleven(self):
        self.write_config({"version": 1, "bar": {"position": "left"}})
        self.assertEqual(self.crystal("apply"), 0, self.err.getvalue())
        crystal_arranged = self.bar_layout()
        self.assertEqual(self.eleven("apply"), 0, self.err.getvalue())
        copy = self.root / "state/swayshell/crystal-layout.json"
        config = (self.root / "config/swayshell/config.json").read_bytes()
        eleven_copy = self.root / "state/swayshell/eleven-layout.json"
        eleven = eleven_copy.read_bytes()
        for name, content in self.damaged_copies.items():
            with self.subTest(copy=name):
                (self.root / "config/swayshell/config.json").write_bytes(config)
                eleven_copy.write_bytes(eleven)
                copy.write_text(content)

                self.choose_theme("cielo")
                warning = self.err.getvalue()

                self.assertEqual(self.config()["theme"]["name"], "cielo")
                self.assertEqual(self.bar_layout(), crystal_arranged)
                self.assertEqual(copy.read_text(), content)
                self.assertEqual(self.layout_copies(), ["crystal-layout.json"])
                self.assertIn("crystal-layout.json", warning)

    def test_a_copy_nested_too_deep_is_rejected_by_undo_and_tiles(self):
        self.write_config({"version": 1})
        self.assertEqual(self.eleven("apply"), 0, self.err.getvalue())
        copy = self.root / "state/swayshell/eleven-layout.json"
        config = (self.root / "config/swayshell/config.json").read_bytes()
        copy.write_text(self.damaged_copies["nested too deep"])
        for operation in ("undo", "tiles"):
            with self.subTest(operation=operation):
                self.assertNotEqual(self.eleven(operation), 0)
                self.assertEqual((self.root / "config/swayshell/config.json").read_bytes(), config)
                self.assertEqual(copy.read_text(), self.damaged_copies["nested too deep"])

    def test_applying_an_appearance_with_a_layout_theme_arranges_the_bar(self):
        self.write_config({"version": 1})

        self.assertEqual(self.run_cli("apply", "--appearance", "theme", "eleven")[0], 0, self.err.getvalue())

        self.assertEqual(self.config()["bar"]["position"], "bottom")
        self.assertEqual(self.layout_copies(), ["eleven-layout.json"])

    def test_applying_an_appearance_can_keep_the_layout(self):
        original = {"version": 1, "bar": {"position": "left"}}
        self.write_config(original)

        self.assertEqual(self.run_cli("apply", "--appearance", "theme", "eleven", "--keep-layout")[0], 0,
                         self.err.getvalue())

        self.assertEqual(self.config()["theme"]["name"], "eleven")
        self.assertEqual(self.config_without_theme(), original)
        self.assertEqual(self.layout_copies(), [])

    def test_explicit_switches_and_the_users_overflow_survive_a_layout_change(self):
        self.write_config({"version": 1, "bar": {"overflow": ["cpu"]}})
        self.choose_theme("eleven")

        self.assertEqual(self.run_cli("apply", "--appearance", "theme", "crystalshell",
                                      "--enable", "tasks", "--disable", "tray")[0], 0, self.err.getvalue())

        enabled = self.enabled_modules()
        self.assertIs(enabled["tasks"], True)
        self.assertIs(enabled["tray"], False)
        self.assertEqual(self.config()["bar"]["overflow"], ["cpu"])
        self.assertEqual(self.layout_copies(), ["crystal-layout.json"])

    def test_explicit_appearance_wins_over_the_arrangement_of_the_same_command(self):
        explicit = ("--appearance", "position", "right", "--appearance", "background.mode", "solid",
                    "--appearance", "background.color", "#102030",
                    "--appearance", "background.transparency", "40", "--appearance", "groups", "clock,tray",
                    "--appearance", "dock.enabled", "false", "--appearance", "dock.position", "left")
        # The theme in use and the one the command chooses: applying, switching and removing arrangements.
        cases = (("cielo", "eleven"), ("cielo", "crystalshell"), ("eleven", "crystalshell"),
                 ("crystalshell", "eleven"), ("eleven", "cielo"), ("crystalshell", "cielo"))
        for before, theme in cases:
            with self.subTest(before=before, theme=theme):
                for copy in (self.root / "state/swayshell").glob("*-layout.json"):
                    copy.unlink()
                self.write_config({"version": 1, "bar": {"position": "top", "margin": 6}})
                self.choose_theme(before)

                self.assertEqual(self.run_cli("apply", "--appearance", "theme", theme, *explicit)[0], 0,
                                 self.err.getvalue())

                saved = self.config()
                self.assertEqual(saved["bar"]["position"], "right")
                self.assertEqual(saved["bar"]["background"],
                                 {"mode": "solid", "color": "#102030", "transparency": 40})
                self.assertEqual(saved["bar"]["groups"], [["clock", "tray"]])
                self.assertIs(saved["dock"]["enabled"], False)
                self.assertEqual(saved["dock"]["position"], "left")

    def test_coming_back_to_a_theme_arranges_again_over_an_old_copy(self):
        self.write_config({"version": 1})
        self.choose_theme("eleven")
        copy = self.root / "state/swayshell/eleven-layout.json"
        previous = copy.read_bytes()
        self.choose_theme("cielo", "--keep-layout")
        self.assertEqual(self.run_cli("appearance", "position", "left")[0], 0, self.err.getvalue())

        self.choose_theme("eleven")

        self.assertEqual(self.config()["bar"]["position"], "bottom")
        self.assertEqual(copy.read_bytes(), previous)

    def test_a_failed_layout_theme_change_keeps_config_and_copies(self):
        self.write_config({"version": 1})
        self.choose_theme("eleven")
        paths = [self.root / name for name in ("config/swayshell/config.json", "state/swayshell/resolved.json",
                                               "state/swayshell/eleven-layout.json")]
        originals = [path.read_bytes() for path in paths]

        def failing(*args, **kwargs):
            raise ConfigError("publish failed")

        with patch.dict(GLOBALS, publish=failing):
            self.assertNotEqual(self.run_cli("appearance", "theme", "crystalshell")[0], 0)
        self.assertEqual([path.read_bytes() for path in paths], originals)
        self.assertEqual(self.layout_copies(), ["eleven-layout.json"])

    def crystal(self, operation):
        return self.run_cli("crystal-layout", operation)[0]

    def test_crystal_layout_places_the_bar_and_swaps_tasks_for_the_dock(self):
        self.write_config({"version": 1, "bar": {"style": "gotas", "position": "left", "margin": 6, "height": 30,
                                                 "accent": "blue", "groups": [["cpu", "memory", "clock"]]},
                           "modules": {"gpu": {"enabled": False}}, "dock": {"autohide": True}})
        before, enabled = self.bar_layout(), self.enabled_modules()

        self.assertEqual(self.crystal("apply"), 0, self.err.getvalue())

        self.assertEqual(self.config()["bar"], {
            "style": "gotas", "position": "top", "margin": 0, "height": 30, "accent": "blue",
            "background": {"mode": "auto", "color": "auto"}})
        self.assertEqual(self.config()["dock"], {"autohide": True, "enabled": True, "position": "bottom"})
        after = self.bar_layout()
        self.assertEqual(after, self.islands(
            left="startmenu systemmenu power workspaces tasks",
            right="cpu memory gpu temperature nightlight vpn bluetooth display keyboard brightness "
                  "audio battery network tray quicksettings clock"))

        def members(layout):
            return sorted(key for islands in layout.values() for island in islands for key in island)

        self.assertEqual(members(after), members(before))
        self.assertEqual(self.enabled_modules(),
                         {**enabled, **self.tiles_off, "tasks": False, "quicksettings": True, "tray": True,
                          "systemmenu": True})

    def test_crystal_layout_undo_restores_the_previous_keys(self):
        cases = {
            "no config": None,
            "layout": {"version": 1, "layout": {"left": [["startmenu", "workspaces"]], "right": [["clock"]]},
                       "bar": {"position": "right", "background": {"mode": "glass", "color": "auto"}},
                       "modules": {"quicksettings": {"enabled": True}},
                       "dock": {"enabled": False, "position": "left", "autohide": True}},
            "legacy": {"version": 1, "bar": {"left": [["startmenu", "workspaces"]], "center": [["clock"]],
                                             "right": [], "groups": [["startmenu", "workspaces"]], "margin": 8},
                       "modules": {"cpu": {"enabled": True, "section": "left", "order": 3},
                                   "tasks": {"enabled": True}}},
            "partial dock": {"version": 1, "dock": {"autohide": True}},
            "empty dock": {"version": 1, "dock": {}},
        }
        config = self.root / "config/swayshell/config.json"
        for name, original in cases.items():
            with self.subTest(case=name):
                if original is None:
                    config.unlink(missing_ok=True)
                else:
                    self.write_config(original)
                before, enabled = self.bar_layout(), self.enabled_modules()
                self.assertEqual(self.crystal("apply"), 0, self.err.getvalue())
                self.assertNotEqual(self.bar_layout(), before)
                self.assertEqual(self.crystal("undo"), 0, self.err.getvalue())
                self.assertEqual(self.bar_layout(), before)
                self.assertEqual(self.enabled_modules(), enabled)
                if original is None:
                    self.assertNotIn("dock", self.config())
                else:
                    self.assertEqual(self.config(), original)

    def test_crystal_layout_undo_keeps_later_theme_settings_and_modules(self):
        self.write_config({"version": 1})
        self.assertEqual(self.crystal("apply"), 0, self.err.getvalue())
        self.choose_theme("cielo", "--keep-layout")
        self.assertEqual(self.run_cli("appearance", "dock.autohide", "true")[0], 0, self.err.getvalue())
        self.assertEqual(self.run_cli("apply", "--setting", "clock", "show-date", "true",
                                      "--enable", "gpu")[0], 0, self.err.getvalue())

        self.assertEqual(self.crystal("undo"), 0, self.err.getvalue())

        saved = self.config()
        self.assertEqual(saved["theme"]["name"], "cielo")
        self.assertEqual(saved["modules"], {"clock": {"settings": {"show-date": True}}, "gpu": {"enabled": True}})
        self.assertEqual(saved["dock"], {"autohide": True})
        self.assertNotIn("position", saved.get("bar", {}))

    def test_crystal_layout_applied_twice_still_undoes_to_the_original(self):
        original = {"version": 1, "bar": {"position": "left"}}
        self.write_config(original)
        self.assertEqual(self.crystal("apply"), 0, self.err.getvalue())
        self.assertEqual(self.crystal("apply"), 0, self.err.getvalue())
        self.assertEqual(self.crystal("undo"), 0, self.err.getvalue())
        self.assertEqual(self.config(), original)

    def test_crystal_layout_undo_rejects_a_missing_or_invalid_copy(self):
        self.write_config({"version": 1})
        self.assertEqual(self.run_cli("apply")[0], 0, self.err.getvalue())
        config = self.root / "config/swayshell/config.json"
        state = self.root / "state/swayshell/resolved.json"
        copy = self.root / "state/swayshell/crystal-layout.json"
        originals = config.read_bytes(), state.read_bytes()
        target = self.root / "elsewhere.json"
        target.write_text(json.dumps({"version": 1, "modules": {}}))
        cases = (None, "{", "[]", '{"version": 2, "modules": {}}', '{"version": 1}',
                 '{"version": 1, "modules": {}, "theme": "cielo"}',
                 '{"version": 1, "modules": {"clock": {"settings": {}}}}',
                 '{"version": 1, "modules": {}, "bar": {"height": 40}}',
                 '{"version": 1, "modules": {}, "bar": {"position": "nowhere"}}',
                 '{"version": 1, "modules": {}, "dock": []}',
                 '{"version": 1, "modules": {}, "dock": {"autohide": true}}',
                 '{"version": 1, "modules": {}, "dock": {"enabled": "yes"}}', target)
        for content in cases:
            with self.subTest(content=content):
                copy.unlink(missing_ok=True)
                if content is target:
                    copy.symlink_to(target)
                elif content is not None:
                    copy.write_text(content)
                self.assertNotEqual(self.crystal("undo"), 0)
                self.assertTrue(self.err.getvalue())
                self.assertEqual((config.read_bytes(), state.read_bytes()), originals)

    def test_crystal_layout_keeps_the_right_copy_when_publishing_fails(self):
        copy = self.root / "state/swayshell/crystal-layout.json"
        self.write_config({"version": 1})

        def failing(*args, **kwargs):
            raise ConfigError("publish failed")

        with patch.dict(GLOBALS, publish=failing):
            self.assertNotEqual(self.crystal("apply"), 0)
        self.assertFalse(copy.exists())
        self.assertEqual(self.crystal("apply"), 0, self.err.getvalue())
        previous = copy.read_bytes()
        self.assertEqual(self.run_cli("appearance", "position", "left")[0], 0, self.err.getvalue())
        with patch.dict(GLOBALS, publish=failing):
            self.assertNotEqual(self.crystal("apply"), 0)
            self.assertEqual(copy.read_bytes(), previous)
            self.assertNotEqual(self.crystal("undo"), 0)
        self.assertEqual(copy.read_bytes(), previous)

    def test_crystal_layout_undo_handles_modules_removed_or_installed_later(self):
        def install(module_id):
            directory = self.root / "config/swayshell/modules" / module_id
            directory.mkdir(parents=True)
            (directory / "Widget.qml").write_text("import QtQuick\nItem {}\n")
            (directory / "module.json").write_text(json.dumps({
                "schema": 1, "id": module_id, "name": module_id, "widget": "Widget.qml", "network": False,
                "defaultEnabled": False, "defaultSection": "right", "settings": {}}))
            return directory

        gone = install("gone")
        self.write_config({"version": 1, "layout": {"left": [["startmenu", "gone"]]},
                           "bar": {"groups": [["gone", "workspaces"]]}, "modules": {"gone": {"order": 0}}})
        self.assertEqual(self.crystal("apply"), 0, self.err.getvalue())
        shutil.rmtree(gone)
        self.write_config(remove_module_references(self.config(), ["gone"]))
        install("later")

        self.assertEqual(self.crystal("undo"), 0, self.err.getvalue())

        saved = self.config()
        self.assertEqual(saved["layout"], {"left": [["startmenu"]]})
        self.assertEqual(saved["bar"]["groups"], [["workspaces"]])
        self.assertNotIn("gone", saved.get("modules", {}))
        self.assertIn(["later"], self.bar_layout()["right"])

    def test_crystal_layout_copy_is_private_and_reported(self):
        copy = self.root / "state/swayshell/crystal-layout.json"
        self.assertIs(self.settings_data()["crystalLayoutUndo"], False)
        self.assertEqual(self.crystal("apply"), 0, self.err.getvalue())
        self.assertEqual(copy.stat().st_mode & 0o777, 0o600)
        self.assertIs(self.settings_data()["crystalLayoutUndo"], True)
        self.assertIs(self.settings_data()["elevenLayoutUndo"], False)
        self.assertEqual(self.crystal("undo"), 0, self.err.getvalue())
        self.assertFalse(copy.exists())
        self.assertIs(self.settings_data()["crystalLayoutUndo"], False)

    def test_crystal_layout_waits_while_the_eleven_copy_exists(self):
        self.write_config({"version": 1})
        self.assertEqual(self.crystal("apply"), 0, self.err.getvalue())
        self.assertEqual(self.eleven("apply"), 0, self.err.getvalue())
        config = self.root / "config/swayshell/config.json"
        state = self.root / "state/swayshell/resolved.json"
        copies = [self.root / "state/swayshell" / name for name in ("eleven-layout.json", "crystal-layout.json")]

        def contents():
            return [path.read_bytes() for path in (config, state, *copies)]

        originals = contents()
        # `tiles` rewrites Crystal's copy, so it waits too: it is not an exception to the order.
        for operation in ("apply", "undo", "tiles"):
            with self.subTest(operation=operation):
                self.assertNotEqual(self.crystal(operation), 0)
                self.assertIn("eleven-layout undo", self.err.getvalue())
                self.assertEqual(contents(), originals)

    def test_eleven_and_crystal_layouts_undo_in_order(self):
        original = {"version": 1, "bar": {"position": "left"}, "dock": {"autohide": True}}
        self.write_config(original)
        self.assertEqual(self.crystal("apply"), 0, self.err.getvalue())
        crystal = self.config()
        self.assertEqual(self.eleven("apply"), 0, self.err.getvalue())
        self.assertEqual(self.eleven("undo"), 0, self.err.getvalue())
        self.assertEqual(self.config(), crystal)
        self.assertEqual(self.crystal("undo"), 0, self.err.getvalue())
        self.assertEqual(self.config(), original)

    def test_crystal_layout_refuses_even_a_broken_eleven_copy(self):
        self.write_config({"version": 1})
        self.assertEqual(self.run_cli("apply")[0], 0, self.err.getvalue())
        (self.root / "state/swayshell/eleven-layout.json").symlink_to(self.root / "missing.json")

        self.assertNotEqual(self.crystal("apply"), 0)

        self.assertEqual(self.config(), {"version": 1})
        self.assertFalse((self.root / "state/swayshell/crystal-layout.json").exists())

    def test_apply_saves_appearance_and_modules_keeping_foreign_settings(self):
        config = self.root / "config/swayshell/config.json"
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps({"version": 1, "modules": {"clock": {"settings": {"show-date": True}}}}))
        code, _ = self.run_cli("apply", "--appearance", "accent", "#aabbcc", "--appearance", "panelMode", "light",
                               "--disable", "clock")
        self.assertEqual(code, 0)
        saved = self.config()
        self.assertEqual(saved["bar"]["accent"], "#aabbcc")
        self.assertEqual(saved["bar"]["panelMode"], "light")
        self.assertIs(saved["modules"]["clock"]["enabled"], False)
        self.assertEqual(saved["modules"]["clock"]["settings"], {"show-date": True})
        self.assertEqual(self.refresh_calls[0].args[0][1:], [
            str(ROOT / "scripts/sway-autostart.py"), "--colors-only",
        ])

    def test_appearance_refreshes_sway_colors_only_for_palette_changes(self):
        for key, value in (("accent", "#aabbcc"), ("theme", "cielo"), ("theme.source", "builtin"),
                            ("panelMode", "light"), ("font", "DejaVu Sans Mono")):
            with self.subTest(key=key):
                self.assertEqual(self.run_cli("appearance", key, value)[0], 0, self.err.getvalue())
                self.assertEqual(len(self.refresh_calls), 1)
                self.assertEqual(self.refresh_calls[0].args[0][1:], [
                    str(ROOT / "scripts/sway-autostart.py"), "--colors-only",
                ])
        self.assertEqual(self.run_cli("appearance", "style", "gotas")[0], 0)
        self.assertEqual(self.refresh_calls, [])
        self.assertEqual(self.run_cli("apply", "--disable", "clock")[0], 0)
        self.assertEqual(self.refresh_calls, [])

    def test_panel_background_mode_saves_independently(self):
        self.assertEqual(self.run_cli("appearance", "background.mode", "transparent")[0], 0)
        for mode in ("glass", "solid", "transparent", "auto"):
            with self.subTest(mode=mode):
                code, _ = self.run_cli("appearance", "panels.background.mode", mode)
                self.assertEqual(code, 0, self.err.getvalue())
                self.assertEqual(self.config()["panels"], {"background": {"mode": mode}})
                self.assertEqual(self.config()["bar"]["background"]["mode"], "transparent")
                self.assertEqual(self.refresh_calls, [])
                _, output = self.run_cli("list", "--settings")
                self.assertEqual(json.loads(output)["panels"]["background"]["mode"], mode)
        self.assertNotEqual(self.run_cli("appearance", "panels.background.mode", "blur")[0], 0)
        self.assertEqual(self.config()["panels"]["background"]["mode"], "auto")

    def test_background_transparency_persists_independently_and_validates_percentages(self):
        self.assertEqual(self.run_cli("apply", "--appearance", "background.mode", "transparent",
                                      "--appearance", "background.transparency", "100",
                                      "--appearance", "panels.background.mode", "glass",
                                      "--appearance", "panels.background.transparency", "0")[0],
                         0, self.err.getvalue())
        self.assertEqual(self.config()["bar"]["background"]["transparency"], 100)
        self.assertEqual(self.config()["panels"]["background"]["transparency"], 0)
        for key in ("background.transparency", "panels.background.transparency"):
            for invalid in ("-1", "101", "50.5", "true", ""):
                with self.subTest(key=key, invalid=invalid):
                    before = self.config()
                    self.assertNotEqual(self.run_cli("appearance", key, invalid)[0], 0)
                    self.assertEqual(self.config(), before)
        self.assertEqual(self.run_cli("appearance", "panels.background.transparency", "auto")[0],
                         0, self.err.getvalue())
        code, output = self.run_cli("list", "--settings")
        self.assertEqual(code, 0)
        data = json.loads(output)
        self.assertEqual(data["panels"]["background"]["transparency"], "auto")
        self.assertEqual(data["bar"]["background"]["transparency"], 100)

    def test_screen_off_minutes_accepts_the_choices_and_rejects_anything_else(self):
        for value, expected in ((0, 0), (1, 1), (5, 5), (10, 10), (15, 15), (30, 30),
                                ("0", 0), ("10", 10), ("never", 0), ("nunca", 0)):
            with self.subTest(value=value):
                self.assertEqual(screen_off_minutes(value), expected)
        for bad in ("", "7", "-5", "5m", "5.5", " 5", "Nunca", "None", 7, -5, 5.0, True, None, [5]):
            with self.subTest(value=bad):
                with self.assertRaises(ConfigError) as caught:
                    screen_off_minutes(bad)
                self.assertEqual(str(caught.exception), CLI["t"]("config.screen_off"))

    def test_change_screen_off_stores_the_delay_without_touching_the_original(self):
        raw = {"version": 1, "bar": {"position": "top"}, "idle": {"screenOff": 10, "other": True}}
        for value, expected in (("5", 5), ("never", 0), (30, 30)):
            with self.subTest(value=value):
                changed = change_screen_off(raw, value)
                self.assertEqual(changed["idle"], {"screenOff": expected, "other": True})
                self.assertEqual(raw["idle"], {"screenOff": 10, "other": True})
                self.assertEqual(changed["bar"], {"position": "top"})
        self.assertEqual(change_screen_off({}, "never"), {"version": 1, "idle": {"screenOff": 0}})
        for raw, value in (({"idle": ["screenOff"]}, "5"), ({"idle": 3}, "5"), ({}, "7"), ({}, "soon")):
            with self.subTest(raw=raw, value=value), self.assertRaises(ConfigError):
                change_screen_off(raw, value)

    def test_validate_config_normalizes_the_idle_delay_and_rejects_bad_values(self):
        self.assertEqual(validate_config({})["idle"], {"screenOff": 10})
        self.assertEqual(validate_config({"idle": {"screenOff": 5}})["idle"], {"screenOff": 5})
        self.assertEqual(validate_config({"idle": {"screenOff": "15"}})["idle"], {"screenOff": 15})
        self.assertEqual(validate_config({"idle": {"screenOff": "never"}})["idle"], {"screenOff": 0})
        self.assertEqual(validate_config({}, {"idle": {"screenOff": 30}})["idle"], {"screenOff": 30})
        for bad in ({"idle": {"screenOff": 7}}, {"idle": {"screenOff": "soon"}}, {"idle": {"screenOff": 5.0}},
                    {"idle": {"other": 1}}, {"idle": 3}):
            with self.subTest(idle=bad), self.assertRaises(ConfigError):
                validate_config(bad)

    def test_set_screen_off_persists_the_delay_and_refreshes_the_listener(self):
        refreshed = []
        for value, expected in (("5", 5), ("never", 0), ("30", 30), ("0", 0)):
            with self.subTest(value=value), patch.dict(GLOBALS, refresh_listener=refreshed.append):
                self.assertEqual(self.run_cli("set", "screen-off", value)[0], 0, self.err.getvalue())
                self.assertEqual(self.config()["idle"]["screenOff"], expected)
        self.assertEqual(refreshed, ["5", "never", "30", "0"])
        for value in ("7", "soon", ""):
            with self.subTest(value=value), patch.dict(GLOBALS, refresh_listener=refreshed.append):
                before = self.config()
                self.assertNotEqual(self.run_cli("set", "screen-off", value)[0], 0)
                self.assertEqual(self.config(), before)
        # An invalid delay never reaches the listener.
        self.assertEqual(refreshed, ["5", "never", "30", "0"])

    def test_screen_off_listener_failure_keeps_the_saved_setting(self):
        def fail(_value):
            raise CLI["WallpaperError"]("wallpaper.screen_off_failed")

        with patch.dict(GLOBALS, refresh_listener=fail):
            code, _ = self.run_cli("set", "screen-off", "5")
        self.assertEqual(code, 0)
        self.assertEqual(self.config()["idle"]["screenOff"], 5)
        self.assertIn(CLI["t"]("cli.screen_listener_failed"), self.err.getvalue())

    def test_screen_off_says_why_sway_did_not_reload(self):
        def fail(_value):
            raise CLI["WallpaperError"]("sway.config_invalid")

        with patch.dict(GLOBALS, refresh_listener=fail):
            code, _ = self.run_cli("set", "screen-off", "5")
        self.assertEqual(code, 0)
        # The settings interface matches this exact line to show it instead of "saved".
        self.assertIn(CLI["t"]("sway.config_invalid"), self.err.getvalue().splitlines())

    def settings_warning(self):
        """The warning the settings window picks from what swayshellctl reported."""
        writer = (ROOT / "shell/core/ConfigurationWriterService.qml").read_text(encoding="utf-8")
        listed = re.search(r'\["cli\.sway_colors_failed"\]\s*:\s*\[(.*?)\];', writer, re.DOTALL).group(1)
        lines = self.err.getvalue().splitlines()
        return next((key for key in re.findall(r'"([^"]+)"', listed) if CLI["t"](key) in lines), None)

    def test_screen_off_reports_only_what_failed_after_the_file_was_saved(self):
        for reason in ("sway.listener_failed", "sway.reload_failed"):
            for notice in ((), ("sway.validate_start_failed",)):
                def fail(_value, reason=reason, notice=notice):
                    for key in notice:
                        print(CLI["t"](key), file=sys.stderr)
                    raise CLI["WallpaperError"](reason)

                with self.subTest(reason=reason, notice=notice), patch.dict(GLOBALS, refresh_listener=fail):
                    self.assertEqual(self.run_cli("set", "screen-off", "5")[0], 0)
                    # "The listener could not be updated" would be false: its line was written.
                    self.assertEqual(self.err.getvalue().splitlines(), [CLI["t"](key) for key in (*notice, reason)])
                    self.assertEqual(self.settings_warning(), reason)

    def test_settings_do_not_report_saved_when_the_listener_line_was_not_written(self):
        for error in (OSError("disk"), CLI["WallpaperError"]("wallpaper.config_changed"),
                      CLI["WallpaperError"]("wallpaper.invalid_config")):
            def fail(_value, error=error):
                raise error

            with self.subTest(error=str(error)), patch.dict(GLOBALS, refresh_listener=fail):
                self.assertEqual(self.run_cli("set", "screen-off", "5")[0], 0)
                self.assertEqual(self.settings_warning(), "cli.screen_listener_failed")

    def test_auto_appearance_and_font_overrides(self):
        config = self.root / "config/swayshell/config.json"
        themes = config.parent / "themes"
        themes.mkdir(parents=True)
        theme = json.loads((ROOT / "themes/cielo.json").read_text())
        theme.update(barStyle="gotas", barBackgroundMode="glass", panelMode="light")
        (themes / "custom.json").write_text(json.dumps(theme))
        config.write_text(json.dumps({"theme": {"name": "custom"}}))
        runtime = self.root / "state/swayshell/resolved.json"
        updates = {"style": "auto", "background.mode": "auto", "panelMode": "auto",
                   "font": "DejaVu Sans", "iconFont": "JetBrainsMono Nerd Font"}
        arguments = [arg for key, value in updates.items() for arg in ("--appearance", key, value)]
        self.assertEqual(self.run_cli("apply", *arguments)[0], 0, self.err.getvalue())
        state = json.loads(runtime.read_text())
        self.assertEqual(state["bar"]["style"], "gotas")
        self.assertEqual(state["theme"]["barBackgroundMode"], "glass")
        self.assertEqual(state["theme"]["panelMode"], "light")
        self.assertEqual(state["bar"]["background"]["mode"], "auto")
        self.assertEqual(state["font"], "DejaVu Sans")
        self.assertEqual(state["bar"]["iconFont"], "JetBrainsMono Nerd Font")
        _, output = self.run_cli("list", "--settings")
        settings = json.loads(output)
        self.assertEqual(settings["bar"]["style"], "gotas")
        self.assertEqual(settings["barStyleChoice"], "auto")
        self.assertEqual(self.run_cli("appearance", "font", "")[0], 0)
        self.assertEqual(self.run_cli("appearance", "iconFont", "")[0], 0)
        self.assertEqual(self.config()["font"], "")
        self.assertEqual(self.config()["bar"]["iconFont"], "")

    def test_text_scale_is_saved_published_listed_and_restored_to_the_default(self):
        runtime = self.root / "state/swayshell/resolved.json"
        # Not declared yet: published as null (GTK's factor is left alone) and listed as the default 100.
        self.assertEqual(self.run_cli("apply")[0], 0, self.err.getvalue())
        self.assertIsNone(json.loads(runtime.read_text())["textScale"])
        self.assertEqual(json.loads(self.run_cli("list", "--settings")[1])["textScale"], 100)
        self.assertEqual(self.run_cli("appearance", "textScale", "130")[0], 0, self.err.getvalue())
        self.assertEqual(self.config()["textScale"], 130)
        self.assertEqual(json.loads(runtime.read_text())["textScale"], 130)
        self.assertEqual(json.loads(self.run_cli("list", "--settings")[1])["textScale"], 130)
        self.assertNotEqual(self.run_cli("appearance", "textScale", "120")[0], 0)
        self.assertEqual(self.config()["textScale"], 130)
        self.assertEqual(self.run_cli("appearance", "textScale", "100")[0], 0, self.err.getvalue())
        self.assertEqual(json.loads(runtime.read_text())["textScale"], 100)
        self.assertEqual(json.loads(self.run_cli("list", "--settings")[1])["textScale"], 100)

    def test_existing_theme_ids_are_resolved_on_read(self):
        config = self.root / "config/swayshell/config.json"
        config.parent.mkdir(parents=True)
        runtime = self.root / "state/swayshell/resolved.json"
        for saved, active in (("catppuccin-mocha", "retro-terminal"), ("windows", "cielo")):
            for value in (saved, {"name": saved, "source": "builtin"}):
                with self.subTest(value=value):
                    config.write_text(json.dumps({"theme": value}))
                    self.assertEqual(self.run_cli("apply")[0], 0)
                    self.assertEqual(json.loads(runtime.read_text())["themeName"], active)
                    _, output = self.run_cli("list", "--settings")
                    settings = json.loads(output)
                    self.assertEqual(settings["themeName"], active)
                    self.assertEqual(settings["themes"], ["cielo", "crystalshell", "eleven", "retro-terminal"])

    def test_prepare_refreshes_a_runtime_written_before_the_appearance_update(self):
        self.assertEqual(self.run_cli("appearance", "theme", "cielo")[0], 0)
        runtime = self.root / "state/swayshell/resolved.json"
        state = json.loads(runtime.read_text())
        del state["panels"], state["font"], state["textScale"]
        state["theme"]["font"] = "Old Font"
        runtime.write_text(json.dumps(state))
        self.assertEqual(self.run_cli("apply", "--if-missing")[0], 0, self.err.getvalue())
        state = json.loads(runtime.read_text())
        self.assertEqual(state["theme"]["font"], "JetBrainsMono Nerd Font")
        self.assertEqual(state["panels"], {"background": {"mode": "auto"}, "startMenuPosition": "button",
                                           "animation": True})

    def test_prepare_refreshes_a_runtime_that_only_lacks_the_text_scale(self):
        self.assertEqual(self.run_cli("appearance", "textScale", "130")[0], 0, self.err.getvalue())
        runtime = self.root / "state/swayshell/resolved.json"
        state = json.loads(runtime.read_text())
        del state["textScale"]
        runtime.write_text(json.dumps(state))
        self.assertEqual(self.run_cli("apply", "--if-missing")[0], 0, self.err.getvalue())
        self.assertEqual(json.loads(runtime.read_text())["textScale"], 130)

    def test_prepare_keeps_a_runtime_that_says_the_text_scale_is_not_declared(self):
        self.assertEqual(self.run_cli("appearance", "theme", "cielo")[0], 0, self.err.getvalue())
        runtime = self.root / "state/swayshell/resolved.json"
        before = runtime.read_text()
        self.assertIsNone(json.loads(before)["textScale"])
        self.assertEqual(self.run_cli("apply", "--if-missing")[0], 0, self.err.getvalue())
        self.assertEqual(runtime.read_text(), before)

    def test_validate_config_requires_an_exact_integer_text_scale_only_when_declared(self):
        self.assertNotIn("textScale", validate_config({}))
        self.assertNotIn("textScale", validate_config(validate_config({})))
        for value in (100, 115, 130, 150):
            with self.subTest(value=value):
                self.assertEqual(validate_config({"textScale": value})["textScale"], value)
        for value in ("130", True, False, 120, 130.0, 1.15, None, 0, 151, [], {}):
            with self.subTest(value=value), self.assertRaises(ConfigError):
                validate_config({"textScale": value})

    def test_a_config_json_with_an_invalid_text_scale_is_rejected_by_apply_and_keeps_the_runtime(self):
        self.assertEqual(self.run_cli("appearance", "textScale", "130")[0], 0, self.err.getvalue())
        runtime = self.root / "state/swayshell/resolved.json"
        before = runtime.read_text()
        config = self.root / "config/swayshell/config.json"
        for value in ("130", True, 120, 130.0):
            with self.subTest(value=value):
                config.write_text(json.dumps({"textScale": value}))
                self.assertNotEqual(self.run_cli("apply")[0], 0)
                self.assertEqual(runtime.read_text(), before)

    def test_prepare_keeps_the_runtime_when_the_modules_folder_has_just_been_created(self):
        self.assertEqual(self.run_cli("appearance", "textScale", "130")[0], 0, self.err.getvalue())
        runtime = self.root / "state/swayshell/resolved.json"
        before = runtime.read_text()
        (self.root / "config/swayshell/config.json").write_text("{")
        folder = self.root / "config/swayshell/modules"
        folder.mkdir(exist_ok=True)
        later = runtime.stat().st_mtime_ns + 1_000_000_000
        os.utime(folder, ns=(later, later))
        self.assertEqual(self.run_cli("apply", "--if-missing")[0], 0, self.err.getvalue())
        self.assertEqual(runtime.read_text(), before)

    def edit_by_hand(self, path, content):
        """Write `path` as a person would after the last publication, without depending on the clock."""
        runtime = self.root / "state/swayshell/resolved.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        later = runtime.stat().st_mtime_ns + 1_000_000_000
        os.utime(path, ns=(later, later))

    def test_prepare_applies_a_config_edited_by_hand(self):
        self.assertEqual(self.run_cli("appearance", "textScale", "130")[0], 0, self.err.getvalue())
        config = self.root / "config/swayshell/config.json"
        self.edit_by_hand(config, json.dumps(json.loads(config.read_text()) | {"textScale": 115}))
        self.assertEqual(self.run_cli("apply", "--if-missing")[0], 0, self.err.getvalue())
        runtime = self.root / "state/swayshell/resolved.json"
        self.assertEqual(json.loads(runtime.read_text())["textScale"], 115)

    def test_prepare_applies_a_theme_edited_by_hand(self):
        theme = self.root / "config/swayshell/themes/propio.json"
        data = json.loads((ROOT / "themes/cielo.json").read_text())
        theme.parent.mkdir(parents=True)
        theme.write_text(json.dumps(data))
        self.assertEqual(self.run_cli("appearance", "theme", "propio")[0], 0, self.err.getvalue())
        runtime = self.root / "state/swayshell/resolved.json"
        before = json.loads(runtime.read_text())["revision"]
        self.edit_by_hand(theme, json.dumps(data | {"radius": 3}))
        self.assertEqual(self.run_cli("apply", "--if-missing")[0], 0, self.err.getvalue())
        self.assertNotEqual(json.loads(runtime.read_text())["revision"], before)

    def test_prepare_keeps_the_runtime_when_the_edit_is_invalid(self):
        self.assertEqual(self.run_cli("appearance", "textScale", "130")[0], 0, self.err.getvalue())
        runtime = self.root / "state/swayshell/resolved.json"
        before = runtime.read_text()
        self.edit_by_hand(self.root / "config/swayshell/config.json", "{")
        self.assertEqual(self.run_cli("apply", "--if-missing")[0], 0, self.err.getvalue())
        self.assertEqual(runtime.read_text(), before)
        self.assertTrue(any(catalog(language)["cli.edit_rejected"].split("{")[0] in self.err.getvalue()
                            for language in ("es", "en")), self.err.getvalue())

    def test_prepare_refreshes_a_runtime_without_a_complete_dock(self):
        self.assertEqual(self.run_cli("appearance", "dock.position", "left")[0], 0, self.err.getvalue())
        runtime = self.root / "state/swayshell/resolved.json"
        complete = json.loads(runtime.read_text())
        for dock in (None, {}, {"position": "left"}):
            with self.subTest(dock=dock):
                state = {key: value for key, value in complete.items() if key != "dock"}
                if dock is not None:
                    state["dock"] = dock
                runtime.write_text(json.dumps(state))
                self.assertEqual(self.run_cli("apply", "--if-missing")[0], 0, self.err.getvalue())
                self.assertEqual(json.loads(runtime.read_text())["dock"], complete["dock"])

    def test_prepare_refreshes_a_runtime_without_a_valid_language(self):
        self.assertEqual(self.run_cli("appearance", "dock.position", "left")[0], 0, self.err.getvalue())
        runtime = self.root / "state/swayshell/resolved.json"
        complete = json.loads(runtime.read_text())
        self.assertIn(complete["lang"], ("es", "en"))
        for lang in (None, "fr", 5, "", ["en"], {}):
            with self.subTest(lang=lang):
                state = {key: value for key, value in complete.items() if key != "lang"}
                if lang is not None:
                    state["lang"] = lang
                runtime.write_text(json.dumps(state))
                self.assertEqual(self.run_cli("apply", "--if-missing")[0], 0, self.err.getvalue())
                self.assertEqual(json.loads(runtime.read_text())["lang"], complete["lang"])

    def test_start_menu_position_persists_and_rejects_other_values(self):
        runtime = self.root / "state/swayshell/resolved.json"
        for position in ("center", "button"):
            self.assertEqual(self.run_cli("appearance", "panels.startMenuPosition", position)[0], 0)
            self.assertEqual(self.config()["panels"]["startMenuPosition"], position)
            self.assertEqual(json.loads(runtime.read_text())["panels"]["startMenuPosition"], position)
        self.assertNotEqual(self.run_cli("appearance", "panels.startMenuPosition", "top")[0], 0)
        self.assertEqual(self.config()["panels"]["startMenuPosition"], "button")

    def test_panel_animation_is_on_by_default_persists_and_rejects_other_values(self):
        runtime = self.root / "state/swayshell/resolved.json"
        self.assertEqual(self.run_cli("apply")[0], 0, self.err.getvalue())
        self.assertIs(json.loads(runtime.read_text())["panels"]["animation"], True)
        for text, value in (("false", False), ("true", True)):
            with self.subTest(text=text):
                self.assertEqual(self.run_cli("appearance", "panels.animation", text)[0], 0, self.err.getvalue())
                self.assertIs(self.config()["panels"]["animation"], value)
                self.assertIs(json.loads(runtime.read_text())["panels"]["animation"], value)
        self.assertNotEqual(self.run_cli("appearance", "panels.animation", "1")[0], 0)
        self.assertIs(self.config()["panels"]["animation"], True)

    def test_dock_settings_persist_publish_and_list(self):
        runtime = self.root / "state/swayshell/resolved.json"
        for key, text, value in (("enabled", "true", True), ("position", "left", "left"),
                                 ("autohide", "true", True), ("enabled", "false", False),
                                 ("autohide", "false", False)):
            with self.subTest(key=key, text=text):
                self.assertEqual(self.run_cli("appearance", f"dock.{key}", text)[0], 0, self.err.getvalue())
                self.assertEqual(self.config()["dock"][key], value)
                self.assertIs(type(self.config()["dock"][key]), type(value))
                self.assertEqual(json.loads(runtime.read_text())["dock"][key], value)
        _, output = self.run_cli("list", "--settings")
        self.assertEqual(json.loads(output)["dock"], {"enabled": False, "position": "left", "autohide": False})

    def test_dock_settings_reject_invalid_values_without_writing(self):
        self.assertEqual(self.run_cli("appearance", "dock.enabled", "true")[0], 0, self.err.getvalue())
        path = self.root / "config/swayshell/config.json"
        before = path.read_bytes()
        for key, value in (("dock.enabled", "si"), ("dock.enabled", "True"), ("dock.position", "center"),
                           ("dock.autohide", "1"), ("dock.size", "1")):
            with self.subTest(key=key, value=value):
                self.assertNotEqual(self.run_cli("appearance", key, value)[0], 0)
                self.assertEqual(path.read_bytes(), before)
        for dock in ({"size": 1}, {"enabled": "false"}, {"autohide": 0}, {"position": []}, [], None):
            with self.subTest(dock=dock):
                path.write_text(json.dumps({"dock": dock}))
                invalid = path.read_bytes()
                self.assertNotEqual(self.run_cli("appearance", "dock.enabled", "true")[0], 0)
                self.assertEqual(path.read_bytes(), invalid)

    def test_config_without_dock_stays_valid_and_is_not_rewritten(self):
        path = self.root / "config/swayshell/config.json"
        path.parent.mkdir(parents=True)
        path.write_text('{"version": 1}')
        self.assertEqual(self.run_cli("apply")[0], 0, self.err.getvalue())
        self.assertEqual(path.read_text(), '{"version": 1}')
        runtime = json.loads((self.root / "state/swayshell/resolved.json").read_text())
        self.assertEqual(runtime["dock"], {"enabled": False, "position": "bottom", "autohide": False})

    def test_color_refresh_failure_warns_after_publishing_both_files(self):
        attempts = (
            ("appearance", "accent", "#aabbcc"),
            ("apply", "--appearance", "accent", "#bbccdd"),
            ("appearance", "accent", "#ccddee"),
        )
        failures = (subprocess.CompletedProcess([], 1), OSError(), subprocess.TimeoutExpired([], 10))
        runtime_path = self.root / "state/swayshell/resolved.json"
        for args, failure in zip(attempts, failures, strict=True):
            with self.subTest(args=args):
                def refresh(command, *, args=args, failure=failure, **options):
                    self.assertEqual(command[1:], [str(ROOT / "scripts/sway-autostart.py"), "--colors-only"])
                    self.assertEqual(self.config()["bar"]["accent"], args[-1])
                    self.assertEqual(json.loads(runtime_path.read_text())["bar"]["accent"], args[-1])
                    if isinstance(failure, Exception):
                        raise failure
                    return failure

                code, _ = self.run_cli(*args, refresh=refresh)
                self.assertEqual(code, 0, self.err.getvalue())
                self.assertIn(CLI["t"]("cli.sway_colors_failed"), self.err.getvalue())

    def test_color_must_be_rrggbb(self):
        for bad in ("#abc", "aabbcc", "#gggggg", "#aabbccdd", "red", "", "#aabbcc;x"):
            with self.subTest(value=bad), self.assertRaises(ConfigError):
                change_appearance({}, [("accent", bad)])
        for good in ("#AABBCC", "#a1b2c3", "auto"):
            self.assertEqual(change_appearance({}, [("accent", good)])["bar"]["accent"], good)
        code, _ = self.run_cli("apply", "--appearance", "accent", "#abc")
        self.assertNotEqual(code, 0)
        self.assertFalse((self.root / "config/swayshell/config.json").exists())

    def test_unknown_key_duplicates_and_unknown_modules_are_rejected(self):
        for fields in ([("bogus", "x")], [("accent", "auto"), ("accent", "auto")], [("panelMode", "neon")]):
            with self.subTest(fields=fields), self.assertRaises(ConfigError):
                change_appearance({}, fields)
        code, _ = self.run_cli("apply", "--disable", "no-such-module")
        self.assertNotEqual(code, 0)

    def test_settings_module_is_retired_and_cannot_be_toggled(self):
        # Ajustes y Acerca de se retiraron de la barra: viven en el menú de inicio.
        for module in ("settings", "about"):
            with self.subTest(module=module):
                self.assertNotEqual(self.run_cli("apply", "--disable", module)[0], 0)
                self.assertNotEqual(self.run_cli("enable", module)[0], 0)

    def test_i18n_parity_for_settings_keys(self):
        spanish = json.loads((ROOT / "i18n/es.json").read_text())
        english = json.loads((ROOT / "i18n/en.json").read_text())
        self.assertEqual(spanish.keys(), english.keys())
        used = set()
        for path in SETTINGS.glob("*.qml"):
            used.update(re.findall(r'I18n\.t\("([^"]+)"', path.read_text()))
        used = {key for key in used if not key.endswith("_")}
        self.assertFalse(used - spanish.keys(), sorted(used - spanish.keys()))

    def test_qml_uses_theme_not_hardcoded_style(self):
        for path in SETTINGS.glob("*.qml"):
            source = path.read_text()
            with self.subTest(file=path.name):
                self.assertIsNone(re.search(r'"#[0-9a-fA-F]{3,8}"', source))
                self.assertIsNone(re.search(r'font\.family:\s*"', source))
                self.assertIsNone(re.search(r'(?:radius|border\.width|pixelSize):\s*\d', source))
                self.assertNotIn("sudo", source)

    def test_appearance_lives_only_in_start_menu(self):
        self.assertFalse((SETTINGS / "Appearance.qml").exists())
        self.assertNotIn("appearance", (SETTINGS / "Panel.qml").read_text().lower())
        menu = (ROOT / "shell/modules/startmenu/Panel.qml").read_text()
        for key in ("theme", "accent", "style", "background.mode"):
            self.assertIn(f'key: "{key}"', menu)
        self.assertNotIn('key: "background.color"', menu)
        self.assertNotIn('key: "theme.source"', menu)
        self.assertNotIn("startmenu.theme_source", menu)
        self.assertIn('"groups"', menu)

    def test_timezone_goes_through_maintenance_terminal(self):
        source = (SETTINGS / "Panel.qml").read_text()
        self.assertIn('maintenance.run("timezone"', source)
        self.assertNotIn("set-timezone", source)

    def test_node_suite(self):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node no disponible")
        result = subprocess.run([node, str(ROOT / "tests/unit/settings.test.js")],  # noqa: S603 - resolved node, fixed local test
                                capture_output=True, text=True, timeout=60, check=False)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
