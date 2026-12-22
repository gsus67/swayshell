"""Installed user units follow the installed checkout without overwriting the user's edits."""

import hashlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))
from swayshell import units  # noqa: E402
from swayshell.config import ConfigError  # noqa: E402
from swayshell.i18n import using_language  # noqa: E402

AGENT = "swayshell-polkit.service"
MAIN = units.MAIN_UNIT
OLD = {name: f"[Service]\n# shipped before: {name}\n".encode() for name in units.UNITS}
NEW = {name: f"[Service]\n# current: {name}\n".encode() for name in units.UNITS}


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
        self.failing = None
        self.enterContext(patch("subprocess.run", side_effect=self.systemctl))

    def systemctl(self, args, **options):
        self.assertEqual(args[:2], ["/usr/bin/systemctl", "--user"])
        self.calls.append(" ".join(args[2:]))
        code = 1 if self.calls[-1] == self.failing else 0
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

    def installed(self):
        return {name: (self.unit_dir / name).read_bytes() for name in units.UNITS}

    def test_outdated_units_are_replaced_reloaded_and_the_agent_restarted(self):
        self.run_refresh()
        self.assertEqual(self.installed(), NEW)
        self.assertEqual(self.calls, ["daemon-reload", f"try-restart {AGENT}"])
        for name in units.UNITS:
            self.assertEqual((self.unit_dir / name).stat().st_mode & 0o777, 0o644)
            self.assertIn(f"User unit updated: {name}", self.output)
        self.assertEqual(sorted(path.name for path in self.unit_dir.iterdir()), sorted(units.UNITS))

    def test_current_units_only_reload_systemd(self):
        for name in units.UNITS:
            (self.unit_dir / name).write_bytes(NEW[name])
        self.run_refresh()
        self.assertEqual(self.calls, ["daemon-reload"])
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

    def test_missing_units_are_not_installed(self):
        (self.unit_dir / AGENT).unlink()
        self.run_refresh()
        self.assertFalse((self.unit_dir / AGENT).exists())
        self.assertEqual(self.calls, ["daemon-reload"])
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
        undo = ["daemon-reload", f"reset-failed {AGENT}", f"try-restart {AGENT}"]
        for failure in (ConfigError("restart failed"), KeyboardInterrupt()):
            with self.subTest(failure=failure):
                self.calls.clear()
                with self.assertRaises(type(failure)):
                    self.run_refresh(failure)
                self.assertEqual(self.installed(), OLD)
                self.assertEqual(self.calls, ["daemon-reload", f"try-restart {AGENT}", *undo])
                self.assertNotIn("User unit updated", self.output)

    def test_systemctl_failure_is_reported_without_control_characters_and_undone(self):
        for self.failing in ("daemon-reload", f"try-restart {AGENT}"):
            with self.subTest(failing=self.failing):
                with self.assertRaises(ConfigError) as caught:
                    self.run_refresh()
                self.assertEqual(str(caught.exception), f"systemctl --user {self.failing} failed. no bus")
                self.assertEqual(self.installed(), OLD)
                # The undo cannot run the failing step either; it says so and keeps the first error.
                self.assertIn(self.failing, self.errors)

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

    def test_every_committed_version_is_listed_as_shipped(self):
        if not Path("/usr/bin/git").is_file():
            self.skipTest("Git is required")

        def git(*args):
            return subprocess.run(  # noqa: S603 - absolute Git, fixed arguments on this checkout
                ["/usr/bin/git", "-C", str(ROOT), *args], capture_output=True, check=False)

        for name in units.UNITS:
            # A shallow clone only sees part of the history; what it sees must still be listed.
            for commit in git("log", "--format=%H", "--", f"systemd/{name}").stdout.decode().split():
                blob = git("show", f"{commit}:systemd/{name}")
                if not blob.returncode:
                    with self.subTest(name=name, commit=commit):
                        self.assertIn(hashlib.sha256(blob.stdout).hexdigest(), units.SHIPPED[name])


if __name__ == "__main__":
    unittest.main()
