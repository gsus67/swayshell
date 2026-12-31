import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

sys.path.insert(0, str(ROOT / "lib"))
from tests.unit.probe_process import run_in_group

from swayshell.config import ConfigError, change_appearance, validate_config
from swayshell.manifest import discover
from swayshell.resolve import resolve

QS = shutil.which("quickshell") or shutil.which("qs")

# The only file reading and commands of ThumbnailCache.qml, without its comment lines.
THUMBNAIL_CACHE_ALLOWED = (
    r"""    function lockerArguments(): var {
        const uid = /^Uid:\s+\d+\s+(\d+)/m.exec(identity.text());
        return (uid ? ["-u", uid[1]] : []).concat(["-x", "swaylock"]);
    }
""",
    """    FileView {
        id: identity
        path: "/proc/self/status"
        blockLoading: true
        printErrors: false
    }
""",
    """    Process {
        id: lockerWait
        command: ["/usr/bin/pidwait"].concat(cache.lockerArguments())
        stdinEnabled: false
        onExited: (code, status) => {
            if (status === 0 && (code === 0 || code === 1)) cache.schedule();
        }
    }
""",
    'executable: "/usr/bin/pgrep"\n',
    "readonly property alias waiter: lockerWait\n",
    "lockerWait.running = true;\n",
)


class TaskbarTests(unittest.TestCase):
    def test_new_window_reports_missing_desktop_bindings(self):
        launcher = runpy.run_path(str(ROOT / "shell/modules/startmenu/launch.py"))
        with patch.dict(sys.modules, {"gi.repository": None}), patch("sys.stderr") as stderr:
            self.assertEqual(launcher["new_window"]("/apps/editor.desktop"), 1)
        self.assertIn("desktop bindings are unavailable", "".join(
            call.args[0] for call in stderr.write.call_args_list))

    def test_launch_argument_dispatch(self):
        launcher = runpy.run_path(str(ROOT / "shell/modules/startmenu/launch.py"))
        dispatch = launcher["dispatch"]
        path = "/apps/editor.desktop"
        with patch.dict(dispatch.__globals__, main=Mock(return_value=7), new_window=Mock(return_value=8)):
            main = dispatch.__globals__["main"]
            window = dispatch.__globals__["new_window"]
            self.assertEqual(dispatch([path]), 7)
            main.assert_called_once_with(path, False)
            self.assertEqual(dispatch([path, "--new-window"]), 7)
            main.assert_called_with(path, True)
            self.assertEqual(dispatch([path, "--window-action"]), 8)
            window.assert_called_once_with(path)
            main.reset_mock()
            window.reset_mock()
            for argv in ([], [path, "--unknown"], [path, "--new-window", "extra"]):
                with self.subTest(argv=argv), patch("sys.stderr") as stderr:
                    self.assertEqual(dispatch(argv), 1)
                    self.assertTrue(stderr.write.called)
            main.assert_not_called()
            window.assert_not_called()

    def test_new_window_uses_desktop_action_or_default_launch(self):
        launcher = runpy.run_path(str(ROOT / "shell/modules/startmenu/launch.py"))
        from gi.repository import GioUnix

        app = Mock()
        with patch.object(GioUnix.DesktopAppInfo, "new_from_filename", return_value=app):
            app.list_actions.return_value = ["new-window"]
            self.assertEqual(launcher["new_window"]("/apps/editor.desktop"), 0)
            app.launch_action.assert_called_once_with("new-window", None)
            app.launch.assert_not_called()
            app.list_actions.return_value = []
            self.assertEqual(launcher["new_window"]("/apps/editor.desktop"), 0)
            app.launch.assert_called_once_with([], None)
        self.assertEqual(launcher["new_window"]("../editor.desktop"), 1)
        command = launcher["launch_command"]("/apps/editor.desktop", None, {}, True)
        self.assertEqual(command[-2:], ["/apps/editor.desktop", "--window-action"])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_combined_window_menu_and_live_grouping(self):
        data = self.probe(GROUP_PROBE)
        self.assertTrue(all(data.values()), data)

    def test_javascript_model(self):
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local test script
            [shutil.which("node"), str(ROOT / "tests/unit/taskbar.test.js")],
            text=True, capture_output=True, timeout=10, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_grouping_configuration(self):
        self.assertEqual(validate_config({})["bar"]["taskbarGrouping"], "combined")
        for mode in ("combined", "independent"):
            config = validate_config(change_appearance({}, [("taskbarGrouping", mode)]))
            self.assertEqual(config["bar"]["taskbarGrouping"], mode)
        for value in ("invalid", None, [], True):
            with self.subTest(value=value), self.assertRaises(ConfigError):
                validate_config({"bar": {"taskbarGrouping": value}})
            with self.subTest(value=value), self.assertRaises(ConfigError):
                change_appearance({}, [("taskbarGrouping", value)])

    def test_dock_configuration(self):
        self.assertEqual(validate_config({})["dock"],
                         {"enabled": False, "position": "bottom", "autohide": False})
        for position in ("top", "right", "bottom", "left"):
            raw = change_appearance({}, [("dock.position", position), ("dock.enabled", "true"),
                                         ("dock.autohide", "false")])
            self.assertEqual(raw["dock"], {"position": position, "enabled": True, "autohide": False})
            self.assertEqual(validate_config(raw)["dock"], raw["dock"])
        for key, value in (("enabled", "false"), ("autohide", None), ("position", "center"), ("size", 1)):
            with self.subTest(key=key, value=value), self.assertRaises(ConfigError):
                validate_config({"dock": {key: value}})
        for value in ("si", True, None, []):
            with self.subTest(value=value), self.assertRaises(ConfigError):
                change_appearance({}, [("dock.enabled", value)])

    def test_pins_persist_in_private_configuration_and_migrate(self):
        sys.path.insert(0, str(ROOT / "shell/modules/startmenu"))
        update = runpy.run_path(str(ROOT / "shell/modules/startmenu/preferences.py"))["update"]
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            env = {"XDG_CONFIG_HOME": str(base / "config"), "XDG_STATE_HOME": str(base / "state")}
            legacy = base / "state/swayshell/startmenu"
            legacy.mkdir(parents=True)
            (legacy / "applications.json").write_text('{"pinned":["old.desktop"]}')
            self.assertEqual(update("list", environment=env)["pinned"], ["old.desktop"])
            update("toggle", "viewer.desktop", env)
            saved = base / "config/swayshell/startmenu/applications.json"
            self.assertEqual(json.loads(saved.read_text())["pinned"], ["old.desktop", "viewer.desktop"])
            self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
            self.assertEqual(saved.parent.stat().st_mode & 0o777, 0o700)
            self.assertEqual(update("list", environment=env)["pinned"], ["old.desktop", "viewer.desktop"])
            update("toggle", "viewer.desktop", env)
            self.assertEqual(update("list", environment=env)["pinned"], ["old.desktop"])

    def test_pinned_order_is_saved_where_pins_are(self):
        sys.path.insert(0, str(ROOT / "shell/modules/startmenu"))
        update = runpy.run_path(str(ROOT / "shell/modules/startmenu/preferences.py"))["update"]
        with tempfile.TemporaryDirectory() as directory:
            env = {"XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            for name in ("a", "gone", "b", "c"):
                update("toggle", f"{name}.desktop", env)
            # Pins left out (uninstalled, hidden) keep their place; ids that are not pinned are not added.
            data = update("reorder", json.dumps(["c.desktop", "new.desktop", "a.desktop", "b.desktop"]), env)
            expected = ["c.desktop", "gone.desktop", "a.desktop", "b.desktop"]
            self.assertEqual(data["pinned"], expected)
            saved = Path(directory) / "swayshell/startmenu/applications.json"
            self.assertEqual(json.loads(saved.read_text())["pinned"], expected)
            self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
            for value in ("", "a.desktop", "{}", "1", '["a.desktop", 2]', '["../a.desktop"]', "[" * 5000,
                          json.dumps([f"{index}.desktop" for index in range(49)])):
                with self.subTest(value=value[:40]), self.assertRaises(ValueError):
                    update("reorder", value, env)
            self.assertEqual(update("list", environment=env)["pinned"], expected)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_service_reorders_saves_pins_and_forgets_closed_entries(self):
        data = self.probe(REORDER_SERVICE_PROBE)
        self.assertEqual(data["start"], ["app:editor.desktop", "app:viewer.desktop", "id:other",
                                         "app:tool.desktop"])
        moved = ["app:viewer.desktop", "app:tool.desktop", "app:editor.desktop", "id:other"]
        self.assertEqual(data["moved"], moved)
        # Applied at once, then read back from the file.
        self.assertEqual(data["pins"], ["viewer.desktop", "editor.desktop"])
        self.assertEqual(data["saved"], ["viewer.desktop", "editor.desktop"])
        # Pinning a moved icon keeps it where it is, also after a restart.
        self.assertEqual(data["pinnedInPlace"], moved)
        self.assertEqual(data["pinnedSaved"], ["viewer.desktop", "tool.desktop", "editor.desktop"])
        # Closed and opened again: last.
        self.assertEqual(data["front"][0], "id:other")
        self.assertEqual(data["reopened"], moved)
        self.assertEqual(data["disabled"], moved)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_pinning_an_app_with_several_windows_moves_no_other_pin(self):
        data = self.probe(PIN_GROUP_PROBE)
        self.assertEqual(data["moved"], ["window:9", "app:viewer.desktop", "window:7"])
        # The new pin holds the first window, so it stays where that window was.
        self.assertEqual(data["pinned"], ["window:9", "app:viewer.desktop", "app:editor.desktop"])
        self.assertEqual(data["saved"], ["viewer.desktop", "editor.desktop"])

    def test_optional_module_preserves_default_layout(self):
        modules, errors = discover(ROOT / "shell/modules", official_roots=(ROOT / "shell/modules",))
        self.assertEqual(errors, {})
        config = validate_config(json.loads((ROOT / "config/config.default.json").read_text()))
        runtime, _ = resolve(config, modules, {}, {})
        self.assertNotIn("tasks", runtime["modules"])
        original = runtime["layout"]
        config["modules"]["tasks"] = {"enabled": True}
        enabled, _ = resolve(config, modules, {}, {})
        self.assertIn("tasks", enabled["modules"])
        self.assertIn(["tasks"], enabled["layout"]["left"])
        config["modules"]["tasks"] = {"enabled": False}
        disabled, _ = resolve(config, modules, {}, {})
        self.assertEqual(disabled["layout"], original)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_widget_actions_indicators_scroll_and_service_load(self):
        data = self.probe(PROBE)
        self.assertEqual(data["actions"], [2, "viewer.desktop", "open:viewer.desktop"])
        self.assertEqual(data["closed"], [])
        self.assertEqual(data["middled"], [2])
        self.assertEqual(data["pinned"], ["viewer.desktop"])
        self.assertTrue(data["menu"])
        self.assertTrue(data["menuSuppressed"])
        self.assertTrue(data["active"])
        self.assertTrue(data["urgent"])
        self.assertTrue(data["plain"])
        self.assertTrue(data["scroll"])
        self.assertEqual(data["wheel"], [0.25, 0.5, 0.75, 0])
        self.assertTrue(data["vertical"])
        self.assertEqual(data["columns"], [[44, 0, 0], [44, 2, 2], [44, 2, 2]])
        self.assertEqual(data["row"], [0, 0])
        self.assertEqual(data["serviceItems"], 1)
        self.assertTrue(data["empty"])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_eleven_taskbar_surface_indicator_icons_menu_and_clock(self):
        data = self.probe(ELEVEN_PROBE)
        # Other themes keep their look; on every theme the menu opens away from the bar.
        self.assertEqual(data["plain"], {"surface": False, "indicators": [[12, 2], [6, 2]], "menu": True,
                                         "lines": ["14:05", ""]})
        widget = (ROOT / "shell/modules/tasks/Widget.qml").read_text(encoding="utf-8")
        self.assertIn("contextMenu.popup(button, at.x, at.y);", widget)
        eleven = data["eleven"]
        self.assertEqual(eleven["icons"], [24, 24])
        self.assertEqual(eleven["indicators"], [[16, 3], [6, 3]])
        self.assertTrue(eleven["under"], data)
        self.assertEqual(eleven["surfaces"], [True, True, True])
        self.assertEqual(eleven["menus"], {"bottom": True, "top": True, "left": True, "right": True})
        self.assertEqual(eleven["lines"], ["14:05", "09/03/2026"])
        self.assertTrue(eleven["dated"].startswith("14:05|") and eleven["dated"].endswith(" 9 mar"), data)
        self.assertTrue(eleven["fits"], data)
        self.assertEqual(data["small"], {"icons": 18, "lines": ["14:05", ""]})
        self.assertEqual(data["vertical"], ["14:05", ""])
        # Catppuccin with Eleven keeps the soft surface and the normal ink.
        self.assertEqual(data["catppuccin"], {"soft": True, "ink": True, "icon": 24})
        self.assertEqual(data["restored"], {"surface": False, "fill": True})
        self.assertEqual(data["hosted"], ["bottom", "left"])
        # A vertical Eleven bar narrower than the wide slot clips nothing.
        fitted = {"width": 26, "inside": True, "menus": [True, True]}
        self.assertEqual(data["narrow"], [fitted, fitted])
        self.assertEqual(data["wide"], 44)
        # The clock stacks from a 30px button on.
        self.assertEqual(data["below"], ["14:05", ""])
        self.assertEqual(data["threshold"], {"lines": ["14:05", "09/03/2026"], "fits": True})

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_middle_click_opens_a_window_only_for_a_group(self):
        data = self.probe(MIDDLE_PROBE, fake_launcher=True)
        self.assertEqual(data, {"single": "", "unknown": "", "group": "editor.desktop"})

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_a_click_on_a_group_opens_the_picker_and_never_rotates(self):
        # Quickshell only opens images inside the folder of the shell.
        data = self.probe(PICKER_PROBE, files={"probe.svg": (
            '<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48"><rect width="48" height="48"/></svg>')})
        expected = {
            "single": [["activate", 1], False],
            # The window seen before shows its last picture, the other its icon; while the picker
            # is open no picture is taken for later.
            "group": [[], True, True, ["Notes", "Other"], 1, 1, False, 1],
            "again": [[], False, 0],
            "picked": [[["focus", 2]], False],
            "keyboard": [[["focus", 3]], False],
            "escape": [[], False],
            "outside": [[], False],
            "closed": [[["kill", 3]], True, ["Notes"], True],
        }
        for surface in ("widget", "dock"):
            with self.subTest(surface=surface):
                self.assertEqual(data[surface], expected)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_a_closed_picker_builds_no_thumbnails(self):
        data = self.probe(PICKER_LAZY_PROBE)
        self.assertEqual(data, {"closed": 0, "toggled": 2, "measured": True, "reclosed": 0})

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_a_picker_destroyed_while_open_no_longer_holds_the_pictures(self):
        data = self.probe(PICKER_DESTROY_PROBE)
        self.assertEqual(data, {"open": 1, "destroyed": 0})

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_previews_are_centred_on_their_icon(self):
        data = self.probe(CENTER_PROBE)
        # Both surfaces; notice with 1 to 3 windows and picker with 2 and 3; middle, edge and below.
        self.assertEqual(len(data), 2 * 5 * 3)
        for name, case in data.items():
            with self.subTest(case=name):
                self.assertTrue(case["shown"], case)
                self.assertTrue(case["clear"], case)
                # The width is known when it opens: it is placed with it.
                self.assertAlmostEqual(case["opened"], case["width"], delta=0.5)
                if name.endswith("edge"):
                    # Moved only as far as the margin of the window, which stands for the screen.
                    self.assertAlmostEqual(case["right"], 1200 - 6, delta=1)
                    self.assertLess(case["off"], -1)
                else:
                    self.assertAlmostEqual(case["off"], 0, delta=1)
        # The click shows the cards of the hover notice, with its size and in its place.
        for name, case in data.items():
            if " picker " in name:
                with self.subTest(same_as_the_notice=name):
                    notice = data[name.replace(" picker ", " notice ")]
                    for seen, expected in zip(case["box"], notice["box"], strict=True):
                        self.assertAlmostEqual(seen, expected, delta=0.5, msg=(case["box"], notice["box"]))

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_popup_windows_are_anchored_by_their_full_size(self):
        data = self.probe(ANCHOR_PROBE)
        self.assertEqual(len(data["cases"]), 2 * 4 * 2)
        for name, case in data["cases"].items():
            with self.subTest(case=name):
                self.assertIsNotNone(case)
                self.assertEqual(case["sent"], case["shown"])
                self.assertAlmostEqual(case["off"], 0, delta=1)
                self.assertTrue(case["clear"], case)
                self.assertTrue(case["parented"], case)
                if name.endswith(" picker"):
                    notice = data["cases"][name.removesuffix("picker") + "notice"]
                    self.assertEqual((case["at"], case["sent"]), (notice["at"], notice["sent"]))
        # A second click only closes it; a click on another group opens that one.
        for surface in ("widget", "dock"):
            with self.subTest(surface=surface):
                self.assertEqual(data[surface], {"open": [True, True], "again": False, "other": [True, True]})
        self.assertEqual(data["actions"], [])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_up_and_down_in_the_picker_never_move_sideways(self):
        # Five cards in columns of three. Up, Right, Up, Down, Down, Left, Down, Up, Right, Right, Down.
        self.assertEqual(self.probe(ARROW_PROBE), [0, 1, 1, 4, 4, 3, 3, 0, 1, 2, 4])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_an_icon_with_several_windows_shows_one_mark_beside_it(self):
        # One taskbar with an icon that loads and one that paints the fallback glyph.
        data = self.probe(STACK_PROBE, files={"probe.svg": (
            '<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48"><rect width="48" height="48"/></svg>')})
        for theme in ("retro-terminal", "eleven", "crystalshell"):
            self.assertEqual(data[theme]["taskbar"]["images"], [False] * 3)
            self.assertEqual(data[theme]["pictured"]["images"], [True] * 3)
            for surface in ("taskbar", "pictured", "bottom", "top", "left", "right"):
                with self.subTest(theme=theme, surface=surface):
                    seen = data[theme][surface]
                    # One window: nothing; two or more: one mark, whatever their number.
                    self.assertEqual(seen["layers"], [0, 1, 1])
                    self.assertTrue(seen["same"], seen)
                    self.assertTrue(seen["inside"], seen)
                    self.assertTrue(seen["clear"], seen)
                    self.assertTrue(seen["apart"], seen)
                    self.assertTrue(seen["still"], seen)
                    self.assertTrue(seen["ink"], seen)
                    self.assertTrue(seen["names"], seen)
                    self.assertTrue(seen["active"], seen)
                    # Round ends in rounded themes; square ones in square themes.
                    self.assertTrue(seen["curved"], seen)
        # Eleven's taskbar, icon active: two pixels from the icon and from the border of its background.
        # The other bars too: the mark stands two pixels off the icon, be it an image or a glyph.
        for surface in ("taskbar", "pictured"):
            with self.subTest(surface=surface):
                self.assertGreaterEqual(data["eleven"][surface]["gap"], 1.99)
                self.assertGreaterEqual(data["eleven"][surface]["tail"], 1.99)
                for theme in ("retro-terminal", "crystalshell"):
                    with self.subTest(theme=theme):
                        self.assertGreaterEqual(data[theme][surface]["gap"], 1.99, data[theme])
                        self.assertGreaterEqual(data[theme][surface]["tail"], 0.99, data[theme])
        # [gap after the icon, air after the mark] with 6, 7 and 8 free pixels beside the icon.
        self.assertEqual(data["spaced"], [[2, 2], [2, 3], [3, 3]])
        magnified = data["magnified"]
        self.assertEqual([seen["size"] for seen in magnified], [44, 42, 38, 34] * 2)
        # Magnified, the mark stays at every size.
        self.assertEqual([seen["count"] for seen in magnified], [1] * 8)
        for seen in magnified:
            with self.subTest(magnified=seen):
                self.assertTrue(seen["inside"])
                self.assertTrue(seen["clear"])
                # The mark treads on the edge of the icon at most this far.
                self.assertLessEqual(seen["overlap"], 4.01)
        self.assertTrue(data["filled"])
        # On the narrowest bar it still fits, on the same side.
        narrow = data["narrow"]
        self.assertEqual([seen["height"] for seen in narrow], [24, 29, 33, 34, 35, 36])
        for seen in narrow:
            with self.subTest(narrow=seen):
                self.assertEqual(seen["sides"], [[], ["right"], ["right"]])
                self.assertTrue(seen["fits"])
                self.assertTrue(seen["still"])

    def test_task_surfaces_show_the_titles_in_a_window_of_their_own(self):
        for name in ("Dock.qml", "Widget.qml"):
            with self.subTest(name=name):
                source = (ROOT / "shell/modules/tasks" / name).read_text(encoding="utf-8")
                self.assertIn("TaskToolTip {", source)
        notice = (ROOT / "shell/modules/tasks/TaskToolTip.qml").read_text(encoding="utf-8")
        self.assertIn("popupType: Controls.Popup.Window", notice)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_notice_shows_a_thumbnail_or_the_icon_of_each_window(self):
        # Quickshell only opens images inside the folder of the shell.
        data = self.probe(THUMBNAIL_PROBE, files={"probe.svg": (
            '<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48"><rect width="48" height="48"/></svg>')})
        # Only the remembered picture is marked as an earlier one, also for assistive technology.
        self.assertEqual(data["old"], 1)
        self.assertEqual(data["descriptions"], ["Earlier picture of the window", ""])
        self.assertEqual(data["group"]["titles"], ["<b>Notes</b>", "Other"])
        # The window seen before shows its last picture; the one never seen, its icon.
        self.assertEqual((data["group"]["remembered"], data["group"]["fallback"]), (1, 1))
        self.assertEqual(data["single"], {"titles": ["<b>Notes</b>"], "remembered": 1, "fallback": 0})
        # A pinned application with no window has nothing to show.
        self.assertEqual(data["closed"], {"titles": [], "remembered": 0, "fallback": 0})
        # No picture is taken for later while the notice is shown.
        self.assertEqual(data["notices"], 1)
        # The cards name their windows: no header and no help text around them.
        self.assertEqual(data["lines"], {"group": [], "closed": ["Viewer"]})
        # Hovering asks for the current geometry.
        self.assertEqual(data["refreshed"], 1)
        self.assertTrue(data["plain"])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_notice_discards_the_frame_when_the_crop_changes(self):
        data = self.probe(THUMBNAIL_CROP_PROBE)
        # held: after ✕ on another card the frame stays, cut as it was, until the notice closes.
        self.assertEqual(data, {"open": True, "kept": True, "moved": False, "reopened": True,
                                "square": True, "held": True, "released": True, "discarded": True})

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_notice_starts_no_capture_after_a_window_is_closed_from_it(self):
        data = self.probe(NOTICE_NEW_CARD_PROBE)
        self.assertEqual(data["open"], dict.fromkeys(("w2", "w3", "w4", "w5", "w6"), True))
        # The card that comes in would capture the notice itself: it waits for the next time.
        self.assertEqual(data["closed"], {**dict.fromkeys(("w3", "w4", "w5", "w6"), True), "w7": False})
        self.assertEqual(data["reopened"], dict.fromkeys(("w3", "w4", "w5", "w6", "w7"), True))

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_window_opened_while_the_panel_is_shown_waits_for_the_next_time(self):
        data = self.probe(NOTICE_OPENED_PROBE)
        both, three = ("w2", "w3"), ("w2", "w3", "w4")
        for popup in ("notice", "picker"):
            with self.subTest(popup=popup):
                self.assertEqual(data[popup]["open"], dict.fromkeys(both, True))
                self.assertEqual(data[popup]["opened"], {**dict.fromkeys(both, True), "w4": False})
                self.assertEqual(data[popup]["reopened"], dict.fromkeys(three, True))

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_notice_does_not_shrink_while_windows_are_closed_from_it(self):
        data = self.probe(NOTICE_SIZE_PROBE)
        checks = ("tallOpened", "oneRow", "tallOneRow", "picturesOneRow", "twoCards", "tallTwoCards",
                  "picturesTwoCards", "centred", "released", "tallReopened", "limits")
        self.assertEqual(data, dict.fromkeys(checks, True))

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_notice_fades_in_only_with_panel_animations(self):
        data = self.probe(NOTICE_FADE_PROBE)
        self.assertEqual(data, {"off": {"full": True, "faded": False},
                                "on": {"full": True, "faded": True}})

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_notice_cards_keep_long_titles_readable(self):
        data = self.probe(THUMBNAIL_LONG_TITLE_PROBE)
        self.assertEqual(data, {"lines": 2, "cut": False, "level": True, "wide": True, "radius": True})

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_notice_of_a_large_group_keeps_the_windows_with_a_preview(self):
        data = self.probe(LARGE_GROUP_PROBE)
        names = ["w6", "w7", "w1", "w2", "w3"]
        self.assertEqual(data["titles"], names)
        self.assertEqual(data["lines"], ["Editor", *(f"\u2022 {name}" for name in names)])
        self.assertEqual(data["hidden"], 2)
        # A tree read with the same windows on screen keeps the thumbnails.
        self.assertTrue(data["kept"])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_menu_stays_open_when_a_window_title_changes(self):
        data = self.probe(MENU_TITLE_PROBE)
        expected = {"opened": True, "open": True, "kept": True, "updated": True}
        self.assertEqual(data, {"widget": expected, "dock": expected})

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_menu_closes_when_its_entry_or_windows_change(self):
        data = self.probe(MENU_CHANGE_PROBE)
        # [open before the change, open after it]
        expected = {"reordered": [True, False], "gained": [True, False], "lost": [True, False],
                    "shuffled": [True, True], "grown": [True, False], "shrunk": [True, False],
                    "emptied": [True, False]}
        self.assertEqual(data, {"widget": expected, "dock": expected})

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_click_is_ignored_when_the_list_reorders_before_the_release(self):
        data = self.probe(REORDER_CLICK_PROBE)
        # again_*: a second press before the first one is forgotten is not forgotten with it.
        expected = {"left": [], "middle": [], "right": [], "still_left": ["activate:1"],
                    "still_middle": ["secondary:1"], "still_right": ["menu:1"],
                    "again_left": [], "again_middle": [],
                    "no_press": ["activate:2"], "resized": []}
        self.assertEqual(data, {"widget": expected, "dock": expected})

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_pressed_notice_returns_when_another_entry_lands_under_the_pointer(self):
        data = self.probe(NOTICE_REORDER_PROBE)
        # Hidden by the press, also when only a title changes; shown again once the entry changes.
        # A list of another length rebuilds the buttons: the pressed icon stays hidden until the pointer leaves.
        expected = {"before": True, "pressed": False, "retitled": False, "other": True, "back": True,
                    "rebuilt": False, "left": True}
        self.assertEqual(data, {"widget": expected, "dock": expected})

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_notice_keeps_the_thumbnails_when_a_title_changes(self):
        data = self.probe(THUMBNAIL_TITLE_PROBE)
        self.assertTrue(data["open"])
        # The notice stays open with the frame it had: only the text changes.
        self.assertEqual(data["retitled"], {"shown": True, "kept": True, "same": True,
                                            "titles": ["Renamed", "Other"]})
        # The thumbnail of a window that stays follows it by id, whatever its place.
        self.assertEqual(data["regrouped"], {"kept": True, "titles": ["Other", "Renamed", "New"]})
        self.assertEqual(data["alone"], {"kept": True, "titles": ["Renamed"]})

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_notice_stays_on_the_way_to_it_and_a_thumbnail_focuses_its_window(self):
        data = self.probe(NOTICE_PICK_PROBE)
        # held, picked: an autohidden dock stays for as long as the notice does.
        self.assertEqual(data, {"held": True, "lingers": True, "left": [False, False],
                                "picked": [[[3, "focus"]], False, False], "brief": False})

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_notice_close_button_closes_its_window_without_focusing_it(self):
        data = self.probe(NOTICE_CLOSE_PROBE)
        self.assertEqual(data["names"], ["Close window: Notes", "Close window: Other"])
        # A press and a release on different sides of the button's edge do nothing.
        self.assertEqual(data["across"], [[], True])
        # One card of two: the notice stays and follows the new list.
        self.assertEqual(data["one"], [[[3, "kill"]], True])
        self.assertEqual(data["updated"], ["Notes"])
        # The last card: the notice goes, and nothing is focused.
        self.assertEqual(data["last"], [[[3, "kill"], [2, "kill"]], False])
        # The rest of the card still focuses its window.
        self.assertEqual(data["body"], [[3, "kill"], [2, "kill"], [2, "focus"]])

    def test_thumbnails_never_reach_the_disk(self):
        for name in ("modules/tasks/WindowThumbnail.qml", "modules/tasks/TaskToolTip.qml",
                     "modules/tasks/TaskPicker.qml", "core/OutputCapture.qml", "core/ThumbnailCache.qml",
                     "core/ThumbnailGrabber.qml"):
            with self.subTest(name=name):
                source = (ROOT / "shell" / name).read_text(encoding="utf-8")
                for forbidden in ("saveToFile", "/tmp"):  # noqa: S108 - searched, not used
                    self.assertNotIn(forbidden, source)
                if name == "core/ThumbnailCache.qml":
                    source = "".join(line for line in source.splitlines(keepends=True)
                                     if not line.lstrip().startswith("//"))
                    for allowed in THUMBNAIL_CACHE_ALLOWED:
                        self.assertEqual(source.count(allowed), 1, allowed)
                        source = source.replace(allowed, "")
                    # Nothing else reaches the reader or the waiter, and no other path is named.
                    for forbidden in ("setText", "identity", "lockerWait", "waiter"):
                        self.assertNotIn(forbidden, source)
                    self.assertNotRegex(source, r"""["'`](?:file:)?/""")
                for forbidden in ("Process", "FileView"):
                    self.assertNotIn(forbidden, source)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_last_pictures_follow_events_and_stay_bounded_to_open_windows(self):
        data = self.probe(THUMBNAIL_CACHE_PROBE)
        self.assertEqual(data["shown"], {"shots": 1, "frames": ["2"], "size": [480, 360]})
        # The same geometry again takes nothing.
        self.assertEqual(data["same"]["shots"], 1)
        # Off screen: the picture stays.
        self.assertEqual((data["hidden"]["shots"], data["hidden"]["frames"]), (1, ["2"]))
        self.assertEqual(data["paused"]["shots"], 1)
        self.assertEqual((data["resumed"]["shots"], data["resumed"]["frames"]), (2, ["2", "3"]))
        self.assertEqual(data["outdated"]["shots"], 2)
        self.assertEqual(data["reread"]["shots"], 3)
        # A notice that closes with nothing changed takes nothing.
        self.assertEqual(data["unchanged"]["shots"], 3)
        # Only the swaylock of this user holds the pictures.
        self.assertEqual(data["asked"], ["-u", str(os.geteuid()), "-x", "swaylock"])
        # With swaylock running nothing is taken; what was due is taken once it ends, with no other event.
        self.assertEqual(data["swaylock"]["shots"], 3)
        self.assertEqual(data["unlocked"]["shots"], 4)
        self.assertEqual(data["closed"]["frames"], ["3"])
        # Thumbnails off: nothing kept and nothing taken.
        self.assertEqual((data["off"]["shots"], data["off"]["frames"]), (4, []))

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_only_a_locker_search_without_matches_lets_pictures_be_taken(self):
        data = self.probe(THUMBNAIL_LOCKER_FAILURE_PROBE)
        # An error of pgrep, or one that does not start: nothing is taken.
        self.assertEqual(data["error"], {"shots": 0, "frames": []})
        self.assertEqual(data["unstarted"], {"shots": 0, "frames": []})
        # The same on the second ask: the picture is dropped, and the next event tries again.
        self.assertEqual(data["confirm"], {"shots": 1, "frames": []})
        self.assertEqual(data["next"], {"shots": 2, "frames": ["2"]})

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_an_open_icon_menu_holds_the_pictures(self):
        data = self.probe(THUMBNAIL_MENU_PROBE)
        self.assertEqual(data, {"open": 1, "closed": 0})

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_lock_screen_holds_the_pictures_and_a_failed_read_is_retried_twice(self):
        # The trees of the probe that fail are reported by the service: those warnings are expected.
        data = self.probe(THUMBNAIL_SERVICE_PROBE, expected=("swayshell: taskbar: SyntaxError: JSON.parse",
                                                             "swayshell: taskbar: TypeError"))
        # Unlocked, locked, a notice without the lock, neither.
        self.assertEqual(data["paused"], [False, True, True, False])
        # A failed command, an unreadable tree, a third failure: no third retry.
        self.assertEqual(data["failed"], [[1, True], [2, True], [2, False]])
        self.assertEqual(data["read"], 0)
        # A tree that cannot be applied does not restart the count.
        self.assertEqual(data["unapplied"], [1, 2, 2])
        shell = (ROOT / "shell/shell.qml").read_text(encoding="utf-8")
        self.assertIn("locked: sessionLockScreen.locked || sessionLockScreen.lockPending", shell)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_titles_that_never_stop_changing_do_not_hold_the_pictures(self):
        data = self.probe(THUMBNAIL_BUSY_TITLE_PROBE)
        # A move holds the captures until a tree read holds it; a title pending another read does not.
        self.assertEqual(data, {"moved": True, "titles": False, "during": True, "next": False})

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_notice_and_menu_fit_the_screen_and_are_clear_of_the_bar(self):
        self.assert_notice_and_menu(NOTICE_PROBE)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_the_mark_of_the_taskbar_needs_no_frame_before_it_is_measured(self):
        # Each theme is measured in the turn that sets it: Qt cannot lay anything out in between (#644).
        probe = STACK_PROBE.replace(
            "onTriggered: { root.step(); root.phase++; }",
            "onTriggered: { const changed = root.phase < 15 && root.phase % 5 === 0; root.step(); root.phase++; "
            "if (changed) { root.step(); root.phase++; } }")
        self.assertNotEqual(probe, STACK_PROBE)
        data = self.probe(probe, files={"probe.svg": (
            '<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48"><rect width="48" height="48"/></svg>')})
        for theme, tail in (("retro-terminal", 0.99), ("eleven", 1.99), ("crystalshell", 0.99)):
            for surface in ("taskbar", "pictured"):
                with self.subTest(theme=theme, surface=surface):
                    self.assertGreaterEqual(data[theme][surface]["gap"], 1.99, data[theme])
                    self.assertGreaterEqual(data[theme][surface]["tail"], tail, data[theme])

    def assert_notice_and_menu(self, source):
        data = self.probe(source)
        expected = dict.fromkeys(("window", "shown", "text", "plain", "bounded", "clear",
                                  "menuShown", "menuBounded", "menuClear"), True)
        for theme in ("retro-terminal", "cielo", "crystalshell", "eleven"):
            for edge in ("bottom", "top", "left", "right"):
                with self.subTest(theme=theme, edge=edge):
                    self.assertEqual(data[f"{theme} {edge}"], expected)
        # The menu grows while open: it is placed again.
        self.assertEqual(data["grown"], {"taller": True, "clear": True})
        # Pressing the icon hides the notice, also after the task list is rebuilt under the pointer.
        self.assertEqual(data["pressed"], {"before": True, "after": False, "rebuilt": False, "left": True})

    def test_dock_is_wired_only_when_enabled(self):
        shell = (ROOT / "shell/shell.qml").read_text(encoding="utf-8")
        self.assertIn("active: root.runtime.modules.tasks !== undefined || root.dock.enabled", shell)
        self.assertIn("model: root.dock.enabled ? Quickshell.screens : []", shell)
        self.assertIn("for (const window of dockWindows.instances) window.closeMenu();", shell)
        window = (ROOT / "shell/core/DockWindow.qml").read_text(encoding="utf-8")
        self.assertIn("exclusiveZone: dockWindow.autohide ? 0 : dock.thickness", window)
        self.assertIn("WlrLayershell.layer: WlrLayer.Top", window)
        self.assertIn("WlrLayershell.keyboardFocus: dock.menuOpen ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None",
                      window)
        # The autohide probe overrides this binding, so check it here.
        self.assertIn("property bool pointerInside: hover.hovered", window)
        self.assertIn("readonly property bool held: pointerInside || dock.menuOpen", window)
        self.assertIn("autohide: root.dock.autohide", shell)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_dock_autohide_states(self):
        data = self.probe(AUTOHIDE_PROBE, files={"ProbeDockWindow.qml": floating_dock_window()})
        hidden = [False, "dockEdge", True]
        shown = [True, "dockSurface", True]
        self.assertEqual(data["states"], [
            hidden,  # at rest
            shown,   # pointer on the edge strip
            shown,   # pointer just left
            hidden,  # delay elapsed
            shown,   # menu open without the pointer
            hidden,  # menu closed
            shown,   # autohide off, live
            hidden,  # autohide on again, live
        ])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_dock_animates_in_only_on_eleven_and_crystal(self):
        data = self.probe(ENTRY_PROBE, files={"ProbeDockWindow.qml": floating_dock_window()})
        for name in ("eleven", "crystalshell"):
            with self.subTest(theme=name):
                opacity, shift = data[name]["start"]
                self.assertLess(opacity, 1)
                self.assertGreater(shift, 0)
                self.assertEqual(data[name]["end"], [1, 0])
        for name in ("disabled", "other"):
            with self.subTest(still=name):
                self.assertEqual(data[name]["start"], [1, 0])
                self.assertEqual(data[name]["end"], [1, 0])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_dock_magnifies_icons_only_on_crystal_with_animations(self):
        data = self.probe(ZOOM_PROBE)
        for name in ("bottom", "left"):
            with self.subTest(position=name):
                # [drawn icon size per entry, decoded image size]
                sizes, decoded = data[name]["over"]
                self.assertEqual(sizes, [32, 38, 44, 38, 32])
                self.assertEqual(decoded, 44)
                self.assertEqual(data[name]["left"], [[32] * 5, 44])
        for name in ("disabled", "eleven", "other"):
            with self.subTest(still=name):
                self.assertEqual(data[name]["over"], [[32] * 5, 32])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_dock_actions_positions_overflow_and_window_size(self):
        data = self.probe(DOCK_PROBE, files={"ProbeDockWindow.qml": floating_dock_window()})
        self.assertEqual(data["actions"], [2, "viewer.desktop"])
        self.assertEqual(data["closed"], [])
        self.assertEqual(data["middled"], [2])
        self.assertEqual(data["pinned"], ["viewer.desktop"])
        self.assertTrue(data["menu"])
        self.assertTrue(data["plain"])
        self.assertEqual(data["indicators"], [[16, 3, True], [6, 3, False], [6, 3, True]])
        for position in ("top", "right", "bottom", "left"):
            with self.subTest(position=position):
                self.assertEqual(data["positions"][position], [True, True, True])
        self.assertTrue(data["overflow"], data)
        self.assertEqual(data["wheel"], [0.25, 0.5, 0])
        self.assertEqual(data["window"], [True] * 4)

    def test_task_lists_accept_the_wheel_and_the_touchpad(self):
        for name in ("Widget.qml", "Dock.qml"):
            with self.subTest(name=name):
                source = (ROOT / "shell/modules/tasks" / name).read_text(encoding="utf-8")
                self.assertIn("acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad", source)
                self.assertIn("orientation: Qt.Horizontal", source)
                self.assertIn("TouchScroll { list: reorder }", source)

    def test_shell_passes_the_bar_position_to_modules(self):
        shell = (ROOT / "shell/shell.qml").read_text(encoding="utf-8")
        self.assertIn("barPosition: section.barWindow.position", shell)
        self.assertIn("barMargin: section.barWindow.outerMargin", shell)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_start_menu_and_taskbar_share_pin_changes(self):
        self.assertEqual(self.probe(PREFERENCES_PROBE), {"synced": True, "groupingSetting": True})

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_launch_results_are_scoped_to_menu_across_hot_toggle(self):
        data = self.probe(LAUNCH_ORIGIN_PROBE, fake_launcher=True)
        self.assertEqual(data["checks"], [True] * 9)

    def probe(self, source, fake_launcher=False, files=None, expected=()):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            shell = base / "shell"
            shell.mkdir()
            for name in ("core", "ui", "modules", "icons"):
                if name == "modules" and fake_launcher:
                    shutil.copytree(ROOT / "shell/modules", shell / name)
                    (shell / name / "startmenu/launch.py").write_text(
                        'import sys\nsys.exit(0 if sys.argv[1] == "/success.desktop" else 1)\n',
                        encoding="utf-8")
                elif name == "core" and fake_launcher:
                    shutil.copytree(ROOT / "shell/core", shell / name)
                    service = shell / name / "ApplicationService.qml"
                    # A probe does not send the failure notices to the desktop.
                    service.write_text(service.read_text(encoding="utf-8").replace(
                        "Quickshell.execDetached(", 'console.log("NOTICE " + '), encoding="utf-8")
                else:
                    (shell / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            for name in ("themes", "i18n", "bin", "lib", "scripts"):
                (base / name).symlink_to(ROOT / name, target_is_directory=True)
            (shell / "shell.qml").write_text(source, encoding="utf-8")
            for name, content in (files or {}).items():
                (shell / name).write_text(content, encoding="utf-8")
            (base / "probe.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48"><rect width="48" height="48"/></svg>',
                encoding="utf-8")
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QPA_PLATFORMTHEME="generic",
                       QT_QUICK_BACKEND="software", XDG_RUNTIME_DIR=directory,
                       XDG_CACHE_HOME=directory, XDG_CONFIG_HOME=directory, XDG_STATE_HOME=directory)
            for name in ("WAYLAND_DISPLAY", "SWAYSOCK", "I3SOCK"):
                env.pop(name, None)
            try:
                # Children of the shell may still be writing here when it exits.
                result = run_in_group([QS, "-p", str(shell / "shell.qml"), "--no-color"],
                                      timeout=15, env=env)
            except subprocess.TimeoutExpired as error:
                self.fail(f"Probe timed out: {error.stdout!r} {error.stderr!r}")
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        unexpected = "\n".join(line for line in output.splitlines()
                               if not any(warning in line for warning in expected))
        for error in ("ReferenceError", "TypeError", "Binding loop", "Error:"):
            self.assertNotIn(error, unexpected)
        payload = next((line.split("TASKBAR ", 1)[1] for line in output.splitlines() if "TASKBAR " in line), None)
        self.assertIsNotNone(payload, output)
        return json.loads(payload)


STACK_PROBE = """
import QtQuick
import Quickshell
import qs.core
import "modules/tasks" as Taskbar
ShellRoot {
    id: root
    property var result: ({})
    property int phase: 0
    readonly property var themes: ["retro-terminal", "eleven", "crystalshell"]
    readonly property var positions: ["bottom", "top", "left", "right"]
    readonly property var heights: [24, 29, 33, 34, 35, 36]
    function entry(first, count, active) {
        const windows = [];
        for (let i = 0; i < count; ++i)
            windows.push({id: first + i, title: "Notes", active: !!active && i === 0});
        return {window: windows[0], windows: windows};
    }
    QtObject {
        id: mock
        property var items: [root.entry(10, 1), root.entry(20, 2), root.entry(30, 4, true)]
        property var workspaces: []
        // Outside the folder of the shell it does not open: the buttons paint the fallback glyph.
        function icon(item) { return Qt.resolvedUrl("../probe.svg"); }
    }
    // The same applications with an icon that loads.
    QtObject {
        id: imageMock
        property var items: mock.items
        property var workspaces: []
        function icon(item) { return Qt.resolvedUrl("probe.svg"); }
    }
    Window {
        visible: true; width: 600; height: 600
        Taskbar.Widget {
            id: widget
            y: 200; settings: ({}); screen: ({name: "TEST"}); services: ({taskbar: mock})
            width: implicitWidth; height: implicitHeight
        }
        Taskbar.Widget {
            id: withImages
            y: 100; settings: ({}); screen: ({name: "TEST"}); services: ({taskbar: imageMock})
            width: implicitWidth; height: implicitHeight
        }
        Taskbar.Dock { id: dock; y: 300; taskbar: mock; width: implicitWidth; height: implicitHeight }
        // Narrow buttons: [side of the button, side of the icon, whether the mark fits beside it].
        Repeater {
            id: tight
            model: [[32, 32, 0], [35, 32, 0], [32, 40, 0], [48, 44, 1], [28, 24, 1], [21, 13, 1],
                [40, 32, 1]]
            Item {
                required property var modelData
                width: modelData[0]
                height: modelData[0]
                Taskbar.WindowStack {
                    objectName: "tightStack"
                    count: 3
                    iconSize: parent.modelData[1]
                }
            }
        }
        // [side of the button, side of the icon] leaving 6, 7 and 8 free pixels beside the icon.
        Repeater {
            id: spaced
            model: [[30, 18], [27, 13], [34, 18]]
            Item {
                required property var modelData
                width: modelData[0]
                height: modelData[0]
                Taskbar.WindowStack {
                    objectName: "spacedStack"
                    count: 3
                    iconSize: parent.modelData[1]
                }
            }
        }
    }
    function air() {
        return [0, 1, 2].map(index => {
            const button = spaced.itemAt(index);
            const stack = find(button, "spacedStack");
            const box = boxOf(stack, button);
            return [box.x - (button.width + stack.iconSize) / 2, button.width - box.x - box.width];
        });
    }
    function filled() {
        return [0, 1, 2, 3, 4, 5, 6].every(index => {
            const button = tight.itemAt(index);
            const stack = find(button, "tightStack");
            const fit = button.modelData[2] > 0;
            if (stack.visible !== fit) return false;
            if (!fit) return true;
            const box = boxOf(stack, button);
            return marks(stack).length === 1 && box.x >= (button.width + stack.iconSize) / 2 && box.y >= 0
                && box.x + box.width <= button.width && box.y + box.height <= button.height;
        });
    }
    function find(parent, name) {
        if (parent.objectName === name) return parent;
        for (const child of parent.children ?? []) {
            const found = find(child, name);
            if (found) return found;
        }
        return null;
    }
    function marks(stack) {
        return Array.from(stack.children).filter(child => child.objectName === "stackMark");
    }
    function boxOf(stack, button) {
        const mark = marks(stack)[0];
        return mark.mapToItem(button, 0, 0, mark.width, mark.height);
    }
    // The mark of a group stays in its button, out of the icon's box and clear of the mark of an open
    // or focused window.
    function cards(button, stackName, markName) {
        const stack = find(button, stackName);
        const mark = find(button, markName);
        // What the icon paints: the glyph's slot is wider than its ink.
        const row = find(button, "captionRow");
        // A Row places its items before a frame, which may not have come since the theme changed.
        row.forceLayout();
        const glyph = find(button, "glyph");
        const icon = glyph.visible
            ? glyph.mapToItem(button, (glyph.width - glyph.inkSize) / 2, 0, glyph.inkSize, glyph.height)
            : row.mapToItem(button, 0, 0, row.width, row.height);
        // The hover and focus background: the themed surface where there is one, else the button.
        const surface = find(button, stackName === "dockStack" ? "dockSurface" : "taskbarSurface");
        const back = surface?.visible ? surface.mapToItem(button, 0, 0, surface.width, surface.height)
            : Qt.rect(0, 0, button.width, button.height);
        const shown = stack.visible ? marks(stack) : [];
        const boxes = shown.map(seen => seen.mapToItem(button, 0, 0, seen.width, seen.height));
        // How far the mark reaches into the icon.
        let overlap = 0;
        for (const box of boxes)
            overlap = Math.max(overlap, Math.min(icon.x + icon.width - box.x, box.x + box.width - icon.x));
        return {
            count: shown.length,
            overlap: overlap,
            // Air between the icon and the mark, and between the mark and the background.
            gap: Math.min(...boxes.map(box => box.x - icon.x - icon.width)),
            tail: back.x + back.width - Math.max(...boxes.map(box => box.x + box.width)),
            inside: boxes.every(box => box.x >= back.x && box.y >= back.y
                && box.x + box.width <= back.x + back.width && box.y + box.height <= back.y + back.height),
            apart: boxes.every(box => box.x >= icon.x + icon.width - 0.01
                || box.x + box.width <= icon.x + 0.01),
            clear: boxes.every(box => box.x + box.width <= mark.x || box.x >= mark.x + mark.width
                || box.y + box.height <= mark.y || box.y >= mark.y + mark.height)
        };
    }
    function look(view, prefix, ink, accent) {
        const buttons = [0, 1, 2].map(index => find(view, prefix + "Item-" + index));
        const seen = buttons.map(button => cards(button, prefix + "Stack", prefix + "Indicator"));
        const rows = buttons.map(button => find(button, "captionRow"));
        const two = marks(find(buttons[1], prefix + "Stack"))[0];
        const four = marks(find(buttons[2], prefix + "Stack"))[0];
        const placed = index => JSON.stringify(boxOf(find(buttons[index], prefix + "Stack"), buttons[index]));
        return {
            curved: Theme.controlRadius > 0 ? two.radius > 0 : two.radius === 0,
            images: buttons.map(button => button.hasImage),
            // Of the active button, the last one.
            gap: seen[2].gap,
            tail: seen[2].tail,
            // Two windows or four, the same mark; the active application's takes the accent.
            same: placed(1) === placed(2),
            active: Qt.colorEqual(four.color, buttons[2].accentFilled ? Theme.accentText : accent),
            layers: seen.map(item => item.count),
            inside: seen.every(item => item.inside),
            clear: seen.every(item => item.clear),
            apart: seen.every(item => item.apart),
            still: rows.every(row => row.x === rows[0].x && row.y === rows[0].y && row.width === rows[0].width
                && row.scale === rows[0].scale) && buttons.every(button => button.width === buttons[0].width),
            ink: Qt.colorEqual(two.color, ink),
            names: buttons[0].Accessible.name === "Notes"
                && [[1, 2], [2, 4]].every(pair => buttons[pair[0]].Accessible.name
                    === I18n.t("taskbar.window_count", {name: "Notes", count: pair[1]}))
                && buttons[2].Accessible.name.indexOf("4") >= 0
        };
    }
    // Eleven's vertical bar at one height: where each button paints its mark, and whether its icon
    // stays put.
    function narrow(height) {
        const seen = [0, 1, 2].map(index => {
            const button = find(widget, "taskbarItem-" + index);
            const stack = find(button, "taskbarStack");
            const row = find(button, "captionRow");
            // First: it lays the row out.
            const fit = cards(button, "taskbarStack", "taskbarIndicator");
            const icon = row.mapToItem(button, 0, 0, row.width, row.height);
            const sides = (stack.visible ? marks(stack) : []).map(mark =>
                mark.mapToItem(button, 0, 0, mark.width, mark.height).x < icon.x ? "left" : "right");
            return {sides: sides, icon: JSON.stringify([button.width, icon.x, icon.y, icon.width, icon.height]),
                fits: fit.inside && fit.clear && fit.apart};
        });
        return {height: height, sides: seen.map(item => item.sides), fits: seen.every(item => item.fits),
            still: seen.every(item => item.icon === seen[0].icon)};
    }
    function step() {
        const theme = themes[Math.floor(phase / 5)];
        const at = phase % 5;
        if (theme !== undefined) {
            if (at === 0) {
                Theme.themeName = theme;
                result[theme] = {};
                dock.position = positions[0];
                return;
            }
            const position = positions[at - 1];
            if (at === 1) {
                result[theme].taskbar = look(widget, "taskbar", Theme.barForeground, Theme.barAccent);
                result[theme].pictured = look(withImages, "taskbar", Theme.barForeground, Theme.barAccent);
            }
            result[theme][position] = look(dock, "dock", Theme.text, Theme.accent);
            if (at < 4) dock.position = positions[at];
        } else if (phase === 15) {
            dock.position = "bottom";
            dock.pointing = true;
        } else if (phase === 16) {
            // The icons of two and of four windows, from full size (44) down as the pointer moves away.
            result.magnified = [];
            for (const index of [1, 2]) {
                for (const slots of [0, 0.5, 1, 1.5]) {
                    dock.pointerAt = (index + 0.5 + slots) * dock.slotSize;
                    const button = find(dock, "dockItem-" + index);
                    const seen = cards(button, "dockStack", "dockIndicator");
                    result.magnified.push({size: Math.round(dock.iconSize * button.iconScale),
                        count: seen.count, inside: seen.inside, clear: seen.clear, overlap: seen.overlap});
                }
            }
            result.filled = filled();
            result.spaced = air();
            result.narrow = [];
            Theme.themeName = "eleven";
            widget.vertical = true;
            Theme.barHeight = heights[0];
        } else {
            const at = phase - 17;
            result.narrow.push(narrow(heights[at]));
            if (at + 1 < heights.length) {
                Theme.barHeight = heights[at + 1];
                return;
            }
            console.log("TASKBAR " + JSON.stringify(result));
            Qt.quit();
        }
    }
    Timer {
        interval: 200; running: true; repeat: true
        onTriggered: { root.step(); root.phase++; }
    }
}
"""


PROBE = """
import QtQuick
import QtTest
import Quickshell
import qs.core
import qs.ui
import "modules/tasks" as Taskbar
ShellRoot {
    id: root
    property var actions: []
    property var closed: []
    property var middled: []
    property var pinned: []
    TestCase { id: mouse; when: false }
    PlainToolTip { id: tooltip; description: "<b>Notes</b>" }
    TaskbarService { id: actual }
    QtObject {
        id: mock
        property var items: [
            {window: {id: 2, title: "<b>Notes</b>", active: true, urgent: true}, pinned: false},
            {application: {id: "viewer.desktop", name: "Viewer"}, window: null, pinned: true},
            {window: {id: 3, title: "Other"}, pinned: false}
        ]
        property var workspaces: [{number: 2, name: "Second"}]
        function open(item) { root.actions = root.actions.concat(["open:" + item.application.id]); }
        function move(item, number) {}
        function icon(item) { return ""; }
        function activate(item) { root.actions = root.actions.concat([item.window?.id ?? item.application.id]); }
        function close(item) { root.closed = root.closed.concat([item.window.id]); }
        function secondaryActivate(item) { root.middled = root.middled.concat([item.window.id]); }
        function togglePinned(item) { root.pinned = root.pinned.concat([item.application.id]); }
    }
    Window {
        visible: true; width: 400; height: 400
        Taskbar.Widget {
            id: widget
            settings: ({"max-items": 2})
            screen: ({name: "TEST"})
            services: ({taskbar: mock})
            width: implicitWidth
            height: implicitHeight
        }
    }
    function find(parent, name) {
        if (parent.objectName === name) return parent;
        for (const child of parent.children ?? []) {
            const found = find(child, name);
            if (found) return found;
        }
        return null;
    }
    Timer {
        interval: 200; running: true
        onTriggered: {
            const first = find(widget, "taskbarItem-0");
            const second = find(widget, "taskbarItem-1");
            first.clicked();
            second.clicked();
            mouse.mouseClick(first, first.width / 2, first.height / 2, Qt.MiddleButton);
            mouse.mouseClick(second, second.width / 2, second.height / 2, Qt.RightButton);
            const menu = widget.contextMenu;
            const menuVisible = menu.visible && root.pinned.length === 0;
            menu.itemAt(0).triggered();
            menu.itemAt(1).triggered();
            menu.close();
            widget.suppressClick = true;
            first.clicked();
            mouse.mouseClick(first, first.width / 2, first.height / 2, Qt.MiddleButton);
            mouse.mouseClick(second, second.width / 2, second.height / 2, Qt.RightButton);
            const indicator = find(first, "taskbarIndicator");
            const result = {menu: menuVisible, menuSuppressed: !menu.visible, actions: root.actions, closed: root.closed, middled: root.middled, pinned: root.pinned, active: first.highlighted,
                urgent: first.urgent && indicator.color.toString() === Theme.warning.toString(),
                plain: first.description === "<b>Notes</b>" && tooltip.contentItem.text === first.description
                    && tooltip.contentItem.textFormat === Text.PlainText,
                scroll: find(widget, "taskbarViewport").contentWidth > widget.width};
            // Sideways only first (no earlier wheel event), a quarter of a notch, one sideways with
            // jitter, and past the start.
            const viewport = find(widget, "taskbarViewport");
            result.wheel = [[-30, 0], [0, -30], [-30, 8], [0, 1200]].map(angle => {
                mouse.mouseWheel(widget, widget.width / 2, widget.height / 2, angle[0], angle[1]);
                return Math.round(viewport.contentX / widget.slotWidth * 100) / 100;
            });
            widget.vertical = true;
            result.vertical = widget.height === 2 * Theme.controlHeight
                && find(widget, "taskbarViewport").contentHeight > widget.height;
            // A vertical bar is wider than a button: only Eleven centres them.
            widget.width = 48;
            Theme.barHeight = 48;
            result.columns = [["retro-terminal", "catppuccin"], ["eleven", "swayshell"],
                    ["eleven", "catppuccin"]].map(choice => {
                Theme.themeName = choice[0];
                Theme.barLook = choice[1];
                return [first.width, first.x, second.x];
            });
            widget.vertical = false;
            result.row = [first.x, second.x - widget.slotWidth];
            widget.vertical = true;
            actual.applications.entries = [{id: "editor.desktop", name: "Editor"}];
            actual.values = [{id: 2, appId: "editor"}];
            result.serviceItems = actual.items.length;
            mock.items = [];
            result.empty = !widget.available;
            console.log("TASKBAR " + JSON.stringify(result));
            Qt.quit();
        }
    }
}
"""

DOCK_PROBE = """
import QtQuick
import QtTest
import Quickshell
import qs.core
import "modules/tasks" as Taskbar
ShellRoot {
    id: root
    property var actions: []
    property var closed: []
    property var middled: []
    property var pinned: []
    TestCase { id: mouse; when: false }
    QtObject {
        id: mock
        property var items: [
            {window: {id: 2, title: "<b>Notes</b>", active: true, urgent: true}, pinned: false},
            {application: {id: "viewer.desktop", name: "Viewer"}, window: null, pinned: true},
            {window: {id: 3, title: "Other"}, pinned: false}
        ]
        property var workspaces: [{number: 2, name: "Second"}]
        function open(item) {}
        function move(item, number) {}
        function icon(item) { return ""; }
        function activate(item) { root.actions = root.actions.concat([item.window?.id ?? item.application.id]); }
        function close(item) { root.closed = root.closed.concat([item.window.id]); }
        function secondaryActivate(item) { root.middled = root.middled.concat([item.window.id]); }
        function togglePinned(item) { root.pinned = root.pinned.concat([item.application.id]); }
    }
    Window {
        visible: true; width: 600; height: 600
        Taskbar.Dock {
            id: dock
            x: 200; y: 200
            taskbar: mock
            width: implicitWidth
            height: implicitHeight
        }
    }
    ProbeDockWindow {
        id: floating
        screen: Quickshell.screens[0]
        taskbar: mock
        position: "bottom"
        autohide: false
    }
    function find(parent, name) {
        if (parent.objectName === name) return parent;
        for (const child of parent.children ?? []) {
            const found = find(child, name);
            if (found) return found;
        }
        return null;
    }
    function item(index) { return find(dock, "dockItem-" + index); }
    function place(position) {
        dock.position = position;
        const vertical = position === "left" || position === "right";
        const sized = dock.width === (vertical ? dock.thickness : dock.length)
            && dock.height === (vertical ? dock.length : dock.thickness);
        const ordered = vertical ? item(1).y === dock.slotSize && item(1).x === 0
            : item(1).x === dock.slotSize && item(1).y === 0;
        dock.showMenu(item(0));
        const at = dock.lastMenuOffset;
        const menu = dock.contextMenu;
        const away = position === "bottom" ? at.y + menu.implicitHeight <= 0
            : position === "top" ? at.y >= item(0).height
            : position === "left" ? at.x >= item(0).width : at.x + menu.implicitWidth <= 0;
        dock.closeMenu();
        return [sized, ordered, away];
    }
    Timer {
        interval: 200; running: true
        onTriggered: {
            const first = item(0);
            const second = item(1);
            first.clicked();
            second.clicked();
            mouse.mouseClick(first, first.width / 2, first.height / 2, Qt.MiddleButton);
            mouse.mouseClick(second, second.width / 2, second.height / 2, Qt.RightButton);
            const result = {menu: dock.contextMenu.visible, plain: first.description === "<b>Notes</b>"};
            dock.contextMenu.itemAt(1).triggered();
            dock.closeMenu();
            result.actions = root.actions;
            result.closed = root.closed;
            result.middled = root.middled;
            result.pinned = root.pinned;
            result.indicators = [0, 1, 2].map(index => {
                const mark = find(item(index), "dockIndicator");
                return [mark.width, mark.height, mark.visible];
            });
            result.positions = {};
            for (const position of ["top", "right", "bottom", "left"])
                result.positions[position] = place(position);
            dock.position = "bottom";
            dock.width = 100;
            const viewport = find(dock, "dockViewport");
            result.overflow = viewport.contentWidth > viewport.width;
            // Fine deltas along either axis add up; a swipe's larger axis wins.
            result.wheel = [[-30, 0], [0, -30], [60, 8]].map(angle => {
                mouse.mouseWheel(dock, 50, dock.height / 2, angle[0], angle[1]);
                return Math.round(viewport.contentX / dock.slotSize * 100) / 100;
            });

            const short = floating.visible && floating.implicitWidth === dock.length
                && floating.implicitHeight === dock.thickness;
            mock.items = Array.from({length: 40}, (_, index) => ({window: {id: index + 1, title: "w"}}));
            const limited = floating.implicitWidth === floating.maxLength && floating.maxLength < dock.length;
            floating.position = "left";
            const upright = floating.implicitWidth === dock.thickness
                && floating.implicitHeight === floating.maxLength;
            mock.items = [];
            result.window = [short, limited, upright, !floating.visible];
            console.log("TASKBAR " + JSON.stringify(result));
            Qt.quit();
        }
    }
}
"""

ENTRY_PROBE = """
import QtQuick
import Quickshell
import qs.core
ShellRoot {
    id: root
    // As in AUTOHIDE_PROBE: the notice under the synthetic cursor would keep the dock from hiding.
    Component.onCompleted: {
        const data = find(floating.contentItem, "dockItem-0").data;
        for (let i = 0; i < data.length; ++i)
            if (data[i]?.objectName === "dockToolTip") data[i].suppressed = true;
    }
    property var report: ({})
    property var steps: [["eleven", "eleven", true], ["crystalshell", "crystalshell", true],
                         ["disabled", "eleven", false], ["other", "retro-terminal", true]]
    property int step: 0
    property bool revealing: false
    QtObject {
        id: mock
        property var items: [{window: {id: 1, title: "Notes"}, pinned: false}]
        property var workspaces: []
        function icon(item) { return ""; }
    }
    ProbeDockWindow {
        id: floating
        screen: Quickshell.screens[0]
        taskbar: mock
        position: "bottom"
        autohide: true
        pointerInside: false
    }
    function find(parent, name) {
        if (parent.objectName === name) return parent;
        for (const child of parent.children ?? []) {
            const found = find(child, name);
            if (found) return found;
        }
        return null;
    }
    // [opacity, downward shift from the final spot]
    function state() {
        const dock = find(floating.contentItem, "dockContent");
        return [dock.opacity, dock.mapToItem(dock.parent, 0, 0).y - dock.y];
    }
    // Long enough for the dock to hide again between themes.
    Timer {
        interval: 700; running: true; repeat: true
        onTriggered: {
            if (root.step === root.steps.length) {
                console.log("TASKBAR " + JSON.stringify(root.report));
                Qt.quit();
                return;
            }
            const [name, theme, enabled] = root.steps[root.step];
            if (!root.revealing) {
                Theme.themeName = theme;
                Theme.panelAnimation = enabled;
                floating.pointerInside = true;
                root.report[name] = {start: root.state()};
                root.revealing = true;
                return;
            }
            root.report[name].end = root.state();
            floating.pointerInside = false;
            root.revealing = false;
            root.step++;
        }
    }
}
"""


# The pointer is set by hand, as in AUTOHIDE_PROBE.
ZOOM_PROBE = """
import QtQuick
import Quickshell
import qs.core
import "modules/tasks" as Taskbar
ShellRoot {
    id: root
    property var report: ({})
    property var steps: [["bottom", "crystalshell", true, "bottom"], ["left", "crystalshell", true, "left"],
                         ["disabled", "crystalshell", false, "bottom"], ["eleven", "eleven", true, "bottom"],
                         ["other", "retro-terminal", true, "bottom"]]
    property int step: 0
    property int phase: 0
    QtObject {
        id: mock
        property var items: Array.from({length: 5}, (_, index) => ({window: {id: index + 1, title: "w"}}))
        property var workspaces: []
        function icon(item) { return Qt.resolvedUrl("../probe.svg"); }
    }
    Window {
        visible: true; width: 600; height: 600
        Taskbar.Dock {
            id: dock
            x: 100; y: 100
            taskbar: mock
            width: implicitWidth
            height: implicitHeight
        }
    }
    function find(parent, name) {
        if (parent.objectName === name) return parent;
        for (const child of parent.children ?? []) {
            const found = find(child, name);
            if (found) return found;
        }
        return null;
    }
    function image(parent) {
        if (parent.sourceSize !== undefined) return parent;
        for (const child of parent.children ?? []) {
            const found = image(child);
            if (found) return found;
        }
        return null;
    }
    // Size on screen of the icon of one entry.
    function drawn(index) {
        const icon = image(find(dock, "dockItem-" + index));
        return Math.round(icon.mapToItem(dock, icon.width, 0).x - icon.mapToItem(dock, 0, 0).x);
    }
    function state() {
        return [[0, 1, 2, 3, 4].map(drawn), image(find(dock, "dockItem-2")).sourceSize.width];
    }
    // The transition starts on the first animation tick after the change, which
    // a loaded machine can delay well past any fixed wait. So each phase polls
    // until the zoom has reached its target. After 1500 ms of wall-clock time
    // (Date.now(), not timer ticks, which a loaded machine also delays) it
    // reads the state anyway, so a zoom that never settles fails the assertions
    // instead of hanging the run.
    // Only "bottom" and "left" animate (crystal theme with panel animation on),
    // 2 steps x 2 phases, so 4 phases wait for the animation; steps without
    // animation settle on the first tick. The wait limits add up to
    // 4 x 1500 ms = 6 s, well below probe()'s 15 s timeout, leaving margin for
    // startup and delayed timer ticks on loaded machines.
    property double phaseStart: 0
    // Same target as the zoom binding in shell/modules/tasks/Dock.qml:37.
    function settled() {
        return dock.zoom === (dock.magnify && dock.pointing ? 1 : 0);
    }
    Timer {
        interval: 50; running: true; repeat: true
        onTriggered: {
            if (root.step === root.steps.length) {
                console.log("TASKBAR " + JSON.stringify(root.report));
                Qt.quit();
                return;
            }
            const [name, theme, enabled, position] = root.steps[root.step];
            if (root.phase === 0) {
                Theme.themeName = theme;
                Theme.panelAnimation = enabled;
                dock.position = position;
                // Centre of the third slot.
                dock.pointerAt = 2.5 * dock.slotSize;
                dock.pointing = true;
                root.phaseStart = Date.now();
                root.phase = 1;
                return;
            }
            if (!root.settled() && Date.now() - root.phaseStart < 1500)
                return;
            root.phaseStart = Date.now();
            if (root.phase === 1) {
                root.report[name] = {over: root.state()};
                dock.pointing = false;
                root.phase = 2;
                return;
            }
            root.report[name].left = root.state();
            root.phase = 0;
            root.step++;
        }
    }
}
"""


# No Sway here: the window snapshots are given by hand. Pins go through the real preferences helper.
REORDER_SERVICE_PROBE = """
import QtQuick
import Quickshell
import qs.core
ShellRoot {
    id: root
    property var report: ({})
    property int step: 0
    TaskbarService { id: taskbar }
    function keys() { return taskbar.items.map(item => item.key); }
    function open(windows) {
        taskbar.update(windows.map(([id, appId]) => ({id: id, appId: appId, title: appId})));
    }
    // Forget what is in memory and read the file again, after whatever is queued before.
    function reread() {
        const apps = taskbar.applications;
        apps.preferences = {pinned: [], recent: []};
        apps.preference("list", "");
    }
    Timer {
        interval: 100; running: true; repeat: true
        onTriggered: {
            const apps = taskbar.applications;
            if (root.step === 0) {
                if (apps.loading) return;
                apps.entries = [{id: "editor.desktop"}, {id: "viewer.desktop"}, {id: "tool.desktop"}];
                apps.togglePinned({id: "editor.desktop"});
                apps.togglePinned({id: "viewer.desktop"});
                root.step++;
            } else if (root.step === 1) {
                if (apps.pinnedIds.length !== 2) return;
                root.open([[1, "other"], [2, "tool"]]);
                root.report.start = root.keys();
                taskbar.reorder("app:viewer.desktop", 0);
                taskbar.reorder("app:tool.desktop", 1);
                root.report.moved = root.keys();
                root.report.pins = apps.pinnedIds;
                root.reread();
                root.step++;
            } else if (root.step === 2) {
                if (apps.pinnedIds.length !== 2) return;
                root.report.saved = apps.pinnedIds;
                taskbar.togglePinned(taskbar.items[1]);
                root.step++;
            } else if (root.step === 3) {
                if (apps.pinnedIds.length !== 3 || apps.pinnedIds[1] !== "tool.desktop") return;
                root.report.pinnedInPlace = root.keys();
                root.reread();
                root.step++;
            } else if (root.step === 4) {
                if (apps.pinnedIds.length !== 3) return;
                root.report.pinnedSaved = apps.pinnedIds;
                taskbar.reorder("id:other", 0);
                root.report.front = root.keys();
                root.open([[2, "tool"]]);
                root.open([[2, "tool"], [3, "other"]]);
                root.report.reopened = root.keys();
                taskbar.dragReorder = false;
                taskbar.reorder("id:other", 0);
                root.report.disabled = root.keys();
                console.log("TASKBAR " + JSON.stringify(root.report));
                Qt.quit();
            }
        }
    }
}
"""


PIN_GROUP_PROBE = """
import QtQuick
import Quickshell
import qs.core
ShellRoot {
    id: root
    property var report: ({})
    property int step: 0
    TaskbarService { id: taskbar; grouping: "independent" }
    function keys() { return taskbar.items.map(item => item.key); }
    Timer {
        interval: 100; running: true; repeat: true
        onTriggered: {
            const apps = taskbar.applications;
            if (root.step === 0) {
                if (apps.loading) return;
                apps.entries = [{id: "editor.desktop"}, {id: "viewer.desktop"}];
                apps.togglePinned({id: "viewer.desktop"});
                root.step++;
            } else if (root.step === 1) {
                if (apps.pinnedIds.length !== 1) return;
                taskbar.update([7, 9].map(id => ({id: id, appId: "editor", title: "editor"})));
                taskbar.reorder("window:9", 0);
                root.report.moved = root.keys();
                taskbar.togglePinned(taskbar.items[0]);
                // Read the file again, after the writes queued above.
                apps.preferences = {pinned: [], recent: []};
                apps.preference("list", "");
                root.step++;
            } else if (root.step === 2) {
                if (apps.pinnedIds.length !== 2) return;
                root.report.pinned = root.keys();
                root.report.saved = apps.pinnedIds;
                console.log("TASKBAR " + JSON.stringify(root.report));
                Qt.quit();
            }
        }
    }
}
"""


def floating_dock_window():
    """DockWindow as a normal window, for the offscreen platform."""
    window = (ROOT / "shell/core/DockWindow.qml").read_text(encoding="utf-8")
    start = window.index("    // A single anchored edge")
    end = window.index("    implicitWidth:", start)
    window = window[:start] + window[end:]
    window = window.replace("import Quickshell.Wayland", "import qs.core")
    return window.replace("PanelWindow {", "FloatingWindow {")


# Each step lasts longer than the hide delay, except the check right after leaving.
# The pointer is set by hand: offscreen, HoverHandler does not follow synthetic moves.
# The synthetic cursor may rest on the icon, so its notice, which would hold the dock, is kept shut.
AUTOHIDE_PROBE = """
import QtQuick
import Quickshell
import qs.core
ShellRoot {
    id: root
    Component.onCompleted: {
        const data = find(floating.contentItem, "dockItem-0").data;
        for (let i = 0; i < data.length; ++i)
            if (data[i]?.objectName === "dockToolTip") data[i].suppressed = true;
    }
    property var states: []
    property int step: 0
    QtObject {
        id: mock
        property var items: [{window: {id: 1, title: "Notes"}, pinned: false}]
        property var workspaces: []
        function open(item) {}
        function move(item, number) {}
        function icon(item) { return ""; }
        function activate(item) {}
        function close(item) {}
        function togglePinned(item) {}
    }
    ProbeDockWindow {
        id: floating
        screen: Quickshell.screens[0]
        taskbar: mock
        position: "bottom"
        autohide: true
        pointerInside: false
    }
    function find(parent, name) {
        if (parent.objectName === name) return parent;
        for (const child of parent.children ?? []) {
            const found = find(child, name);
            if (found) return found;
        }
        return null;
    }
    // [content drawn, item taking input, window thickness as expected]
    function record() {
        const dock = find(floating.contentItem, "dockContent");
        const thickness = dock.thickness + (floating.autohide ? Theme.panelGap : 0);
        states.push([dock.visible, floating.mask.item.objectName, floating.implicitHeight === thickness]);
    }
    Timer {
        interval: 700; running: true; repeat: true
        onTriggered: {
            const dock = find(floating.contentItem, "dockContent");
            switch (root.step++) {
            case 0:
                root.record();
                floating.pointerInside = true;
                root.record();
                break;
            case 1:
                floating.pointerInside = false;
                root.record();
                break;
            case 2:
                root.record();
                floating.pointerInside = true;
                floating.pointerInside = false;
                dock.showMenu(find(dock, "dockItem-0"));
                break;
            case 3:
                root.record();
                dock.closeMenu();
                break;
            case 4:
                root.record();
                floating.autohide = false;
                root.record();
                floating.autohide = true;
                root.record();
                console.log("TASKBAR " + JSON.stringify({states: root.states}));
                Qt.quit();
                break;
            }
        }
    }
}
"""

PREFERENCES_PROBE = """
import QtQuick
import Quickshell
import qs.core
import "modules/startmenu" as Start
ShellRoot {
    id: root
    property int phase: 0
    property var saved: []
    QtObject {
        id: appearance
        property bool busy: false
        function save(key, value) { root.saved = [key, value]; }
    }
    property var entry: ({id: "editor.desktop", name: "Editor", keywords: [], generic: "", path: "/unused"})
    TaskbarService { id: taskbar }
    Start.Panel {
        id: panel
        settings: ({}); screen: ({width: 800, height: 700}); services: ({taskbar, appearance})
    }
    Timer {
        interval: 100; running: true; repeat: true
        onTriggered: {
            if (root.phase === 0 && !taskbar.applications.loading) {
                taskbar.applications.entries = [root.entry];
                panel.applications.togglePinned(root.entry);
                root.phase = 1;
            } else if (root.phase === 1 && taskbar.items.length === 1
                    && panel.elevenPinned.length === 1) {
                taskbar.togglePinned(taskbar.items[0]);
                root.phase = 2;
            } else if (root.phase === 2 && !taskbar.items.length && !panel.elevenPinned.length
                    && panel.applications === taskbar.applications) {
                panel.saveChoice("taskbar-grouping", {id: "independent"});
                const groupingSetting = panel.pages["appearance-bar"].some(entry => entry.id === "taskbar-grouping")
                    && panel.choices["taskbar-grouping"].options.join(",") === "combined,independent"
                    && panel.appearanceParents["taskbar-grouping"] === "appearance-bar"
                    && JSON.stringify(root.saved) === JSON.stringify(["taskbarGrouping", "independent"]);
                console.log("TASKBAR " + JSON.stringify({synced: true, groupingSetting}));
                Qt.quit();
            }
        }
    }
    Timer {
        interval: 8000; running: true
        onTriggered: { console.error("Pin sync timed out at phase " + root.phase); Qt.quit(); }
    }
}
"""

LAUNCH_ORIGIN_PROBE = """
import QtQuick
import Quickshell
import qs.core
import "modules/startmenu" as Start
ShellRoot {
    id: root
    property int phase: 0
    property int completed: 0
    property var checks: []
    TaskbarService { id: taskbar }
    Start.Panel {
        id: panel
        visible: false
        settings: ({}); screen: ({width: 800, height: 700}); services: ({taskbar})
    }
    Connections {
        target: panel.applications
        function onLaunchFinished(success: bool, origin: var): void { root.completed++; }
    }
    function entry(success) {
        return {id: "editor.desktop", name: "Editor", keywords: [], generic: "", page: "apps",
            path: success ? "/success.desktop" : "/failure.desktop"};
    }
    function check(value) { checks = checks.concat([value]); }
    Timer {
        interval: 100; running: true; repeat: true
        onTriggered: {
            if (root.phase === 0 && !panel.applications.loading) {
                taskbar.activate({application: root.entry(false)});
                root.phase++;
            } else if (root.phase === 1 && root.completed === 1) {
                root.check(panel.localMessage === "" && !panel.closing && !panel.visible);
                taskbar.activate({application: root.entry(true)});
                root.phase++;
            } else if (root.phase === 2 && root.completed === 2) {
                root.check(panel.localMessage === "" && !panel.closing && !panel.visible);
                panel.activate(root.entry(false));
                root.phase++;
            } else if (root.phase === 3 && root.completed === 3) {
                root.check(panel.localMessage === "" && panel.closing);
                panel.closing = false;
                panel.activate(root.entry(true));
                root.phase++;
            } else if (root.phase === 4 && root.completed === 4) {
                root.check(panel.localMessage === "" && panel.closing);
                panel.closing = false;
                panel.services = ({});
                root.phase++;
            } else if (root.phase === 5 && !panel.applications.loading) {
                root.check(panel.applications !== taskbar.applications);
                panel.activate(root.entry(false));
                root.phase++;
            } else if (root.phase === 6 && root.completed === 5) {
                root.check(panel.localMessage === "" && panel.closing);
                panel.closing = false;
                panel.activate(root.entry(true));
                root.phase++;
            } else if (root.phase === 7 && root.completed === 6) {
                root.check(panel.localMessage === "" && panel.closing);
                panel.closing = false;
                panel.services = ({taskbar});
                root.phase++;
            } else if (root.phase === 8) {
                root.check(panel.applications === taskbar.applications);
                taskbar.activate({application: root.entry(false)});
                root.phase++;
            } else if (root.phase === 9 && root.completed === 7) {
                root.check(panel.localMessage === "" && !panel.closing);
                console.log("TASKBAR " + JSON.stringify({checks: root.checks}));
                Qt.quit();
            }
        }
    }
    Timer {
        interval: 10000; running: true
        onTriggered: { console.error("Launch probe timed out at phase " + root.phase); Qt.quit(); }
    }
}
"""


# The hover notice and the menu of a group with long titles, on every theme and bar edge.
NOTICE_PROBE = """
import QtQuick
import QtQuick.Controls.Basic as Controls
import Quickshell
import qs.core
import "modules/tasks" as Taskbar
ShellRoot {
    id: root
    property int phase: 0
    property var result: ({})
    // Third-party titles: long, unbroken and with markup.
    readonly property string longTitle: "<b>Report</b> " + "quarterly figures ".repeat(16) + "end-of-title"
    readonly property string unbroken: "x".repeat(200) + "tail"
    readonly property var themes: ["retro-terminal", "cielo", "crystalshell", "eleven"]
    readonly property var edges: ["bottom", "top", "left", "right"]
    QtObject {
        id: mock
        readonly property var first: ({id: 1, title: root.longTitle})
        readonly property var second: ({id: 2, title: root.unbroken})
        function entry(count) {
            const windows = [first, second];
            for (let i = 3; i <= count; ++i) windows.push({id: i, title: i + " " + root.longTitle});
            return {application: {id: "editor.desktop", name: "Editor"}, window: first,
                windows: windows.slice(0, count), pinned: false};
        }
        property var items: [entry(30)]
        property var workspaces: [{number: 2, name: "Second"}]
        function icon(item) { return ""; }
        function activate(item) {}
    }
    Window {
        visible: true; width: 600; height: 600
        Taskbar.Widget {
            id: widget
            x: 280; y: 280; settings: ({}); screen: ({name: "TEST"}); services: ({taskbar: mock})
            width: implicitWidth; height: implicitHeight
        }
    }
    function find(parent, name) {
        if (parent.objectName === name) return parent;
        for (const child of parent.children ?? []) {
            const found = find(child, name);
            if (found) return found;
        }
        return null;
    }
    function button() { return find(widget, "taskbarItem-0"); }
    function tip() {
        const data = button().data;
        for (let i = 0; i < data.length; ++i)
            if (data[i]?.objectName === "taskbarToolTip") return data[i];
        return null;
    }
    // Every line inside its width, on two lines at most when it is a third-party title.
    function fits(text) {
        const title = !!text && (text.text.includes("quarterly") || text.text.includes("xxxx"));
        return !!text && text.width > 0 && text.paintedWidth <= text.width + 0.5
            && text.height + 0.5 >= text.implicitHeight && (!title || text.lineCount <= 2);
    }
    function noticeLines() {
        return Array.from(tip().contentItem.children).filter(child => child.textFormat !== undefined);
    }
    function cardTitles(parent, found) {
        if (parent.objectName === "thumbnailTitle") found.push(parent);
        for (const child of parent.children ?? []) cardTitles(child, found);
        return found;
    }
    // Whether a popup at that offset stays clear of the bar the button sits in.
    function clear(at, width, height) {
        const item = button();
        const side = widget.barPosition === "left" || widget.barPosition === "right";
        const margin = Math.max(0, (Theme.barHeight - (side ? item.width : item.height)) / 2);
        return widget.barPosition === "bottom" ? at.y + height <= -margin
            : widget.barPosition === "top" ? at.y >= item.height + margin
            : widget.barPosition === "left" ? at.x >= item.width + margin : at.x + width <= -margin;
    }
    function menuBounded() {
        const menu = widget.contextMenu;
        // Open, pin, the three moves, close all and each window: more than fit, so it scrolls.
        if (menu.count !== 36) return false;
        for (let i = 0; i < menu.count; ++i)
            if (!fits(menu.itemAt(i).contentItem)) return false;
        return menu.height <= widget.Screen.height - Theme.barHeight
            && menu.contentItem.contentHeight > menu.height && menu.contentItem.interactive;
    }
    property int extra: 0
    property double since: 0
    property bool broken: false
    // Qt lays out before a frame, and a busy machine runs the next tick without one: what does not hold
    // yet is read again. What stays wrong for three seconds is reported, and nothing is awaited after it.
    function settled(values) {
        if (broken || Object.values(values).every(value => value === true)) {
            since = 0;
            return true;
        }
        if (since === 0) since = Date.now();
        broken = Date.now() - since > 3000;
        return broken;
    }
    // After every theme and edge: a menu that grows while open, and a pressed icon.
    function finish() {
        if (extra === 0) {
            widget.barPosition = "bottom";
            widget.vertical = false;
            // A list of another length rebuilds the button: its notice gets `visible` bound again.
            mock.items = [];
            mock.items = [mock.entry(2)];
        } else if (extra === 1) {
            widget.showMenu(button());
        } else if (extra === 2) {
            result.grown = {small: widget.contextMenu.height};
            widget.contextMenu.entry = mock.entry(12);
        } else if (extra === 3) {
            const menu = widget.contextMenu;
            const grown = {taller: menu.height > result.grown.small,
                clear: clear(widget.lastMenuOffset, menu.width, menu.height)};
            if (!settled(grown)) return;
            result.grown = grown;
            menu.close();
        } else if (extra === 4) {
            if (!settled({closed: !widget.menuOpen})) return;
            const popup = tip();
            popup.delay = 0;
            popup.pointed = true;
            result.pressed = {before: popup.visible};
            button().clicked();
            result.pressed.after = popup.visible;
            mock.items = [];
            mock.items = [mock.entry(30)];
        } else if (extra === 5) {
            const popup = tip();
            popup.delay = 0;
            popup.pointed = true;
            result.pressed.rebuilt = popup.visible;
            popup.pointed = false;
            widget.dismissed = "";
            popup.pointed = true;
            result.pressed.left = popup.visible;
        } else {
            console.log("TASKBAR " + JSON.stringify(result));
            Qt.quit();
        }
        extra++;
    }
    Timer {
        interval: 60; running: true; repeat: true
        onTriggered: {
            const index = Math.floor(root.phase / 3);
            const step = root.phase % 3;
            if (index >= root.themes.length * root.edges.length) {
                root.finish();
                return;
            }
            const theme = root.themes[Math.floor(index / root.edges.length)];
            const edge = root.edges[index % root.edges.length];
            const key = theme + " " + edge;
            if (step === 0) {
                Theme.themeName = theme;
                widget.barPosition = edge;
                widget.vertical = edge === "left" || edge === "right";
                root.tip().delay = 0;
                root.tip().visible = true;
            } else if (step === 1) {
                const popup = root.tip();
                const lines = root.noticeLines().concat(root.cardTitles(popup.contentItem, []));
                const text = lines.map(line => line.text).join("\\n");
                const seen = {window: popup.popupType === Controls.Popup.Window, shown: popup.visible,
                    text: [root.longTitle, root.unbroken,
                        I18n.t("taskbar.more_windows", {count: 25})].every(line => text.includes(line))
                        && !text.includes("6 <b>"),
                    plain: lines.length > 0 && lines.every(line => line.textFormat === Text.PlainText),
                    bounded: lines.every(line => root.fits(line)) && popup.implicitHeight <= widget.Screen.height - Theme.barHeight
                        && popup.implicitWidth <= widget.Screen.width,
                    clear: root.clear(popup.at, popup.implicitWidth, popup.implicitHeight)};
                if (!root.settled(seen)) return;
                root.result[key] = seen;
                popup.visible = false;
                widget.showMenu(root.button());
            } else {
                const menu = widget.contextMenu;
                const seen = {menuShown: menu.visible, menuBounded: root.menuBounded(),
                    menuClear: root.clear(widget.lastMenuOffset, menu.width, menu.height)};
                if (!root.settled(seen)) return;
                Object.assign(root.result[key], seen);
                menu.close();
            }
            root.phase++;
        }
    }
}
"""


THUMBNAIL_PROBE = """
import QtQuick
import Quickshell
import qs.core
import "modules/tasks" as Taskbar
ShellRoot {
    id: root
    property int refreshed: 0
    property var result: ({})
    // The language the test reads its expected text from.
    Component.onCompleted: I18n.language = "en"
    QtObject {
        id: mock
        property var previews: ({})
        property var frames: ({2: {source: String(Qt.resolvedUrl("probe.svg")), width: 48, height: 48}})
        property int notices: 0
        function refreshTree() { root.refreshed++; }
    }
    Window {
        visible: true; width: 600; height: 600
        Item { Taskbar.TaskToolTip { id: tip; taskbar: mock; delay: 0 } }
    }
    function collect(parent, name, found) {
        if (parent.objectName === name) found.push(parent);
        for (const child of parent.children ?? []) collect(child, name, found);
        return found;
    }
    function read() {
        const titles = collect(tip.contentItem, "thumbnailTitle", []);
        const shown = name => collect(tip.contentItem, name, []).filter(item => item.visible).length;
        return {titles: titles.map(text => text.text), remembered: shown("thumbnailRemembered"),
            fallback: shown("thumbnailFallback")};
    }
    function lines() {
        return Array.from(tip.contentItem.children).filter(child => child.textFormat !== undefined)
            .map(text => text.text);
    }
    Timer {
        interval: 60; running: true; repeat: true
        property int step: 0
        onTriggered: {
            const notes = {id: 2, title: "<b>Notes</b>"}, other = {id: 3, title: "Other"};
            if (step === 0) {
                tip.entry = {window: notes, windows: [notes, other]};
                tip.pointed = true;
            } else if (step === 1) {
                root.result.group = root.read();
                root.result.old = root.collect(tip.contentItem, "thumbnailOld", [])
                    .filter(item => item.visible).length;
                root.result.descriptions = root.collect(tip.contentItem, "thumbnail", [])
                    .map(item => item.Accessible.description);
                root.result.lines = {group: root.lines()};
                root.result.refreshed = root.refreshed;
                root.result.notices = mock.notices;
                root.result.plain = root.collect(tip.contentItem, "thumbnailTitle", [])
                    .every(text => text.textFormat === Text.PlainText);
                tip.entry = {window: notes, windows: [notes]};
            } else if (step === 2) {
                root.result.single = root.read();
                tip.entry = {application: {id: "viewer.desktop", name: "Viewer"}, window: null, windows: []};
            } else {
                root.result.closed = root.read();
                root.result.lines.closed = root.lines();
                console.log("TASKBAR " + JSON.stringify(root.result));
                Qt.quit();
            }
            step++;
        }
    }
}
"""


THUMBNAIL_MENU_PROBE = """
import QtQuick
import Quickshell
import "modules/tasks" as Taskbar
ShellRoot {
    id: root
    property var result: ({})
    QtObject {
        id: mock
        property int notices: 0
        property var workspaces: []
        property var items: []
    }
    Window {
        visible: true; width: 600; height: 600
        Item { Taskbar.ContextMenu { id: menu; taskbar: mock } }
    }
    Timer {
        interval: 100; running: true; repeat: true
        property int step: 0
        onTriggered: {
            if (step === 0) {
                menu.open();
            } else if (step === 1) {
                root.result.open = mock.notices;
                menu.close();
            } else {
                root.result.closed = mock.notices;
                console.log("TASKBAR " + JSON.stringify(root.result));
                Qt.quit();
            }
            step++;
        }
    }
}
"""


THUMBNAIL_SERVICE_PROBE = """
import QtQuick
import Quickshell
import qs.core
ShellRoot {
    id: root
    property var result: ({paused: [], failed: [], unapplied: []})
    TaskbarService { id: taskbar }
    // Longer than the wait before a read: there is no Sway here, so none is started.
    Timer {
        interval: 200; running: true; repeat: true
        property int step: 0
        onTriggered: {
            if (step === 0) {
                root.result.paused.push(taskbar.paused);
                taskbar.locked = true;
                root.result.paused.push(taskbar.paused);
                taskbar.locked = false;
                taskbar.notices = 1;
                root.result.paused.push(taskbar.paused);
                taskbar.notices = 0;
                root.result.paused.push(taskbar.paused);
            }
            if (step < 3) {
                taskbar.treeReader.finished(step === 1 ? 0 : 1, "not json");
                root.result.failed.push([taskbar.retries, taskbar.reading]);
            } else if (step === 3) {
                taskbar.treeReader.finished(0, JSON.stringify({id: 1, type: "root", nodes: []}));
                root.result.read = taskbar.retries;
            } else if (step < 7) {
                // Its windows are read, but it cannot be applied: an app_id that is not text.
                taskbar.treeReader.finished(0, JSON.stringify(
                    {id: 1, type: "root", nodes: [{id: 2, type: "con", app_id: 5}]}));
                root.result.unapplied.push(taskbar.retries);
            } else {
                console.log("TASKBAR " + JSON.stringify(root.result));
                Qt.quit();
            }
            step++;
        }
    }
}
"""


THUMBNAIL_BUSY_TITLE_PROBE = """
import QtQuick
import Quickshell
import qs.core
ShellRoot {
    id: root
    property var result: ({})
    TaskbarService { id: taskbar }
    // There is no Sway here: the start and the end of each read are given by hand, in one turn, so
    // the read that the last event asked for is still pending.
    Timer {
        interval: 200; running: true
        onTriggered: {
            const cache = taskbar.thumbnailCache;
            const tree = JSON.stringify({id: 1, type: "root", nodes: []});
            taskbar.swayEvent("move");
            root.result.moved = cache.outdated;
            // The read of the move starts; a title changes before it ends.
            taskbar.moved = false;
            taskbar.swayEvent("title");
            taskbar.treeReader.finished(0, tree);
            root.result.titles = cache.outdated;
            // A move during a read is not in its tree.
            taskbar.moved = false;
            taskbar.swayEvent("move");
            taskbar.treeReader.finished(0, tree);
            root.result.during = cache.outdated;
            // The next read holds it, though titles keep changing.
            taskbar.moved = false;
            taskbar.swayEvent("title");
            taskbar.treeReader.finished(0, tree);
            root.result.next = cache.outdated;
            console.log("TASKBAR " + JSON.stringify(root.result));
            Qt.quit();
        }
    }
}
"""


THUMBNAIL_CACHE_PROBE = """
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    property var result: ({})
    property int shots: 0
    // Stands in for the capture of an output: there is no compositor here.
    Component {
        id: fake
        Item {
            id: shot
            property var screen: null
            property var cuts: []
            signal grabbed(int windowId, var result, int width, int height)
            signal finished()
            Component.onCompleted: root.shots++
            Timer {
                interval: 1; running: true
                onTriggered: {
                    for (const cut of shot.cuts)
                        shot.grabbed(cut.id, {url: "shot:" + cut.id}, cut.width, cut.height);
                    shot.finished();
                }
            }
        }
    }
    ThumbnailCache { id: cache; grabber: fake; settleTime: 10; enabled: true; ids: [2, 3] }
    // Stands in for pgrep: `false` finds no swaylock, `true` finds one.
    Component.onCompleted: cache.locker.executable = "/usr/bin/false"
    function show(id) {
        const crops = {};
        crops[id] = {output: Quickshell.screens[0].name, x: 0, y: 0, width: 960, height: 720};
        cache.focused = id;
        cache.crops = crops;
    }
    function read() { return {shots: root.shots, frames: Object.keys(cache.frames)}; }
    Timer {
        interval: 200; running: true; repeat: true
        property int step: 0
        onTriggered: {
            if (step === 0) {
                root.show(2);
            } else if (step === 1) {
                root.result.shown = root.read();
                const frame = cache.frames[2];
                root.result.shown.size = frame ? [frame.width, frame.height] : null;
                root.show(2);
            } else if (step === 2) {
                root.result.same = root.read();
                cache.focused = 0;
                cache.crops = {};
            } else if (step === 3) {
                root.result.hidden = root.read();
                cache.paused = true;
                root.show(3);
            } else if (step === 4) {
                root.result.paused = root.read();
                cache.paused = false;
            } else if (step === 5) {
                root.result.resumed = root.read();
                cache.outdated = true;
                cache.paused = true;
                cache.paused = false;
            } else if (step === 6) {
                // The tree of an event is still to be read: nothing is taken, not even after a pause.
                root.result.outdated = root.read();
                cache.outdated = false;
            } else if (step === 7) {
                // Once read, the same scene is taken again.
                root.result.reread = root.read();
                cache.paused = true;
                cache.paused = false;
            } else if (step === 8) {
                root.result.unchanged = root.read();
                cache.locker.executable = "/usr/bin/true";
                // Stands in for pidwait: it ends some time after the swaylock it waits for was found.
                cache.waiter.command = ["/usr/bin/sleep", "0.25"];
                root.show(2);
            } else if (step === 9) {
                root.result.swaylock = root.read();
                cache.locker.executable = "/usr/bin/false";
            } else if (step === 10) {
                root.result.unlocked = root.read();
                root.result.asked = cache.lockerArguments();
                cache.ids = [3];
                root.result.closed = root.read();
                cache.enabled = false;
                root.show(2);
            } else {
                root.result.off = root.read();
                console.log("TASKBAR " + JSON.stringify(root.result));
                Qt.quit();
            }
            step++;
        }
    }
}
"""


# pgrep ending with anything but 1: `ls` ends with 2 and a missing program never starts.
THUMBNAIL_LOCKER_FAILURE_PROBE = """
import QtQuick
import Quickshell
import qs.core
ShellRoot {
    id: root
    property var result: ({})
    property int shots: 0
    // What pgrep becomes while a picture is taken, so only the second ask gets it.
    property string swap: ""
    Component {
        id: fake
        Item {
            id: shot
            property var screen
            property var cuts: []
            signal grabbed(int id, var result, int width, int height)
            signal finished()
            Component.onCompleted: root.shots++
            Timer {
                interval: 1; running: true
                onTriggered: {
                    if (root.swap) cache.locker.executable = root.swap;
                    for (const cut of shot.cuts)
                        shot.grabbed(cut.id, {url: "shot:" + cut.id}, cut.width, cut.height);
                    shot.finished();
                }
            }
        }
    }
    ThumbnailCache { id: cache; grabber: fake; settleTime: 10; enabled: true; ids: [2] }
    // Each call is a new scene, as an event gives.
    function show(executable, x) {
        cache.locker.executable = executable;
        cache.crops = {2: {output: Quickshell.screens[0].name, x: x, y: 0, width: 100, height: 100}};
    }
    function read() { return {shots: root.shots, frames: Object.keys(cache.frames)}; }
    Timer {
        interval: 200; running: true; repeat: true
        property int step: 0
        onTriggered: {
            if (step === 0) {
                root.show("/usr/bin/ls", 0);
            } else if (step === 1) {
                root.result.error = root.read();
                cache.locker.timeoutMs = 50;
                root.show("/nonexistent/pgrep", 1);
            } else if (step === 2) {
                root.result.unstarted = root.read();
                cache.locker.timeoutMs = 2000;
                root.swap = "/usr/bin/ls";
                root.show("/usr/bin/false", 2);
            } else if (step === 3) {
                root.result.confirm = root.read();
                root.swap = "";
                root.show("/usr/bin/false", 3);
            } else {
                root.result.next = root.read();
                console.log("TASKBAR " + JSON.stringify(root.result));
                Qt.quit();
            }
            step++;
        }
    }
}
"""


THUMBNAIL_CROP_PROBE = """
import QtQuick
import Quickshell
import "modules/tasks" as Taskbar
ShellRoot {
    id: root
    property var result: ({})
    property var first: null
    property real left: 0
    QtObject {
        id: mock
        property var previews: ({})
        function dispatch(id, action) {}
    }
    Window {
        visible: true; width: 600; height: 600
        // Closed well before the next step.
        Item { Taskbar.TaskToolTip { id: tip; taskbar: mock; delay: 0; lingerTime: 10 } }
    }
    // The capture, unless another name is given.
    function find(parent, name) {
        if (parent.objectName === (name ?? "thumbnailCapture")) return parent;
        for (const child of parent.children ?? []) {
            const found = find(child, name);
            if (found) return found;
        }
        return null;
    }
    // Every tree read gives a new object, with the same values or not.
    function place(x, width) {
        mock.previews = {2: {output: Quickshell.screens[0].name, x: x, y: 0, width: width ?? 100, height: 100}};
    }
    Timer {
        interval: 60; running: true; repeat: true
        property int step: 0
        onTriggered: {
            if (step === 0) {
                root.place(0);
                tip.entry = {window: {id: 2}, windows: [{id: 2}, {id: 3}]};
                // Offscreen, hover is unreliable: set it by hand.
                tip.overNotice = false;
                tip.pointed = true;
            } else if (step === 1) {
                root.first = root.find(tip.contentItem).item;
                root.result.open = root.first !== null;
                // The picture keeps the proportion of its window.
                const card = root.find(tip.contentItem, "thumbnail");
                root.result.square = card.imageWidth > 0 && card.imageWidth === card.imageHeight;
                root.place(0);
            } else if (step === 2) {
                root.result.kept = root.find(tip.contentItem).item === root.first;
                root.place(10);
            } else if (step === 3) {
                root.result.moved = root.find(tip.contentItem).active;
                tip.pointed = false;
            } else if (step === 4) {
                tip.pointed = true;
            } else if (step === 5) {
                root.first = root.find(tip.contentItem).item;
                root.result.reopened = root.first !== null;
                root.left = root.first.x;
                tip.closeWindow("3");
                root.place(20, 200);
            } else if (step === 6) {
                const card = root.find(tip.contentItem, "thumbnail");
                root.result.held = root.find(tip.contentItem).item === root.first
                    && root.first.x === root.left && card.imageWidth === card.imageHeight;
                tip.pointed = false;
            } else if (step === 7) {
                tip.pointed = true;
            } else if (step === 8) {
                const card = root.find(tip.contentItem, "thumbnail");
                root.result.released = card.imageWidth > card.imageHeight;
                root.place(30, 200);
            } else {
                root.result.discarded = !root.find(tip.contentItem).active;
                console.log("TASKBAR " + JSON.stringify(root.result));
                Qt.quit();
            }
            step++;
        }
    }
}
"""


THUMBNAIL_LONG_TITLE_PROBE = """
import QtQuick
import Quickshell
import qs.core
import "modules/tasks" as Taskbar
ShellRoot {
    id: root
    QtObject {
        id: mock
        property var previews: ({})
    }
    Window {
        visible: true; width: 600; height: 600
        Item { Taskbar.TaskToolTip { id: tip; taskbar: mock; delay: 0 } }
    }
    function collect(parent, name, found) {
        if (parent.objectName === name) found.push(parent);
        for (const child of parent.children ?? []) collect(child, name, found);
        return found;
    }
    Timer {
        interval: 60; running: true; repeat: true
        property int step: 0
        onTriggered: {
            if (step++ === 0) {
                const half = {output: Quickshell.screens[0].name, x: 0, y: 0, width: 950, height: 1040};
                // A very wide window beside a tall one: the cards are still level.
                const wide = {output: half.output, x: 0, y: 0, width: 1900, height: 500};
                mock.previews = {2: half, 3: wide};
                const long = {id: 2, title: "Pull request #612 - swayshell - Mozilla Firefox"};
                tip.entry = {window: long, windows: [long, {id: 3, title: "Other"}]};
                tip.pointed = true;
                return;
            }
            const title = root.collect(tip.contentItem, "thumbnailTitle", [])[0];
            const cards = root.collect(tip.contentItem, "thumbnail", []);
            console.log("TASKBAR " + JSON.stringify({lines: title.lineCount, cut: title.truncated,
                level: cards[0].implicitHeight === cards[1].implicitHeight,
                wide: cards.every(card => card.width >= Theme.scaled(272)),
                radius: cards.every(card => card.radius === Theme.controlRadius)}));
            Qt.quit();
        }
    }
}
"""


# Four windows in two rows: closing two of them shrinks neither side of the notice while it is shown.
NOTICE_SIZE_PROBE = """
import QtQuick
import Quickshell
import "modules/tasks" as Taskbar
ShellRoot {
    id: root
    property var result: ({})
    property var size: []
    QtObject {
        id: mock
        property var previews: ({})
        function dispatch(id, action) {}
    }
    Window {
        visible: true; width: 600; height: 600
        Item { Taskbar.TaskToolTip { id: tip; taskbar: mock; delay: 0; lingerTime: 10 } }
        // With its own limits, which the notice replaces.
        Taskbar.WindowThumbnail { id: bare; visible: false }
    }
    function show(ids) {
        const windows = ids.map(id => ({id: id, title: "w" + id}));
        tip.entry = {window: windows[0], windows: windows};
    }
    function current() { return [tip.implicitWidth, tip.implicitHeight]; }
    function kept() { return current().every((side, index) => side === root.size[index]); }
    function collect(parent, name, found) {
        if (parent.objectName === name) found.push(parent);
        for (const child of parent.children ?? []) collect(child, name, found);
        return found;
    }
    function grid() { return collect(tip.contentItem, "thumbnails", [])[0]; }
    // The notice is at least as tall as its cards, which have a height.
    function tall() {
        const cards = collect(tip.contentItem, "thumbnail", []);
        return cards.length > 0 && cards.every(card => card.height > 0)
            && grid().implicitHeight > 0 && tip.contentHeight >= grid().implicitHeight
            && tip.implicitHeight >= grid().implicitHeight;
    }
    // The height of a card, which follows that of its picture.
    function card() { return collect(tip.contentItem, "thumbnail", [])[0].implicitHeight; }
    property real cardHeight: 0
    Timer {
        interval: 60; running: true; repeat: true
        property int step: 0
        onTriggered: {
            if (step === 0) {
                root.show([2, 3, 4, 5]);
                // Offscreen, hover is unreliable: set it by hand.
                tip.overNotice = false;
                tip.pointed = true;
            } else if (step === 1) {
                root.size = root.current();
                root.cardHeight = root.card();
                root.result.tallOpened = root.tall();
                tip.closeWindow("5");
                root.show([2, 3, 4]);
            } else if (step === 2) {
                root.result.oneRow = root.kept();
                root.result.tallOneRow = root.tall();
                root.result.picturesOneRow = root.card() === root.cardHeight;
                tip.closeWindow("4");
                root.show([2, 3]);
            } else if (step === 3) {
                root.result.twoCards = root.kept();
                root.result.tallTwoCards = root.tall();
                root.result.picturesTwoCards = root.card() === root.cardHeight;
                const cards = root.grid();
                root.result.centred = cards.x > 0
                    && Math.abs(2 * cards.x + cards.width - cards.parent.width) <= 1;
                tip.pointed = false;
            } else if (step === 4) {
                tip.pointed = true;
            } else {
                // Opened again, it takes the size of what it shows.
                const now = root.current();
                root.result.released = now[0] < root.size[0] && now[1] < root.size[1];
                root.result.tallReopened = root.tall();
                root.result.limits = bare.minimumWidth <= bare.maximumWidth;
                console.log("TASKBAR " + JSON.stringify(root.result));
                Qt.quit();
            }
            step++;
        }
    }
}
"""


# Six windows: closing one brings a card that was left out.
NOTICE_NEW_CARD_PROBE = """
import QtQuick
import Quickshell
import "modules/tasks" as Taskbar
ShellRoot {
    id: root
    property var result: ({})
    property var windows: [2, 3, 4, 5, 6, 7].map(id => ({id: id, title: "w" + id}))
    QtObject {
        id: mock
        property var previews: ({})
        function dispatch(id, action) {}
    }
    Window {
        visible: true; width: 600; height: 600
        // Closed well before the next step.
        Item { Taskbar.TaskToolTip { id: tip; taskbar: mock; delay: 0; lingerTime: 10 } }
    }
    function collect(parent, name, found) {
        if (parent.objectName === name) found.push(parent);
        for (const child of parent.children ?? []) collect(child, name, found);
        return found;
    }
    // Whether each card has a capture, by its title.
    function captures() {
        const found = {};
        for (const card of collect(tip.contentItem, "thumbnail", []))
            found[card.title] = collect(card, "thumbnailCapture", [])[0].active;
        return found;
    }
    Timer {
        interval: 60; running: true; repeat: true
        property int step: 0
        onTriggered: {
            if (step === 0) {
                const previews = {};
                for (const window of root.windows)
                    previews[window.id] = {output: Quickshell.screens[0].name, x: 0, y: 0,
                        width: 100, height: 100};
                mock.previews = previews;
                tip.entry = {window: root.windows[0], windows: root.windows};
                // Offscreen, hover is unreliable: set it by hand.
                tip.overNotice = false;
                tip.pointed = true;
            } else if (step === 1) {
                root.result.open = root.captures();
                tip.closeWindow("2");
                // As the next tree read would.
                tip.entry = {window: root.windows[1], windows: root.windows.slice(1)};
            } else if (step === 2) {
                root.result.closed = root.captures();
                tip.pointed = false;
            } else if (step === 3) {
                tip.pointed = true;
            } else {
                root.result.reopened = root.captures();
                console.log("TASKBAR " + JSON.stringify(root.result));
                Qt.quit();
            }
            step++;
        }
    }
}
"""


# The app opens a window while its notice and its picker are on screen.
NOTICE_OPENED_PROBE = """
import QtQuick
import QtQuick.Controls.Basic as Controls
import Quickshell
import "modules/tasks" as Taskbar
ShellRoot {
    id: root
    property var result: ({notice: {}, picker: {}})
    QtObject {
        id: mock
        property var previews: ({})
        function dispatch(id, action) {}
    }
    Window {
        visible: true; width: 600; height: 600
        Item { Taskbar.TaskToolTip { id: tip; taskbar: mock; delay: 0; lingerTime: 10 } }
        Item { id: anchor; width: 40; height: 40; property var modelData: null }
        Item { Taskbar.TaskPicker { id: picker; taskbar: mock; popupType: Controls.Popup.Item } }
    }
    function group(ids) {
        const windows = ids.map(id => ({id: id, title: "w" + id}));
        return {window: windows[0], windows: windows};
    }
    function collect(parent, name, found) {
        if (parent.objectName === name) found.push(parent);
        for (const child of parent.children ?? []) collect(child, name, found);
        return found;
    }
    // Whether each card has a capture, by its title.
    function captures(popup) {
        const found = {};
        for (const card of collect(popup.contentItem, "thumbnail", []))
            found[card.title] = collect(card, "thumbnailCapture", [])[0].active;
        return found;
    }
    function record(key) {
        result.notice[key] = captures(tip);
        result.picker[key] = captures(picker);
    }
    Timer {
        interval: 60; running: true; repeat: true
        property int step: 0
        onTriggered: {
            if (step === 0) {
                const previews = {};
                for (const id of [2, 3, 4])
                    previews[id] = {output: Quickshell.screens[0].name, x: 0, y: 0, width: 100, height: 100};
                mock.previews = previews;
                tip.entry = root.group([2, 3]);
                anchor.modelData = root.group([2, 3]);
                // Offscreen, hover is unreliable: set it by hand.
                tip.overNotice = false;
                tip.pointed = true;
                picker.toggle(anchor);
            } else if (step === 1) {
                root.record("open");
                tip.entry = root.group([2, 3, 4]);
                anchor.modelData = root.group([2, 3, 4]);
            } else if (step === 2) {
                root.record("opened");
                tip.pointed = false;
                picker.close();
            } else if (step === 3) {
                tip.pointed = true;
                picker.toggle(anchor);
            } else {
                root.record("reopened");
                console.log("TASKBAR " + JSON.stringify(root.result));
                Qt.quit();
            }
            step++;
        }
    }
}
"""


NOTICE_FADE_PROBE = """
import QtQuick
import Quickshell
import qs.core
import "modules/tasks" as Taskbar
ShellRoot {
    id: root
    property var result: ({})
    property var seen: []
    QtObject {
        id: mock
        property var previews: ({})
    }
    Window {
        visible: true; width: 600; height: 600
        Item {
            Taskbar.TaskToolTip {
                id: tip
                taskbar: mock
                delay: 0
                lingerTime: 10
                onOpacityChanged: root.seen.push(opacity)
            }
        }
    }
    Timer {
        interval: 300; running: true; repeat: true
        property int step: 0
        onTriggered: {
            if (step === 0) {
                Theme.panelAnimation = false;
                tip.entry = {window: {id: 2}, windows: [{id: 2}]};
                // Offscreen, hover is unreliable: set it by hand.
                tip.overNotice = false;
                tip.pointed = true;
            } else if (step === 1) {
                root.result.off = {full: tip.visible && tip.opacity === 1,
                    faded: root.seen.some(value => value > 0 && value < 1)};
                tip.pointed = false;
            } else if (step === 2) {
                Theme.panelAnimation = true;
                root.seen = [];
                tip.pointed = true;
            } else {
                root.result.on = {full: tip.visible && tip.opacity === 1,
                    faded: root.seen.some(value => value < 1)};
                console.log("TASKBAR " + JSON.stringify(root.result));
                Qt.quit();
            }
            step++;
        }
    }
}
"""


LARGE_GROUP_PROBE = """
import QtQuick
import Quickshell
import "modules/tasks" as Taskbar
ShellRoot {
    id: root
    property var result: ({})
    property var first: null
    QtObject {
        id: mock
        property var previews: ({})
    }
    Window {
        visible: true; width: 600; height: 600
        Item { Taskbar.TaskToolTip { id: tip; taskbar: mock; delay: 0 } }
    }
    function collect(parent, found) {
        if (parent.objectName === "thumbnailTitle") found.push(parent);
        for (const child of parent.children ?? []) collect(child, found);
        return found;
    }
    // Only the last two windows of the group are on screen.
    function place() {
        const part = {output: Quickshell.screens[0].name, x: 0, y: 0, width: 100, height: 100};
        mock.previews = {6: part, 7: part};
    }
    Timer {
        interval: 60; running: true; repeat: true
        property int step: 0
        onTriggered: {
            if (step === 0) {
                const windows = [1, 2, 3, 4, 5, 6, 7].map(id => ({id: id, title: "w" + id}));
                root.place();
                tip.entry = {application: {id: "editor.desktop", name: "Editor"},
                    window: windows[0], windows: windows};
                tip.pointed = true;
            } else if (step === 1) {
                const titles = root.collect(tip.contentItem, []);
                root.first = titles[0];
                root.result.titles = titles.map(text => text.text);
                root.result.lines = tip.notice.lines;
                root.result.hidden = tip.notice.hidden;
                root.place();
            } else {
                root.result.kept = root.collect(tip.contentItem, [])[0] === root.first;
                console.log("TASKBAR " + JSON.stringify(root.result));
                Qt.quit();
            }
            step++;
        }
    }
}
"""


MENU_TITLE_PROBE = """
import QtQuick
import Quickshell
import "modules/tasks" as Taskbar
ShellRoot {
    id: root
    property var result: ({widget: {}, dock: {}})
    property var first: null
    // A new list with new objects, as after every tree read.
    function list(title) {
        const window = {id: 2, title: title};
        return [{application: null, window: window, windows: [window], pinned: false}];
    }
    QtObject {
        id: mock
        property var items: root.list("One")
        property var workspaces: []
        function icon(item) { return ""; }
    }
    Window {
        visible: true; width: 600; height: 600
        Taskbar.Widget {
            id: widget
            x: 100; y: 500; settings: ({}); screen: ({name: "TEST"}); services: ({taskbar: mock})
            width: implicitWidth; height: implicitHeight
        }
        Taskbar.Dock {
            id: dock
            x: 300; y: 500; width: implicitWidth; height: implicitHeight
            taskbar: mock
        }
    }
    function find(parent, name) {
        if (parent.objectName === name) return parent;
        for (const child of parent.children ?? []) {
            const found = find(child, name);
            if (found) return found;
        }
        return null;
    }
    function open(surface, name, key) {
        first = find(surface, name);
        surface.showMenu(first);
        result[key].opened = surface.contextMenu.visible;
    }
    function check(surface, name, key, title) {
        const button = find(surface, name);
        result[key].open = surface.contextMenu.visible;
        result[key].kept = button === first;
        result[key].updated = button.description === title;
        surface.contextMenu.close();
    }
    Timer {
        interval: 100; running: true; repeat: true
        property int step: 0
        onTriggered: {
            if (step === 0) {
                root.open(widget, "taskbarItem-0", "widget");
            } else if (step === 1) {
                mock.items = root.list("Two");
            } else if (step === 2) {
                root.check(widget, "taskbarItem-0", "widget", "Two");
            } else if (step === 3) {
                root.open(dock, "dockItem-0", "dock");
            } else if (step === 4) {
                mock.items = root.list("Three");
            } else if (step === 5) {
                root.check(dock, "dockItem-0", "dock", "Three");
            } else {
                console.log("TASKBAR " + JSON.stringify(root.result));
                Qt.quit();
            }
            step++;
        }
    }
}
"""


MENU_CHANGE_PROBE = """
import QtQuick
import Quickshell
import "modules/tasks" as Taskbar
ShellRoot {
    id: root
    property var result: ({widget: {}, dock: {}})
    function entry(name, ids) {
        const windows = ids.map(id => ({id: id, title: "Window " + id}));
        return {application: {id: name + ".desktop", name: name}, window: windows[0],
            windows: windows, pinned: false};
    }
    // [name, list the menu opens on, list that replaces it]
    readonly property var cases: [
        ["reordered", [entry("a", [1]), entry("b", [2])], [entry("b", [2]), entry("a", [1])]],
        ["gained", [entry("a", [1, 2])], [entry("a", [1, 2, 3])]],
        ["lost", [entry("a", [1, 2])], [entry("a", [1])]],
        ["shuffled", [entry("a", [1, 2])], [entry("a", [2, 1])]],
        ["grown", [entry("a", [1])], [entry("a", [1]), entry("b", [2])]],
        ["shrunk", [entry("a", [1]), entry("b", [2])], [entry("a", [1])]],
        ["emptied", [entry("a", [1])], []]
    ]
    QtObject {
        id: mock
        property string grouping: "combined"
        property var items: []
        property var workspaces: []
        function icon(item) { return ""; }
    }
    Window {
        visible: true; width: 600; height: 600
        Taskbar.Widget {
            id: widget
            x: 100; y: 500; settings: ({}); screen: ({name: "TEST"}); services: ({taskbar: mock})
            width: implicitWidth; height: implicitHeight
        }
        Taskbar.Dock {
            id: dock
            x: 300; y: 500; width: implicitWidth; height: implicitHeight
            taskbar: mock
        }
    }
    function find(parent, name) {
        if (parent.objectName === name) return parent;
        for (const child of parent.children ?? []) {
            const found = find(child, name);
            if (found) return found;
        }
        return null;
    }
    Timer {
        interval: 100; running: true; repeat: true
        property int step: 0
        onTriggered: {
            const index = Math.floor(step / 3);
            if (index >= 2 * root.cases.length) {
                console.log("TASKBAR " + JSON.stringify(root.result));
                Qt.quit();
                return;
            }
            const docked = index >= root.cases.length;
            const surface = docked ? dock : widget;
            const key = docked ? "dock" : "widget";
            const [name, before, after] = root.cases[index % root.cases.length];
            if (step % 3 === 0) {
                mock.items = before;
            } else if (step % 3 === 1) {
                surface.showMenu(root.find(surface, docked ? "dockItem-0" : "taskbarItem-0"));
                root.result[key][name] = [surface.contextMenu.visible];
                mock.items = after;
            } else {
                root.result[key][name].push(surface.contextMenu.visible);
                surface.contextMenu.close();
            }
            step++;
        }
    }
}
"""


REORDER_CLICK_PROBE = """
import QtQuick
import QtTest
import Quickshell
import "modules/tasks" as Taskbar
ShellRoot {
    id: root
    property var actions: []
    property var result: ({widget: {}, dock: {}})
    readonly property var one: ({application: null, window: {id: 1, title: "One"}, pinned: false})
    readonly property var two: ({application: null, window: {id: 2, title: "Two"}, pinned: false})
    TestCase { id: mouse; when: false }
    QtObject {
        id: mock
        property var items: []
        property var workspaces: []
        function icon(item) { return ""; }
        function activate(item) { root.actions = root.actions.concat(["activate:" + item.window.id]); }
        function secondaryActivate(item) { root.actions = root.actions.concat(["secondary:" + item.window.id]); }
    }
    Window {
        visible: true; width: 600; height: 600
        Taskbar.Widget {
            id: widget
            x: 100; y: 500; settings: ({}); screen: ({name: "TEST"}); services: ({taskbar: mock})
            width: implicitWidth; height: implicitHeight
        }
        Taskbar.Dock {
            id: dock
            x: 300; y: 500; width: implicitWidth; height: implicitHeight
            taskbar: mock
        }
    }
    function find(parent, name) {
        if (parent.objectName === name) return parent;
        for (const child of parent.children ?? []) {
            const found = find(child, name);
            if (found) return found;
        }
        return null;
    }
    // Presses the first button, optionally reorders the list under the pointer and releases.
    function click(button, which, reorder) {
        mock.items = [one, two];
        actions = [];
        mouse.mousePress(button, button.width / 2, button.height / 2, which);
        if (reorder) mock.items = [two, one];
        mouse.mouseRelease(button, button.width / 2, button.height / 2, which);
        return actions;
    }
    // Clicks and presses again before the first press is forgotten; then reorders the list and releases.
    function again(button, which) {
        click(button, which, false);
        actions = [];
        mouse.mousePress(button, button.width / 2, button.height / 2, which);
        // The forgetting left pending by the first release would run here, with the button held.
        mouse.wait(20);
        mock.items = [two, one];
        mouse.mouseRelease(button, button.width / 2, button.height / 2, which);
        return actions;
    }
    // The window the open context menu is for, if it is open.
    function menu(surface) {
        const menu = surface.contextMenu;
        return menu.visible ? ["menu:" + menu.entry?.window?.id] : [];
    }
    Timer {
        interval: 100; running: true; repeat: true
        property int step: 0
        onTriggered: {
            const docked = step >= 6;
            const surface = docked ? dock : widget;
            const result = root.result[docked ? "dock" : "widget"];
            if (step === 12) {
                console.log("TASKBAR " + JSON.stringify(root.result));
                Qt.quit();
                return;
            }
            const phase = step % 6;
            // The second time, after the shorter list: two buttons again.
            if (phase === 0 || phase === 3) {
                mock.items = [root.one, root.two];
            } else if (phase === 5) {
                result.still_right = root.menu(surface);
                surface.contextMenu.close();
            } else {
                const button = root.find(surface, docked ? "dockItem-0" : "taskbarItem-0");
                if (phase === 1) {
                    result.still_left = root.click(button, Qt.LeftButton, false);
                    result.still_middle = root.click(button, Qt.MiddleButton, false);
                    result.left = root.click(button, Qt.LeftButton, true);
                    result.middle = root.click(button, Qt.MiddleButton, true);
                    result.again_left = root.again(button, Qt.LeftButton);
                    result.again_middle = root.again(button, Qt.MiddleButton);
                } else if (phase === 4) {
                    root.click(button, Qt.RightButton, true);
                    result.right = root.menu(surface);
                    surface.contextMenu.close();
                    // Left open: read on the next step.
                    root.click(button, Qt.RightButton, false);
                } else {
                    // Activation with no press, as from the keyboard, after the release was handled.
                    root.actions = [];
                    button.clicked();
                    result.no_press = root.actions;
                    // A shorter list rebuilds the buttons while the icon is still held.
                    const at = button.mapToItem(surface, button.width / 2, button.height / 2);
                    root.actions = [];
                    mouse.mousePress(surface, at.x, at.y, Qt.LeftButton);
                    mock.items = [root.one];
                    mouse.mouseRelease(surface, at.x, at.y, Qt.LeftButton);
                    result.resized = root.actions;
                }
            }
            step++;
        }
    }
}
"""


NOTICE_REORDER_PROBE = """
import QtQuick
import Quickshell
import "modules/tasks" as Taskbar
ShellRoot {
    id: root
    property var result: ({widget: {}, dock: {}})
    function entry(id, title) {
        return {application: null, window: {id: id, title: title}, pinned: false};
    }
    QtObject {
        id: mock
        property var items: []
        property var workspaces: []
        function icon(item) { return ""; }
        function activate(item) {}
    }
    Window {
        visible: true; width: 600; height: 600
        Taskbar.Widget {
            id: widget
            x: 100; y: 500; settings: ({}); screen: ({name: "TEST"}); services: ({taskbar: mock})
            width: implicitWidth; height: implicitHeight
        }
        Taskbar.Dock {
            id: dock
            x: 300; y: 500; width: implicitWidth; height: implicitHeight
            taskbar: mock
        }
    }
    function find(parent, name) {
        if (parent.objectName === name) return parent;
        for (const child of parent.children ?? []) {
            const found = find(child, name);
            if (found) return found;
        }
        return null;
    }
    // The notice of the first button: the pointer stays over that button all along.
    function tip(docked) {
        const data = find(docked ? dock : widget, docked ? "dockItem-0" : "taskbarItem-0").data;
        for (let i = 0; i < data.length; ++i)
            if (data[i]?.objectName === (docked ? "dockToolTip" : "taskbarToolTip")) return data[i];
        return null;
    }
    Timer {
        interval: 100; running: true; repeat: true
        property int step: 0
        onTriggered: {
            const docked = step >= 8;
            const result = root.result[docked ? "dock" : "widget"];
            if (step === 16) {
                console.log("TASKBAR " + JSON.stringify(root.result));
                Qt.quit();
                return;
            }
            const phase = step % 8;
            if (phase === 0) {
                // A list of another length: new buttons, with nothing pointed or pressed.
                mock.items = [];
                mock.items = [root.entry(1, "One"), root.entry(2, "Two")];
            } else if (phase === 1) {
                root.tip(docked).delay = 0;
                root.tip(docked).pointed = true;
            } else if (phase === 2) {
                result.before = root.tip(docked).visible;
                root.find(docked ? dock : widget, docked ? "dockItem-0" : "taskbarItem-0").clicked();
            } else if (phase === 3) {
                result.pressed = root.tip(docked).visible;
                mock.items = [root.entry(1, "Uno"), root.entry(2, "Two")];
            } else if (phase === 4) {
                result.retitled = root.tip(docked).visible;
                mock.items = [root.entry(2, "Two"), root.entry(1, "Uno")];
            } else if (phase === 5) {
                result.other = root.tip(docked).visible;
                mock.items = [root.entry(1, "Uno"), root.entry(2, "Two")];
            } else if (phase === 6) {
                result.back = root.tip(docked).visible;
                // Pressed again, and the list is rebuilt with the same entry under the pointer.
                root.find(docked ? dock : widget, docked ? "dockItem-0" : "taskbarItem-0").clicked();
                mock.items = [];
                mock.items = [root.entry(1, "Uno"), root.entry(2, "Two")];
            } else {
                const popup = root.tip(docked);
                popup.delay = 0;
                popup.pointed = true;
                result.rebuilt = popup.visible;
                popup.pointed = false;
                (docked ? dock : widget).dismissed = "";
                popup.pointed = true;
                result.left = popup.visible;
            }
            step++;
        }
    }
}
"""


PICKER_DESTROY_PROBE = """
import QtQuick
import QtQuick.Controls.Basic as Controls
import Quickshell
import "modules/tasks" as Taskbar
ShellRoot {
    id: root
    property var result: ({})
    QtObject {
        id: mock
        property int notices: 0
    }
    Window {
        visible: true; width: 600; height: 600
        Item {
            id: anchor
            width: 40; height: 40
            readonly property var modelData: ({window: {id: 2, title: "Notes"},
                windows: [{id: 2, title: "Notes"}, {id: 3, title: "Other"}]})
        }
        Loader {
            id: loader
            sourceComponent: Component {
                Taskbar.TaskPicker { taskbar: mock; popupType: Controls.Popup.Item }
            }
        }
    }
    Timer {
        interval: 100; running: true; repeat: true
        property int step: 0
        onTriggered: {
            if (step === 0) {
                loader.item.toggle(anchor);
            } else if (step === 1) {
                root.result.open = mock.notices;
                loader.active = false;
            } else {
                root.result.destroyed = mock.notices;
                console.log("TASKBAR " + JSON.stringify(root.result));
                Qt.quit();
            }
            step++;
        }
    }
}
"""


PICKER_LAZY_PROBE = """
import QtQuick
import QtQuick.Controls.Basic as Controls
import Quickshell
import qs.core
import "modules/tasks" as Taskbar
ShellRoot {
    id: root
    property var result: ({})
    QtObject { id: mock }
    Window {
        visible: true; width: 600; height: 600
        Item {
            id: anchor
            width: 40; height: 40
            property var modelData: root.group([2, 3])
        }
        Item { Taskbar.TaskPicker { id: picker; taskbar: mock; popupType: Controls.Popup.Item } }
    }
    function group(ids) {
        const windows = ids.map(id => ({id: id, title: "w" + id}));
        return {window: windows[0], windows: windows};
    }
    function cards(parent) {
        let found = parent.objectName === "thumbnail" ? 1 : 0;
        for (const child of parent.children ?? []) found += cards(child);
        return found;
    }
    Timer {
        interval: 100; running: true; repeat: true
        property int step: 0
        property real placed: 0
        onTriggered: {
            if (step === 0) {
                picker.parent = anchor;
                anchor.modelData = root.group([2, 3, 4]);
            } else if (step === 1) {
                root.result.closed = root.cards(picker.contentItem);
                anchor.modelData = root.group([2, 3]);
                picker.toggle(anchor);
                // Read before the event loop runs again: the size it is placed with.
                root.result.toggled = root.cards(picker.contentItem);
                placed = picker.implicitWidth;
            } else if (step === 2) {
                root.result.measured = placed > 2 * picker.cardGap + 200 && placed === picker.implicitWidth;
                picker.close();
            } else if (step === 3) {
                anchor.modelData = root.group([2, 3, 4]);
            } else {
                root.result.reclosed = root.cards(picker.contentItem);
                console.log("TASKBAR " + JSON.stringify(root.result));
                Qt.quit();
            }
            step++;
        }
    }
}
"""


PICKER_PROBE = """
import QtQuick
import QtQuick.Controls.Basic as Controls
import QtTest
import Quickshell
import qs.core
import "modules/tasks" as Taskbar
ShellRoot {
    id: root
    property var actions: []
    property var result: ({widget: {}, dock: {}})
    Component.onCompleted: I18n.language = "en"
    readonly property var one: ({application: {id: "viewer.desktop", name: "Viewer"},
        window: {id: 1, title: "Single"}, windows: [{id: 1, title: "Single"}], pinned: false})
    function group(windows) {
        return {application: {id: "editor.desktop", name: "Editor"}, window: windows[0],
            windows: windows, pinned: false};
    }
    readonly property var both: [{id: 2, title: "Notes"}, {id: 3, title: "Other"}]
    QtObject {
        id: mock
        property var items: []
        property var workspaces: []
        property var previews: ({})
        property var frames: ({2: {source: String(Qt.resolvedUrl("probe.svg")), width: 48, height: 48}})
        property int notices: 0
        property string grouping: "combined"
        function icon(item) { return ""; }
        function activate(item) { root.actions = root.actions.concat(["activate", item.window.id]); }
        function dispatch(id, action) { root.actions = root.actions.concat([[action, id]]); }
    }
    Window {
        id: window
        visible: true; width: 1200; height: 600
        Rectangle { id: backdrop; anchors.fill: parent }
        Item { TestEvent { id: events } }
        Taskbar.Widget {
            id: widget
            x: 500; y: 20; settings: ({}); screen: ({name: "TEST"}); services: ({taskbar: mock})
            width: implicitWidth; height: implicitHeight
        }
        Taskbar.Dock {
            id: dock
            x: 600; y: 500; width: implicitWidth; height: implicitHeight
            taskbar: mock
        }
    }
    function find(parent, name, found) {
        if (parent.objectName === name) found.push(parent);
        for (const child of parent.children ?? []) find(child, name, found);
        return found;
    }
    // Each icon has its own picker; null while there is no icon.
    function pickerOf(surface) {
        const docked = surface === dock;
        const data = find(surface, docked ? "dockItem-0" : "taskbarItem-0", [])[0]?.data ?? [];
        for (let i = 0; i < data.length; ++i)
            if (data[i]?.objectName === (docked ? "dockPicker" : "taskbarPicker")) return data[i];
        return null;
    }
    Timer {
        interval: 100; running: true; repeat: true
        property int step: 0
        onTriggered: {
            if (step === 20) {
                console.log("TASKBAR " + JSON.stringify(root.result));
                Qt.quit();
                return;
            }
            const docked = step >= 10;
            const surface = docked ? dock : widget;
            const result = root.result[docked ? "dock" : "widget"];
            const phase = step % 10;
            const picker = root.pickerOf(surface);
            const button = () => root.find(surface, docked ? "dockItem-0" : "taskbarItem-0", [])[0];
            const texts = name => root.find(picker.contentItem, name, []).filter(text => text.visible)
                .map(text => text.text);
            if (phase === 0) {
                window.requestActivate();
                mock.items = [root.one];
            } else if (phase === 1) {
                root.actions = [];
                button().clicked();
                result.single = [root.actions, picker.visible];
                mock.items = [];
                mock.items = [root.group(root.both)];
            } else if (phase === 2) {
                // Inside the window, so that keys and clicks reach it offscreen.
                picker.popupType = Controls.Popup.Item;
                root.actions = [];
                button().clicked();
            } else if (phase === 3) {
                const data = button().data;
                let tip = null;
                for (let i = 0; i < data.length; ++i)
                    if (data[i]?.objectName === (docked ? "dockToolTip" : "taskbarToolTip")) tip = data[i];
                tip.delay = 0;
                tip.pointed = true;
                const shown = name => root.find(picker.contentItem, name, []).filter(item => item.visible).length;
                result.group = [root.actions, picker.visible, surface.menuOpen, texts("thumbnailTitle"),
                    shown("thumbnailRemembered"), shown("thumbnailFallback"), tip.visible, mock.notices];
                tip.pointed = false;
                events.mouseClick(button(), button().width / 2, button().height / 2,
                    Qt.LeftButton, Qt.NoModifier, 0);
            } else if (phase === 4) {
                result.again = [root.actions, picker.visible, mock.notices];
                button().clicked();
            } else if (phase === 5) {
                root.find(picker.contentItem, "thumbnail", [])[0].picked();
                result.picked = [root.actions, picker.visible];
                root.actions = [];
                button().clicked();
            } else if (phase === 6) {
                events.keyClick(Qt.Key_Right, Qt.NoModifier, 0);
                events.keyClick(Qt.Key_Return, Qt.NoModifier, 0);
                result.keyboard = [root.actions, picker.visible];
                root.actions = [];
                button().clicked();
            } else if (phase === 7) {
                events.keyClick(Qt.Key_Escape, Qt.NoModifier, 0);
                result.escape = [root.actions, picker.visible];
                button().clicked();
            } else if (phase === 8) {
                events.mouseClick(backdrop, 1190, 590, Qt.LeftButton, Qt.NoModifier, 0);
                result.outside = [root.actions, picker.visible];
                button().clicked();
            } else {
                const size = [picker.implicitWidth, picker.implicitHeight];
                root.find(picker.contentItem, "thumbnail", [])[1].closeRequested();
                mock.items = [root.group([root.both[0]])];
                result.closed = [root.actions, picker.visible, texts("thumbnailTitle"),
                    picker.implicitWidth === size[0] && picker.implicitHeight === size[1]];
                picker.close();
            }
            step++;
        }
    }
}
"""


# The card with the keyboard after each arrow, with five cards in columns of three.
ARROW_PROBE = """
import QtQuick
import QtQuick.Controls.Basic as Controls
import QtTest
import Quickshell
import qs.core
import "modules/tasks" as Taskbar
ShellRoot {
    id: root
    property var result: []
    QtObject {
        id: mock
        property var items: []
        property var workspaces: []
        property var previews: ({})
        property string grouping: "combined"
        function icon(item) { return ""; }
        function activate(item) {}
        function dispatch(id, action) {}
    }
    Window {
        id: window
        visible: true; width: 1200; height: 600
        Item { TestEvent { id: events } }
        Taskbar.Widget {
            id: widget
            x: 500; y: 20; settings: ({}); screen: ({name: "TEST"}); services: ({taskbar: mock})
            width: implicitWidth; height: implicitHeight
        }
    }
    function find(parent, name, found) {
        if (parent.objectName === name) found.push(parent);
        for (const child of parent.children ?? []) find(child, name, found);
        return found;
    }
    Timer {
        interval: 100; running: true; repeat: true
        property int step: 0
        onTriggered: {
            const picker = widget.picker;
            if (step === 0) {
                window.requestActivate();
                const windows = [1, 2, 3, 4, 5].map(id => ({id: id, title: "Note " + id}));
                mock.items = [{application: {id: "editor.desktop", name: "Editor"}, window: windows[0],
                    windows: windows, pinned: false}];
            } else if (step === 1) {
                const button = root.find(widget, "taskbarItem-0", [])[0];
                // Inside the window, so that keys reach it offscreen.
                for (let i = 0; i < button.data.length; ++i)
                    if (button.data[i]?.objectName === "taskbarPicker") button.data[i].popupType = Controls.Popup.Item;
                button.clicked();
            } else if (step === 2) {
                for (const key of [Qt.Key_Up, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down, Qt.Key_Down, Qt.Key_Left,
                        Qt.Key_Down, Qt.Key_Up, Qt.Key_Right, Qt.Key_Right, Qt.Key_Down]) {
                    events.keyClick(key, Qt.NoModifier, 0);
                    root.result.push(picker.current);
                }
                console.log("TASKBAR " + JSON.stringify(root.result));
                Qt.quit();
            }
            step++;
        }
    }
}
"""


# How far from its icon each popup of cards sits. Popups as items: offscreen the window stands for the screen.
CENTER_PROBE = """
import QtQuick
import QtQuick.Controls.Basic as Controls
import Quickshell
import qs.core
import "modules/tasks" as Taskbar
ShellRoot {
    id: root
    property var result: ({})
    property var cases: []
    property var current: null
    Component.onCompleted: {
        const list = [];
        for (const surface of ["widget", "dock"])
            for (const [edge, place] of [["bottom", "middle"], ["bottom", "edge"], ["top", "middle"]])
                for (const [kind, count] of [["notice", 1], ["notice", 2], ["notice", 3],
                        ["picker", 2], ["picker", 3]])
                    list.push({surface: surface, edge: edge, place: place, kind: kind, count: count});
        cases = list;
    }
    QtObject {
        id: mock
        property var items: []
        property var workspaces: []
        property var previews: ({})
        property string grouping: "combined"
        function icon(item) { return ""; }
        function activate(item) {}
        function dispatch(id, action) {}
    }
    Window {
        visible: true; width: 1200; height: 800
        Taskbar.Widget {
            id: widget
            y: 360; settings: ({}); screen: ({name: "TEST"}); services: ({taskbar: mock})
            width: implicitWidth; height: implicitHeight
        }
        Taskbar.Dock {
            id: dock
            y: 420; width: implicitWidth; height: implicitHeight
            taskbar: mock
        }
    }
    function find(parent, name, found) {
        if (parent.objectName === name) found.push(parent);
        for (const child of parent.children ?? []) find(child, name, found);
        return found;
    }
    function button(surface) {
        return find(surface, surface === dock ? "dockItem-0" : "taskbarItem-0", [])[0];
    }
    function own(surface, kind) {
        const data = button(surface).data;
        for (let i = 0; i < data.length; ++i)
            if (data[i]?.objectName === (surface === dock ? "dock" : "taskbar") + kind) return data[i];
        return null;
    }
    function measure() {
        const popup = current.popup, icon = current.button;
        const origin = popup.contentItem.mapToItem(null, 0, 0);
        const left = origin.x - popup.leftPadding, top = origin.y - popup.topPadding;
        const at = icon.mapToItem(null, 0, 0);
        result[current.name] = {shown: popup.visible, opened: current.opened, width: popup.implicitWidth,
            box: [left - at.x, top - at.y, popup.width, popup.height],
            right: left + popup.width, off: left + popup.width / 2 - at.x - icon.width / 2,
            clear: current.edge === "top" ? top >= at.y + icon.height : top + popup.height <= at.y};
    }
    Timer {
        interval: 80; running: true; repeat: true
        property int step: 0
        // Even steps measure the popup and place the next case; odd steps open it.
        onTriggered: {
            const test = root.cases[Math.floor(step / 2)];
            const surface = test?.surface === "dock" ? dock : widget;
            if (step % 2 === 0) {
                if (root.current) {
                    root.measure();
                    if (root.current.kind === "picker") root.current.popup.close();
                    else {
                        root.current.popup.pointed = false;
                        root.current.popup.release();
                    }
                    root.current = null;
                }
                if (!test) {
                    console.log("TASKBAR " + JSON.stringify(root.result));
                    Qt.quit();
                    return;
                }
                widget.barPosition = test.edge;
                dock.position = test.edge;
                widget.dismissed = "";
                dock.dismissed = "";
                const windows = [1, 2, 3].slice(0, test.count).map(id => ({id: id, title: "w" + id}));
                mock.items = [{application: {id: "editor.desktop", name: "Editor"}, window: windows[0],
                    windows: windows, pinned: false}];
                surface.x = test.place === "edge" ? 1200 - surface.implicitWidth : 560;
            } else {
                const icon = root.button(surface);
                const popup = root.own(surface, test.kind === "picker" ? "Picker" : "ToolTip");
                popup.popupType = Controls.Popup.Item;
                if (test.kind === "picker") icon.clicked();
                else {
                    popup.delay = 0;
                    // Offscreen, hover is unreliable: set it by hand.
                    popup.overNotice = false;
                    popup.pointed = true;
                }
                root.current = {name: [test.surface, test.edge, test.kind, test.count, test.place].join(" "),
                    edge: test.edge, kind: test.kind, popup: popup, button: icon, opened: popup.implicitWidth};
            }
            step++;
        }
    }
}
"""


# Popups as windows, as on screen: the geometry given to their anchor as they open, which the compositor
# does not place again, and the clicks on the icons.
ANCHOR_PROBE = """
import QtQuick
import QtTest
import Quickshell
import "modules/tasks" as Taskbar
ShellRoot {
    id: root
    property var result: ({cases: {}, actions: [], widget: {}, dock: {}})
    property var cases: []
    property var current: null
    property var sent: null
    Component.onCompleted: {
        const list = [];
        for (const surface of ["widget", "dock"])
            for (const edge of ["bottom", "top", "left", "right"])
                for (const kind of ["notice", "picker"])
                    list.push({surface: surface, edge: edge, kind: kind});
        cases = list;
    }
    function group(app, first) {
        const windows = [0, 1, 2].map(i => ({id: first + i, title: "w" + (first + i)}));
        return {application: {id: app + ".desktop", name: app}, window: windows[0], windows: windows,
            pinned: false};
    }
    QtObject {
        id: mock
        property var items: []
        property var workspaces: []
        property var previews: ({})
        property string grouping: "combined"
        function icon(item) { return ""; }
        function activate(item) { root.result.actions.push("activate"); }
        function dispatch(id, action) { root.result.actions.push(action); }
    }
    Window {
        id: window
        visible: true; width: 1200; height: 800
        Item { TestEvent { id: events } }
        Taskbar.Widget {
            id: widget
            x: 560; y: 360; settings: ({}); screen: ({name: "TEST"}); services: ({taskbar: mock})
            width: implicitWidth; height: implicitHeight
        }
        Taskbar.Dock {
            id: dock
            x: 560; y: 460; width: implicitWidth; height: implicitHeight
            taskbar: mock
        }
    }
    function find(parent, name, found) {
        if (parent.objectName === name) found.push(parent);
        for (const child of parent.children ?? []) find(child, name, found);
        return found;
    }
    function button(surface, index) {
        return find(surface, (surface === dock ? "dockItem-" : "taskbarItem-") + index, [])[0];
    }
    function own(surface, kind) {
        const data = button(surface, 0).data;
        for (let i = 0; i < data.length; ++i)
            if (data[i]?.objectName === (surface === dock ? "dock" : "taskbar") + kind) return data[i];
        return null;
    }
    function measure() {
        const popup = current.popup, icon = current.button, edge = current.edge, at = sent;
        const across = edge === "left" || edge === "right";
        result.cases[current.name] = !at ? null : {
            off: across ? at.y + at.height / 2 - icon.height / 2 : at.x + at.width / 2 - icon.width / 2,
            clear: edge === "bottom" ? at.y + at.height <= 0 : edge === "top" ? at.y >= icon.height
                : edge === "left" ? at.x >= icon.width : at.x + at.width <= 0,
            sent: [at.width, at.height], shown: [popup.implicitWidth, popup.implicitHeight],
            at: [at.x, at.y], parented: current.parented};
    }
    function click(item) {
        events.mouseClick(item, item.width / 2, item.height / 2, Qt.LeftButton, Qt.NoModifier, 0);
    }
    Timer {
        interval: 80; running: true; repeat: true
        property int step: 0
        // Even steps measure the popup and place the next case; odd steps open it. Then the clicks.
        onTriggered: {
            const clicks = step - 2 * root.cases.length - 1;
            if (clicks < 0) {
                const test = root.cases[Math.floor(step / 2)];
                const surface = test?.surface === "dock" ? dock : widget;
                if (step % 2 === 0) {
                    if (root.current) {
                        root.measure();
                        if (root.current.kind === "picker") root.current.popup.close();
                        else {
                            root.current.popup.pointed = false;
                            root.current.popup.release();
                        }
                        root.current = null;
                    }
                    if (test) {
                        widget.barPosition = test.edge;
                        dock.position = test.edge;
                        widget.dismissed = "";
                        dock.dismissed = "";
                        mock.items = [root.group("editor", 1)];
                    } else {
                        widget.barPosition = "bottom";
                        dock.position = "bottom";
                        mock.items = [root.group("editor", 1), root.group("viewer", 4)];
                        window.requestActivate();
                    }
                } else {
                    const icon = root.button(surface, 0);
                    const popup = root.own(surface, test.kind === "picker" ? "Picker" : "ToolTip");
                    // Before it ever opens: moved to its icon by the click, it was placed elsewhere.
                    const parented = popup.parent === icon;
                    const record = () => {
                        // The calculated place: with Popup.Window on Qt 6.12, x and y are still the previous ones.
                        root.sent = {x: popup.at.x, y: popup.at.y,
                            width: popup.implicitWidth, height: popup.implicitHeight};
                        popup.aboutToShow.disconnect(record);
                    };
                    root.sent = null;
                    popup.aboutToShow.connect(record);
                    root.current = {name: [test.surface, test.edge, test.kind].join(" "),
                        edge: test.edge, kind: test.kind, popup: popup, button: icon, parented: parented};
                    if (test.kind === "picker") icon.clicked();
                    else {
                        popup.delay = 0;
                        // Offscreen, hover is unreliable: set it by hand.
                        popup.overNotice = false;
                        popup.pointed = true;
                    }
                }
            } else {
                const docked = clicks >= 6;
                const surface = docked ? dock : widget;
                const seen = root.result[docked ? "dock" : "widget"];
                const picker = surface.picker;
                const first = root.button(surface, 0), second = root.button(surface, 1);
                const phase = clicks % 6;
                if (clicks >= 12) {
                    console.log("TASKBAR " + JSON.stringify(root.result));
                    Qt.quit();
                    return;
                }
                if (phase === 0) {
                    root.click(first);
                } else if (phase === 1) {
                    seen.open = [picker.visible, picker.parent === first];
                    root.click(first);
                } else if (phase === 2) {
                    seen.again = picker.visible;
                } else if (phase === 3) {
                    root.click(first);
                } else if (phase === 4) {
                    root.click(second);
                } else {
                    seen.other = [picker.visible, picker.parent === second];
                    picker.close();
                }
            }
            step++;
        }
    }
}
"""


# A tree read gives new objects for the same windows, with a new title or in another order.
THUMBNAIL_TITLE_PROBE = """
import QtQuick
import Quickshell
import "modules/tasks" as Taskbar
ShellRoot {
    id: root
    property var result: ({})
    property var frame: null
    property var label: null
    QtObject {
        id: mock
        property var previews: ({})
    }
    Window {
        visible: true; width: 600; height: 600
        Item { Taskbar.TaskToolTip { id: tip; taskbar: mock; delay: 0 } }
    }
    function collect(parent, name, found) {
        if (parent.objectName === name) found.push(parent);
        for (const child of parent.children ?? []) collect(child, name, found);
        return found;
    }
    function titles() { return collect(tip.contentItem, "thumbnailTitle", []); }
    // The frame captured for window 2 is still in use: it was not captured again.
    function kept() {
        return frame !== null
            && collect(tip.contentItem, "thumbnailCapture", []).some(capture => capture.item === frame);
    }
    function read(windows) {
        mock.previews = {2: {output: Quickshell.screens[0].name, x: 0, y: 0, width: 100, height: 100}};
        tip.entry = {application: {id: "editor.desktop", name: "Editor"}, window: windows[0], windows: windows};
    }
    Timer {
        interval: 60; running: true; repeat: true
        property int step: 0
        onTriggered: {
            if (step === 0) {
                root.read([{id: 2, title: "Notes"}, {id: 3, title: "Other"}]);
                tip.pointed = true;
            } else if (step === 1) {
                root.frame = root.collect(tip.contentItem, "thumbnailCapture", [])[0].item;
                root.label = root.titles()[0];
                root.result.open = tip.visible && root.frame !== null;
                root.read([{id: 2, title: "Renamed"}, {id: 3, title: "Other"}]);
            } else if (step === 2) {
                root.result.retitled = {shown: tip.visible, kept: root.kept(),
                    same: root.titles()[0] === root.label, titles: root.titles().map(text => text.text)};
                root.read([{id: 3, title: "Other"}, {id: 2, title: "Renamed"}, {id: 4, title: "New"}]);
            } else if (step === 3) {
                root.result.regrouped = {kept: root.kept(), titles: root.titles().map(text => text.text)};
                root.read([{id: 2, title: "Renamed"}]);
            } else {
                root.result.alone = {kept: root.kept(), titles: root.titles().map(text => text.text)};
                console.log("TASKBAR " + JSON.stringify(root.result));
                Qt.quit();
            }
            step++;
        }
    }
}
"""


NOTICE_PICK_PROBE = """
import QtQuick
import Quickshell
import "modules/tasks" as Taskbar
ShellRoot {
    id: root
    property var result: ({})
    property var dispatched: []
    QtObject {
        id: mock
        property var items: [{application: null, window: {id: 2, title: "Notes"},
            windows: [{id: 2, title: "Notes"}, {id: 3, title: "Other"}], pinned: false}]
        property var previews: ({})
        property var workspaces: []
        function icon(item) { return ""; }
        function dispatch(id, action) { root.dispatched.push([id, action]); }
    }
    Window {
        visible: true; width: 600; height: 600
        Taskbar.Dock {
            id: dock
            x: 100; y: 500; width: implicitWidth; height: implicitHeight
            taskbar: mock
        }
    }
    function find(parent, name, found) {
        if (parent.objectName === name) found.push(parent);
        for (const child of parent.children ?? []) find(child, name, found);
        return found;
    }
    function tip() {
        const data = find(dock, "dockItem-0", [])[0].data;
        for (let i = 0; i < data.length; ++i)
            if (data[i]?.objectName === "dockToolTip") return data[i];
        return null;
    }
    Timer {
        interval: 100; running: true; repeat: true
        property int step: 0
        onTriggered: {
            const popup = root.tip();
            if (step === 0) {
                popup.delay = 0;
                popup.lingerTime = 250;
                // Offscreen, the hover of the notice stays on after leaving: set it by hand.
                popup.overNotice = false;
                popup.pointed = true;
            } else if (step === 1) {
                root.result.held = dock.noticeOpen;
                popup.pointed = false;
                root.result.lingers = popup.visible;
            } else if (step === 5) {
                root.result.left = [popup.visible, dock.noticeOpen];
                popup.pointed = true;
            } else if (step === 6) {
                root.find(popup.contentItem, "thumbnail", [])[1].picked();
                root.result.picked = [root.dispatched, popup.visible, dock.noticeOpen];
                popup.pointed = false;
                // Over the icon for less than the delay: the notice never shows.
                popup.delay = 200;
                popup.pointed = true;
                popup.pointed = false;
            } else if (step === 10) {
                root.result.brief = popup.visible;
                console.log("TASKBAR " + JSON.stringify(root.result));
                Qt.quit();
            }
            step++;
        }
    }
}
"""


# Real clicks: the close button and the card under it have their own tap handlers.
NOTICE_CLOSE_PROBE = """
import QtQuick
import QtTest
import Quickshell
import qs.core
import "modules/tasks" as Taskbar
ShellRoot {
    id: root
    property var result: ({})
    property var dispatched: []
    // The language the test reads its expected text from.
    Component.onCompleted: I18n.language = "en"
    QtObject {
        id: mock
        property var previews: ({})
        function dispatch(id, action) { root.dispatched.push([id, action]); }
    }
    TestEvent { id: events }
    Window {
        visible: true; width: 600; height: 600
        Item { Taskbar.TaskToolTip { id: tip; taskbar: mock; delay: 0 } }
    }
    function collect(parent, name, found) {
        if (parent.objectName === name) found.push(parent);
        for (const child of parent.children ?? []) collect(child, name, found);
        return found;
    }
    function click(item, y) {
        events.mouseClick(item, item.width / 2, y ?? item.height / 2, Qt.LeftButton, Qt.NoModifier, 0);
    }
    // Press and release at two points of the item, too close to each other to be a drag.
    function slip(item, from, to) {
        events.mousePress(item, from, item.height / 2, Qt.LeftButton, Qt.NoModifier, 0);
        events.mouseRelease(item, to, item.height / 2, Qt.LeftButton, Qt.NoModifier, 0);
    }
    Timer {
        interval: 150; running: true; repeat: true
        property int step: 0
        onTriggered: {
            const notes = {id: 2, title: "Notes"}, other = {id: 3, title: "Other"};
            const closers = root.collect(tip.contentItem, "thumbnailClose", []);
            if (step === 0) {
                tip.entry = {window: notes, windows: [notes, other]};
                // Offscreen, hover is unreliable: set it by hand.
                tip.overNotice = false;
                tip.pointed = true;
            } else if (step === 1) {
                root.result.names = closers.map(button => button.Accessible.name);
                root.slip(closers[1], 2, -2);
                root.slip(closers[1], -2, 2);
                root.result.across = [root.dispatched.slice(), tip.visible];
                root.click(closers[1]);
                root.result.one = [root.dispatched.slice(), tip.visible];
                // As the next tree read would.
                tip.entry = {window: notes, windows: [notes]};
            } else if (step === 2) {
                root.result.updated = root.collect(tip.contentItem, "thumbnailTitle", [])
                    .map(text => text.text);
                root.click(closers[0]);
                root.result.last = [root.dispatched.slice(), tip.visible];
                tip.pointed = false;
                tip.pointed = true;
            } else if (step === 3) {
                const card = root.collect(tip.contentItem, "thumbnail", [])[0];
                root.click(card, card.height - 12);
                root.result.body = root.dispatched.slice();
                console.log("TASKBAR " + JSON.stringify(root.result));
                Qt.quit();
            }
            step++;
        }
    }
}
"""


MIDDLE_PROBE = """
import QtQuick
import Quickshell
import qs.core
ShellRoot {
    id: root
    TaskbarService { id: taskbar }
    function launched() {
        return taskbar.applications.launchingEntry?.id ?? "";
    }
    Timer {
        interval: 100; running: true; repeat: true
        onTriggered: {
            if (taskbar.applications.loading) return;
            const app = {id: "editor.desktop", name: "Editor", path: "/success.desktop"};
            const one = {id: 2}, two = {id: 3};
            const result = {};
            taskbar.secondaryActivate({application: app, window: one, windows: [one]});
            result.single = root.launched();
            taskbar.secondaryActivate({application: null, window: one, windows: [one, two]});
            result.unknown = root.launched();
            taskbar.secondaryActivate({application: app, window: one, windows: [one, two]});
            result.group = root.launched();
            console.log("TASKBAR " + JSON.stringify(result));
            Qt.quit();
        }
    }
}
"""


ELEVEN_PROBE = """
import QtQuick
import QtQuick.Controls.Basic
import Quickshell
import qs.core
import "modules/tasks" as Taskbar
import "modules/clock" as Clock
ShellRoot {
    id: root
    property var result: ({})
    property int phase: 0
    QtObject {
        id: mock
        property var items: [
            {window: {id: 2, title: "Notes", active: true}},
            {window: {id: 3, title: "Other"}},
            {application: {id: "viewer.desktop", name: "Viewer"}, window: null, pinned: true}
        ]
        property var workspaces: [{number: 2, name: "Second"}]
        function icon(item) {
            return item.window?.id === 3 ? "" : Qt.resolvedUrl("../probe.svg");
        }
    }
    Window {
        visible: true; width: 500; height: 500
        Taskbar.Widget {
            id: widget
            y: 200; settings: ({}); screen: ({name: "TEST"}); services: ({taskbar: mock})
            width: implicitWidth; height: implicitHeight
        }
        Clock.Widget {
            id: clock
            y: 300; settings: ({}); screen: ({name: "TEST"}); showText: true
            services: ({clock: {date: new Date(2026, 2, 9, 14, 5)}})
            width: implicitWidth; height: implicitHeight
        }
        ModuleHost {
            id: host
            y: 400; screen: ({name: "TEST"}); services: ({taskbar: mock}); barPosition: "bottom"
            entry: ({id: "tasks", name: "Tasks", widget: Qt.resolvedUrl("modules/tasks/Widget.qml"),
                panel: "", settings: ({})})
        }
    }
    function find(parent, name) {
        if (parent.objectName === name) return parent;
        for (const child of parent.children ?? []) {
            const found = find(child, name);
            if (found) return found;
        }
        return null;
    }
    function button(index) { return find(widget, "taskbarItem-" + index); }
    function indicators() {
        return [0, 1].map(index => {
            const mark = find(button(index), "taskbarIndicator");
            return [mark.width, mark.height];
        });
    }
    function lines() {
        const detail = find(clock, "detail");
        return [find(clock, "caption").text, detail.visible ? detail.text : ""];
    }
    function place(position) {
        widget.barPosition = position;
        const item = button(0);
        const menu = widget.contextMenu;
        widget.showMenu(item);
        const sized = menu.height > 26 && menu.width > 26;
        // The offscreen screen clamps window popups: check the offset given to popup(), not menu.x/y.
        const at = widget.lastMenuOffset;
        const placed = position === "bottom" ? at.y + menu.implicitHeight <= 0
            : position === "top" ? at.y >= item.height
            : position === "left" ? at.x >= item.width : at.x + menu.implicitWidth <= 0;
        menu.close();
        return placed && sized;
    }
    // A vertical bar is Theme.barHeight wide and clips whatever is wider.
    function narrow() {
        return {width: widget.implicitWidth,
            inside: [0, 1, 2].every(index => button(index).x >= 0
                && button(index).x + button(index).width <= Theme.barHeight),
            menus: [place("left"), place("right")]};
    }
    function step() {
        if (phase === 0) {
            Theme.themeName = "retro-terminal";
            Theme.barHeight = 48;
        } else if (phase === 1) {
            widget.barPosition = "bottom";
            widget.showMenu(button(0));
            // A window popup's position is not settled right after popup().
            const at = widget.lastMenuOffset;
            const opened = widget.contextMenu.popupType === Popup.Window && widget.contextMenu.height > 26
                && at.x === 0 && at.y + widget.contextMenu.implicitHeight <= 0;
            widget.contextMenu.close();
            result.plain = {surface: find(button(0), "taskbarSurface").visible, indicators: indicators(),
                menu: opened, lines: lines()};
            Theme.themeName = "eleven";
        } else if (phase === 2) {
            const first = button(0);
            const mark = find(first, "taskbarIndicator");
            const soft = find(first, "taskbarSurface");
            result.eleven = {
                icons: [first.iconWidth, button(1).iconWidth],
                indicators: indicators(),
                under: mark.y >= (first.height + 24) / 2 && mark.y + mark.height <= first.height,
                surfaces: [Qt.colorEqual(soft.color, Theme.barSoftFill) && soft.visible && Theme.barSoftFill.a > 0,
                    Qt.colorEqual(find(button(1), "taskbarSurface").color, Theme.clear),
                    Qt.colorEqual(first.color, Theme.clear)],
                lines: lines(),
                fits: find(clock, "detail").parent.implicitHeight <= clock.height,
                menus: {}
            };
            for (const position of ["bottom", "top", "left", "right"])
                result.eleven.menus[position] = place(position);
            clock.settings = {"show-date": true};
        } else if (phase === 3) {
            result.eleven.dated = lines().join("|");
            clock.settings = {};
            clock.vertical = true;
            result.vertical = [clock.text, clock.detailText];
            clock.vertical = false;
            Theme.barHeight = 26;
        } else if (phase === 4) {
            result.small = {icons: button(0).iconWidth, lines: lines()};
            Theme.barHeight = 48;
            Theme.barLook = "catppuccin";
        } else if (phase === 5) {
            const first = button(0);
            result.catppuccin = {
                soft: Qt.colorEqual(find(first, "taskbarSurface").color, Theme.barSoftFill)
                    && Qt.colorEqual(first.color, Theme.clear),
                ink: Qt.colorEqual(find(first, "caption").color, Theme.barForeground),
                icon: first.iconWidth
            };
            Theme.themeName = "retro-terminal";
        } else if (phase === 6) {
            const first = button(0);
            result.restored = {surface: find(first, "taskbarSurface").visible,
                fill: Qt.colorEqual(first.color, Theme.barAccentFill)};
            const before = host.widget.barPosition;
            host.barPosition = "left";
            result.hosted = [before, host.widget.barPosition];
            Theme.themeName = "eleven";
            Theme.barLook = "swayshell";
            Theme.barHeight = 26;
            widget.vertical = true;
        } else if (phase === 7) {
            result.narrow = [narrow()];
            Theme.barLook = "catppuccin";
        } else if (phase === 8) {
            result.narrow.push(narrow());
            Theme.barLook = "swayshell";
            Theme.barHeight = 48;
        } else if (phase === 9) {
            result.wide = widget.implicitWidth;
            widget.vertical = false;
            Theme.barHeight = 29;
        } else if (phase === 10) {
            result.below = lines();
            Theme.barHeight = 30;
        } else if (phase === 11) {
            result.threshold = {lines: lines(), fits: find(clock, "detail").parent.implicitHeight <= clock.height};
            console.log("TASKBAR " + JSON.stringify(result));
            Qt.quit();
        }
        phase++;
    }
    Timer {
        interval: 200; running: true; repeat: true
        onTriggered: root.step()
    }
}
"""


GROUP_PROBE = """
import QtQuick
import QtQuick.Controls.Basic
import Quickshell
import qs.core
import "modules/tasks" as Taskbar
ShellRoot {
    id: root
    property var closed: []
    property var moved: []
    property var activated: []
    TaskbarService { id: actual }
    QtObject {
        id: mock
        property var workspaces: [{number: 2, name: "<b>Second</b>"}]
        property var items: []
        property bool dragReorder: true
        property var reordered: []
        function reorder(key, index) { reordered = reordered.concat([[key, index]]); }
        function close(item) { root.closed = item.windows.map(window => window.id); }
        function move(item, number) { root.moved = [number, ...item.windows.map(window => window.id)]; }
        function activate(item) { root.activated = [item.window.id]; }
        function open(item) {}
        function togglePinned(item) {}
    }
    Window {
        visible: true; width: 600; height: 26
        Taskbar.ContextMenu { id: menu; taskbar: mock }
    }
    Timer {
        interval: 200; running: true
        onTriggered: {
            actual.applications.entries = [{id: "editor.desktop", name: "Editor", icon: "editor"},
                {id: "viewer.desktop", name: "Viewer"}];
            actual.applications.preferences = {pinned: ["viewer.desktop", "editor.desktop"]};
            actual.values = [{id: 2, appId: "editor", title: "<b>Notes</b>", active: true},
                {id: 3, appId: "editor", title: "Other", urgent: true}];
            const combined = actual.items.length === 2 && actual.items[1].windows.length === 2
                && actual.items[1].active && actual.items[1].urgent && !actual.items[0].window;
            menu.entry = actual.items[1];
            menu.popup();
            const popup = menu.popupType === Popup.Window && menu.height > 26;
            const submenu = menu.itemAt(6).subMenu;
            const grouped = menu.count === 8 && menu.itemAt(5).text === I18n.t("taskbar.close_all");
            const plain = menu.itemAt(6).contentItem.textFormat === Text.PlainText
                && menu.itemAt(6).text === "<b>Notes</b>";
            submenu.itemAt(0).triggered();
            submenu.itemAt(1).subMenu.itemAt(0).triggered();
            const singleMove = JSON.stringify(root.moved) === JSON.stringify(["<b>Second</b>", 2]);
            submenu.itemAt(2).triggered();
            const single = JSON.stringify(root.closed) === "[2]" && root.activated[0] === 2;
            menu.itemAt(2).subMenu.itemAt(0).triggered();
            menu.itemAt(5).triggered();
            const multiple = JSON.stringify(root.closed) === "[2,3]"
                && JSON.stringify(root.moved) === JSON.stringify(["<b>Second</b>", 2, 3]);
            menu.close();
            menu.entry = actual.items[0];
            const pinned = menu.count === 6 && menu.itemAt(0).enabled && menu.itemAt(1).enabled
                && !menu.itemAt(2).enabled && !menu.itemAt(5).enabled;
            // One place earlier or later; off at that end of the list and with reordering off.
            const before = menu.itemAt(3), after = menu.itemAt(4);
            const unknown = !before.enabled && !after.enabled;
            mock.items = actual.items;
            const first = !before.enabled && after.enabled
                && before.text === I18n.t("taskbar.move_before") && before.text !== "taskbar.move_before"
                && after.text === I18n.t("taskbar.move_after") && after.text !== "taskbar.move_after";
            after.triggered();
            menu.entry = actual.items[1];
            const last = before.enabled && !after.enabled;
            before.triggered();
            const reordered = unknown && first && last && JSON.stringify(mock.reordered)
                === JSON.stringify([[actual.items[0].key, 1], [actual.items[1].key, 0]]);
            mock.dragReorder = false;
            const locked = !before.enabled && !after.enabled;
            actual.grouping = "independent";
            const independent = actual.items.length === 3 && actual.items[1].windows.length === 1
                && actual.items[2].windows.length === 1;
            console.log("TASKBAR " + JSON.stringify({combined, grouped, plain, singleMove, single, multiple, pinned, reordered,
                locked, independent, popup}));
            Qt.quit();
        }
    }
}
"""
