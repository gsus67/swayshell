import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

sys.path.insert(0, str(ROOT / "lib"))

from swayshell.config import ConfigError, atomic_json, load_json, validate_config
from swayshell.manifest import discover, validate_manifest
from swayshell.resolve import resolve


class CoreTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.module = self.root / "clock"
        self.module.mkdir()
        (self.module / "Widget.qml").touch()
        self.manifest = {
            "schema": 1, "id": "clock", "name": "Reloj", "widget": "Widget.qml",
            "defaultEnabled": True, "defaultSection": "center",
        }

    def test_strict_json(self):
        path = self.root / "config.json"
        for source in ('{"version":}', '{"version":1,"version":2}', '{"value":NaN}', '{"value":1e999}'):
            path.write_text(source, encoding="utf-8")
            with self.subTest(source=source), self.assertRaises(ConfigError):
                load_json(path)

    def test_retired_modules_are_removed_from_existing_configs(self):
        config = validate_config({
            "layout": {"left": [["about", "clock"], ["settings"]], "right": [["settings", "about"], ["workspaces"]]},
            "modules": {"about": {"enabled": True}, "settings": {"section": "left"}, "clock": {"enabled": True}},
        })
        self.assertEqual(config["layout"]["left"], [["clock"]])
        self.assertEqual(config["layout"]["right"], [["workspaces"]])
        self.assertEqual(config["modules"], {"clock": {"enabled": True}})
        grouped = validate_config({"bar": {"groups": [["about"], ["clock", "settings"]]}})
        self.assertEqual(grouped["bar"]["groups"], [["clock"]])
        self.assertNotRegex(json.dumps([config, grouped]), r'"(about|settings)"')

    def test_retired_modules_are_absent_from_defaults_and_discovery(self):
        defaults = json.loads((ROOT / "config/config.default.json").read_text(encoding="utf-8"))
        self.assertNotRegex(json.dumps(defaults), r'"(about|settings)"')
        modules, _errors = discover(ROOT / "shell/modules", official_roots=(ROOT / "shell/modules",))
        self.assertFalse({"about", "settings"} & set(modules))

    def test_unknown_module(self):
        config = validate_config({"layout": {"left": [["missing"]]}})
        with self.assertRaisesRegex(ConfigError, "missing"):
            resolve(config, {}, {}, {})

    def test_default_bar_is_slim_and_stays_configurable(self):
        bundled = json.loads((ROOT / "config/config.default.json").read_text(encoding="utf-8"))["bar"]
        for source in (validate_config({}), validate_config({}, {"bar": bundled})):
            self.assertEqual((source["bar"]["height"], source["bar"]["margin"]), (26, 4))
        self.assertEqual((bundled["height"], bundled["margin"]), (26, 4))
        custom = validate_config({"bar": {"height": 40, "margin": 10}})["bar"]
        self.assertEqual((custom["height"], custom["margin"]), (40, 10))
        shell = (ROOT / "shell/shell.qml").read_text(encoding="utf-8")
        self.assertIn("height: 26, margin: 4", shell)

    def test_icon_sets_validate_inherit_and_resolve(self):
        self.assertEqual(validate_config({})["bar"]["iconSet"], "auto")
        self.assertEqual(validate_config({}, {"bar": {"iconSet": "nerd"}})["bar"]["iconSet"], "nerd")
        for icon_set in ("auto", "unicode", "nerd"):
            config = validate_config({"bar": {"iconSet": icon_set}})
            runtime, _ = resolve(config, {}, {}, {})
            self.assertEqual(runtime["bar"]["iconSet"], icon_set)
        for invalid in ("", "Nerd", None, True, 1, [], {}):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(
                ConfigError, r"bar\.iconSet.*auto.*unicode.*nerd"
            ):
                validate_config({"bar": {"iconSet": invalid}})

    def test_icon_font_validates_inherits_and_resolves(self):
        self.assertEqual(validate_config({})["bar"]["iconFont"], "")
        self.assertEqual(validate_config({}, {"bar": {"iconFont": "Symbols Nerd Font"}})["bar"]["iconFont"],
                         "Symbols Nerd Font")
        for font in ("", "CaskaydiaMono NF", "JetBrainsMono Nerd Font", "Font-2", "a" * 64):
            with self.subTest(font=font):
                runtime, _ = resolve(validate_config({"bar": {"iconFont": font}}), {}, {}, {})
                self.assertEqual(runtime["bar"]["iconFont"], font)
        for invalid in ("a" * 65, "/usr/share/fonts/x.ttf", "Font\n", "Fönt", "a;b", "a_b", None, True, 1, [], {}):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ConfigError, r"bar\.iconFont"):
                validate_config({"bar": {"iconFont": invalid}})

    def test_bar_look_defaults_to_swayshell_and_survives_resolution(self):
        self.assertEqual(validate_config({})["bar"]["look"], "swayshell")
        for look in ("swayshell", "catppuccin"):
            with self.subTest(look=look):
                config = validate_config({"bar": {"look": look}})
                runtime, _ = resolve(config, {}, {}, {})
                self.assertEqual(runtime["bar"]["look"], look)

    def test_bar_look_and_theme_source_require_strings(self):
        for section, field in (("bar", "look"), ("theme", "source")):
            for invalid in (None, True, 1, [], {}):
                with (self.subTest(section=section, field=field, value=invalid),
                      self.assertRaisesRegex(ConfigError, rf"{section}\.{field}")):
                    validate_config({section: {field: invalid}})

    def test_unknown_bar_look_falls_back_without_discarding_other_settings(self):
        config = validate_config({"bar": {"look": "other", "height": 32, "style": "flat"}},
                                 {"bar": {"look": "catppuccin"}})
        runtime, _ = resolve(config, {}, {}, {})
        self.assertEqual((runtime["bar"]["look"], runtime["bar"]["height"], runtime["bar"]["style"]),
                         ("swayshell", 32, "flat"))

    def test_unknown_theme_source_falls_back_without_discarding_other_settings(self):
        for source in ("legacy", "", "../builtin"):
            with self.subTest(source=source):
                config = validate_config({"theme": {"source": source}, "bar": {"height": 32}})
                self.assertEqual(config["theme"], {"source": "swayshell", "name": "retro-terminal"})
                self.assertEqual(config["bar"]["height"], 32)
                self.assertEqual(validate_config({}, {"theme": {"source": source}})["theme"], config["theme"])

    def test_bar_style_defaults_to_islands_and_inherits_defaults(self):
        self.assertEqual(validate_config({})["bar"]["style"], "islands")
        defaults = {"bar": {"style": "flat"}}
        self.assertEqual(validate_config({}, defaults)["bar"]["style"], "flat")
        self.assertEqual(validate_config({"bar": {"style": "islands"}}, defaults)
                         ["bar"]["style"], "islands")

    def test_legacy_bar_style_selects_catppuccin_without_explicit_look(self):
        defaults = validate_config(json.loads((ROOT / "config/config.default.json").read_text()))
        for key, value in (("style", "islands"), ("color", "#112233"), ("opacity", 1)):
            with self.subTest(key=key):
                config = validate_config({"bar": {key: value}, "layout": {}}, defaults)
                runtime, _ = resolve(config, {}, {}, {})
                self.assertEqual((runtime["bar"]["look"], runtime["bar"][key]), ("catppuccin", value))
                explicit = validate_config({"bar": {"look": "swayshell", key: value}}, defaults)
                self.assertEqual(explicit["bar"]["look"], "swayshell")
        self.assertEqual(validate_config({"bar": {"height": 30, "panelOpacity": 0.5}}, defaults)
                         ["bar"]["look"], "swayshell")

    def test_bar_styles_survive_resolution(self):
        for style in ("islands", "flat"):
            with self.subTest(style=style):
                config = validate_config({"bar": {"style": style}})
                runtime, _ = resolve(config, {}, {}, {})
                self.assertEqual(runtime["bar"]["style"], style)

    def test_bar_background_defaults_and_resolution(self):
        for style in ("islands", "flat"):
            bar = validate_config({"bar": {"style": style}})["bar"]
            self.assertEqual(bar["opacity"], 1.0)
            self.assertEqual(bar["panelOpacity"], 1.0)
            self.assertNotIn("color", bar)
            for opacity in (0, 0.4, 1):
                for color in ("#123456", "#aBcDeF80"):
                    options = {"style": style, "opacity": opacity,
                               "panelOpacity": opacity, "color": color}
                    config = validate_config({"bar": options})
                    runtime, _ = resolve(config, {}, {}, {})
                    for key, value in options.items():
                        self.assertEqual(runtime["bar"][key], value)

    def test_bar_background_inherits_and_overrides_defaults(self):
        defaults = {"bar": {"opacity": 0.3, "panelOpacity": 0.8, "color": "#112233"}}
        self.assertEqual(validate_config({}, defaults)["bar"]["color"], "#112233")
        bar = validate_config({"bar": {"opacity": 0, "panelOpacity": 1,
                                       "color": "#44556600"}}, defaults)["bar"]
        self.assertEqual((bar["opacity"], bar["panelOpacity"], bar["color"]),
                         (0, 1, "#44556600"))

    def test_bar_opacities_reject_invalid_types_and_ranges(self):
        for key in ("opacity", "panelOpacity"):
            for value in (True, False, None, "0.5", [], {}, -0.1, 1.1,
                          float("nan"), float("inf"), -float("inf")):
                with self.subTest(key=key, value=value), self.assertRaisesRegex(
                    ConfigError, rf"bar\.{key}.*0.*1"
                ):
                    validate_config({"bar": {key: value}})

    def test_bar_drag_reorder_defaults_to_true_and_must_be_boolean(self):
        self.assertNotIn("thumbnails", validate_config({})["bar"])
        self.assertIs(validate_config({"bar": {"thumbnails": False}})["bar"]["thumbnails"], False)
        with self.assertRaisesRegex(ConfigError, r"bar\.thumbnails"):
            validate_config({"bar": {"thumbnails": "no"}})
        self.assertIs(validate_config({})["bar"]["dragReorder"], True)
        self.assertIs(validate_config({"bar": {"dragReorder": False}})["bar"]["dragReorder"], False)
        self.assertIs(validate_config({}, {"bar": {"dragReorder": False}})["bar"]["dragReorder"], False)
        runtime, _ = resolve(validate_config({"bar": {"dragReorder": False}}), {}, {}, {})
        self.assertIs(runtime["bar"]["dragReorder"], False)
        for value in (None, 0, 1, "true", "", [], {}):
            with self.subTest(value=value), self.assertRaisesRegex(ConfigError, r"bar\.dragReorder"):
                validate_config({"bar": {"dragReorder": value}})

    def test_bar_color_rejects_invalid_values(self):
        for value in (None, True, 123456, [], {}, "", "red", "123456", "#abc",
                      "#1234567", "#123456789", "#12345g", "#123456\n", "#123456\r",
                      " #123456"):
            with self.subTest(value=value), self.assertRaisesRegex(
                ConfigError, r"bar\.color.*#RRGGBB"
            ):
                validate_config({"bar": {"color": value}})

    def test_bar_style_rejects_unknown_values(self):
        for style in ("unknown", "Flat", "", None, True, 1, [], {}):
            with self.subTest(style=style), self.assertRaisesRegex(
                ConfigError, r"bar\.style.*islands.*flat"
            ):
                validate_config({"bar": {"style": style}})

    def test_network_module_must_opt_in(self):
        self.manifest["network"] = True
        with self.assertRaises(ConfigError):
            validate_manifest(self.manifest, self.module)
        self.manifest["defaultEnabled"] = False
        module = validate_manifest(self.manifest, self.module)
        for overrides, expected in [({}, []), ({"clock": {"enabled": True}}, [["clock"]])]:
            config = validate_config({"modules": overrides})
            runtime, _ = resolve(config, {"clock": module}, {}, {})
            self.assertEqual(runtime["layout"]["center"], expected)

    def test_traversal_ids_and_qml_paths(self):
        with self.assertRaises(ConfigError):
            validate_config({"modules": {"../clock": {}}})
        with self.assertRaises(ConfigError):
            validate_config({"layout": {"left": [["../clock"]]}})
        with self.assertRaises(ConfigError):
            validate_manifest({**self.manifest, "id": "../clock"}, self.module)
        with self.assertRaises(ConfigError):
            validate_manifest({**self.manifest, "widget": "../Widget.qml"}, self.module)

    def test_symlink_widget_is_isolated(self):
        real = self.root / "External.qml"
        real.touch()
        (self.module / "Widget.qml").unlink()
        (self.module / "Widget.qml").symlink_to(real)
        (self.module / "module.json").write_text(json.dumps(self.manifest), encoding="utf-8")
        modules, errors = discover(self.root)
        self.assertEqual(modules, {})
        self.assertIn("clock", errors)

    def test_discover_foreign_directories_are_isolated(self):
        (self.module / "module.json").write_text(json.dumps(self.manifest), encoding="utf-8")
        for name in ("__pycache__", "Backup"):
            (self.root / name).mkdir()
        modules, errors = discover(self.root)
        self.assertEqual(set(modules), {"clock"})
        self.assertEqual(set(errors), {"__pycache__", "Backup"})

    def test_discover_duplicate_id_disables_ambiguous_module(self):
        (self.module / "module.json").write_text(json.dumps(self.manifest), encoding="utf-8")
        user = self.root / "user"
        duplicate = user / "clock"
        duplicate.mkdir(parents=True)
        (duplicate / "Widget.qml").touch()
        (duplicate / "module.json").write_text(json.dumps(self.manifest), encoding="utf-8")
        modules, errors = discover(self.root, user)
        self.assertNotIn("clock", modules)
        self.assertIn("duplicado", errors["clock"])

    def test_discover_symlink_root_is_reported(self):
        linked = self.root / "linked"
        linked.symlink_to(self.module, target_is_directory=True)
        modules, errors = discover(linked)
        self.assertEqual(modules, {})
        self.assertTrue(errors)

    def test_settings_and_disabled_layout(self):
        self.manifest["settings"] = {"size": {"type": "int", "default": 3, "min": 1, "max": 5}}
        module = validate_manifest(self.manifest, self.module)
        modules = {"clock": module}
        config = validate_config({"layout": {"left": [["clock"]]}})
        runtime, _ = resolve(config, modules, {}, {})
        self.assertEqual(runtime["layout"]["left"], [["clock"]])
        self.assertEqual(runtime["modules"]["clock"]["settings"], {"size": 3})
        config["modules"] = {"clock": {"enabled": False, "settings": {}}}
        runtime, _ = resolve(config, modules, {}, {})
        self.assertEqual(runtime["layout"]["left"], [])
        config["modules"]["clock"]["settings"] = {"size": True}
        runtime, report = resolve(config, modules, {}, {})
        self.assertEqual(runtime["modules"], {})
        self.assertEqual(report[0]["status"], "error")

    def test_bad_settings_leave_other_modules_active(self):
        clock = validate_manifest(self.manifest, self.module)
        modules = {"clock": clock, "healthy": {**clock, "id": "healthy"}}
        for settings in ({"stale": 1}, {"size": True}, {"size": 99}, None, [], "obsolete"):
            with self.subTest(settings=settings):
                modules["clock"] = {**clock, "settings": {
                    "size": {"type": "int", "default": 3, "min": 1, "max": 5},
                }}
                config = validate_config({"modules": {"clock": {"settings": settings}}})
                runtime, report = resolve(config, modules, {}, {})
                self.assertEqual(set(runtime["modules"]), {"healthy"})
                self.assertEqual(report[0]["status"], "error")

    def test_workspaces_count_defaults_and_valid_range(self):
        directory = ROOT / "shell/modules/workspaces"
        module = validate_manifest(load_json(directory / "module.json"), directory)
        for settings, expected in (({}, 5), ({"count": 1}, 1), ({"count": 10}, 10)):
            with self.subTest(settings=settings):
                config = validate_config({"modules": {"workspaces": {"settings": settings}}})
                runtime, _ = resolve(config, {"workspaces": module}, {}, {})
                self.assertEqual(runtime["modules"]["workspaces"]["settings"], {"count": expected})

    def test_workspaces_count_rejects_invalid_values(self):
        directory = ROOT / "shell/modules/workspaces"
        module = validate_manifest(load_json(directory / "module.json"), directory)
        for count in (0, 11, -1, True, False, 5.0, "5", None):
            with self.subTest(count=count):
                config = validate_config({"modules": {"workspaces": {"settings": {"count": count}}}})
                runtime, report = resolve(config, {"workspaces": module}, {}, {})
                self.assertNotIn("workspaces", runtime["modules"])
                self.assertEqual(report[0]["status"], "error")

    def test_atomic_write_preserves_config_symlink(self):
        target = self.root / "dotfile.json"
        atomic_json(target, {"old": True})
        link = self.root / "config.json"
        link.symlink_to(target.name)
        atomic_json(link, {"new": True})
        self.assertTrue(link.is_symlink())
        self.assertEqual(load_json(target), {"new": True})

    def test_atomic_write_syncs_parent_directory(self):
        from unittest.mock import patch

        from swayshell import config

        synced_directory = []
        real_fsync = os.fsync

        def sync(descriptor):
            if stat.S_ISDIR(os.fstat(descriptor).st_mode):
                synced_directory.append(True)
            real_fsync(descriptor)

        with patch.object(config.os, "fsync", side_effect=sync):
            atomic_json(self.root / "config.json", {"version": 1})
        self.assertEqual(synced_directory, [True])

    def test_atomic_write_sets_private_permissions_and_keeps_old_data_on_error(self):
        path = self.root / "state" / "resolved.json"
        previous_umask = os.umask(0)
        try:
            atomic_json(path, {"revision": 1})
        finally:
            os.umask(previous_umask)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
        with self.assertRaises(ValueError):
            atomic_json(path, {"revision": float("nan")})
        self.assertEqual(load_json(path), {"revision": 1})
        self.assertEqual(list(path.parent.iterdir()), [path])
