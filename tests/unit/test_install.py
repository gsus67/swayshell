import json
import os
from pathlib import Path
import runpy
import shutil
import signal
import subprocess
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]


class InstallTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.config_home = self.home / "config"
        self.state_home = self.home / "state"
        self.env = {
            **os.environ,
            "HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.config_home),
            "XDG_STATE_HOME": str(self.state_home),
        }
        for key in ("SWAYSOCK", "WAYLAND_DISPLAY"):
            self.env.pop(key, None)
        self.tools = self.home / "bin"
        self.tools.mkdir()
        self.log = self.home / "systemctl.log"
        self.env["PATH"] = f'{self.tools}{os.pathsep}{os.defpath}'
        self.executable("quickshell", "exit 1\n")
        self.executable("sway", "exit 0\n")
        self.executable(
            "systemctl",
            'printf "%s\\n" "$*" >> "$HOME/systemctl.log"\n'
            'case "$2" in\n'
            '  is-active) [ -f "$HOME/active" ] && exit 0; exit 3 ;;\n'
            '  list-unit-files) [ "$#" = 4 ] || exit 1; '
            'if [ -f "$HOME/enabled" ]; then printf "swayshell.service enabled disabled\\n"; fi ;;\n'
            '  disable) if [ "$*" = "--user disable --now sway-bar.service" ] && '
            '[ -L "$XDG_CONFIG_HOME/systemd/user/sway-bar.service" ]; then exit 1; fi ;;\n'
            '  reset-failed) [ ! -f "$HOME/reset-fails" ] ;;\n'
            'esac\n',
        )
        self.sway_config = self.config_home / "sway/config"
        self.unit_dir = self.config_home / "systemd/user"
        self.config_dir = self.config_home / "swayshell"
        self.state_path = self.state_home / "swayshell/resolved.json"
        self.cli_link = self.home / ".local/bin/swayshellctl"

    def executable(self, name, script):
        path = self.tools / name
        path.write_text("#!/bin/sh\n" + script, encoding="utf-8")
        path.chmod(0o700)

    def run_command(self, path, *args):
        return subprocess.run(  # noqa: S603 - fixed path to an installer or CLI under test
            [str(path), *args], env=self.env, capture_output=True, text=True,
            check=False, timeout=15,
        )

    def install(self, *args):
        return self.run_command(ROOT / "scripts/install.sh", *args)

    def cli(self, *args):
        return self.run_command(ROOT / "bin/swayshellctl", *args)

    def write_sway_config(self, content):
        self.sway_config.parent.mkdir(parents=True, exist_ok=True)
        self.sway_config.write_bytes(content)


    def test_deprecated_cli_alias_forwards_arguments_stdout_and_status(self):
        current = subprocess.run(  # noqa: S603 - fixed path to the CLI under test
            [str(ROOT / "bin/swayshellctl"), "list", "--json"],
            env=self.env, capture_output=True, text=True, check=True,
        )
        alias = ROOT / "bin/sway-barctl"
        original = subprocess.run(  # noqa: S603 - fixed path to the alias under test
            [str(alias), "list", "--json"],
            env=self.env, capture_output=True, text=True, check=True,
        )
        self.assertEqual(json.loads(original.stdout), json.loads(current.stdout))
        self.assertIn("obsoleto", original.stderr)
        self.assertIn("swayshellctl", original.stderr)
        invalid = subprocess.run(  # noqa: S603 - fixed path to the alias under test
            [str(alias), "list", "--invalid"],
            env=self.env, capture_output=True, text=True, check=False,
        )
        self.assertEqual(invalid.returncode, 2)

    def test_install_migrates_before_linking_and_retires_broken_unit_once(self):
        old_dir = self.config_home / "sway-bar"
        old_modules = old_dir / "modules"
        old_modules.mkdir(parents=True)
        (old_dir / "app").symlink_to(ROOT, target_is_directory=True)
        (old_modules / "linked.qml").symlink_to("missing")
        old_config = old_dir / "config.json"
        old_config.write_text('{"bar": {"height": 34}}\n', encoding="utf-8")
        self.unit_dir.mkdir(parents=True)
        old_unit = self.unit_dir / "sway-bar.service"
        old_unit.symlink_to("missing")
        wants_dir = self.unit_dir / "sway-session.target.wants"
        wants_dir.mkdir()
        old_enablement = wants_dir / old_unit.name
        old_enablement.symlink_to(old_unit)
        overrides = self.unit_dir / "sway-bar.service.d"
        overrides.mkdir()
        self.env.update(SWAYSOCK="/fake/sway.sock", WAYLAND_DISPLAY="wayland-test")
        original = b"# user config without a final newline"
        self.write_sway_config(original)
        self.sway_config.chmod(0o640)

        for attempt in range(2):
            result = self.install()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual("migrada" in result.stderr, attempt == 0)
            self.assertIn("sway-bar.service.d", result.stderr)
            if attempt == 0:
                self.assertIn("modules/linked.qml", result.stderr)
                self.assertIn("app", result.stderr)

        self.assertFalse(old_unit.is_symlink())
        self.assertFalse(old_enablement.is_symlink())
        self.assertTrue(overrides.is_dir())
        unit = self.unit_dir / "swayshell.service"
        self.assertEqual(unit.read_bytes(), (ROOT / "systemd" / unit.name).read_bytes())
        self.assertEqual((self.config_dir / "app").resolve(), ROOT)
        self.assertEqual(self.cli_link.resolve(), ROOT / "bin/swayshellctl")
        self.assertEqual(self.cli_link.parent.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual((self.config_dir / "config.json").read_bytes(), old_config.read_bytes())
        self.assertTrue((self.config_dir / "modules").is_dir())
        self.assertEqual(json.loads(self.state_path.read_bytes())["bar"]["height"], 34)
        installed = self.sway_config.read_bytes()
        self.assertEqual(installed.count(b"systemctl --user restart swayshell.service"), 1)
        self.assertEqual(self.sway_config.stat().st_mode & 0o777, 0o640)
        backup = self.sway_config.with_name("config.swayshell.bak")
        self.assertEqual(backup.read_bytes(), original)
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)

        calls = self.log.read_text(encoding="utf-8").splitlines()
        disable = "--user disable --now sway-bar.service"
        self.assertEqual(calls.count(disable), 1)
        self.assertLess(calls.index(disable), calls.index("--user start swayshell.service"))
        self.assertEqual(calls.count("--user daemon-reload"), 2)

    def test_active_install_restarts_and_preserves_directory_modes(self):
        self.env.update(SWAYSOCK="/fake/sway.sock", WAYLAND_DISPLAY="wayland-test")
        (self.home / "active").touch()
        (self.home / "enabled").touch()
        directories = (self.config_dir, self.config_dir / "modules",
                       self.unit_dir, self.cli_link.parent)
        for directory in directories:
            directory.mkdir(mode=0o755, parents=True)
            directory.chmod(0o750)

        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.log.read_text(encoding="utf-8").splitlines()
        self.assertIn("--user restart swayshell.service", calls)
        self.assertIn("--user disable swayshell.service", calls)
        self.assertFalse(any("enable --now" in call for call in calls))
        self.assertFalse(self.state_path.exists())  # ExecStartPre owns preparation on restart.
        for directory in directories:
            self.assertEqual(directory.stat().st_mode & 0o777, 0o750)

    def test_uninstall_is_idempotent_and_preserves_user_data(self):
        original = b"# keep this"
        self.write_sway_config(original)
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        config = self.config_dir / "config.json"
        config.write_text('{"version": 1}', encoding="utf-8")
        module = self.config_dir / "modules/user-module"
        module.mkdir()

        for _ in range(2):
            result = self.install("--uninstall")
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.sway_config.read_bytes(), original)
        self.assertFalse(self.cli_link.is_symlink())
        self.assertFalse((self.config_dir / "app").is_symlink())
        self.assertFalse((self.unit_dir / "swayshell.service").exists())
        self.assertTrue(module.is_dir())
        self.assertTrue(config.is_file())
        self.assertTrue(self.state_path.is_file())
        calls = self.log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(calls.count("--user disable --now swayshell.service"), 1)
        self.assertNotIn("--user start swayshell.service", calls)

    def test_uninstall_removes_generated_sway_config(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"include /etc/sway/config", self.sway_config.read_bytes())
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.sway_config.exists())

    def test_install_and_uninstall_preserve_symlinked_sway_config(self):
        sway_config = self.home / ".sway/config"
        sway_config.parent.mkdir()
        dotfile = self.home / "sway dotfile"
        original = b"# keep this\n"
        dotfile.write_bytes(original)
        sway_config.symlink_to(dotfile)

        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"BEGIN swayshell", dotfile.read_bytes())
        self.assertFalse(self.sway_config.exists())
        self.assertTrue(sway_config.is_symlink())
        self.assertEqual(sway_config.with_name("config.swayshell.bak").read_bytes(), original)

        dotfile.write_bytes(dotfile.read_bytes() + b"# another edit\n")
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(sway_config.is_symlink())
        self.assertEqual(dotfile.read_bytes(), original + b"# another edit\n")

    def test_incomplete_sway_block_aborts_before_writing(self):
        original = b"# BEGIN swayshell (scripts/install.sh)\n"
        self.write_sway_config(original)
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("incompleto", result.stderr)
        self.assertEqual(self.sway_config.read_bytes(), original)
        self.assertFalse(self.config_dir.exists())
        self.assertFalse(self.log.exists())

    @unittest.skipIf(os.getuid() == 0, "root puede escribir pese a los permisos del archivo")
    def test_readonly_sway_config_keeps_legacy_unit(self):
        original = b"# keep this\n"
        self.write_sway_config(original)
        self.unit_dir.mkdir(parents=True)
        old_unit = self.unit_dir / "sway-bar.service"
        old_unit.write_text("[Unit]\nDescription=Legacy bar\n", encoding="utf-8")
        wants = self.unit_dir / "sway-session.target.wants"
        wants.mkdir()
        old_enablement = wants / old_unit.name
        old_enablement.symlink_to(old_unit)

        for path, mode in ((self.sway_config, 0o400), (self.sway_config.parent, 0o500)):
            with self.subTest(path=path):
                previous_mode = path.stat().st_mode
                path.chmod(mode)
                try:
                    result = self.install()
                finally:
                    path.chmod(previous_mode)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(str(path), result.stderr)
                self.assertTrue(old_unit.is_file())
                self.assertTrue(old_enablement.exists())
                self.assertEqual(self.sway_config.read_bytes(), original)
                self.assertFalse(self.config_dir.exists())
                self.assertFalse(self.log.exists())

    def test_autostart_restarts_even_when_unit_was_not_loaded(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        prefix = "exec --no-startup-id "
        command, = (line.removeprefix(prefix) for line in self.sway_config.read_text().splitlines()
                    if line.startswith(prefix))
        script = self.home / "autostart"
        script.write_text("#!/bin/sh\n" + command + "\n", encoding="utf-8")
        script.chmod(0o700)
        (self.home / "reset-fails").touch()
        self.env.update(WAYLAND_DISPLAY="wayland-test", SWAYSOCK="/fake/sway.sock")
        self.log.unlink()

        result = self.run_command(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.log.read_text().splitlines(), [
            "--user import-environment WAYLAND_DISPLAY SWAYSOCK",
            "--user reset-failed swayshell.service",
            "--user restart swayshell.service",
        ])

    def test_dry_run_never_writes_or_calls_systemctl(self):
        result = self.install("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(self.sway_config), result.stdout)
        self.assertIn(str(self.cli_link), result.stdout)
        self.assertFalse(self.config_home.exists())
        self.assertFalse(self.state_home.exists())
        self.assertFalse(self.log.exists())
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.log.unlink()
        config = self.sway_config.read_bytes()
        result = self.install("--uninstall", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.sway_config.read_bytes(), config)
        self.assertTrue(self.cli_link.is_symlink())
        self.assertFalse(self.log.exists())

    def test_missing_dependencies_abort_before_writing(self):
        (self.tools / "sway").unlink()
        (self.tools / "quickshell").unlink()
        self.env["PATH"] = str(self.tools)
        for name in ("bash", "dirname", "python3"):
            (self.tools / name).symlink_to(shutil.which(name))
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("quickshell", result.stderr)
        self.assertIn("sway", result.stderr)
        self.assertFalse(self.config_home.exists())
        self.assertFalse(self.log.exists())

    def test_broken_legacy_config_link_aborts_migration(self):
        legacy = self.config_home / "sway-bar"
        legacy.mkdir(parents=True)
        (legacy / "config.json").symlink_to("missing.json")
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("config.json", result.stderr)
        self.assertIn("roto", result.stderr)
        self.assertFalse(self.config_dir.exists())
        self.assertFalse(self.sway_config.exists())
        self.assertFalse(self.cli_link.is_symlink())

    def test_prepare_rebuilds_corrupt_runtime_and_falls_back_on_corrupt_config(self):
        self.config_dir.mkdir(parents=True)
        config = self.config_dir / "config.json"
        config.write_text('{"bar": {"height": 34}}', encoding="utf-8")
        self.state_path.parent.mkdir(parents=True)
        self.state_path.write_bytes(b"{}")
        result = self.cli("apply", "--if-missing")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(self.state_path.read_bytes())["bar"]["height"], 34)

        broken_config = b'{"bar": '
        config.write_bytes(broken_config)
        previous = self.state_path.read_bytes()
        result = self.cli("apply", "--if-missing")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.state_path.read_bytes(), previous)

        self.state_path.write_bytes(b"truncated")
        result = self.cli("apply", "--if-missing")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("modo seguro", result.stderr)
        self.assertEqual(json.loads(self.state_path.read_bytes())["bar"]["height"], 26)
        self.assertEqual(config.read_bytes(), broken_config)
        result = self.cli("apply")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(json.loads(self.state_path.read_bytes())["bar"]["height"], 26)

    def test_sigint_rolls_back_and_a_second_sigint_does_not_interrupt_rollback(self):
        cli = runpy.run_path(str(ROOT / "bin/swayshellctl"))
        publish = cli["publish"]
        self.state_path.parent.mkdir(parents=True)
        self.config_dir.mkdir(parents=True)
        config = self.config_dir / "config.json"
        config.write_bytes(b"{}\n")
        self.state_path.write_bytes(b'{"revision": "old"}\n')
        old_handler = signal.getsignal(signal.SIGINT)

        def interrupt(*_):
            signal.raise_signal(signal.SIGINT)

        def restore(path, previous):
            signal.raise_signal(signal.SIGINT)
            cli["restore"](path, previous)

        with patch.dict(publish.__globals__, revision=lambda *_: "old",
                        wait_for_revision=interrupt, restore=restore):
            with self.assertRaisesRegex(cli["ConfigError"], "interrumpida"):
                publish(self.state_path, {}, config, {"version": 1}, None)
        self.assertEqual(config.read_bytes(), b"{}\n")
        self.assertEqual(self.state_path.read_bytes(), b'{"revision": "old"}\n')
        self.assertIs(signal.getsignal(signal.SIGINT), old_handler)
