import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

sys.path.insert(0, str(ROOT / "lib"))
from swayshell import sway_reload, units
from swayshell.sway_config import BEGIN, END


class SwayLiveColorTests(unittest.TestCase):
    """--colors-only recolors the running session through a fake swaymsg."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.log = self.root / "swaymsg.log"
        self.config = self.root / "sway/config"
        self.config.parent.mkdir()
        self.config.write_bytes(BEGIN + b"\n" + END + b"\n")
        self.fake_swaymsg(0)

    def fake_swaymsg(self, status):
        fake = self.root / "bin/swaymsg"
        fake.parent.mkdir(exist_ok=True)
        fake.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" >> '{self.log}'\necho refused >&2\nexit {status}\n")
        fake.chmod(0o700)

    def colors_only(self, *args, socket="/run/test/sway.sock"):
        env = {"HOME": str(self.root), "XDG_CONFIG_HOME": str(self.root),
               "XDG_STATE_HOME": str(self.root / "state"), "XDG_RUNTIME_DIR": str(self.root / "run"),
               "PATH": f"{self.root / 'bin'}:{os.environ.get('PATH', '')}"}
        if socket:
            env["SWAYSOCK"] = socket
        result = subprocess.run(  # noqa: S603 - fixed local test script and arguments
            [sys.executable, str(ROOT / "scripts/sway-autostart.py"), "--colors-only", *args],
            env=env, capture_output=True, text=True, timeout=60, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def test_new_client_colors_reach_the_running_session_without_a_reload(self):
        self.colors_only()
        quiet, commands = self.log.read_text().splitlines()
        self.assertEqual(quiet, "-q")
        written = [line for line in self.config.read_text().splitlines() if line.startswith("client.")]
        self.assertTrue(written)
        self.assertEqual(commands.split("; "), written)

    def sent_classes(self):
        _, commands = self.log.read_text().splitlines()
        return [command.split()[0] for command in commands.split("; ")]

    def test_a_color_redefined_after_the_block_is_not_sent(self):
        self.config.write_bytes(BEGIN + b"\n" + END + b"\nclient.focused #111111 #222222 #333333\n")
        self.colors_only()
        self.assertEqual(self.sent_classes(), ["client.focused_inactive", "client.focused_tab_title",
                                               "client.unfocused", "client.urgent"])

    def test_a_color_redefined_by_a_later_include_is_not_sent(self):
        (self.config.parent / "mine.conf").write_bytes(b"client.urgent #111111 #222222 #333333\n")
        self.config.write_bytes(b"set $mine mine.conf\n" + BEGIN + b"\n" + END + b"\ninclude $mine\n")
        self.colors_only()
        self.assertNotIn("client.urgent", self.sent_classes())
        self.assertIn("client.focused", self.sent_classes())

    def test_colors_set_before_the_block_are_overridden_by_it(self):
        self.config.write_bytes(b"client.focused #111111 #222222 #333333\n" + BEGIN + b"\n" + END + b"\n")
        self.colors_only()
        self.assertIn("client.focused", self.sent_classes())

    def test_the_theme_wallpaper_reaches_the_session_only_when_it_changes(self):
        (self.root / "swayshell").mkdir()
        (self.root / "swayshell/config.json").write_text(json.dumps({"version": 1, "theme": "eleven"}))
        self.config.write_bytes(BEGIN + b"\n# swayshell default wallpaper\noutput * bg #000000 solid_color\n"
                                + END + b"\n")
        self.colors_only()
        written = [line for line in self.config.read_text().splitlines() if line.startswith("output * bg ")]
        self.assertEqual(len(written), 1)
        self.assertIn("eleven-horizon.png", written[0])
        _, commands = self.log.read_text().splitlines()
        self.assertEqual(commands.split("; ")[-1], written[0])

        self.log.unlink()
        self.colors_only()
        self.assertNotIn("output", self.log.read_text())

    def test_nothing_is_sent_without_a_sway_session(self):
        self.colors_only(socket=None)
        self.assertIn("client.focused ", self.config.read_text())
        self.assertFalse(self.log.exists())

    def test_a_failing_swaymsg_is_ignored_silently(self):
        self.fake_swaymsg(1)
        result = self.colors_only()
        self.assertTrue(self.log.exists())
        self.assertNotIn("refused", result.stdout + result.stderr)
        self.assertIn("client.focused ", self.config.read_text())

    def test_previews_and_other_setups_leave_the_session_alone(self):
        for args in (("--dry-run",), ("--check",), (str(self.config),)):
            with self.subTest(args=args):
                self.colors_only(*args)
                self.assertFalse(self.log.exists())

    def test_a_config_without_the_managed_block_keeps_the_session_colors(self):
        self.config.write_bytes(b"# personal\n")
        self.colors_only()
        self.assertFalse(self.log.exists())
        self.assertEqual(self.config.read_bytes(), b"# personal\n")


class WindowRulesTests(unittest.TestCase):
    """--window-rules at startup: no queries to Sway, and the user's file only changes when it must."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.log = self.root / "swaymsg.log"
        self.config = self.root / "sway/config"
        self.config.parent.mkdir()
        self.config.write_bytes(BEGIN + b"\n" + END + b"\n")
        fake = self.root / "bin/swaymsg"
        fake.parent.mkdir()
        loaded = json.dumps({"loaded_config_file_name": str(self.config)})
        fake.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$*\" >> '{self.log}'\n"
                        f"case \"$*\" in *get_version) printf '%s\\n' '{loaded}';; esac\n"
                        "exit ${FAKE_STATUS:-0}\n")
        fake.chmod(0o700)
        self.fake_sway(valid=True)

    def fake_sway(self, *, valid):
        fake = self.root / "bin/sway"
        fake.write_text("#!/bin/sh\n" + ("exit 0\n" if valid else "echo 'Error on line 1' >&2\nexit 1\n"))
        fake.chmod(0o700)

    def window_rules(self, *args, status=0):
        env = {"HOME": str(self.root), "XDG_CONFIG_HOME": str(self.root),
               "XDG_STATE_HOME": str(self.root / "state"), "XDG_RUNTIME_DIR": str(self.root / "run"),
               "PATH": f"{self.root / 'bin'}:{os.environ.get('PATH', '')}", "FAKE_STATUS": str(status)}
        return subprocess.run(  # noqa: S603 - fixed local test script and arguments
            [sys.executable, str(ROOT / "scripts/sway-autostart.py"), "--window-rules", *args],
            env=env, capture_output=True, text=True, timeout=60, check=False)

    def test_startup_sends_the_rules_without_querying_sway(self):
        result = self.window_rules()
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.log.read_text().splitlines()
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[0].startswith("-q for_window "), calls)
        self.assertEqual(calls[1], "-q bindsym button2 kill")
        self.assertNotIn("get_version", calls[0])
        self.assertIn(b"border csd", self.config.read_bytes())

    def test_floating_windows_keep_a_title_bar_for_the_middle_click(self):
        self.assertEqual(self.window_rules().returncode, 0)
        written = self.config.read_bytes() + (ROOT / "config/sway-base.conf").read_bytes()
        # The click acts on title bars, so floating windows must keep the one Sway gives them by default.
        self.assertRegex(written, rb"(?m)^bindsym button2 kill$")
        self.assertNotRegex(written, rb"(?m)^\s*default_(floating_)?border\b")
        self.assertNotRegex(written, rb"--exclude-titlebar|\bborder (none|pixel)\b")

    def test_a_middle_click_of_the_user_replaces_ours(self):
        ours = b"bindsym button2 kill\n"
        self.assertEqual(self.window_rules().returncode, 0)
        self.assertIn(ours, self.config.read_bytes())
        own = b"bindsym button2 floating toggle\n"
        self.config.write_bytes(own + self.config.read_bytes())
        self.log.unlink()
        self.assertEqual(self.window_rules().returncode, 0)
        self.assertNotIn(ours, self.config.read_bytes())
        self.assertIn(own, self.config.read_bytes())
        # The session may reload; binding the button again may not.
        self.assertNotIn("-q bindsym button2", self.log.read_text())

    def test_removing_our_middle_click_reloads_so_that_the_earlier_binding_returns(self):
        self.assertEqual(self.window_rules().returncode, 0)
        own = b"bindsym button2 floating toggle\n"
        self.config.write_bytes(own + self.config.read_bytes())
        self.log.unlink()
        self.assertEqual(self.window_rules().returncode, 0)
        self.assertEqual(self.log.read_text().splitlines()[1:], ["-r -t get_version", "reload"])
        # The reload may start us again: with the line already gone it does not reload twice.
        self.log.unlink()
        self.assertEqual(self.window_rules().returncode, 0)
        self.assertNotIn("reload", self.log.read_text())

    def test_an_invalid_configuration_is_not_reloaded(self):
        self.assertEqual(self.window_rules().returncode, 0)
        self.config.write_bytes(b"bindsym button2 floating toggle\n" + self.config.read_bytes())
        self.log.unlink()
        self.fake_sway(valid=False)
        result = self.window_rules()
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.log.read_text().splitlines()
        self.assertNotIn("reload", calls)
        self.assertNotIn("-q reload", calls)
        self.assertIn(str(self.config), result.stderr)
        self.assertIn("swaymsg reload", result.stderr)

    def test_the_service_waits_longer_than_a_validated_reload_can_take(self):
        # The rules sent first have 3 seconds; then the query, the validation and the reload.
        longest = (3 + sway_reload.QUERY_TIMEOUT + sway_reload.VALIDATE_TIMEOUT
                   + sway_reload.RELOAD_TIMEOUT)
        cli = (ROOT / "bin/swayshellctl").read_text(encoding="utf-8")
        seconds = re.search(r'"--window-rules"\],\s+check=True, timeout=(\d+)', cli)
        self.assertGreater(int(seconds[1]), longest)

    def colors_only(self):
        env = {"HOME": str(self.root), "XDG_CONFIG_HOME": str(self.root),
               "XDG_STATE_HOME": str(self.root / "state"), "XDG_RUNTIME_DIR": str(self.root / "run"),
               "PATH": f"{self.root / 'bin'}:{os.environ.get('PATH', '')}", "SWAYSOCK": "/run/test/sway.sock"}
        result = subprocess.run(  # noqa: S603 - fixed local test script and arguments
            [sys.executable, str(ROOT / "scripts/sway-autostart.py"), "--colors-only"],
            env=env, capture_output=True, text=True, timeout=60, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_colors_only_leaves_the_new_middle_click_for_window_rules_to_send(self):
        # The order of an update: `apply` (--colors-only) and then the restart (--window-rules).
        self.colors_only()
        self.assertNotIn(b"button2", self.config.read_bytes())
        self.assertNotIn("button2", self.log.read_text())
        self.log.unlink()
        self.assertEqual(self.window_rules().returncode, 0)
        self.assertIn(b"bindsym button2 kill\n", self.config.read_bytes())
        self.assertIn("-q bindsym button2 kill", self.log.read_text().splitlines())

    def test_colors_only_leaves_the_replaced_middle_click_for_window_rules_to_reload(self):
        self.assertEqual(self.window_rules().returncode, 0)
        self.config.write_bytes(b"bindsym button2 floating toggle\n" + self.config.read_bytes())
        self.colors_only()
        self.assertIn(b"bindsym button2 kill\n", self.config.read_bytes())
        self.log.unlink()
        self.assertEqual(self.window_rules().returncode, 0)
        self.assertNotIn(b"bindsym button2 kill", self.config.read_bytes())
        self.assertIn("reload", self.log.read_text().splitlines())

    def test_the_unit_waits_for_both_sway_steps_of_its_start(self):
        cli = (ROOT / "bin/swayshellctl").read_text(encoding="utf-8")
        steps = [int(re.search(rf'"{option}"\],\s+check=True, timeout=(\d+)', cli)[1])
                 for option in ("--new-shortcuts", "--window-rules")]
        unit = (ROOT / "systemd/swayshell.service").read_text(encoding="utf-8")
        start = int(re.search(r"(?m)^TimeoutStartSec=(\d+)$", unit)[1])
        self.assertGreater(start, sum(steps))
        # `systemctl restart` waits for the start: it must not give up before systemd does.
        self.assertGreater(units.RESTART_TIMEOUT, start)
        self.assertTrue(units.shipped("swayshell.service", ROOT / "systemd/swayshell.service"))

    def test_a_middle_click_of_the_bar_or_of_another_mode_leaves_ours(self):
        ours = b"bindsym button2 kill\n"
        self.assertEqual(self.window_rules().returncode, 0)
        block = self.config.read_bytes()
        for own in (b"bar {\n    bindsym button2 nop\n}\n",
                    b'mode "resize" {\n    bindsym button2 mode default\n}\n',
                    b"mode resize\n{\n    bindcode 274 mode default\n}\n"):
            for content in (own + block, block + own):
                with self.subTest(content=content):
                    self.config.write_bytes(content)
                    self.log.unlink(missing_ok=True)
                    self.assertEqual(self.window_rules().returncode, 0)
                    self.assertIn(ours, self.config.read_bytes())
                    self.assertNotIn("button2", self.log.read_text())
                    self.assertNotIn("reload", self.log.read_text())
        # Nor do they keep the button from reaching the session when the line is new.
        self.config.write_bytes(b"bar {\n    bindsym button2 nop\n}\n" + BEGIN + b"\n" + END + b"\n")
        self.log.unlink()
        self.assertEqual(self.window_rules().returncode, 0)
        self.assertIn("-q bindsym button2 kill", self.log.read_text().splitlines())

    def test_a_middle_click_in_a_block_of_the_default_mode_is_taken(self):
        for own in (b'mode "default" {\n    bindsym button2 floating toggle\n}\n',
                    b"mode default{\n    bindsym button2 floating toggle\n}\n"):
            with self.subTest(own=own):
                self.config.write_bytes(own + BEGIN + b"\n" + END + b"\n")
                self.assertEqual(self.window_rules().returncode, 0)
                self.assertNotIn(b"bindsym button2 kill", self.config.read_bytes())

    def test_a_later_binding_keeps_the_session_button(self):
        self.assertEqual(self.window_rules().returncode, 0)
        ours = self.config.read_bytes()
        self.config.write_bytes(ours + b"bindsym button2 floating toggle\n")
        self.log.unlink()
        self.assertEqual(self.window_rules().returncode, 0)
        self.assertNotIn("button2", self.log.read_text())
        self.assertNotIn("reload", self.log.read_text())

    def test_a_middle_click_of_settings_is_not_replaced_in_the_session(self):
        keybindings = self.root / "keybindings.conf"
        include = b"include " + os.fsencode(str(keybindings)) + b"\n"
        for assignment in (b"unbindsym button2\nbindsym button2 floating toggle\n",
                           b"unbindsym button2\n", b"unbindsym {\n    button2\n}\n"):
            with self.subTest(assignment=assignment):
                keybindings.write_bytes(assignment)
                self.config.write_bytes(BEGIN + b"\n" + include + END + b"\n")
                self.log.unlink(missing_ok=True)
                self.assertEqual(self.window_rules().returncode, 0)
                self.assertIn(b"bindsym button2 kill\n", self.config.read_bytes())
                self.assertNotIn("button2", self.log.read_text())

    def test_only_the_file_sway_reads_changes_the_session_button(self):
        own = b"bindsym button2 floating toggle\n"
        ours = b"bindsym button2 kill\n"
        legacy = self.root / ".sway/config"
        legacy.parent.mkdir()
        legacy.write_bytes(own + BEGIN + b"\n" + END + b"\n")
        self.assertEqual(self.window_rules().returncode, 0)
        self.assertIn(ours, self.config.read_bytes())
        self.assertNotIn(ours, legacy.read_bytes())
        self.assertNotIn("button2", self.log.read_text())
        # Nor does a line removed from the other file reload the session.
        self.config.write_bytes(own + self.config.read_bytes())
        self.log.unlink()
        self.assertEqual(self.window_rules().returncode, 0)
        self.assertNotIn(ours, self.config.read_bytes())
        self.assertNotIn("reload", self.log.read_text())

    def test_a_file_that_already_has_the_rules_is_not_written_again(self):
        self.assertEqual(self.window_rules().returncode, 0)
        before = self.config.stat()
        self.assertEqual(self.window_rules().returncode, 0)
        after = self.config.stat()
        self.assertEqual((after.st_ino, after.st_mtime_ns), (before.st_ino, before.st_mtime_ns))

    def test_the_legacy_location_is_updated_too(self):
        legacy = self.root / ".sway/config"
        legacy.parent.mkdir()
        legacy.write_bytes(BEGIN + b"\n" + END + b"\n")
        self.assertEqual(self.window_rules().returncode, 0)
        self.assertIn(b"border csd", legacy.read_bytes())

    def test_a_config_without_the_managed_block_is_left_alone(self):
        self.config.write_bytes(b"# personal\n")
        self.assertEqual(self.window_rules().returncode, 0)
        self.assertEqual(self.config.read_bytes(), b"# personal\n")

    def test_an_error_without_a_path_does_not_name_none(self):
        for args, status in (("--window-rules", 1), ("--colors-only", 0)):
            with self.subTest(args=args):
                if args == "--colors-only":
                    self.config.unlink()
                    self.config.mkdir()  # not a regular file: refused
                result = subprocess.run(  # noqa: S603 - fixed local test script and arguments
                    [sys.executable, str(ROOT / "scripts/sway-autostart.py"), args],
                    env={"HOME": str(self.root), "XDG_CONFIG_HOME": str(self.root),
                         "XDG_STATE_HOME": str(self.root / "state"), "XDG_RUNTIME_DIR": str(self.root / "run"),
                         "PATH": f"{self.root / 'bin'}:{os.environ.get('PATH', '')}", "FAKE_STATUS": str(status)},
                    capture_output=True, text=True, timeout=60, check=False)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertTrue(result.stderr.strip())
                self.assertNotIn("None", result.stderr)

    def test_an_error_with_a_path_still_names_it(self):
        result = self.window_rules(str(self.root / "missing/dir/config"), status=1)
        self.assertEqual(result.returncode, 1)
        self.assertIn(str(self.root / "missing/dir/config"), result.stderr)


if __name__ == "__main__":
    unittest.main()
