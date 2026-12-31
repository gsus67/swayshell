import json
import os
import re
import runpy
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

SCRIPT = ROOT / "scripts/gtk-appearance.py"
PALETTE = {"base": "#101010", "surface": "#202020", "text": "#eeeeee", "accent": "#abcdef",
           "accent_text": "#000000"}


class GtkAppearanceTests(unittest.TestCase):
    def setUp(self):
        self.gtk = runpy.run_path(str(SCRIPT))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        data = self.root / "data"
        for theme in ("Papirus", "Papirus-Dark"):
            icon = data / f"icons/{theme}/index.theme"
            icon.parent.mkdir(parents=True)
            icon.touch()
        self.enterContext(patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root), "XDG_DATA_HOME": str(data),
                                                 "XDG_DATA_DIRS": str(data), "XDG_STATE_HOME": str(self.root / "state")}))

    def test_theme_changes_replace_only_the_block_and_preserve_the_original(self):
        css = b"/* personal */\r\n"
        ini = b"# personal\n[Settings]\ngtk-font-name=Sans 11\ngtk-icon-theme-name=Old\n[Other]\nuntouched=1\n"
        for version in (3, 4):
            directory = self.root / f"gtk-{version}.0"
            directory.mkdir()
            (directory / "gtk.css").write_bytes(css)
            (directory / "settings.ini").write_bytes(ini)
        with patch("os.access", return_value=True), patch("subprocess.run") as run:
            self.gtk["configure_gtk"](PALETTE)
            self.gtk["configure_gtk"]({**PALETTE, "accent": "#123456"})
        self.assertEqual([call.args[0][-2:] for call in run.call_args_list],
                         [["color-scheme", "prefer-dark"]] * 2)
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
                             b"gtk-font-name=Sans 11\ngtk-icon-theme-name=Old\n[Other]\nuntouched=1\n")
            for path in directory.iterdir():
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def assert_icon_theme(self, name):
        for version in (3, 4):
            self.assertIn(f"gtk-icon-theme-name={name}\n",
                          (self.root / f"gtk-{version}.0/settings.ini").read_text())

    def test_papirus_repaints_the_blue_folders_in_a_user_theme(self):
        icons = self.root / "data/icons"
        places = icons / "Papirus-Dark/48x48/places"
        places.mkdir(parents=True)
        variants = ("folder-blue", "folder-blue-documents", "user-blue-home", "folder-orange")
        for variant in variants:
            (places / f"{variant}.svg").write_text('<svg><path fill="#2020cc"/></svg>')
        original = places / "folder.svg"
        original.symlink_to("folder-blue.svg")
        with patch("subprocess.run"):
            self.gtk["configure_gtk"]({**PALETTE, "accent": "#ee902c"})
        name = "SwayShell-Papirus-Dark-ee902c"
        theme = icons / name
        self.assertIn("Inherits=Papirus-Dark", (theme / "index.theme").read_text())
        self.assert_icon_theme(name)
        self.assertEqual(sorted(path.name for path in (theme / "48x48/places").iterdir()),
                         ["folder-documents.svg", "folder.svg", "user-home.svg"])
        for path in (theme / "48x48/places").iterdir():
            self.assertFalse(path.is_symlink())
            self.assertEqual(path.read_text(), '<svg><path fill="#ee902c"/></svg>')
        for variant in variants:
            self.assertEqual((places / f"{variant}.svg").read_text(), '<svg><path fill="#2020cc"/></svg>')
        self.assertEqual(original.readlink(), Path("folder-blue.svg"))
        with patch("subprocess.run"):
            self.gtk["configure_gtk"]({**PALETTE, "accent": "#2030CC"})
        self.assert_icon_theme("SwayShell-Papirus-Dark-2030cc")

    def test_papirus_aliases_of_the_blue_folders_are_repainted_too(self):
        icons = self.root / "data/icons"
        places = icons / "Papirus-Dark/48x48/places"
        places.mkdir(parents=True)
        for variant in ("folder-blue", "folder-blue-publicshare", "folder-blue-open", "user-blue-home"):
            (places / f"{variant}.svg").write_text('<svg><path fill="#2020cc"/></svg>')
        (places / "folder-orange.svg").write_text('<svg><path fill="#cc8020"/></svg>')
        for alias, target in (("folder", "folder-blue"), ("folder-publicshare", "folder-blue-publicshare"),
                              ("folder_open", "folder-blue-open"), ("folder-home", "user-blue-home"),
                              ("inode-directory", "folder"), ("folder-temp", "folder-orange"),
                              ("folder-broken", "missing")):
            (places / f"{alias}.svg").symlink_to(f"{target}.svg")
        with patch("subprocess.run"):
            self.gtk["configure_gtk"](PALETTE)
        theme = icons / "SwayShell-Papirus-Dark-abcdef"
        self.assert_icon_theme(theme.name)
        self.assertEqual(sorted(path.name for path in (theme / "48x48/places").iterdir()),
                         ["folder-home.svg", "folder-open.svg", "folder-publicshare.svg", "folder.svg",
                          "folder_open.svg", "inode-directory.svg", "user-home.svg"])
        for path in (theme / "48x48/places").iterdir():
            self.assertFalse(path.is_symlink())
            self.assertEqual(path.read_text(), '<svg><path fill="#abcdef"/></svg>')
        with patch("subprocess.run"):
            self.gtk["configure_gtk"]({**PALETTE, "accent": "#123456"})
        self.assertFalse(theme.exists())
        self.assertEqual(len(self.backups(theme.name)), 1)

    def test_folder_shades_follow_the_color_and_neutrals_stay(self):
        svg = ('<svg><path fill="#4877b1"/><path style="fill:#e4e4e4"/><stop stop-color="#a9c9f1"/>'
               '<path fill="#5294e2"/></svg>')
        main = self.gtk["folder_shade"](svg)
        self.assertEqual(main, "#5294e2")
        result = self.gtk["recolor_folder"](svg, main, "#ee902c")
        back, paper, light, front = re.findall(r"#[0-9a-f]{6}", result)
        self.assertEqual((paper, front), ("#e4e4e4", "#ee902c"))
        hls = self.gtk["hls"]
        self.assertLess(hls(back)[1], hls(front)[1])
        self.assertGreater(hls(light)[1], hls(front)[1])
        self.assertAlmostEqual(hls(back)[0], hls(front)[0], delta=0.02)

    def test_a_fixed_folder_color_wins_over_the_accent(self):
        self.colored_papirus()
        with patch("subprocess.run"):
            self.gtk["configure_gtk"]({**PALETTE, "folder": "#123456"})
        self.assert_icon_theme("SwayShell-Papirus-Dark-123456")
        self.assertNotIn(b"#123456", (self.root / "gtk-3.0/gtk.css").read_bytes())

    def test_an_invalid_folder_color_is_rejected(self):
        for color in ("red", "#12345", "#123456\n", "../../x", None):
            with self.subTest(color=color), self.assertRaises(ValueError):
                self.gtk["configure_gtk"]({**PALETTE, "folder": color})
        self.assertFalse((self.root / "gtk-3.0").exists())

    def test_a_linked_theme_or_icons_directory_is_never_written(self):
        self.colored_papirus()
        icons = self.root / "data/icons"
        outside = self.root / "outside"
        outside.mkdir()
        (icons / "SwayShell-Papirus-Dark-abcdef").symlink_to(outside)
        with patch("subprocess.run"):
            self.gtk["configure_gtk"](PALETTE)
        self.assertEqual(list(outside.iterdir()), [])
        self.assert_icon_theme("Papirus-Dark")
        moved = self.root / "moved-icons"
        icons.rename(moved)
        icons.symlink_to(moved)
        with patch("subprocess.run"):
            self.gtk["configure_gtk"]({**PALETTE, "accent": "#123456"})
        self.assertFalse((moved / "SwayShell-Papirus-Dark-123456").exists())
        self.assert_icon_theme("Papirus-Dark")

    def colored_papirus(self):
        for theme in ("Papirus", "Papirus-Dark"):
            places = self.root / f"data/icons/{theme}/48x48/places"
            places.mkdir(parents=True)
            (places / "folder-blue.svg").write_text('<svg><path fill="#2020cc"/></svg>')
            (places / "folder-blue-documents.svg").touch()

    def test_icons_follow_the_mode_in_both_directions(self):
        self.colored_papirus()
        for mode, base in (("dark", "Papirus-Dark"), ("light", "Papirus"), ("dark", "Papirus-Dark")):
            name = f"SwayShell-{base}-abcdef"
            with self.subTest(mode=mode), patch("os.access", return_value=True), patch("subprocess.run") as run:
                self.gtk["configure_gtk"](PALETTE, mode)
                self.assertEqual(run.call_args_list[-1].args[0][-2:], ["icon-theme", name])
                self.assertIn(f"Inherits={base}\n", (self.root / f"data/icons/{name}/index.theme").read_text())
                for version in (3, 4):
                    self.assertIn(f"gtk-icon-theme-name={name}\n",
                                  (self.root / f"gtk-{version}.0/settings.ini").read_text())

    def test_an_icon_theme_chosen_by_the_user_survives_both_modes(self):
        self.colored_papirus()
        settings = [self.root / f"gtk-{version}.0/settings.ini" for version in (3, 4)]
        for path in settings:
            path.parent.mkdir()
        for chosen in ("Personal", "Papirus", "Papirus-Dark"):
            for mode in ("light", "dark"):
                for path in settings:
                    path.write_text(f"[Settings]\ngtk-icon-theme-name={chosen}\n")
                with self.subTest(chosen=chosen, mode=mode), patch("os.access", return_value=True), \
                        patch("subprocess.run") as run:
                    self.gtk["configure_gtk"](PALETTE, mode)
                    self.assertNotIn("icon-theme", [call.args[0][-2] for call in run.call_args_list])
                    for path in settings:
                        self.assertIn(f"gtk-icon-theme-name={chosen}\n", path.read_text())

    def test_plain_papirus_without_folder_colors_follows_the_mode(self):
        # With no colored variant there is no generated name, so a plain Papirus counts as swayshell's.
        settings = [self.root / f"gtk-{version}.0/settings.ini" for version in (3, 4)]
        for path in settings:
            path.parent.mkdir()
        for chosen, mode, expected in (("Papirus-Dark", "light", "Papirus"), ("Papirus", "dark", "Papirus-Dark")):
            for path in settings:
                path.write_text(f"[Settings]\ngtk-icon-theme-name={chosen}\n")
            with self.subTest(chosen=chosen, mode=mode), patch("os.access", return_value=True), \
                    patch("subprocess.run") as run:
                self.gtk["configure_gtk"](PALETTE, mode)
                self.assertEqual(run.call_args_list[-1].args[0][-2:], ["icon-theme", expected])
                for path in settings:
                    self.assertIn(f"gtk-icon-theme-name={expected}\n", path.read_text())

    def test_a_provisional_papirus_name_is_not_taken_as_the_user_choice(self):
        # Without the blue template no theme can be generated: the plain name is only a stopgap.
        for mode, base in (("dark", "Papirus-Dark"), ("light", "Papirus"), ("dark", "Papirus-Dark")):
            with patch("subprocess.run"):
                self.gtk["configure_gtk"](PALETTE, mode)
            self.assert_icon_theme(base)
        self.colored_papirus()
        name = "SwayShell-Papirus-Dark-abcdef"
        with patch("os.access", return_value=True), patch("subprocess.run") as run:
            self.gtk["configure_gtk"](PALETTE, "dark")
        self.assert_icon_theme(name)
        self.assertEqual(run.call_args_list[-1].args[0][-2:], ["icon-theme", name])
        self.assertNotIn("provisional", (self.root / "gtk-3.0/settings.ini").read_text())

    def test_another_theme_chosen_after_a_provisional_name_is_respected(self):
        with patch("subprocess.run"):
            self.gtk["configure_gtk"](PALETTE)
        settings = [self.root / f"gtk-{version}.0/settings.ini" for version in (3, 4)]
        for path in settings:
            path.write_text(path.read_text().replace("name=Papirus-Dark\n", "name=Personal\n"))
        self.colored_papirus()
        with patch("subprocess.run"):
            self.gtk["configure_gtk"](PALETTE)
        self.assert_icon_theme("Personal")
        self.assertNotIn("provisional", settings[0].read_text())
        # The same plain name picked later is the user's: no stale note claims it.
        for path in settings:
            path.write_text(path.read_text().replace("name=Personal\n", "name=Papirus-Dark\n"))
        with patch("subprocess.run"):
            self.gtk["configure_gtk"](PALETTE)
        self.assert_icon_theme("Papirus-Dark")

    def test_a_live_provisional_note_survives_when_icons_are_not_synced(self):
        with patch("subprocess.run"):
            self.gtk["configure_gtk"](PALETTE)
        gtk3, gtk4 = (self.root / f"gtk-{version}.0/settings.ini" for version in (3, 4))
        gtk3.write_text(gtk3.read_text().replace("name=Papirus-Dark\n", "name=Personal\n"))
        self.colored_papirus()
        with patch("subprocess.run"):
            self.gtk["configure_gtk"](PALETTE)
        self.assertNotIn("provisional", gtk3.read_text())
        self.assertIn("# swayshell-provisional-icons=Papirus-Dark\n", gtk4.read_text())
        self.assertIn("gtk-icon-theme-name=Papirus-Dark\n", gtk4.read_text())

    def test_a_generated_theme_is_rebuilt_only_when_papirus_changes(self):
        self.colored_papirus()
        theme = self.root / "data/icons/SwayShell-Papirus-Dark-abcdef"
        places = self.root / "data/icons/Papirus-Dark/48x48/places"
        with patch("subprocess.run"):
            self.gtk["configure_gtk"](PALETTE)
            inode = theme.stat().st_ino
            self.gtk["configure_gtk"](PALETTE)
            self.assertEqual(theme.stat().st_ino, inode)
            (places / "folder-blue-music.svg").write_text('<svg><path fill="#2020cc"/></svg>')
            self.gtk["configure_gtk"](PALETTE)
            self.assertIn("#abcdef", (theme / "48x48/places/folder-music.svg").read_text())
            (places / "folder-blue.svg").write_text('<svg><rect/><path fill="#2020cc"/></svg>')
            self.gtk["configure_gtk"](PALETTE)
        self.assertIn("<rect/>", (theme / "48x48/places/folder.svg").read_text())
        self.assert_icon_theme(theme.name)
        self.assertFalse(list(theme.parent.glob(".swayshell-icons-*")))

    def backups(self, name):
        return sorted((self.root / "data/swayshell/icon-themes-backup").glob(f"{name}.*"))

    def generated(self, color="abcdef"):
        """Apply `color` and return the directory of its theme."""
        with patch("subprocess.run"):
            self.gtk["configure_gtk"]({**PALETTE, "accent": f"#{color}"})
        return self.root / f"data/icons/SwayShell-Papirus-Dark-{color}"

    def test_an_identical_theme_is_not_touched(self):
        self.colored_papirus()
        theme = self.generated()

        def snapshot():
            return sorted((str(path), path.lstat().st_ino, path.lstat().st_mtime_ns)
                          for path in (theme, *theme.rglob("*")))

        before = snapshot()
        # A newer Papirus file with the same content gives the same theme.
        (self.root / "data/icons/Papirus-Dark/48x48/places/folder-blue.svg").touch()
        self.generated()
        self.assertEqual(snapshot(), before)
        self.assertEqual(self.backups(theme.name), [])

    def test_user_lines_in_index_theme_survive_in_a_backup(self):
        self.colored_papirus()
        theme = self.generated()
        index = theme / "index.theme"
        written = index.read_bytes()
        index.write_bytes(written + b"# mine\n")
        self.generated()
        self.assertEqual(index.read_bytes(), written)
        [backup] = self.backups(theme.name)
        self.assertEqual((backup / "index.theme").read_bytes(), written + b"# mine\n")

    def test_an_added_icon_survives_in_a_backup(self):
        self.colored_papirus()
        theme = self.generated()
        (theme / "48x48/places/mine.svg").write_text("<svg/>")
        self.generated()
        self.assertFalse((theme / "48x48/places/mine.svg").exists())
        [backup] = self.backups(theme.name)
        self.assertEqual((backup / "48x48/places/mine.svg").read_text(), "<svg/>")

    def test_a_replaced_icon_survives_in_a_backup(self):
        self.colored_papirus()
        theme = self.generated()
        icon = theme / "48x48/places/folder.svg"
        icon.write_text("<svg><rect/></svg>")
        self.generated()
        self.assertIn("#abcdef", icon.read_text())
        [backup] = self.backups(theme.name)
        self.assertEqual((backup / "48x48/places/folder.svg").read_text(), "<svg><rect/></svg>")

    def test_a_link_with_the_same_content_is_moved_without_being_followed(self):
        self.colored_papirus()
        theme = self.generated()
        icon = theme / "48x48/places/folder.svg"
        same = self.root / "same.svg"
        same.write_bytes(icon.read_bytes())
        icon.unlink()
        icon.symlink_to(same)
        self.generated()
        self.assertFalse(icon.is_symlink())
        [backup] = self.backups(theme.name)
        self.assertEqual((backup / "48x48/places/folder.svg").readlink(), same)
        self.assertTrue(same.is_file())

    def test_an_unreadable_user_folder_survives_in_a_backup(self):
        self.colored_papirus()
        theme = self.generated()
        hidden = theme / "64x64/places"
        hidden.mkdir(parents=True)
        (hidden / "mine.svg").write_text("<svg/>")
        hidden.chmod(0)
        self.generated()
        self.assertFalse((theme / "64x64").exists())
        [backup] = self.backups(theme.name)
        (backup / "64x64/places").chmod(0o700)
        self.assertEqual((backup / "64x64/places/mine.svg").read_text(), "<svg/>")

    def test_an_existing_empty_directory_is_moved_not_overwritten(self):
        self.colored_papirus()
        theme = self.root / "data/icons/SwayShell-Papirus-Dark-abcdef"
        theme.mkdir()
        inode = theme.stat().st_ino
        self.generated()
        self.assertTrue((theme / "index.theme").is_file())
        [backup] = self.backups(theme.name)
        self.assertEqual(backup.stat().st_ino, inode)

    def test_a_retired_theme_is_moved_with_everything_in_it(self):
        self.colored_papirus()
        old = self.old_theme("SwayShell-Papirus-Dark-orange")
        own = self.root / "own.svg"
        own.write_text("<svg/>")
        (old / "48x48/places/folder-mine.svg").symlink_to(own)
        (old / "notes.txt").write_text("mine")
        self.generated()
        self.assertFalse(old.exists())
        [backup] = self.backups(old.name)
        self.assertEqual((backup / "48x48/places/folder-mine.svg").readlink(), own)
        self.assertEqual((backup / "notes.txt").read_text(), "mine")
        self.assertEqual(own.read_text(), "<svg/>")

    def test_nothing_changes_when_the_move_fails(self):
        self.colored_papirus()
        theme = self.generated()
        (theme / "48x48/places/mine.svg").write_text("<svg/>")
        old = self.old_theme("SwayShell-Papirus-Dark-orange")

        def snapshot():
            return sorted((str(path), path.lstat().st_ino) for root in (theme, old)
                          for path in (root, *root.rglob("*")))

        before = snapshot()
        with patch("os.rename", side_effect=OSError("no move")):
            self.generated()
        self.assertEqual(snapshot(), before)
        self.assert_icon_theme(theme.name)
        self.assertEqual(list((self.root / "data/swayshell/icon-themes-backup").iterdir()), [])
        self.assertEqual(list(theme.parent.glob(".swayshell-icons-*")), [])

    def test_a_linked_backup_directory_is_not_followed(self):
        self.colored_papirus()
        theme = self.generated()
        (theme / "48x48/places/mine.svg").write_text("<svg/>")
        outside = self.root / "outside"
        outside.mkdir()
        parent = self.root / "data/swayshell"
        parent.mkdir(exist_ok=True)
        for link in (parent / "icon-themes-backup", parent):
            with self.subTest(link=link.name):
                if link == parent:
                    (parent / "icon-themes-backup").unlink()
                    parent.rmdir()
                link.symlink_to(outside)
                self.generated()
                self.assertEqual((theme / "48x48/places/mine.svg").read_text(), "<svg/>")
                self.assertEqual(list(outside.iterdir()), [])

    def old_theme(self, name, header=None):
        """A theme in the shape of the earlier generated ones: links to the Papirus icons."""
        theme = self.root / "data/icons" / name
        (theme / "48x48/places").mkdir(parents=True)
        (theme / "index.theme").write_text(
            header or f"[Icon Theme]\nName={name}\nInherits=Papirus-Dark\nDirectories=48x48/places\n")
        (theme / "48x48/places/folder.svg").symlink_to(
            self.root / "data/icons/Papirus-Dark/48x48/places/folder-blue.svg")
        return theme

    def test_only_generated_themes_are_retired(self):
        self.colored_papirus()
        icons = self.root / "data/icons"
        kept = [self.old_theme("SwayShell-Papirus-Dark-teal", header="[Icon Theme]\nName=Mine\n"),
                self.old_theme("Personal-Dark")]
        linked = self.old_theme("SwayShell-Papirus-Dark-pink")
        outside = self.root / "outside"
        linked.rename(outside)
        linked.symlink_to(outside)
        self.generated()
        for path in (*kept, linked, outside / "index.theme", icons / "Papirus-Dark/index.theme",
                     icons / "Papirus-Dark/48x48/places/folder-blue.svg"):
            self.assertTrue(path.exists(), path)
        self.assertTrue(linked.is_symlink())
        self.assertFalse((self.root / "data/swayshell/icon-themes-backup").exists())

    def test_old_themes_stay_while_the_user_keeps_another_icon_theme(self):
        self.colored_papirus()
        with patch("subprocess.run"):
            self.gtk["configure_gtk"](PALETTE)
        for version in (3, 4):
            (self.root / f"gtk-{version}.0/settings.ini").write_text("[Settings]\ngtk-icon-theme-name=Personal\n")
        with patch("subprocess.run"):
            self.gtk["configure_gtk"]({**PALETTE, "accent": "#123456"})
        self.assertTrue((self.root / "data/icons/SwayShell-Papirus-Dark-abcdef").is_dir())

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

    def test_selection_rubberband_stays_translucent_over_view_backgrounds(self):
        # The opaque view background also matches the drag rectangle (`.view.rubberband` in GTK 3),
        # so its own rule must come after every other one and be at least as specific.
        generic = {"rubberband", ".rubberband", ".view.rubberband", "treeview.view.rubberband"}
        thunar = {"window.thunar .view.rubberband", "window.thunar treeview.view.rubberband"}
        for gtk3 in (True, False):
            for opacity, sway_opacity in ((1.0, False), (0.8, False), (0.8, True)):
                with self.subTest(gtk3=gtk3, opacity=opacity, sway_opacity=sway_opacity):
                    css = self.gtk["render_css"](PALETTE, gtk3=gtk3, opacity=opacity,
                                                 sway_opacity=sway_opacity).decode()
                    rules = css.partition("@define-color swayshell_popup_bg")[2].partition("\n")[2]
                    blocks = [({selector.strip() for selector in selectors.split(",")}, body)
                              for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", rules)]
                    selectors, body = blocks[-1]
                    self.assertEqual(selectors, generic)
                    self.assertIn("background-color: alpha(@swayshell_accent, 0.2);", body)
                    self.assertIn("border: 1px solid @swayshell_accent;", body)
                    if gtk3 and sway_opacity:  # beats the opaque `window.thunar …` rules
                        self.assertEqual(blocks[-2], (thunar, body))

    def test_css_has_no_deprecated_gtk_style_properties(self):
        # GTK 3 reports `-GtkWidget-focus-*` as "Theme parsing error" (#519), and the `outline-*`
        # replacement drew a clipped, thick focus ring in GTK 3.24: every GTK 3 icon view keeps the theme's.
        for gtk3 in (True, False):
            css = self.gtk["render_css"](PALETTE, gtk3=gtk3).decode()
            self.assertNotRegex(css, r"-GtkWidget-focus-[a-z-]+\s*:")
            self.assertNotRegex(css, r"outline-(?:width|offset)\s*:\s*[34]px")
            if gtk3:  # the GTK 4 stylesheet has no icon view rule
                block = re.search(r"iconview, XfceIconView \{([^}]*)\}", css).group(1)
                self.assertIn("background-color: @swayshell_view_bg;", block)
                self.assertIn("font-family: inherit;", block)
                self.assertNotIn("outline", block)

    def test_installed_users_get_the_css_without_deprecated_properties_on_update(self):
        old = (b"/* personal */\n" + self.gtk["BEGIN"] + b"\n@define-color swayshell_base #101010;\n"
               b"iconview, XfceIconView {\n  -GtkWidget-focus-line-width: 3;\n  -GtkWidget-focus-padding: 4;\n}\n"
               b"window .sidebar treeview.view {\n  -GtkTreeView-vertical-separator: 6;\n}\n"
               + self.gtk["END"] + b"\n/* after */\n")
        directory = self.root / "gtk-3.0"
        directory.mkdir()
        (directory / "gtk.css").write_bytes(old)
        with patch("os.access", return_value=False):
            self.gtk["configure_gtk"](PALETTE)
        result = (directory / "gtk.css").read_bytes()
        self.assertNotIn(b"-GtkWidget-focus", result)
        self.assertNotIn(b"outline-width: 3px;", result)
        self.assertNotIn(b"outline-offset: 4px;", result)
        self.assertTrue(result.startswith(b"/* personal */\n"))
        self.assertTrue(result.endswith(b"/* after */\n"))
        self.assertEqual(result.count(self.gtk["BEGIN"]), 1)
        self.assertEqual((directory / "gtk.css.swayshell.bak").read_bytes(), old)

    def test_gtk_css_providers_parse_the_css_without_warnings(self):
        no_pygobject = 77
        no_gtk = 78
        code = (
            "import sys\n"
            "try:\n"
            "    import gi\n"
            f"except ImportError:\n    sys.exit({no_pygobject})\n"
            "try:\n"
            "    gi.require_version('Gtk', sys.argv[1])\n"
            "    from gi.repository import Gtk, GLib\n"
            "except (ImportError, ValueError) as error:\n"
            f"    print(error, file=sys.stderr)\n    sys.exit({no_gtk})\n"
            "provider = Gtk.CssProvider()\n"
            "errors = []\n"
            "provider.connect('parsing-error', lambda _p, section, error: errors.append(error.message))\n"
            "data = sys.stdin.buffer.read()\n"
            "try:\n"
            "    try:\n"
            "        provider.load_from_data(data)\n"
            "    except TypeError:\n"
            "        provider.load_from_data(data.decode())\n"
            "except GLib.Error as error:\n"
            "    errors.append(error.message)\n"
            "print('\\n'.join(errors))\n"
        )
        for version, gtk3 in (("3.0", True), ("4.0", False)):
            for opacity in (1.0, 0.8):
                css = self.gtk["render_css"](PALETTE, gtk3=gtk3, opacity=opacity, sway_opacity=True)
                result = subprocess.run(  # noqa: S603 - fixed interpreter and code under test
                    ["/usr/bin/python3", "-c", code, version], input=css, capture_output=True, timeout=30,
                    check=False)
                if result.returncode == no_pygobject:
                    self.skipTest("PyGObject is not available")
                # With PyGObject present, both GTK 3 and GTK 4 are required: no silent skip.
                self.assertEqual(result.returncode, 0, f"GTK {version}: {result.stderr.decode()}")
                self.assertEqual(result.stdout.decode().strip(), "", f"GTK {version} opacity {opacity}")

    def test_color_scheme_follows_base_luminance_and_tolerates_missing_gsettings(self):
        light = {**PALETTE, "base": "#fafafa"}
        with patch("os.access", return_value=True), patch("subprocess.run") as run:
            self.gtk["configure_gtk"](light)
            self.gtk["configure_gtk"](PALETTE)
        self.assertEqual([call.args[0][-2:] for call in run.call_args_list], [
            ["color-scheme", "prefer-light"], ["icon-theme", "Papirus"],
            ["color-scheme", "prefer-dark"], ["icon-theme", "Papirus-Dark"],
        ])
        self.assertEqual((self.root / "gtk-4.0/settings.ini").read_bytes().count(b"prefer-dark-theme=1"), 1)
        with patch("os.access", return_value=False), patch("subprocess.run") as run:
            self.gtk["configure_gtk"](light)
        run.assert_not_called()
        with patch("os.access", return_value=True), patch("subprocess.run", side_effect=OSError):
            self.gtk["configure_gtk"](PALETTE)

    def test_explicit_mode_reaches_both_gtk_versions_even_with_the_same_palette(self):
        ini = (b"# user settings\r\n  [Settings]\r\ngtk-font-name=Sans 11\r\n"
               b"gtk-application-prefer-dark-theme=0\r\n[Other]\r\n"
               b"gtk-application-prefer-dark-theme=leave me\r\n[Settings]\r\n"
               b"gtk-theme-name=Adwaita\r\ngtk-application-prefer-dark-theme=0\r\n")
        settings = [self.root / f"gtk-{version}.0/settings.ini" for version in (3, 4)]
        for path in settings:
            path.parent.mkdir()
            path.write_bytes(ini)
        for mode, flag, scheme, icons in (("dark", b"1", "prefer-dark", b"Papirus-Dark"),
                                          ("light", b"0", "prefer-light", b"Papirus")):
            with self.subTest(mode=mode), patch("os.geteuid", return_value=1000), \
                    patch("os.access", return_value=True), patch("subprocess.run") as run:
                self.assertEqual(self.gtk["main"](["theme", json.dumps(PALETTE), mode]), 0)
                self.assertEqual(run.call_args_list[0].args[0], [
                    "/usr/bin/gsettings", "set", "org.gnome.desktop.interface", "color-scheme", scheme,
                ])
                for path in settings:
                    self.assertEqual(path.read_bytes(),
                                     b"# user settings\r\n  [Settings]\r\ngtk-font-name=Sans 11\r\n"
                                     b"[Other]\r\ngtk-application-prefer-dark-theme=leave me\r\n[Settings]\r\n"
                                     b"gtk-application-prefer-dark-theme=" + flag + b"\r\n"
                                     b"# swayshell-provisional-icons=" + icons + b"\r\n"
                                     b"gtk-icon-theme-name=" + icons + b"\r\ngtk-theme-name=Adwaita\r\n")
                    self.assertEqual(path.with_suffix(".ini.swayshell.bak").read_bytes(), ini)

    def test_css_error_does_not_block_color_scheme_or_the_other_gtk_version(self):
        broken = self.root / "gtk-3.0/gtk.css"
        broken.parent.mkdir()
        broken.write_bytes(self.gtk["BEGIN"])
        with patch("os.access", return_value=True), patch("subprocess.run") as run, \
                self.assertRaisesRegex(ValueError, "GTK block"):
            self.gtk["configure_gtk"](PALETTE)
        self.assertEqual(broken.read_bytes(), self.gtk["BEGIN"])
        self.assertEqual(run.call_args_list[0].args[0][-2:], ["color-scheme", "prefer-dark"])
        for version in (3, 4):
            self.assertIn(b"gtk-application-prefer-dark-theme=1",
                          (self.root / f"gtk-{version}.0/settings.ini").read_bytes())
        self.assertTrue((self.root / "gtk-4.0/gtk.css").is_file())

    def test_gtk3_directory_link_does_not_block_gtk4_or_gsettings(self):
        linked = self.root / "existing"
        linked.mkdir()
        settings = linked / "settings.ini"
        original = b"[Settings]\ngtk-icon-theme-name=Personal\n"
        settings.write_bytes(original)
        (self.root / "gtk-3.0").symlink_to(linked, target_is_directory=True)
        with patch("os.access", return_value=True), patch("subprocess.run") as run:
            self.gtk["configure_gtk"](PALETTE)
        self.assertEqual(list(linked.iterdir()), [settings])
        self.assertEqual(settings.read_bytes(), original)
        self.assertTrue((self.root / "gtk-4.0/gtk.css").is_file())
        # GTK 3 keeps its own theme, so GTK 4 and gsettings must not change theirs either.
        written = (self.root / "gtk-4.0/settings.ini").read_bytes()
        self.assertIn(b"gtk-application-prefer-dark-theme=1", written)
        self.assertNotIn(b"gtk-icon-theme-name", written)
        self.assertEqual([call.args[0] for call in run.call_args_list], [
            ["/usr/bin/gsettings", "set", "org.gnome.desktop.interface", "color-scheme", "prefer-dark"],
        ])

    def test_one_settings_file_that_keeps_its_icon_theme_keeps_the_other_one_too(self):
        settings = [self.root / f"gtk-{version}.0/settings.ini" for version in (3, 4)]
        for path in settings:
            path.parent.mkdir()
        outside = self.root / "outside.ini"
        for own, linked in ((0, False), (1, False), (0, True), (1, True)):
            with self.subTest(version=own + 3, linked=linked):
                for path in settings:
                    path.unlink(missing_ok=True)
                    path.write_text("[Settings]\n")
                if linked:
                    settings[own].rename(outside)
                    settings[own].symlink_to(outside)
                else:
                    settings[own].write_text("[Settings]\ngtk-icon-theme-name=Personal\n")
                with patch("os.access", return_value=True), patch("subprocess.run") as run:
                    self.gtk["configure_gtk"](PALETTE)
                other = settings[1 - own].read_text()
                self.assertIn("gtk-application-prefer-dark-theme=1", other)
                self.assertNotIn("gtk-icon-theme-name", other)
                self.assertNotIn("icon-theme", [call.args[0][-2] for call in run.call_args_list])

    def test_the_css_block_is_replaced_with_crlf_endings_or_without_a_last_newline(self):
        begin, end = self.gtk["BEGIN"], self.gtk["END"]
        block = begin + b"\nnew\n" + end + b"\n"
        for current, expected in (
                (b"a\r\n" + begin + b"\r\nold\r\n" + end + b"\r\nb\r\n", b"a\r\n" + block + b"b\r\n"),
                (b"a\n" + begin + b"\nold\n" + end, b"a\n" + block)):
            with self.subTest(current=current):
                self.assertEqual(self.gtk["replace_css"](current, block), expected)
        for current in (begin + b"\nold\n", end + b"\n" + begin + b"\n", b"x " + begin + b"\n" + end + b"\n"):
            with self.subTest(current=current), self.assertRaisesRegex(ValueError, "GTK block"):
                self.gtk["replace_css"](current, block)

    def test_the_thunar_rule_keeps_the_helper_path_quoted_for_the_shell(self):
        # Sway takes off the outer quotes and /bin/sh still receives a quoted path.
        script = str(SCRIPT.resolve())
        self.assertIn(f"/usr/bin/python3 -B \"'{script}'\" apply-opacity", self.gtk["thunar_for_window_command"]())
        scope = self.gtk["thunar_for_window_command"].__globals__
        for name in ("a'b", 'a"b', "a$b", "a;b", "a,b", "a\\b", "a\nb"):
            with self.subTest(name=name), patch.dict(scope, {"__file__": f"/opt/{name}/gtk-appearance.py"}):
                with self.assertRaises(ValueError):
                    self.gtk["thunar_for_window_command"]()
                self.assertFalse(self.gtk["apply_sway_thunar_opacity"](0.8))
        for name in ("a:b", "a#b", "a~b"):
            path = str(Path(f"/opt/{name}/gtk-appearance.py").resolve())
            with self.subTest(name=name), patch.dict(scope, {"__file__": path}):
                self.assertIn(f"\"'{path}'\" apply-opacity", self.gtk["thunar_for_window_command"]())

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

    def test_this_pc_gets_the_thunar_settings_too(self):
        with patch("os.geteuid", return_value=1000), patch("os.access", return_value=True), \
                patch("subprocess.run") as run, patch("os.execv") as launch:
            self.gtk["main"](["files", "computer:///"])
        self.assertEqual(run.call_count, len(self.gtk["THUNAR_SETTINGS"]))
        launch.assert_called_once_with("/usr/bin/thunar", ["/usr/bin/thunar", "--", "computer:///"])
        with patch("os.geteuid", return_value=1000), patch("os.execv") as launch:
            self.assertEqual(self.gtk["main"](["files", "trash:///"]), 2)
        launch.assert_not_called()

    def test_files_opens_nautilus_only_when_chosen_and_links_its_terminal_entry(self):
        link = self.root / "data/nautilus-python/extensions/swayshell_terminal.py"
        (self.root / "mimeapps.list").write_text("[Added Associations]\ninode/directory=thunar.desktop;\n"
                                                 "[Default Applications]\ninode/directory=org.gnome.Nautilus.desktop;\n")
        with patch("os.access", return_value=True), patch("subprocess.run") as run, patch("os.execv") as launch:
            self.gtk["open_files"]("/")
        run.assert_not_called()  # the Thunar settings are only for Thunar
        launch.assert_called_once_with("/usr/bin/nautilus", ["/usr/bin/nautilus", "--", "/"])
        self.assertEqual(link.resolve(), SCRIPT.resolve().with_name("nautilus-terminal.py"))
        # A desktop list is more specific than the general one; a file of the user's is kept.
        (self.root / "sway-mimeapps.list").write_text("[Default Applications]\ninode/directory=thunar.desktop;\n")
        link.unlink()
        link.write_text("mine")
        with patch.dict(os.environ, {"XDG_CURRENT_DESKTOP": "sway"}), patch("os.access", return_value=True), \
                patch("subprocess.run"), patch("os.execv") as launch:
            self.gtk["open_files"]("/")
            self.gtk["link_nautilus_extension"](self.root / "data")
        launch.assert_called_once_with("/usr/bin/thunar", ["/usr/bin/thunar", "--", "/"])
        self.assertEqual(link.read_text(), "mine")

    def test_only_the_installed_file_manager_is_opened(self):
        for installed, expected in (("/usr/bin/nautilus", "/usr/bin/nautilus"),
                                    ("/usr/bin/thunar", "/usr/bin/thunar"), (None, None)):
            with self.subTest(installed=installed), \
                    patch("os.access", side_effect=lambda path, *_, installed=installed: path == installed), \
                    patch("subprocess.run") as run, patch("os.execv") as launch:
                result = self.gtk["open_files"]("/")
                if expected:
                    launch.assert_called_once_with(expected, [expected, "--", "/"])
                    run.assert_not_called()
                else:
                    self.assertEqual(result, 1)
                    launch.assert_not_called()
                    # Super+E skips the menu's check: the script itself says that nothing opened.
                    run.assert_called_once()
                    self.assertEqual(run.call_args.args[0][:2], ["/usr/bin/notify-send", "--"])
                    self.assertIn(run.call_args.args[0][3], ("No file manager is installed.",
                                                             "No hay ningún explorador de archivos instalado."))

    def test_the_thunar_settings_are_applied_only_once(self):
        failure = subprocess.CalledProcessError(1, "xfconf-query")
        with patch("os.access", return_value=True), patch("os.execv") as launch:
            with patch("subprocess.run", side_effect=failure):
                self.gtk["open_files"]("/")
            with patch("subprocess.run") as run:  # it failed: tried again
                self.gtk["open_files"]("/")
            self.assertEqual(run.call_count, len(self.gtk["THUNAR_SETTINGS"]))
            with patch("subprocess.run") as run:  # applied: what the person changed since is kept
                self.gtk["open_files"]("computer:///")
            run.assert_not_called()
        self.assertEqual(launch.call_count, 3)

    def test_nautilus_terminal_entry_opens_foot_in_the_folder(self):
        class Object:
            pass

        class MenuProvider:
            pass

        class MenuItem:
            def __init__(self, *, name, label):
                self.name, self.label = name, label

            def connect(self, signal, callback, *args):
                self.activate = lambda: callback(self, *args)

        def folder(path, *, directory=True):
            location = SimpleNamespace(get_path=lambda: path)
            return SimpleNamespace(is_directory=lambda: directory, get_location=lambda: location)

        repository = SimpleNamespace(GObject=SimpleNamespace(GObject=Object),
                                     Nautilus=SimpleNamespace(MenuProvider=MenuProvider, MenuItem=MenuItem))
        with patch.dict(sys.modules, {"gi": SimpleNamespace(repository=repository), "gi.repository": repository}), \
                patch.object(sys, "path", list(sys.path)):
            extension = runpy.run_path(str(SCRIPT.with_name("nautilus-terminal.py")))["SwayShellTerminal"]()
        path = "/home/user/My folder ; $literal"
        with patch.dict(extension._items.__globals__, {"system_language": lambda: "en"}):
            selected = extension.get_file_items([folder(path)])
            background = extension.get_background_items(folder(path))
            self.assertEqual([(item.name, item.label) for item in (*selected, *background)],
                             [("SwayShell::terminal_folder", "Open terminal here"),
                              ("SwayShell::terminal_background", "Open terminal here")])
            # Not a single local folder: a file, several items, or a location without a path.
            for files in ([folder(path, directory=False)], [folder(path), folder(path)], [folder(None)]):
                self.assertEqual(extension.get_file_items(files), [])
            self.assertEqual(extension.get_background_items(folder(None)), [])
        with patch("subprocess.Popen") as popen:
            selected[0].activate()
        popen.assert_called_once_with(["/usr/bin/foot", "-D", path], start_new_session=True)
        with patch("subprocess.Popen", side_effect=OSError):
            background[0].activate()  # without foot nothing is raised into Nautilus

    def test_libadwaita_colors_come_from_the_palette_in_gtk_4_only(self):
        css = self.gtk["render_css"](PALETTE).decode()
        for name in ("window_bg_color", "view_bg_color", "headerbar_bg_color", "sidebar_bg_color", "accent_bg_color"):
            self.assertRegex(css, rf"@define-color {name} @swayshell_\w+;")
        self.assertNotIn("window_bg_color", self.gtk["render_css"](PALETTE, gtk3=True).decode())

    def test_libadwaita_overlays_stay_opaque_below_full_opacity(self):
        css = self.gtk["render_css"](PALETTE, opacity=0.5).decode()
        for name in ("sidebar_bg_color", "sidebar_backdrop_color", "dialog_bg_color", "popover_bg_color"):
            self.assertIn(f"@define-color {name} @swayshell_surface;", css)
        self.assertIn("@define-color window_bg_color @swayshell_window_bg;", css)
        opaque = "overlay-split-view > widget.background, dialog sheet {\n  background-color: @swayshell_surface;\n}"
        self.assertIn(opaque, css)
        self.assertNotIn("overlay-split-view", self.gtk["render_css"](PALETTE, gtk3=True, opacity=0.5).decode())

    def test_translucent_and_solid_css_follow_opacity(self):
        glass = self.gtk["render_css"](PALETTE, gtk3=True, opacity=0.80).decode()
        self.assertIn("@define-color swayshell_window_bg alpha(@swayshell_base, 0.80);", glass)
        self.assertIn("@define-color swayshell_view_bg alpha(@swayshell_base, 0);", glass)
        self.assertIn("@define-color swayshell_chrome_bg alpha(@swayshell_surface, 0.41);", glass)
        self.assertIn("@define-color swayshell_popup_bg alpha(@swayshell_surface, 0.80);", glass)
        self.assertNotIn("window.thunar, window.thunar.background", glass)
        rules = "\n".join(line for line in glass.splitlines() if not line.startswith("@define-color"))
        self.assertNotRegex(rules, r"rgba?\(|#[0-9a-fA-F]|\b(white|black)\b")
        self.assertEqual(re.findall(r"#[0-9a-fA-F]{3,8}\b", glass), list(PALETTE.values()))

        solid = self.gtk["render_css"](PALETTE, gtk3=True, opacity=1.0).decode()
        self.assertIn("@define-color swayshell_window_bg @swayshell_base;", solid)
        self.assertIn("@define-color swayshell_view_bg @swayshell_base;", solid)
        self.assertIn("@define-color swayshell_chrome_bg @swayshell_surface;", solid)
        self.assertIn("@define-color swayshell_popup_bg @swayshell_surface;", solid)
        self.assertNotIn("window.thunar, window.thunar.background", solid)

        sway_gtk3 = self.gtk["render_css"](PALETTE, gtk3=True, opacity=0.72, sway_opacity=True).decode()
        self.assertIn("window.thunar, window.thunar.background", sway_gtk3)
        self.assertIn("window.thunar iconview:not(:selected)", sway_gtk3)
        sway_gtk4 = self.gtk["render_css"](PALETTE, gtk3=False, opacity=0.72, sway_opacity=True).decode()
        self.assertNotIn("window.thunar", sway_gtk4)

    def test_sway_thunar_opacity_rules_apply_and_restore_idempotently(self):
        expected_rule = self.gtk["thunar_for_window_command"]()
        self.assertTrue(expected_rule.startswith('for_window [app_id="^[Tt]hunar$"] exec --no-startup-id '))
        self.assertTrue(expected_rule.endswith(" apply-opacity"))
        self.assertEqual(self.gtk["sway_thunar_commands"](0.8), (
            expected_rule,
            '[app_id="^[Tt]hunar$"] opacity set 0.80',
        ))
        self.assertEqual(self.gtk["sway_thunar_commands"](0.6), (
            expected_rule,
            '[app_id="^[Tt]hunar$"] opacity set 0.60',
        ))
        self.assertEqual(self.gtk["sway_thunar_commands"](1.0), (
            expected_rule,
            '[app_id="^[Tt]hunar$"] opacity set 1.00',
        ))
        sock = str(self.root / "sway.sock")
        state = self.root / "state/swayshell/thunar-opacity"
        with patch.dict(os.environ, {"SWAYSOCK": sock}), patch("os.geteuid", return_value=1000), \
                patch("os.access", return_value=True), patch.object(Path, "is_socket", return_value=True), \
                patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0)) as run:
            self.assertEqual(self.gtk["main"](["theme", json.dumps(PALETTE), "dark", "0.80"]), 0)
            self.assertEqual(state.read_text(encoding="ascii"), "0.80\n")
            self.assertEqual(stat.S_IMODE(state.stat().st_mode), 0o600)
            gtk3_glass = (self.root / "gtk-3.0/gtk.css").read_text()
            self.assertIn("@define-color swayshell_window_bg alpha(@swayshell_base, 0.80);", gtk3_glass)
            self.assertIn("window.thunar, window.thunar.background", gtk3_glass)
            self.assertEqual(self.gtk["main"](["theme", json.dumps(PALETTE), "dark", "1.00"]), 0)
            self.assertEqual(state.read_text(encoding="ascii"), "1.00\n")
            gtk3_solid = (self.root / "gtk-3.0/gtk.css").read_text()
            self.assertIn("@define-color swayshell_window_bg @swayshell_base;", gtk3_solid)
            self.assertNotIn("window.thunar, window.thunar.background", gtk3_solid)
            self.assertEqual(self.gtk["main"](["apply-opacity"]), 0)
        sway_calls = [call.args[0] for call in run.call_args_list if call.args[0][0] == "/usr/bin/swaymsg"]
        self.assertEqual(sway_calls, [
            ["/usr/bin/swaymsg", "-q", "--", expected_rule],
            ["/usr/bin/swaymsg", "-q", "--", '[app_id="^[Tt]hunar$"] opacity set 0.80'],
            ["/usr/bin/swaymsg", "-q", "--", expected_rule],
            ["/usr/bin/swaymsg", "-q", "--", '[app_id="^[Tt]hunar$"] opacity set 1.00'],
            ["/usr/bin/swaymsg", "-q", "--", '[app_id="^[Tt]hunar$"] opacity set 1.00'],
        ])

    def test_missing_sway_socket_falls_back_to_css_translucency(self):
        with patch.dict(os.environ, {"SWAYSOCK": ""}), patch("os.geteuid", return_value=1000), \
                patch("os.access", return_value=True), patch("subprocess.run") as run:
            self.assertEqual(self.gtk["main"](["theme", json.dumps(PALETTE), "dark", "0.72"]), 0)
        self.assertFalse(any(call.args[0][0] == "/usr/bin/swaymsg" for call in run.call_args_list))
        gtk3_css = (self.root / "gtk-3.0/gtk.css").read_text()
        self.assertIn("@define-color swayshell_window_bg alpha(@swayshell_base, 0.72);", gtk3_css)
        self.assertNotIn("window.thunar, window.thunar.background", gtk3_css)

    def test_text_scale_sets_the_gtk_text_scaling_factor_and_is_validated_first(self):
        with patch("os.geteuid", return_value=1000), patch("os.access", return_value=True), \
                patch("subprocess.run") as run:
            self.assertEqual(self.gtk["main"](["theme", json.dumps(PALETTE), "dark", "1.00", "1.30"]), 0)
            calls = [call.args[0] for call in run.call_args_list]
            self.assertIn(["/usr/bin/gsettings", "set", "org.gnome.desktop.interface",
                           "text-scaling-factor", "1.30"], calls)
            self.assertEqual(run.call_args_list[0].kwargs["timeout"], 3)
        for bad in ("0.90", "1.51", "2.00", "1.3", "1.30; exec x", "", "nan"):
            with self.subTest(scale=bad), patch("subprocess.run") as run:
                with self.assertRaises(ValueError):
                    self.gtk["configure_gtk"](PALETTE, "dark", None, bad)
                run.assert_not_called()

    def test_invalid_opacity_is_rejected_before_side_effects(self):
        for bad in ("0", "0.05", "1.5", "0.8; exec x", "nan", True, -0.2, float("inf")):
            with self.subTest(opacity=bad), patch("subprocess.run") as run:
                with self.assertRaises(ValueError):
                    self.gtk["configure_gtk"](PALETTE, "dark", bad)
                run.assert_not_called()
        self.assertFalse((self.root / "gtk-3.0").exists())
