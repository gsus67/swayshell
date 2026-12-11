import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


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

    def test_installer_migrates_before_linking_and_retires_legacy_unit_once(self):
        tools = self.home / "bin"
        tools.mkdir()
        log = self.home / "systemctl.log"
        systemctl = tools / "systemctl"
        systemctl.write_text(
            '#!/bin/sh\nprintf "%s\\n" "$*" >> "$HOME/systemctl.log"\n'
            'case "$2" in\n'
            '  is-active) exit 3 ;;\n'
            '  list-unit-files) [ "$#" = 4 ] || exit 1 ;;\n'
            'esac\n',
            encoding="utf-8",
        )
        systemctl.chmod(0o700)
        self.env["PATH"] = f'{tools}{os.pathsep}{self.env.get("PATH", os.defpath)}'
        old_dir = self.config_home / "sway-bar"
        old_dir.mkdir(parents=True)
        (old_dir / "app").symlink_to(ROOT, target_is_directory=True)
        old_config = old_dir / "config.json"
        old_config.write_text('{"bar": {"height": 34}}\n', encoding="utf-8")
        unit_dir = self.config_home / "systemd/user"
        unit_dir.mkdir(parents=True)
        old_unit = unit_dir / "sway-bar.service"
        old_unit.touch()
        new_unit = "swayshell.service"
        installer = ROOT / "scripts/install.sh"

        for attempt in range(2):
            result = subprocess.run(  # noqa: S603 - fixed path to the installer under test
                [str(installer)], env=self.env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual("migrada" in result.stderr, attempt == 0)
        self.assertFalse(old_unit.exists())
        self.assertEqual((unit_dir / new_unit).read_bytes(), (ROOT / "systemd" / new_unit).read_bytes())
        new_dir = self.config_home / "swayshell"
        self.assertEqual((new_dir / "app").resolve(), ROOT)
        self.assertEqual((new_dir / "config.json").read_bytes(), old_config.read_bytes())
        runtime = json.loads((self.state_home / "swayshell/resolved.json").read_bytes())
        self.assertEqual(runtime["bar"]["height"], 34)
        calls = log.read_text(encoding="utf-8").splitlines()
        disable = "--user disable --now sway-bar.service"
        enable = "--user enable --now swayshell.service"
        self.assertEqual(calls.count(disable), 1)
        self.assertLess(calls.index(disable), calls.index(enable))
