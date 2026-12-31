"""Installed user units follow the installed checkout without overwriting the user's edits."""

import hashlib
import io
import os
import shlex
import signal
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout, suppress
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

sys.path.insert(0, str(ROOT / "lib"))
from swayshell import shell_update, units
from swayshell.config import ConfigError
from swayshell.i18n import using_language

AGENT = "swayshell-polkit.service"
MAIN = units.MAIN_UNIT
OLD = {name: f"[Service]\n# shipped before: {name}\n".encode() for name in units.UNITS}
NEW = {name: f"[Service]\n# current: {name}\n".encode() for name in units.UNITS}
# A version published after the running process was started: its hash is not in SHIPPED.
LATER = {name: f"[Service]\n# later: {name}\n".encode() for name in units.UNITS}
SIGNALS = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)


class UnitTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.checkout = self.root / "checkout"
        (self.checkout / "systemd").mkdir(parents=True)
        config = self.root / "config"
        self.unit_dir = config / "systemd/user"
        self.unit_dir.mkdir(parents=True)
        (config / "swayshell").mkdir()
        self.app = config / "swayshell/app"
        self.app.symlink_to(self.checkout)
        for name in units.UNITS:
            (self.checkout / "systemd" / name).write_bytes(NEW[name])
            (self.unit_dir / name).write_bytes(OLD[name])
            (self.unit_dir / name).chmod(0o644)
        shipped = {name: frozenset(hashlib.sha256(data).hexdigest() for data in (OLD[name], NEW[name]))
                   for name in units.UNITS}
        self.enterContext(patch.dict(os.environ, {"XDG_CONFIG_HOME": str(config)}))
        self.enterContext(patch.object(units, "SHIPPED", shipped))
        self.enterContext(patch("shutil.which", return_value="/usr/bin/systemctl"))
        self.enterContext(using_language("en"))
        self.calls = []
        self.timeouts = []
        self.failing = None
        self.on_call = None
        self.enterContext(patch("subprocess.run", side_effect=self.systemctl))

    def systemctl(self, args, **options):
        self.assertEqual(args[:2], ["/usr/bin/systemctl", "--user"])
        self.calls.append(" ".join(args[2:]))
        self.timeouts.append(options["timeout"])
        if self.on_call:
            self.on_call(self.calls[-1])
        failing = self.failing if isinstance(self.failing, tuple) else (self.failing,)
        code = 1 if self.calls[-1] in failing else 0
        return subprocess.CompletedProcess(args, code, stdout="", stderr="no bus\x1b" if code else "")

    def run_refresh(self, failure=None):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            try:
                with units.refreshed(self.checkout):
                    if failure:
                        raise failure
            finally:
                self.output, self.errors = output.getvalue(), errors.getvalue()

    def run_restore(self, abandoned):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            try:
                units.restore(self.checkout, abandoned)
            finally:
                self.output, self.errors = output.getvalue(), errors.getvalue()

    def abandon(self):
        """Leave the units of a later version installed, as a failed update does."""
        for name in units.UNITS:
            (self.unit_dir / name).write_bytes(LATER[name])
        return {name: hashlib.sha256(data).hexdigest() for name, data in LATER.items()}

    def installed(self):
        return {name: (self.unit_dir / name).read_bytes() for name in units.UNITS}

    def test_the_undo_waits_for_the_main_unit_as_long_as_a_restart(self):
        # A main unit that was running is restarted; one that was not gets try-restart.
        for verb, failing in (("restart", None), ("try-restart", f"is-active --quiet {MAIN}")):
            with self.subTest(verb=verb):
                for name in units.UNITS:
                    (self.unit_dir / name).write_bytes(OLD[name])
                self.calls.clear()
                self.timeouts.clear()
                self.failing = failing
                with self.assertRaises(ConfigError):
                    self.run_refresh(ConfigError("restart failed"))
                for call, timeout in zip(self.calls, self.timeouts, strict=True):
                    with self.subTest(call=call):
                        slow = call == f"{verb} {MAIN}"
                        self.assertEqual(timeout, units.RESTART_TIMEOUT if slow else units.SYSTEMCTL_TIMEOUT)
                self.assertIn(f"{verb} {MAIN}", self.calls)

    def test_outdated_units_are_replaced_reloaded_and_the_agent_restarted(self):
        self.run_refresh()
        self.assertEqual(self.installed(), NEW)
        self.assertEqual(self.calls, [f"is-active --quiet {AGENT}", f"is-active --quiet {MAIN}", "daemon-reload",
                                      f"try-restart {AGENT}"])
        for name in units.UNITS:
            self.assertEqual((self.unit_dir / name).stat().st_mode & 0o777, 0o644)
            self.assertIn(f"User unit updated: {name}", self.output)
        self.assertEqual(sorted(path.name for path in self.unit_dir.iterdir()), sorted(units.UNITS))

    def test_current_units_reload_systemd_and_restart_the_owned_agent(self):
        for name in units.UNITS:
            (self.unit_dir / name).write_bytes(NEW[name])
        self.run_refresh()
        # The agent runs code of the checkout: it restarts although its unit did not change.
        self.assertEqual(self.calls, ["daemon-reload", f"try-restart {AGENT}"])
        self.assertEqual(self.output + self.errors, "")

    def test_user_edits_and_symlinks_are_kept_and_reported(self):
        edited = OLD[MAIN] + b"Environment=MINE=1\n"
        (self.unit_dir / MAIN).write_bytes(edited)
        (self.unit_dir / AGENT).unlink()
        (self.unit_dir / AGENT).symlink_to("/dev/null")
        self.run_refresh()
        self.assertEqual((self.unit_dir / MAIN).read_bytes(), edited)
        self.assertEqual(os.readlink(self.unit_dir / AGENT), "/dev/null")
        self.assertEqual(self.calls, ["daemon-reload"])
        for name in units.UNITS:
            self.assertIn(f"Left {self.unit_dir / name} unchanged", self.errors)
        self.assertIn(f"{self.unit_dir / AGENT} unchanged: it is a link or a masked unit", self.errors)
        self.assertIn(f"{self.unit_dir / MAIN} unchanged: its content is not", self.errors)

    def test_an_empty_unit_is_masked_and_kept(self):
        (self.unit_dir / AGENT).write_bytes(b"")
        self.run_refresh()
        self.assertEqual((self.unit_dir / AGENT).read_bytes(), b"")
        self.assertIn(f"{self.unit_dir / AGENT} unchanged: it is a link or a masked unit", self.errors)
        self.assertEqual(self.calls, [f"is-active --quiet {MAIN}", "daemon-reload"])

    def test_an_edited_or_linked_agent_is_kept_and_restarted(self):
        edited = OLD[AGENT] + b"Environment=MINE=1\n"
        (self.unit_dir / AGENT).write_bytes(edited)
        for linked in (False, True):
            with self.subTest(linked=linked):
                if linked:
                    (self.root / "mine.service").write_bytes(edited)
                    (self.unit_dir / AGENT).unlink()
                    (self.unit_dir / AGENT).symlink_to(self.root / "mine.service")
                (self.unit_dir / MAIN).write_bytes(OLD[MAIN])
                self.calls.clear()
                self.run_refresh()
                self.assertEqual((self.unit_dir / AGENT).read_bytes(), edited)
                self.assertEqual(self.calls, [f"is-active --quiet {MAIN}", "daemon-reload", f"try-restart {AGENT}"])

    def test_missing_units_are_not_installed(self):
        (self.unit_dir / AGENT).unlink()
        self.run_refresh()
        self.assertFalse((self.unit_dir / AGENT).exists())
        self.assertEqual(self.calls, [f"is-active --quiet {MAIN}", "daemon-reload"])
        (self.unit_dir / MAIN).unlink()
        self.calls.clear()
        self.run_refresh()
        self.assertEqual((list(self.unit_dir.iterdir()), self.calls), ([], []))

    def test_another_checkout_leaves_the_installed_units_alone(self):
        for target in (self.root, None):
            with self.subTest(target=target):
                self.app.unlink()
                if target:
                    self.app.symlink_to(target)
                self.run_refresh()
                self.assertEqual((self.installed(), self.calls), (OLD, []))
                if not target:
                    self.app.symlink_to(self.checkout)

    def test_a_failure_puts_the_previous_units_back(self):
        do = [f"is-active --quiet {AGENT}", f"is-active --quiet {MAIN}", "daemon-reload", f"try-restart {AGENT}"]
        undo = ["daemon-reload", f"reset-failed {AGENT}", f"restart {AGENT}",
                f"reset-failed {MAIN}", f"restart {MAIN}"]
        for failure in (ConfigError("restart failed"), KeyboardInterrupt()):
            with self.subTest(failure=failure):
                self.calls.clear()
                with self.assertRaises(type(failure)):
                    self.run_refresh(failure)
                self.assertEqual(self.installed(), OLD)
                self.assertEqual(self.calls, do + undo)
                self.assertNotIn("User unit updated", self.output)

    def test_systemctl_failure_is_reported_without_control_characters_and_undone(self):
        for self.failing in ("daemon-reload", f"try-restart {AGENT}"):
            with self.subTest(failing=self.failing):
                ran = []
                with (self.assertRaises(ConfigError) as caught, redirect_stderr(io.StringIO()),
                      units.refreshed(self.checkout)):
                    ran.append(True)
                # The caller still restarts the main unit; the failure is reported after that.
                self.assertEqual(ran, [True])
                self.assertEqual(str(caught.exception), f"systemctl --user {self.failing} failed. no bus")
                self.assertEqual(self.installed(), OLD)

    def test_a_failing_undo_is_reported_and_keeps_the_first_error(self):
        self.failing = ("daemon-reload", f"restart {AGENT}")
        with self.assertRaisesRegex(ConfigError, "restart failed"):
            self.run_refresh(ConfigError("restart failed"))
        # Both the step before the block and the undo say what failed.
        self.assertEqual(self.errors.count("systemctl --user daemon-reload failed. no bus"), 2)
        self.assertIn(f"systemctl --user restart {AGENT} failed. no bus", self.errors)
        # A failed reload of the undo does not leave the agent stopped.
        self.assertEqual(self.calls[-5:], ["daemon-reload", f"reset-failed {AGENT}", f"restart {AGENT}",
                                           f"reset-failed {MAIN}", f"restart {MAIN}"])
        self.assertEqual(self.installed(), OLD)

    def test_an_interrupted_systemctl_step_does_not_go_on_to_the_main_unit(self):
        class Interrupted(ConfigError):
            pass

        for step in (f"is-active --quiet {AGENT}", f"is-active --quiet {MAIN}", "daemon-reload",
                     f"try-restart {AGENT}"):
            with self.subTest(step=step):
                pending = [step]

                def interrupt(call, *, pending=pending):
                    if call in pending:
                        pending.remove(call)
                        raise Interrupted("signal")

                self.on_call = interrupt
                ran = []
                with (self.assertRaises(Interrupted), redirect_stderr(io.StringIO()),
                      units.refreshed(self.checkout)):
                    ran.append(True)
                self.assertEqual((ran, self.installed()), ([], OLD))

    def test_an_agent_that_was_running_runs_again_after_the_undo(self):
        for before in ("active", "inactive"):
            with self.subTest(before=before):
                state = [before]

                def systemd(args, *, state=state, **options):
                    action = args[2]
                    if args[-1] == MAIN:
                        return subprocess.CompletedProcess(args, 0, "", "")
                    if action == "is-active":
                        return subprocess.CompletedProcess(args, 0 if state[0] == "active" else 3, "", "")
                    if action == "reset-failed":
                        state[0] = "inactive"
                    elif action == "restart" or (action == "try-restart" and state[0] == "active"):
                        # The new agent hits the start limit; the previous one starts.
                        new = (self.unit_dir / AGENT).read_bytes() == NEW[AGENT]
                        state[0] = "failed" if new else "active"
                    return subprocess.CompletedProcess(args, 0, "", "")

                with patch("subprocess.run", side_effect=systemd), self.assertRaises(ConfigError):
                    self.run_refresh(ConfigError("restart failed"))
                self.assertEqual(state[0], before)

    def fake_units(self, states):
        """A systemd where the new version of the units named in states["broken"] fails to start."""
        def systemd(args, **options):
            action, name, code = args[2], args[-1], 0
            if action == "is-active":
                code = 0 if states[name] == "active" else 3
            elif action == "is-failed":
                code = 0 if states[name] == "failed" else 1
            elif action == "reset-failed":
                states[name] = "inactive" if states[name] == "failed" else states[name]
            elif action == "restart" or (action == "try-restart" and states[name] == "active"):
                states["ran"][name] = (self.unit_dir / name).read_bytes()
                broken = name in states["broken"] and states["ran"][name] == NEW[name]
                states[name] = "failed" if broken else "active"
                code = 1 if broken else 0
            return subprocess.CompletedProcess(args, code, "", "")

        return patch("subprocess.run", side_effect=systemd)

    def test_a_shell_that_was_running_runs_the_previous_unit_after_the_undo(self):
        # The new unit fails to start, or it starts and something else fails: either way it goes back.
        for before, broken, after in (("active", (MAIN,), "active"), ("active", (), "active"),
                                      ("inactive", (), "inactive")):
            with self.subTest(before=before, broken=broken):
                for name in units.UNITS:
                    (self.unit_dir / name).write_bytes(OLD[name])
                states = {AGENT: "active", MAIN: before, "broken": broken, "ran": {}}
                with self.fake_units(states), redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()), \
                        self.assertRaisesRegex(ConfigError, "restart failed"), units.refreshed(self.checkout):
                    if before == "active":
                        # What the caller does, which fails with a broken unit.
                        with suppress(ConfigError):
                            units.systemctl("restart", MAIN)
                    raise ConfigError("restart failed")
                self.assertEqual(states[MAIN], after)
                if before == "active":
                    self.assertEqual(states["ran"][MAIN], OLD[MAIN])
                self.assertEqual(self.installed(), OLD)

    def test_restore_starts_a_failed_agent_and_leaves_a_stopped_one_alone(self):
        for before, after in (("failed", "active"), ("active", "active"), ("inactive", "inactive")):
            with self.subTest(before=before):
                abandoned = self.abandon()
                states = {AGENT: before, MAIN: "failed", "broken": (), "ran": {}}
                with self.fake_units(states):
                    self.run_restore(abandoned)
                self.assertEqual(states[AGENT], after)

    def test_the_undo_keeps_the_mode_the_unit_had_before_it_was_replaced(self):
        with self.assertRaises(ConfigError), redirect_stderr(io.StringIO()), units.refreshed(self.checkout):
            (self.unit_dir / MAIN).chmod(0o600)
            raise ConfigError("restart failed")
        self.assertEqual((self.unit_dir / MAIN).stat().st_mode & 0o777, 0o644)

    def test_a_linked_unit_of_the_checkout_is_not_installed(self):
        # source_hashes() skips it, so a later restore could not tell it from an edit of the user.
        other = self.root / "other.service"
        other.write_bytes(NEW[AGENT])
        source = self.checkout / "systemd" / AGENT
        source.unlink()
        source.symlink_to(other)
        self.run_refresh()
        self.assertEqual(self.installed(), {AGENT: OLD[AGENT], MAIN: NEW[MAIN]})

    def test_a_signal_while_the_undo_guard_goes_up_does_not_skip_the_undo(self):
        class Interrupted(ConfigError):
            pass

        for interruption in (Interrupted, KeyboardInterrupt):
            with self.subTest(interruption=interruption):
                def interrupted(signum, frame, interruption=interruption):
                    # As the CLI does: the first signal stops any other.
                    for each in SIGNALS:
                        signal.signal(each, signal.SIG_IGN)
                    raise interruption

                previous = {signum: signal.signal(signum, interrupted) for signum in SIGNALS}
                install, sent = signal.signal, []

                def signalled(signum, handler, *, sent=sent, install=install):
                    if handler is signal.SIG_IGN and not sent:
                        sent.append(True)
                        os.kill(os.getpid(), signal.SIGTERM)
                    return install(signum, handler)

                try:
                    with patch.object(units.signal, "signal", side_effect=signalled), \
                            self.assertRaisesRegex(ConfigError, "restart failed"):
                        self.run_refresh(ConfigError("restart failed"))
                    self.assertEqual((sent, self.installed()), ([True], OLD))
                finally:
                    for signum, handler in previous.items():
                        signal.signal(signum, handler)

    def test_an_interruption_right_after_a_replacement_is_undone(self):
        replace = units.replace

        def interrupted(path, data, mode):
            replace(path, data, mode)
            if path.name == MAIN and data == NEW[MAIN]:
                raise KeyboardInterrupt

        with patch.object(units, "replace", side_effect=interrupted), self.assertRaises(KeyboardInterrupt):
            self.run_refresh()
        self.assertEqual(self.installed(), OLD)

    def test_more_signals_do_not_cut_the_undo_short(self):
        received = []

        def unexpected(signum, frame):
            received.append(signum)
            raise AssertionError(f"Unprotected signal {signum}")

        def signals(call):
            # Only during the undo, which starts with the second reload.
            if self.calls.count("daemon-reload") > 1:
                for signum in SIGNALS:
                    os.kill(os.getpid(), signum)

        previous = {signum: signal.signal(signum, unexpected) for signum in SIGNALS}
        try:
            self.on_call = signals
            with self.assertRaisesRegex(ConfigError, "restart failed"):
                self.run_refresh(ConfigError("restart failed"))
            self.assertEqual(received, [])
            self.assertEqual(self.installed(), OLD)
            self.assertEqual(self.calls[-1], f"restart {MAIN}")
            for signum in SIGNALS:
                self.assertIs(signal.getsignal(signum), unexpected)
        finally:
            for signum, handler in previous.items():
                signal.signal(signum, handler)

    def test_restore_recognises_the_units_of_the_abandoned_version(self):
        abandoned = self.abandon()
        self.run_refresh()
        self.assertEqual(self.installed(), LATER)
        self.calls.clear()
        self.run_restore(abandoned)
        self.assertEqual(self.installed(), NEW)
        # The main unit too: its start limit could refuse the restart that follows.
        self.assertEqual(self.calls, ["daemon-reload", f"is-active --quiet {AGENT}", f"reset-failed {AGENT}",
                                      f"restart {AGENT}", f"reset-failed {MAIN}"])
        for name in units.UNITS:
            self.assertIn(f"User unit updated: {name}", self.output)

    def test_restore_leaves_the_kept_warning_to_a_checkout_that_repeats_it(self):
        edited = OLD[MAIN] + b"Environment=MINE=1\n"
        (self.unit_dir / MAIN).write_bytes(edited)
        self.run_restore({})
        self.assertIn(f"Left {self.unit_dir / MAIN} unchanged", self.errors)
        (self.checkout / "lib/swayshell").mkdir(parents=True)
        (self.checkout / "lib/swayshell/units.py").touch()
        self.run_restore({})
        self.assertEqual(self.errors, "")
        self.run_refresh()
        self.assertEqual(self.errors.count(f"Left {self.unit_dir / MAIN} unchanged"), 1)

    def test_a_systemctl_failure_while_restoring_keeps_the_restored_units(self):
        for self.failing in ("daemon-reload", f"restart {AGENT}",
                             ("daemon-reload", f"restart {AGENT}")):
            with self.subTest(failing=self.failing):
                abandoned = self.abandon()
                self.calls.clear()
                with self.assertRaises(ConfigError) as caught:
                    self.run_restore(abandoned)
                self.assertEqual(self.installed(), NEW)
                # Every step is still tried and each failure reaches the message.
                self.assertEqual(self.calls, ["daemon-reload", f"is-active --quiet {AGENT}",
                                              f"reset-failed {AGENT}", f"restart {AGENT}", f"reset-failed {MAIN}"])
                for call in self.failing if isinstance(self.failing, tuple) else (self.failing,):
                    self.assertIn(f"systemctl --user {call} failed.", str(caught.exception))

    def test_a_write_failure_while_restoring_still_restores_the_other_units(self):
        abandoned = self.abandon()
        replace = units.replace

        def fail_agent(path, data, mode):
            if path.name == AGENT:
                raise PermissionError(path)
            replace(path, data, mode)

        with patch.object(units, "replace", side_effect=fail_agent), \
                self.assertRaisesRegex(ConfigError, "Could not update the user units"):
            self.run_restore(abandoned)
        self.assertEqual(self.installed(), {AGENT: LATER[AGENT], MAIN: NEW[MAIN]})
        self.assertEqual(self.calls[0], "daemon-reload")
        self.assertIn(f"User unit updated: {MAIN}", self.output)
        self.assertNotIn(f"User unit updated: {AGENT}", self.output)

    def test_the_hashes_of_a_checkout_skip_missing_and_linked_units(self):
        (self.checkout / "systemd" / AGENT).unlink()
        self.assertEqual(units.source_hashes(self.checkout), {MAIN: hashlib.sha256(NEW[MAIN]).hexdigest()})
        (self.checkout / "systemd" / AGENT).symlink_to(MAIN)
        self.assertEqual(list(units.source_hashes(self.checkout)), [MAIN])

    def test_the_updater_waits_longer_than_the_slowest_restart(self):
        with self.assertRaises(ConfigError):
            self.run_refresh(ConfigError("restart failed"))
        slowest = sum(self.timeouts) + units.RESTART_TIMEOUT
        self.assertEqual(slowest, units.RESTART_BUDGET)
        cli = (self.checkout / "swayshellctl").resolve()
        cli.write_text("#!/usr/bin/python3\n")
        cli.chmod(0o700)
        with patch.object(shell_update.subprocess, "run",
                          return_value=subprocess.CompletedProcess([], 0)) as run:
            shell_update.run_cli(cli, [str(cli), "restart"], "error")
            self.assertGreater(run.call_args.kwargs["timeout"], slowest)
            shell_update.run_cli(cli, [str(cli), "apply"], "error")
            self.assertEqual(run.call_args.kwargs["timeout"], 120)

    def test_a_write_failure_still_runs_the_block_before_it_is_reported(self):
        replace = units.replace
        forward = ["daemon-reload", f"try-restart {AGENT}"]
        undo = ["daemon-reload", f"reset-failed {AGENT}", f"restart {AGENT}"]
        # The agent goes first: when it fails nothing was replaced and there is nothing to undo.
        for failing, calls in ((AGENT, forward), (MAIN, [f"is-active --quiet {AGENT}", *forward, *undo])):
            with self.subTest(failing=failing):
                def fail(path, data, mode, failing=failing):
                    if path.name == failing and data == NEW[failing]:
                        raise OSError("no space left")
                    replace(path, data, mode)

                ran = []
                self.calls.clear()
                with (patch.object(units, "replace", side_effect=fail), redirect_stdout(io.StringIO()),
                      self.assertRaisesRegex(ConfigError, "Could not update the user units"),
                      units.refreshed(self.checkout)):
                    ran.append(list(self.calls))
                # The caller restarts the main unit after the reload and the agent.
                self.assertEqual(ran, [calls[:calls.index(f"try-restart {AGENT}") + 1]])
                self.assertEqual(self.calls, calls)
                self.assertEqual(self.installed(), OLD)

    def test_a_write_failure_is_reported_even_if_the_block_fails_too(self):
        with patch.object(units, "replace", side_effect=OSError("read-only")), \
                self.assertRaisesRegex(ConfigError, "restart failed"):
            self.run_refresh(ConfigError("restart failed"))
        self.assertIn("Could not update the user units", self.errors)

    def test_write_failure_undoes_what_was_already_replaced(self):
        replace = units.replace

        def fail_main(path, data, mode):
            if path.name == MAIN and data == NEW[MAIN]:
                raise PermissionError(path)
            replace(path, data, mode)

        with patch.object(units, "replace", side_effect=fail_main), self.assertRaises(ConfigError):
            self.run_refresh()
        self.assertEqual(self.installed(), OLD)


class ShippedUnitTests(unittest.TestCase):
    def test_the_current_units_are_listed_as_shipped(self):
        # A changed unit needs its hash added, or installs could not tell it from a user edit.
        self.assertEqual({path.name for path in (ROOT / "systemd").iterdir()}, set(units.UNITS))
        for name in units.UNITS:
            with self.subTest(name=name):
                self.assertTrue(units.shipped(name, ROOT / "systemd" / name))

    def test_the_agent_does_not_run_code_through_the_app_link(self):
        # The shell can replace that link from inside its sandbox, and the agent runs outside it.
        lines = (ROOT / "systemd" / AGENT).read_text(encoding="utf-8").splitlines()
        settings = [line for line in lines if not line.startswith("#")]
        self.assertFalse([line for line in settings if "%E/swayshell/app" in line])
        command = next(line for line in settings if line.startswith("ExecStart=")).partition("=")[2]
        words = shlex.split(command)
        self.assertEqual(words[:3], ["/usr/bin/python3", "-I", "-c"])
        self.assertEqual(words[4:], ["%h/.local/bin/swayshellctl"])
        with tempfile.TemporaryDirectory() as temporary:
            checkout = Path(temporary).resolve() / "with space"
            link = Path(temporary) / "swayshellctl"
            link.symlink_to(checkout / "bin/swayshellctl")
            with patch.object(os, "execv") as execv, patch.object(sys, "argv", ["-c", str(link)]):
                exec(words[3], {})  # noqa: S102 - the fixed program of the project's own unit
        execv.assert_called_once_with("/usr/bin/quickshell", [
            "/usr/bin/quickshell", "--no-color", "-p", str(checkout / "shell/polkit.qml")])

    def test_the_modules_folder_exists_before_the_shell_is_confined(self):
        # systemd skips a `-` path that does not exist: without the folder, modules are not read-only.
        lines = (ROOT / "systemd" / units.MAIN_UNIT).read_text(encoding="utf-8").splitlines()
        create = "ExecStartPre=-/usr/bin/mkdir -p -- %E/swayshell/modules"
        self.assertIn(create, lines)
        self.assertIn("ReadOnlyPaths=-%E/swayshell/app -%E/swayshell/modules", lines)
        self.assertLess(lines.index(create),
                        next(number for number, line in enumerate(lines) if line.startswith("ExecStart=")))

    def test_both_units_start_after_the_desktop_portal(self):
        # Qt registers with the portal at start-up; if the portal is still activating on D-Bus the
        # registration fails with "Connection already associated with an application ID" (#522).
        for name in units.UNITS:
            with self.subTest(name=name):
                section = (ROOT / "systemd" / name).read_text(encoding="utf-8").split("[Service]")[0]
                lines = [line.strip() for line in section.splitlines()]
                self.assertIn("[Unit]", lines)
                for key in ("Wants", "After"):
                    values = [word for line in lines if line.startswith(f"{key}=")
                              for word in line.partition("=")[2].split()]
                    self.assertIn("xdg-desktop-portal.service", values)

    def test_every_committed_version_is_listed_as_shipped(self):
        if not Path("/usr/bin/git").is_file():
            self.skipTest("Git is required")

        def git(*args):
            return subprocess.run(  # noqa: S603 - absolute Git, fixed arguments on this checkout
                ["/usr/bin/git", "-C", str(ROOT), *args], capture_output=True, check=False, timeout=60)

        for name in (*units.UNITS, units.LEGACY_UNIT):
            # A shallow clone only sees part of the history; what it sees must still be listed.
            for commit in git("log", "--format=%H", "--", f"systemd/{name}").stdout.decode().split():
                blob = git("show", f"{commit}:systemd/{name}")
                if not blob.returncode:
                    with self.subTest(name=name, commit=commit):
                        self.assertIn(hashlib.sha256(blob.stdout).hexdigest(), units.SHIPPED[name])


if __name__ == "__main__":
    unittest.main()
