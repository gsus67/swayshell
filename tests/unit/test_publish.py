import os
from pathlib import Path
import runpy
import signal
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch

CLI = runpy.run_path(str(Path(__file__).resolve().parents[2] / "bin/sway-barctl"))
from swaybar.config import ConfigError, atomic_json, load_json

publish = CLI["publish"]
GLOBALS = publish.__globals__


class PublishTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.state = self.root / "resolved.json"
        self.config = self.root / "config.json"
        atomic_json(self.state, {"revision": "old", "modules": {"custom": {}}})
        atomic_json(self.config, {"version": 1})

    def apply(self):
        publish(self.state, {"version": 1}, self.config,
                {"version": 1, "theme": "new"}, "/usr/bin/qs")

    def test_unresponsive_ipc_with_sway_socket_never_publishes(self):
        with patch.dict(os.environ, {"SWAYSOCK": "/absent/socket"}), \
                patch.dict(GLOBALS, revision=lambda *args: None):
            with self.assertRaises(ConfigError):
                self.apply()
        self.assertEqual(load_json(self.state)["revision"], "old")
        self.assertEqual(load_json(self.config), {"version": 1})

    def test_active_service_without_ipc_never_publishes(self):
        with patch.dict(os.environ, {}, clear=True), \
                patch.dict(GLOBALS, revision=lambda *args: None, service_active=lambda: True):
            with self.assertRaises(ConfigError):
                self.apply()
        self.assertEqual(load_json(self.state)["revision"], "old")

    def test_offline_write_failure_preserves_previous_runtime(self):
        def failing_write(path, data):
            if path == self.state:
                raise OSError("state unavailable")
            atomic_json(path, data)

        before = self.state.read_bytes()
        with patch.dict(os.environ, {}, clear=True), patch.dict(
            GLOBALS, revision=lambda *args: None, service_active=lambda: False,
            atomic_json=failing_write,
        ):
            with self.assertRaises(OSError):
                self.apply()
        self.assertEqual(self.state.read_bytes(), before)
        self.assertEqual(load_json(self.config), {"version": 1})

    def test_failed_state_restore_still_restores_config(self):
        def failed_restore(path, previous):
            if path == self.state:
                raise OSError("restore failed")
            CLI["restore"](path, previous)

        def timeout(*args):
            raise ConfigError("timeout")

        with patch.dict(GLOBALS, revision=lambda *args: "old", restore=failed_restore,
                        wait_for_revision=timeout):
            with self.assertRaises(ConfigError):
                self.apply()
        self.assertEqual(load_json(self.config), {"version": 1})

    def test_timeout_restores_exact_bytes_and_confirms_old_revision(self):
        original = b'{ "revision": "old", "modules": {"custom": {}} }\n'
        self.state.write_bytes(original)
        expected = []

        def confirm(executable, revision):
            expected.append(revision)
            if revision != "old":
                raise ConfigError("timeout")

        with patch.dict(GLOBALS, revision=lambda *args: "old", wait_for_revision=confirm):
            with self.assertRaises(ConfigError):
                self.apply()
        self.assertEqual(self.state.read_bytes(), original)
        self.assertEqual(load_json(self.config), {"version": 1})
        self.assertEqual(expected[-1], "old")

    def test_signals_restore_both_files_and_signal_handlers(self):
        for signum in (signal.SIGTERM, signal.SIGHUP):
            old_handler = signal.getsignal(signum)

            def interrupt(*args):
                os.kill(os.getpid(), signum)

            # A harmless baseline handler lets the old implementation fail safely.
            def baseline(*args):
                raise RuntimeError("signal not handled by publish")

            signal.signal(signum, baseline)
            try:
                with self.subTest(signal=signum), patch.dict(
                    GLOBALS, revision=lambda *args: "old", wait_for_revision=interrupt,
                ):
                    with self.assertRaises(ConfigError):
                        self.apply()
                    self.assertEqual(load_json(self.state)["revision"], "old")
                    self.assertEqual(load_json(self.config), {"version": 1})
                    self.assertIs(signal.getsignal(signum), baseline)
            finally:
                signal.signal(signum, old_handler)

    def test_ipc_path_preserves_installed_symlink(self):
        app = self.root / "sway-bar" / "app"
        app.parent.mkdir()
        app.symlink_to(CLI["ROOT"], target_is_directory=True)
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root), "SWAYSOCK": "socket"}), \
                patch.dict(GLOBALS, subprocess=unittest.mock.Mock()):
            GLOBALS["subprocess"].run.return_value.returncode = 0
            GLOBALS["subprocess"].run.return_value.stdout = "old"
            CLI["revision"]("/usr/bin/qs", 0.5)
            argv = GLOBALS["subprocess"].run.call_args.args[0]
            self.assertEqual(argv[3], str(app / "shell/shell.qml"))

    def test_failure_after_replace_restores_state_and_config(self):
        def write_then_fail(path, data):
            atomic_json(path, data)
            if path == self.state:
                raise OSError("directory sync failed after replace")

        with patch.dict(os.environ, {}, clear=True), patch.dict(
            GLOBALS, revision=lambda *args: None, service_active=lambda: False,
            atomic_json=write_then_fail,
        ):
            with self.assertRaises(OSError):
                self.apply()
        self.assertEqual(load_json(self.state)["revision"], "old")
        self.assertEqual(load_json(self.config), {"version": 1})

    def test_rollback_preserves_config_symlink(self):
        target = self.root / "dotfile.json"
        self.config.replace(target)
        self.config.symlink_to(target.name)

        def timeout(*args):
            raise ConfigError("timeout")

        with patch.dict(GLOBALS, revision=lambda *args: "old", wait_for_revision=timeout):
            with self.assertRaises(ConfigError):
                self.apply()
        self.assertTrue(self.config.is_symlink())
        self.assertEqual(load_json(target), {"version": 1})

    def test_invalid_previous_runtime_is_restored_without_regenerating_defaults(self):
        self.state.write_bytes(b"invalid previous state\n")

        def timeout(*args):
            raise ConfigError("timeout")

        with patch.dict(GLOBALS, revision=lambda *args: "old", wait_for_revision=timeout):
            with self.assertRaises(ConfigError):
                self.apply()
        self.assertEqual(self.state.read_bytes(), b"invalid previous state\n")

    def test_missing_previous_files_are_removed_on_failure(self):
        self.state.unlink()
        self.config.unlink()

        def timeout(*args):
            raise ConfigError("timeout")

        with patch.dict(GLOBALS, revision=lambda *args: "old", wait_for_revision=timeout):
            with self.assertRaises(ConfigError):
                self.apply()
        self.assertFalse(self.state.exists())
        self.assertFalse(self.config.exists())

    def test_prepare_generates_only_missing_state_without_live_ipc(self):
        state_root = self.root / "state"
        env = {"XDG_STATE_HOME": str(state_root), "XDG_CONFIG_HOME": str(self.root / "config"),
               "SWAYSOCK": "session-present"}
        argv = ["sway-barctl", "apply", "--if-missing"]
        with patch.dict(os.environ, env, clear=True), patch.object(CLI["sys"], "argv", argv), \
                patch.dict(GLOBALS, service_active=lambda: False), redirect_stdout(StringIO()):
            self.assertEqual(CLI["main"](), 0)
            path = state_root / "sway-bar/resolved.json"
            runtime = load_json(path)
            self.assertEqual(set(runtime["modules"]), {"clock", "workspaces"})
            self.assertFalse((self.root / "config/sway-bar/config.json").exists())
            first = path.read_bytes()
            self.assertEqual(CLI["main"](), 0)
            self.assertEqual(path.read_bytes(), first)

    def test_apply_publishes_style_changes_and_rejects_unknown_style(self):
        env = {"XDG_STATE_HOME": str(self.root / "state"),
               "XDG_CONFIG_HOME": str(self.root / "config")}
        config = self.root / "config/sway-bar/config.json"
        state = self.root / "state/sway-bar/resolved.json"
        accepted = []

        def acknowledge(executable, revision):
            runtime = load_json(state)
            self.assertEqual(runtime["revision"], revision)
            accepted.append(runtime["bar"]["style"])

        with patch.dict(os.environ, env, clear=True), \
                patch.object(CLI["sys"], "argv", ["sway-barctl", "apply"]), \
                patch.dict(GLOBALS, revision=lambda *args: "running", wait_for_revision=acknowledge), \
                redirect_stdout(StringIO()):
            for style in ("islands", "flat", "islands"):
                atomic_json(config, {"bar": {"style": style}})
                self.assertEqual(CLI["main"](), 0)
                self.assertEqual(load_json(state)["bar"]["style"], style)
            previous = state.read_bytes()
            atomic_json(config, {"bar": {"style": "unknown"}})
            with self.assertRaisesRegex(ConfigError, r"bar\.style"):
                CLI["main"]()
            self.assertEqual(state.read_bytes(), previous)
        self.assertEqual(accepted, ["islands", "flat", "islands"])

    def test_prepare_cannot_bypass_active_service_health_check(self):
        self.state.unlink()
        with patch.dict(GLOBALS, service_active=lambda: True):
            with self.assertRaises(ConfigError):
                publish(self.state, {}, self.config, None, None, prepare=True)
        self.assertFalse(self.state.exists())
