"""Exercise installer ownership guards with isolated files and a fake manager."""
import hashlib
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit.profile_env import isolated_environment

sys.path.insert(0, str(ROOT / "lib"))
from swayshell import units
from swayshell.foot_theme import stub_ini, theme_ini


# The unit as published in c7dad4c: it loads the app like the legacy one and nobody edited it.
RENAMED_UNIT = b"""[Unit]
Description=swayshell (Quickshell)
PartOf=sway-session.target
After=graphical-session-pre.target
StartLimitIntervalSec=30
StartLimitBurst=5

[Service]
Type=exec
WorkingDirectory=%E/swayshell/app
ExecStartPre=%E/swayshell/app/bin/swayshellctl apply --if-missing
ExecStart=quickshell --no-color -p %E/swayshell/app/shell/shell.qml
Restart=on-failure
RestartSec=2
NoNewPrivileges=yes
ProtectSystem=strict
PrivateTmp=yes
StateDirectory=swayshell
StateDirectoryMode=0700
CacheDirectory=quickshell
CacheDirectoryMode=0700
# Quickshell IPC/logs and Qt caches, plus the state prepared above. The config
# directory is writable only so the bar can persist a drag-and-drop reorder by
# running `swayshellctl move`; the app and installed modules stay read-only.
ReadWritePaths=%t %S/swayshell %C/quickshell -%E/swayshell
ReadOnlyPaths=-%E/swayshell/app -%E/swayshell/modules
UMask=0077

[Install]
WantedBy=sway-session.target
"""
# The two versions of sway-bar.service that a git checkout of 2026-12-10 installed (86c46fac and
# f5274728), byte for byte. They load %E/sway-bar/app, so the check for the swayshell paths misses them.
OLD_BAR_UNIT_FIRST = b"""[Unit]
Description=sway-bar (Quickshell)
PartOf=sway-session.target
After=graphical-session-pre.target
StartLimitIntervalSec=30
StartLimitBurst=5

[Service]
Type=exec
WorkingDirectory=%E/sway-bar/app
ExecStartPre=%E/sway-bar/app/bin/sway-barctl apply --if-missing
ExecStart=quickshell --no-color -p %E/sway-bar/app/shell/shell.qml
Restart=on-failure
RestartSec=2
NoNewPrivileges=yes
ProtectSystem=strict
PrivateTmp=yes
StateDirectory=sway-bar
StateDirectoryMode=0700
CacheDirectory=quickshell
CacheDirectoryMode=0700
# Quickshell IPC/logs and Qt caches, plus the state prepared above.
ReadWritePaths=%t %S/sway-bar %C/quickshell
UMask=0077

[Install]
WantedBy=sway-session.target
"""
OLD_BAR_UNIT_SECOND = b"""[Unit]
Description=sway-bar (Quickshell)
PartOf=sway-session.target
After=graphical-session-pre.target
StartLimitIntervalSec=30
StartLimitBurst=5

[Service]
Type=exec
WorkingDirectory=%E/sway-bar/app
ExecStartPre=%E/sway-bar/app/bin/sway-barctl apply --if-missing
ExecStart=quickshell --no-color -p %E/sway-bar/app/shell/shell.qml
Restart=on-failure
RestartSec=2
NoNewPrivileges=yes
ProtectSystem=strict
PrivateTmp=yes
StateDirectory=sway-bar
StateDirectoryMode=0700
CacheDirectory=quickshell
CacheDirectoryMode=0700
# Quickshell IPC/logs and Qt caches, plus the state prepared above. The config
# directory is writable only so the bar can persist a drag-and-drop reorder by
# running `sway-barctl move`; the app and installed modules stay read-only.
ReadWritePaths=%t %S/sway-bar %C/quickshell -%E/sway-bar
ReadOnlyPaths=-%E/sway-bar/app -%E/sway-bar/modules
UMask=0077

[Install]
WantedBy=sway-session.target
"""
OLD_BAR_UNITS = (OLD_BAR_UNIT_FIRST, OLD_BAR_UNIT_SECOND)
LEGACY_FUNCTIONS = ("fail", "exists", "owns_unit", "matches_previous_unit", "known_unit", "edited_unit", "same_copy",
                    "existing_copy", "backup_edited_unit")


class InstallOwnershipTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.source = (ROOT / "scripts/install.sh").read_text(encoding="utf-8")
        self.config = self.directory / "swayshell"
        self.config.mkdir()
        self.fragment = self.directory / "foot/swayshell-theme.ini"
        self.fragment.parent.mkdir()
        self.unit_dir = self.directory / "systemd/user"
        self.unit_dir.mkdir(parents=True)
        self.log = self.directory / "manager.log"
        self.prefix = '''set -euo pipefail
root=$1
config_home=$2
config_dir=$config_home/swayshell
unit_dir=$config_home/systemd/user
unit=swayshell.service
legacy_unit=sway-bar.service
unit_path=$unit_dir/$unit
foot_theme=$config_home/foot/swayshell-theme.ini
foot_stub=$config_home/foot/foot.ini
translator=$3
message() { printf '%s\\n' "$*"; }
systemctl() { printf '%s\\n' "$*" >> "$config_home/manager.log"; }
'''

    def function(self, name):
        match = re.search(r"^" + name + r"\(\) \{.*?^\}", self.source, re.MULTILINE | re.DOTALL)
        self.assertIsNotNone(match)
        return match.group(0)

    def run_shell(self, body):
        return subprocess.run(  # noqa: S603 - fixed Bash running repository functions
            ["/bin/bash", "--noprofile", "--norc", "-c", self.prefix + body,
             "ownership", str(ROOT), str(self.directory), sys.executable],
            env=isolated_environment(self.directory),
            capture_output=True, text=True, check=False, timeout=15,
        )

    def uninstall_script(self):
        """The foot part of the uninstall branch of install.sh, with the functions it calls."""
        stub_literals = "\n".join(re.findall(r"^stub_(?:header|note)=.*$", self.source, re.MULTILINE))
        self.assertEqual(stub_literals.count("\n"), 1)
        functions = stub_literals + "\n" + "\n".join(self.function(name) for name in (
            "fail", "exists", "stub_body", "owns_foot_theme", "owns_foot_stub", "foot_include_present",
            "foot_link_keeps_include", "drop_foot_include",
        ))
        # The slice stops before the portal configuration step, which follows the foot one inside the
        # `if ! $blocks_kept` of install.sh (test_install.py covers it end to end), so it needs neither
        # its functions nor its variables here. A foot.ini that cannot be edited does not fail there but
        # at the end, where install.sh exits 1 on `foot_failed`: both lines are taken from the source.
        start = self.source.index("        foot_removed=false")
        branch = self.source[start:self.source.index("        # The install publishes it for every Sway session", start)]
        initial = re.search(r"^    foot_failed=false$", self.source, re.MULTILINE)
        final = re.search(r"^    if \$foot_failed; then exit 1; fi$", self.source, re.MULTILINE)
        self.assertTrue(initial and final and initial.start() < start < final.start())
        return functions + "\n" + initial.group(0) + "\n" + branch + "\n" + final.group(0) + "\n"

    def test_uninstall_removes_generated_foot_stub_and_keeps_customized_one(self):
        script = self.uninstall_script()
        stub = self.fragment.parent / "foot.ini"
        generated = stub_ini(self.fragment).encode()
        include = f"include={self.fragment}\n".encode()
        own = b"[main]\nfont=Custom\n"
        latin1 = b"# caf\xe9\n"
        cases = (
            # (content, content that must remain or None when removed, message expected)
            (generated, None, "install.foot_removed"),
            (generated + own, generated.replace(include, b"") + own, "install.foot_kept"),
            (own + include, own, "install.foot_kept"),
            (latin1 + own + include, latin1 + own, "install.foot_kept"),
            (own, own, None),
            (b"", b"", None),
        )
        for content, kept, expected in cases:
            with self.subTest(content=content):
                self.fragment.write_bytes(b"[main]\nfont=Theme\n")
                stub.unlink(missing_ok=True)
                stub.write_bytes(content)
                stub.chmod(0o640)
                result = self.run_shell(script)
                self.assertEqual(result.returncode, 0, result.stderr)
                if kept is None:
                    self.assertFalse(stub.exists())
                else:
                    self.assertEqual(stub.read_bytes(), kept)
                    self.assertEqual(stub.stat().st_mode & 0o777, 0o640)
                self.assertEqual([path.name for path in stub.parent.glob(".foot.ini.*")], [])
                for message in ("install.foot_removed", "install.foot_kept"):
                    self.assertEqual(message in result.stdout, message == expected, result.stdout)
                self.assertNotIn("install.foot_edit_failed", result.stderr)
                stub.unlink(missing_ok=True)

    def test_uninstall_leaves_foot_stub_symlink_alone(self):
        script = self.uninstall_script()
        stub = self.fragment.parent / "foot.ini"
        target = self.directory / "dotfiles-foot.ini"
        # Both the generated content and the user's own settings plus the include line.
        for content in (stub_ini(self.fragment).encode(),
                        b"[main]\nfont=Custom\n" + f"include={self.fragment}\n".encode()):
            with self.subTest(content=content):
                target.write_bytes(content)
                stub.unlink(missing_ok=True)
                stub.symlink_to(target)
                result = self.run_shell(script)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(stub.is_symlink())
                self.assertEqual(Path(os.readlink(stub)), target)
                self.assertEqual(target.read_bytes(), content)
                # The theme is gone, so the include= line that stays dangles: the user is told.
                self.assertIn("install.foot_link_include", result.stderr)
                self.assertNotIn("install.foot_link_include", result.stdout)
                self.assertNotIn("install.foot_removed", result.stdout)
                self.assertNotIn("install.foot_kept", result.stdout)
                self.assertNotIn("install.foot_edit_failed", result.stderr)
                self.assertEqual([path.name for path in stub.parent.glob(".foot.ini.*")], [])

    def test_uninstall_does_not_warn_about_foot_stub_symlink_without_dangling_include(self):
        script = self.uninstall_script()
        stub = self.fragment.parent / "foot.ini"
        target = self.directory / "dotfiles-foot.ini"
        own = b"[main]\nfont=Custom\n"
        include = f"include={self.fragment}\n".encode()
        # No include line, or a customized theme that is kept and so still exists.
        for content, theme in ((own, False), (own + include, True)):
            with self.subTest(content=content, theme=theme):
                target.write_bytes(content)
                stub.unlink(missing_ok=True)
                stub.symlink_to(target)
                self.fragment.unlink(missing_ok=True)
                if theme:
                    self.fragment.write_bytes(own)
                result = self.run_shell(script)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(stub.is_symlink())
                self.assertEqual(target.read_bytes(), content)
                self.assertNotIn("install.foot_link_include", result.stdout + result.stderr)

    def test_uninstall_does_not_warn_about_broken_or_unreadable_foot_stub_symlink(self):
        script = self.uninstall_script()
        stub = self.fragment.parent / "foot.ini"
        self.fragment.unlink(missing_ok=True)
        # A broken link, and a link to a directory (grep cannot read it, root included).
        directory = self.directory / "dotfiles-dir"
        directory.mkdir()
        for name, target in (("broken", self.directory / "missing-foot.ini"), ("unreadable", directory)):
            with self.subTest(case=name):
                stub.unlink(missing_ok=True)
                stub.symlink_to(target)
                result = self.run_shell(script)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(stub.is_symlink())
                self.assertEqual(Path(os.readlink(stub)), target)
                self.assertNotIn("install.foot_link_include", result.stdout + result.stderr)
                self.assertNotIn("install.foot_edit_failed", result.stdout + result.stderr)
                self.assertNotIn("install.foot_removed", result.stdout)
                self.assertNotIn("install.foot_kept", result.stdout)
                self.assertEqual([path.name for path in stub.parent.glob(".foot.ini.*")], [])

    def generated_theme(self):
        palette = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))["sway_palette"](self.config)
        return theme_ini(palette).encode()

    def test_uninstall_removes_generated_theme_and_warns_about_linked_foot_stub_in_one_run(self):
        script = self.uninstall_script()
        stub = self.fragment.parent / "foot.ini"
        target = self.directory / "dotfiles-foot.ini"
        content = b"[main]\nfont=Custom\n" + f"include={self.fragment}\n".encode()
        target.write_bytes(content)
        stub.symlink_to(target)
        self.fragment.write_bytes(self.generated_theme())
        result = self.run_shell(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        # The generated theme goes and the warning (checked once it has gone) follows in the same run.
        self.assertFalse(self.fragment.exists())
        self.assertIn("install.foot_removed", result.stdout)
        self.assertIn("install.foot_link_include", result.stderr)
        self.assertNotIn("install.foot_link_include", result.stdout)
        self.assertNotIn("install.foot_edit_failed", result.stderr)
        self.assertTrue(stub.is_symlink())
        self.assertEqual(target.read_bytes(), content)

    def test_uninstall_reports_foot_stub_that_cannot_be_edited(self):
        # mktemp fails whatever the permissions (root included): the temporary copy is never created.
        script = "mktemp() { return 1; }\n" + self.uninstall_script()
        stub = self.fragment.parent / "foot.ini"
        content = b"[main]\nfont=Custom\n" + f"include={self.fragment}\n".encode()
        stub.write_bytes(content)
        # Both with the theme gone and with the generated theme present: it is not deleted when
        # the foot.ini could not be edited, so the include= line left in it never dangles.
        theme = self.generated_theme()
        for present in (False, True):
            with self.subTest(theme=present):
                self.fragment.unlink(missing_ok=True)
                if present:
                    self.fragment.write_bytes(theme)
                result = self.run_shell(script)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(stub.read_bytes(), content)
                self.assertEqual(self.fragment.exists(), present)
                if present:
                    self.assertEqual(self.fragment.read_bytes(), theme)
                self.assertIn("install.foot_edit_failed", result.stderr)
                self.assertNotIn("install.foot_removed", result.stdout)
                self.assertEqual([path.name for path in stub.parent.glob(".foot.ini.*")], [])

    def test_uninstall_preserves_customized_theme_even_with_generated_marker(self):
        generated = self.generated_theme()
        script = self.uninstall_script()
        for content in (generated, b"[main]\nfont=Custom\n", generated + b"# custom\n",
                        generated.replace(b"alpha=1.0", b"alpha=0.7")):
            with self.subTest(content=content[-30:]):
                self.fragment.write_bytes(content)
                result = self.run_shell(script)
                self.assertEqual(result.returncode, 0, result.stderr)
                if content == generated:
                    self.assertFalse(self.fragment.exists())
                    self.assertIn("install.foot_removed", result.stdout)
                else:
                    self.assertEqual(self.fragment.read_bytes(), content)
                    self.assertIn("install.foot_theme_kept", result.stderr)

    def test_theme_symlink_is_never_owned(self):
        target = self.directory / "custom.ini"
        target.write_bytes(b"[main]\nfont=Custom\n")
        self.fragment.symlink_to(target)
        result = self.run_shell(self.function("owns_foot_theme") + "\nowns_foot_theme")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertTrue(self.fragment.is_symlink())
        self.assertEqual(target.read_bytes(), b"[main]\nfont=Custom\n")

    def test_legacy_migration_only_disables_and_removes_owned_units(self):
        functions = "\n".join(self.function(name) for name in LEGACY_FUNCTIONS)
        self.assertIn(hashlib.sha256(RENAMED_UNIT).hexdigest(), units.SHIPPED[units.MAIN_UNIT])
        for content in OLD_BAR_UNITS:
            self.assertIn(hashlib.sha256(content).hexdigest(), units.SHIPPED[units.LEGACY_UNIT])
        branch = self.source[self.source.index("old_path=$unit_dir/$legacy_unit"):self.source.index('if ! cmp -s -- "$root/systemd/$unit"')]
        old = self.unit_dir / "sway-bar.service"
        wants = self.unit_dir / "sway-session.target.wants"
        wants.mkdir()
        enabled = wants / old.name
        enabled.symlink_to(old)
        generated = (ROOT / "systemd/swayshell.service").read_bytes()
        edited = generated + b"Environment=MINE=1\n"
        edited_bar = OLD_BAR_UNIT_SECOND + b"Environment=MINE=1\n"
        backup = self.unit_dir / "sway-bar.service.swayshell.bak"
        # The real old sway-bar.service bytes are ours and pristine: retired without a copy. Edited,
        # they are retired after a copy. Only a unit that is not ours stays.
        retired = (generated, RENAMED_UNIT, *OLD_BAR_UNITS, edited, edited_bar)
        for content in (b"[Service]\nExecStart=/usr/bin/sleep infinity\n", None, *retired):
            with self.subTest(content=content):
                backup.unlink(missing_ok=True)
                old.unlink(missing_ok=True)
                self.log.unlink(missing_ok=True)
                enabled.unlink(missing_ok=True)
                enabled.symlink_to(old)
                if content is None:
                    old.symlink_to("missing")
                else:
                    old.write_bytes(content)
                result = self.run_shell(functions + "\n" + branch)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(backup.exists(), content in (edited, edited_bar))
                if content in (edited, edited_bar):
                    self.assertEqual(backup.read_bytes(), content)
                if content in retired or content is None:
                    self.assertFalse(old.is_symlink())
                    self.assertFalse(old.exists())
                    self.assertFalse(enabled.is_symlink())
                    self.assertEqual(self.log.read_text(), "--user disable --now sway-bar.service\n")
                else:
                    self.assertFalse(self.log.exists())
                    self.assertTrue(enabled.is_symlink())
                    self.assertEqual(old.read_bytes(), content)
                    self.assertIn("install.legacy_kept", result.stderr)

    def test_legacy_backup_never_goes_into_or_over_an_existing_one(self):
        functions = "\n".join(self.function(name) for name in LEGACY_FUNCTIONS)
        branch = self.source[self.source.index("old_path=$unit_dir/$legacy_unit"):self.source.index('if ! cmp -s -- "$root/systemd/$unit"')]
        old = self.unit_dir / "sway-bar.service"
        backup = self.unit_dir / "sway-bar.service.swayshell.bak"
        edited = RENAMED_UNIT + b"Environment=MINE=1\n"
        for kind in ("directory", "file"):
            with self.subTest(kind=kind):
                if kind == "directory":
                    backup.mkdir()
                else:
                    backup.write_bytes(b"first copy")
                old.write_bytes(edited)
                result = self.run_shell(functions + "\n" + branch)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertFalse(old.exists())
                copies = list(self.unit_dir.glob(backup.name + ".*"))
                self.assertEqual([copy.read_bytes() for copy in copies], [edited])
                self.assertIn(str(copies[0]), result.stdout + result.stderr)
                if kind == "directory":
                    self.assertEqual(list(backup.iterdir()), [])
                    backup.rmdir()
                else:
                    self.assertEqual(backup.read_bytes(), b"first copy")
                    backup.unlink()
                copies[0].unlink()

    def test_orphan_enablement_links_are_removed_only_for_legacy_target(self):
        functions = "\n".join(self.function(name) for name in LEGACY_FUNCTIONS)
        branch = self.source[self.source.index("old_path=$unit_dir/$legacy_unit"):self.source.index('if ! cmp -s -- "$root/systemd/$unit"')]
        for suffix in ("wants", "requires"):
            directory = self.unit_dir / f"session.target.{suffix}"
            directory.mkdir()
            owned = directory / "sway-bar.service"
            owned.symlink_to("../sway-bar.service")
            foreign_dir = self.unit_dir / f"other.target.{suffix}"
            foreign_dir.mkdir()
            foreign = foreign_dir / owned.name
            foreign.symlink_to("../other.service")
            regular_dir = self.unit_dir / f"regular.target.{suffix}"
            regular_dir.mkdir()
            regular = regular_dir / owned.name
            regular.write_bytes(b"foreign")
            result = self.run_shell(functions + "\n" + branch)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(owned.is_symlink())
            self.assertTrue(foreign.is_symlink())
            self.assertEqual(regular.read_bytes(), b"foreign")
            self.assertFalse(self.log.exists())

    def test_previous_unit_match_uses_explicit_path(self):
        old = self.unit_dir / "sway-bar.service"
        old.write_text("WorkingDirectory=%E/swayshell/app\n"
                       "ExecStart=quickshell --no-color -p %E/swayshell/app/shell/shell.qml\n")
        result = self.run_shell(self.function("matches_previous_unit") +
                                '\nmatches_previous_unit "$unit_dir/$legacy_unit"')
        self.assertEqual(result.returncode, 0, result.stderr)
        # The units written when the project was still called sway-bar load %E/sway-bar/app.
        for content in OLD_BAR_UNITS:
            old.write_bytes(content)
            result = self.run_shell(self.function("matches_previous_unit") +
                                    '\nmatches_previous_unit "$unit_dir/$legacy_unit"')
            self.assertEqual(result.returncode, 0, result.stderr)
        # A working directory of one name with the program of the other is not any of ours.
        old.write_text("WorkingDirectory=%E/sway-bar/app\n"
                       "ExecStart=quickshell --no-color -p %E/swayshell/app/shell/shell.qml\n")
        result = self.run_shell(self.function("matches_previous_unit") +
                                '\nmatches_previous_unit "$unit_dir/$legacy_unit"')
        self.assertEqual(result.returncode, 1, result.stderr)

        unrelated = self.unit_dir / "unrelated.service"
        unrelated.write_text("[Service]\nExecStart=/usr/bin/sleep infinity\n")
        result = self.run_shell(self.function("matches_previous_unit") +
                                '\nunit_path=$unit_dir/$legacy_unit\n'
                                'matches_previous_unit "$unit_dir/unrelated.service"')
        self.assertEqual(result.returncode, 1, result.stderr)


if __name__ == "__main__":
    unittest.main()
