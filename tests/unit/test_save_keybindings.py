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

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.unit import profile_env  # noqa: E402,F401 - throwaway profile
ROOT = Path(__file__).resolve().parents[2]
HELPER = ROOT / "shell/core/save_keybindings.py"
sys.path.insert(0, str(ROOT / "lib"))

from swayshell import sway_reload  # noqa: E402
from swayshell.sway_config import config_lock  # noqa: E402
from tests.unit.probe_process import popen_in_group  # noqa: E402

# Fails on every file but the empty control one: Sway starts, and that file is wrong.
REJECTS = '[ "$3" = /dev/null ]'
BEFORE = "# before\n"
AFTER = "# after\n"
# The helper as a program, with its notification sent to the program in argv[1].
NOTIFYING = """
import importlib.util, sys
spec = importlib.util.spec_from_file_location("save_keybindings_under_test", sys.argv[2])
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)
helper.NOTIFY = sys.argv[1]
sys.exit(helper.main(sys.argv[3:]))
"""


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
            "XDG_CONFIG_HOME": str(self.base / "xdg"), "SWAYSOCK": "",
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

    def command(self, before=BEFORE, after=AFTER):
        return [sys.executable, "-B", str(HELPER), str(self.keys), digest(before), digest(after)]

    def run_helper(self, before=BEFORE, after=AFTER, sent=None):
        result = subprocess.run(  # noqa: S603 - this interpreter and the helper under test
            self.command(before, after), input=after if sent is None else sent,
            capture_output=True, text=True, timeout=30, check=False,
        )
        self.assertEqual(result.stderr, "")
        return result.returncode, result.stdout.strip()

    def waits_for_file(self, path):
        """Shell of a fake program that goes on once the file exists. Bounded: the helper detaches from its
        caller, so after a failed test nothing else would end the loop."""
        return f"n=0; while [ ! -e '{path}' ] && [ $n -lt 1500 ]; do /usr/bin/sleep 0.02; n=$((n+1)); done"

    def start_helper(self, command=None):
        """The helper running, with the new text already sent; ended with the test, before its directory goes."""
        caller = self.enterContext(popen_in_group(
            command or self.command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        ))
        caller.stdin.write(AFTER.encode())
        caller.stdin.close()
        caller.stdin = None
        return caller

    def include_keys(self):
        self.config.write_text(f"include {self.keys}\n")

    def checked(self):
        return [call.split()[-1] for call in self.calls() if call.startswith("sway --validate")]

    def wait_for(self, condition, seconds):
        deadline = time.monotonic() + seconds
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
        self.fake("sway", f"{self.waits_for_file(release)}\n{REJECTS}")
        self.fake("notify-send", "exit 0")
        interpreter, flag, *arguments = self.command()
        caller = self.start_helper([interpreter, flag, "-c", NOTIFYING, str(self.bin / "notify-send"), *arguments])
        self.wait_for(lambda: any(call.startswith("sway ") for call in self.calls()), 10)
        caller.kill()
        # End of file right away: the detached process holds none of the caller's pipes.
        caller.communicate(timeout=5)
        self.assertEqual(self.keys.read_text(), AFTER)
        release.touch()
        self.wait_for(lambda: self.keys.read_text() == BEFORE, 10)
        # Nobody reads the answer any more: the desktop says it instead.
        self.wait_for(lambda: any(call.startswith("notify-send ") for call in self.calls()), 10)
        notice = next(call for call in self.calls() if call.startswith("notify-send "))
        messages = {json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))["sway.config_invalid"]
                    for language in ("es", "en")}
        self.assertIn(notice.removeprefix("notify-send -- swayshell "), messages)

    def load_helper(self):
        """The helper in this process, where saving leaves the stop signals ignored."""
        spec = importlib.util.spec_from_file_location("save_keybindings_under_test", HELPER)
        helper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(helper)
        for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            self.addCleanup(signal.signal, signum, signal.getsignal(signum))
        return helper

    def test_a_check_stopped_by_the_end_of_the_session_restores_the_file(self):
        pid = self.base / "helper"
        self.fake("sway", f"echo $PPID > '{pid}'; exec /usr/bin/sleep 30")
        for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            with self.subTest(signal=signum.name):
                pid.unlink(missing_ok=True)
                caller = self.start_helper()
                self.wait_for(lambda: pid.exists() and pid.read_text().strip(), 10)
                os.kill(int(pid.read_text()), signum)
                output, errors = caller.communicate(timeout=10)
                self.assertEqual((caller.returncode, output, errors), (1, b"", b""))
                self.assertEqual(self.keys.read_text(), BEFORE)

    def test_a_stop_once_checked_waits_for_the_reload(self):
        pid, release, reloaded = self.base / "helper", self.base / "release", self.base / "reloaded"
        self.swaymsg(f"echo $PPID > '{pid}'; {self.waits_for_file(release)}; : > '{reloaded}'; exit 0")
        caller = self.start_helper()
        self.wait_for(lambda: pid.exists() and pid.read_text().strip(), 10)
        for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            os.kill(int(pid.read_text()), signum)
        release.touch()
        output, errors = caller.communicate(timeout=10)
        self.assertEqual((caller.returncode, output, errors), (0, b"", b""))
        self.assertTrue(reloaded.exists())
        self.assertEqual(self.keys.read_text(), AFTER)

    def test_only_the_whole_path_of_the_shortcuts_is_replaced_in_the_copy(self):
        others = f"include {self.keys}.local\ninclude {self.keys}.d/*\ninclude /other{self.keys}\n"
        self.config.write_text(f'include "{self.keys}"\n{others}')
        seen = self.base / "seen"
        self.fake("sway", f"case \"$3\" in */.swayshell-check-*) /usr/bin/cat \"$3\" > '{seen}';; esac")
        self.assertEqual(self.run_helper(), (0, ""))
        first, rest = seen.read_text().split("\n", 1)
        self.assertRegex(first, r'^include "[^"]*/\.swayshell-check-[^/"]*\.conf"$')
        self.assertEqual(rest, others)

    def test_every_copy_shares_one_time_budget(self):
        # Not known whether `-c` was used and the preferred file is another one: both have copies.
        self.config = self.base / "xdg/sway/config"
        for path in (self.config, self.base / "home/.sway/config"):
            path.parent.mkdir(parents=True)
            path.write_text(f"include {self.keys}\n")
        self.swaymsg()
        helper = self.load_helper()
        deadlines = []

        def record(_config, deadline, _errors):
            deadlines.append(deadline)
            return ""

        with patch.dict(os.environ, {"HOME": str(self.base / "home")}), \
                patch.object(sway_reload, "validate_config", side_effect=record):
            self.assertEqual(helper.save(self.keys, digest(BEFORE), AFTER.encode()), "")
        # Two files per copy, then both files once written.
        self.assertEqual(len(deadlines), 6)
        self.assertEqual(len(set(deadlines[:4])), 1)
        self.assertEqual(len(set(deadlines)), 2)
        # The queries the editor's time limit counts.
        self.assertEqual(sum("get_version" in call for call in self.calls()), 4)

    def test_a_stop_between_a_rejection_and_the_restore_still_restores(self):
        self.fake("sway", REJECTS)
        helper = self.load_helper()
        # `blocks` is the first thing run once the answer is in.
        with patch.object(helper, "blocks", side_effect=SystemExit(1)), self.assertRaises(SystemExit):
            helper.save(self.keys, digest(BEFORE), AFTER.encode())
        self.assertEqual(self.keys.read_text(), BEFORE)

    def test_every_message_of_the_helper_and_the_editor_is_translated(self):
        keys = {
            "sway.keys_changed", "sway.reload_failed", "sway.reload_failed_unrestored", "about.keys.unconfirmed",
            "about.keys.write_failed", "about.keys.reload_failed", "sway.validate_start_failed", "sway.busy",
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

    def test_the_digest_replaces_one_byte_at_a_time_like_the_editor(self):
        # test_about compares it with Qt itself; this also runs where Quickshell is missing.
        helper = runpy.run_path(str(HELPER), run_name="helper")
        for content, text in ((b"a\xe2\x82b", "a\ufffd\ufffdb"), (b"\xf0\x9f\x92", "\ufffd" * 3),
                              (b"a\xffb", "a\ufffdb")):
            with self.subTest(content=content):
                self.assertEqual(helper["digest"](content), digest(text))

    def test_a_large_text_goes_in_through_stdin(self):
        after = "# " + "x" * 200_000 + "\n"  # more than one argument may hold
        self.assertEqual(self.run_helper(after=after), (0, ""))
        self.assertEqual(self.keys.read_text(), after)

    def test_a_text_cut_on_its_way_is_not_written(self):
        self.assertEqual(self.run_helper(sent=AFTER[:3]), (1, "about.keys.write_failed"))
        self.assertEqual(self.keys.read_text(), BEFORE)
        self.assertEqual(self.calls(), [])

    def test_the_editor_sends_the_text_through_stdin(self):
        service = (ROOT / "shell/core/KeybindingsService.qml").read_text(encoding="utf-8")
        self.assertIn("keysPath, Qt.md5(fileText), Qt.md5(pendingText)], pendingText)", service)

    def test_a_rejected_text_is_checked_from_copies_and_never_written(self):
        self.include_keys()
        seen = self.base / "seen"
        # Keeps what the copy of the configuration includes, then rejects it.
        self.fake("sway", "[ \"$3\" = /dev/null ] && exit 0\n"
                  f"/usr/bin/cat \"$(/usr/bin/sed -n 's/^include //p' \"$3\")\" > '{seen}'\nexit 1")
        before = self.keys.stat().st_ino
        self.assertEqual(self.run_helper(), (1, "sway.config_invalid"))
        self.assertEqual(seen.read_text(), AFTER)
        self.assertEqual(self.keys.stat().st_ino, before)
        self.assertNotIn("swaymsg reload", self.calls())
        self.assertEqual(list(self.base.glob(".swayshell-*")), [])

    def test_an_accepted_text_is_checked_from_copies_and_again_in_place(self):
        self.include_keys()
        self.assertEqual(self.run_helper(), (0, ""))
        copy, *_, last = self.checked()
        self.assertIn("/.swayshell-check-", copy)
        self.assertEqual(last, str(self.config))
        self.assertEqual(self.keys.read_text(), AFTER)
        self.assertEqual(list(self.base.glob(".swayshell-*")), [])

    def test_a_busy_configuration_is_left_alone(self):
        helper = self.load_helper()
        with patch.object(helper, "LOCK_TIMEOUT", 0.1), config_lock():
            self.assertEqual(helper.save(self.keys, digest(BEFORE), AFTER.encode()), "sway.busy")
        self.assertEqual(self.keys.read_text(), BEFORE)
        self.assertEqual(self.calls(), [])


if __name__ == "__main__":
    unittest.main()
