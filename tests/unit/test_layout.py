"""Positions, CLI transactions, and the runtime consumer's shared contract."""
import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

CLI = runpy.run_path(str(ROOT / "bin/swayshellctl"))
from swayshell.config import ConfigError, atomic_json, load_json, validate_config
from swayshell.manifest import discover
from swayshell.resolve import module_layout, resolve

GLOBALS = CLI["main"].__globals__
from tests.unit.probe_process import run_in_group


class LayoutTests(unittest.TestCase):
    def setUp(self):
        self.modules, self.errors = discover(ROOT / "shell/modules", official_roots=(ROOT / "shell/modules",))
        self.defaults = validate_config(load_json(ROOT / "config/config.default.json"))

    def test_fresh_layout_enables_only_the_requested_controls(self):
        runtime, report = resolve(self.defaults, self.modules, self.errors, {}, installed=lambda _: True)
        self.assertEqual(runtime["layout"], {
            "left": [["startmenu"], ["workspaces"]],
            "center-left": [],
            "center": [["brightness"], ["nightlight"], ["clock"]],
            "center-right": [],
            "right": [["cpu"], ["memory"], ["display"], ["bluetooth"], ["network"], ["audio"], ["battery"]],
        })
        expected_order = [
            "startmenu", "workspaces",
            "brightness", "nightlight", "clock",
            "cpu", "memory", "display", "bluetooth", "network", "audio", "battery",
        ]
        enabled = {row["id"] for row in report if row.get("enabled")}
        self.assertEqual(enabled, set(expected_order))
        disabled = set(self.modules) - set(expected_order)
        self.assertTrue({"gpu", "power", "quicksettings", "tasks", "temperature", "tray", "vpn"} <= disabled)
        for row in report:
            if row["id"] in disabled:
                self.assertIs(row.get("enabled"), False)
                self.assertEqual(row["status"], "disabled")
                self.assertNotIn(row["id"], runtime["modules"])
        report_ids = [row["id"] for row in report]
        expected_report_order = expected_order[:2] + ["systemmenu", "tasks"] + expected_order[2:]
        self.assertEqual(report_ids[:len(expected_report_order)], expected_report_order)
        editor_layout, _ = module_layout(self.defaults, self.modules, self.errors, edit_groups=True)
        self.assertEqual(editor_layout["left"], [["startmenu"], ["workspaces"], ["systemmenu"], ["tasks"]])
        self.assertEqual(editor_layout["center-left"], [])
        self.assertEqual(editor_layout["center"], [["brightness"], ["nightlight"], ["clock"]])
        self.assertEqual(editor_layout["center-right"], [])
        self.assertEqual(editor_layout["right"][:7],
                         [["cpu"], ["memory"], ["display"], ["bluetooth"], ["network"], ["audio"], ["battery"]])
        editor_order = [member for section in ("left", "center-left", "center", "center-right", "right")
                        for group in editor_layout[section] for member in group]
        self.assertEqual(editor_order, report_ids)

    def test_display_is_on_by_default_in_every_design_and_a_saved_choice_wins(self):
        for name in (None, *CLI["ARRANGEMENTS"]):
            for saved, expected in ({}, True), ({"modules": {"display": {"enabled": False}}}, False):
                with self.subTest(design=name, saved=saved):
                    config = validate_config(saved, self.defaults) if saved else self.defaults
                    if name is not None:
                        layout, _ = module_layout(config, self.modules, self.errors, edit_groups=True)
                        config = validate_config(
                            CLI["arrange_bar"](CLI["ARRANGEMENTS"][name], config, layout), self.defaults)
                    runtime, _ = resolve(config, self.modules, self.errors, {}, installed=lambda _: True)
                    self.assertEqual("display" in runtime["modules"], expected)
                    shown = {key for groups in runtime["layout"].values() for group in groups for key in group}
                    self.assertEqual("display" in shown, expected)

    def test_settings_list_uses_default_bar_order_and_keeps_existing_config_intact(self):
        expected_order = [
            "startmenu", "workspaces",
            "brightness", "nightlight", "clock",
            "cpu", "memory", "display", "bluetooth", "network", "audio", "battery",
        ]
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            env = {"XDG_CONFIG_HOME": str(directory / "config"),
                   "XDG_STATE_HOME": str(directory / "state")}

            def list_settings():
                with patch("sys.argv", ["swayshellctl", "list", "--settings"]), \
                        patch.dict(os.environ, env, clear=True), \
                        patch.dict(GLOBALS, package_installed=lambda _: True), \
                        redirect_stdout(StringIO()) as output:
                    self.assertEqual(CLI["main"](), 0)
                return json.loads(output.getvalue())

            fresh = list_settings()
            self.assertEqual(fresh["barLayout"]["left"], [["startmenu"], ["workspaces"], ["systemmenu"], ["tasks"]])
            self.assertEqual(fresh["barLayout"]["center"], [["brightness"], ["nightlight"], ["clock"]])
            self.assertEqual(fresh["barLayout"]["right"][:7],
                             [["cpu"], ["memory"], ["display"], ["bluetooth"], ["network"], ["audio"], ["battery"]])
            expected_report_order = expected_order[:2] + ["systemmenu", "tasks"] + expected_order[2:]
            self.assertEqual([row["id"] for row in fresh["modules"][:len(expected_report_order)]],
                             expected_report_order)
            self.assertEqual([row["id"] for row in fresh["modules"] if row.get("enabled")], expected_order)
            self.assertIs(next(row for row in fresh["modules"] if row["id"] == "tasks")["enabled"], False)
            self.assertTrue(all(not row.get("enabled") for row in fresh["modules"][len(expected_report_order):]))

            user_config = directory / "config/swayshell/config.json"
            atomic_json(user_config, {
                "layout": {"left": [["workspaces"]], "center": [["clock"]], "right": [["audio"]]},
                "modules": {"audio": {"enabled": True}},
            })
            existing = list_settings()
            self.assertEqual(existing["barLayout"]["left"], [["workspaces"], ["systemmenu"], ["tasks"]])
            self.assertEqual(existing["barLayout"]["center"], [["clock"]])
            self.assertEqual(existing["barLayout"]["right"][0], ["audio"])
            self.assertEqual({row["id"] for row in existing["modules"] if row.get("enabled")},
                             {"workspaces", "clock", "audio"})

    def test_existing_configuration_preserves_implicit_and_explicit_layouts(self):
        raw = {"modules": {"audio": {"enabled": True}}}
        with tempfile.TemporaryDirectory() as directory, patch.dict(GLOBALS, package_installed=lambda _: True):
            for layout in (None, {"right": [["audio"]], "center": [["workspaces", "clock"]]}):
                with self.subTest(layout=layout):
                    config = raw if layout is None else {**raw, "layout": layout}
                    runtime, report, changed = CLI["configuration"](config, self.defaults, Path(directory), "apply")
                    self.assertEqual(runtime["layout"]["right"], [["audio"]])
                    self.assertEqual(runtime["layout"]["left"], [["workspaces"]] if layout is None else [])
                    self.assertEqual(runtime["layout"]["center"], [["clock"]] if layout is None else
                                     [["workspaces", "clock"]])
                    self.assertEqual(runtime["bar"]["background"], {"mode": "transparent", "color": "auto"})
                    self.assertEqual({row["id"] for row in report if row.get("enabled")},
                                     {"workspaces", "clock", "audio"})
                    self.assertIsNone(changed)

    def test_partial_overrides_and_equal_orders_are_deterministic(self):
        raw = {"modules": {"clock": {"section": "left", "order": 0}}}
        config = validate_config(raw, self.defaults)
        layout, positions = module_layout(config, self.modules)
        reverse, _ = module_layout(config, dict(reversed(list(self.modules.items()))))
        self.assertEqual(layout, reverse)
        self.assertEqual(layout["left"], [["startmenu"], ["clock"], ["workspaces"], ["systemmenu"], ["tasks"]])
        self.assertEqual(positions["audio"]["section"], "right")
        runtime, report = resolve(config, self.modules, self.errors, {})
        self.assertEqual(runtime["layout"]["left"], [["clock"], ["workspaces"]])
        self.assertEqual(next(row for row in report if row["id"] == "clock")["order"], 0)
        self.assertEqual(raw, {"modules": {"clock": {"section": "left", "order": 0}}})

    def test_section_override_without_order_goes_last_without_splitting_islands(self):
        original = module_layout(self.defaults, self.modules)[0]
        for target in ("left", "right"):
            with self.subTest(target=target):
                config = validate_config({"modules": {"clock": {"section": target}}}, self.defaults)
                layout, positions = module_layout(config, self.modules)
                self.assertEqual(layout[target][-1], ["clock"])
                self.assertEqual(layout[target][:-1], original[target])
                self.assertGreater(positions["clock"]["order"],
                                   max(positions[key]["order"] for key in self.modules
                                       if key != "clock" and positions[key]["section"] == target))
                self.assertNotIn("clock", [module for island in layout["center"] for module in island])

    def test_relocated_order_never_exceeds_the_schema_maximum(self):
        top = 2147483647
        raw = {"modules": {"workspaces": {"section": "right", "order": top},
                           "clock": {"section": "right"}}}
        config = validate_config(raw, self.defaults)
        layout, positions = module_layout(config, self.modules)
        self.assertEqual(positions["workspaces"]["order"], top)
        self.assertEqual(positions["clock"]["order"], top)
        self.assertTrue(all(0 <= item["order"] <= top for item in positions.values()))
        # Ties resolve deterministically and the result still validates when written back.
        self.assertEqual(layout, module_layout(config, dict(reversed(list(self.modules.items()))))[0])
        runtime, report = resolve(config, self.modules, self.errors, {})
        self.assertTrue(all(row["order"] <= top for row in report if "order" in row))
        self.assertTrue(all(entry["order"] <= top for entry in runtime["modules"].values()))

    def test_legacy_islands_and_manifest_fallback(self):
        config = validate_config({"layout": {"center": [["clock", "workspaces"]]}})
        layout, positions = module_layout(config, self.modules)
        self.assertEqual(layout["center"], [["clock", "workspaces"]])
        self.assertEqual(positions["audio"]["section"], "right")
        partial = validate_config({"layout": {"left": [["clock"]]}}, self.defaults)
        self.assertEqual(module_layout(partial, self.modules)[0]["left"],
                         [["clock"], ["systemmenu"], ["tasks"], ["workspaces"]])
        config = validate_config({}, self.defaults)
        self.assertEqual(module_layout(config, self.modules)[0]["center"],
                         [["brightness"], ["nightlight"], ["clock"]])

    def test_invalid_positions_and_unknown_ids_fail(self):
        for field, values in (("section", (None, True, 0, [], {}, "Left", "")),
                              ("order", (None, True, -1, 1.5, "1", [], {}, 2147483648))):
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(ConfigError):
                    validate_config({"modules": {"clock": {field: value}}})
        with self.assertRaises(ConfigError):
            module_layout(validate_config({"modules": {"unknown": {"section": "left"}}}), self.modules)

    def test_pills_group_nonadjacent_modules_by_section_and_survive_move(self):
        raw = {"bar": {"style": "gotas", "groups": [["clock", "workspaces", "cpu"], ["add-on"]]},
               "layout": {"left": [["clock"], ["memory"], ["workspaces"]], "right": [["cpu"]]}}
        config = validate_config(raw, self.defaults)
        layout, _ = module_layout(config, self.modules)
        self.assertEqual(layout["left"], [["clock", "workspaces"], ["memory"], ["systemmenu"], ["tasks"]])
        self.assertEqual(layout["right"][0], ["cpu"])
        runtime, _ = resolve(config, self.modules, self.errors, {})
        self.assertEqual(runtime["layout"]["left"], [["clock", "workspaces"]])
        changed, layout = self.move(raw, "workspaces", "left", after="memory", new_island=True)
        self.assertEqual(layout["left"], [["clock"], ["memory"], ["workspaces"], ["systemmenu"], ["tasks"]])
        self.assertIn(["add-on"], changed["bar"]["groups"])
        changed, layout = self.move(raw, "workspaces", "right", before="cpu", whole_group=True)
        self.assertEqual(layout["left"], [["memory"], ["systemmenu"], ["tasks"]])
        self.assertEqual(layout["right"][:2], [["clock", "workspaces"], ["cpu"]])
        self.assertIn(["add-on"], changed["bar"]["groups"])

    def test_cli_moves_orders_lists_and_preserves_bytes_on_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            config = directory / "config/swayshell/config.json"
            state = directory / "state/swayshell/resolved.json"
            raw = {"modules": {"clock": {"settings": {"show-date": True}}}}
            atomic_json(config, raw)
            env = {"XDG_CONFIG_HOME": str(directory / "config"),
                   "XDG_STATE_HOME": str(directory / "state")}

            def command(*args):
                with patch("sys.argv", ["swayshellctl", *args]), redirect_stdout(StringIO()) as output:
                    result = CLI["main"]()
                self.assertEqual(result, 0)
                return output.getvalue()

            with patch.dict(os.environ, env, clear=True), patch.dict(
                GLOBALS, revision=lambda *args: None, service_active=lambda: False,
            ):
                command("move", "workspaces", "center", "--after", "clock")
                self.assertEqual(load_json(state)["layout"]["center"], [["clock", "workspaces"]])
                command("move", "workspaces", "center", "--before", "clock")
                self.assertEqual(load_json(state)["layout"]["center"], [["workspaces", "clock"]])
                command("move", "clock", "center", "--index", "0")
                self.assertEqual(load_json(state)["layout"]["center"], [["clock", "workspaces"]])
                command("move", "workspaces", "center", "--after", "clock", "--new-island")
                self.assertEqual(load_json(state)["layout"]["center"], [["clock"], ["workspaces"]])
                command("move", "clock", "right")
                self.assertEqual(load_json(state)["layout"]["right"], [["clock"]])
                self.assertEqual(load_json(config)["modules"]["clock"]["settings"], {"show-date": True})
                self.assertNotIn("enabled", load_json(config).get("modules", {}).get("audio", {}))
                listed = json.loads(command("list", "--json"))
                self.assertEqual(next(row for row in listed if row["id"] == "clock")["section"], "right")
                self.assertRegex(command("list"), r"right index=\d+ order=")
                # `list` shows the very slot `move --index` takes: moving there is a no-op.
                command("move", "clock", "right", "--index", "0")
                rows = {row["id"]: row for row in json.loads(command("list", "--json"))}
                self.assertEqual(rows["clock"]["index"], 0)
                self.assertEqual(sorted(row["index"] for row in rows.values() if row.get("section") == "right"),
                                 list(range(sum(1 for row in rows.values() if row.get("section") == "right"))))
                slot = rows["clock"]["index"]
                command("move", "clock", "right", "--index", str(slot))
                self.assertEqual(
                    {row["id"]: row["index"] for row in json.loads(command("list", "--json")) if "index" in row},
                    {key: row["index"] for key, row in rows.items() if "index" in row})
                for arguments in (("unknown", "left"), ("clock", "left", "--before", "unknown"),
                                  ("clock", "left", "--after", "clock"),
                                  ("clock", "left", "--before", "workspaces"),
                                  ("clock", "left", "--index", "-1"),
                                  ("clock", "left", "--index", "999")):
                    previous = config.read_bytes(), state.read_bytes()
                    with self.subTest(arguments=arguments), self.assertRaises(ConfigError):
                        command("move", *arguments)
                    self.assertEqual((config.read_bytes(), state.read_bytes()), previous)
                before = config.read_bytes(), state.read_bytes()
                with patch.dict(GLOBALS, revision=lambda *args: "old",
                                wait_for_revision=lambda *args: (_ for _ in ()).throw(ConfigError("timeout"))), \
                        self.assertRaises(ConfigError):
                    command("move", "clock", "center")
                self.assertEqual((config.read_bytes(), state.read_bytes()), before)
                command("move", "clock", "center-left")
                command("move", "workspaces", "center-right")
                layout = load_json(state)["layout"]
                self.assertEqual(layout["center-left"], [["clock"]])
                self.assertEqual(layout["center-right"], [["workspaces"]])
                rows = {row["id"]: row for row in json.loads(command("list", "--json"))}
                self.assertEqual((rows["clock"]["section"], rows["clock"]["index"]), ("center-left", 0))
                self.assertEqual((rows["workspaces"]["section"], rows["workspaces"]["index"]), ("center-right", 0))
                self.assertIn("[center-right index=0 order=0]", command("list"))
                command("move", "workspaces", "center-left", "--after", "clock")
                command("enable", "audio")
                command("move", "workspaces", "right", "--before", "audio", "--group")
                layout = load_json(state)["layout"]
                audio_group = next(i for i, group in enumerate(layout["right"]) if "audio" in group)
                self.assertGreater(audio_group, 0)
                self.assertEqual(layout["right"][audio_group - 1], ["clock", "workspaces"])
                self.assertEqual(layout["center-left"], [])

    def test_broken_manifest_keeps_the_same_index_for_list_and_move(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            broken = directory / "modules"
            shutil.copytree(ROOT / "shell/modules", broken)
            (broken / "audio/module.json").write_text("{", encoding="utf-8")
            config = directory / "config/swayshell/config.json"
            atomic_json(config, {"layout": {"right": [["audio", "network", "clock"]]}})
            env = {"XDG_CONFIG_HOME": str(directory / "config"),
                   "XDG_STATE_HOME": str(directory / "state")}

            def command(*args):
                with patch("sys.argv", ["swayshellctl", *args]), redirect_stdout(StringIO()) as output:
                    self.assertEqual(CLI["main"](), 0)
                return output.getvalue()

            with patch.dict(os.environ, env, clear=True), patch.dict(
                GLOBALS, discover=lambda *_, **__: discover(broken),
                revision=lambda *args: None, service_active=lambda: False,
            ):
                rows = {row["id"]: row for row in json.loads(command("list", "--json"))}
                self.assertEqual(rows["audio"]["status"], "error")
                self.assertEqual(rows["network"]["status"], "disabled")
                self.assertEqual([rows[key]["index"] for key in ("audio", "network", "clock")], [0, 1, 2])
                command("move", "clock", "right", "--index", str(rows["clock"]["index"]))
                self.assertEqual(load_json(config)["layout"]["right"][0], ["audio", "network", "clock"])
                self.assertEqual(json.loads(command("list", "--json")), list(rows.values()))

    def test_theme_source_is_independent_of_the_bar_look(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            for raw in ({}, {"theme": "catppuccin-mocha"}):
                runtime, _, _ = CLI["configuration"](raw, self.defaults, home, "apply")
                self.assertEqual(runtime["themeSource"], "swayshell")
            runtime, _, changed = CLI["configuration"](
                {"bar": {"look": "catppuccin"}}, self.defaults, home, "appearance",
                appearance=[("theme.source", "builtin")],
            )
            self.assertEqual(runtime["bar"]["look"], "catppuccin")
            self.assertEqual(runtime["themeSource"], "builtin")
            self.assertEqual(changed["theme"], {"source": "builtin"})

    def test_local_palette_prefers_palette_json_and_falls_back_to_theme_json(self):
        from swayshell.config import palette_overrides

        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            legacy = home / "theme.json"
            legacy.write_text('{"text": "#112233"}', encoding="utf-8")
            palette = home / "palette.json"
            palette.write_text('{"accent": "#aabbcc", "base": "invalid"}', encoding="utf-8")
            self.assertEqual(palette_overrides("builtin", home), {})
            self.assertEqual(palette_overrides("swayshell", home), {"accent": "#aabbcc"})
            palette.unlink()
            self.assertEqual(palette_overrides("swayshell", home), {"text": "#112233"})

    def test_move_without_anchor_preserves_hidden_modules_in_inner_section(self):
        raw = {"layout": {"center-left": [["cpu", "memory"]], "center": [["clock"]]}}
        changed, layout = self.move(raw, "clock", "center-left")
        self.assertEqual(layout["center-left"], [["cpu", "memory"], ["clock"]])
        runtime, report = resolve(validate_config(changed, self.defaults), self.modules, self.errors, {})
        self.assertEqual(runtime["layout"]["center-left"], [["clock"]])
        self.assertEqual(next(row for row in report if row["id"] == "clock")["index"], 2)

    def move(self, raw, module_id, section, **placement):
        original = deepcopy(raw)
        changed = CLI["move_module"](
            raw, validate_config(raw, self.defaults), self.modules, self.errors,
            module_id, section, defaults=self.defaults, **placement,
        )
        self.assertEqual(raw, original)
        layout, _ = module_layout(validate_config(changed, self.defaults), self.modules, self.errors)
        return changed, layout

    def test_move_keeps_destination_islands_and_only_pins_what_is_needed(self):
        raw = {"layout": {"left": [["workspaces"]], "center": [["clock"]],
                          "right": [["audio", "network"], ["battery"]]},
               "modules": {"audio": {"enabled": True, "settings": {"step": 5}}}}
        changed, layout = self.move(raw, "cpu", "right", after="audio")
        self.assertEqual(layout["right"][:2], [["audio", "cpu", "network"], ["battery"]])
        self.assertEqual(changed["modules"], raw["modules"])  # no section/order overrides added
        self.assertEqual(changed["layout"]["left"], [["workspaces"]])
        # Modules never listed stay implicit instead of freezing the whole section.
        listed = {key for groups in changed["layout"].values() for group in groups for key in group}
        self.assertEqual(listed, {"workspaces", "clock", "audio", "cpu", "network", "battery"})
        self.assertEqual(self.move(raw, "cpu", "right", before="network")[1]["right"][:2],
                         [["audio", "cpu", "network"], ["battery"]])
        self.assertEqual(self.move(raw, "cpu", "right", before="audio")[1]["right"][:2],
                         [["cpu", "audio", "network"], ["battery"]])
        self.assertEqual(self.move(raw, "cpu", "right", after="battery")[1]["right"][:2],
                         [["audio", "network"], ["battery", "cpu"]])

    def test_move_group_keeps_disabled_members_and_preserves_group_boundaries(self):
        raw = {
            "layout": {"left": [["clock", "workspaces"], ["startmenu"]],
                       "right": [["audio", "network"]]},
            "modules": {"workspaces": {"enabled": False}, "audio": {"enabled": True},
                        "network": {"enabled": True}},
        }
        changed, layout = self.move(raw, "clock", "left", after="startmenu", whole_group=True)
        self.assertEqual(layout["left"], [["startmenu"], ["clock", "workspaces"], ["systemmenu"], ["tasks"]])
        changed, layout = self.move(changed, "clock", "right", before="network", whole_group=True)
        self.assertEqual(layout["left"], [["startmenu"], ["systemmenu"], ["tasks"]])
        self.assertEqual(layout["right"][:2], [["clock", "workspaces"], ["audio", "network"]])
        self.assertEqual(changed["modules"], raw["modules"])
        runtime, _ = resolve(validate_config(changed, self.defaults), self.modules, self.errors, {})
        self.assertEqual(runtime["layout"]["right"][:2], [["clock"], ["audio", "network"]])

    def test_move_new_island_index_and_leaving_an_island(self):
        raw = {"layout": {"left": [["workspaces"]], "center": [["clock"]],
                          "right": [["audio", "network"], ["battery"]]}}
        for placement, expected in (
            ({"after": "audio", "new_island": True}, [["audio", "network"], ["cpu"], ["battery"]]),
            ({"before": "network", "new_island": True}, [["cpu"], ["audio", "network"], ["battery"]]),
            ({"before": "audio", "new_island": True}, [["cpu"], ["audio", "network"], ["battery"]]),
            ({"index": 1}, [["audio", "cpu", "network"], ["battery"]]),
            ({"index": 2}, [["audio", "network", "cpu"], ["battery"]]),
            ({"index": 0}, [["cpu", "audio", "network"], ["battery"]]),
            ({"index": 3}, [["audio", "network"], ["battery", "cpu"]]),
            ({"index": 2, "new_island": True}, [["audio", "network"], ["cpu"], ["battery"]]),
            ({"index": 3, "new_island": True}, [["audio", "network"], ["battery"], ["cpu"]]),
        ):
            with self.subTest(placement=placement):
                layout = self.move(raw, "cpu", "right", **placement)[1]["right"]
                self.assertEqual(layout[:len(expected)], expected)
        # Without a placement the module closes the section in its own island.
        layout = self.move(raw, "cpu", "right")[1]["right"]
        self.assertEqual((layout[:2], layout[-1]), ([["audio", "network"], ["battery"]], ["cpu"]))
        # An island loses the moved member without being split.
        layout = self.move(raw, "network", "left", after="workspaces")[1]
        self.assertEqual((layout["left"], layout["right"][:2]),
                         ([["workspaces", "network"], ["systemmenu"], ["tasks"]], [["audio"], ["battery"]]))
        layout = self.move(raw, "audio", "right", after="battery")[1]
        self.assertEqual(layout["right"][:2], [["network"], ["battery", "audio"]])
        for placement in ({"index": 1, "new_island": True}, {"after": "clock"}, {"index": 99},
                          {"before": "unknown"}, {"index": 1, "after": "audio"}):
            with self.subTest(placement=placement), self.assertRaises(ConfigError):
                self.move(raw, "cpu", "right", **placement)

    def test_move_replaces_old_overrides(self):
        raw = {"layout": {"center": [["clock", "workspaces"]]},
               "modules": {"clock": {"section": "left", "order": 4}, "workspaces": {"order": 0}}}
        changed, layout = self.move(raw, "audio", "left", after="clock")
        self.assertNotIn("modules", changed)
        self.assertEqual(layout["left"], [["systemmenu"], ["tasks"], ["clock", "audio"]])
        self.assertEqual(layout["center"], [["workspaces"]])

    def test_configuration_failure_does_not_mutate_input(self):
        raw = {"modules": {"clock": {"enabled": True}}}
        original = deepcopy(raw)
        with self.assertRaises(ConfigError):
            CLI["configuration"](raw, self.defaults, ROOT, "move", "clock",
                                 {"section": "left", "index": -1})
        self.assertEqual(raw, original)

    @unittest.skipUnless(shutil.which("node"), "node requerido")
    def test_node_layout_contract(self):
        subprocess.run(  # noqa: S603 - fixed local test, executable resolved on PATH
            [shutil.which("node"), str(ROOT / "tests/unit/layout.test.js")], check=True,
            capture_output=True, text=True, timeout=60,
        )

    @unittest.skipUnless(shutil.which("quickshell") or shutil.which("qs"), "quickshell requerido")
    def test_five_section_geometry_with_multiple_modules(self):
        source = (ROOT / "shell/shell.qml").read_text()
        section = source[source.index("    component Section: Item {"):].rsplit("\n}", 1)[0]
        section = section.replace("Theme.", "Core.Theme.")
        sections = source[source.index("            Section {"):source.index("            BarDrag {")]
        sections = sections.replace("Theme.", "Core.Theme.")
        fixture_islands = {"left": '[["clock"], ["workspaces"]]', "center-left": "%INNER%",
                           "center": "%ISLANDS%", "center-right": "%INNER%",
                           "right": '[["clock"], ["workspaces"]]'}
        for name, islands in fixture_islands.items():
            accessor = f".{name}" if "-" not in name else f'["{name}"]'
            sections = sections.replace(f"islands: root.runtime.layout{accessor}\n", f"islands: {islands}\n")
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            core = directory / "core"
            core.mkdir()
            for name in ("Theme.qml", "Resolved.js", "DragModel.js"):
                shutil.copy(ROOT / "shell/core" / name, core)
            (core / "qmldir").write_text("module qs.core\nsingleton Theme 1.0 Theme.qml\n")
            qml = '''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core as Core
import "core/DragModel.js" as DragModel
import "core/Resolved.js" as Resolved
ShellRoot {
    id: root
    property var runtime: ({modules: {clock: {id: "clock"}, workspaces: {id: "workspaces"}, extra: {id: "extra"}}})
    property var services: ({})
    signal panelRequested(string moduleId, string output)
    Component.onCompleted: {
        Core.Theme.barLook = "%LOOK%";
        Core.Theme.barStyle = "%STYLE%";
        stage.active = true;
    }
    component ModuleHost: Item {
        property var entry
        property var screen
        property var services
        property bool suppressClick
        property bool vertical
        property string barPosition: "top"
        property int barMargin: 0
        property bool wanted: true
        property var replaces: []
        property bool replaced: false
        property bool menuOpen: false
        signal panelRequested()
        function openPanel() {}
        implicitWidth: 50
        implicitHeight: 50
    }
    component DragSource: Item {
        property var controller
        property string moduleId
        property Item groupItem
    }
    Window {
        visible: true
        width: 1000
        height: 1000
        Loader {
        id: stage
        active: false
        sourceComponent: Item {
            id: bar
            property bool vertical: false
            property string position: "top"
            readonly property int outerMargin: 0
            readonly property real length: vertical ? height : width
            width: vertical ? 26 : %WIDTH%
            height: vertical ? %WIDTH% : 26
            property var modelData: ({name: "test"})
            property var barDrag: null
            property var replacedModules: []
            property alias center: centerSection
            property var sections: [leftSection, centerLeftSection, centerSection, centerRightSection, rightSection]
            %SECTIONS%
        }
        }
    }
    Timer {
        interval: 100; running: true; repeat: true
        onTriggered: {
            const bar = stage.item;
            const centerSection = stage.item.center;
            const hosts = [], islands = [];
            const walk = item => {
                for (const child of item.children) {
                    if (child.fits !== undefined && child.visible)
                        (child.entry !== undefined ? hosts : islands).push(child);
                    walk(child);
                }
            };
            walk(centerSection);
            const positions = hosts.map(host => host.mapToItem(centerSection, 0, 0));
            console.log("RESULT " + JSON.stringify({length: centerSection.length, start: centerSection.start,
                cross: bar.vertical ? centerSection.width : centerSection.height,
                wanted: centerSection.wanted, max: centerSection.maxLength,
                hosts: hosts.length, islands: islands.length, ids: hosts.map(host => host.entry.id),
                positions: positions.map(point => bar.vertical ? point.y : point.x),
                bounds: bar.sections.map(item => [item.start, item.length, item.maxLength])}));
            if (bar.vertical)
                Qt.quit();
            else
                bar.vertical = true;
        }
    }
'''+section+'\n}\n'
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": temporary,
                   "XDG_CACHE_HOME": temporary, "XDG_CONFIG_HOME": temporary}
            # (Look, flat, length, layout) -> (limit, visible modules, visible islands, used length).
            # Modules are 50px along either axis.
            # A centre that cannot hold even its first module hides it: never overlap the sides.
            three = '[["clock"], ["workspaces"], ["extra"]]'
            single = '[["clock", "workspaces", "extra"]]'
            expected = {
                ("catppuccin", False, 400, three): (144, 2, 2, 120),
                ("catppuccin", False, 300, three): (44, 0, 0, 0),
                ("catppuccin", True, 380, three): (144, 2, 1, 110),
                ("catppuccin", True, 280, three): (44, 0, 0, 0),
                ("catppuccin", False, 400, single): (144, 2, 1, 110),
                ("catppuccin", False, 300, single): (44, 0, 0, 0),
                ("catppuccin", True, 380, single): (144, 2, 1, 110),
                ("catppuccin", True, 280, single): (44, 0, 0, 0),
                ("swayshell", False, 380, three): (132, 2, 1, 116),
                ("swayshell", False, 280, three): (32, 0, 0, 0),
                ("swayshell", False, 900, three): (652, 3, 1, 166),
            }
            for (look, flat, width, shape), (maximum, hosts, islands, centre) in expected.items():
                with self.subTest(look=look, flat=flat, width=width, islands=shape):
                    path = directory / "shell.qml"
                    path.write_text(qml.replace("%LOOK%", look).replace("%STYLE%", "flat" if flat else "islands")
                                    .replace("%WIDTH%", str(width)).replace("%SECTIONS%", sections)
                                    .replace("%ISLANDS%", shape).replace("%INNER%", three))
                    result = run_in_group(
                        [shutil.which("quickshell") or shutil.which("qs"), "-p", str(path), "--no-color"],
                        env=env, timeout=15,
                    )
                    output = result.stdout + result.stderr
                    self.assertEqual(result.returncode, 0, output)
                    for error in ("ReferenceError", "TypeError", "Binding loop"):
                        self.assertNotIn(error, output)
                    horizontal, actual = [json.loads(line.split("RESULT ", 1)[1]) for line in output.splitlines()
                                          if "RESULT " in line]
                    self.assertEqual(actual, horizontal)
                    self.assertEqual(actual["cross"], 26)
                    self.assertEqual(actual["ids"], ["clock", "workspaces", "extra"][:hosts])
                    self.assertEqual(actual["positions"], sorted(set(actual["positions"])))
                    self.assertTrue(actual["wanted"])
                    self.assertEqual((actual["max"], actual["hosts"], actual["islands"], actual["length"]),
                                     (maximum, hosts, islands, centre))
                    self.assertEqual(actual["start"], (width - actual["length"]) / 2)
                    last_end = 0
                    for start, visible, maximum in actual["bounds"]:
                        self.assertLessEqual(visible, maximum)
                        self.assertGreaterEqual(start, last_end)
                        last_end = start + visible
                    self.assertLessEqual(last_end, width)
                    if width == 900:
                        self.assertTrue(all(visible > 0 for _, visible, _ in actual["bounds"]))
