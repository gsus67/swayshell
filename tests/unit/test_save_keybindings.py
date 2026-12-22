from hashlib import md5
import importlib.util
import json
import os
from pathlib import Path
import runpy
import signal
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
HELPER = ROOT / "shell/core/save_keybindings.py"
sys.path.insert(0, str(ROOT / "lib"))

# Fails on every file but the empty control one: Sway starts, and that file is wrong.
REJECTS = '[ "$3" = /dev/null ]'
BEFORE = "# before\n"
AFTER = "# after\n"


def digest(text):
    return md5(text.encode(), usedforsecurity=False).hexdigest()


class SaveKeybindingsTests(unittest.TestCase):
    """The shortcut editor's helper writes, validates, restores and reloads on its own."""

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.bin = self.base / "bin"
        self.bin.mkdir()
        self.log = self.base / "calls"
        self.config = self.base / "config"
        self.config.touch()
        self.keys = self.base / "keybindings.conf"
        self.keys.write_text(BEFORE)
        self.keys.chmod(0o640)
        environment = patch.dict(os.environ, {
            "PATH": str(self.bin), "CALLS": str(self.log), "XDG_STATE_HOME": str(self.base / "state"),
        })
        environment.start()
        self.addCleanup(environment.stop)
        self.swaymsg()
        self.fake("sway", "exit 0")

    def fake(self, name, body):
        path = self.bin / name
        path.write_text(f'#!/usr/bin/sh\nprintf \'%s\\n\' "{name} $*" >> "$CALLS"\n{body}\n')
        path.chmod(0o700)

    def swaymsg(self, reload_body="exit 0"):
        version = json.dumps({"loaded_config_file_name": str(self.config)})
        self.fake("swaymsg", f"if [ \"$1\" = reload ]; then {reload_body}; exit; fi\nprintf '%s' '{version}'")

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def command(self, before=BEFORE):
        return [sys.executable, "-B", str(HELPER), str(self.keys), digest(before), AFTER]

    def run_helper(self, before=BEFORE):
        result = subprocess.run(  # noqa: S603 - this interpreter and the helper under test
            self.command(before), capture_output=True, text=True, timeout=30, check=False,
        )
        self.assertEqual(result.stderr, "")
        return result.returncode, result.stdout.strip()

    def wait_for(self, condition):
        deadline = time.monotonic() + 10
        while not condition():
            self.assertLess(time.monotonic(), deadline, self.calls())
            time.sleep(0.02)

    def test_an_accepted_file_is_kept_and_reloaded(self):
        self.assertEqual(self.run_helper(), (0, ""))
        self.assertEqual(self.keys.read_text(), AFTER)
        self.assertEqual(stat.S_IMODE(self.keys.stat().st_mode), 0o640)
        self.assertIn("swaymsg reload", self.calls())

    def test_a_rejected_file_is_restored_and_not_reloaded(self):
        self.fake("sway", REJECTS)
        self.assertEqual(self.run_helper(), (1, "sway.config_invalid"))
        self.assertEqual(self.keys.read_text(), BEFORE)
        self.assertNotIn("swaymsg reload", self.calls())

    def test_a_failed_reload_restores_the_file(self):
        self.swaymsg("exit 1")
        self.assertEqual(self.run_helper(), (1, "sway.reload_failed"))
        self.assertEqual(self.keys.read_text(), BEFORE)

    def test_a_sway_that_cannot_start_applies_the_file_and_says_so(self):
        self.fake("sway", "exit 1")
        self.assertEqual(self.run_helper(), (0, "sway.validate_start_failed"))
        self.assertEqual(self.keys.read_text(), AFTER)

    def test_a_file_changed_since_it_was_read_is_not_overwritten(self):
        self.assertEqual(self.run_helper(before="# older\n"), (1, "sway.keys_changed"))
        self.assertEqual(self.keys.read_text(), BEFORE)
        self.assertEqual(self.calls(), [])

    def test_a_removed_file_is_not_created_again(self):
        self.keys.unlink()
        self.assertEqual(self.run_helper(), (1, "sway.keys_changed"))
        self.assertFalse(self.keys.exists())

    def test_an_edit_made_while_a_rejected_file_is_checked_is_not_restored_over(self):
        self.fake("sway", f"[ \"$3\" = /dev/null ] && exit 0\nprintf '# mine\\n' > '{self.keys}'\nexit 1")
        self.assertEqual(self.run_helper(), (1, "sway.config_invalid_unrestored"))
        self.assertEqual(self.keys.read_text(), "# mine\n")

    def test_an_edit_made_while_an_accepted_file_is_checked_is_not_reloaded(self):
        self.fake("sway", f"printf '# mine\\n' > '{self.keys}'")
        self.assertEqual(self.run_helper(), (1, "sway.keys_changed"))
        self.assertEqual(self.keys.read_text(), "# mine\n")
        self.assertNotIn("swaymsg reload", self.calls())

    def test_an_edit_made_during_a_failed_reload_is_not_restored_over(self):
        self.swaymsg(f"printf '# mine\\n' > '{self.keys}'; exit 1")
        self.assertEqual(self.run_helper(), (1, "sway.reload_failed_unrestored"))
        self.assertEqual(self.keys.read_text(), "# mine\n")

    def test_the_check_goes_on_and_restores_after_the_caller_is_killed(self):
        # What LocalRunner does when the panel is closed.
        release = self.base / "release"
        self.fake("sway", f"while [ ! -e '{release}' ]; do /usr/bin/sleep 0.02; done\n{REJECTS}")
        caller = subprocess.Popen(  # noqa: S603 - this interpreter and the helper under test
            self.command(), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        self.wait_for(lambda: any(call.startswith("sway ") for call in self.calls()))
        caller.kill()
        # End of file right away: the detached process holds none of the caller's pipes.
        caller.communicate(timeout=5)
        self.assertEqual(self.keys.read_text(), AFTER)
        release.touch()
        self.wait_for(lambda: self.keys.read_text() == BEFORE)

    def test_a_check_stopped_by_the_end_of_the_session_restores_the_file(self):
        pid = self.base / "helper"
        self.fake("sway", f"echo $PPID > '{pid}'; exec /usr/bin/sleep 30")
        caller = subprocess.Popen(  # noqa: S603 - this interpreter and the helper under test
            self.command(), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        self.wait_for(lambda: pid.exists() and pid.read_text().strip())
        os.kill(int(pid.read_text()), signal.SIGTERM)
        output, _ = caller.communicate(timeout=10)
        self.assertEqual((caller.returncode, output), (1, b""))
        self.assertEqual(self.keys.read_text(), BEFORE)

    def test_a_stop_between_a_rejection_and_the_restore_still_restores(self):
        self.fake("sway", REJECTS)
        spec = importlib.util.spec_from_file_location("save_keybindings_under_test", HELPER)
        helper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(helper)
        self.addCleanup(signal.signal, signal.SIGTERM, signal.getsignal(signal.SIGTERM))
        # `blocks` is the first thing run once the answer is in.
        with patch.object(helper, "blocks", side_effect=SystemExit(1)), self.assertRaises(SystemExit):
            helper.save(self.keys, digest(BEFORE), AFTER.encode())
        self.assertEqual(self.keys.read_text(), BEFORE)

    def test_every_message_of_the_helper_and_the_editor_is_translated(self):
        keys = {
            "sway.keys_changed", "sway.reload_failed", "sway.reload_failed_unrestored", "about.keys.unconfirmed",
            "about.keys.write_failed", "about.keys.reload_failed", "sway.validate_start_failed",
        }
        for reason in ("config_invalid", "validate_unavailable", "validate_timeout"):
            keys |= {f"sway.{reason}", f"sway.{reason}_unrestored"}
        for language in ("es", "en"):
            messages = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            with self.subTest(language=language):
                self.assertFalse(keys - messages.keys())

    def test_the_digest_is_the_one_of_the_decoded_text(self):
        helper = runpy.run_path(str(HELPER), run_name="helper")
        self.assertEqual(helper["digest"]("\ufeffñ\n".encode()), digest("ñ\n"))


if __name__ == "__main__":
    unittest.main()
