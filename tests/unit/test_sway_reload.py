import contextlib
import io
import json
import os
from pathlib import Path
import re
import runpy
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))

from swayshell import sway_reload  # noqa: E402

KEYS = (
    "sway.config_invalid", "sway.validate_unavailable", "sway.validate_timeout", "sway.reload_failed",
    "sway.validate_start_failed", "sway.config_invalid_unrestored", "sway.validate_unavailable_unrestored",
    "sway.validate_timeout_unrestored", "install.reload_rejected", "install.reload_unchecked", "install.sway_partial",
)
# Fails on every file but the empty control one: Sway starts, and that file is wrong.
REJECTS = '[ "$3" = /dev/null ]'


class SwayReloadTests(unittest.TestCase):
    """`swaymsg reload` succeeds even with syntax errors, so the file is validated first."""

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.bin = self.base / "bin"
        self.bin.mkdir()
        self.log = self.base / "calls"
        self.config = self.base / "config with spaces; $(false)"
        self.config.touch()
        environment = patch.dict(os.environ, {"PATH": str(self.bin), "CALLS": str(self.log)})
        environment.start()
        self.addCleanup(environment.stop)
        self.swaymsg(loaded=self.config)
        self.fake("sway", "exit 0")

    def fake(self, name, body):
        path = self.bin / name
        path.write_text(f'#!/usr/bin/sh\nprintf \'%s\\n\' "{name} $*" >> "$CALLS"\n{body}\n')
        path.chmod(0o700)

    def swaymsg(self, *, loaded, reload_status=0):
        version = json.dumps({"loaded_config_file_name": str(loaded)})
        self.fake("swaymsg", f"if [ \"$1\" = reload ]; then exit {reload_status}; fi\nprintf '%s' '{version}'")

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def assert_not_reloaded(self):
        self.assertNotIn("swaymsg reload", self.calls())

    def test_a_valid_configuration_is_validated_and_then_reloaded(self):
        self.assertEqual(sway_reload.reload_config(), "")
        self.assertEqual(self.calls(), [
            "swaymsg -r -t get_version", f"sway --validate -c {self.config}", "swaymsg reload",
        ])

    def test_a_rejected_configuration_is_not_reloaded(self):
        for body in (REJECTS, "echo \"00:00:00 [ERROR] Error on line 3 'x': Unknown (keys.conf)\" >&2",
                     # A stray brace in an included file: exit status 0 and no line number.
                     "echo '00:00:00 [ERROR] [sway/config.c:1] Error(s) loading config!' >&2"):
            with self.subTest(body=body):
                self.fake("sway", body)
                self.assertEqual(sway_reload.reload_config(), "sway.config_invalid")
                self.assert_not_reloaded()

    def test_a_missing_validator_is_not_a_valid_configuration(self):
        (self.bin / "sway").unlink()
        self.assertEqual(sway_reload.reload_config(), "sway.validate_unavailable")
        self.assert_not_reloaded()

    def test_a_validator_that_cannot_start_is_not_a_valid_configuration(self):
        (self.bin / "sway").write_bytes(b"\0not a program")
        self.assertEqual(sway_reload.reload_config(), "sway.validate_unavailable")
        self.assert_not_reloaded()

    def test_a_validation_that_does_not_end_is_not_reloaded(self):
        self.fake("sway", "exec /usr/bin/sleep 5")
        with patch.object(sway_reload, "VALIDATE_TIMEOUT", 0.2):
            self.assertEqual(sway_reload.reload_config(), "sway.validate_timeout")
        self.assert_not_reloaded()

    def test_the_written_file_is_validated_besides_the_loaded_one(self):
        written = self.base / "written"
        written.touch()
        self.fake("sway", f"[ \"$3\" != '{written}' ]")
        self.assertEqual(sway_reload.reload_config(written), "sway.config_invalid")
        self.assertIn(f"sway --validate -c {self.config}", self.calls())
        self.assert_not_reloaded()

    def test_a_session_on_the_system_file_validates_the_user_one(self):
        user = self.base / "xdg/sway/config"
        user.parent.mkdir(parents=True)
        user.touch()
        self.swaymsg(loaded="/etc/sway/config")
        with patch.dict(os.environ, {"HOME": str(self.base), "XDG_CONFIG_HOME": str(self.base / "xdg")}):
            self.assertEqual(sway_reload.check_reload(), "")
        self.assertIn(f"sway --validate -c {user}", self.calls())

    def test_without_a_session_the_given_file_is_validated(self):
        other = self.base / "other"
        other.touch()
        self.fake("swaymsg", "exit 1")
        self.assertEqual(sway_reload.check_reload(other), "")
        self.assertIn(f"sway --validate -c {other}", self.calls())
        self.assertEqual(sway_reload.check_reload(), "sway.validate_unavailable")

    def test_a_failed_reload_is_reported(self):
        self.swaymsg(loaded=self.config, reload_status=1)
        self.assertEqual(sway_reload.reload_config(), "sway.reload_failed")

    def test_the_helper_prints_the_key_and_fails_only_when_nothing_was_reloaded(self):
        helper = runpy.run_path(str(ROOT / "shell/core/sway_reload.py"), run_name="helper")
        for body, expected in ((REJECTS, (1, "sway.config_invalid\n")), ("exit 0", (0, "")),
                               ("exit 1", (0, "sway.validate_start_failed\n"))):
            with self.subTest(body=body):
                self.fake("sway", body)
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    status = helper["main"]([])
                self.assertEqual((status, output.getvalue()), expected)

    def test_a_sway_that_cannot_start_does_not_blame_the_configuration(self):
        self.fake("sway", "echo 'Unable to create backend' >&2; exit 1")
        self.assertEqual(sway_reload.reload_config(), "sway.validate_start_failed")
        self.assertIn("sway --validate -c /dev/null", self.calls())
        self.assertIn("swaymsg reload", self.calls())

    def test_only_the_validator_gets_the_headless_backend(self):
        os.environ.pop("WLR_BACKENDS", None)
        os.environ.pop("WLR_RENDERER", None)
        seen = self.base / "environment"
        record = f"printf '%s\\n' \"${{0##*/}}:${{WLR_BACKENDS-}}:${{WLR_RENDERER-}}\" >> '{seen}'"
        self.fake("sway", record)
        version = json.dumps({"loaded_config_file_name": str(self.config)})
        self.fake("swaymsg", f"{record}\nif [ \"$1\" != reload ]; then printf '%s' '{version}'; fi")
        self.assertEqual(sway_reload.reload_config(), "")
        self.assertEqual(seen.read_text().splitlines(), ["swaymsg::", "sway:headless:pixman", "swaymsg::"])
        self.assertNotIn("WLR_BACKENDS", os.environ)

    def test_one_time_budget_covers_every_file(self):
        written = self.base / "written"
        written.touch()
        self.fake("sway", "exec /usr/bin/sleep 0.3")
        with patch.object(sway_reload, "VALIDATE_TIMEOUT", 0.5):
            self.assertEqual(sway_reload.reload_config(written), "sway.validate_timeout")
        self.assert_not_reloaded()

    def test_callers_wait_longer_than_the_helper_can_take(self):
        longest = sway_reload.QUERY_TIMEOUT + sway_reload.VALIDATE_TIMEOUT + sway_reload.RELOAD_TIMEOUT
        interface = (ROOT / "shell/core/KeybindingsService.qml").read_text(encoding="utf-8")
        milliseconds = re.search(r"id: reloader\b.*?timeoutMs: (\d+)", interface, re.DOTALL)
        self.assertGreaterEqual(int(milliseconds[1]), (longest + 5) * 1000)
        wallpapers = (ROOT / "shell/modules/startmenu/wallpapers.py").read_text(encoding="utf-8")
        seconds = re.search(r"timeout=(\d+), check=False, text=True", wallpapers)
        self.assertGreaterEqual(int(seconds[1]), longest + 5)

    def session(self, loaded):
        """A session on `loaded`, with a home and a configuration folder of its own."""
        self.swaymsg(loaded=loaded)
        environment = patch.dict(os.environ, {
            "HOME": str(self.base / "home"), "XDG_CONFIG_HOME": str(self.base / "xdg"),
        })
        environment.start()
        self.addCleanup(environment.stop)

    def touch(self, relative):
        path = self.base / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        return path

    def test_a_user_file_that_a_reload_now_prefers_is_validated(self):
        loaded = self.touch("xdg/sway/config")
        self.session(loaded)
        newer = self.touch("home/.sway/config")
        self.fake("sway", f"[ \"$3\" != '{newer}' ]")
        self.assertEqual(sway_reload.reload_config(), "sway.config_invalid")
        self.assert_not_reloaded()

    def test_i3_files_are_part_of_the_search(self):
        self.session("/etc/sway/config")
        for relative in ("xdg/i3/config", "home/.i3/config"):
            with self.subTest(relative=relative):
                user = self.touch(relative)
                self.assertEqual(sway_reload.check_reload(), "")
                self.assertIn(f"sway --validate -c {user}", self.calls())

    def test_a_file_given_with_c_is_the_only_one_a_reload_reads(self):
        self.session(self.config)
        self.touch("home/.sway/config")
        self.assertEqual(sway_reload.check_reload(), "")
        self.assertEqual(self.calls()[1:], [f"sway --validate -c {self.config}"])

    def test_a_replaced_file_is_not_validated_in_its_old_form(self):
        candidate = self.touch("candidate")
        self.assertEqual(sway_reload.check_reload(candidate, replaced=self.config), "")
        self.assertEqual(self.calls()[1:], [f"sway --validate -c {candidate}"])

    def test_a_loaded_file_that_is_gone_is_not_validated(self):
        self.session(self.base / "home/.sway/config")
        moved = self.touch("xdg/sway/config")
        # Like Sway, the validator fails on a file that does not exist.
        self.fake("sway", '[ -e "$3" ]')
        self.assertEqual(sway_reload.reload_config(), "")
        self.assertEqual(self.calls()[1:], [f"sway --validate -c {moved}", "swaymsg reload"])

    def test_a_broken_loaded_file_that_lost_its_turn_does_not_block(self):
        loaded = self.touch("xdg/sway/config")
        self.session(loaded)
        newer = self.touch("home/.sway/config")
        self.fake("sway", f"[ \"$3\" != '{loaded}' ]")
        self.assertEqual(sway_reload.reload_config(), "")
        self.assertEqual(self.calls()[1:], [f"sway --validate -c {newer}", "swaymsg reload"])

    def test_a_file_about_to_be_written_takes_its_turn_before_the_loaded_one(self):
        loaded = self.touch("xdg/sway/config")
        self.session(loaded)
        candidate = self.touch("candidate")
        self.fake("sway", f"[ \"$3\" != '{loaded}' ]")
        replaced = self.base / "home/.sway/config"
        self.assertEqual(sway_reload.check_reload(candidate, replaced=replaced), "")
        self.assertEqual(self.calls()[1:], [f"sway --validate -c {candidate}"])

    def test_the_settings_window_recognises_every_reason_the_cli_prints(self):
        writer = (ROOT / "shell/core/ConfigurationWriterService.qml").read_text(encoding="utf-8")
        for key in KEYS:
            if key.startswith("sway.") and key != "sway.reload_failed":
                with self.subTest(key=key):
                    self.assertIn(f'"{key}"', writer)

    def test_every_reason_is_translated(self):
        for language in ("es", "en"):
            messages = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            with self.subTest(language=language):
                self.assertFalse(set(KEYS) - messages.keys())


if __name__ == "__main__":
    unittest.main()
