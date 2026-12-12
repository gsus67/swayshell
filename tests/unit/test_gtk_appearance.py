import os
from pathlib import Path
import re
import runpy
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[2] / "scripts/gtk-appearance.py"
PALETTE = dict(base="#101010", surface="#202020", text="#eeeeee", accent="#abcdef", accent_text="#000000")


class GtkAppearanceTests(unittest.TestCase):
    def setUp(self):
        self.gtk = runpy.run_path(str(SCRIPT))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        data = self.root / "data"
        icon = data / "icons/Papirus-Dark/index.theme"
        icon.parent.mkdir(parents=True)
        icon.touch()
        self.enterContext(patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root), "XDG_DATA_HOME": str(data),
                                                 "XDG_DATA_DIRS": str(data)}))

    def test_theme_changes_replace_only_the_block_and_preserve_the_original(self):
        css = b"/* personal */\r\n"
        ini = b"# personal\n[Settings]\ngtk-font-name=Sans 11\ngtk-icon-theme-name=Old\n[Other]\nuntouched=1\n"
        for version in (3, 4):
            directory = self.root / f"gtk-{version}.0"
            directory.mkdir()
            (directory / "gtk.css").write_bytes(css)
            (directory / "settings.ini").write_bytes(ini)
        with patch("subprocess.run"):
            self.gtk["configure_gtk"](PALETTE)
            self.gtk["configure_gtk"]({**PALETTE, "accent": "#123456"})
        for version in (3, 4):
            directory = self.root / f"gtk-{version}.0"
            result = (directory / "gtk.css").read_bytes()
            self.assertTrue(result.startswith(css))
            self.assertEqual(result.count(self.gtk["BEGIN"]), 1)
            self.assertIn(b"@define-color swayshell_accent #123456;", result)
            self.assertNotIn(b"#abcdef", result)
            if version == 3:
                self.assertIn(b"window.thunar menubar {\n  min-height: 0;\n  margin: 0;\n"
                              b"  padding: 0;\n  opacity: 0;\n}", result)
            else:
                self.assertNotIn(b"window.thunar menubar", result)
            self.assertEqual((directory / "gtk.css.swayshell.bak").read_bytes(), css)
            self.assertEqual((directory / "settings.ini.swayshell.bak").read_bytes(), ini)
            self.assertEqual((directory / "settings.ini").read_bytes(),
                             b"# personal\n[Settings]\ngtk-application-prefer-dark-theme=1\n"
                             b"gtk-icon-theme-name=Papirus-Dark\ngtk-font-name=Sans 11\n[Other]\nuntouched=1\n")
            for path in directory.iterdir():
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_papirus_uses_the_closest_installed_color_in_a_user_theme(self):
        icons = self.root / "data/icons"
        places = icons / "Papirus-Dark/48x48/places"
        places.mkdir(parents=True)
        for color, fill in (("blue", "#2020cc"), ("orange", "#ff9c36")):
            (places / f"folder-{color}.svg").write_text(f'<svg><path fill="{fill}"/></svg>')
            (places / f"folder-{color}-documents.svg").touch()
            (places / f"user-{color}-home.svg").touch()
        original = places / "folder.svg"
        original.symlink_to("folder-blue.svg")
        with patch("subprocess.run"):
            self.gtk["configure_gtk"]({**PALETTE, "accent": "#ee902c"})
        name = "SwayShell-Papirus-Dark-orange"
        theme = icons / name
        self.assertIn("Inherits=Papirus-Dark", (theme / "index.theme").read_text())
        for version in (3, 4):
            self.assertIn(f"gtk-icon-theme-name={name}", (self.root / f"gtk-{version}.0/settings.ini").read_text())
        for icon, variant in (("folder", "folder-orange"), ("folder-documents", "folder-orange-documents"),
                              ("user-home", "user-orange-home")):
            self.assertEqual((theme / f"48x48/places/{icon}.svg").resolve(), places / f"{variant}.svg")
        self.assertEqual(original.readlink(), Path("folder-blue.svg"))

    def test_invalid_palette_leaves_user_files_intact(self):
        with self.assertRaises(ValueError):
            self.gtk["configure_gtk"]({**PALETTE, "base": "#101010; something else"})
        self.assertFalse((self.root / "gtk-3.0").exists())

    def test_linked_gtk_files_are_left_intact_and_other_files_are_updated(self):
        links = []
        for version, name in ((3, "gtk.css"), (4, "settings.ini")):
            directory = self.root / f"gtk-{version}.0"
            directory.mkdir()
            target = self.root / name
            target.write_bytes(b"personal")
            link = directory / name
            link.symlink_to(Path("..") / name)
            links.append((link, target))
        with patch("subprocess.run"):
            self.gtk["configure_gtk"](PALETTE)
        for link, target in links:
            self.assertEqual(link.readlink(), Path("..") / target.name)
            self.assertEqual(target.read_bytes(), b"personal")
            self.assertFalse(link.with_name(link.name + ".swayshell.bak").exists())
        self.assertIn(b"gtk-application-prefer-dark-theme=1", (self.root / "gtk-3.0/settings.ini").read_bytes())
        self.assertIn(b"swayshell_accent", (self.root / "gtk-4.0/gtk.css").read_bytes())

    def test_css_uses_only_palette_colors(self):
        css = self.gtk["render_css"](PALETTE, gtk3=True).decode()
        rules = "\n".join(line for line in css.splitlines() if not line.startswith("@define-color"))
        for name in PALETTE:
            self.assertIn(f"@swayshell_{name}", rules)
        self.assertEqual(re.findall(r"#[0-9a-fA-F]{3,8}\b", css), list(PALETTE.values()))
        self.assertNotRegex(rules, r"rgba?\(|#[0-9a-fA-F]|\b(white|black)\b")
        for selector in ("placessidebar row:selected", ".path-bar button", "entry", "scrollbar slider",
                         "tooltip", "menu", "notebook", "treeview header button", "statusbar"):
            self.assertIn(selector, css)
        self.assertRegex(css, r"treeview\.view\.cell:selected \{[^}]*background-clip: padding-box;[^}]*border-radius:")
        self.assertRegex(css, r"statusbar \{[^}]*padding: 2px 8px;[^}]*alpha\(@swayshell_text, 0\.66\);")
        self.assertIn("-GtkWidget-focus-line-width: 3;", css)

    def test_color_scheme_follows_base_luminance_and_tolerates_missing_gsettings(self):
        light = {**PALETTE, "base": "#fafafa"}
        with patch("os.access", return_value=True), patch("subprocess.run") as run:
            self.gtk["configure_gtk"](light)
            self.gtk["configure_gtk"](PALETTE)
        self.assertEqual([call.args[0][-2:] for call in run.call_args_list], [
            ["color-scheme", "prefer-light"], ["icon-theme", "Papirus-Dark"],
            ["color-scheme", "prefer-dark"], ["icon-theme", "Papirus-Dark"],
        ])
        self.assertEqual((self.root / "gtk-4.0/settings.ini").read_bytes().count(b"prefer-dark-theme=1"), 1)
        with patch("os.access", return_value=False), patch("subprocess.run") as run:
            self.gtk["configure_gtk"](light)
        run.assert_not_called()
        with patch("os.access", return_value=True), patch("subprocess.run", side_effect=OSError):
            self.gtk["configure_gtk"](PALETTE)

    def test_gtk3_directory_link_does_not_block_gtk4_or_gsettings(self):
        linked = self.root / "existing"
        linked.mkdir()
        (self.root / "gtk-3.0").symlink_to(linked, target_is_directory=True)
        with patch("os.access", return_value=True), patch("subprocess.run") as run:
            self.gtk["configure_gtk"](PALETTE)
        self.assertEqual(list(linked.iterdir()), [])
        self.assertTrue((self.root / "gtk-4.0/gtk.css").is_file())
        self.assertIn(b"gtk-icon-theme-name=Papirus-Dark", (self.root / "gtk-4.0/settings.ini").read_bytes())
        self.assertEqual([call.args[0] for call in run.call_args_list], [
            ["/usr/bin/gsettings", "set", "org.gnome.desktop.interface", "color-scheme", "prefer-dark"],
            ["/usr/bin/gsettings", "set", "org.gnome.desktop.interface", "icon-theme", "Papirus-Dark"],
        ])

    def test_files_sets_the_icon_view_and_sidebar_before_opening_home(self):
        with patch("os.access", return_value=True), patch("subprocess.run") as run, patch("os.execv") as launch, \
                patch.dict(os.environ, {"HOME": str(self.root / "home ; $literal")}):
            self.gtk["open_files"]()
        commands = [call.args[0] for call in run.call_args_list]
        self.assertEqual([(args[4], args[7], args[-1]) for args in commands], [
            ("/default-view", "string", "ThunarIconView"),
            ("/last-side-pane", "string", "ThunarShortcutsPane"),
            ("/last-toolbar-items", "string", "back:1,forward:1,open-parent:1,location-bar:1,search:1"),
            ("/last-menubar-visible", "bool", "false"),
            ("/misc-menubar-visible", "bool", "false"),
        ])
        self.assertTrue(all(args[1:3] == ["--channel", "thunar"] for args in commands))
        launch.assert_called_once_with("/usr/bin/thunar", ["/usr/bin/thunar", "--", str(self.root / "home ; $literal")])

    def test_files_command_opens_the_exact_mountpoint(self):
        with patch("os.geteuid", return_value=1000), patch("os.access", return_value=True), \
                patch("subprocess.run"), patch("os.execv") as launch:
            for target in ("/", "/run/media/user/Disco ; $literal"):
                with self.subTest(target=target):
                    self.gtk["main"](["files", target])
                    launch.assert_called_once_with("/usr/bin/thunar", ["/usr/bin/thunar", "--", target])
                    launch.reset_mock()

    def test_files_still_opens_the_mountpoint_if_xfconf_fails(self):
        for error in (OSError(), subprocess.TimeoutExpired("xfconf-query", 3)):
            with self.subTest(error=error), patch("os.access", return_value=True), \
                    patch("subprocess.run", side_effect=error), patch("os.execv") as launch:
                self.gtk["open_files"]("/")
                launch.assert_called_once_with("/usr/bin/thunar", ["/usr/bin/thunar", "--", "/"])
