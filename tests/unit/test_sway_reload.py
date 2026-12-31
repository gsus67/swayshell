import contextlib
import io
import json
import os
import re
import runpy
import shutil
import signal
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

sys.path.insert(0, str(ROOT / "lib"))

from swayshell import sway_reload
from swayshell.sway_config import ConfigBusy, config_lock

KEYS = (
    "sway.config_invalid", "sway.validate_unavailable", "sway.validate_timeout", "sway.reload_failed",
    "sway.validate_start_failed", "sway.config_invalid_unrestored", "sway.validate_unavailable_unrestored",
    "sway.validate_timeout_unrestored", "sway.interrupted", "sway.interrupted_unrestored", "sway.listener_failed",
    "wallpaper.restore_failed",
    "install.reload_rejected", "install.reload_unchecked", "install.sway_partial",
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
        environment = patch.dict(os.environ, {
            "PATH": str(self.bin), "CALLS": str(self.log), "XDG_STATE_HOME": str(self.base / "state"),
            "SWAYSOCK": str(self.base / "sway-ipc.1000.4242.sock"),
        })
        environment.start()
        self.addCleanup(environment.stop)
        proc = patch.object(sway_reload, "PROC", self.base / "proc")
        proc.start()
        self.addCleanup(proc.stop)
        self.command_line(b"sway")
        self.swaymsg(loaded=self.config)
        self.fake("sway", "exit 0")

    def command_line(self, *arguments):
        """How the fake session's Sway was started."""
        path = self.base / "proc/4242/cmdline"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"".join(argument + b"\0" for argument in arguments))

    def helper(self):
        bytecode = patch.object(sys, "dont_write_bytecode", sys.dont_write_bytecode)
        bytecode.start()
        self.addCleanup(bytecode.stop)
        return runpy.run_path(str(ROOT / "shell/core/sway_reload.py"), run_name="helper")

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
        helper = self.helper()
        for body, expected in ((REJECTS, (1, "sway.config_invalid\n")), ("exit 0", (0, "")),
                               ("exit 1", (0, "sway.validate_start_failed\n"))):
            with self.subTest(body=body):
                self.fake("sway", body)
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    status = helper["main"]([])
                self.assertEqual((status, output.getvalue()), expected)

    def button(self, sway="exit 0"):
        """What the Settings button gets from the helper: exit status and output lines."""
        self.fake("sway", sway)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = self.helper()["main"](["--errors"])
        return status, output.getvalue().splitlines()

    def test_the_button_reloads_a_valid_configuration(self):
        self.assertEqual(self.button(), (0, []))
        self.assertIn("swaymsg reload", self.calls())

    def test_the_button_gets_the_wrong_lines_and_nothing_is_reloaded(self):
        first = "Error on line 3 'foo': Unknown/invalid command 'foo' (/x/config)"
        second = "Error on line 9 'bar': Unknown/invalid command 'bar' (/x/config)"
        log = self.base / "sway.log"
        log.write_text(f"00:00 [INFO] [sway/main.c:1] starting\n00:00 [ERROR] [sway/config.c:2] {first}\n"
                       f"00:00 [ERROR] [sway/config.c:2] {second}\n00:00 [ERROR] Error(s) loading config!\n")
        cat = shutil.which("cat", path=os.defpath)
        self.assertEqual(self.button(f"{cat} '{log}' >&2; exit 1"), (1, ["sway.config_invalid", first, second]))
        self.assertNotIn("swaymsg reload", self.calls())

    def test_the_lines_shown_are_bounded_and_printable(self):
        wrong = b"x" * 1000
        output = b"".join(b"Error on line %d '\x1b[31m\t\xff%s'\n" % (number, wrong) for number in range(50))
        lines = sway_reload.error_lines(output)
        self.assertEqual(len(lines), sway_reload.ERROR_LINES)
        self.assertTrue(all(line.isprintable() and len(line) <= sway_reload.ERROR_WIDTH for line in lines))
        self.assertTrue(lines[0].startswith("Error on line 0 ' [31m \ufffdxx"), lines[0][:40])

    def test_the_longest_answer_fits_in_what_the_button_accepts(self):
        runner = (ROOT / "shell/core/LocalRunner.qml").read_text(encoding="utf-8")
        limit = int(re.search(r"property int outputLimit: (\d+)", runner)[1])
        cost = int(re.search(r"remaining -= data\.length \* (\d+)", runner)[1])
        service = (ROOT / "shell/core/SwayReload.qml").read_text(encoding="utf-8")
        self.assertNotIn("outputLimit", service)
        log = self.base / "sway.log"
        # Outside the BMP, each character is two of the UTF-16 units that LocalRunner counts.
        log.write_text(("00:00 [ERROR] Error on line 1 " + "\U0001F600" * 1000 + "\n") * 50, encoding="utf-8")
        cat = shutil.which("cat", path=os.defpath)
        status, lines = self.button(f"{cat} '{log}' >&2; exit 1")
        self.assertEqual((status, len(lines)), (1, 1 + sway_reload.ERROR_LINES))
        units = len("".join(line + "\n" for line in lines).encode("utf-16-le")) // 2
        self.assertLessEqual(units * cost, limit)

    def test_the_button_is_told_when_the_reload_cannot_run(self):
        self.swaymsg(loaded=self.config, reload_status=1)
        self.assertEqual(self.button(), (1, ["sway.reload_failed"]))
        (self.bin / "swaymsg").unlink()
        self.assertEqual(self.button(), (1, ["sway.validate_unavailable"]))

    def test_the_button_does_not_wait_for_ever_for_another_change(self):
        with patch.object(sway_reload, "LOCK_TIMEOUT", 0), config_lock():
            self.assertEqual(self.button(), (1, ["sway.busy"]))
        self.assertEqual(self.calls(), [])

    def test_the_button_waits_longer_than_the_helper_can_take(self):
        longest = (sway_reload.LOCK_TIMEOUT + sway_reload.QUERY_TIMEOUT
                   + sway_reload.VALIDATE_TIMEOUT + sway_reload.RELOAD_TIMEOUT)
        service = (ROOT / "shell/core/SwayReload.qml").read_text(encoding="utf-8")
        milliseconds = re.search(r"id: runner\b.*?timeoutMs: (\d+)", service, re.DOTALL)
        self.assertGreaterEqual(int(milliseconds[1]), (longest + 5) * 1000)

    def test_sway_is_reloaded_from_settings_only_on_request(self):
        panel = "".join((ROOT / f"shell/modules/settings/{name}.qml").read_text(encoding="utf-8")
                        for name in ("Panel", "SwayPage"))
        service = (ROOT / "shell/core/SwayReload.qml").read_text(encoding="utf-8")
        self.assertIn('Quickshell.shellPath("core/sway_reload.py"), "--errors"', service)
        self.assertEqual(len(re.findall(r"\brunner\.run\(", service)), 1)
        # Only the button calls it: neither opening the panel nor a file change does.
        self.assertEqual(len(re.findall(r"\bSwayReload\.run\(", panel)), 1)
        self.assertRegex(panel, r"onClicked: if \(interactive\) SwayReload\.run\(\)")
        # The process must not belong to the panel, which is destroyed when it closes.
        self.assertNotRegex(panel, r"\b(LocalRunner|Process)\b")

    def test_every_message_of_the_button_is_translated(self):
        sources = "".join((ROOT / path).read_text(encoding="utf-8")
                          for path in ("shell/modules/settings/Panel.qml", "shell/modules/settings/SwayPage.qml",
                                       "shell/core/SwayReload.qml", "shell/core/SettingsModel.js"))
        keys = set(re.findall(r'"(settings\.(?:reload\w*|sway))"', sources))
        keys |= {"sway.validate_unavailable", "sway.validate_timeout", "sway.validate_start_failed"}
        self.assertGreaterEqual(len(keys), 11)
        for language in ("es", "en"):
            catalog = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            self.assertEqual(sorted(keys - set(catalog)), [], language)

    def test_a_sway_that_cannot_start_does_not_blame_the_configuration(self):
        self.fake("sway", "echo 'Unable to create backend' >&2; exit 1")
        self.assertEqual(sway_reload.reload_config(), "sway.validate_start_failed")
        self.assertIn("sway --validate -c /dev/null", self.calls())
        self.assertIn("swaymsg reload", self.calls())

    def test_an_error_of_the_body_does_not_inherit_the_failure_of_the_temporary_file(self):
        # The body runs outside the `except OSError`: its error must not say "During handling of ...".
        with (patch.object(sway_reload, "NamedTemporaryFile", side_effect=FileNotFoundError("gone")),
              self.assertRaises(RuntimeError) as raised,
              sway_reload.candidate_file(self.config, b"x") as candidate):
            self.assertIsNone(candidate)
            raise RuntimeError("body")
        self.assertIsNone(raised.exception.__context__)
        self.assertIsNone(raised.exception.__cause__)

    def test_a_temporary_file_that_cannot_be_made_yields_none_and_a_written_one_yields_its_path(self):
        with (patch.object(sway_reload, "NamedTemporaryFile", side_effect=PermissionError("denied")),
              sway_reload.candidate_file(self.config, b"x") as candidate):
            self.assertIsNone(candidate)
        with sway_reload.candidate_file(self.config, b"include x\n") as candidate:
            self.assertEqual(candidate.read_bytes(), b"include x\n")
            self.assertEqual(candidate.parent, self.config.parent)
        self.assertFalse(candidate.exists())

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
        # The lock, the check of the copies, the check after writing and the reload.
        longest = (sway_reload.LOCK_TIMEOUT + 4 * sway_reload.QUERY_TIMEOUT
                   + 2 * sway_reload.VALIDATE_TIMEOUT + sway_reload.RELOAD_TIMEOUT)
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

    def test_a_searched_file_given_with_c_is_still_the_one_read(self):
        loaded = self.touch("xdg/sway/config")
        self.session(loaded)
        newer = self.touch("home/.sway/config")
        self.command_line(b"sway", b"-c", os.fsencode(loaded))
        self.fake("sway", f"[ \"$3\" != '{newer}' ]")
        self.assertEqual(sway_reload.reload_config(), "")
        self.assertEqual(self.calls()[1:], [f"sway --validate -c {loaded}", "swaymsg reload"])

    def test_the_c_option_is_recognised_in_every_form(self):
        for argument in (b"-c", b"-c/path", b"-dc", b"--config", b"--config=/path", b"--conf"):
            with self.subTest(argument=argument):
                self.assertTrue(sway_reload.names_config(argument))
        for argument in (b"sway", b"-d", b"-C", b"--", b"--debug", b"-Dnoscanout", b"/path/c"):
            with self.subTest(argument=argument):
                self.assertFalse(sway_reload.names_config(argument))

    def test_without_a_readable_command_line_both_files_have_to_pass(self):
        loaded = self.touch("xdg/sway/config")
        self.session(loaded)
        newer = self.touch("home/.sway/config")
        (self.base / "proc/4242/cmdline").unlink()
        for broken in (loaded, newer):
            with self.subTest(broken=broken):
                self.fake("sway", f"[ \"$3\" != '{broken}' ]")
                self.assertEqual(sway_reload.check_reload(), "sway.config_invalid")

    def test_a_stop_signal_waits_for_the_block_to_end(self):
        delivered = []
        self.addCleanup(signal.signal, signal.SIGTERM,
                        signal.signal(signal.SIGTERM, lambda number, _frame: delivered.append(number)))
        handler = signal.getsignal(signal.SIGTERM)
        with sway_reload.deferred_stop() as received:
            os.kill(os.getpid(), signal.SIGTERM)
            self.assertEqual(received, [signal.SIGTERM])
            self.assertEqual(delivered, [])
        self.assertEqual(delivered, [signal.SIGTERM])  # nobody answered it: it still arrives
        self.assertEqual(signal.getsignal(signal.SIGTERM), handler)
        with sway_reload.deferred_stop() as received:
            os.kill(os.getpid(), signal.SIGTERM)
            received.clear()
        self.assertEqual(delivered, [signal.SIGTERM])
        self.addCleanup(signal.signal, signal.SIGHUP, signal.signal(signal.SIGHUP, signal.SIG_IGN))
        with sway_reload.deferred_stop():
            self.assertEqual(signal.getsignal(signal.SIGHUP), signal.SIG_IGN)

    def test_a_stop_signal_during_the_restore_leaves_no_handler_behind(self):
        class Stopped(Exception):
            pass

        def stop(_number, _frame):
            raise Stopped

        for signum in sway_reload.STOP_SIGNALS:
            self.addCleanup(signal.signal, signum, signal.signal(signum, stop))
        install = signal.signal

        def install_then_stop(signum, handler):
            previous = install(signum, handler)
            if handler is stop and signum == signal.SIGTERM:
                signal.raise_signal(signum)
            return previous

        with self.assertRaises(Stopped), patch.object(signal, "signal", install_then_stop):
            with sway_reload.deferred_stop():
                pass
        for signum in sway_reload.STOP_SIGNALS:
            self.assertIs(signal.getsignal(signum), stop)

    def test_the_installer_helper_reloads_while_holding_the_lock(self):
        helper = self.helper()
        held = []

        def reload_session():
            try:
                with config_lock(0):
                    held.append(False)
            except ConfigBusy:
                held.append(True)
            return True

        with patch.object(sway_reload, "reload_session", reload_session):
            self.assertEqual(helper["main"]([]), 0)
        self.assertEqual(held, [True])

    def test_the_installer_helper_leaves_no_bytecode_in_the_tree_it_runs_from(self):
        tree = self.base / "tree"
        shutil.copytree(ROOT / "lib", tree / "lib", ignore=shutil.ignore_patterns("__pycache__"))
        (tree / "shell/core").mkdir(parents=True)
        shutil.copy(ROOT / "shell/core/sway_reload.py", tree / "shell/core/sway_reload.py")
        # -I, as the installer does, also ignores PYTHONDONTWRITEBYTECODE.
        subprocess.run(  # noqa: S603 - this interpreter and a copy of the helper under test
            [sys.executable, "-I", str(tree / "shell/core/sway_reload.py")],
            env={**os.environ, "SWAYSOCK": ""}, capture_output=True, timeout=30, check=True,
        )
        self.assertEqual(list(tree.rglob("__pycache__")), [])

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
            if key.startswith("sway."):
                with self.subTest(key=key):
                    self.assertIn(f'"{key}"', writer)

    def test_a_failed_reload_does_not_claim_that_the_configuration_is_valid(self):
        # It may not have been validated: Sway could not start to check it.
        for language, claim in (("es", "válid"), ("en", "valid")):
            messages = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            with self.subTest(language=language):
                self.assertNotIn(claim, messages["sway.reload_failed"].casefold())

    def test_every_reason_is_translated(self):
        for language in ("es", "en"):
            messages = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            with self.subTest(language=language):
                self.assertFalse({*KEYS, "sway.busy"} - messages.keys())


if __name__ == "__main__":
    unittest.main()
