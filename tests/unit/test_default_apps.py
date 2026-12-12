import io
import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch


MODULE = Path(__file__).resolve().parents[2] / "shell/modules/startmenu"


class DefaultAppsTests(unittest.TestCase):
    def setUp(self):
        with patch.object(sys, "path", [str(MODULE), *sys.path]):
            self.helper = runpy.run_path(str(MODULE / "default_apps.py"))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = root / "private/config"
        self.config.mkdir(parents=True)
        self.dotfiles = root / "dotfiles"
        self.dotfiles.mkdir()
        self.env = {"XDG_CONFIG_HOME": str(self.config), "XDG_CURRENT_DESKTOP": "sway"}

    def test_xdg_config_home_honours_an_absolute_override(self):
        with patch.dict(os.environ, self.env):
            self.assertEqual(self.helper["xdg_environment"]()["XDG_CONFIG_HOME"], str(self.config))
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": "relative"}), patch.object(Path, "home", return_value=self.dotfiles):
            self.assertEqual(self.helper["xdg_environment"]()["XDG_CONFIG_HOME"], str(self.dotfiles / ".config"))

    def test_stow_terminal_link_survives_atomic_update(self):
        link = self.config / "sway-xdg-terminals.list"
        destination = self.dotfiles / link.name
        destination.write_bytes(b"# Preferences\nold.desktop\nnew.desktop\n")
        link.symlink_to("../../dotfiles/" + link.name)
        with destination.open("rb") as old:
            self.helper["set_default"]("terminal", {"id": "new.desktop"}, self.env)
            self.assertEqual(old.read(), b"# Preferences\nold.desktop\nnew.desktop\n")
        self.assertTrue(link.is_symlink())
        self.assertEqual(destination.read_bytes(), b"new.desktop\n# Preferences\nold.desktop\n")

    def test_stow_mime_link_is_written_only_after_successful_staging(self):
        link = self.config / "mimeapps.list"
        destination = self.dotfiles / "mimeapps.list"
        destination.write_bytes(b"[Default Applications]\ntext/plain=old.desktop;\n")
        link.symlink_to(destination)
        initial = destination.read_bytes()
        changed = initial.replace(b"old.desktop", b"new.desktop")

        def xdg(args, env, *, required):
            self.assertEqual(args, ["/usr/bin/xdg-mime", "default", "new.desktop", "text/plain"])
            self.assertTrue(required)
            staged = Path(env["XDG_CONFIG_HOME"]) / "mimeapps.list"
            self.assertEqual(staged.read_bytes(), initial)
            self.assertEqual(destination.read_bytes(), initial)
            staged.write_bytes(changed)

        change = self.helper["set_default"]
        app = {"id": "new.desktop", "mime": ["text/plain"]}
        with patch.dict(change.__globals__, {"xdg": Mock(side_effect=OSError)}):
            with self.assertRaises(OSError):
                change("editor", app, self.env)
        self.assertEqual(destination.read_bytes(), initial)
        with destination.open("rb") as old, patch.dict(change.__globals__, {"xdg": xdg}):
            change("editor", app, self.env)
            self.assertEqual(old.read(), initial)
        self.assertTrue(link.is_symlink())
        self.assertEqual(destination.read_bytes(), changed)

    def test_broken_config_link_returns_a_specific_error(self):
        link = self.config / "sway-xdg-terminals.list"
        destination = self.dotfiles / "missing"
        link.symlink_to(destination)
        main = self.helper["main"]
        with (
            patch.dict(os.environ, self.env),
            patch.dict(main.__globals__, {"discover": lambda *_args, **_kwargs: [{"id": "new.desktop", "terminal": True}]}),
            patch("os.geteuid", return_value=1000),
            patch("sys.stderr", new_callable=io.StringIO) as error,
        ):
            self.assertEqual(main(["set", "en", "terminal", "new.desktop"]), 3)
            self.assertIn("broken or circular configuration symlink", error.getvalue())
        self.assertTrue(link.is_symlink())
        self.assertFalse(destination.exists())
