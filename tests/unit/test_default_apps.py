import io
import json
import os
import re
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

MODULE = ROOT / "shell/modules/startmenu"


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

    def test_a_third_file_manager_leaves_thunar_opening_folders(self):
        (self.config / "mimeapps.list").write_text("[Default Applications]\ninode/directory=other.desktop;\n")
        with patch.object(os, "access", return_value=True):
            self.assertEqual(self.helper["file_manager"](self.env), self.helper["THUNAR"])

    def test_files_marks_the_system_default_when_the_person_never_chose(self):
        apps = [{"id": "thunar.desktop"}, {"id": self.helper["NAUTILUS_ID"]}]
        current = self.helper["current_default"]
        with patch.dict(current.__globals__, {"xdg": Mock(return_value=self.helper["NAUTILUS_ID"])}):
            self.assertEqual(current("files", self.env, apps), self.helper["NAUTILUS_ID"])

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
        with patch.dict(change.__globals__, {"xdg": Mock(side_effect=OSError)}), self.assertRaises(OSError):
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

    def test_list_filters_desktop_entries_by_role_and_marks_only_eligible_defaults(self):
        applications = self.config.parent / "data/applications"
        applications.mkdir(parents=True)
        entries = {
            "imv": ("Graphics;Viewer;", "image/png;image/jpeg;image/webp;"),
            "loupe": ("Graphics;Viewer;", "image/png;"),
            "feh": ("Graphics;Viewer;", "image/jpeg;"),
            "photo-editor": ("Graphics;RasterGraphics;", "image/png;"),
            "document-viewer": ("Office;Graphics;Viewer;", "application/pdf;image/tiff;"),
            "web-browser": ("WebBrowser;Graphics;Viewer;Player;TextEditor;FileManager;",
                            "image/png;video/mp4;text/plain;inode/directory;"),
            "web-handler": ("Graphics;Viewer;", "image/png;x-scheme-handler/https;"),
            "video-player": ("AudioVideo;Player;", "video/mp4;"),
            "music-player": ("AudioVideo;Player;", "audio/mpeg;"),
            "video-editor": ("AudioVideo;AudioVideoEditing;", "video/mp4;"),
            "text-editor": ("Utility;TextEditor;", "text/plain;"),
            "word-processor": ("Office;WordProcessor;TextEditor;", "text/plain;"),
            "file-manager": ("System;FileManager;", "inode/directory;"),
            "disk-usage": ("System;Filesystem;", "inode/directory;"),
        }
        for name, (categories, mime) in entries.items():
            (applications / f"{name}.desktop").write_text(
                f"[Desktop Entry]\nType=Application\nName={name}\nExec=/usr/bin/true\n"
                f"Categories={categories}\nMimeType={mime}\n",
                encoding="utf-8",
            )
        env = {**self.env, "XDG_DATA_HOME": str(applications.parent),
               "XDG_DATA_DIRS": str(applications.parent)}
        defaults = {"image/png": "web-browser.desktop", "image/jpeg": "imv.desktop",
                    "video/mp4": "video-player.desktop", "text/plain": "text-editor.desktop",
                    "inode/directory": "file-manager.desktop"}

        def xdg(args, _env):
            self.assertEqual(args[:3], ["/usr/bin/xdg-mime", "query", "default"])
            return defaults.get(args[3], "")

        main = self.helper["main"]
        with patch.dict(main.__globals__, {"xdg_environment": lambda: env, "xdg": xdg}):
            for role, expected in {
                "images": {"feh.desktop": False, "imv.desktop": True, "loupe.desktop": False},
                "video": {"video-player.desktop": True},
                "editor": {"text-editor.desktop": True},
                "files": {"file-manager.desktop": True},
            }.items():
                with self.subTest(role=role), patch("sys.stdout", new_callable=io.StringIO) as out:
                    self.assertEqual(main(["list", "en", role]), 0)
                    self.assertEqual({row["id"]: row["current"] for row in json.loads(out.getvalue())}, expected)

    def test_setting_images_rejects_a_browser_before_updating_xdg(self):
        main = self.helper["main"]
        browser = {"id": "browser.desktop", "name": "Browser", "terminal": False,
                   "categories": ["WebBrowser"], "mime": ["image/png"]}
        change = Mock(side_effect=AssertionError("invalid application reached the XDG writer"))
        with (
            patch.dict(main.__globals__, {"discover": lambda *_args, **_kwargs: [browser], "set_default": change}),
            patch("os.geteuid", return_value=1000),
        ):
            self.assertEqual(main(["set", "en", "images", "browser.desktop"]), 2)

    def test_summary_reports_resolved_default_app_icons_for_each_role(self):
        main = self.helper["main"]
        entries = [
            {"id": "browser.desktop", "name": "Browser", "icon": "web-browser",
             "mime": ["x-scheme-handler/http", "x-scheme-handler/https"], "terminal": False},
            {"id": "files.desktop", "name": "Files", "icon": "org.xfce.thunar",
             "mime": ["inode/directory"], "categories": ["FileManager"], "terminal": False},
            {"id": "term.desktop", "name": "Terminal", "icon": "foot",
             "mime": [], "terminal": True},
        ]
        defaults = {"browser": "browser.desktop", "files": "files.desktop", "terminal": "term.desktop"}
        with (
            patch.dict(os.environ, self.env),
            patch.dict(main.__globals__, {
                "discover": lambda *_args, **_kwargs: entries,
                "current_default": lambda role, *_args: defaults.get(role, ""),
            }),
            patch("sys.stdout", new_callable=io.StringIO) as out,
        ):
            self.assertEqual(main(["summary", "en"]), 0)
            summary = json.loads(out.getvalue())
        self.assertEqual(summary, {
            "browser": {"id": "browser.desktop", "name": "Browser", "icon": "web-browser"},
            "files": {"id": "files.desktop", "name": "Files", "icon": "org.xfce.thunar"},
            "terminal": {"id": "term.desktop", "name": "Terminal", "icon": "foot"},
        })

    def test_default_roles_in_panel_have_distinct_non_grid_icons(self):
        panel = (MODULE / "Panel.qml").read_text(encoding="utf-8")
        block = re.search(r"readonly property var defaultRoleIcons: \(\{(.*?)\}\)", panel, re.DOTALL)[1]
        roles = re.findall(r'(\w+):\s*\{glyph:\s*"([\w-]+)",\s*theme:\s*\[([^\]]+)\]', block)
        self.assertEqual([role for role, _, _ in roles], ["browser", "files", "terminal", "editor", "images", "video"])
        glyphs = [glyph for _, glyph, _ in roles]
        themes = [re.findall(r'"([^"]+)"', raw)[0] for _, _, raw in roles]
        self.assertNotIn("apps", glyphs)
        self.assertEqual(len(set(glyphs)), len(glyphs))
        self.assertEqual(len(set(themes)), len(themes))
        # Sibling cleanup and system entries also avoid repeating identical icons.
        cleanup_block = re.search(r"readonly property var cleanupIcons: \(\{(.*?)\}\)", panel, re.DOTALL)[1]
        cleanup_glyphs = re.findall(r':\s*"([\w-]+)"', cleanup_block)
        self.assertEqual(len(set(cleanup_glyphs)), len(cleanup_glyphs))
        self.assertIn('item("shortcuts", "startmenu.shortcuts", "keyboard"', panel)
        self.assertIn('item("appearance-fonts", "startmenu.appearance_fonts", "font"', panel)
