import contextlib
import glob
import io
import json
import os
import pty
import re
import runpy
import select
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import ClassVar
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit.profile_env import isolated_environment

sys.path.insert(0, str(ROOT / "lib"))
from tests.unit.probe_process import popen_in_group, run_in_group
from tests.unit.test_install_ownership import OLD_BAR_UNITS

from swayshell import shell_update
from swayshell.foot_theme import stub_ini, theme_ini
from swayshell.sway_config import MAX_CONFIG_FILES, MAX_GLOB_MATCHES


def mark_function_source():
    """The complete_mark_path function of scripts/install.sh, to run it on its own."""
    lines = (ROOT / "scripts/install.sh").read_text(encoding="utf-8").splitlines(keepends=True)
    first = lines.index("complete_mark_path() {\n")
    last = lines.index("}\n", first)
    return "".join(lines[first:last + 1])


def shell_functions(*names):
    """The named functions of scripts/install.sh (a `{ }` or `( )` body), to run them on their own."""
    lines = (ROOT / "scripts/install.sh").read_text(encoding="utf-8").splitlines(keepends=True)
    parts = []
    for name in names:
        first = next(index for index, line in enumerate(lines) if line.startswith(f"{name}() "))
        closing = "}\n" if lines[first].rstrip().endswith("{") else ")\n"
        parts.append("".join(lines[first:lines.index(closing, first) + 1]))
    return "\n".join(parts)

# Executables of the base system the installer already requires (systemd, coreutils, util-linux,
# PAM, bash), so they need no package of their own.
BASE_SYSTEM = {
    "bash", "busctl", "env", "find", "flock", "id", "install", "journalctl", "rm", "stat", "systemctl",
    "swayshellctl", "systemd-escape", "systemd-run", "test", "timedatectl", "top", "unix_chkpwd", "uptime",
}
# Executables owned by the start menu catalogs (distribution package manager, mise, npm), by the
# user's own choice, or by drivers. swayshell detects them and hides what needs them when absent,
# except nvidia-smi: it is not detected, the gpu module runs it only if its settings declare it.
# g++ and pkg-config only mark that a module setup recipe (lib/swayshell/module_setup.py) still has to
# install its Fedora packages, when the person asks for that module.
CATALOG_MANAGED = {
    "g++", "pkg-config",
    "apt", "apt-get", "dnf", "dnf5", "lutris", "makepkg", "mise", "npm", "nvidia-smi", "pacman",
    "pacman-conf", "paccache", "paru", "rpm", "sshd", "sudo", "ufw", "umu-run", "xdg-terminal-exec",
    "yay", "xfconf-query", "google-chrome", "google-chrome-stable", "google-chrome-beta",
    "google-chrome-unstable", "brave", "brave-browser", "brave-browser-stable",
    "brave-browser-beta", "brave-browser-nightly", "chromium-browser", "python3", "qs",
    "nautilus", "waydroid",
}
# Runs scripts/udev_helper_setup.py with its privileged programs and system paths replaced by REDIRECTED, which
# setUp writes above this text: the program names them by full path, out of reach of a fake in PATH (#644).
UDEV_HELPER_SHIM = """\
import importlib.util
import sys

spec = importlib.util.spec_from_file_location("udev_helper_setup", sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
for name, value in REDIRECTED.items():
    getattr(module, name)  # a renamed constant must fail here, not fall back to the real system
    setattr(module, name, value)
# The default of this argument was bound to the real folder when the function was defined.
module.installed_paths.__defaults__ = (module.RULES_DIRECTORY,)
sys.exit(module.main(sys.argv[2:]))
"""
# Catalog browsers without a distribution package (executable -> catalog key): the start menu gets them
# from Flathub when the person asks. A test checks that the catalog still declares them that way.
FLATHUB_BROWSERS = {"zen-browser": "zen", "microsoft-edge-stable": "edge"}
# Catalog browsers packaged by Arch only (executable -> (catalog key, Arch package)): Flathub on Fedora.
ARCH_ONLY_BROWSERS = {"librewolf": ("librewolf", "librewolf"), "vivaldi-stable": ("vivaldi", "vivaldi")}
# Executable name -> key of the installer package maps when they differ.
PACKAGE_KEY = {
    "ntfs-3g.probe": "ntfs-3g", "mount.ntfs": "ntfs-3g",
    "bluetoothctl": "bluez", "wlsunset": "nightlight", "gammastep": "nightlight", "swaymsg": "sway",
    "xdg-settings": "xdg-mime",
}
# A published swayshell-polkit.service, byte for byte: its SHA-256 is one of units.SHIPPED.
PREVIOUS_AGENT_UNIT = b"""\
[Unit]
Description=swayshell authentication agent
PartOf=sway-session.target
After=graphical-session-pre.target
StartLimitIntervalSec=30
StartLimitBurst=5

[Service]
Type=exec
WorkingDirectory=%E/swayshell/app
ExecCondition=/usr/bin/test -S ${SWAYSOCK}
ExecStart=/usr/bin/quickshell --no-color -p %E/swayshell/app/shell/polkit.qml
Restart=on-failure
RestartSec=2
# The setuid authentication helper requires the host user namespace and mounts.
# Do not add namespace sandboxing or options that imply NoNewPrivileges here.
NoNewPrivileges=no
UMask=0077
LimitCORE=0

[Install]
WantedBy=sway-session.target
"""


class InstallTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.config_home = self.home / "config"
        self.state_home = self.home / "state"
        # Where install.sh writes the mark of a finished installation: fixed, whatever XDG_STATE_HOME says.
        self.mark = self.home / ".local/state/swayshell/instalacion-completa"
        self.env = {
            **isolated_environment(self.home),
            "XDG_CONFIG_HOME": str(self.config_home),
            "XDG_STATE_HOME": str(self.state_home),
            "XDG_CACHE_HOME": str(self.home / "cache"),
        }
        self.env["SHELL"] = "/bin/bash"
        # What the login block reads to tell a console from a remote or nested session: never the host's.
        for name in ("KMS_START_SCRIPT", "TMUX", "STY", "ZELLIJ", "SSH_CONNECTION", "SWAYSHELL_AUTOSTART"):
            self.env.pop(name, None)
        # The texts of the installer follow the system language: fix it, whatever the host speaks, and
        # drop what would override LANG. A test that checks another language sets it on purpose.
        self.env.pop("LC_ALL", None)
        self.env.pop("LC_MESSAGES", None)
        self.env["LANG"] = "es_ES.UTF-8"
        self.tools = self.home / "bin"
        self.tools.mkdir()
        self.log = self.home / "systemctl.log"
        # On an Arch host the installer asks pacman about packages: answer "installed" instead of the
        # host's database. Kept apart from tools, so a PATH of tools alone still has no package manager.
        self.package_db = self.home / "package-db"
        self.package_db.mkdir()
        pacman = self.package_db / "pacman"
        pacman.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        pacman.chmod(0o700)
        self.isolate_privileges()
        self.env["PATH"] = os.pathsep.join((str(self.tools), str(self.guard), str(self.package_db), os.defpath))
        self.executable("quickshell", "exit 1\n")
        self.executable("sway", "exit 0\n")
        self.executable("swaybg", "exit 0\n")
        self.executable("foot", "exit 0\n")
        # Never reach the real sudo from a test: with a terminal as stdin its password prompt
        # discards the answer typed ahead for the next question.
        self.executable("sudo", "exit 1\n")
        self.executable("fc-list", 'printf "Cascadia Mono NF\\nNoto Sans Symbols 2\\n"\n')
        self.executable("swaymsg", 'printf "%s\\n" "$*" >> "$HOME/swaymsg.log"\n')
        self.executable("pgrep", '[ -f "$HOME/waybar-running" ]\n')
        self.executable(
            "systemctl",
            # Bluetooth is left out of the log: these tests are about the shell's own units.
            'case "$*" in *" bluetooth.service") exit 0 ;; esac\n'
            # Left out of the log too, and active unless a test says otherwise: the installer then never
            # looks for the session script of sway-systemd on this computer.
            'if [ "$*" = "--user is-active --quiet sway-session.target" ]; then '
            '[ ! -f "$HOME/target-inactive" ]; exit $?; fi\n'
            'printf "%s\\n" "$*" >> "$HOME/systemctl.log"\n'
            'if [ "$*" = "is-active --quiet display-manager.service" ]; then '
            '[ -f "$HOME/display-manager" ]; exit $?; fi\n'
            'case "$2" in\n'
            '  is-active) [ -f "$HOME/active" ] && exit 0; exit 3 ;;\n'
            '  list-unit-files) [ "$#" = 4 ] || exit 1; '
            'if [ -f "$HOME/enabled" ]; then printf "swayshell.service enabled disabled\\n"; fi ;;\n'
            '  disable) if [ -f "$HOME/disable-fails" ]; then exit 1; fi; '
            'if [ "$*" = "--user disable --now sway-bar.service" ]; then '
            'if [ -L "$XDG_CONFIG_HOME/systemd/user/sway-bar.service" ]; then exit 1; fi; '
            'rm -f -- "$XDG_CONFIG_HOME/systemd/user/sway-session.target.wants/sway-bar.service"; fi ;;\n'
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

    def isolate_privileges(self):
        """Keep the installer off the real sudo and pkexec and off the udev helper of this computer.

        The `python3` of this folder, which the installer takes from PATH, runs udev_helper_setup.py through
        UDEV_HELPER_SHIM; every other call goes unchanged to the interpreter the PATH would have given.
        """
        self.guard = self.home / "guard"
        self.guard.mkdir()
        self.system = self.home / "system"
        self.privileged_log = self.home / "privileged.log"
        shim = self.guard / "udev_helper_shim.py"
        redirected = {
            "SUDO": str(self.guard / "sudo"),
            "PKEXEC": str(self.guard / "pkexec"),
            "HELPER_TARGET": str(self.system / "usr/libexec/swayshell/udev-uaccess"),
            "POLICY_TARGET": str(self.system / "usr/share/polkit-1/actions/org.swayshell.udev-uaccess.policy"),
            "RULES_DIRECTORY": str(self.system / "etc/udev/rules.d"),
        }
        shim.write_text(f"REDIRECTED = {redirected!r}\n{UDEV_HELPER_SHIM}", encoding="utf-8")
        refuse = f'printf "%s\\n" "$0" "$@" >> {shlex.quote(str(self.privileged_log))}\nexit 1\n'
        python = shlex.quote(shutil.which("python3", path=os.defpath) or sys.executable)
        scripts = {
            "sudo": refuse,
            "pkexec": refuse,
            "python3": (
                'options=\n'
                'while :; do case ${1-} in -I|-B|-IB) options="$options $1"; shift ;; *) break ;; esac; done\n'
                'case ${1-} in\n'
                f'  */scripts/udev_helper_setup.py) exec {python} $options {shlex.quote(str(shim))} "$@" ;;\n'
                'esac\n'
                f'exec {python} $options "$@"\n'
            ),
        }
        for name, script in scripts.items():
            path = self.guard / name
            path.write_text("#!/bin/sh\n" + script, encoding="utf-8")
            path.chmod(0o700)

    def run_command(self, path, *args, cwd=None):
        # No stdin and no controlling terminal: the installer also asks through /dev/tty.
        return run_in_group([str(path), *args], cwd=cwd, env=self.env, timeout=60)

    def install(self, *args, cwd=None):
        return self.run_command(ROOT / "scripts/install.sh", *args, cwd=cwd)

    def install_with_login_answer(self, answer, typed_ahead=b"", options=("--yes",), cwd=None):
        """Run the installer in a terminal and type the answer once the tty1 question is on screen."""
        return self.run_with_answer([str(ROOT / "scripts/install.sh"), *options], answer, b"(tty1)? [S/n]",
                                    typed_ahead, cwd=cwd)

    def run_with_answer(self, command, answer, question, typed_ahead=b"", cwd=None):
        """Run the command in a terminal and type the answer once the question is on screen."""
        master, terminal = pty.openpty()
        try:
            os.write(master, typed_ahead)
            with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
                with popen_in_group(command, stdin=terminal, stdout=out, stderr=err, env=self.env,
                                    cwd=cwd) as process:
                    # Only a hung run gets this far: wide enough for a loaded CI runner.
                    deadline = time.monotonic() + 60
                    while process.poll() is None and time.monotonic() < deadline:
                        if answer and question in os.pread(err.fileno(), 1 << 20, 0):
                            os.write(master, answer)
                            answer = b""
                        time.sleep(0.02)
                    process.wait(timeout=max(0.1, deadline - time.monotonic()))
                out.seek(0)
                err.seek(0)
                return subprocess.CompletedProcess(command, process.returncode,
                                                   out.read().decode(), err.read().decode())
        finally:
            os.close(terminal)
            os.close(master)

    def cli(self, *args):
        return self.run_command(ROOT / "bin/swayshellctl", *args)

    def git(self, directory, *args):
        environment = {"PATH": os.defpath, "HOME": str(self.home), "LC_ALL": "C",
                       "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"}
        result = run_in_group(
            [shell_update.GIT, "-C", str(directory), "-c", "user.name=test", "-c", "user.email=test@example.invalid",
             "-c", "commit.gpgsign=false", *args],
            env=environment, timeout=60,
        )
        result.check_returncode()
        return result.stdout

    def release_source(self):
        """A repository with the project's files at a commit tagged v0.1.119, and a later untagged commit."""
        source = self.home / "release-source"
        for name in filter(None, self.git(ROOT, "ls-files", "-co", "--exclude-standard", "-z").split("\0")):
            origin = ROOT / name
            if origin.is_file() or origin.is_symlink():
                (source / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(origin, source / name, follow_symlinks=False)
        self.git(source, "init", "-q", "-b", "main")
        self.git(source, "add", "-A")
        self.git(source, "commit", "-q", "-m", "release")
        self.git(source, "tag", "v0.1.119")
        self.git(source, "commit", "-q", "--allow-empty", "-m", "after the release")
        return source

    def latest_clone(self, destination):
        """A clone as the quick install makes it now: `git clone --depth 1`, no tag, so it is on main."""
        source = self.release_source()
        destination.parent.mkdir(parents=True, exist_ok=True)
        self.git(self.home, "clone", "-q", "--depth", "1", f"file://{source}", str(destination))
        self.git(destination, "config", "remote.origin.url", shell_update.ORIGIN)
        return destination

    def release_clone(self, destination, *, detached_untagged=False):
        """A clone at a release tag, as an earlier quick install made it, with the official origin URL."""
        source = self.release_source()
        destination.parent.mkdir(parents=True, exist_ok=True)
        if detached_untagged:
            self.git(self.home, "clone", "-q", "--branch", "v0.1.119", f"file://{source}", str(destination))
            self.git(destination, "checkout", "-q", "--detach", self.git(source, "rev-parse", "HEAD").strip())
        else:
            self.git(self.home, "clone", "-q", "--depth", "1", "--branch", "v0.1.119",
                     f"file://{source}", str(destination))
        self.git(destination, "config", "remote.origin.url", shell_update.ORIGIN)
        return destination

    def accepted_by_updates(self, clone):
        """What the menu update and the bootstrap require: a branch tracking origin, with nothing modified."""
        return shell_update.checkout_state(shell_update.locate(clone))

    def test_quick_install_clone_is_already_on_main_tracking_origin_and_stays_so(self):
        clone = self.latest_clone(self.home / ".local/share/swayshell-src")
        self.assertEqual(self.git(clone, "symbolic-ref", "-q", "HEAD").strip(), "refs/heads/main")
        before = self.accepted_by_updates(clone)
        self.assertEqual(before[:2], ("refs/heads/main", "refs/heads/main"))
        result = self.run_command(clone / "scripts/install.sh", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.git(clone, "symbolic-ref", "-q", "HEAD").strip(), "refs/heads/main")
        self.assertEqual(self.accepted_by_updates(clone), before)
        self.assertEqual(self.git(clone, "branch", "--list").split(), ["*", "main"])

    def test_release_clone_is_not_accepted_for_updates_before_the_installer_runs(self):
        clone = self.release_clone(self.home / ".local/share/swayshell-src")
        self.assertEqual(self.git(clone, "branch", "--show-current").strip(), "")
        with self.assertRaises(shell_update.UpdateError):
            self.accepted_by_updates(clone)

    def test_installer_leaves_a_release_tag_clone_on_main_tracking_origin(self):
        clone = self.release_clone(self.home / ".local/share/swayshell-src")
        result = self.run_command(clone / "scripts/install.sh", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.git(clone, "symbolic-ref", "-q", "HEAD").strip(), "refs/heads/main")
        ref, upstream, head = self.accepted_by_updates(clone)
        self.assertEqual((ref, upstream), ("refs/heads/main", "refs/heads/main"))
        self.assertEqual(head, self.git(clone, "rev-parse", "HEAD").strip())
        self.assertEqual(self.git(clone, "describe", "--tags", "--exact-match", "HEAD").strip(), "v0.1.119")
        # Running it again changes nothing.
        self.assertEqual(self.run_command(clone / "scripts/install.sh", "--yes").returncode, 0)
        self.assertEqual(self.accepted_by_updates(clone), (ref, upstream, head))

    def test_dry_run_does_not_touch_a_release_tag_clone(self):
        clone = self.release_clone(self.home / ".local/share/swayshell-src")
        result = self.run_command(clone / "scripts/install.sh", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.git(clone, "branch", "--show-current").strip(), "")

    def test_clone_without_an_exact_release_tag_stays_rejected(self):
        clone = self.release_clone(self.home / ".local/share/swayshell-src", detached_untagged=True)
        result = self.run_command(clone / "scripts/install.sh", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.git(clone, "branch", "--show-current").strip(), "")
        self.assertEqual(self.git(clone, "branch", "--list", "main").strip(), "")
        with self.assertRaises(shell_update.UpdateError):
            self.accepted_by_updates(clone)

    def test_a_release_clone_outside_the_official_source_path_stays_untouched(self):
        clone = self.release_clone(self.home / "elsewhere/swayshell")
        result = self.run_command(clone / "scripts/install.sh", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.git(clone, "branch", "--show-current").strip(), "")
        self.assertEqual(self.git(clone, "branch", "--list", "main").strip(), "")

    def test_parent_links_outside_home_are_rejected_before_writes(self):
        with tempfile.TemporaryDirectory() as outside:
            external = Path(outside)
            sentinel = external / "sentinel"
            sentinel.write_bytes(b"unchanged")
            for relative in ("config", ".local", "state", "config/systemd", "config/swayshell"):
                with self.subTest(parent=relative):
                    link = self.home / relative
                    link.parent.mkdir(parents=True, exist_ok=True)
                    link.symlink_to(external, target_is_directory=True)
                    for arguments in (("--yes",), ("--dry-run",), ("--uninstall",)):
                        result = self.install(*arguments)
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn("fuera de HOME", result.stderr)
                        self.assertEqual(list(external.iterdir()), [sentinel])
                        self.assertEqual(sentinel.read_bytes(), b"unchanged")
                        self.assertFalse(self.log.exists())
                    link.unlink()

    def test_data_home_outside_home_is_rejected_before_writes(self):
        with tempfile.TemporaryDirectory() as outside:
            external = Path(outside)
            sentinel = external / "sentinel"
            sentinel.write_bytes(b"unchanged")
            self.env["XDG_DATA_HOME"] = str(external)
            for arguments in (("--yes",), ("--dry-run",), ("--uninstall",)):
                with self.subTest(arguments=arguments):
                    result = self.install(*arguments)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("fuera de HOME", result.stderr)
                    self.assertIn(str(external), result.stderr)
                    self.assertEqual(list(external.iterdir()), [sentinel])
                    self.assertEqual(sentinel.read_bytes(), b"unchanged")
                    self.assertFalse(self.log.exists())

    def test_data_destinations_linked_outside_home_are_rejected_before_writes(self):
        data_home = self.home / "data"
        self.env["XDG_DATA_HOME"] = str(data_home)
        with tempfile.TemporaryDirectory() as outside:
            external = Path(outside)
            sentinel = external / "sentinel"
            sentinel.write_bytes(b"unchanged")
            for relative in ("applications", "thumbnailers", "swayshell"):
                with self.subTest(parent=relative):
                    link = data_home / relative
                    link.parent.mkdir(parents=True, exist_ok=True)
                    link.symlink_to(external, target_is_directory=True)
                    self.assert_rejected_before_writes(external, sentinel)
                    link.unlink()
            for relative in ("applications/swayshell-run-exe.desktop", "thumbnailers/swayshell-exe.thumbnailer",
                             "swayshell/swayshell-run-exe.sh", "applications/swayshell-apk.desktop"):
                with self.subTest(file=relative):
                    link = data_home / relative
                    link.parent.mkdir(parents=True, exist_ok=True)
                    link.symlink_to(sentinel)
                    self.assert_rejected_before_writes(external, sentinel)
                    link.unlink()

    def test_legacy_and_configuration_files_linked_outside_home_are_rejected_before_writes(self):
        self.env["XDG_DATA_HOME"] = str(self.home / "data")
        with tempfile.TemporaryDirectory() as outside:
            external = Path(outside)
            sentinel = external / "sentinel"
            sentinel.write_bytes(b"unchanged")
            for base, relative in ((self.home / ".local/share", "swayshell/swayshell-run-exe.sh"),
                                   (self.home / ".local/share", "applications/swayshell-run-exe.desktop"),
                                   (self.config_home, "mimeapps.list"),
                                   (self.config_home, "sway-mimeapps.list"),
                                   (self.config_home, "swayshell/exe-handler-opt-out"),
                                   (self.config_home, "swayshell/exe-thumbnails-opt-out")):
                with self.subTest(file=relative, base=base):
                    link = base / relative
                    link.parent.mkdir(parents=True, exist_ok=True)
                    link.symlink_to(sentinel)
                    self.assert_rejected_before_writes(external, sentinel)
                    link.unlink()

    def assert_rejected_before_writes(self, external, sentinel):
        for arguments in (("--yes",), ("--dry-run",), ("--uninstall",)):
            with self.subTest(arguments=arguments):
                result = self.install(*arguments)
                self.assertNotEqual(result.returncode, 0, arguments)
                self.assertIn("fuera de HOME", result.stderr)
                self.assertEqual(list(external.iterdir()), [sentinel])
                self.assertEqual(sentinel.read_bytes(), b"unchanged")
                self.assertFalse(self.log.exists())

    def test_legacy_folders_linked_outside_home_are_rejected_before_writes(self):
        self.env["XDG_DATA_HOME"] = str(self.home / "data")
        legacy = self.home / ".local/share"
        legacy.mkdir(parents=True)
        with tempfile.TemporaryDirectory() as outside:
            external = Path(outside)
            sentinel = external / "sentinel"
            sentinel.write_bytes(b"unchanged")
            for relative in ("swayshell", "applications"):
                with self.subTest(folder=relative):
                    link = legacy / relative
                    link.symlink_to(external, target_is_directory=True)
                    self.assert_rejected_before_writes(external, sentinel)
                    link.unlink()

    def test_default_data_home_linked_outside_home_is_rejected_before_writes(self):
        # XDG_DATA_HOME unset, empty or relative falls back to ~/.local/share.
        legacy = self.home / ".local/share"
        legacy.parent.mkdir(parents=True)
        with tempfile.TemporaryDirectory() as outside:
            external = Path(outside)
            sentinel = external / "sentinel"
            sentinel.write_bytes(b"unchanged")
            for value in (None, "", "relative-data"):
                with self.subTest(xdg_data_home=value):
                    self.env.pop("XDG_DATA_HOME", None)
                    if value is not None:
                        self.env["XDG_DATA_HOME"] = value
                    legacy.symlink_to(external, target_is_directory=True)
                    self.assert_rejected_before_writes(external, sentinel)
                    legacy.unlink()
                    # "thumbnailers" is data-only: no legacy path of install.sh covers it, so this
                    # proves the fallback itself.
                    for relative in ("swayshell", "applications", "thumbnailers"):
                        with self.subTest(xdg_data_home=value, folder=relative):
                            link = legacy / relative
                            link.parent.mkdir(exist_ok=True)
                            link.symlink_to(external, target_is_directory=True)
                            self.assert_rejected_before_writes(external, sentinel)
                            link.unlink()
                            legacy.rmdir()

    def test_relative_data_home_falls_back_to_the_default_folder(self):
        self.env["XDG_DATA_HOME"] = "relative-data"
        # The working folder is outside HOME: if xdg() kept the relative value, the data folder
        # would resolve there and be rejected as outside HOME.
        with tempfile.TemporaryDirectory() as outside:
            working = Path(outside)
            result = self.install("--dry-run", cwd=working)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn("fuera de HOME", result.stderr)
            self.assertEqual(list(working.iterdir()), [])
        self.assertFalse((self.home / "relative-data").exists())

    def test_mark_and_nautilus_folders_linked_outside_home_are_rejected_before_writes(self):
        # The mark is below ~/.local/state whatever XDG_STATE_HOME says, and gtk-appearance.py links
        # the Nautilus extension below the data home.
        self.env["XDG_DATA_HOME"] = str(self.home / "data")
        with tempfile.TemporaryDirectory() as outside:
            external = Path(outside)
            sentinel = external / "sentinel"
            sentinel.write_bytes(b"unchanged")
            for relative in (".local/state", "data/nautilus-python"):
                with self.subTest(folder=relative):
                    link = self.home / relative
                    link.parent.mkdir(parents=True, exist_ok=True)
                    link.symlink_to(external, target_is_directory=True)
                    self.assert_rejected_before_writes(external, sentinel)
                    link.unlink()

    def test_data_home_inside_home_stays_supported(self):
        self.env["XDG_DATA_HOME"] = str(self.home / "data")
        result = self.install("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("fuera de HOME", result.stderr)

    def test_data_links_inside_home_stay_supported(self):
        data_home = self.home / "data"
        actual = self.home / "dotfiles/applications"
        actual.mkdir(parents=True)
        data_home.mkdir()
        (data_home / "applications").symlink_to(actual, target_is_directory=True)
        self.env["XDG_DATA_HOME"] = str(data_home)
        result = self.install("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("fuera de HOME", result.stderr)
        self.assertIn(str(actual), result.stdout)

    def test_destination_errors_use_configured_language(self):
        with tempfile.TemporaryDirectory() as outside:
            self.config_home.mkdir()
            settings = self.config_home / "swayshell/config.json"
            settings.parent.mkdir()
            link = self.config_home / "sway"
            link.symlink_to(outside, target_is_directory=True)
            for language, message in (("es", "Destino fuera de HOME"),
                                      ("en", "Destination outside HOME")):
                settings.write_text(f'{{"lang": "{language}"}}')
                result = self.install("--dry-run")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertEqual(list(Path(outside).iterdir()), [])

    def test_internal_parent_link_stays_supported_and_dry_run_does_not_write(self):
        actual = self.home / "dotfiles"
        actual.mkdir()
        self.config_home.symlink_to(actual, target_is_directory=True)
        before = set(actual.rglob("*"))
        result = self.install("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(actual), result.stdout)
        self.assertEqual(set(actual.rglob("*")), before)
        for _ in range(2):
            result = self.install("--yes")
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.cli_link.is_symlink())
        self.assertTrue((actual / "swayshell/app").is_symlink())

    def test_service_prepare_registers_and_persists_window_rules_on_existing_install(self):
        result = self.cli("apply", "--if-missing")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.sway_config.parent.mkdir(parents=True)
        self.sway_config.write_text(
            '# BEGIN swayshell (scripts/install.sh)\nfor_window [app_id="^swayshell-maintenance$"] floating enable\n'
            'for_window [app_id="^swayshell-(task-manager|system-information)$"] border pixel\n'
            '# END swayshell (scripts/install.sh)\n',
        )
        socket_path = self.home / "sway.sock"
        os.mknod(socket_path, stat.S_IFSOCK | 0o600)
        self.env.update(SWAYSOCK=str(socket_path), WAYLAND_DISPLAY="wayland-test")
        # Every call is logged: a query to find the configuration file would show up as an extra line.
        self.executable("swaymsg", 'printf "%s\\n" "$*" >> "$HOME/swaymsg.log"\n')
        expected = [
            'for_window [app_id="^swayshell-about$"] floating enable',
            'for_window [app_id="^swayshell-maintenance(-[a-z-]+)?$"] floating enable',
            'for_window [app_id="^swayshell-(task-manager|system-information)$"] floating enable',
            'for_window [app_id="^swayshell-(maintenance-[a-z-]+|task-manager|system-information)$"] border csd',
            'for_window [app_id="^swayshell-windows-vm$"] floating disable',
            'for_window [class="^swayshell-windows-vm$"] floating disable',
        ]
        versions = []
        for _ in range(2):
            result = self.cli("apply", "--if-missing")
            self.assertEqual(result.returncode, 0, result.stderr)
            rules = self.sway_config.read_text().splitlines()
            self.assertEqual(rules, ["# BEGIN swayshell (scripts/install.sh)", *expected,
                                     "# END swayshell (scripts/install.sh)"])
            version = self.sway_config.stat()
            versions.append((version.st_ino, version.st_mtime_ns))
        # The second start finds the rules in place and does not write the user's file again.
        self.assertEqual(versions[0], versions[1])
        self.assertEqual((self.home / "swaymsg.log").read_text().splitlines(), ["-q " + "; ".join(expected)] * 2)

    def test_files_sends_open_thispc_to_the_active_shell(self):
        self.executable("quickshell", 'printf "%s\\n" "$@" > "$HOME/qs.args"\n')
        result = self.cli("files")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.home / "qs.args").read_text().splitlines(), [
            "ipc", "-p", str(ROOT / "shell/shell.qml"), "call", "swayshell", "open", "thispc",
        ])
        self.assertFalse(self.state_path.exists())

    def test_task_manager_sends_open_to_the_active_shell(self):
        self.executable("quickshell", 'printf "%s\\n" "$@" > "$HOME/qs.args"\n')
        result = self.cli("task-manager")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.home / "qs.args").read_text().splitlines(), [
            "ipc", "-p", str(ROOT / "shell/shell.qml"), "call", "swayshell", "open", "task-manager",
        ])
        self.assertFalse(self.state_path.exists())

    def test_task_view_toggles_through_the_shell_and_reports_other_themes(self):
        self.executable("quickshell", 'printf "%s\\n" "$@" > "$HOME/qs.args"\necho true\n')
        result = self.cli("task-view")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.home / "qs.args").read_text().splitlines(), [
            "ipc", "-p", str(ROOT / "shell/shell.qml"), "call", "swayshell", "toggleTaskView",
        ])
        self.executable("quickshell", "echo false\n")
        result = self.cli("task-view")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Crystalshell", result.stderr)
        self.assertFalse(self.state_path.exists())

    def test_super_release_bindings_send_startmenu_toggle_ipc(self):
        config = (ROOT / "config/sway-base.conf").read_text().splitlines()
        for key in ("Super_L", "Super_R"):
            self.assertIn(f"bindsym --release {key} exec --no-startup-id ~/.local/bin/swayshell-keys startmenu", config)
        self.assertIn("bindsym $mod+Return exec $term", config)
        self.executable("quickshell", 'printf "%s\\n" "$@" > "$HOME/qs.args"\n')
        result = self.cli("startmenu")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.home / "qs.args").read_text().splitlines(), [
            "ipc", "-p", str(ROOT / "shell/shell.qml"), "call", "swayshell", "toggleStartMenu",
        ])
        self.assertFalse(self.state_path.exists())

    def test_emergency_launcher_runs_without_shell_and_is_safe_when_missing(self):
        lines = (ROOT / "config/sway-base.conf").read_text().splitlines()
        binding, = [line for line in lines if line.startswith("bindsym $mod+d exec ")]
        command = binding.removeprefix("bindsym $mod+d exec ")
        # An isolated PATH has neither swayshell nor quickshell, as in a stopped session.
        (self.tools / "quickshell").unlink()
        environment = {**self.env, "PATH": str(self.tools)}
        self.executable("fuzzel", 'printf launched > "$HOME/fuzzel.log"\n')
        result = run_in_group(["/bin/sh", "-c", command], env=environment, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.home / "fuzzel.log").read_text(), "launched")
        (self.tools / "fuzzel").unlink()
        (self.home / "fuzzel.log").unlink()
        result = run_in_group(["/bin/sh", "-c", command], env=environment, timeout=5)
        self.assertEqual(result.stderr, "")
        self.assertFalse((self.home / "fuzzel.log").exists())

    def test_fuzzel_package_is_mapped_on_both_distributions(self):
        maps = self.package_maps()
        self.assertEqual(len(maps), 2)
        for package_map in maps:
            self.assertEqual(package_map.get("fuzzel"), "fuzzel")

    def test_portal_config_is_seeded_privately_and_preserves_user_changes(self):
        previous_umask = os.umask(0o022)
        try:
            result = self.install("--yes", "--no-reload")
        finally:
            os.umask(previous_umask)
        self.assertEqual(result.returncode, 0, result.stderr)
        path = self.config_home / "xdg-desktop-portal/sway-portals.conf"
        self.assertEqual(path.read_bytes(), (ROOT / "config/sway-portals.conf").read_bytes())
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
        path.write_text("[preferred]\ndefault=gtk\n")
        result = self.install("--yes", "--no-reload")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(path.read_text(), "[preferred]\ndefault=gtk\n")
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(path.read_text(), "[preferred]\ndefault=gtk\n")

    def test_portal_config_preserves_dangling_user_symlink(self):
        path = self.config_home / "xdg-desktop-portal/sway-portals.conf"
        path.parent.mkdir(parents=True)
        target = self.home / "custom-portals.conf"
        path.symlink_to(target)
        result = self.install("--yes", "--no-reload")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(path.is_symlink())
        self.assertEqual(path.readlink(), target)
        self.assertFalse(target.exists())

    def test_portal_config_dry_run_does_not_create_directory(self):
        result = self.install("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.config_home / "xdg-desktop-portal").exists())

    def test_uninstall_removes_the_portal_configuration_only_when_it_is_the_one_installed(self):
        path = self.config_home / "xdg-desktop-portal/sway-portals.conf"
        shipped = (ROOT / "config/sway-portals.conf").read_bytes()
        self.assertEqual(self.install("--yes", "--no-reload").returncode, 0)
        self.assertEqual(path.read_bytes(), shipped)
        dry = self.install("--uninstall", "--dry-run")
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertTrue(self.said("install.dry_uninstall_portal", dry.stdout, path=path), dry.stdout)
        self.assertEqual(path.read_bytes(), shipped)
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.said("install.portal_removed", result.stdout, path=path), result.stdout)
        self.assertFalse(path.exists())
        # The folder may hold the user's other portal files: it stays.
        self.assertTrue(path.parent.is_dir())
        # A second uninstall has nothing to say about it.
        again = self.install("--uninstall")
        self.assertEqual(again.returncode, 0, again.stderr)
        for key in ("install.portal_removed", "install.portal_kept"):
            for text in (again.stdout, again.stderr):
                self.assertFalse(self.said(key, text, path=path), text)

    def test_uninstall_removes_the_nautilus_terminal_link_only_when_it_is_ours(self):
        ours = ROOT / "scripts/nautilus-terminal.py"
        mine = self.home / "mine.py"
        for name, data_home, target, kept in (("ours", "data", ours, False),
                                              ("ours, in the default folder", None, ours, False),
                                              ("a link of the user", "data", mine, True),
                                              ("a file of the user", "data", None, True)):
            with self.subTest(name):
                if data_home:
                    self.env["XDG_DATA_HOME"] = str(self.home / data_home)
                else:
                    self.env.pop("XDG_DATA_HOME", None)
                link = (self.home / (data_home or ".local/share")
                        / "nautilus-python/extensions/swayshell_terminal.py")
                self.assertEqual(self.install("--yes", "--no-reload").returncode, 0)
                link.parent.mkdir(parents=True, exist_ok=True)
                link.unlink(missing_ok=True)  # the installer links it itself where Nautilus exists
                if target:
                    link.symlink_to(target)
                else:
                    link.write_text("mine")
                result = self.install("--uninstall")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(os.path.lexists(link), kept)
                if kept and target:
                    self.assertEqual(link.readlink(), target)
                elif kept:
                    self.assertEqual(link.read_text(), "mine")

    def test_uninstall_keeps_a_portal_configuration_that_is_not_ours_and_says_so(self):
        path = self.config_home / "xdg-desktop-portal/sway-portals.conf"
        shipped = (ROOT / "config/sway-portals.conf").read_bytes()
        target = self.home / "portals-of-the-user.conf"

        def edit(_):
            path.write_bytes(shipped + b"# mine\n")

        def link(_):
            target.write_bytes(shipped)
            path.unlink()
            path.symlink_to(target)

        for name, change in (("edited", edit), ("symlink with the same bytes", link)):
            with self.subTest(name):
                self.assertEqual(self.install("--yes", "--no-reload").returncode, 0)
                change(path)
                before = (path.is_symlink(), path.read_bytes())
                dry = self.install("--uninstall", "--dry-run")
                self.assertEqual(dry.returncode, 0, dry.stderr)
                self.assertTrue(self.said("install.dry_portal_kept", dry.stdout, path=path), dry.stdout)
                self.assertFalse(self.said("install.portal_kept", dry.stderr, path=path), dry.stderr)
                self.assertFalse(self.said("install.dry_uninstall_portal", dry.stdout, path=path), dry.stdout)
                result = self.install("--uninstall")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(self.said("install.portal_kept", result.stderr, path=path), result.stderr)
                self.assertFalse(self.said("install.portal_removed", result.stdout, path=path), result.stdout)
                self.assertEqual((path.is_symlink(), path.read_bytes()), before)
                path.unlink()

    def test_terminal_install_says_it_cannot_offer_tty1_for_a_shell_without_a_profile(self):
        profiles = (".bash_profile", ".bash_login", ".profile", ".zprofile")
        for shell in ("fish", "tcsh", "nu"):
            with self.subTest(shell=shell):
                self.env["SHELL"] = f"/usr/bin/{shell}"
                result = self.install_with_login_answer(b"")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(self.said("install.tty_login_unsupported", result.stderr, login_shell=shell),
                                result.stderr)
                self.assertNotIn("(tty1)? [S/n]", result.stderr)
                for name in profiles:
                    self.assertFalse((self.home / name).exists(), name)
        # With a display manager the question would not have been asked either: nothing to explain.
        (self.home / "display-manager").write_text("", encoding="utf-8")
        self.env["SHELL"] = "/usr/bin/fish"
        result = self.install_with_login_answer(b"")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.said("install.tty_login_unsupported", result.stderr, login_shell="fish"),
                         result.stderr)

    def test_install_without_a_terminal_does_not_complain_about_the_shell(self):
        self.env["SHELL"] = "/usr/bin/fish"
        result = self.install("--yes", "--no-reload")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.said("install.tty_login_unsupported", result.stderr, login_shell="fish"),
                         result.stderr)

    def test_only_a_finished_install_leaves_the_completed_mark_the_first_login_notice_reads(self):
        mark = self.mark
        self.assertEqual(self.install("--dry-run").returncode, 0)
        self.assertFalse(mark.exists())
        result = self.install("--yes", "--no-reload")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(mark.is_file())
        mark.unlink()
        # An installation that stops halfway (the user manager fails before anything is changed) leaves none.
        self.executable("systemctl", "exit 1\n")
        failed = self.install("--yes", "--no-reload")
        self.assertNotEqual(failed.returncode, 0)
        self.assertFalse(mark.exists())

    def test_a_mark_that_cannot_be_written_is_reported_without_failing_a_finished_install(self):
        self.mark.mkdir(parents=True)
        result = self.install("--yes", "--no-reload")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.said("install.complete_mark_failed", result.stderr, path=str(self.mark)), result.stderr)

    def test_a_mark_that_is_a_symlink_is_refused_and_its_target_is_left_alone(self):
        target = self.home / "precious"
        target.write_text("keep me\n", encoding="utf-8")
        self.mark.parent.mkdir(parents=True)
        for destination in (target, self.home / "nowhere"):
            with self.subTest(destination=destination.name):
                self.mark.symlink_to(destination)
                result = self.install("--yes", "--no-reload")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(self.said("install.complete_mark_failed", result.stderr, path=str(self.mark)),
                                result.stderr)
                self.assertTrue(self.mark.is_symlink())
                self.assertEqual(target.read_text(encoding="utf-8"), "keep me\n")
                self.assertEqual(destination.exists(), destination == target)
                self.mark.unlink()

    def test_the_mark_is_written_before_the_window_is_told_the_installation_is_done(self):
        # Closing the terminal at "done" must not leave a finished installation without its mark.
        lines = (ROOT / "scripts/install.sh").read_text(encoding="utf-8").splitlines()
        write = next(n for n, line in enumerate(lines) if ': >>"$complete_mark"' in line)
        done = [n for n, line in enumerate(lines) if line == 'ui_step service "done"']
        self.assertEqual(len(done), 1)
        self.assertLess(write, done[0])

    def test_uninstall_removes_a_mark_that_is_a_symlink_without_touching_its_target(self):
        target = self.home / "precious"
        target.write_text("keep me\n", encoding="utf-8")
        self.assertEqual(self.install("--yes", "--no-reload").returncode, 0)
        self.mark.unlink()
        self.mark.symlink_to(target)
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.mark.is_symlink())
        self.assertEqual(target.read_text(encoding="utf-8"), "keep me\n")

    def test_uninstall_takes_back_the_completed_mark_but_a_dry_run_does_not(self):
        mark = self.mark
        self.assertEqual(self.install("--yes", "--no-reload").returncode, 0)
        self.assertTrue(mark.is_file())
        dry = self.install("--uninstall", "--dry-run")
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertTrue(mark.is_file())
        # The dry run announces the removal in its plan, and only while there is a mark to take back.
        self.assertTrue(self.said("install.dry_uninstall_mark", dry.stdout, path=str(mark)), dry.stdout)
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(mark.exists())
        self.assertFalse(self.said("install.dry_uninstall_mark", result.stdout, path=str(mark)), result.stdout)
        markless = self.install("--uninstall", "--dry-run")
        self.assertEqual(markless.returncode, 0, markless.stderr)
        self.assertFalse(self.said("install.dry_uninstall_mark", markless.stdout, path=str(mark)), markless.stdout)
        self.assertFalse(self.said("install.complete_mark_remove_failed", result.stderr, path=str(mark)), result.stderr)
        # Without a mark there is nothing to say, and installing again writes it again.
        again = self.install("--uninstall")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertFalse(self.said("install.complete_mark_remove_failed", again.stderr, path=str(mark)), again.stderr)
        self.assertEqual(self.install("--yes", "--no-reload").returncode, 0)
        self.assertTrue(mark.is_file())

    def test_a_failed_uninstall_has_already_taken_back_the_completed_mark(self):
        # A step after the mark fails and cuts the uninstall short: the half-removed installation must
        # not stay marked as finished for the first-login notice of swayshell-iso.
        mark = self.mark
        self.assertEqual(self.install("--yes", "--no-reload").returncode, 0)
        self.assertTrue(mark.is_file())
        (self.home / "disable-fails").write_text("", encoding="utf-8")
        result = self.install("--uninstall")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertTrue(any(self.said("install.disable_failed", result.stderr, unit=unit)
                            for unit in ("swayshell-polkit.service", "swayshell.service")), result.stderr)
        self.assertFalse(mark.exists())

    def test_a_dry_run_that_stops_nothing_keeps_the_mark_of_another_copy_of_the_app(self):
        mark = self.mark
        self.assertEqual(self.install("--yes", "--no-reload").returncode, 0)
        app = self.config_dir / "app"
        app.unlink()
        app.symlink_to(self.home / "gone-checkout")
        dry = self.install("--uninstall", "--dry-run")
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertFalse(self.said("install.dry_uninstall_mark", dry.stdout, path=str(mark)), dry.stdout)
        self.assertTrue(mark.is_file())

    def test_uninstall_keeps_the_completed_mark_of_another_copy_of_the_app(self):
        mark = self.mark
        self.assertEqual(self.install("--yes", "--no-reload").returncode, 0)
        app = self.config_dir / "app"
        app.unlink()
        app.symlink_to(self.home / "gone-checkout")
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(mark.is_file())

    def test_a_completed_mark_that_cannot_be_deleted_is_reported_without_failing_the_uninstall(self):
        mark = self.mark
        self.assertEqual(self.install("--yes", "--no-reload").returncode, 0)
        mark.unlink()
        mark.mkdir()
        (mark / "keep").write_text("x", encoding="utf-8")
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.said("install.complete_mark_remove_failed", result.stderr, path=str(mark)), result.stderr)
        self.assertTrue((mark / "keep").is_file())

    def test_the_mark_path_ignores_xdg_state_home_like_the_first_login_notice(self):
        # The first-login notice of swayshell-iso runs from /etc/profile.d, before the user's own startup
        # files can export XDG_STATE_HOME, so both use the same fixed path.
        for state in ("/", "relative", "", "/var/state"):
            with self.subTest(state=state):
                result = run_in_group(
                    ["/bin/sh", "-c", mark_function_source() + "\ncomplete_mark_path"],
                    env={"HOME": "/home/u", "XDG_STATE_HOME": state}, timeout=15)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, "/home/u/.local/state/swayshell/instalacion-completa\n")

    def test_install_retires_an_edited_legacy_unit_of_an_old_git_checkout_with_a_copy(self):
        self.unit_dir.mkdir(parents=True)
        old = self.unit_dir / "sway-bar.service"
        edited = OLD_BAR_UNITS[0] + b"Environment=MINE=1\n"
        old.write_bytes(edited)
        for _ in range(2):
            result = self.install()
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(old.exists())
        self.assertEqual(old.with_name(old.name + ".swayshell.bak").read_bytes(), edited)

    def test_every_python_the_installer_runs_is_the_validated_one_in_isolated_mode(self):
        # A python3 first in the PATH that records how it is called. The installer validates it once
        # and must then run it as "$translator -I ..." (or "-I -B" / "-IB", which also skip the bytecode),
        # never as a bare `python3` found again later.
        calls = self.home / "python3.log"
        self.executable("python3", f'printf "%s\\n" "$1" >> "{calls}"\nexec "{self.guard / "python3"}" "$@"\n')
        self.set_sway_session()
        self.write_sway_config(b"# Sway config\n")
        result = self.install_with_login_answer(b"\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        first_arguments = calls.read_text(encoding="utf-8").splitlines()
        self.assertTrue(first_arguments)
        # The CLI is started by its own `#!/usr/bin/env python3` line: that call is not the installer's.
        own_calls = [argument for argument in first_arguments if argument != str(ROOT / "bin/swayshellctl")]
        self.assertTrue(own_calls, first_arguments)
        self.assertLessEqual(set(own_calls), {"-I", "-IB"}, first_arguments)
        self.assertIn(b"exec sway", (self.home / ".bash_profile").read_bytes())

    def write_sway_config(self, content):
        self.sway_config.parent.mkdir(parents=True, exist_ok=True)
        self.sway_config.write_bytes(content)

    def set_sway_session(self):
        path = self.home / "sway.sock"
        # The installer checks the filesystem type. The simulated manager never connects.
        os.mknod(path, stat.S_IFSOCK | 0o600)
        self.env.update(SWAYSOCK=str(path), WAYLAND_DISPLAY="wayland-test")

    def test_deprecated_cli_alias_forwards_arguments_stdout_and_status(self):
        current = subprocess.run(  # noqa: S603 - fixed path to the CLI under test
            [str(ROOT / "bin/swayshellctl"), "list", "--json"],
            env=self.env, capture_output=True, text=True, check=True, timeout=60,
        )
        alias = ROOT / "bin/sway-barctl"
        original = subprocess.run(  # noqa: S603 - fixed path to the alias under test
            [str(alias), "list", "--json"],
            env=self.env, capture_output=True, text=True, check=True, timeout=60,
        )
        self.assertEqual(json.loads(original.stdout), json.loads(current.stdout))
        self.assertIn("obsoleto", original.stderr)
        self.assertIn("swayshellctl", original.stderr)
        invalid = subprocess.run(  # noqa: S603 - fixed path to the alias under test
            [str(alias), "list", "--invalid"],
            env=self.env, capture_output=True, text=True, check=False, timeout=60,
        )
        self.assertEqual(invalid.returncode, 2)
        self.config_dir.mkdir(parents=True)
        (self.config_dir / "config.json").write_text('{"lang":"en"}', encoding="utf-8")
        english = self.run_command(alias, "--help")
        self.assertEqual(english.returncode, 0, english.stderr)
        self.assertIn("usage:", english.stdout)
        self.assertIn("sway-barctl is deprecated", english.stderr)

    def test_doctor_warns_when_systemd_run_is_missing(self):
        self.config_dir.mkdir(parents=True)
        (self.config_dir / "config.json").write_text('{"lang":"en"}', encoding="utf-8")
        (self.tools / "python3").symlink_to(shutil.which("python3"))
        self.env["PATH"] = str(self.tools)
        result = self.cli("doctor")
        self.assertIn("systemd-run is unavailable", result.stderr)

    def test_installer_messages_ignore_python_modules_in_working_directory(self):
        cwd = self.home / "work"
        cwd.mkdir()
        (cwd / "json.py").write_text('raise RuntimeError("local json.py was imported")\n', encoding="utf-8")
        result = self.install("--help", cwd=cwd)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Uso: install.sh", result.stdout)

    def without_python(self, language, *, systemctl=True):
        """A PATH with bash and dirname, but no Python, and the system language."""
        tools = self.home / f"no-python-{systemctl}"
        tools.mkdir(exist_ok=True)
        for name in ("bash", "dirname"):
            if not (tools / name).exists():
                (tools / name).symlink_to(shutil.which(name))
        if systemctl and not (tools / "systemctl").exists():
            (tools / "systemctl").symlink_to(self.tools / "systemctl")
        for name in ("LC_ALL", "LC_MESSAGES"):
            self.env.pop(name, None)
        self.env["PATH"] = str(tools)
        self.env["LANG"] = language

    def test_installer_without_python_speaks_the_system_language(self):
        # Without Python the catalogs cannot be loaded: the texts written in install.sh must follow
        # the system language, not only Spanish.
        cases = {
            "en_US.UTF-8": (("--help", "Usage: install.sh [--yes]"),
                            ("--bogus", "Unknown option: --bogus"),
                            ("--uninstall", "Python 3.11 or later is required."),
                            ("", "Missing required dependencies: systemctl")),
            "es_ES.UTF-8": (("--help", "Uso: install.sh [--yes]"),
                            ("--bogus", "Opción desconocida: --bogus"),
                            ("--uninstall", "Se necesita Python 3.11 o posterior."),
                            ("", "Faltan dependencias obligatorias: systemctl")),
        }
        for language, options in cases.items():
            for option, text in options:
                with self.subTest(language=language, option=option):
                    self.without_python(language, systemctl=bool(option))
                    result = self.install(*filter(None, (option,)))
                    self.assertIn(text, result.stdout + result.stderr)
                    other = "Uso:|Opción|Se necesita|Faltan" if language.startswith("en") \
                        else "Usage:|Unknown option|is required|Missing required"
                    self.assertIsNone(re.search(other, result.stdout + result.stderr), result.stderr)

    def test_installer_without_python_matches_the_catalogs(self):
        script = (ROOT / "scripts/install.sh").read_text(encoding="utf-8")
        pick = re.search(r"^pick\(\) \{.*?^\}", script, re.MULTILINE | re.DOTALL)
        detector = re.search(r"^system_language\(\) \{.*?^\}", script, re.MULTILINE | re.DOTALL)
        message = re.search(r"^message\(\) \{.*?^\}", script, re.MULTILINE | re.DOTALL)
        self.assertIsNotNone(pick)
        self.assertIsNotNone(detector)
        self.assertIsNotNone(message)
        # Every key the no-Python branch answers is compared with the catalog, with the fields the
        # callers pass (the catalogs name them {dependencies}, {option} and {script}).
        block = message.group(0).split("return\n    fi", 1)[0]
        keys = sorted(set(re.findall(r"install\.[a-z_]+", block)))
        self.assertGreaterEqual(len(keys), 13, keys)
        fields = {"install.missing_dependencies": {"dependencies": "foot"},
                  "install.ui_dependencies_prompt": {"dependencies": "foot"},
                  "install.unknown_option": {"option": "--bogus"},
                  "install.usage": {"script": "install.sh"}}
        for language in ("es", "en"):
            catalog = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            self.env.pop("LC_ALL", None)
            self.env.pop("LC_MESSAGES", None)
            self.env["LANG"] = language
            for key in keys:
                with self.subTest(language=language, key=key):
                    values = fields.get(key, {})
                    arguments = " ".join(f"{name}={value}" for name, value in values.items())
                    harness = (f"translator=\n{detector.group(0)}\n{pick.group(0)}\n{message.group(0)}\n"
                               f"message {key} {arguments}\n")
                    result = run_in_group(["bash", "-c", harness], env=self.env, timeout=15)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout.strip(), catalog[key].format(**values))

    def test_installer_refuses_root_in_the_system_language(self):
        script = (ROOT / "scripts/install.sh").read_text(encoding="utf-8")
        pick = re.search(r"^pick\(\) \{.*?^\}", script, re.MULTILINE | re.DOTALL)
        detector = re.search(r"^system_language\(\) \{.*?^\}", script, re.MULTILINE | re.DOTALL)
        guard = re.search(r"^if \(\( EUID == 0 \)\); then\n(.*?)^fi$", script, re.MULTILINE | re.DOTALL)
        self.assertIsNotNone(pick)
        self.assertIsNotNone(detector)
        self.assertIsNotNone(guard)
        # The refusal has to sit inside the root guard, which runs before `set -u`,
        # and both functions it needs have to be defined before the guard.
        self.assertIn("Ejecuta el instalador con tu usuario.", guard.group(1))
        self.assertLess(detector.end(), pick.start())
        self.assertLess(pick.end(), guard.start())
        self.assertLess(guard.end(), script.index("set -euo pipefail"))
        for language, text in (("en", "Run the installer as your own user."),
                               ("es", "Ejecuta el instalador con tu usuario.")):
            self.env.pop("LC_ALL", None)
            self.env.pop("LC_MESSAGES", None)
            self.env["LANG"] = language
            # Runs the body of the guard, as the installer does when EUID is 0.
            harness = f"{detector.group(0)}\n{pick.group(0)}\n{guard.group(1)}"
            result = run_in_group(["bash", "-c", harness], env=self.env, timeout=15)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertEqual(result.stderr.strip(), text)

    def test_unavailable_desktop_extras_are_named_by_their_package(self):
        script = (ROOT / "scripts/install.sh").read_text(encoding="utf-8")
        block = re.search(r"^ +unavailable_desktop_extras=\(\)\n.*?^ +fi$", script, re.MULTILINE | re.DOTALL)
        self.assertIsNotNone(block)
        harness = "\n".join((
            "set -euo pipefail",
            shell_functions("required_label"),
            "is_arch() { return 1; }",
            "available() { return 1; }",
            "message() { printf '%s\\n' \"$2\"; }",
            "ui_warn() { message \"$@\" >&2; }",
            "missing_desktop_extras=(papirus tumbler grim slurp wl-copy notify-send)",
            block.group(0),
        ))
        result = run_in_group(["bash", "-c", harness], env=self.env, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr.strip(),
                         "dependencies=papirus-icon-theme tumbler grim slurp wl-clipboard libnotify")

    def test_optional_tools_warn_without_running_or_blocking_installation(self):
        for name in ("bash", "python3", "dirname"):
            (self.tools / name).symlink_to(shutil.which(name))
        self.env["PATH"] = os.pathsep.join((str(self.tools), str(self.package_db)))
        self.executable("git", "exit 0\n")
        (self.tools / "foot").unlink()
        (self.tools / "sudo").unlink()
        self.write_sway_config(b"set $mod Mod4\n")
        result = self.install("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Faltan dependencias obligatorias: foot.", result.stderr)
        self.assertIn("sudo fastfetch fzf", result.stderr)
        optional = ("wl-copy", "qrencode", "fwupdmgr", "lspci")
        for feature in ("qrencode + wl-clipboard. Genera el código QR",
                        "fwupd. Habilita las actualizaciones de firmware",
                        "pciutils. Identifica las GPU"):
            self.assertIn(feature, result.stderr)
        self.assertFalse(self.cli_link.exists())
        for executable in ("foot", "sudo", "fastfetch", "fzf", *optional):
            self.executable(executable, "exit 1\n")
        result = self.install("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("Herramientas de terminal que faltan", result.stderr)
        for package in ("wl-clipboard", "qrencode", "fwupd", "pciutils"):
            self.assertNotIn(package, result.stderr)

    def test_installer_with_python_and_no_config_follows_the_system_language(self):
        # Without config.json the system language decides, with the same rule as the texts written in
        # install.sh, so the messages do not change language when Python becomes available.
        self.assertFalse((self.config_dir / "config.json").exists())
        for name in ("LC_ALL", "LC_MESSAGES"):
            self.env.pop(name, None)
        cases = (({"LANG": "en_US.UTF-8"}, "Usage: install.sh", "Unknown option: --bogus"),
                 ({"LC_ALL": "en", "LANG": "es_ES.UTF-8"}, "Usage: install.sh", "Unknown option: --bogus"),
                 ({"LANG": "es_ES.UTF-8"}, "Uso: install.sh", "Opción desconocida: --bogus"),
                 ({"LANG": "C"}, "Uso: install.sh", "Opción desconocida: --bogus"))
        for variables, usage, unknown in cases:
            with self.subTest(variables=variables):
                env = {**self.env, **variables}
                help_result = run_in_group([str(ROOT / "scripts/install.sh"), "--help"], env=env, timeout=30)
                self.assertEqual(help_result.returncode, 0, help_result.stderr)
                self.assertIn(usage, help_result.stdout)
                bogus = run_in_group([str(ROOT / "scripts/install.sh"), "--bogus"], env=env, timeout=30)
                self.assertEqual(bogus.returncode, 2)
                self.assertIn(unknown, bogus.stderr)
        # The configuration of the user still wins over the system language.
        self.config_dir.mkdir(parents=True)
        (self.config_dir / "config.json").write_text('{"lang":"es"}', encoding="utf-8")
        result = run_in_group([str(ROOT / "scripts/install.sh"), "--help"],
                              env={**self.env, "LANG": "en_US.UTF-8"}, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Uso: install.sh", result.stdout)

    def test_saved_language_beats_the_system_language_and_only_es_or_en_count(self):
        # The language saved in config.json comes before LC_ALL > LC_MESSAGES > LANG; a value that is
        # neither es nor en (or no value) leaves the decision to the first of those that is set.
        self.config_dir.mkdir(parents=True)
        config = self.config_dir / "config.json"
        for name in ("LC_ALL", "LC_MESSAGES"):
            self.env.pop(name, None)
        cases = (('{"lang":"es"}', {"LC_ALL": "en", "LANG": "en_US.UTF-8"}, "Uso: install.sh"),
                 ('{"lang":"en"}', {"LC_ALL": "es_ES.UTF-8", "LANG": "es_ES.UTF-8"}, "Usage: install.sh"),
                 ('{"lang":"fr"}', {"LC_ALL": "en", "LANG": "es_ES.UTF-8"}, "Usage: install.sh"),
                 ('{"lang":"fr"}', {"LC_ALL": "es", "LANG": "en_US.UTF-8"}, "Uso: install.sh"),
                 ('{"theme":"x"}', {"LC_MESSAGES": "en", "LANG": "es_ES.UTF-8"}, "Usage: install.sh"))
        for text, variables, usage in cases:
            with self.subTest(config=text, variables=variables):
                config.write_text(text, encoding="utf-8")
                result = run_in_group([str(ROOT / "scripts/install.sh"), "--help"],
                                      env={**self.env, **variables}, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(usage, result.stdout)

    def put_config(self, content):
        """Leave `content` as config.json: bytes, or "directory" or "dangling" for what is not a file."""
        self.config_dir.mkdir(parents=True, exist_ok=True)
        path = self.config_dir / "config.json"
        if path.is_dir() and not path.is_symlink():
            path.rmdir()
        else:
            path.unlink(missing_ok=True)
        if content == "directory":
            path.mkdir()
        elif content == "dangling":
            path.symlink_to(self.config_dir / "missing.json")
        else:
            path.write_bytes(content)
        return path

    # A config.json that fixes no language: it cannot be read, is not JSON or UTF-8, is not an object, is too
    # deep, repeats a key or holds a number out of range. Each is syntactically JSON or not, but none counts.
    DAMAGED_CONFIGS = (b"{broken", b"", b"\xff\xfe", b"[]", b'"es"', b'{"lang": "es", "lang": "es"}',
                       b'{"lang": "es", "x": 1e999}', b"[" * 2000 + b"]" * 2000, "directory", "dangling")

    def test_installer_with_damaged_config_follows_the_system_language(self):
        # The same rule as without config.json, whatever the damage: a damaged file is not Spanish.
        for name in ("LC_ALL", "LC_MESSAGES"):
            self.env.pop(name, None)
        for content in self.DAMAGED_CONFIGS:
            for locale, usage in (("en_US.UTF-8", "Usage: install.sh"), ("en", "Usage: install.sh"),
                                  ("fr_FR.UTF-8", "Uso: install.sh"), ("es_ES.UTF-8", "Uso: install.sh")):
                with self.subTest(content=content, locale=locale):
                    path = self.put_config(content)
                    result = run_in_group([str(ROOT / "scripts/install.sh"), "--help"],
                                          env={**self.env, "LANG": locale}, timeout=30)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn(usage, result.stdout)
                    bogus = run_in_group([str(ROOT / "scripts/install.sh"), "--bogus"],
                                         env={**self.env, "LANG": locale}, timeout=30)
                    self.assertEqual(bogus.returncode, 2)
                    self.assertIn("Unknown option" if usage.startswith("Usage") else "Opción desconocida",
                                  bogus.stderr)
                    if isinstance(content, bytes):
                        self.assertEqual(path.read_bytes(), content)

    def test_swayshellctl_with_damaged_config_follows_the_system_language(self):
        for name in ("LC_ALL", "LC_MESSAGES"):
            self.env.pop(name, None)
        cases = ((b'{"bar": ', "invalid JSON", "JSON inválido"),
                 (b"\xff\xfe", "invalid encoding", "codificación"),
                 (b'{"a": 1, "a": 2}', "duplicate JSON key", "clave JSON duplicada"),
                 (b'{"x": 1e999}', "non-finite JSON number", "número JSON no finito"))
        for content, english, spanish in cases:
            for locale, expected in (("en_US.UTF-8", english), ("fr_FR.UTF-8", spanish),
                                     ("es_ES.UTF-8", spanish)):
                with self.subTest(content=content, locale=locale):
                    path = self.put_config(content)
                    self.env["LANG"] = locale
                    result = self.cli("apply")
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(expected, result.stderr)
                    self.assertEqual(path.read_bytes(), content)
        # `set lang` writes its own messages, also the failure of a damaged file, in the language asked for.
        path = self.put_config(b'{"bar": ')
        self.env["LANG"] = "es_ES.UTF-8"
        result = self.cli("set", "lang", "en")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("invalid JSON", result.stderr)
        self.assertEqual(path.read_bytes(), b'{"bar": ')

    def test_safe_mode_language_follows_the_system_unless_the_damaged_config_fixes_one(self):
        for name in ("LC_ALL", "LC_MESSAGES"):
            self.env.pop(name, None)
        self.state_path.parent.mkdir(parents=True)
        for content, locale, language, notice in (
            (b'{"bar": ', "en_US.UTF-8", "en", "safe mode"), (b'{"bar": ', "es_ES.UTF-8", "es", "modo seguro"),
            (b"\xff\xfe", "fr_FR.UTF-8", "es", "modo seguro"), (b"[]", "en", "en", "safe mode"),
            (b'{"a": 1, "a": 2}', "en_US.UTF-8", "en", "safe mode"),
            (b'{"x": 1e999}', "en_US.UTF-8", "en", "safe mode"),
            (b'{"lang": "fr", "a": 1, "a": 2}', "en_US.UTF-8", "en", "safe mode"),
            # Valid JSON that fixes es or en but fails validation: that language is kept.
            (b'{"lang": "es", "bar": 5}', "en_US.UTF-8", "es", "modo seguro"),
            (b'{"lang": "en", "bar": 5}', "es_ES.UTF-8", "en", "safe mode"),
            (b'{"lang": "fr", "bar": 5}', "en_US.UTF-8", "en", "safe mode"),
        ):
            with self.subTest(content=content, locale=locale):
                path = self.put_config(content)
                self.state_path.write_bytes(b"truncated")
                self.env["LANG"] = locale
                result = self.cli("apply", "--if-missing")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(notice, result.stderr)
                self.assertEqual(json.loads(self.state_path.read_bytes())["lang"], language)
                self.assertEqual(path.read_bytes(), content)
        # A valid resolved.json is kept as it is, whatever the damaged config says.
        kept = self.state_path.read_bytes()
        self.env["LANG"] = "es_ES.UTF-8"
        self.assertEqual(self.cli("apply", "--if-missing").returncode, 0)
        self.assertEqual(self.state_path.read_bytes(), kept)

    def test_installer_and_autostart_use_configured_language(self):
        self.config_dir.mkdir(parents=True)
        config = self.config_dir / "config.json"
        config.write_text('{"lang":"en"}', encoding="utf-8")
        help_result = self.install("--help")
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        self.assertIn("Usage: install.sh", help_result.stdout)
        unknown = self.install("--unknown")
        self.assertEqual(unknown.returncode, 2)
        self.assertIn("Unknown option: --unknown", unknown.stderr)
        dry_run = self.install("--dry-run")
        self.assertEqual(dry_run.returncode, 0, dry_run.stderr)
        self.assertIn("The installer would prepare", dry_run.stdout)
        self.assertNotIn("/etc/sway/config", dry_run.stderr)

        self.write_sway_config(b"# BEGIN swayshell (scripts/install.sh)\n")
        malformed = self.install()
        self.assertNotEqual(malformed.returncode, 0)
        self.assertIn("incomplete or duplicate managed swayshell block", malformed.stderr)
        self.sway_config.unlink()
        installed = self.install()
        self.assertEqual(installed.returncode, 0, installed.stderr)
        self.assertIn(b"# Base Sway configuration created by swayshell\n", self.sway_config.read_bytes())
        config.write_text('{"lang":"es"}', encoding="utf-8")
        removed = self.install("--uninstall")
        self.assertEqual(removed.returncode, 0, removed.stderr)
        self.assertIn("Autoarranque y archivos de instalación retirados", removed.stdout)
        self.assertFalse(self.sway_config.exists())

    def test_install_migrates_before_linking_and_retires_owned_unit_once(self):
        old_dir = self.config_home / "sway-bar"
        old_modules = old_dir / "modules"
        old_modules.mkdir(parents=True)
        (old_dir / "app").symlink_to(ROOT, target_is_directory=True)
        (old_modules / "linked.qml").symlink_to("missing")
        old_config = old_dir / "config.json"
        old_config.write_text('{"bar": {"height": 34}}\n', encoding="utf-8")
        self.unit_dir.mkdir(parents=True)
        old_unit = self.unit_dir / "sway-bar.service"
        # The unit a git checkout of sway-bar really published (paths under %E/sway-bar/app), not
        # the current one: the test would otherwise hide that the old one was treated as foreign.
        old_unit.write_bytes(OLD_BAR_UNITS[-1])
        wants_dir = self.unit_dir / "sway-session.target.wants"
        wants_dir.mkdir()
        old_enablement = wants_dir / old_unit.name
        old_enablement.symlink_to(old_unit)
        overrides = self.unit_dir / "sway-bar.service.d"
        overrides.mkdir()
        self.set_sway_session()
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

        self.assertFalse(old_unit.exists())
        # Intact as published: nothing worth a copy.
        self.assertFalse(old_unit.with_name(old_unit.name + ".swayshell.bak").exists())
        self.assertFalse(old_enablement.is_symlink())
        self.assertTrue(overrides.is_dir())
        unit = self.unit_dir / "swayshell.service"
        self.assertEqual(unit.read_bytes(), (ROOT / "systemd" / unit.name).read_bytes())
        agent_unit = self.unit_dir / "swayshell-polkit.service"
        self.assertEqual(agent_unit.read_bytes(), (ROOT / "systemd" / agent_unit.name).read_bytes())
        self.assertEqual((self.config_dir / "app").resolve(), ROOT)
        self.assertEqual(self.cli_link.resolve(), ROOT / "bin/swayshellctl")
        self.assertEqual(self.cli_link.parent.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual((self.config_dir / "config.json").read_bytes(), old_config.read_bytes())
        self.assertTrue((self.config_dir / "modules").is_dir())
        self.assertEqual(json.loads(self.state_path.read_bytes())["bar"]["height"], 34)
        installed = self.sway_config.read_bytes()
        # Which verb the line uses depends on whether the host has sway-systemd (decided when installing,
        # and checked with a fake system in test_bar_start_follows_how_the_session_target_is_started): here only that
        # there is one start line, with one verb and nothing probed.
        self.assertEqual(len(re.findall(rb" && systemctl --user (?:try-)?restart swayshell\.service\n", installed)), 1)
        self.assertEqual(len(re.findall(rb"systemctl --user (?:try-)?restart swayshell\.service", installed)), 1)
        self.assertNotIn(b"test -e", installed)
        self.assertEqual(self.sway_config.stat().st_mode & 0o777, 0o640)
        backup = self.sway_config.with_name("config.swayshell.bak")
        self.assertEqual(backup.read_bytes(), original)
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)

        calls = self.log.read_text(encoding="utf-8").splitlines()
        disable = "--user disable --now sway-bar.service"
        self.assertEqual(calls.count(disable), 1)
        self.assertLess(calls.index(disable), calls.index("--user start swayshell.service"))
        self.assertEqual(calls.count("--user enable swayshell.service"), 2)
        start_at = calls.index("--user start swayshell.service")
        self.assertEqual(calls[start_at - 3:start_at], [
            "--user import-environment WAYLAND_DISPLAY SWAYSOCK",
            "--user reset-failed swayshell.service",
            "--user restart swayshell-polkit.service",
        ])

    def test_install_retires_broken_legacy_unit_and_its_enablement_links(self):
        self.unit_dir.mkdir(parents=True)
        old = self.unit_dir / "sway-bar.service"
        old.symlink_to("missing")
        backup = old.with_name(old.name + ".swayshell.bak")
        links = []
        for suffix in ("wants", "requires"):
            directory = self.unit_dir / f"sway-session.target.{suffix}"
            directory.mkdir()
            link = directory / old.name
            link.symlink_to("../sway-bar.service")
            links.append(link)
        for _ in range(2):
            result = self.install()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(old.is_symlink())
            for link in links:
                self.assertFalse(link.is_symlink())
        calls = self.log.read_text().splitlines()
        self.assertEqual(calls.count("--user disable --now sway-bar.service"), 1)
        self.assertTrue(backup.is_symlink())
        self.assertEqual(os.readlink(backup), "missing")

    def test_install_copies_a_broken_legacy_link_before_disabling_removes_it(self):
        self.unit_dir.mkdir(parents=True)
        old = self.unit_dir / "sway-bar.service"
        old.symlink_to("missing")
        # systemd also removes a linked unit when disabling it.
        self.fake_disable('[ "$4" != sway-bar.service ] || '
                          'rm -f -- "$XDG_CONFIG_HOME/systemd/user/$4"')
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        backup = old.with_name(old.name + ".swayshell.bak")
        self.assertFalse(old.is_symlink())
        self.assertTrue(backup.is_symlink())
        self.assertEqual(os.readlink(backup), "missing")
        self.assertTrue(self.said("install.unit_backup", result.stderr, unit=old, path=backup),
                        result.stderr)

    def test_install_removes_orphan_links_and_preserves_foreign_legacy_unit(self):
        self.unit_dir.mkdir(parents=True)
        old = self.unit_dir / "sway-bar.service"
        foreign_content = b"[Service]\nExecStart=/usr/bin/sleep infinity\n"
        for content in (None, foreign_content):
            with self.subTest(content=content):
                if content is not None:
                    old.write_bytes(content)
                self.log.unlink(missing_ok=True)
                links = []
                for suffix in ("wants", "requires"):
                    directory = self.unit_dir / f"orphan.target.{suffix}"
                    directory.mkdir(exist_ok=True)
                    link = directory / old.name
                    link.symlink_to("../sway-bar.service")
                    links.append(link)
                    foreign_dir = self.unit_dir / f"foreign.target.{suffix}"
                    foreign_dir.mkdir(exist_ok=True)
                    foreign = foreign_dir / old.name
                    if not foreign.is_symlink():
                        foreign.symlink_to("../unrelated.service")
                result = self.install()
                self.assertEqual(result.returncode, 0, result.stderr)
                for link in links:
                    self.assertEqual(link.is_symlink(), content is not None)
                    link.unlink(missing_ok=True)
                for suffix in ("wants", "requires"):
                    foreign = self.unit_dir / f"foreign.target.{suffix}" / old.name
                    self.assertEqual(os.readlink(foreign), "../unrelated.service")
                if content is not None:
                    self.assertEqual(old.read_bytes(), content)
                self.assertNotIn("--user disable --now sway-bar.service",
                                 self.log.read_text().splitlines())

    def test_updates_units_from_previous_and_current_socket_launchers(self):
        self.write_sway_config(b"# Sway config\n")
        self.unit_dir.mkdir(parents=True)
        unit = self.unit_dir / "swayshell.service"
        current = (ROOT / "systemd" / unit.name).read_text(encoding="utf-8")
        launcher = next(line for line in current.splitlines() if line.startswith("ExecStart="))
        self.assertIn("ExecCondition=/usr/bin/test -S ${SWAYSOCK}", current.splitlines())
        self.assertIn(' "I3SOCK=${SWAYSOCK}" ', launcher)
        original = "ExecStart=quickshell --no-color -p %E/swayshell/app/shell/shell.qml"
        for previous in (original, launcher):
            with self.subTest(launcher=previous):
                unit.write_text(current.replace(launcher, previous).replace("RestartSec=2", "RestartSec=3"),
                                encoding="utf-8")
                result = self.install()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(unit.read_text(encoding="utf-8"), current)

    def previous_agent_unit(self):
        """The agent unit shipped before it removed the orphaned socket."""
        # Fixed text of a published unit: building it from the current one drifts from SHIPPED.
        return PREVIOUS_AGENT_UNIT

    def test_reinstall_and_uninstall_recognise_a_previously_shipped_agent_unit(self):
        self.write_sway_config(b"# Sway config\n")
        self.unit_dir.mkdir(parents=True)
        agent = self.unit_dir / "swayshell-polkit.service"
        agent.write_bytes(self.previous_agent_unit())
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(agent.read_bytes(), (ROOT / "systemd" / agent.name).read_bytes())
        agent.write_bytes(self.previous_agent_unit())
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(agent.exists())
        self.assertEqual(list(self.unit_dir.glob("*.bak*")), [])

    def test_edited_units_are_never_lost(self):
        self.write_sway_config(b"# Sway config\n")
        self.unit_dir.mkdir(parents=True)
        agent = self.unit_dir / "swayshell-polkit.service"
        edited_agent = self.previous_agent_unit() + b"Environment=MINE=1\n"
        agent.write_bytes(edited_agent)
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(agent.read_bytes(), edited_agent)

        agent.unlink()
        unit = self.unit_dir / "swayshell.service"
        current = (ROOT / "systemd" / unit.name).read_bytes()
        backup = unit.with_name(unit.name + ".swayshell.bak")
        first = current.replace(b"RestartSec=2", b"RestartSec=3")
        unit.write_bytes(first)
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((unit.read_bytes(), backup.read_bytes()), (current, first))
        self.assertIn(str(backup), result.stderr)

        # A second edit gets its own copy, and uninstalling keeps one as well.
        second = current.replace(b"RestartSec=2", b"RestartSec=4")
        unit.write_bytes(second)
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(unit.exists())
        copies = sorted(path.read_bytes() for path in self.unit_dir.glob("*.bak*"))
        self.assertEqual(copies, sorted((first, second)))

    def fake_disable(self, script):
        """Put a behaviour of `systemctl --user disable --now UNIT` ahead of the fake systemctl."""
        fake = (self.tools / "systemctl").read_text(encoding="utf-8").removeprefix("#!/bin/sh\n")
        self.executable(
            "systemctl",
            f'if [ "$2" = disable ]; then printf "%s\\n" "$*" >> "$HOME/systemctl.log"; {script}; fi\n' + fake,
        )

    def test_uninstall_saves_disables_and_reports_unrecognised_units(self):
        self.write_sway_config(b"# Sway config\n")
        mine = b"[Service]\nExecStart=/usr/bin/sleep infinity\n"
        for name in ("swayshell-polkit.service", "swayshell.service"):
            with self.subTest(unit=name):
                unit = self.unit_dir / name
                backup = unit.with_name(name + ".swayshell.bak")
                result = self.install()
                self.assertEqual(result.returncode, 0, result.stderr)
                unit.write_bytes(mine)
                self.log.unlink()
                result = self.install("--uninstall")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertFalse(unit.exists())
                self.assertEqual(backup.read_bytes(), mine)
                self.assertIn(str(backup), result.stderr)
                self.assertIn(f"--user disable --now {name}", self.log.read_text().splitlines())
                self.assertFalse((self.config_dir / "app").is_symlink())
                result = self.install()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(unit.read_bytes(), (ROOT / "systemd" / name).read_bytes())
                backup.unlink()

    def test_uninstall_removes_linked_units_and_keeps_a_copy_of_the_link(self):
        self.write_sway_config(b"# Sway config\n")
        fake = (self.tools / "systemctl").read_text(encoding="utf-8").removeprefix("#!/bin/sh\n")
        # systemd also removes a linked unit when disabling it: the copy has to be made before.
        for removes_link in (False, True):
            self.executable("systemctl", fake)
            if removes_link:
                self.fake_disable('[ ! -L "$XDG_CONFIG_HOME/systemd/user/$4" ] || '
                                  'rm -- "$XDG_CONFIG_HOME/systemd/user/$4"')
            for name in ("swayshell-polkit.service", "swayshell.service"):
                with self.subTest(unit=name, removes_link=removes_link):
                    unit = self.unit_dir / name
                    backup = unit.with_name(name + ".swayshell.bak")
                    # Same content as the shipped unit: the link itself is what the user did.
                    target = self.home / f"mine-{name}"
                    target.write_bytes((ROOT / "systemd" / name).read_bytes())
                    result = self.install()
                    self.assertEqual(result.returncode, 0, result.stderr)
                    unit.unlink()
                    unit.symlink_to(target)
                    self.log.unlink()
                    result = self.install("--uninstall")
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertFalse(unit.is_symlink())
                    self.assertTrue(backup.is_symlink())
                    self.assertEqual(os.readlink(backup), str(target))
                    self.assertEqual(target.read_bytes(), (ROOT / "systemd" / name).read_bytes())
                    self.assertIn(str(backup), result.stderr)
                    self.assertIn(f"--user disable --now {name}", self.log.read_text().splitlines())
                    result = self.install()
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertFalse(unit.is_symlink())
                    backup.unlink()

    def test_uninstall_removes_broken_or_masked_units_that_cannot_be_disabled(self):
        self.write_sway_config(b"# Sway config\n")
        fake = (self.tools / "systemctl").read_text(encoding="utf-8").removeprefix("#!/bin/sh\n")
        links = [self.unit_dir / f"sway-session.target.{suffix}" for suffix in ("wants", "requires")]
        for target in ("missing", "/dev/null"):
            for name in ("swayshell-polkit.service", "swayshell.service"):
                with self.subTest(unit=name, target=target):
                    self.executable("systemctl", fake)
                    unit = self.unit_dir / name
                    backup = unit.with_name(name + ".swayshell.bak")
                    result = self.install()
                    self.assertEqual(result.returncode, 0, result.stderr)
                    unit.unlink()
                    unit.symlink_to(target)
                    for directory in links:
                        directory.mkdir(exist_ok=True)
                        (directory / name).symlink_to(f"../{name}" if target == "missing" else "../gone")
                    self.fake_disable(f'[ "$4" != {name} ] || exit 1')
                    # A unit that cannot be disabled may still be running.
                    (self.home / "active").touch()
                    self.log.unlink()
                    result = self.install("--uninstall")
                    (self.home / "active").unlink()
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertFalse(unit.is_symlink())
                    for directory in links:
                        self.assertFalse((directory / name).is_symlink(), directory.name)
                    self.assertIn(f"--user stop {name}", self.log.read_text().splitlines())
                    self.assertEqual(os.readlink(backup), target)
                    backup.unlink()

    def test_uninstall_stops_when_an_edited_unit_cannot_be_disabled(self):
        self.write_sway_config(b"# Sway config\n")
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        agent = self.unit_dir / "swayshell-polkit.service"
        agent.write_bytes(self.previous_agent_unit() + b"Environment=MINE=1\n")
        self.fake_disable("exit 1")
        result = self.install("--uninstall")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(agent.name, result.stderr)
        self.assertTrue(agent.is_file())
        self.assertTrue((self.config_dir / "app").is_symlink())

    def test_uninstall_reaches_neither_the_real_sudo_nor_the_installed_udev_helper(self):
        self.write_sway_config(b"# Sway config\n")
        self.assertEqual(self.install("--yes", "--no-reload").returncode, 0)
        # The redirected system is empty: whatever this computer has installed, there is nothing to remove.
        result = self.install("--uninstall", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        for key in ("install.dry_uninstall_udev_helper", "install.dry_uninstall_udev_helper_unchecked"):
            self.assertFalse(self.said(key, result.stdout), result.stdout)
        # A helper installed there is the one that is found, and removing it only reaches the fake sudo.
        helper = self.system / "usr/libexec/swayshell/udev-uaccess"
        helper.parent.mkdir(parents=True)
        helper.write_bytes(b"")
        result = self.install("--uninstall", "--dry-run")
        self.assertTrue(self.said("install.dry_uninstall_udev_helper", result.stdout), result.stdout)
        self.privileged_log.unlink(missing_ok=True)
        result = self.install("--uninstall", "--yes")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertTrue(self.said("install.udev_helper_remove_failed", result.stderr), result.stderr)
        calls = self.privileged_log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(calls[:5], [str(self.guard / "sudo"), "--", "/usr/bin/python3", "-I", "-c"])
        self.assertEqual(calls[-1], "remove")
        self.assertTrue(helper.exists())

    def test_uninstall_dry_run_announces_both_units_and_the_copies(self):
        self.write_sway_config(b"# Sway config\n")
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        agent = self.unit_dir / "swayshell-polkit.service"
        unit = self.unit_dir / "swayshell.service"
        edited = self.previous_agent_unit() + b"Environment=MINE=1\n"
        agent.write_bytes(edited)
        self.log.unlink()
        result = self.install("--uninstall", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        # One line for the files to remove, and another for the copy of the edited unit only.
        self.assertEqual(sum(str(agent) in line for line in lines), 2, result.stdout)
        self.assertEqual(sum(str(unit) in line for line in lines), 1, result.stdout)
        self.assertEqual(agent.read_bytes(), edited)
        self.assertEqual(list(self.unit_dir.glob("*.bak*")), [])
        self.assertFalse(self.log.exists())

    def said(self, key, output, **fields):
        """Whether the output carries the message, in whichever language the host uses."""
        catalogs = (json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
                    for language in ("es", "en"))
        return any(catalog[key].format(**fields) in output.splitlines() for catalog in catalogs)

    def exe_registration(self):
        """Our Windows-program launcher, thumbnailer and default-application entries, next to the user's."""
        data = self.home / ".local/share"
        launcher = data / "applications/swayshell-run-exe.desktop"
        thumbnailer = data / "thumbnailers/swayshell-exe.thumbnailer"
        for path in (launcher, thumbnailer):
            path.parent.mkdir(parents=True, exist_ok=True)
        launcher.write_bytes(b"[Desktop Entry]\nX-Swayshell-RunExe=true\nType=Application\n")
        # Neither the module nor the search path may outlive this block: other tests import their own copy.
        with patch.dict(sys.modules), patch.object(sys, "path", [str(ROOT / "shell/modules/startmenu"), *sys.path]):
            import exe_thumbnail
            thumbnailer.write_bytes(exe_thumbnail.registration())
        associations = self.config_home / "mimeapps.list"
        associations.write_text(
            "[Default Applications]\napplication/x-msdownload=swayshell-run-exe.desktop;mine.desktop;\n"
            "application/x-msi=swayshell-run-exe.desktop;\ntext/plain=editor.desktop;\n")
        opt_out = self.config_dir / "exe-handler-opt-out"
        opt_out.parent.mkdir(parents=True, exist_ok=True)
        opt_out.write_bytes(b"")
        return launcher, thumbnailer, associations, opt_out

    def test_uninstall_dry_run_announces_and_keeps_the_windows_program_handler(self):
        self.write_sway_config(b"# Sway config\n")
        self.assertEqual(self.install().returncode, 0)
        launcher, thumbnailer, associations, opt_out = self.exe_registration()
        before = [path.read_bytes() for path in (launcher, thumbnailer, associations, opt_out)]
        result = self.install("--uninstall", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.said("install.dry_uninstall_exe", result.stdout), result.stdout)
        self.assertEqual([path.read_bytes() for path in (launcher, thumbnailer, associations, opt_out)], before)

    def test_uninstall_dry_run_does_not_promise_a_removal_when_the_check_fails(self):
        self.write_sway_config(b"# Sway config\n")
        self.assertEqual(self.install().returncode, 0)
        launcher, thumbnailer, associations, opt_out = self.exe_registration()
        # A configuration folder that is a link: the check fails like the real run, and says so.
        actual = self.home / "actual config"
        self.config_home.rename(actual)
        self.config_home.symlink_to(actual, target_is_directory=True)
        before = [path.read_bytes() for path in (launcher, thumbnailer, associations, opt_out)]
        result = self.install("--uninstall", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.said("install.dry_uninstall_exe", result.stdout), result.stdout)
        self.assertTrue(self.said("install.dry_uninstall_exe_unchecked", result.stdout), result.stdout)
        self.assertTrue(launcher.exists() and thumbnailer.exists())
        # Neither the default applications nor the opt-out marker change.
        self.assertEqual([path.read_bytes() for path in (launcher, thumbnailer, associations, opt_out)], before)

    def test_uninstall_finishes_and_reports_when_the_windows_program_handler_cannot_be_removed(self):
        self.write_sway_config(b"# Sway config\n")
        self.assertEqual(self.install().returncode, 0)
        launcher, thumbnailer, associations, opt_out = self.exe_registration()
        # A configuration folder that is a link: the launcher and the lists are not touched,
        # the thumbnailer is still removed, and the uninstall reports it and ends with success.
        actual = self.home / "actual config"
        self.config_home.rename(actual)
        self.config_home.symlink_to(actual, target_is_directory=True)
        before = [path.read_bytes() for path in (launcher, associations, opt_out)]
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.said("install.exe_handler_remove_failed", result.stderr), result.stderr)
        self.assertTrue(self.said("install.uninstalled", result.stdout), result.stdout)
        self.assertEqual([path.read_bytes() for path in (launcher, associations, opt_out)], before)
        self.assertFalse(thumbnailer.exists())

    def test_uninstall_removes_the_windows_program_handler_and_only_its_entries(self):
        self.write_sway_config(b"# Sway config\n")
        self.assertEqual(self.install().returncode, 0)
        launcher, thumbnailer, associations, opt_out = self.exe_registration()
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(launcher.exists())
        self.assertFalse(thumbnailer.exists())
        self.assertEqual(associations.read_text(), "[Default Applications]\n"
                         "application/x-msdownload=mine.desktop;\ntext/plain=editor.desktop;\n")
        self.assertTrue(opt_out.exists())

    def test_uninstall_announces_and_removes_the_apk_handler_and_only_its_entries(self):
        self.write_sway_config(b"# Sway config\n")
        self.assertEqual(self.install().returncode, 0)
        launcher = self.home / ".local/share/applications/swayshell-apk.desktop"
        launcher.parent.mkdir(parents=True, exist_ok=True)
        launcher.write_bytes(b"[Desktop Entry]\nX-Swayshell-Apk=true\nType=Application\n")
        associations = self.config_home / "mimeapps.list"
        associations.write_text(
            "[Default Applications]\n"
            "application/vnd.android.package-archive=swayshell-apk.desktop;mine.desktop;\n"
            "text/plain=editor.desktop;\n")
        before = [launcher.read_bytes(), associations.read_bytes()]
        dry = self.install("--uninstall", "--dry-run")
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertTrue(self.said("install.dry_uninstall_apk", dry.stdout), dry.stdout)
        self.assertEqual([launcher.read_bytes(), associations.read_bytes()], before)
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.said("install.android_handler_remove_failed", result.stderr), result.stderr)
        self.assertFalse(launcher.exists())
        self.assertEqual(associations.read_text(), "[Default Applications]\n"
                         "application/vnd.android.package-archive=mine.desktop;\ntext/plain=editor.desktop;\n")

    def test_install_rewrites_only_an_existing_apk_launcher_of_ours(self):
        self.write_sway_config(b"# Sway config\n")
        launcher = self.home / ".local/share/applications/swayshell-apk.desktop"
        self.assertEqual(self.install().returncode, 0)
        self.assertFalse(launcher.exists())
        launcher.parent.mkdir(parents=True, exist_ok=True)
        launcher.write_bytes(b"[Desktop Entry]\nX-Swayshell-Apk=true\nExec=/gone/android_handler.py open %f\n")
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        content = launcher.read_text(encoding="utf-8")
        self.assertNotIn("/gone/", content)
        self.assertIn("shell/modules/startmenu/android_handler.py", content)

    def test_uninstall_keeps_the_windows_program_files_the_user_changed(self):
        self.write_sway_config(b"# Sway config\n")
        self.assertEqual(self.install().returncode, 0)
        launcher, thumbnailer, associations, _ = self.exe_registration()
        launcher.write_text("[Desktop Entry]\nName=Mine\n")
        thumbnailer.write_text("[Thumbnailer Entry]\nExec=/usr/bin/mine %i %o\n")
        before = associations.read_bytes()
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(launcher.read_text(), "[Desktop Entry]\nName=Mine\n")
        self.assertEqual(thumbnailer.read_text(), "[Thumbnailer Entry]\nExec=/usr/bin/mine %i %o\n")
        self.assertEqual(associations.read_bytes(), before)
        # Keeping them is never silent.
        self.assertTrue(self.said("startmenu.exe_launcher_kept", result.stderr, path=launcher), result.stderr)
        self.assertTrue(self.said("startmenu.exe_thumbnailer_kept", result.stderr, path=thumbnailer), result.stderr)

    def test_uninstall_keeps_a_link_or_a_folder_in_place_of_the_windows_program_files_and_does_not_announce(self):
        self.write_sway_config(b"# Sway config\n")
        self.assertEqual(self.install().returncode, 0)
        launcher, thumbnailer, associations, _ = self.exe_registration()
        thumbnailer.unlink()
        associations.unlink()
        # The launcher is a link to a file and the thumbnailer a folder: neither is ours to remove.
        launcher.unlink()
        target = self.home / "mine.desktop"
        target.write_text("[Desktop Entry]\nX-Swayshell-RunExe=true\n")
        launcher.symlink_to(target)
        thumbnailer.mkdir()
        (thumbnailer / "inside").write_text("mine")
        dry = self.install("--uninstall", "--dry-run")
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertFalse(self.said("install.dry_uninstall_exe", dry.stdout), dry.stdout)
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(launcher.is_symlink() and target.exists())
        self.assertTrue((thumbnailer / "inside").exists())
        self.assertTrue(self.said("startmenu.exe_launcher_kept", result.stderr, path=launcher), result.stderr)
        self.assertTrue(self.said("startmenu.exe_thumbnailer_kept", result.stderr, path=thumbnailer), result.stderr)

    def test_uninstall_dry_run_is_silent_when_there_is_nothing_of_ours_to_remove(self):
        self.write_sway_config(b"# Sway config\n")
        self.assertEqual(self.install("--uninstall").returncode, 0)
        result = self.install("--uninstall", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.said("install.dry_uninstall_exe", result.stdout), result.stdout)
        # Neither does a launcher or thumbnailer that is not ours, nor lists without our entry.
        launcher, thumbnailer, associations, _ = self.exe_registration()
        launcher.write_text("[Desktop Entry]\nName=Mine\n")
        thumbnailer.write_text("[Thumbnailer Entry]\nExec=/usr/bin/mine %i %o\n")
        associations.write_text("[Default Applications]\ntext/plain=editor.desktop;\n")
        result = self.install("--uninstall", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.said("install.dry_uninstall_exe", result.stdout), result.stdout)

    def test_uninstall_keeps_a_thumbnailer_of_another_copy_with_a_notice(self):
        self.write_sway_config(b"# Sway config\n")
        self.assertEqual(self.install().returncode, 0)
        launcher, thumbnailer, _, _ = self.exe_registration()
        ours = thumbnailer.read_bytes()
        other = ours.replace(str(ROOT).encode(), b"/opt/other copy")
        self.assertNotEqual(other, ours)
        thumbnailer.write_bytes(other)
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(launcher.exists())  # The launcher is still ours.
        self.assertEqual(thumbnailer.read_bytes(), other)
        self.assertTrue(self.said("startmenu.exe_thumbnailer_kept", result.stderr, path=thumbnailer), result.stderr)

    @unittest.skipIf(os.getuid() == 0, "root puede leer pese a los permisos del archivo")
    def test_uninstall_still_removes_the_windows_program_handler_when_foot_fails(self):
        self.write_sway_config(b"# Sway config\n")
        stub, fragment = self.make_foot()
        stub.write_bytes(stub_ini(str(fragment)).encode() + b"font=Hack\n")
        launcher, thumbnailer, _, _ = self.exe_registration()
        stub.chmod(0)  # grep cannot read it: the include cannot be dropped.
        self.addCleanup(stub.chmod, 0o600)
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertTrue(self.said("install.foot_edit_failed", result.stderr, path=stub.parent), result.stderr)
        self.assertFalse(self.said("install.uninstalled", result.stdout), result.stdout)
        self.assertFalse(launcher.exists())
        self.assertFalse(thumbnailer.exists())

    def thumbnail_choice(self):
        """The registration of the .exe thumbnails and the record of their refusal."""
        return (self.home / ".local/share/thumbnailers/swayshell-exe.thumbnailer",
                self.config_dir / "exe-thumbnails-opt-out")

    def install_answering(self, answer):
        """Run the installer in a terminal: `answer` to the thumbnails question, no to every other one.

        Returns the exit status, what was printed on stderr and how often thumbnails were asked about.
        """
        master, terminal = pty.openpty()
        try:
            with tempfile.TemporaryFile() as err:
                with popen_in_group([str(ROOT / "scripts/install.sh")], stdin=terminal, stdout=subprocess.DEVNULL,
                                    stderr=err, env=self.env) as process:
                    answered = asked = 0
                    deadline = time.monotonic() + 60
                    while process.poll() is None and time.monotonic() < deadline:
                        questions = os.pread(err.fileno(), 1 << 20, 0).split(b"[S/n]")[:-1]
                        if len(questions) > answered:
                            thumbnails = b".exe" in questions[answered].rsplit(b"\n", 1)[-1]
                            asked += thumbnails
                            os.write(master, answer if thumbnails else b"n\n")
                            answered += 1
                        time.sleep(0.02)
                    process.wait(timeout=max(0.1, deadline - time.monotonic()))
                err.seek(0)
                return process.returncode, err.read().decode(), asked
        finally:
            os.close(terminal)
            os.close(master)

    def test_accepted_exe_thumbnails_are_activated_and_not_asked_again(self):
        self.write_sway_config(b"# Sway config\n")
        thumbnailer, refusal = self.thumbnail_choice()
        status, output, asked = self.install_answering(b"\n")
        self.assertEqual((status, asked), (0, 1), output)
        self.assertIn("exe_thumbnail.py", thumbnailer.read_text())
        self.assertFalse(refusal.exists())
        status, output, asked = self.install_answering(b"n\n")
        self.assertEqual((status, asked), (0, 0), output)
        self.assertTrue(thumbnailer.exists())

    def test_refused_exe_thumbnails_change_nothing_and_are_not_asked_again(self):
        self.write_sway_config(b"# Sway config\n")
        thumbnailer, refusal = self.thumbnail_choice()
        status, output, asked = self.install_answering(b"n\n")
        self.assertEqual((status, asked), (0, 1), output)
        self.assertFalse(thumbnailer.exists())
        self.assertTrue(refusal.exists())
        status, output, asked = self.install_answering(b"\n")
        self.assertEqual((status, asked), (0, 0), output)
        self.assertEqual(self.install("--yes").returncode, 0)
        self.assertFalse(thumbnailer.exists())

    def test_exe_thumbnails_need_consent_without_a_terminal(self):
        self.write_sway_config(b"# Sway config\n")
        thumbnailer, refusal = self.thumbnail_choice()
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(thumbnailer.exists())
        self.assertFalse(refusal.exists())

    def test_yes_activates_exe_thumbnails_on_a_first_install(self):
        self.write_sway_config(b"# Sway config\n")
        thumbnailer, refusal = self.thumbnail_choice()
        result = self.install("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(thumbnailer.exists())
        self.assertFalse(refusal.exists())

    def test_dry_run_only_announces_the_exe_thumbnails_question(self):
        self.write_sway_config(b"# Sway config\n")
        thumbnailer, refusal = self.thumbnail_choice()
        for options in (("--dry-run",), ("--dry-run", "--yes")):
            with self.subTest(options=options):
                result = self.install(*options)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(self.said("install.exe_thumbnails_offer", result.stderr), result.stderr)
                self.assertFalse(thumbnailer.exists())
                self.assertFalse(refusal.exists())

    def test_an_update_never_brings_back_removed_exe_thumbnails(self):
        self.write_sway_config(b"# Sway config\n")
        thumbnailer, refusal = self.thumbnail_choice()
        # An installation without the registration and without a record: an earlier version's removal.
        self.assertEqual(self.install().returncode, 0)
        result = self.install("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(thumbnailer.exists())
        self.assertFalse(refusal.exists())

    def test_exe_thumbnails_removed_from_the_menu_stay_removed_after_reinstalling(self):
        self.write_sway_config(b"# Sway config\n")
        thumbnailer, refusal = self.thumbnail_choice()
        self.assertEqual(self.install("--yes").returncode, 0)
        removal = self.run_command(sys.executable, "-IB", str(ROOT / "shell/modules/startmenu/exe_thumbnail.py"),
                                   "remove")
        self.assertEqual(removal.returncode, 0, removal.stderr)
        for arguments in (("--yes",), ("--uninstall",), ("--yes",)):
            with self.subTest(arguments=arguments):
                result = self.install(*arguments)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertFalse(thumbnailer.exists())
                self.assertTrue(refusal.exists())

    def test_uninstall_removes_accepted_exe_thumbnails_and_the_next_install_asks_again(self):
        self.write_sway_config(b"# Sway config\n")
        thumbnailer, _ = self.thumbnail_choice()
        self.assertEqual(self.install("--yes").returncode, 0)
        self.assertEqual(self.install("--uninstall").returncode, 0)
        self.assertFalse(thumbnailer.exists())
        status, output, asked = self.install_answering(b"\n")
        self.assertEqual((status, asked), (0, 1), output)
        self.assertTrue(thumbnailer.exists())

    def test_uninstall_dry_run_announces_the_copy_of_a_linked_unit(self):
        self.write_sway_config(b"# Sway config\n")
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        for name in ("swayshell-polkit.service", "swayshell.service"):
            with self.subTest(unit=name):
                unit = self.unit_dir / name
                unit.unlink()
                unit.symlink_to(ROOT / "systemd" / name)
                result = self.install("--uninstall", "--dry-run")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(self.said("install.dry_unit_backup", result.stdout, unit=unit), result.stdout)
                self.assertTrue(unit.is_symlink())
                self.assertEqual(list(self.unit_dir.glob("*.bak*")), [])

    def test_uninstall_dry_run_names_the_identical_copy_that_already_exists(self):
        self.write_sway_config(b"# Sway config\n")
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        for name in ("swayshell-polkit.service", "swayshell.service"):
            unit = self.unit_dir / name
            content = (ROOT / "systemd" / name).read_bytes() + b"Environment=MINE=1\n"
            for linked in (False, True):
                # The first name the backup would take, and a later one next to a different copy.
                for suffix in ("", ".AbCd1234"):
                    with self.subTest(unit=name, linked=linked, suffix=suffix):
                        first = unit.with_name(name + ".swayshell.bak")
                        copy = unit.with_name(first.name + suffix)
                        if suffix:
                            first.write_bytes(b"something else\n")
                        unit.unlink()
                        if linked:
                            target = self.home / f"mine-{name}"
                            target.write_bytes(content)
                            unit.symlink_to(target)
                            copy.symlink_to(target)
                        else:
                            unit.write_bytes(content)
                            copy.write_bytes(content)
                        before = sorted(self.unit_dir.glob("*.bak*"))
                        result = self.install("--uninstall", "--dry-run")
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertTrue(self.said("install.dry_unit_backup_found", result.stdout,
                                                  unit=unit, path=copy), result.stdout)
                        self.assertFalse(self.said("install.dry_unit_backup", result.stdout, unit=unit),
                                         result.stdout)
                        self.assertEqual(sorted(self.unit_dir.glob("*.bak*")), before)
                        for path in before:
                            path.unlink()
            unit.unlink()
            unit.write_bytes((ROOT / "systemd" / name).read_bytes())

    def test_uninstall_warns_about_the_unit_settings_it_leaves_behind(self):
        self.write_sway_config(b"# Sway config\n")
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        directories = [self.unit_dir / f"{name}.d"
                       for name in ("swayshell-polkit.service", "swayshell.service")]
        for directory in directories:
            directory.mkdir()
            (directory / "override.conf").write_bytes(b"[Service]\nEnvironment=MINE=1\n")
        for args in (("--uninstall", "--dry-run"), ("--uninstall",)):
            with self.subTest(args=args):
                result = self.install(*args)
                self.assertEqual(result.returncode, 0, result.stderr)
                output = result.stdout if "--dry-run" in args else result.stderr
                for directory in directories:
                    self.assertTrue(self.said("install.unit_dropins", output, path=directory), output)
                    self.assertTrue((directory / "override.conf").is_file())

    def test_uninstall_keeps_unrecognised_units_when_the_app_link_is_not_ours(self):
        self.write_sway_config(b"# Sway config\n")
        self.unit_dir.mkdir(parents=True)
        self.config_dir.mkdir(parents=True)
        app = self.config_dir / "app"
        other = self.home / "other-checkout"
        other.mkdir()
        units = [self.unit_dir / name for name in ("swayshell-polkit.service", "swayshell.service")]
        foreign = b"[Service]\nExecStart=/usr/bin/sleep infinity\n"
        # An edit of what the project shipped is the user's as well, even when it still looks like it.
        edited = [(ROOT / "systemd" / unit.name).read_bytes() + b"Environment=MINE=1\n" for unit in units]
        for destination in (None, other):
            if destination:
                app.symlink_to(destination)
            for kind, linked, contents in (("foreign", False, [foreign, foreign]),
                                           ("edited", False, edited),
                                           ("linked", True, [foreign, foreign])):
                with self.subTest(app=destination, kind=kind):
                    for unit, content in zip(units, contents):
                        unit.unlink(missing_ok=True)
                        if linked:
                            target = self.home / f"mine-{unit.name}"
                            target.write_bytes(content)
                            unit.symlink_to(target)
                        else:
                            unit.write_bytes(content)
                    for args, key in ((("--uninstall", "--dry-run"), "install.dry_unit_kept"),
                                      (("--uninstall",), "install.unit_kept")):
                        self.log.unlink(missing_ok=True)
                        result = self.install(*args)
                        self.assertEqual(result.returncode, 0, result.stderr)
                        output = result.stdout if "--dry-run" in args else result.stderr
                        for unit, content in zip(units, contents):
                            self.assertTrue(self.said(key, output, unit=unit, app=app), output)
                            # Nothing else is announced about a unit that stays.
                            self.assertEqual(sum(str(unit) in line for line in output.splitlines()), 1, output)
                            self.assertEqual(unit.is_symlink(), linked)
                            self.assertEqual(unit.read_bytes(), content)
                        calls = self.log.read_text().splitlines() if self.log.exists() else []
                        self.assertEqual([call for call in calls if "disable" in call or " stop " in call], [])
                        self.assertEqual(list(self.unit_dir.glob("*.bak*")), [])
                    self.assertEqual(app.is_symlink(), destination is not None)

    def test_uninstall_removes_shipped_units_when_no_app_link_exists(self):
        self.write_sway_config(b"# Sway config\n")
        self.unit_dir.mkdir(parents=True)
        agent = self.unit_dir / "swayshell-polkit.service"
        agent.write_bytes(self.previous_agent_unit())
        unit = self.unit_dir / "swayshell.service"
        unit.write_bytes((ROOT / "systemd" / unit.name).read_bytes())
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(agent.exists())
        self.assertFalse(unit.exists())

    def assert_uninstall_keeps_what_a_foreign_app_owns(self, replace, still_there, own_foot_ini=False):
        """Uninstalling with `app` replaced by something that is not our link changes nothing.

        With `own_foot_ini` the foot.ini is the user's own: their settings plus the include of the
        theme, which would be dropped (leaving the rest) if the copy were ours.
        """
        profile = self.home / ".bash_profile"
        keys = self.home / ".local/bin/swayshell-keys"
        app = self.config_dir / "app"
        result = self.install_with_login_answer(b"\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        units = [self.unit_dir / name for name in ("swayshell-polkit.service", "swayshell.service")]
        for unit in units:
            self.assertTrue(unit.is_file(), unit)
        # The theme and the stub of Foot are the generated ones: they would go if the copy were ours.
        stub, fragment = self.make_foot()
        if own_foot_ini:
            stub.write_bytes(b"[main]\nfont=Hack\n" + f"include={fragment}\n".encode() + b"pad=2x2\n")
        else:
            stub.write_bytes(stub_ini(str(fragment)).encode())
        # The Windows-program handler of that copy: its launcher names the script of the copy that
        # installed it and the lists hold its entries, so uninstalling from this one leaves them.
        exe_files = self.exe_registration()
        app.unlink()
        replace(app)
        portal = self.config_home / "xdg-desktop-portal/sway-portals.conf"
        files = (*units, self.sway_config, profile, stub, fragment, portal, *exe_files)
        before = {path: path.read_bytes() for path in files}
        links = {link: os.readlink(link) for link in (self.cli_link, keys)}
        self.assertIn(b"exec sway", before[profile])
        for args, key, stream in ((("--uninstall", "--dry-run"), "install.dry_blocks_kept", "stdout"),
                                  (("--uninstall",), "install.blocks_kept", "stderr")):
            with self.subTest(args=args):
                self.log.unlink(missing_ok=True)
                result = self.install(*args)
                self.assertEqual(result.returncode, 0, result.stderr)
                output = getattr(result, stream)
                self.assertTrue(self.said(key, output, app=app), output)
                unit_key = "install.dry_unit_kept" if "--dry-run" in args else "install.unit_kept"
                for unit in units:
                    self.assertTrue(self.said(unit_key, output, unit=unit, app=app), output)
                self.assertEqual({path: path.read_bytes() for path in before}, before)
                # Nor is the Windows-program handler announced, removed or reported as failed.
                for exe_key in ("install.dry_uninstall_exe", "install.dry_uninstall_exe_unchecked",
                                "install.exe_handler_remove_failed", "install.dry_uninstall_apk",
                                "install.dry_uninstall_apk_unchecked", "install.android_handler_remove_failed"):
                    for stream_text in (result.stdout, result.stderr):
                        self.assertFalse(self.said(exe_key, stream_text), stream_text)
                # Nor the portal configuration: it is neither removed nor announced as kept.
                for portal_key in ("install.dry_uninstall_portal", "install.portal_removed",
                                   "install.portal_kept", "install.dry_portal_kept"):
                    for stream_text in (result.stdout, result.stderr):
                        self.assertFalse(self.said(portal_key, stream_text, path=portal), stream_text)
                # Nothing about Foot or the links is announced, changed or removed.
                for stream_text in (result.stdout, result.stderr):
                    self.assertNotIn(str(stub.parent), stream_text)
                self.assertEqual({link: os.readlink(link) for link in links}, links)
                calls = self.log.read_text().splitlines() if self.log.exists() else []
                self.assertEqual([call for call in calls if "disable" in call or " stop " in call], [])
                self.assertEqual(list(self.unit_dir.glob("*.bak*")), [])
                self.assertTrue(os.path.lexists(app))
                still_there(app)

    def test_uninstall_from_another_copy_keeps_units_blocks_links_and_foot_of_the_installed_one(self):
        other = self.home / "other-checkout"
        other.mkdir()

        def still_there(app):
            self.assertEqual(os.readlink(app), str(other))

        self.assert_uninstall_keeps_what_a_foreign_app_owns(lambda app: app.symlink_to(other), still_there)

    def test_uninstall_from_another_copy_keeps_an_own_foot_ini_with_its_include(self):
        other = self.home / "other-checkout"
        other.mkdir()

        def still_there(app):
            self.assertEqual(os.readlink(app), str(other))

        self.assert_uninstall_keeps_what_a_foreign_app_owns(
            lambda app: app.symlink_to(other), still_there, own_foot_ini=True)

    def test_uninstall_keeps_everything_when_app_is_a_plain_file(self):
        def still_there(app):
            self.assertFalse(app.is_symlink())
            self.assertEqual(app.read_text(encoding="utf-8"), "not a link\n")

        self.assert_uninstall_keeps_what_a_foreign_app_owns(
            lambda app: app.write_text("not a link\n", encoding="utf-8"), still_there)

    def test_uninstall_keeps_everything_when_app_is_a_directory(self):
        def still_there(app):
            self.assertTrue(app.is_dir() and not app.is_symlink())

        self.assert_uninstall_keeps_what_a_foreign_app_owns(lambda app: app.mkdir(), still_there)

    def test_uninstall_keeps_everything_when_app_is_a_broken_link(self):
        gone = self.home / "gone-checkout"

        def still_there(app):
            self.assertEqual(os.readlink(app), str(gone))
            self.assertFalse(app.exists())

        self.assert_uninstall_keeps_what_a_foreign_app_owns(lambda app: app.symlink_to(gone), still_there)

    def test_uninstall_finishes_once_the_foreign_app_link_is_deleted(self):
        # The way out the messages give: delete `app` and run --uninstall again.
        profile = self.home / ".bash_profile"
        result = self.install_with_login_answer(b"\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        app = self.config_dir / "app"
        keys = self.home / ".local/bin/swayshell-keys"
        stub, fragment = self.make_foot()
        stub.write_bytes(stub_ini(str(fragment)).encode())
        self.assertTrue(keys.is_symlink())
        launcher, _, associations, _ = self.exe_registration()
        app.unlink()
        app.symlink_to(self.home / "gone-checkout")
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.said("install.blocks_kept", result.stderr, app=app), result.stderr)
        self.assertTrue(launcher.is_file())
        self.assertIn(b"swayshell-run-exe.desktop", associations.read_bytes())
        self.assertTrue((self.unit_dir / "swayshell.service").is_file())
        self.assertTrue(keys.is_symlink())
        self.assertTrue(stub.is_file())
        self.assertTrue(fragment.is_file())
        app.unlink()
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.said("install.blocks_kept", result.stderr, app=app), result.stderr)
        # Once `app` is gone the repeated run is the one of the copy and retires its handler too.
        self.assertFalse(launcher.exists())
        self.assertNotIn(b"swayshell-run-exe.desktop", associations.read_bytes())
        self.assertFalse((self.unit_dir / "swayshell.service").exists())
        self.assertFalse((self.unit_dir / "swayshell-polkit.service").exists())
        self.assertFalse(self.cli_link.is_symlink())
        self.assertFalse(keys.is_symlink())
        self.assertFalse(stub.exists())
        self.assertFalse(fragment.exists())
        # The installer created the profile, so --uninstall deletes it whole.
        self.assertFalse(profile.exists())

    def test_uninstall_with_a_foot_ini_that_cannot_be_edited_finishes_when_repeated(self):
        # The whole `--uninstall` in the isolated profile: mktemp fails whatever the permissions
        # (root included) while the flag exists, so the foot.ini is never edited.
        profile = self.home / ".bash_profile"
        keys = self.home / ".local/bin/swayshell-keys"
        app = self.config_dir / "app"
        units = [self.unit_dir / name for name in ("swayshell-polkit.service", "swayshell.service")]
        original = b"# keep this\n"
        self.write_sway_config(original)
        result = self.install_with_login_answer(b"\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(all(unit.is_file() for unit in units))
        self.assertNotEqual(self.sway_config.read_bytes(), original)
        self.assertIn(b"exec sway", profile.read_bytes())
        for link in (self.cli_link, keys, app):
            self.assertTrue(link.is_symlink(), link)
        stub, fragment = self.make_foot()
        content = b"[main]\nfont=Hack\n" + f"include={fragment}\n".encode() + b"pad=2x2\n"
        stub.write_bytes(content)
        theme = fragment.read_bytes()
        flag = self.home / "mktemp-fails"
        self.executable("mktemp", f'[ ! -f "{flag}" ] || exit 1\nexec "$(command -p -v mktemp)" "$@"\n')
        flag.touch()
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertTrue(self.said("install.foot_edit_failed", result.stderr, path=stub.parent), result.stderr)
        # The foot.ini and the theme its include= points to stay; everything before them is done.
        self.assertEqual(stub.read_bytes(), content)
        self.assertEqual(fragment.read_bytes(), theme)
        self.assertEqual(list(stub.parent.glob(".foot.ini.*")), [])
        for unit in units:
            self.assertFalse(unit.exists(), unit)
        self.assertEqual(self.sway_config.read_bytes(), original)
        self.assertFalse(profile.exists())
        for link in (self.cli_link, keys, app):
            self.assertFalse(link.is_symlink(), link)
        # Fixing the cause and repeating finishes the job.
        flag.unlink()
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.said("install.foot_edit_failed", result.stderr, path=stub.parent), result.stderr)
        self.assertEqual(stub.read_bytes(), content.replace(f"include={fragment}\n".encode(), b""))
        self.assertFalse(fragment.exists())
        for unit in units:
            self.assertFalse(unit.exists(), unit)
        self.assertEqual(self.sway_config.read_bytes(), original)
        self.assertFalse(profile.exists())
        for link in (self.cli_link, keys, app):
            self.assertFalse(link.is_symlink(), link)

    def test_uninstall_retries_do_not_repeat_identical_copies(self):
        self.write_sway_config(b"# Sway config\n")
        fake = (self.tools / "systemctl").read_text(encoding="utf-8").removeprefix("#!/bin/sh\n")
        agent = self.unit_dir / "swayshell-polkit.service"
        for linked in (False, True):
            with self.subTest(linked=linked):
                self.executable("systemctl", fake)
                result = self.install()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.fake_disable("exit 1")
                for copies, edit in enumerate((b"Environment=MINE=1\n", b"Environment=MINE=2\n"), 1):
                    content = self.previous_agent_unit() + edit
                    agent.unlink()
                    if linked:
                        target = self.home / f"mine-{copies}.service"
                        target.write_bytes(content)
                        agent.symlink_to(target)
                    else:
                        agent.write_bytes(content)
                    for _ in range(3):
                        result = self.install("--uninstall")
                        self.assertNotEqual(result.returncode, 0)
                        found = list(self.unit_dir.glob("*.bak*"))
                        self.assertEqual(len(found), copies, found)
                        # Every attempt names the copy that holds what is there now.
                        current = [path for path in found
                                   if path.is_symlink() == linked and path.read_bytes() == content]
                        self.assertEqual(len(current), 1, found)
                        self.assertTrue(self.said("install.unit_backup", result.stderr,
                                                  unit=agent, path=current[0]), result.stderr)
                for path in self.unit_dir.glob("*.bak*"):
                    path.unlink()
                agent.unlink()

    def test_cli_restart_refreshes_the_installed_units(self):
        self.write_sway_config(b"# Sway config\n")
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        agent = self.unit_dir / "swayshell-polkit.service"
        agent.write_bytes(self.previous_agent_unit())
        self.log.unlink()
        result = self.cli("restart")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(agent.read_bytes(), (ROOT / "systemd" / agent.name).read_bytes())
        self.assertEqual(self.log.read_text().splitlines(), [
            "--user is-active --quiet swayshell-polkit.service",
            "--user daemon-reload",
            "--user try-restart swayshell-polkit.service",
            "--user restart swayshell.service",
        ])

    def test_managed_keybindings_follow_user_bindings_and_survive_reinstall(self):
        # Exercise the default configuration directory and an XDG path with spaces.
        for config_home in (self.home / ".config", self.home / "custom config"):
            with self.subTest(config_home=config_home):
                self.env["XDG_CONFIG_HOME"] = str(config_home)
                sway_config = config_home / "sway" / "config"
                sway_config.parent.mkdir(parents=True)
                original = b"bindsym Mod4+t exec foot"
                sway_config.write_bytes(original)
                keybindings = config_home / "swayshell" / "keybindings.conf"
                result = self.install("--dry-run")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertFalse(keybindings.exists())
                result = self.install()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(keybindings.read_bytes(), b"")
                self.assertEqual(stat.S_IMODE(keybindings.stat().st_mode), 0o600)
                custom = config_home != self.home / ".config"
                # A path with spaces needs the form whose quotes reach wordexp: Sway takes off the ones
                # around an argument that starts with them.
                include = (f"include /.'{keybindings}'" if custom else f"include {keybindings}").encode()
                installed = sway_config.read_bytes()
                self.assertLess(installed.index(original), installed.index(b"# BEGIN swayshell"))
                self.assertLess(installed.index(b"# BEGIN swayshell"), installed.index(include))
                rule = b'for_window [app_id="^swayshell-maintenance(-[a-z-]+)?$"] floating enable'
                self.assertEqual(installed.count(rule), 1)
                self.assertLess(installed.index(b"# BEGIN swayshell"), installed.index(rule))
                self.assertLess(installed.index(rule), installed.index(b"# END swayshell"))
                files = b"bindsym Mod4+e exec --no-startup-id ~/.local/bin/swayshell-keys files"
                self.assertEqual(installed.count(files), 1)
                self.assertLess(installed.index(files), installed.index(include))
                task_manager = b"bindsym Control+Shift+Escape exec --no-startup-id ~/.local/bin/swayshellctl task-manager"
                self.assertEqual(installed.count(task_manager), 1)
                self.assertLess(installed.index(files), installed.index(task_manager))
                self.assertLess(installed.index(task_manager), installed.index(include))
                task_view = b"bindsym Mod4+Tab exec --no-startup-id ~/.local/bin/swayshell-keys task-view"
                self.assertEqual(installed.count(task_view), 1)
                self.assertLess(installed.index(task_view), installed.index(include))
                self.assertLess(installed.index(include), installed.index(b"# END swayshell"))
                outputs = keybindings.with_name("outputs.conf")
                self.assertEqual(outputs.read_bytes(), b"")
                self.assertEqual(stat.S_IMODE(outputs.stat().st_mode), 0o600)
                outputs_include = include.replace(b"keybindings.conf", b"outputs.conf")
                self.assertEqual(installed.count(outputs_include), 1)
                self.assertLess(installed.index(include), installed.index(outputs_include))
                self.assertLess(installed.index(outputs_include), installed.index(b"# END swayshell"))
                keybindings.write_bytes(b"bindsym Mod4+y exec foot\n")
                outputs.write_bytes(b"# mine\n")
                result = self.install()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(sway_config.read_bytes(), installed)
                self.assertEqual(keybindings.read_bytes(), b"bindsym Mod4+y exec foot\n")
                self.assertEqual(outputs.read_bytes(), b"# mine\n")
                # Una instalación anterior sin el archivo lo recibe al reinstalar.
                outputs.unlink()
                result = self.install()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(outputs.read_bytes(), b"")
                outputs.write_bytes(b"# mine\n")
                result = self.install("--uninstall")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(sway_config.read_bytes(), original)
                self.assertEqual(keybindings.read_bytes(), b"bindsym Mod4+y exec foot\n")
                self.assertEqual(outputs.read_bytes(), b"# mine\n")
                # Un archivo propio que no es regular detiene la instalación y se dice cuál es.
                for user_file in (keybindings, outputs):
                    user_file.unlink()
                    user_file.symlink_to(user_file.with_name("elsewhere"))
                    result = self.install()
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(str(user_file), result.stderr)
                    self.assertEqual(sway_config.read_bytes(), original)
                    user_file.unlink()
                    user_file.touch()

    def test_autostart_preserves_user_files_binding(self):
        generated = b"bindsym Mod4+e exec --no-startup-id ~/.local/bin/swayshell-keys files"
        binding = b'bindsym --no-repeat "$mod+e" exec my-file-manager\n'
        keybindings = self.config_home / "swayshell/keybindings.conf"
        keybindings.parent.mkdir(parents=True)
        shortcut_file = self.sway_config.parent / "shortcuts"
        shortcut_file.parent.mkdir(parents=True)
        shortcut_file.write_bytes(binding)
        for user_config in (
            b"bindsym Mod4+e exec my-file-manager\n",
            b"set $mod Mod4\n" + binding,
            b"set $mod Mod4\ninclude shortcuts\n",
        ):
            with self.subTest(user_config=user_config):
                self.sway_config.write_bytes(user_config)
                for _ in range(2):
                    result = self.install()
                    self.assertEqual(result.returncode, 0, result.stderr)
                    installed = self.sway_config.read_bytes()
                    self.assertTrue(installed.startswith(user_config))
                    self.assertNotIn(generated, installed)
        self.assertEqual(shortcut_file.read_bytes(), binding)
        keybindings.write_bytes(b"bindsym Mod4+e exec my-file-manager\n")
        self.sway_config.write_bytes(b"# bindsym Mod4+e exec example\n")
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(generated, self.sway_config.read_bytes())

    def test_autostart_adds_window_switching_only_on_free_combinations(self):
        forward = b"bindsym Mod1+Tab focus next"
        backward = b"bindsym Mod1+Shift+Tab focus prev"
        self.sway_config.parent.mkdir(parents=True, exist_ok=True)
        self.sway_config.write_bytes(b"# mine\n")
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        installed = self.sway_config.read_bytes().splitlines()
        self.assertEqual((installed.count(forward), installed.count(backward)), (1, 1))
        for combo in (b"Mod1+Tab", b"Alt+Tab"):
            with self.subTest(combo=combo):
                self.sway_config.write_bytes(b"bindsym " + combo + b" exec my-switcher\n")
                result = self.install()
                self.assertEqual(result.returncode, 0, result.stderr)
                installed = self.sway_config.read_bytes()
                self.assertNotIn(forward, installed)
                self.assertIn(backward, installed)

    def test_autostart_adds_the_search_palette_only_on_a_free_combination(self):
        generated = b"bindsym Mod4+p exec --no-startup-id ~/.local/bin/swayshell-keys search"
        self.sway_config.parent.mkdir(parents=True, exist_ok=True)
        self.sway_config.write_bytes(b"# mine\n")
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.sway_config.read_bytes().splitlines().count(generated), 1)
        self.sway_config.write_bytes(b"set $mod Mod4\nbindsym $mod+p exec my-launcher\n")
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(generated, self.sway_config.read_bytes())

    NEW_SHORTCUTS = (
        b"# swayshell new shortcuts",
        b"bindsym --no-warn Mod4+space exec --no-startup-id ~/.local/bin/swayshell-keys startmenu",
        b"bindsym Mod4+Control+space focus mode_toggle",
        b"bindsym Mod1+F4 kill",
    )

    def install_twice(self):
        for _ in range(2):
            result = self.install()
            self.assertEqual(result.returncode, 0, result.stderr)
        return self.sway_config.read_bytes()

    def installed_before_the_new_shortcuts(self):
        lines = self.install_twice().splitlines(keepends=True)
        self.sway_config.write_bytes(b"".join(
            line for line in lines if line.rstrip(b"\n") not in self.NEW_SHORTCUTS))

    def add_own_lines(self, *own):
        lines = self.sway_config.read_bytes().splitlines(keepends=True)
        index = next(i for i, line in enumerate(lines) if b"sway-base.conf" in line)
        lines[index + 1:index + 1] = [line + b"\n" for line in own]
        self.sway_config.write_bytes(b"".join(lines))

    def settings_file(self, *lines):
        keybindings = self.config_home / "swayshell/keybindings.conf"
        keybindings.parent.mkdir(parents=True, exist_ok=True)
        keybindings.write_bytes(b"".join(line + b"\n" for line in (b"# generated", *lines)))
        return keybindings

    def update_without_installer(self):
        for _ in range(2):
            result = self.cli("apply", "--if-missing")
            self.assertEqual(result.returncode, 0, result.stderr)
        return self.sway_config.read_bytes()

    def assert_new_shortcuts(self, content, count):
        lines = content.splitlines()
        for line in self.NEW_SHORTCUTS:
            self.assertEqual(lines.count(line), count, line)

    def test_a_new_install_gets_the_new_shortcuts_once(self):
        self.assert_new_shortcuts(self.install_twice(), 1)

    def test_an_untouched_installation_gets_the_new_shortcuts_from_the_installer(self):
        for saved in ((), (b"# swayshell-overrides: []",)):
            with self.subTest(saved=saved):
                self.installed_before_the_new_shortcuts()
                self.settings_file(*saved)
                self.assert_new_shortcuts(self.install_twice(), 1)

    def test_an_untouched_installation_gets_the_new_shortcuts_without_the_installer(self):
        self.installed_before_the_new_shortcuts()
        version = json.dumps({"loaded_config_file_name": str(self.sway_config)})
        self.executable("swaymsg", 'printf "%s\\n" "$*" >> "$HOME/swaymsg.log"\n'
                                   f"[ \"$1\" = reload ] || printf '%s' {shlex.quote(version)}\n")
        self.env["SWAYSOCK"] = str(self.home / "sway.sock")
        content = self.update_without_installer()
        self.assert_new_shortcuts(content, 1)
        # Ahead of the Settings file, which keeps the last word.
        self.assertLess(content.index(self.NEW_SHORTCUTS[0]), content.index(b"keybindings.conf"))
        self.assertEqual((self.home / "swaymsg.log").read_text().splitlines().count("reload"), 1)

    def test_the_installer_adds_the_new_shortcuts_without_reloading_when_asked_not_to(self):
        self.installed_before_the_new_shortcuts()
        self.set_sway_session()
        self.executable("swaymsg", 'printf "%s\\n" "$*" >> "$HOME/swaymsg.log"\n')
        (self.home / "active").unlink(missing_ok=True)  # The service is stopped.
        result = self.install("--no-reload")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_new_shortcuts(self.sway_config.read_bytes(), 1)
        log = self.home / "swaymsg.log"
        self.assertNotIn("reload", log.read_text().splitlines() if log.exists() else [])

    def test_a_read_only_sway_config_gets_no_new_shortcuts_without_the_installer(self):
        self.installed_before_the_new_shortcuts()
        before = self.sway_config.read_bytes()
        self.sway_config.chmod(0o444)
        result = self.cli("apply", "--if-missing")
        # The service still starts: it only warns.
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.sway_config.read_bytes(), before)
        self.assertEqual(self.sway_config.stat().st_mode & 0o777, 0o444)
        self.assertIn(str(self.sway_config), result.stderr)

    def test_without_a_sway_session_no_reload_is_asked_for(self):
        self.installed_before_the_new_shortcuts()
        self.env.pop("SWAYSOCK", None)
        result = self.cli("apply", "--if-missing")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_new_shortcuts(self.sway_config.read_bytes(), 1)
        self.assertNotIn("swaymsg reload", result.stderr)

    def test_a_shortcut_changed_in_settings_leaves_every_key_as_it_was(self):
        changed = (
            (b'# swayshell-overrides: [{"mode":"default","from":"Mod4+space","to":"Mod4+t",'
             b'"command":"focus mode_toggle","flags":[]}]'),
            b"unbindsym Mod4+space", b"bindsym Mod4+t focus mode_toggle")
        for update in (self.install_twice, self.update_without_installer):
            with self.subTest(update=update.__name__):
                self.installed_before_the_new_shortcuts()
                keybindings = self.settings_file(*changed)
                saved = keybindings.read_bytes()
                self.assert_new_shortcuts(update(), 0)
                self.assertEqual(keybindings.read_bytes(), saved)

    def test_an_own_sway_shortcut_leaves_every_key_as_it_was(self):
        included = self.sway_config.parent / "mine"
        for own in (
            (b"bindsym Mod4+b exec mine",),
            (b"unbindsym Mod4+Shift+q",),
            (b"bindcode Mod4+56 exec mine",),
            (b"bindsym {", b"    Mod4+b exec mine", b"}"),
            (b'mode "mine" {', b"    bindsym b exec mine", b"}"),
            (b"include " + os.fsencode(shlex.quote(str(included))),),
        ):
            for update in (self.install_twice, self.update_without_installer):
                with self.subTest(own=own, update=update.__name__):
                    self.sway_config.unlink(missing_ok=True)
                    self.installed_before_the_new_shortcuts()
                    included.write_bytes(b"bindsym Mod4+b exec mine\n")
                    self.add_own_lines(*own)
                    before = self.sway_config.read_bytes()
                    after = update()
                    self.assert_new_shortcuts(after, 0)
                    self.assertEqual(after, before)

    def test_an_own_config_without_the_base_gets_no_new_shortcuts(self):
        self.sway_config.parent.mkdir(parents=True, exist_ok=True)
        self.sway_config.write_bytes(b"set $mod Mod4\nbindsym $mod+space focus mode_toggle\n")
        self.assert_new_shortcuts(self.install_twice(), 0)

    def test_new_shortcuts_already_given_stay_when_others_change_later(self):
        self.install_twice()
        self.add_own_lines(b"bindsym Mod4+b exec mine", b'mode "mine" {', b"    bindsym Mod4+space exec mine", b"}",
                           b"bindsym --locked {", b"    Mod1+F4 exec mine", b"}")
        self.settings_file(b"# swayshell-overrides: [{}]")
        lines = self.install_twice().splitlines()
        self.assertEqual(lines.count(self.NEW_SHORTCUTS[1]), 1)
        self.assertEqual(lines.count(self.NEW_SHORTCUTS[2]), 1)
        # The combination the user took is left alone.
        self.assertNotIn(self.NEW_SHORTCUTS[3], lines)

    def test_own_shortcuts_written_with_the_base_variables_keep_their_keys(self):
        self.install_twice()
        self.add_own_lines(b"bindsym $mod+space exec mine", b"bindsym $mod+Control+space exec other")
        lines = self.install_twice().splitlines()
        self.assertNotIn(self.NEW_SHORTCUTS[1], lines)
        self.assertNotIn(self.NEW_SHORTCUTS[2], lines)
        self.assertEqual(lines.count(self.NEW_SHORTCUTS[3]), 1)

    def test_the_new_shortcuts_are_written_inside_the_managed_block_only(self):
        self.installed_before_the_new_shortcuts()
        lines = self.sway_config.read_bytes().splitlines(keepends=True)
        include = next(line for line in lines if b"keybindings.conf" in line)
        self.sway_config.write_bytes(include + b"".join(lines))
        content = self.update_without_installer()
        self.assert_new_shortcuts(content, 1)
        self.assertLess(content.index(b"# BEGIN swayshell"), content.index(self.NEW_SHORTCUTS[0]))
        # With the line only outside the block, nothing is written.
        lines.remove(include)
        moved = include + b"".join(lines)
        self.sway_config.write_bytes(moved)
        self.assertEqual(self.update_without_installer(), moved)

    def test_only_a_regular_settings_file_counts_as_untouched(self):
        script = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))
        content = script["MANAGED_BASE"] + b"\n"
        source = self.home / "sway-config"
        comments = self.home / "comments.conf"
        comments.write_bytes(b"# generated\n")
        self.assertTrue(script["shortcuts_untouched"](content, source, comments))
        link = self.home / "link.conf"
        link.symlink_to(comments)
        self.assertFalse(script["shortcuts_untouched"](content, source, link))
        fifo = self.home / "fifo.conf"
        os.mkfifo(fifo)

        def blocked(*_):
            raise AssertionError("waited for a writer of the FIFO")

        self.addCleanup(signal.signal, signal.SIGALRM, signal.signal(signal.SIGALRM, blocked))
        signal.alarm(10)
        try:
            self.assertFalse(script["shortcuts_untouched"](content, source, fifo))
        finally:
            signal.alarm(0)

    def test_a_path_with_a_colon_a_hash_or_a_tilde_can_be_included(self):
        script = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))
        for name in ("a:b.conf", "a#b.conf", "a~b.conf", "a #~.conf", "a=~b.conf", "a=:~b.conf"):
            with self.subTest(name=name):
                keys = self.home / name
                keys.write_bytes(b"")
                self.assertFalse(script["unsafe_include_path"](keys))
                argument = script["include_argument"](keys)
                # Bare after Sway strips the quotes, wordexp(3) would expand these.
                if "=~" in name or ":~" in name:
                    self.assertEqual(argument, f"/.'{keys}'")
                expanded = script["expand_config"](f"include {argument}", self.home / "sway-config", keys)
                self.assertTrue(expanded["managed"])

    def test_a_base_path_that_cannot_be_included_is_refused(self):
        config = self.home / "sway-config"
        script = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))
        original = script["MANAGED_BASE"] + b"\n"
        config.write_bytes(original)
        with patch.dict(os.environ, self.env), \
                patch.dict(script["update"].__globals__, {"ROOT": Path("/opt/a'b")}), \
                self.assertRaisesRegex(ValueError, re.escape("/opt/a'b/config/sway-base.conf")):
            script["update"](config, uninstall=False, dry_run=True)
        self.assertEqual(config.read_bytes(), original)

    def test_autostart_preserves_the_users_task_manager_combination(self):
        generated = b"bindsym Control+Shift+Escape exec --no-startup-id ~/.local/bin/swayshellctl task-manager"
        shortcut_file = self.sway_config.parent / "shortcuts"
        shortcut_file.parent.mkdir(parents=True)
        binding = b'bindsym --no-repeat "Shift+$control+Escape" exec custom-monitor\n'
        shortcut_file.write_bytes(binding)
        keybindings = self.config_home / "swayshell/keybindings.conf"
        keybindings.parent.mkdir(parents=True)
        for user_config, overrides in (
            (b"bindsym Shift+Control+Escape exec custom-monitor\n", b""),
            (b"set $control Ctrl\ninclude shortcuts\n", b""),
            (b"# bindsym Control+Shift+Escape exec example\n", b"bindsym Ctrl+Shift+Escape exec custom-monitor\n"),
        ):
            with self.subTest(user_config=user_config):
                self.sway_config.write_bytes(user_config)
                keybindings.write_bytes(overrides)
                for _ in range(2):
                    result = self.install()
                    self.assertEqual(result.returncode, 0, result.stderr)
                    installed = self.sway_config.read_bytes()
                    self.assertTrue(installed.startswith(user_config))
                    self.assertNotIn(generated, installed)
                    self.assertIn(b"swayshell-keys files\n", installed)
                self.assertEqual(keybindings.read_bytes(), overrides)
        self.assertEqual(shortcut_file.read_bytes(), binding)

    def test_autostart_defaults_to_xdg_and_rejects_sway_command_separators(self):
        sway_config = self.config_home / "sway" / "config"
        helper = ["/usr/bin/python3", str(ROOT / "scripts/sway-autostart.py"), str(sway_config)]
        result = run_in_group(helper, env=self.env, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        keybindings = self.config_home / "swayshell" / "keybindings.conf"
        self.assertTrue(keybindings.is_file())
        initial = sway_config.read_bytes()
        self.assertIn(f"include {keybindings}\n".encode(), initial)
        for delimiter in (";", ","):
            with self.subTest(delimiter=delimiter):
                invalid = keybindings.with_name(f"first{delimiter}second.conf")
                result = run_in_group([*helper, "--keybindings", str(invalid)], env=self.env, timeout=60)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(sway_config.read_bytes(), initial)
                self.assertFalse(invalid.exists())

    def test_active_install_restarts_and_preserves_directory_modes(self):
        self.set_sway_session()
        (self.home / "active").touch()
        (self.home / "enabled").touch()
        (self.home / "reset-fails").touch()
        directories = (self.config_dir, self.config_dir / "modules",
                       self.unit_dir, self.cli_link.parent)
        for directory in directories:
            directory.mkdir(mode=0o755, parents=True)
            directory.chmod(0o750)

        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(calls[-5:], [
            "--user enable swayshell.service",
            "--user import-environment WAYLAND_DISPLAY SWAYSOCK",
            "--user reset-failed swayshell.service",
            "--user restart swayshell-polkit.service",
            "--user restart swayshell.service",
        ])
        self.assertNotIn("--user disable swayshell.service", calls)
        self.assertFalse(any("enable --now" in call for call in calls))
        self.assertFalse(self.state_path.exists())  # ExecStartPre owns preparation on restart.
        for directory in directories:
            self.assertEqual(directory.stat().st_mode & 0o777, 0o750)

    def test_install_defers_activation_without_a_sway_socket_and_wayland_display(self):
        self.set_sway_session()
        socket_path = self.env["SWAYSOCK"]
        regular_file = self.home / "not-a-socket"
        regular_file.touch()
        (self.home / "active").touch()  # A manager-reported service is insufficient.
        for sock, display in (
            (None, "wayland-test"), (socket_path, None),
            (str(self.home / "missing.sock"), "wayland-test"),
            (str(regular_file), "wayland-test"),
        ):
            with self.subTest(socket=sock, display=display):
                for key, value in (("SWAYSOCK", sock), ("WAYLAND_DISPLAY", display)):
                    self.env.pop(key, None)
                    if value is not None:
                        self.env[key] = value
                self.log.unlink(missing_ok=True)
                result = self.install()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("arrancará al iniciar sesión en Sway", result.stdout)
                self.assertEqual(self.log.read_text().splitlines(), [
                    "--user show-environment",
                    "--user is-active --quiet swayshell.service", "--user daemon-reload",
                    "--user enable swayshell-polkit.service", "--user enable swayshell.service",
                ])
                self.assertTrue((self.unit_dir / "swayshell.service").is_file())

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
        self.assertFalse((self.unit_dir / "swayshell-polkit.service").exists())
        self.assertTrue(module.is_dir())
        self.assertTrue(config.is_file())
        self.assertTrue(self.state_path.is_file())
        calls = self.log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(calls.count("--user disable --now swayshell.service"), 1)
        self.assertNotIn("--user start swayshell.service", calls)

    def test_uninstall_warns_about_the_windows_vm_without_running_podman(self):
        self.executable("podman", 'printf "%s\\n" "$*" >> "$HOME/podman.log"\n')
        self.assertEqual(self.install().returncode, 0)
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("Windows", result.stdout + result.stderr)

        self.assertEqual(self.install().returncode, 0)
        state = self.state_home / "swayshell/windows-vm.json"
        state.write_text("{}", encoding="utf-8")
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Windows", result.stderr)
        self.assertEqual(state.read_text(encoding="utf-8"), "{}")
        self.assertFalse((self.home / "podman.log").exists())

    def test_uninstall_removes_generated_sway_config(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        installed = self.sway_config.read_bytes()
        default_bg = os.fsencode(f'output * bg "{ROOT / "assets/wallpapers/swayshell-maple-1.png"}" fill')
        self.assertIn(b"/config/sway-base.conf", installed)
        self.assertIn(b"# swayshell default wallpaper\n" + default_bg + b"\n", installed)
        self.assert_only_systemd_include_names_system_config(installed)
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual(self.sway_config.read_bytes(), installed)
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.sway_config.exists())

    def make_foot(self):
        foot = self.config_home / "foot"
        foot.mkdir(parents=True, exist_ok=True)
        fragment = foot / "swayshell-theme.ini"
        palette = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))["sway_palette"](self.config_dir)
        fragment.write_bytes(theme_ini(palette).encode())
        return foot / "foot.ini", fragment

    def test_uninstall_removes_the_exact_foot_stub(self):
        stub, fragment = self.make_foot()
        stub.write_bytes(stub_ini(str(fragment)).encode())
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(stub.exists())
        self.assertFalse(fragment.exists())

    def test_uninstall_keeps_user_settings_and_drops_only_the_include(self):
        stub, fragment = self.make_foot()
        include = f"include={fragment}\n"
        stub.write_bytes(stub_ini(str(fragment)).encode() + b"font=Hack\n")
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(fragment.exists())
        self.assertEqual(stub.read_bytes(),
                         stub_ini(str(fragment)).replace(include, "").encode() + b"font=Hack\n")

    def test_uninstall_keeps_a_foot_ini_that_never_carried_the_include(self):
        stub, fragment = self.make_foot()
        original = b"[main]\nfont=Hack\n"
        stub.write_bytes(original)
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(stub.read_bytes(), original)
        self.assertFalse(fragment.exists())

    def test_uninstall_keeps_a_symlinked_foot_ini(self):
        stub, fragment = self.make_foot()
        target = self.home / "elsewhere.ini"
        original = stub_ini(str(fragment)).encode()
        target.write_bytes(original)
        stub.symlink_to(target)
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(stub.is_symlink())
        self.assertEqual(target.read_bytes(), original)
        self.assertFalse(fragment.exists())

    def test_uninstall_keeps_non_utf8_lines_of_the_user_foot_ini(self):
        stub, fragment = self.make_foot()
        include = f"include={fragment}\n".encode()
        original = b"# caf\xe9 latin-1\n" + include + b"pad=2x2\n"
        stub.write_bytes(original)
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(stub.read_bytes(), original.replace(include, b""))

    def test_uninstall_dry_run_touches_nothing_under_foot(self):
        stub, fragment = self.make_foot()
        include = f"include={fragment}\n".encode()
        original = b"# caf\xe9 latin-1\n" + include + b"pad=2x2\n"
        stub.write_bytes(original)
        fragment_bytes = fragment.read_bytes()
        result = self.install("--uninstall", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(stub.read_bytes(), original)
        self.assertEqual(fragment.read_bytes(), fragment_bytes)

    def test_uninstall_dry_run_announces_a_linked_foot_ini_that_keeps_the_include(self):
        stub, fragment = self.make_foot()
        fragment.unlink()
        target = self.home / "elsewhere.ini"
        stub.symlink_to(target)
        # With the theme gone, only a readable link that still holds the include= line is announced.
        for content, announced in ((b"[main]\nfont=Hack\n" + f"include={fragment}\n".encode(), True),
                                   (b"[main]\nfont=Hack\n", False)):
            with self.subTest(announced=announced):
                target.write_bytes(content)
                result = self.install("--uninstall", "--dry-run")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.said("install.dry_uninstall_foot", result.stdout, path=stub.parent), announced,
                                 result.stdout)
                self.assertTrue(stub.is_symlink())
                self.assertEqual(target.read_bytes(), content)

    def test_uninstall_dry_run_preserves_foreign_foot_theme(self):
        stub, fragment = self.make_foot()
        foreign = b"[colors]\nbackground=123456\n"
        fragment.write_bytes(foreign)
        original = b"[main]\nfont=Custom\n"
        stub.write_bytes(original)
        result = self.install("--uninstall", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(fragment.read_bytes(), foreign)
        self.assertNotIn(str(fragment), result.stdout)
        self.assertEqual(stub.read_bytes(), original)
        self.assertFalse(self.log.exists())

    def test_stub_body_of_install_sh_matches_stub_ini(self):
        # The literal stub of scripts/install.sh must stay byte for byte what
        # swayshell.foot_theme.stub_ini writes: run the real shell function and
        # compare its output with the Python stub.
        text = (ROOT / "scripts/install.sh").read_text(encoding="utf-8")
        literals = re.search(r"^stub_header='[^']*'\nstub_note='[^']*'$", text, re.MULTILINE)
        function = re.search(r"^stub_body\(\) \{.*?^\}", text, re.MULTILINE | re.DOTALL)
        self.assertIsNotNone(literals, "stub literals not found in scripts/install.sh")
        self.assertIsNotNone(function, "stub_body() not found in scripts/install.sh")
        fragment = str(self.config_home / "foot/swayshell-theme.ini")
        harness = "\n".join((literals.group(0), function.group(0),
                             "foot_theme=$1", "stub_body"))
        # Pipes in binary mode: run_in_group gives text, and translating line ends would not be byte for byte.
        with popen_in_group(["bash", "-c", harness, "stub_body", fragment],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            output, errors = process.communicate(timeout=60)
        self.assertEqual(process.returncode, 0, errors)
        self.assertEqual(output, stub_ini(fragment).encode())

    def test_is_arch_does_not_cache_a_no_while_python_is_missing(self):
        # Python can be installed later by the installer itself: asking before that must not
        # leave a cached "no" behind. Run the real functions with a stand-in interpreter.
        text = (ROOT / "scripts/install.sh").read_text(encoding="utf-8")
        declaration = re.search(r"^arch_system=$", text, re.MULTILINE)
        function = re.search(r"^is_arch\(\) \{.*?^\}", text, re.MULTILINE | re.DOTALL)
        self.assertIsNotNone(declaration, "arch_system= not found in scripts/install.sh")
        self.assertIsNotNone(function, "is_arch() not found in scripts/install.sh")
        with tempfile.TemporaryDirectory() as directory:
            stand_in = Path(directory) / "python3"
            stand_in.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            stand_in.chmod(0o700)
            refusing = Path(directory) / "refusing"
            refusing.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            refusing.chmod(0o700)
            harness = "\n".join((
                declaration.group(0), function.group(0), 'root=/nonexistent', 'translator=',
                'if is_arch; then echo before=yes; else echo before=no; fi',
                'translator=$1',
                'if is_arch; then echo after=yes; else echo after=no; fi',
                'translator=$2',
                'if is_arch; then echo cached=yes; else echo cached=no; fi',
            ))
            result = run_in_group(["bash", "-c", harness, "is_arch", str(stand_in), str(refusing)], timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        # Without Python nothing is decided; once it exists the answer is asked and then kept.
        self.assertEqual(result.stdout.split(), ["before=no", "after=yes", "cached=yes"])

    def test_is_arch_caches_a_no_once_python_has_answered(self):
        text = (ROOT / "scripts/install.sh").read_text(encoding="utf-8")
        declaration = re.search(r"^arch_system=$", text, re.MULTILINE)
        function = re.search(r"^is_arch\(\) \{.*?^\}", text, re.MULTILINE | re.DOTALL)
        self.assertIsNotNone(declaration)
        self.assertIsNotNone(function)
        with tempfile.TemporaryDirectory() as directory:
            refusing = Path(directory) / "refusing"
            refusing.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            refusing.chmod(0o700)
            accepting = Path(directory) / "accepting"
            accepting.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            accepting.chmod(0o700)
            harness = "\n".join((
                declaration.group(0), function.group(0), 'root=/nonexistent', 'translator=$1',
                'if is_arch; then echo first=yes; else echo first=no; fi',
                'translator=$2',
                'if is_arch; then echo second=yes; else echo second=no; fi',
            ))
            result = run_in_group(["bash", "-c", harness, "is_arch", str(refusing), str(accepting)], timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.split(), ["first=no", "second=no"])

    def test_sway_managed_block_imports_the_portal_environment(self):
        original = b"set $mod Mod4\n"
        self.write_sway_config(original)
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        managed = self.sway_config.read_bytes().split(b"# BEGIN swayshell", 1)[1]
        self.assertIn(b"exec dbus-update-activation-environment --systemd "
                      b"WAYLAND_DISPLAY SWAYSOCK XDG_CURRENT_DESKTOP=sway DISPLAY XDG_SESSION_TYPE=wayland\n",
                      managed)
        self.assertEqual(self.install("--uninstall").returncode, 0)
        self.assertEqual(self.sway_config.read_bytes(), original)

    def test_apply_gives_the_session_type_to_an_earlier_managed_block(self):
        self.write_sway_config(b"set $mod Mod4\n")
        self.assertEqual(self.install().returncode, 0)
        installed = self.sway_config.read_bytes()
        stale = installed.replace(b" XDG_SESSION_TYPE=wayland\n", b"\n")
        self.assertNotEqual(stale, installed)
        self.sway_config.write_bytes(stale)
        self.assertEqual(self.cli("apply").returncode, 0)
        self.assertEqual(self.sway_config.read_bytes(), installed)

    SYSTEMD_INCLUDE = b"include /etc/sway/config.d/*-systemd-*.conf\n"

    def assert_only_systemd_include_names_system_config(self, content):
        """The session include appears exactly once and nothing else names /etc/sway/config."""
        self.assertEqual(content.count(self.SYSTEMD_INCLUDE), 1)
        rest = content.replace(self.SYSTEMD_INCLUDE, b"", 1)
        self.assertNotIn(b"/etc/sway/config", rest)

    def managed_block(self):
        return self.sway_config.read_bytes().split(b"# BEGIN swayshell", 1)[1]

    def test_sway_managed_block_loads_the_systemd_session_wiring(self):
        # The generated configuration replaces /etc/sway/config, so without this include
        # 10-systemd-session.conf never starts sway-session.target and the portals fail (#518).
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.managed_block().count(self.SYSTEMD_INCLUDE), 1)
        installed = self.sway_config.read_bytes()
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual(self.sway_config.read_bytes(), installed)
        self.assertEqual(self.install("--uninstall").returncode, 0)
        self.assertNotIn(self.SYSTEMD_INCLUDE, self.sway_config.read_bytes() if self.sway_config.exists() else b"")

    def test_existing_installation_gets_the_systemd_session_include_on_reinstall(self):
        original = b"set $mod Mod4\n"
        self.write_sway_config(original)
        self.assertEqual(self.install().returncode, 0)
        # The block an earlier release wrote has no such line.
        self.write_sway_config(self.sway_config.read_bytes().replace(self.SYSTEMD_INCLUDE, b""))
        self.assertNotIn(self.SYSTEMD_INCLUDE, self.sway_config.read_bytes())
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.managed_block().count(self.SYSTEMD_INCLUDE), 1)
        self.assertEqual(self.install("--uninstall").returncode, 0)
        self.assertEqual(self.sway_config.read_bytes(), original)

    def test_systemd_session_include_is_not_repeated_when_the_config_already_loads_it(self):
        user_file = self.config_home / "sway/session.conf"
        user_file.parent.mkdir(parents=True, exist_ok=True)
        user_file.write_text("exec systemctl --user start sway-session.target\n", encoding="utf-8")
        loading = {
            "system config": b'include "/etc/sway/config"\n',
            "all system drop-ins": b"include /etc/sway/config.d/*\n",
            "drop-ins by extension": b"include /etc/sway/config.d/*.conf\n",
            "the exact file": b"include /etc/sway/config.d/10-systemd-session.conf\n",
            "the same pattern": b"include /etc/sway/config.d/*-systemd-*.conf\n",
            "own exec": b"exec systemctl --user start sway-session.target\n",
            "own file": f"include {user_file}\n".encode(),
            "layered-include of the system config": self.LAYERED_INCLUDE,
        }
        for name, line in loading.items():
            with self.subTest(name):
                original = b"set $mod Mod4\n" + line
                self.write_sway_config(original)
                result = self.install("--keep-original-bar")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.sway_config.read_bytes().count(b"-systemd-*.conf"),
                                 1 if name == "the same pattern" else 0)
                self.assertEqual(self.install("--uninstall").returncode, 0)
                self.assertEqual(self.sway_config.read_bytes(), original)
        # Without --keep-original-bar the installer disables the system includes, so it adds its own.
        self.write_sway_config(b"include /etc/sway/config.d/*\n")
        self.assertEqual(self.install().returncode, 0)
        self.assertIn(b"#swayshell-disabled# include /etc/sway/config.d/*\n", self.sway_config.read_bytes())
        self.assertEqual(self.managed_block().count(self.SYSTEMD_INCLUDE), 1)
        # A commented line or a dropped include does not count as loaded.
        self.write_sway_config(b"# include /etc/sway/config.d/*\n# exec systemctl --user start sway-session.target\n")
        self.assertEqual(self.install("--keep-original-bar").returncode, 0)
        self.assertEqual(self.managed_block().count(self.SYSTEMD_INCLUDE), 1)

    def test_systemd_session_include_looks_inside_own_includes_and_only_counts_start(self):
        sway_dir = self.config_home / "sway"
        sway_dir.mkdir(parents=True, exist_ok=True)
        outer = sway_dir / "outer.conf"
        inner = sway_dir / "inner.conf"
        inner.write_bytes(b"include /etc/sway/config.d/*\n")
        outer.write_bytes(f"include {inner}\n".encode())
        started = sway_dir / "restart.conf"
        started.write_bytes(b"exec_always systemctl --user --no-block restart sway-session.target\n")
        stopped = sway_dir / "stop.conf"
        stopped.write_bytes(b"exec_always systemctl --user stop sway-session.target\n")
        wiring = {
            "system include nested in an own file": (f"include {inner}\n".encode(), 0),
            "system include two files deep": (f"include {outer}\n".encode(), 0),
            "own file that restarts the target": (f"include {started}\n".encode(), 0),
            "restart in an own exec": (b"exec_always systemctl --user restart sway-session.target\n", 0),
            "stop in an own exec": (b"exec systemctl --user stop sway-session.target\n", 1),
            "stop in an own file": (f"include {stopped}\n".encode(), 1),
            "stop before another start": ((b"exec systemctl --user stop sway-session.target; "
                                           b"systemctl --user start other.target\n"), 1),
            # These do not start the target: try-restart does nothing while it is stopped.
            "try-restart in an own exec": (b"exec systemctl --user try-restart sway-session.target\n", 1),
            "try-reload-or-restart in an own exec": (
                b"exec systemctl --user try-reload-or-restart sway-session.target\n", 1),
            "start of another unit named alike": (b"exec systemctl --user start sway-session.target-foo\n", 1),
            "start of a unit that ends alike": (b"exec systemctl --user start my-sway-session.target\n", 1),
            "start of another script": (b"exec /usr/libexec/sway-systemd/session.sh.bak\n", 1),
            "reload-or-restart in an own exec": (
                b"exec systemctl --user reload-or-restart sway-session.target\n", 0),
            "session script of sway-systemd": (b"exec /usr/libexec/sway-systemd/session.sh\n", 0),
            "session script without startup notification": (
                b"exec_always --no-startup-id /usr/libexec/sway-systemd/session.sh\n", 0),
        }
        for name, (line, includes) in wiring.items():
            with self.subTest(name):
                original = b"set $mod Mod4\n" + line
                self.write_sway_config(original)
                result = self.install("--keep-original-bar")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.managed_block().count(self.SYSTEMD_INCLUDE), includes)
                self.assertEqual(self.install("--uninstall").returncode, 0)
                self.assertEqual(self.sway_config.read_bytes(), original)

    # The two lines of the bar start in the managed block (see AUTOSTART in sway-autostart.py).
    RESTART_BAR = b" && systemctl --user restart swayshell.service\n"
    TRY_RESTART_BAR = b" && systemctl --user try-restart swayshell.service\n"
    # The line an unreleased build wrote: it looked at the file when it ran. A refresh replaces it and
    # uninstall removes it with the rest of the block.
    LEGACY_FILE_BAR = (b" && (test -e /etc/sway/config.d/10-systemd-session.conf"
                       b" && systemctl --user try-restart swayshell.service"
                       b" || systemctl --user restart swayshell.service)\n")
    SESSION_WIRING = b"include /etc/sway/config.d/"
    OWN_START = b"exec systemctl --user start sway-session.target\n"
    SESSION_SCRIPT = b"exec /usr/libexec/sway-systemd/session.sh\n"
    # The line of the /etc/sway/config of Fedora that loads the drop-ins: it is never run, its quoted
    # arguments are the patterns it declares.
    LAYERED_INCLUDE = (
        b"include '$(/usr/libexec/sway/layered-include \"/usr/share/sway/config.d/*.conf\""
        b" \"/etc/sway/config.d/*.conf\" \"${XDG_CONFIG_HOME:-$HOME/.config}/sway/config.d/*.conf\")'\n")
    # The /etc/sway/config.d of the system the installer runs on, never the host's: with the package
    # sway-systemd (10-systemd-session.conf runs its session script), with that file but no script in
    # it (the file alone decides), without the package, and with only the environment file
    # (50-systemd-user.conf).
    SYSTEM_DROP_INS: ClassVar[dict[str, dict[str, bytes]]] = {
        "with sway-systemd": {"10-systemd-session.conf": SESSION_SCRIPT, "10-systemd-cgroups.conf": b"# cgroups\n"},
        "session file without the script": {"10-systemd-session.conf": b"# starts the target\n"},
        "without sway-systemd": {"00-local.conf": b"set $local 1\n"},
        "only 50-systemd-user.conf": {"50-systemd-user.conf": b"# environment\n"},
    }

    @contextlib.contextmanager
    def system_sway(self, drop_ins, config=b"include /etc/sway/config.d/*\n"):
        """A made-up /etc/sway with `drop_ins` in place of the host's; yields its 10-systemd-session.conf path.

        `config` is its /etc/sway/config (by default it includes the drop-ins, as the package's does).
        HOME and XDG_CONFIG_HOME are the ones of the made-up user too: the layered-include of Fedora
        reads the directory of the user.
        """
        etc = self.home / "system-etc"
        shutil.rmtree(etc, ignore_errors=True)
        directory = etc / "sway/config.d"
        directory.mkdir(parents=True)
        (etc / "sway/config").write_bytes(config)
        for name, content in drop_ins.items():
            (directory / name).write_bytes(content)
        real_iglob = glob.iglob

        def iglob(pattern, *args, **kwargs):
            if pattern == "/etc" or pattern.startswith("/etc/"):
                pattern = str(etc) + pattern[len("/etc"):]
            return real_iglob(pattern, *args, **kwargs)

        with patch("glob.iglob", iglob), self.user_environment():
            yield directory / "10-systemd-session.conf"

    def autostart(self, *args):
        """Run sway-autostart.py as install.sh does."""
        self.config_dir.mkdir(parents=True, exist_ok=True)
        return run_in_group(
            [sys.executable, "-I", str(ROOT / "scripts/sway-autostart.py"), str(self.sway_config),
             "--keybindings", str(self.config_dir / "keybindings.conf"), *args],
            timeout=60, env=self.env,
        )

    def bar_start_variants(self, managed):
        return {name: managed.count(line) for name, line in (
            ("restart", self.RESTART_BAR), ("try-restart", self.TRY_RESTART_BAR))}

    def test_bar_start_follows_how_the_session_target_is_started(self):
        # Before sway-session.target is queued, a restart drags the polkit agent and the portal in
        # without graphical-session.target and the portal fails (#522). Without the target nothing
        # else starts the bar, so the restart stays. The choice is made when installing, from the
        # configuration and from whether the file of sway-systemd is there (a made-up /etc/sway here,
        # so the host's does not matter). An include of /etc/sway/config.d/* reaches the session
        # script of sway-systemd through the include: it is no exec of the user.
        autostart = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))
        lines = {"restart": autostart["AUTOSTART"], "try-restart": autostart["AUTOSTART_EXEC"]}
        self.assertTrue(lines["restart"].endswith(self.RESTART_BAR.rstrip(b"\n")))
        self.assertTrue(lines["try-restart"].endswith(self.TRY_RESTART_BAR.rstrip(b"\n")))
        wiring = self.SESSION_WIRING
        always, never = ("try-restart",) * 4, ("restart",) * 4
        # (a line of the configuration, the choice for each of SYSTEM_DROP_INS)
        cases = {
            "no wiring: the include of the block": (b"", ("try-restart", "try-restart", "restart", "restart")),
            "own exec of the target": (self.OWN_START, always),
            "own exec that restarts the target": (b"exec systemctl --user restart sway-session.target\n", always),
            "session script of sway-systemd": (self.SESSION_SCRIPT, always),
            "only the environment file": (wiring + b"50-systemd-user.conf\n", never),
            "the file of the session": (wiring + b"10-systemd-session.conf\n",
                                        ("try-restart", "try-restart", "restart", "restart")),
            "all the drop-ins": (wiring + b"*\n", ("try-restart", "try-restart", "restart", "restart")),
            "the config of the system": (b'include "/etc/sway/config"\n',
                                         ("try-restart", "try-restart", "restart", "restart")),
            "try-restart of the target is no start": (
                b"exec systemctl --user try-restart sway-session.target\n",
                ("try-restart", "try-restart", "restart", "restart")),
            "the layered-include of the system": (self.LAYERED_INCLUDE,
                                                  ("try-restart", "try-restart", "restart", "restart")),
        }
        for name, (line, expected) in cases.items():
            for (system, drop_ins), choice in zip(self.SYSTEM_DROP_INS.items(), expected, strict=True):
                with self.subTest(name, system=system), self.system_sway(drop_ins) as session_file:
                    content = b"set $mod Mod4\n" + line
                    self.assertEqual(autostart["session_target_start"](content, self.sway_config, str(session_file)),
                                     lines[choice])

    def test_include_of_the_system_config_loads_the_session_file_only_through_its_config_d_include(self):
        # An include of /etc/sway/config is followed: it loads 10-systemd-session.conf only if that
        # file has an include whose resolved pattern matches it. When it does not (an edited
        # /etc/sway/config) nothing loads the file and the block adds no include of its own (the
        # user's include counts as the wiring), so the target is never started and the bar needs the
        # restart, even with sway-systemd installed. The config of Fedora loads its drop-ins with a
        # layered-include: it is not run, the patterns in its arguments are the ones declared. With a
        # session file without the script no exec is seen: only that nested include makes the choice.
        autostart = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))
        content = b"set $mod Mod4\ninclude /etc/sway/config\n"
        layered = b"include '$(/usr/libexec/sway/layered-include \"/usr/share/sway/config.d/*.conf\")'\n"
        for system in ("with sway-systemd", "session file without the script"):
            for name, config, expected in (
                ("without config.d", b"set $local 1\n", "AUTOSTART"),
                ("only the environment file", b"include /etc/sway/config.d/50-systemd-user.conf\n", "AUTOSTART"),
                ("with config.d", b"include /etc/sway/config.d/*\n", "AUTOSTART_EXEC"),
                ("with the session file", b"include /etc/sway/config.d/10-systemd-session.conf\n",
                 "AUTOSTART_EXEC"),
                ("with the directory of the config only", b"include /etc/sway/*\n", "AUTOSTART"),
                ("with the layered-include of Fedora", self.LAYERED_INCLUDE, "AUTOSTART_EXEC"),
                ("with a layered-include without config.d", layered, "AUTOSTART"),
            ):
                with self.subTest(name, system=system), \
                        self.system_sway(self.SYSTEM_DROP_INS[system], config) as session_file:
                    self.assertTrue(session_file.is_file())
                    self.assertEqual(
                        autostart["session_target_start"](content, self.sway_config, str(session_file)),
                        autostart[expected])
                    # The block adds no include in any of them: the system config is the user's wiring.
                    self.assertTrue(autostart["loads_systemd_session"](content, self.sway_config))

    def test_include_patterns_are_resolved_and_matched_as_a_glob(self):
        # What counts is the pattern Sway loads: its variables and ~ resolved, relative to the directory
        # of the file that includes it, and matched by component (`*` does not cross `/` and does not
        # match a leading dot). Nothing runs: a command in an include declares no pattern.
        autostart = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))
        directory = self.sway_config.parent
        relative = f"{directory}/config.d/10-a.conf"
        system = "/etc/sway/config.d/10-systemd-session.conf"
        hidden = "/etc/sway/config.d/.10-hidden.conf"
        fedora = self.LAYERED_INCLUDE.decode()
        other = "include '$(/usr/libexec/sway/layered-include \"/usr/share/sway/config.d/*.conf\")'\n"
        quote = "include '$(/usr/libexec/sway/layered-include \"/etc/sway/config.d/*.conf)'\n"
        echo = "include '$(/usr/bin/echo \"/etc/sway/config.d/*.conf\")'\n"
        variables = f"set $dir {directory}/config.d\n"
        # An /etc/sway/config without includes: what is followed adds no pattern.
        with self.system_sway({}, b"set $local 1\n"):
            for name, line, path, expected in (
                ("relative to the file", "include config.d/*\n", relative, True),
                ("relative to another directory", "include other.d/*\n", relative, False),
                ("relative, at another depth", "include *.conf\n", relative, False),
                ("variable", variables + "include $dir/*.conf\n", relative, True),
                ("variable with braces", variables + "include ${dir}/10-*\n", relative, True),
                ("variable that is not set", "include $nothing/*\n", relative, False),
                ("the drop-ins", "include /etc/sway/config.d/*\n", system, True),
                ("a star in the middle", "include /etc/*/config.d/*.conf\n", system, True),
                ("the directory of the drop-ins", "include /etc/sway/*\n", system, False),
                ("the star does not cross /", "include /etc/*\n", system, False),
                ("another extension", "include /etc/sway/config.d/*.sh\n", system, False),
                ("the star and a leading dot", "include /etc/sway/config.d/*\n", hidden, False),
                ("a leading dot in the pattern", "include /etc/sway/config.d/.*\n", hidden, True),
                ("the layered-include of Fedora", fedora, system, True),
                ("a layered-include of other directories", other, system, False),
                ("a layered-include with a bad quote", quote, system, False),
                ("another command", echo, system, False),
                ("a command and then the pattern", "include $(echo /etc/sway/config.d/*)\n", system, False),
                ("a backquote", "include `echo /etc/sway/config.d/*`\n", system, False),
                ("the name of the directive in capitals", "INCLUDE /etc/sway/config.d/*\n", system, True),
                ("a comment", "# include /etc/sway/config.d/*\n", system, False),
            ):
                with self.subTest(name):
                    named, _ = autostart["session_wiring"](
                        line.encode(), self.sway_config, (path,), system_config=False)
                    self.assertEqual(named, expected)
            # Without a list of names, only an include that loads the system config counts (a glob that
            # matches it does, as in Sway).
            for line, expected in (
                ("include /etc/sway/config\n", True), ('include "/etc/sway/config"\n', True),
                ("include /etc/sway/*\n", True), ("include /etc/sway/config.d\n", False),
                ("include /etc/sway/../sway/config\n", True),
            ):
                with self.subTest(line):
                    named, _ = autostart["session_wiring"](line.encode(), self.sway_config, ())
                    self.assertEqual(named, expected)

    def test_layered_include_in_the_user_config_loads_the_session_file_once(self):
        # A file of the user with the line of the config of Fedora loads the drop-ins itself: the block
        # adds no include of its own (no second copy of the session script), and the bar start is still
        # try-restart when the session file exists. The line is not run (no command, no probe).
        autostart = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))
        content = b"set $mod Mod4\n" + self.LAYERED_INCLUDE
        self.assertTrue(autostart["loads_systemd_session"](content, self.sway_config))
        for system, drop_ins in self.SYSTEM_DROP_INS.items():
            with self.subTest(system), self.system_sway(drop_ins) as session_file:
                expected = autostart["AUTOSTART_EXEC" if session_file.is_file() else "AUTOSTART"]
                self.assertEqual(autostart["session_target_start"](content, self.sway_config, str(session_file)),
                                 expected)

    @contextlib.contextmanager
    def user_environment(self, **variables):
        """HOME and XDG_CONFIG_HOME of the made-up user, never the host's; a value of None unsets one."""
        with patch.dict(os.environ, {"HOME": str(self.home), "XDG_CONFIG_HOME": str(self.config_home)}):
            for name, value in variables.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
            yield

    def test_default_of_a_variable_in_an_include_pattern_is_resolved(self):
        # `${NAME:-default}` is the default when NAME is unset or empty, and the default may have
        # variables (the layered-include of Fedora ends in ${XDG_CONFIG_HOME:-$HOME/.config}). Nothing runs.
        autostart = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))
        configured = f"{self.config_home}/sway/config.d/10-a.conf"
        default = f"{self.home}/.config/sway/config.d/10-a.conf"
        pattern = "${XDG_CONFIG_HOME:-$HOME/.config}/sway/config.d/*.conf"
        braces = "${XDG_CONFIG_HOME:-${HOME}/.config}/sway/config.d/*.conf"
        for name, variables, text, path, expected in (
            ("set", {}, pattern, configured, True),
            ("set, not the default", {}, pattern, default, False),
            ("unset", {"XDG_CONFIG_HOME": None}, pattern, default, True),
            ("unset, not the value", {"XDG_CONFIG_HOME": None}, pattern, configured, False),
            ("empty", {"XDG_CONFIG_HOME": ""}, pattern, default, True),
            ("braces in the default", {"XDG_CONFIG_HOME": None}, braces, default, True),
            ("braces, set", {}, braces, configured, True),
            ("an empty default", {"NOTHING": None}, f"${{NOTHING:-}}{self.home}/*", f"{self.home}/a", True),
            ("no default, unset", {"NOTHING": None}, f"${{NOTHING}}{self.home}/*", f"{self.home}/a", False),
        ):
            for form, line in (("plain", f"include {text}\n"),
                               ("layered", f"include '$(/usr/libexec/sway/layered-include \"{text}\")'\n")):
                with self.subTest(name, form=form), self.user_environment(**variables):
                    named, _ = autostart["session_wiring"](
                        line.encode(), self.sway_config, (path,), system_config=False)
                    self.assertEqual(named, expected)

    def test_file_of_a_layered_include_replaced_by_one_of_the_same_name_is_not_loaded(self):
        # Fedora's layered-include loads one file for each name: a file that matches a later pattern
        # replaces the earlier one of the same name (basename). An empty 10-systemd-session.conf of the
        # user masks the one of the system: nothing loads the session file, so the target is not started
        # (restart) when nothing else does, with the line of the user or through /etc/sway/config. Only
        # files that exist count (glob, nothing runs), and an earlier pattern replaces nothing.
        autostart = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))
        user_dir = self.config_home / "sway/config.d"
        user_dir.mkdir(parents=True, exist_ok=True)
        earlier = (b"include '$(/usr/libexec/sway/layered-include \"" + str(user_dir).encode()
                   + b"/*.conf\" \"/etc/sway/config.d/*.conf\")'\n")
        session, environment = "10-systemd-session.conf", "50-systemd-user.conf"

        def start(content, session_file):
            return autostart["session_target_start"](
                b"set $mod Mod4\n" + content, self.sway_config, str(session_file))

        # (the line, the /etc/sway/config, the files of the user, the bar start when they exist)
        for name, content, config, masks, expected in (
            ("masked", self.LAYERED_INCLUDE, None, (session,), "AUTOSTART"),
            ("masked, through /etc/sway/config", b"include /etc/sway/config\n", self.LAYERED_INCLUDE,
             (session,), "AUTOSTART"),
            ("another name", self.LAYERED_INCLUDE, None, ("10-other.conf",), "AUTOSTART_EXEC"),
            ("another extension", self.LAYERED_INCLUDE, None, (session + ".bak",), "AUTOSTART_EXEC"),
            ("the file of the user is the earlier pattern", earlier, None, (session,), "AUTOSTART_EXEC"),
            ("both session files masked: the block adds its include", self.LAYERED_INCLUDE, None,
             (session, environment), "AUTOSTART_EXEC"),
        ):
            with self.subTest(name), self.system_sway(
                    self.SYSTEM_DROP_INS["with sway-systemd"],
                    config or b"include /etc/sway/config.d/*\n") as session_file:
                self.assertEqual(start(content, session_file), autostart["AUTOSTART_EXEC"])
                try:
                    for mask in masks:
                        (user_dir / mask).write_bytes(b"")
                    self.assertEqual(start(content, session_file), autostart[expected])
                finally:
                    for mask in masks:
                        (user_dir / mask).unlink(missing_ok=True)

    def test_layered_include_is_followed_by_reading_its_files(self):
        # The line of /etc/sway/config of Fedora is never run, but the files its patterns match are read:
        # an exec in the config.d of the user or of the system (sway-systemd's script, or the start of the
        # target by hand) is seen, and so is a copy of 10-systemd-session.conf of the user that replaces
        # the one of the system (the last pattern wins for each name).
        autostart = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))
        user_dir = self.config_home / "sway/config.d"
        user_dir.mkdir(parents=True, exist_ok=True)
        session = "10-systemd-session.conf"
        start = b"exec systemctl --user start sway-session.target\n"
        content = b"set $mod Mod4\n" + self.LAYERED_INCLUDE
        none = {"00-local.conf": b"set $local 1\n"}
        # (system drop-ins, files of the user, the bar start)
        for name, drop_ins, user_files, expected in (
            ("start in the config.d of the user", none, {"20-start.conf": start}, "AUTOSTART_EXEC"),
            ("start in the config.d of the system", {"20-start.conf": start}, {}, "AUTOSTART_EXEC"),
            ("script in the copy of the user", self.SYSTEM_DROP_INS["session file without the script"],
             {session: self.SESSION_SCRIPT}, "AUTOSTART_EXEC"),
            ("script of the system replaced by a copy without it", self.SYSTEM_DROP_INS["with sway-systemd"],
             {session: b"# my own\n"}, "AUTOSTART"),
            ("start of the system replaced by an empty copy", {session: start}, {session: b""}, "AUTOSTART"),
            ("nothing starts the target", none, {"20-other.conf": b"set $x 1\n"}, "AUTOSTART"),
        ):
            with self.subTest(name), self.system_sway(drop_ins) as session_file:
                try:
                    for file_name, data in user_files.items():
                        (user_dir / file_name).write_bytes(data)
                    self.assertEqual(
                        autostart["session_target_start"](content, self.sway_config, str(session_file)),
                        autostart[expected])
                finally:
                    for file_name in user_files:
                        (user_dir / file_name).unlink(missing_ok=True)

    def test_only_the_layered_include_of_fedora_is_followed_and_without_shell_syntax(self):
        # Another command (or the same one by another path) declares nothing, and neither does an argument
        # with `;`, `|`, `&`, `<`, `>`, a backquote or parentheses (a command or a redirection of the
        # shell). Nothing is run: the files it would have written or read stay untouched.
        autostart = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))
        path = "/etc/sway/config.d/10-systemd-session.conf"
        marker = self.home / "ran"
        good = '/usr/libexec/sway/layered-include "/etc/sway/config.d/*.conf"'
        for name, command, expected in (
            ("the command of Fedora", good, True),
            ("without quotes", "/usr/libexec/sway/layered-include /etc/sway/config.d/*.conf", True),
            ("another directory", '/opt/layered-include "/etc/sway/config.d/*.conf"', False),
            ("a relative command", 'layered-include "/etc/sway/config.d/*.conf"', False),
            ("another name", '/usr/libexec/sway/layered-include-x "/etc/sway/config.d/*.conf"', False),
            ("a semicolon", f'{good}; touch {marker}', False),
            ("a pipe", f'{good} | tee {marker}', False),
            ("an ampersand", f'{good} & touch {marker}', False),
            ("a redirection", f'{good} > {marker}', False),
            ("an input redirection", f'{good} < {marker}', False),
            ("a backquote", f'{good} `touch {marker}`', False),
            ("a substitution", f'{good} $(touch {marker})', False),
            ("a subshell", f'{good} (touch {marker})', False),
        ):
            with self.subTest(name), self.system_sway({}, b"set $local 1\n"):
                line = f"include '$({command})'\n"
                named, _ = autostart["session_wiring"](line.encode(), self.sway_config, (path,), system_config=False)
                self.assertEqual(named, expected)
                self.assertFalse(marker.exists())

    def test_include_patterns_are_compared_by_real_path(self):
        # Sway resolves what it loads: a pattern with `..` or through a symbolic link names the file as the
        # direct one does, whether the file exists or not, and a file included twice is read once.
        autostart = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))
        base = self.home / "real-paths"
        shutil.rmtree(base, ignore_errors=True)
        (base / "other").mkdir(parents=True)
        (base / "config.d").mkdir()
        (base / "link").symlink_to(base / "config.d")
        direct = base / "config.d/10-a.conf"
        for exists in (False, True):
            if exists:
                direct.write_text("# marker\n", encoding="utf-8")
            for name, pattern, path in (
                ("dot-dot", f"{base}/other/../config.d/*.conf", direct),
                ("dot-dot in the file", f"{base}/other/../config.d/10-a.conf", direct),
                ("a link in the pattern", f"{base}/link/*.conf", direct),
                ("a link in the path", f"{base}/config.d/*.conf", base / "link/10-a.conf"),
                ("a link and dot-dot", f"{base}/link/../config.d/*.conf", direct),
                ("not that directory", f"{base}/other/*.conf", direct),
                ("dot-dot elsewhere", f"{base}/other/../other/*.conf", direct),
            ):
                for form, line in (("plain", f"include {pattern}\n"),
                                   ("layered", f"include '$(/usr/libexec/sway/layered-include \"{pattern}\")'\n")):
                    with self.subTest(name, form=form, exists=exists):
                        named, _ = autostart["session_wiring"](
                            line.encode(), self.sway_config, (str(path),), system_config=False)
                        self.assertEqual(named, not name.startswith(("not ", "dot-dot elsewhere")))
        text = f"include {direct}\ninclude {base}/other/../config.d/10-a.conf\ninclude {base}/link/*.conf\n"
        expanded = autostart["expand_config"](text, self.sway_config, None)["config"]
        self.assertEqual(expanded.count("# marker"), 1)

    def test_include_patterns_are_matched_with_a_bounded_glob(self):
        # Whatever the include (a wildcard directory, a layered one with later patterns), no glob is read
        # past MAX_GLOB_MATCHES + 1 matches: the disk is never walked without limit.
        autostart = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))
        limit = MAX_GLOB_MATCHES
        layered = "include '$(/usr/libexec/sway/layered-include \"/nowhere/*/a/*.conf\" \"/nowhere/*/b/*.conf\")'\n"
        for form, line in (("plain", "include /nowhere/*/a/*.conf /nowhere/*/b/*.conf\n"), ("layered", layered)):
            produced = []

            def iglob(pattern, *args, produced=produced, **kwargs):
                for index in range(10 * limit):
                    produced.append(index + 1)
                    yield f"{pattern}-{index}"

            with self.subTest(form), patch("glob.iglob", iglob):
                named, _ = autostart["session_wiring"](
                    line.encode(), self.sway_config, ("/elsewhere/10-session.conf",), system_config=False)
                self.assertFalse(named)
                self.assertTrue(produced)
                self.assertLessEqual(max(produced), limit + 1)

    @staticmethod
    def reversed_listing():
        """glob.iglob that lists backwards: nothing may depend on the order the file system gives."""
        real = glob.iglob
        return patch("glob.iglob", lambda *args, **kwargs: iter(sorted(real(*args, **kwargs), reverse=True)))

    def test_an_include_follows_the_first_files_in_load_order(self):
        # At most MAX_CONFIG_FILES - 1 included files are read in the whole configuration: the first ones
        # of the sorted list, not the first the directory returns (it is listed backwards here). The last
        # one that is read (f063) counts and the first one that is not (f064) does not.
        autostart = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))
        start = self.OWN_START.decode()
        base = self.home / "many-files"
        shutil.rmtree(base, ignore_errors=True)
        base.mkdir()
        last_read = MAX_CONFIG_FILES - 1
        for number in range(1, 101):
            (base / f"f{number:03}.conf").write_text("# empty\n", encoding="utf-8")
        for form, line in (("plain", f"include {base}/*.conf\n"),
                           ("layered", f"include '$(/usr/libexec/sway/layered-include \"{base}/*.conf\")'\n")):
            for number, expected in ((1, True), (last_read, True), (last_read + 1, False), (100, False)):
                path = base / f"f{number:03}.conf"
                with self.subTest(form, number=number), self.reversed_listing():
                    path.write_text(start, encoding="utf-8")
                    try:
                        _, started = autostart["session_wiring"](
                            line.encode(), self.sway_config, (), system_config=False)
                    finally:
                        path.write_text("# empty\n", encoding="utf-8")
                    self.assertEqual(started, expected)
            # A directory that matches takes one place, though nothing is read from it, and the files
            # after it are still read: f062 counts and f063 no longer does.
            (base / "a.conf").mkdir()
            for number, expected in ((last_read - 1, True), (last_read, False)):
                path = base / f"f{number:03}.conf"
                with self.subTest(form, taken_by="directory", number=number), self.reversed_listing():
                    path.write_text(start, encoding="utf-8")
                    try:
                        _, started = autostart["session_wiring"](
                            line.encode(), self.sway_config, (), system_config=False)
                    finally:
                        path.write_text("# empty\n", encoding="utf-8")
                    self.assertEqual(started, expected)
            (base / "a.conf").rmdir()
            # Without `partial` more than the limit is an error, not a subset.
            with self.subTest(form), self.reversed_listing(), self.assertRaises(ValueError):
                autostart["expand_config"](line, self.sway_config, None)

    def test_a_file_of_a_later_pattern_masks_an_earlier_one_beyond_the_limit(self):
        # In a layered include a file of a later pattern replaces the file of the same name of an earlier
        # one wherever it is in the sorted list, also past the files that are read: 64 files 00-* of the
        # user come before an empty 10-systemd-session.conf, which still masks the one of the system.
        autostart = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))
        system, user = self.home / "masking/system", self.home / "masking/user"
        shutil.rmtree(self.home / "masking", ignore_errors=True)
        system.mkdir(parents=True)
        user.mkdir()
        (system / "10-systemd-session.conf").write_bytes(self.OWN_START)
        for number in range(MAX_CONFIG_FILES):
            (user / f"00-{number:03}.conf").write_text("# empty\n", encoding="utf-8")
        line = f"include '$(/usr/libexec/sway/layered-include \"{system}/*.conf\" \"{user}/*.conf\")'\n"
        masking = user / "10-systemd-session.conf"
        for name, masks, expected in (("not masked", False, True), ("masked", True, False)):
            with self.subTest(name), self.reversed_listing():
                if masks:
                    masking.write_bytes(b"")
                try:
                    named, _ = autostart["session_wiring"](
                        line.encode(), self.sway_config, (str(system / "10-systemd-session.conf"),),
                        system_config=False)
                finally:
                    masking.unlink(missing_ok=True)
                # `named` is the connection the configuration declares: it sees every file, also past
                # the ones that are read. `started` says nothing here: the system file is past the cap.
                self.assertEqual(named, expected)

    def test_an_include_with_too_many_patterns_is_still_visited(self):
        # More than MAX_CONFIG_FILES patterns cannot be listed, but the include still declares them: the
        # one that names the session file counts as connected, in a plain and in a layered include.
        autostart = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))
        target = self.home / "patterns/10-session.conf"
        names = [f'"{self.home}/patterns/{number}.conf"' for number in range(MAX_CONFIG_FILES)]
        patterns = " ".join(names)
        for form, line in (("plain", f"include {patterns} {target}\n"),
                           ("layered", f"include '$(/usr/libexec/sway/layered-include {patterns} \"{target}\")'\n")):
            with self.subTest(form):
                named, started = autostart["session_wiring"](
                    line.encode(), self.sway_config, (str(target),), system_config=False)
                self.assertTrue(named)
                self.assertFalse(started)

    def test_bar_start_is_chosen_when_installing_and_the_line_probes_nothing(self):
        # The package sway-systemd can be installed or removed after the block was written: that is
        # the installer's to run again, not a check of the line (rule 2: no probes). Both lines are
        # fixed, run the same commands whatever the host has, and the system file is named in neither.
        original = b"set $mod Mod4\n"
        for name, wiring in (("restart", self.SESSION_WIRING + b"50-systemd-user.conf\n"),
                             ("try-restart", self.OWN_START)):
            with self.subTest(name):
                self.write_sway_config(original + wiring)
                self.assertEqual(self.autostart("--keep-original-bar").returncode, 0)
                managed = self.managed_block()
                self.assertEqual(self.bar_start_variants(managed),
                                 {key: int(key == name) for key in ("restart", "try-restart")})
                self.assertNotIn(b"test -e", managed)
                self.assertNotIn(b"10-systemd-session.conf", managed)
                start = next(line for line in managed.splitlines() if b"reset-failed swayshell.service" in line)
                self.log.unlink(missing_ok=True)
                result = run_in_group(["/bin/sh", "-c", start.removeprefix(b"exec --no-startup-id ").decode()],
                                      env=self.env, timeout=15)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.log.read_text(encoding="utf-8").splitlines(), [
                    "--user import-environment WAYLAND_DISPLAY SWAYSOCK",
                    "--user reset-failed swayshell.service", f"--user {name} swayshell.service"])
                self.assertEqual(self.autostart("--uninstall").returncode, 0)
                self.assertEqual(self.sway_config.read_bytes(), original + wiring)

    def test_existing_installation_migrates_the_bar_start_and_uninstall_knows_every_variant(self):
        original = b"set $mod Mod4\n"
        # Wirings whose choice does not depend on the host: the one that chooses by the file of
        # sway-systemd is checked with a made-up system in test_bar_start_follows_how_...
        wirings = {"restart": self.SESSION_WIRING + b"50-systemd-user.conf\n", "try-restart": self.OWN_START}
        lines = {"restart": self.RESTART_BAR, "try-restart": self.TRY_RESTART_BAR}
        for first, first_wiring in wirings.items():
            for second, second_wiring in wirings.items():
                if first == second:
                    continue
                with self.subTest(first=first, second=second):
                    self.write_sway_config(original + first_wiring)
                    self.assertEqual(self.autostart("--keep-original-bar").returncode, 0)
                    self.assertEqual(self.managed_block().count(lines[first]), 1)
                    # Running the installer again with another wiring replaces the line, never adds one.
                    self.write_sway_config(self.sway_config.read_bytes().replace(first_wiring, second_wiring, 1))
                    self.assertEqual(self.autostart("--keep-original-bar").returncode, 0)
                    managed = self.managed_block()
                    self.assertEqual(managed.count(lines[second]), 1)
                    self.assertEqual(managed.count(lines[first]), 0)
                    self.assertEqual(managed.count(b"reset-failed swayshell.service"), 1)
                    refreshed = self.sway_config.read_bytes()
                    self.assertEqual(self.autostart("--keep-original-bar").returncode, 0)
                    self.assertEqual(self.sway_config.read_bytes(), refreshed)
                    self.assertEqual(self.autostart("--uninstall").returncode, 0)
                    self.assertEqual(self.sway_config.read_bytes(), original + second_wiring)
        # The blocks an earlier build wrote (the line that looked at the file when it ran, or the other
        # fixed line) are replaced by the line that fits and removed on uninstall, whatever else the
        # installer would write now.
        current = self.TRY_RESTART_BAR
        for name, old in (("file", self.LEGACY_FILE_BAR), ("restart", self.RESTART_BAR)):
            with self.subTest(previous=name):
                self.write_sway_config(original + self.OWN_START)
                self.assertEqual(self.autostart("--keep-original-bar").returncode, 0)
                self.write_sway_config(self.sway_config.read_bytes().replace(current, old, 1))
                self.assertEqual(self.managed_block().count(old), 1)
                self.assertEqual(self.autostart("--keep-original-bar").returncode, 0)
                managed = self.managed_block()
                self.assertEqual(managed.count(current), 1)
                self.assertEqual(managed.count(old), 0)
                self.assertNotIn(b"test -e", managed)
                self.assertEqual(self.autostart("--uninstall").returncode, 0)
                self.assertEqual(self.sway_config.read_bytes(), original + self.OWN_START)
                self.write_sway_config(original + self.OWN_START)
                self.assertEqual(self.autostart("--keep-original-bar").returncode, 0)
                self.write_sway_config(self.sway_config.read_bytes().replace(current, old, 1))
                self.assertEqual(self.autostart("--uninstall").returncode, 0)
                self.assertEqual(self.sway_config.read_bytes(), original + self.OWN_START)

    def test_replaces_system_includes_and_restores_personal_config(self):
        original = (b'# user settings\r\ninclude "/etc/sway/config"\r\n'
                    b"include /etc/sway/config.d/\\\r\n*.conf\r\n"
                    b'set $custom keep\r\noutput "*" bg #112233 solid_color')
        self.write_sway_config(original)
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        installed = self.sway_config.read_bytes()
        self.assertIn(b'/config/sway-base.conf', installed)
        self.assertIn(b'#swayshell-disabled# include "/etc/sway/config"\r\n', installed)
        self.assertIn(b"#swayshell-disabled# *.conf\r\n", installed)
        self.assertIn(b'output "*" bg #112233 solid_color', installed)
        self.assertNotIn(b"# swayshell default wallpaper", installed)
        self.assertNotIn(b"swayshell-maple-1.png", installed)
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual(self.sway_config.read_bytes(), installed)
        self.assertEqual(self.install("--keep-original-bar").returncode, 0)
        self.assertTrue(self.sway_config.read_bytes().startswith(original))
        self.assertEqual(self.install("--uninstall").returncode, 0)
        self.assertEqual(self.sway_config.read_bytes(), original)

    def test_upgrades_old_generated_system_include(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        header = self.sway_config.read_bytes().splitlines(keepends=True)[0]
        self.write_sway_config(header + b"include /etc/sway/config\n"
                               b"# BEGIN swayshell (scripts/install.sh)\n"
                               b"# END swayshell (scripts/install.sh)\n")
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_only_systemd_include_names_system_config(self.sway_config.read_bytes())
        self.assertEqual(self.install("--uninstall").returncode, 0)
        self.assertFalse(self.sway_config.exists())

    def test_tty_login_enter_is_idempotent_and_uninstalls_a_new_profile(self):
        profile = self.home / ".bash_profile"
        for _ in range(2):
            result = self.install_with_login_answer(b"\n")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("la primera consola (tty1)? [S/n]", result.stderr)
            self.assertEqual(profile.read_bytes().count(b"exec sway"), 1)
        self.assertEqual(profile.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.install("--uninstall", "--dry-run").returncode, 0)
        self.assertTrue(profile.exists())
        self.assertEqual(self.install("--uninstall").returncode, 0)
        self.assertFalse(profile.exists())

    def test_tty_login_declines_eof_redirected_input_and_active_display_manager(self):
        profile = self.home / ".bash_profile"
        for answer in (b"n\n", b"\x04"):
            with self.subTest(answer=answer):
                result = self.install_with_login_answer(answer)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertFalse(profile.exists())
        self.assertEqual(self.install("--yes").returncode, 0)
        self.assertFalse(profile.exists())
        (self.home / "display-manager").touch()
        result = self.install_with_login_answer(b"\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("(tty1)? [S/n]", result.stderr)
        self.assertFalse(profile.exists())

    def test_tty_login_discards_an_enter_typed_before_the_question(self):
        result = self.install_with_login_answer(b"n\n", typed_ahead=b"\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("(tty1)? [S/n]", result.stderr)
        self.assertFalse((self.home / ".bash_profile").exists())

    def test_an_answer_not_closed_with_enter_is_never_yes(self):
        profile = self.home / ".bash_profile"
        for answer in (b"n\x04\x04", b"s\x04\x04", b"  \x04\x04", b"x\x04\x04"):
            with self.subTest(answer=answer):
                result = self.install_with_login_answer(answer)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertFalse(profile.exists())

    def test_a_package_proposal_answered_without_enter_installs_nothing(self):
        installer = self.home / "package-manager"
        installer.write_text('#!/bin/sh\nprintf "run\\n" >> "$HOME/package-manager.log"\n', encoding="utf-8")
        installer.chmod(0o700)
        script = "\n".join((
            "set -euo pipefail",
            shell_functions("confirm_default_yes", "discard_typed_input", "offer_packages"),
            "message() { printf '%s\\n' \"$1\"; }",
            'translator=""',
            "yes=false gui=false dry_run=false",
            f"manager_command=({shlex.quote(str(installer))} install)",
            "declare -A packages=([foot]=foot)",
            "status=0",
            "offer_packages required foot || status=$?",
            'printf "status=%s\\n" "$status"',
        ))
        for answer, installed in ((b"s\x04\x04", False), (b"  \x04\x04", False), (b"n\x04\x04", False),
                                  (b"s\n", True)):
            with self.subTest(answer=answer):
                (self.home / "package-manager.log").unlink(missing_ok=True)
                result = self.run_with_answer(["/bin/bash", "-c", script], answer, b"install.required_prompt")
                self.assertEqual((self.home / "package-manager.log").exists(), installed, result.stderr)
                self.assertIn("status=0" if installed else "status=1", result.stdout)

    def test_login_profiles_are_listed_once_whatever_the_slashes(self):
        script = (shell_functions("normalize_dir", "zsh_dir", "login_profile_candidates")
                  + "\nlogin_profile_candidates\n")
        home = str(self.home)
        names = (".bash_profile", ".bash_login", ".profile", ".zprofile")
        for label, variables, expected in (
            ("slash at the end of HOME", {"HOME": f"{home}/"}, names),
            ("several slashes at the end of HOME", {"HOME": f"{home}//"}, names),
            ("ZDOTDIR with a slash, the same as HOME", {"ZDOTDIR": f"{home}/"}, names),
            ("ZDOTDIR with dot components, the same as HOME", {"ZDOTDIR": f"{home}/./"}, names),
            ("ZDOTDIR apart, with a slash", {"ZDOTDIR": f"{home}/zsh//"}, (*names, "zsh/.zprofile")),
        ):
            with self.subTest(label):
                environment = {**self.env, **variables}
                if "ZDOTDIR" not in variables:
                    environment.pop("ZDOTDIR", None)
                result = run_in_group(["/bin/bash", "-c", f"set -euo pipefail\n{script}"], env=environment,
                                      timeout=15)
                self.assertEqual(result.returncode, 0, result.stderr)
                listed = result.stdout.splitlines()
                self.assertEqual(len(listed), len(set(listed)), listed)
                self.assertCountEqual(listed, [f"{home}/{name}" for name in expected])

    def test_a_relative_zdotdir_is_taken_below_home(self):
        script = (shell_functions("normalize_dir", "zsh_dir", "login_profile_candidates")
                  + "\nlogin_profile_candidates\n")
        home = str(self.home)
        for zdotdir, expected in ((".", None), ("./", None), ("././.", None), ("x", "x/.zprofile"),
                                  ("./x//", "x/.zprofile")):
            with self.subTest(zdotdir=zdotdir):
                with tempfile.TemporaryDirectory() as elsewhere:
                    result = run_in_group(["/bin/bash", "-c", f"set -euo pipefail\n{script}"], cwd=elsewhere,
                                          env={**self.env, "ZDOTDIR": zdotdir}, timeout=15)
                self.assertEqual(result.returncode, 0, result.stderr)
                names = (".bash_profile", ".bash_login", ".profile", ".zprofile")
                wanted = [f"{home}/{name}" for name in names] + ([f"{home}/{expected}"] if expected else [])
                listed = result.stdout.splitlines()
                self.assertTrue(all(path.startswith(f"{home}/") for path in listed), listed)
                self.assertCountEqual(listed, wanted)

    def test_a_relative_zdotdir_gets_the_tty1_block_below_home_not_where_the_install_was_launched(self):
        self.env["SHELL"] = "/usr/bin/zsh"
        self.env["ZDOTDIR"] = "x"
        (self.home / "x").mkdir()
        profile = self.home / "x/.zprofile"
        with tempfile.TemporaryDirectory() as elsewhere:
            result = self.install_with_login_answer(b"\n", cwd=elsewhere)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("(tty1)? [S/n]", result.stderr)
            self.assertEqual(profile.read_bytes().count(b"exec sway"), 1)
            self.assertFalse((self.home / ".zprofile").exists())
            # Nothing was written where the installer was launched from.
            self.assertEqual(list(Path(elsewhere).rglob("*")), [])
            self.assertEqual(self.install("--uninstall", cwd=elsewhere).returncode, 0)
            self.assertFalse(profile.exists())
            self.assertEqual(list(Path(elsewhere).rglob("*")), [])

    def test_an_empty_zdotdir_is_not_home_for_zsh_and_writes_nothing_in_the_root(self):
        # zsh reads /.zprofile when ZDOTDIR is set and empty: that is outside HOME, as ZDOTDIR=/ is.
        self.env["ZDOTDIR"] = ""
        for shell, stops in (("/usr/bin/zsh", True), ("/bin/bash", False), ("/usr/bin/fish", False)):
            with self.subTest(shell=shell):
                self.env["SHELL"] = shell
                result = self.install_with_login_answer(b"\n")
                if stops:
                    self.assertNotEqual(result.returncode, 0, result.stderr)
                    self.assertTrue(self.said("install.destination_outside_home", result.stderr,
                                              path="/.zprofile", resolved="/.zprofile"), result.stderr)
                    self.assertNotIn("(tty1)? [S/n]", result.stderr)
                    self.assertFalse((self.home / ".zprofile").exists())
                    self.assertNotEqual(self.install("--dry-run").returncode, 0)
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertFalse(self.said("install.destination_outside_home", result.stderr,
                                               path="/.zprofile", resolved="/.zprofile"), result.stderr)
                self.assertFalse((self.home / ".zprofile").exists())
        # What the shell functions list never includes /.zprofile, whatever the shell: it is not written.
        script = shell_functions("normalize_dir", "zsh_dir", "login_profile_candidates") + "\nlogin_profile_candidates\n"
        result = run_in_group(["/bin/bash", "-c", f"set -euo pipefail\n{script}"], timeout=15, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        listed = result.stdout.splitlines()
        self.assertNotIn("/.zprofile", listed)
        self.assertIn(f"{self.home}/.zprofile", listed)

    def test_the_destination_check_and_the_login_profile_use_the_same_shell_name(self):
        # SHELL is a bash variable that need not be exported (bash fills it in from the password
        # database): the harness sets it without exporting it, so the answer never depends on the
        # host's password database nor on the environment Python would inherit.
        script = "\n".join((
            "set -uo pipefail",
            shell_functions("login_shell_name", "check_destinations", "normalize_dir", "zsh_dir", "login_profile"),
            "fail() { printf '%s\\n' \"$1\" >&2; exit 9; }",
            f"root={shlex.quote(str(ROOT))}",
            f"translator={shlex.quote(sys.executable)}",
            "uninstall=$2",
            'SHELL=$1; export -n SHELL',
            'printf "name=%s\\n" "$(login_shell_name)"',
            'printf "profile=%s\\n" "$(login_profile)"',
            "status=0",
            "check_destinations || status=$?",
            'printf "status=%s\\n" "$status"',
        ))
        environment = {**self.env, "ZDOTDIR": ""}
        del environment["SHELL"]
        for shell, uninstall, name, profile, stops in (
            ("/usr/bin/zsh", "false", "zsh", "/.zprofile", True),
            ("zsh", "false", "zsh", "/.zprofile", True),
            # A name ending in a slash is no name: the login profile is bash's and zsh reads nothing.
            ("/usr/bin/zsh/", "false", "", f"{self.home}/.bash_profile", False),
            ("/usr/bin/bash", "false", "bash", f"{self.home}/.bash_profile", False),
            ("", "false", "bash", f"{self.home}/.bash_profile", False),
            ("/usr/bin/zsh", "true", "zsh", "/.zprofile", False),
        ):
            with self.subTest(shell=shell, uninstall=uninstall):
                result = run_in_group(["/bin/bash", "-c", script, "harness", shell, uninstall],
                                      env=environment, timeout=30)
                lines = result.stdout.splitlines()
                self.assertIn(f"name={name}", lines, result.stderr)
                self.assertIn(f"profile={profile}", lines, result.stderr)
                self.assertIn("status=1" if stops else "status=0", lines, result.stderr)
                self.assertEqual(self.said("install.destination_outside_home", result.stderr,
                                           path="/.zprofile", resolved="/.zprofile"), stops, result.stderr)

    def test_an_empty_zdotdir_does_not_stop_the_uninstall_and_it_takes_the_block_out_of_home(self):
        # The install stops (zsh would read /.zprofile), but the uninstall never touches that file: it
        # still takes the block out of ~/.zprofile, which an earlier install with ZDOTDIR unset wrote.
        self.env["SHELL"] = "/usr/bin/zsh"
        self.env.pop("ZDOTDIR", None)
        profile = self.home / ".zprofile"
        result = self.install_with_login_answer(b"\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(profile.read_bytes().count(b"exec sway"), 1)
        self.env["ZDOTDIR"] = ""
        stopped = self.install_with_login_answer(b"\n")
        self.assertNotEqual(stopped.returncode, 0, stopped.stderr)
        self.assertTrue(self.said("install.destination_outside_home", stopped.stderr,
                                  path="/.zprofile", resolved="/.zprofile"), stopped.stderr)
        for options in (("--uninstall", "--dry-run"), ("--uninstall",)):
            with self.subTest(options=options):
                result = self.install(*options)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertFalse(self.said("install.destination_outside_home", result.stderr,
                                           path="/.zprofile", resolved="/.zprofile"), result.stderr)
                # The dry run leaves the block; the real uninstall takes it out.
                self.assertEqual(profile.exists(), options == ("--uninstall", "--dry-run"))
        self.assertFalse(profile.exists())

    def test_a_read_only_profile_of_a_relative_zdotdir_is_in_home_and_named_once(self):
        if os.geteuid() == 0:
            self.skipTest("root writes read-only files")
        (self.home / "x").mkdir()

        def remove(profile):
            # Each round removes its own profile, so the next one starts with only its own file.
            try:
                profile.chmod(0o600)
                profile.unlink()
            except FileNotFoundError:
                pass

        for zdotdir, profile in ((".", self.home / ".zprofile"), ("x", self.home / "x/.zprofile")):
            with self.subTest(zdotdir=zdotdir), tempfile.TemporaryDirectory() as elsewhere:
                self.addCleanup(remove, profile)
                try:
                    profile.write_bytes(self.OLD_TTY_LOGIN)
                    profile.chmod(0o400)
                    self.env["ZDOTDIR"] = zdotdir
                    for options in (["--yes"], ["--dry-run"]):
                        result = self.install(*options, cwd=elsewhere)
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(profile.read_bytes(), self.OLD_TTY_LOGIN)
                        self.assertEqual(result.stderr.count(str(profile)), 1, result.stderr)
                        self.assertEqual(result.stderr.count(".zprofile"), 1, result.stderr)
                    # Nothing was written where the installer was launched from.
                    self.assertEqual(list(Path(elsewhere).rglob("*")), [])
                finally:
                    remove(profile)

    def test_a_read_only_profile_is_named_once_when_home_and_zdotdir_end_in_a_slash(self):
        if os.geteuid() == 0:
            self.skipTest("root writes read-only files")
        profile = self.home / ".zprofile"
        profile.write_bytes(self.OLD_TTY_LOGIN)
        profile.chmod(0o400)
        self.addCleanup(profile.chmod, 0o600)
        self.env["HOME"] = f"{self.home}/"
        self.env["ZDOTDIR"] = f"{self.home}/"
        result = self.install("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(profile.read_bytes(), self.OLD_TTY_LOGIN)
        self.assertEqual(result.stderr.count(str(profile)), 1, result.stderr)
        self.assertEqual(len(re.findall("no se actualizó el bloque", result.stderr)), 1, result.stderr)
        dry = self.install("--dry-run")
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertEqual(dry.stderr.count(str(profile)), 1, dry.stderr)
        # The dry run says what the install would do, not what it did.
        self.assertIn("no actualizaría el bloque", dry.stderr)
        self.assertNotIn("no se actualizó el bloque", dry.stderr)

    def test_the_reason_a_login_profile_fails_is_in_the_language_of_the_texts(self):
        if os.geteuid() == 0:
            self.skipTest("root reads any file")
        profile = self.home / ".profile"
        profile.write_bytes(b"# mine\n")
        profile.chmod(0)
        self.addCleanup(profile.chmod, 0o600)
        for language, expected in (("es_ES.UTF-8", "permiso denegado"), ("en_US.UTF-8", "permission denied")):
            with self.subTest(language):
                self.env["LANG"] = language
                result = self.run_command(Path(sys.executable), str(ROOT / "scripts/sway-autostart.py"),
                                          "--login-profile", str(profile))
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stderr.strip(), f"{profile}: {expected}")

    def test_tty_login_accepts_accented_yes(self):
        result = self.install_with_login_answer("  Sí \n".encode())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"exec sway", (self.home / ".bash_profile").read_bytes())

    def test_tty_login_accepts_accented_yes_in_c_locale(self):
        self.env["LC_ALL"] = "C"
        result = self.install_with_login_answer("sí\n".encode())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("(tty1)? [S/n]", result.stderr)
        profile = self.home / ".bash_profile"
        self.assertTrue(profile.is_file(), result.stderr)
        self.assertIn(b"exec sway", profile.read_bytes())

    def test_a_login_profile_that_is_not_a_regular_file_is_named_as_such(self):
        profile = self.home / ".bash_profile"
        profile.mkdir()
        result = self.run_command(Path(sys.executable), str(ROOT / "scripts/sway-autostart.py"),
                                  "--login-profile", str(profile))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(str(profile), result.stderr)
        self.assertRegex(result.stderr, "login profile|perfil de inicio de sesión")
        self.assertNotRegex(result.stderr, "Sway configuration|configuración de Sway")

    def test_an_unusable_keybindings_path_is_named_as_such(self):
        config = self.home / "sway-config"
        config.write_bytes(b"# mine\n")
        for keybindings in ("relative/keys.conf", str(self.home / "a;b.conf"), str(self.home / "a,b.conf"),
                            str(self.home / "a\nb.conf"), str(self.home / "a'b.conf"),
                            str(self.home / "a$b.conf"), str(self.home / "a*b.conf")):
            with self.subTest(keybindings=keybindings):
                result = self.run_command(Path(sys.executable), str(ROOT / "scripts/sway-autostart.py"),
                                          str(config), "--keybindings", keybindings)
                self.assertNotEqual(result.returncode, 0)
                self.assertRegex(result.stderr, "keybindings path|ruta de los atajos")
                self.assertNotRegex(result.stderr, "Sway configuration|configuración de Sway")
                self.assertEqual(config.read_bytes(), b"# mine\n")

    def test_generated_base_stays_before_user_bindings_added_later(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        header = self.sway_config.read_bytes().splitlines(keepends=True)[0]
        binding = b"bindsym $mod+F2 nop user binding\n"
        with self.sway_config.open("ab") as config:
            config.write(binding)
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        content = self.sway_config.read_bytes()
        self.assertLess(content.index(b"/config/sway-base.conf"), content.index(binding))
        self.assertEqual(self.install("--uninstall").returncode, 0)
        self.assertEqual(self.sway_config.read_bytes(), header + binding)

    def test_tty_login_preserves_existing_profile_and_only_execs_on_tty1(self):
        profile = self.home / ".profile"
        original = b"# user profile without a final newline"
        profile.write_bytes(original)
        profile.chmod(0o640)
        result = self.install_with_login_answer(b"s\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.home / ".bash_profile").exists())
        self.executable("tty", 'printf "%s\\n" "$TEST_TTY"\n')
        self.executable("sway", 'printf "started as %s\\n" "$XDG_CURRENT_DESKTOP"\n')
        for tty, display, expected in ((1, "", "started as sway"), (2, "", "continued"),
                                        (1, "wayland-1", "continued")):
            result = run_in_group(
                ["/bin/sh", "-c", '. "$1"; printf "continued\\n"', "sh", str(profile)],
                env={**self.env, "TEST_TTY": f"/dev/tty{tty}", "WAYLAND_DISPLAY": display,
                     "XDG_CURRENT_DESKTOP": "test-desktop"},
                timeout=60,
            )
            result.check_returncode()
            self.assertEqual(result.stdout.strip(), expected)
        self.assertEqual(self.install("--uninstall").returncode, 0)
        self.assertEqual(profile.read_bytes(), original)
        self.assertEqual(profile.stat().st_mode & 0o777, 0o640)

    KMS_CONSOLE: ClassVar = {"TEST_TTY": "/dev/pts/0", "KMS_START_SCRIPT": "kmscon-launch-gui", "XDG_VTNR": "1"}
    # The block as the releases before the kmscon console wrote it.
    OLD_TTY_LOGIN = (b'# BEGIN swayshell (Sway on tty1)\n'
                     b'if [ -z "${WAYLAND_DISPLAY:-}" ] && [ -z "${DISPLAY:-}" ] &&\n'
                     b'   [ "$(tty 2>/dev/null)" = /dev/tty1 ]; then\n'
                     b'    export XDG_CURRENT_DESKTOP=sway\n'
                     b'    exec sway\n'
                     b'fi\n'
                     b'# END swayshell (Sway on tty1)\n')

    # What the Fedora launcher does: it runs the command and ends with a printf, so its status is 0
    # whatever became of the command.
    KMS_SWAY_OUTPUT = "launcher started\nstarted as sway\nlauncher done"

    def login_shell_environment(self, programs=("tty", "sway", "kmscon-launch-gui"), scripts=None, **variables):
        """The environment of a login shell with only `programs` (and `sh`) on its PATH."""
        stubs = self.home / "login-path"
        shutil.rmtree(stubs, ignore_errors=True)
        stubs.mkdir()
        bodies = {"tty": 'printf "%s\\n" "$TEST_TTY"\n',
                  "sway": 'printf "started as %s\\n" "$XDG_CURRENT_DESKTOP"\n',
                  "kmscon-launch-gui": 'printf "launcher started\\n"\n"$@"\nprintf "launcher done\\n"\n',
                  **(scripts or {})}
        # The block itself runs /bin/sh; what that sh starts comes only from this PATH.
        for name in dict.fromkeys((*programs, "sh")):
            path = stubs / name
            if name in ("sh", "sleep"):
                path.symlink_to(shutil.which(name))
                continue
            path.write_text("#!/bin/sh\n" + bodies[name], encoding="utf-8")
            path.chmod(0o700)
        return {**self.env, "PATH": str(stubs), "XDG_CURRENT_DESKTOP": "test-desktop",
                "TEST_TTY": "/dev/tty2", **variables}

    def login_shell_result(self, shell, profile, **options):
        """A login shell reading the profile (see `login_shell_environment` for the options)."""
        environment = self.login_shell_environment(SHELL=shell, **options)
        return run_in_group([shell, "-c", '. "$1"; printf "continued\\n"', "login", str(profile)],
                            env=environment, timeout=60)

    # What the tests of a login that stays open look for in the output (the system's profiles may print more).
    LOGIN_MARKS: ClassVar = ("launcher started", "started as sway", "launcher done", "after the block",
                             "login open", "continued")

    def interactive_shell_wrapper(self, shell):
        """A program named like `shell` that starts it interactive (-i): the path to use as SHELL.

        The login that stays open is interactive, as on the console: a non-interactive dash dies in the
        profile.d scripts of Fedora, an interactive one goes on. The shell that reads the profile stays the
        real one; only the shell that replaces it goes through the wrapper.
        """
        wrapper = self.home / Path(shell).name
        wrapper.write_text(f'#!/bin/sh\nexec {shlex.quote(shell)} -i "$@"\n', encoding="utf-8")
        wrapper.chmod(0o700)
        return str(wrapper)

    @staticmethod
    def without_osc(output):
        """The output without the OSC sequences that the profile.d scripts of an interactive bash print."""
        return re.sub(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)", "", output)

    def open_login_marks(self, shell, profile, **options):
        """The marked lines printed by a login shell that reads the profile (see `login_shell_environment`).

        Where the block leaves the login open, the shell is replaced by the login shell of the user (`-l`),
        which reads the profile again from its start (zsh reads it as ~/.zprofile), runs the lines that follow
        the block and then what is typed at it ("login open"); "continued" would mean the first shell went on.
        """
        (self.home / ".zprofile").write_bytes(profile.read_bytes())
        typed = self.home / "typed"
        typed.write_text('printf "login open\\n"\n', encoding="utf-8")
        environment = self.login_shell_environment(SHELL=self.interactive_shell_wrapper(shell), **options)
        environment["PS1"] = environment["PROMPT"] = ""
        with typed.open("rb") as stdin:
            result = run_in_group([shell, "-c", '. "$1"; printf "continued\\n"', "login", str(profile)],
                                  env=environment, timeout=60, stdin=stdin)
        output = self.without_osc(result.stdout)
        return [line for line in output.splitlines() if line in self.LOGIN_MARKS]

    def interactive_login_shell(self, shell, profile, interrupt_after=None, **options):
        """An interactive shell on a terminal, with a job in the background, that reads the profile.

        Returns what it printed and whether it ended. The job is ended by its PID (printed by the shell).
        With `interrupt_after`, a ^C is typed once that text is on the screen (the terminal sends SIGINT).
        """
        flags = {"zsh": ["-f", "-i"], "bash": ["--norc", "--noprofile", "-i"], "dash": ["-i"],
                 "ksh": ["-i"]}[Path(shell).name]
        environment = self.login_shell_environment(programs=("tty", "sway", "kmscon-launch-gui", "sleep"),
                                                   SHELL=shell, **options)
        environment["PS1"] = environment["PROMPT"] = ""
        pid, master = pty.fork()
        if pid == 0:
            os.execve(shell, [shell, *flags], environment)  # noqa: S606 - the shell under test, no user input
        output = b""
        ended = False

        def read_available(wait):
            nonlocal output
            try:
                if select.select([master], [], [], wait)[0]:
                    output += os.read(master, 4096)
            except OSError:  # the terminal has no other side: the shell ended
                pass

        try:
            # The markers are built by printf: the echo of the typed lines is not taken for them.
            os.write(master, b"sleep 300 & printf 'JOB=%s\\n' $!\n")
            os.write(master, f". '{profile}'\n".encode())
            os.write(master, b"printf 'CONT%s\\n' INUED\n")
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline and b"CONTINUED" not in output:
                ended = os.waitpid(pid, os.WNOHANG)[0] != 0
                read_available(0.1)
                if interrupt_after and interrupt_after.encode() in output:
                    os.write(master, b"\x03")
                    interrupt_after = None
                if ended:
                    break
            for _ in range(5):
                read_available(0.05)
            return output.decode("utf-8", "replace"), ended
        finally:
            found = re.search(rb"JOB=(\d+)", output)
            if found:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(int(found.group(1)), signal.SIGKILL)
            if not ended:
                # What runs in the foreground (a sway that no ^C ended, and its sleep) goes too.
                with contextlib.suppress(OSError):
                    group = os.tcgetpgrp(master)
                    if group > 1:  # 0 would be the group of the tests themselves
                        os.killpg(group, signal.SIGKILL)
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGKILL)
                # Reaped with a limit: if the killed child is not gone in 5 s, kill it again (only this child).
                limit = time.monotonic() + 5
                with contextlib.suppress(ChildProcessError, ProcessLookupError):
                    while os.waitpid(pid, os.WNOHANG)[0] == 0:
                        if time.monotonic() >= limit:
                            os.kill(pid, signal.SIGKILL)
                            break
                        time.sleep(0.01)
            os.close(master)

    def login_shell_output(self, shell, profile, **options):
        """What a login shell prints when it reads the profile and goes on to the next command."""
        result = self.login_shell_result(shell, profile, **options)
        result.check_returncode()
        return result.stdout.strip()

    def installed_login_profile(self):
        profile = self.home / ".profile"
        profile.write_bytes(b"# user profile\n")
        result = self.install_with_login_answer(b"s\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        return profile

    def login_shells(self):
        shells = {name: shutil.which(name) for name in ("sh", "bash", "zsh", "dash", "ksh")}
        missing = [name for name, path in shells.items() if not path]
        # CI installs every shell the login block supports: a missing one there is a failure, not a skip.
        if missing and os.environ.get("GITHUB_ACTIONS") == "true":
            self.fail(f"login shells missing in CI: {missing}")
        for name in missing:
            with self.subTest(shell=name):
                self.skipTest(f"{name} is not installed")
        return {name: path for name, path in shells.items() if path}

    def test_tty_login_starts_sway_through_the_kmscon_launcher_in_every_shell(self):
        profile = self.installed_login_profile()
        for shell, path in self.login_shells().items():
            with self.subTest(shell=shell):
                result = self.login_shell_result(path, profile, **self.KMS_CONSOLE)
                self.assertEqual(result.stdout.strip(), self.KMS_SWAY_OUTPUT)
                self.assertEqual(self.login_shell_output(path, profile, TEST_TTY="/dev/tty1"), "started as sway")
                self.assertEqual(self.login_shell_output(path, profile), "continued")

    def test_tty_login_on_kmscon_ends_the_session_however_sway_ends(self):
        profile = self.installed_login_profile()
        started = 'printf "started as sway\\n"\n'
        # The launcher ends with status 0 in all of them: only sway's own status tells how it ended.
        cases = {
            "exit 0": started,
            "exit 1": started + "exit 1\n",
            "exit 2": started + "exit 2\n",
            "killed by a signal": started + "kill -TERM $$\n",
            "killed outright": started + "kill -KILL $$\n",
        }
        for shell, path in self.login_shells().items():
            for name, body in cases.items():
                with self.subTest(shell=shell, case=name):
                    result = self.login_shell_result(path, profile, scripts={"sway": body}, **self.KMS_CONSOLE)
                    # Neither the console nor the next command of the profile is left to run.
                    self.assertEqual(result.stdout.strip(), self.KMS_SWAY_OUTPUT)

    def test_tty_login_on_kmscon_does_not_wait_for_a_child_that_outlives_sway(self):
        profile = self.installed_login_profile()
        body = 'printf "started as sway\\n"\nsleep 240 &\n'
        for shell, path in self.login_shells().items():
            with self.subTest(shell=shell):
                # The child may not hold the status channel: the run ends well before the child (or the timeout).
                result = self.login_shell_result(path, profile, programs=("tty", "sway", "kmscon-launch-gui", "sleep"),
                                                 scripts={"sway": body}, **self.KMS_CONSOLE)
                self.assertEqual(result.stdout.strip(), self.KMS_SWAY_OUTPUT)

    def test_tty_login_on_kmscon_ends_an_interactive_shell_that_has_a_background_job(self):
        profile = self.installed_login_profile()
        # zsh's `exit` only warns about a running job (and bash's can too): the shell is replaced.
        for shell, path in self.login_shells().items():
            if shell not in ("bash", "zsh"):
                continue
            with self.subTest(shell=shell):
                output, ended = self.interactive_login_shell(path, profile, **self.KMS_CONSOLE)
                self.assertIn("started as sway", output)
                self.assertIn("launcher done", output)
                self.assertNotIn("CONTINUED", output)
                self.assertTrue(ended, output)

    def test_tty_login_on_kmscon_ends_an_interactive_shell_when_a_ctrl_c_reaches_it(self):
        profile = self.installed_login_profile()
        # The ^C reaches the sh that replaced the shell and everything under it (as when sway falls and the
        # terminal gets it): the session ends in every shell, with no prompt left open.
        scripts = {"sway": 'printf "started as sway\\n"\nsleep 300\n'}
        for shell, path in self.login_shells().items():
            if shell == "sh":  # the same program as one of the others
                continue
            with self.subTest(shell=shell):
                output, ended = self.interactive_login_shell(path, profile, interrupt_after="started as sway",
                                                             scripts=scripts, **self.KMS_CONSOLE)
                self.assertIn("started as sway", output)
                self.assertNotIn("CONTINUED", output)
                self.assertTrue(ended, output)

    def test_tty_login_on_kmscon_leaves_a_login_shell_open_once_without_a_loop(self):
        profile = self.installed_login_profile()
        with profile.open("ab") as handle:
            handle.write(b'printf "after the block\\n"\n')
        # The launcher or sway is missing (127): the shell is replaced by the login shell of the user, which
        # reads the profile again, skips the block (SWAYSHELL_AUTOSTART=off), runs the lines after it, and
        # stays open. Were the block run again, the launcher would too, and the run would not end.
        # Without sway the launcher still ends with status 0; what it prints is not taken for sway's status.
        cases = {
            "missing sway": (("tty", "kmscon-launch-gui"), ["launcher started", "launcher done"]),
            "missing launcher": (("tty", "sway"), []),
            "missing both": (("tty",), []),
        }
        for shell, path in self.login_shells().items():
            for name, (programs, started) in cases.items():
                with self.subTest(shell=shell, case=name):
                    self.assertEqual(self.open_login_marks(path, profile, programs=programs, **self.KMS_CONSOLE),
                                     [*started, "after the block", "login open"])

    def test_tty_login_on_kmscon_leaves_the_login_open_with_sh_when_the_shell_is_not_known(self):
        profile = self.installed_login_profile()
        with profile.open("ab") as handle:
            handle.write(b'printf "after the block\\n"\n')
        typed = self.home / "typed"
        typed.write_text('printf "login open\\n"\n', encoding="utf-8")
        for value in ("", None):
            with self.subTest(shell=value):
                environment = self.login_shell_environment(programs=("tty",), **self.KMS_CONSOLE)
                if value is None:
                    del environment["SHELL"]
                else:
                    environment["SHELL"] = value
                with typed.open("rb") as stdin:
                    result = run_in_group(["/bin/sh", "-c", '. "$1"', "login", str(profile)],
                                          env=environment, timeout=60, stdin=stdin)
                marks = [line for line in result.stdout.splitlines() if line in self.LOGIN_MARKS]
                self.assertEqual(marks, ["after the block", "login open"])

    def test_tty_login_on_kmscon_keeps_the_status_of_sway_when_the_launcher_ends_with_127(self):
        profile = self.installed_login_profile()
        scripts = {"kmscon-launch-gui": 'printf "launcher started\\n"\n"$@"\nexit 127\n',
                   "sway": 'printf "started as sway\\n"\nexit 139\n'}
        for shell, path in self.login_shells().items():
            with self.subTest(shell=shell):
                # Sway fell with 139: the 127 of the launcher itself does not keep the login open.
                result = self.login_shell_result(path, profile, scripts=scripts, **self.KMS_CONSOLE)
                self.assertEqual(result.stdout.strip(), "launcher started\nstarted as sway")

    def test_tty_login_on_kmscon_needs_every_condition(self):
        profile = self.installed_login_profile()
        cases = {
            "other virtual terminal": {"XDG_VTNR": "2"},
            "no virtual terminal": {"XDG_VTNR": ""},
            "other launcher": {"KMS_START_SCRIPT": "other-launcher"},
            "no launcher": {"KMS_START_SCRIPT": ""},
            "tmux": {"TMUX": "tmux-1000/default,1,0"},
            "screen": {"STY": "1.pts-0.host"},
            "zellij": {"ZELLIJ": "0"},
            "ssh": {"SSH_CONNECTION": "192.0.2.1 5000 192.0.2.2 22"},
            "wayland": {"WAYLAND_DISPLAY": "wayland-1"},
            "x11": {"DISPLAY": ":0"},
            "login left open": {"SWAYSHELL_AUTOSTART": "off"},
        }
        for shell, path in self.login_shells().items():
            for name, variables in cases.items():
                with self.subTest(shell=shell, case=name):
                    self.assertEqual(self.login_shell_output(path, profile, **{**self.KMS_CONSOLE, **variables}),
                                     "continued")

    def test_dry_run_announces_the_refresh_of_the_login_block_of_an_earlier_install(self):
        held = self.home / ".profile"
        held.write_bytes(b"# user profile\n" + self.OLD_TTY_LOGIN)
        plain = self.home / ".bash_login"
        plain.write_bytes(b"# user profile without the block\n")
        before = (held.read_bytes(), plain.read_bytes())
        settings = self.config_home / "swayshell/config.json"
        settings.parent.mkdir(parents=True, exist_ok=True)
        for language, text in (("es", "Se actualizaría el bloque de arranque de Sway de una instalación anterior en"),
                               ("en", "The installer would update the Sway start block of an earlier install in")):
            with self.subTest(language=language):
                settings.write_text(f'{{"lang": "{language}"}}')
                result = self.install("--dry-run")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"{text} {held} ", result.stdout)
                self.assertNotIn(str(plain), result.stdout)
                self.assertEqual((held.read_bytes(), plain.read_bytes()), before)
        held.unlink()
        result = self.install("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("start block", result.stdout)
        self.assertNotIn("bloque de arranque", result.stdout)

    ANNOUNCED_ADD: ClassVar = "el bloque que arranca Sway|block that starts Sway"

    def dry_run_in_terminal(self, *options):
        return self.install_with_login_answer(b"", options=(*options, "--dry-run"))

    def test_dry_run_announces_that_it_would_add_the_login_block_to_the_profile_it_would_ask_about(self):
        settings = self.config_home / "swayshell/config.json"
        settings.parent.mkdir(parents=True, exist_ok=True)
        for language, text in (("es", "Se añadiría a {path} el bloque que arranca Sway al iniciar sesión en la"),
                               ("en", "The installer would add to {path} the block that starts Sway when you")):
            # The window is only offered in a Wayland session; the dry run opens none and says the same.
            for wayland, options in ((False, ("--yes",)), (False, ()), (True, ())):
                with self.subTest(language=language, wayland=wayland, options=options):
                    settings.write_text(f'{{"lang": "{language}"}}')
                    if wayland:
                        self.env["WAYLAND_DISPLAY"] = "wayland-test"
                    # Bash takes the first profile that exists: a new .bash_profile, then an existing .profile.
                    for name in (".bash_profile", ".profile"):
                        profile = self.home / name
                        if name == ".profile":
                            profile.write_bytes(b"# user profile without the block\n")
                        before = profile.read_bytes() if profile.exists() else None
                        result = self.dry_run_in_terminal(*options)
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertIn(text.format(path=profile), result.stdout)
                        self.assertNotIn("(tty1)? [S/n]", result.stderr)
                        self.assertEqual(profile.read_bytes() if profile.exists() else None, before)
                    (self.home / ".profile").unlink()
                    self.env.pop("WAYLAND_DISPLAY", None)

    def test_dry_run_adds_the_login_block_only_where_the_install_would_offer_it(self):
        profile = self.home / ".bash_profile"
        # No terminal: the install asks nothing and adds nothing.
        result = self.install("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotRegex(result.stdout, self.ANNOUNCED_ADD)
        # A display manager is active: the install does not offer it.
        (self.home / "display-manager").write_text("", encoding="utf-8")
        result = self.dry_run_in_terminal()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotRegex(result.stdout, self.ANNOUNCED_ADD)
        (self.home / "display-manager").unlink()
        # A shell without a profile for it: nothing to add.
        self.env["SHELL"] = "/usr/bin/fish"
        result = self.dry_run_in_terminal()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotRegex(result.stdout, self.ANNOUNCED_ADD)
        self.env["SHELL"] = "/bin/bash"
        # The uninstall never adds it.
        result = self.dry_run_in_terminal("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotRegex(result.stdout, self.ANNOUNCED_ADD)
        self.assertFalse(profile.exists())

    def test_dry_run_does_not_add_the_login_block_to_a_profile_that_already_holds_it(self):
        held = self.installed_login_profile()
        before = held.read_bytes()
        result = self.dry_run_in_terminal()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotRegex(result.stdout, self.ANNOUNCED_ADD)
        self.assertNotRegex(result.stdout, self.ANNOUNCED_REFRESH)
        # An older block in it is a refresh, announced once and never as an addition.
        held.write_bytes(b"# user profile\n" + self.OLD_TTY_LOGIN)
        before = held.read_bytes()
        result = self.dry_run_in_terminal()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotRegex(result.stdout, self.ANNOUNCED_ADD)
        self.assertEqual(len(re.findall(self.ANNOUNCED_REFRESH, result.stdout)), 1, result.stdout)
        self.assertEqual(held.read_bytes(), before)

    def test_dry_run_finds_the_login_block_with_any_line_end_the_install_finds_it_with(self):
        profile = self.home / ".profile"
        # sway-autostart.py ends a line at LF, CRLF or a lone CR: so must the check that decides whether
        # the block is already there, or the dry run would announce an addition where the install replaces.
        for name, ending in (("CR", b"\r"), ("CR CR LF", b"\r\r\n"), ("CRLF", b"\r\n")):
            with self.subTest(line_end=name):
                profile.write_bytes(b"# user profile" + ending + self.OLD_TTY_LOGIN.replace(b"\n", ending))
                before = profile.read_bytes()
                dry = self.dry_run_in_terminal()
                self.assertEqual(dry.returncode, 0, dry.stderr)
                self.assertNotRegex(dry.stdout, self.ANNOUNCED_ADD)
                self.assertEqual(len(re.findall(self.ANNOUNCED_REFRESH, dry.stdout)), 1, dry.stdout)
                self.assertEqual(profile.read_bytes(), before)
                # The install replaces the block where it is, and never adds a second one.
                real = self.install_with_login_answer(b"\n")
                self.assertEqual(real.returncode, 0, real.stderr)
                self.assertEqual(profile.read_bytes().count(b"# BEGIN swayshell (Sway on tty1)"), 1)
                self.assertNotEqual(profile.read_bytes(), before)

    def test_dry_run_does_not_announce_the_login_block_for_a_read_only_profile_it_cannot_write(self):
        if os.geteuid() == 0:
            self.skipTest("root writes read-only files")
        profile = self.home / ".profile"
        original = b"# user profile without the block\n"
        profile.write_bytes(original)
        profile.chmod(0o400)
        self.addCleanup(profile.chmod, 0o600)
        # Answering yes the install stops at the profile it cannot write; the dry run stops too, and says
        # nothing about adding the block to it.
        real = self.install_with_login_answer(b"\n")
        dry = self.dry_run_in_terminal()
        self.assertNotEqual(real.returncode, 0, real.stderr)
        self.assertEqual(dry.returncode, real.returncode, dry.stderr)
        for result in (real, dry):
            self.assertIn(str(profile), result.stderr)
        self.assertNotRegex(dry.stdout, self.ANNOUNCED_ADD)
        self.assertEqual(profile.read_bytes(), original)

    def test_dry_run_says_what_the_install_says_for_a_shell_without_a_profile(self):
        profiles = (".bash_profile", ".bash_login", ".profile", ".zprofile")
        for shell in ("fish", "tcsh", "nu"):
            with self.subTest(shell=shell):
                self.env["SHELL"] = f"/usr/bin/{shell}"
                real = self.install_with_login_answer(b"")
                dry = self.dry_run_in_terminal()
                self.assertEqual(dry.returncode, 0, dry.stderr)
                for result in (real, dry):
                    self.assertTrue(self.said("install.tty_login_unsupported", result.stderr, login_shell=shell),
                                    result.stderr)
                self.assertNotRegex(dry.stdout, self.ANNOUNCED_ADD)
                self.assertNotIn("(tty1)? [S/n]", dry.stderr)
                for name in profiles:
                    self.assertFalse((self.home / name).exists(), name)
        # In a Wayland session the real install would open the window, which does not offer the option for
        # such a shell and says why in its log (see test_installer.py): the dry run opens none and says it.
        self.env["SHELL"] = "/usr/bin/fish"
        self.env["WAYLAND_DISPLAY"] = "wayland-test"
        dry = self.dry_run_in_terminal()
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertTrue(self.said("install.tty_login_unsupported", dry.stderr, login_shell="fish"), dry.stderr)
        self.assertNotRegex(dry.stdout, self.ANNOUNCED_ADD)
        for name in profiles:
            self.assertFalse((self.home / name).exists(), name)
        self.env.pop("WAYLAND_DISPLAY")
        # Where the install asks nothing it explains nothing, and neither does the dry run: no terminal,
        # or a display manager.
        self.env["SHELL"] = "/usr/bin/fish"
        result = self.install("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.said("install.tty_login_unsupported", result.stderr, login_shell="fish"),
                         result.stderr)
        (self.home / "display-manager").write_text("", encoding="utf-8")
        result = self.dry_run_in_terminal()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.said("install.tty_login_unsupported", result.stderr, login_shell="fish"),
                         result.stderr)

    ANNOUNCED_REFRESH: ClassVar = "Se actualizaría el bloque de arranque|would update the Sway start block"
    SKIPPED_REFRESH: ClassVar = "no se actualizó el bloque|was not updated"
    DRY_SKIPPED_REFRESH: ClassVar = "no actualizaría el bloque|would not update the Sway start block"

    def test_dry_run_says_nothing_about_a_login_block_that_is_already_current(self):
        profile = self.installed_login_profile()
        before = profile.read_bytes()
        result = self.install("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotRegex(result.stdout, self.ANNOUNCED_REFRESH)
        self.assertNotRegex(result.stderr, self.SKIPPED_REFRESH)
        self.assertNotRegex(result.stderr, self.DRY_SKIPPED_REFRESH)
        self.assertEqual(profile.read_bytes(), before)

    def test_dry_run_warns_about_a_login_block_that_cannot_be_refreshed(self):
        profile = self.home / ".profile"
        damaged = b"# BEGIN swayshell (Sway on tty1)\nexport KEEP=1\n"
        profile.write_bytes(damaged)
        result = self.install("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stderr, self.DRY_SKIPPED_REFRESH)
        self.assertNotRegex(result.stderr, self.SKIPPED_REFRESH)
        self.assertIn(str(profile), result.stderr)
        self.assertNotRegex(result.stdout, self.ANNOUNCED_REFRESH)
        self.assertEqual(profile.read_bytes(), damaged)

    def test_tty_login_on_kmscon_gives_the_desktop_name_to_sway_alone(self):
        profile = self.installed_login_profile()
        typed = self.home / "typed"
        typed.write_text('printf "desktop=%s\\n" "${XDG_CURRENT_DESKTOP:-unset}"\n', encoding="utf-8")
        for shell, path in self.login_shells().items():
            with self.subTest(shell=shell, case="missing sway"):
                # Sway is missing (127): the shell that replaces the login does not inherit the name.
                environment = self.login_shell_environment(programs=("tty", "kmscon-launch-gui"),
                                                           SHELL=self.interactive_shell_wrapper(path),
                                                           **self.KMS_CONSOLE)
                environment["PS1"] = environment["PROMPT"] = ""
                del environment["XDG_CURRENT_DESKTOP"]
                with typed.open("rb") as stdin:
                    result = run_in_group(["/bin/sh", "-c", '. "$1"', "login", str(profile)],
                                          env=environment, timeout=60, stdin=stdin)
                self.assertIn("desktop=unset", self.without_osc(result.stdout).splitlines())
            with self.subTest(shell=shell, case="sway present"):
                environment = self.login_shell_environment(SHELL=path, **self.KMS_CONSOLE)
                del environment["XDG_CURRENT_DESKTOP"]
                result = run_in_group(["/bin/sh", "-c", '. "$1"', "login", str(profile)],
                                      env=environment, timeout=60)
                self.assertIn("started as sway", result.stdout.splitlines())

    def test_tty_login_runs_the_fixed_launcher_name_and_never_the_launcher_variable(self):
        profile = self.installed_login_profile()
        block = profile.read_bytes()
        # The variable is only compared, once; the program that runs is the fixed name with a fixed argument.
        self.assertEqual(block.count(b"KMS_START_SCRIPT"), 1)
        self.assertIn(b'[ "${KMS_START_SCRIPT:-}" = kmscon-launch-gui ]', block)
        # Inside the single quotes of the script of /bin/sh the quotes of the launcher's argument are '\\''.
        self.assertIn(b"""(kmscon-launch-gui sh -c '\\''XDG_CURRENT_DESKTOP=sway XDG_SESSION_TYPE=wayland sway 4>&-; echo "$?" >&4'\\'' 4>&1 >&3 3>&-)""", block)
        # The desktop name is exported once, for tty1 alone: the kmscon branch gives it to sway only.
        self.assertEqual(block.count(b"export XDG_CURRENT_DESKTOP=sway"), 1)
        self.assertEqual(block.count(b"export XDG_SESSION_TYPE=wayland"), 1)
        self.assertNotIn(b"exec kmscon-launch-gui", block)
        # The login shell is replaced by a non-interactive sh that does it all: no traps, no shell-specific code.
        self.assertIn(b"exec /bin/sh -c '", block)
        self.assertIn(b'[ "$swayshell_sway" = 127 ] || exit 0', block)
        self.assertIn(b'exec "${SHELL:-/bin/sh}" -l', block)
        # The marker is looked at once (the condition), set once and exported once.
        self.assertEqual(block.count(b"SWAYSHELL_AUTOSTART"), 3)
        self.assertIn(b'[ "${SWAYSHELL_AUTOSTART:-}" != off ]', block)
        for gone in (b"trap", b"ZSH_VERSION", b"exec true"):
            self.assertNotIn(gone, block)
        # The branch is entered (the launcher runs sway through a fixed program), whatever the shell.
        for shell, path in self.login_shells().items():
            with self.subTest(shell=shell):
                result = self.login_shell_result(path, profile, **self.KMS_CONSOLE)
                self.assertEqual(result.stdout.strip(), self.KMS_SWAY_OUTPUT)
        marker = self.home / "executed"
        for value in (f"touch {marker}", str(marker)):
            with self.subTest(value=value):
                self.assertEqual(self.login_shell_output("/bin/sh", profile,
                                                         **{**self.KMS_CONSOLE, "KMS_START_SCRIPT": value}),
                                 "continued")
        self.assertFalse(marker.exists())

    def test_tty_login_probes_for_no_program(self):
        block = self.installed_login_profile().read_bytes()
        for probe in (b"command -v", b"which ", b"type ", b"hash "):
            self.assertNotIn(probe, block)

    def test_a_login_profile_with_the_old_block_gets_the_new_one_where_nothing_was_asked(self):
        original = b"# user profile\nexport KEEP=1\n"
        profile = self.home / ".profile"
        self.env["SHELL"] = "/bin/sh"
        for label, install in (
            ("without a terminal", lambda: self.install("--yes")),
            ("with no answer", lambda: self.install_with_login_answer(b"\x04")),
            # A yes or blank not closed with Enter is no answer either: the old block is refreshed.
            ("with yes not closed with Enter", lambda: self.install_with_login_answer(b"s\x04\x04")),
            ("with spaces not closed with Enter", lambda: self.install_with_login_answer(b"  \x04\x04")),
            ("accepting the offer", lambda: self.install_with_login_answer(b"s\n")),
        ):
            with self.subTest(label):
                profile.write_bytes(original + self.OLD_TTY_LOGIN)
                result = install()
                self.assertEqual(result.returncode, 0, result.stderr)
                content = profile.read_bytes()
                self.assertEqual(content.count(b"# BEGIN swayshell (Sway on tty1)"), 1)
                self.assertEqual(content.count(b"# END swayshell (Sway on tty1)"), 1)
                self.assertIn(b"kmscon-launch-gui sh -c", content)
                self.assertTrue(content.startswith(original))
                self.assertEqual(self.install("--uninstall").returncode, 0)
                self.assertEqual(profile.read_bytes(), original)

    def test_declining_the_offer_leaves_an_old_login_block_as_it_was(self):
        original = b"# user profile\n" + self.OLD_TTY_LOGIN + b"export AFTER=1\n"
        profile = self.home / ".profile"
        self.env["SHELL"] = "/bin/sh"
        profile.write_bytes(original)
        other = self.home / ".bash_login"
        other.write_bytes(self.OLD_TTY_LOGIN)
        result = self.install_with_login_answer(b"n\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(profile.read_bytes(), original)
        self.assertEqual(other.read_bytes(), self.OLD_TTY_LOGIN)
        self.assertEqual(self.install("--uninstall").returncode, 0)
        self.assertEqual(profile.read_bytes(), b"# user profile\nexport AFTER=1\n")

    def test_declining_with_an_answer_ended_by_end_of_input_leaves_an_old_login_block_as_it_was(self):
        # "n" without Enter, then Ctrl-D twice (the first only hands the text over): it is an answer, not
        # the end of input with nothing typed, so the block of an earlier install is not refreshed.
        original = b"# user profile\n" + self.OLD_TTY_LOGIN + b"export AFTER=1\n"
        profile = self.home / ".profile"
        self.env["SHELL"] = "/bin/sh"
        profile.write_bytes(original)
        other = self.home / ".bash_login"
        other.write_bytes(self.OLD_TTY_LOGIN)
        result = self.install_with_login_answer(b"n\x04\x04")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(profile.read_bytes(), original)
        self.assertEqual(other.read_bytes(), self.OLD_TTY_LOGIN)

    def test_an_old_login_block_is_replaced_where_it_is(self):
        profile = self.home / ".profile"
        profile.write_bytes(b"# before\n" + self.OLD_TTY_LOGIN + b"export AFTER=1\n")
        self.env["SHELL"] = "/bin/sh"
        self.assertEqual(self.install("--yes").returncode, 0)
        content = profile.read_bytes()
        self.assertTrue(content.startswith(b"# before\n# BEGIN swayshell (Sway on tty1)\n"), content)
        self.assertTrue(content.endswith(b"# END swayshell (Sway on tty1)\nexport AFTER=1\n"), content)
        self.assertIn(b"kmscon-launch-gui sh -c", content)
        self.assertEqual(self.install("--yes").returncode, 0)
        self.assertEqual(profile.read_bytes(), content)
        self.assertEqual(self.install("--uninstall").returncode, 0)
        self.assertEqual(profile.read_bytes(), b"# before\nexport AFTER=1\n")

    def test_apply_after_an_update_refreshes_only_an_existing_login_block(self):
        self.assertEqual(self.install().returncode, 0)
        profile = self.home / ".bash_login"
        profile.write_bytes(b"# before\n" + self.OLD_TTY_LOGIN + b"export AFTER=1\n")
        other = self.home / ".profile"
        other.write_bytes(b"# user profile\n")
        result = self.cli("apply")
        self.assertEqual(result.returncode, 0, result.stderr)
        content = profile.read_bytes()
        self.assertEqual(content.count(b"export XDG_SESSION_TYPE=wayland"), 1)
        self.assertTrue(content.startswith(b"# before\n# BEGIN swayshell (Sway on tty1)\n"), content)
        self.assertTrue(content.endswith(b"# END swayshell (Sway on tty1)\nexport AFTER=1\n"), content)
        self.assertEqual(other.read_bytes(), b"# user profile\n")

    def test_the_login_block_that_trapped_signals_in_the_login_shell_is_replaced_where_it_is(self):
        # The block of the commits before the login shell was replaced by an sh: it is found by its markers.
        trapping = (b'# BEGIN swayshell (Sway on tty1)\n'
                    b'if [ -z "${WAYLAND_DISPLAY:-}" ] && [ -z "${DISPLAY:-}" ]; then\n'
                    b'    if [ "$(tty 2>/dev/null)" = /dev/tty1 ]; then\n'
                    b'        export XDG_CURRENT_DESKTOP=sway\n'
                    b'        exec sway\n'
                    b'    elif [ "${KMS_START_SCRIPT:-}" = kmscon-launch-gui ] && [ "${XDG_VTNR:-}" = 1 ]; then\n'
                    b'        export XDG_CURRENT_DESKTOP=sway\n'
                    b"        trap 'exec true' INT\n"
                    b"        swayshell_sway=$(kmscon-launch-gui sh -c 'sway 4>&-; echo \"$?\" >&4' 4>&1 >&3 3>&-)\n"
                    b'        [ "$swayshell_sway" = 127 ] || exec true\n'
                    b'        trap - INT\n'
                    b'    fi\n'
                    b'fi\n'
                    b'# END swayshell (Sway on tty1)\n')
        profile = self.home / ".profile"
        profile.write_bytes(b"# before\n" + trapping + b"export AFTER=1\n")
        self.env["SHELL"] = "/bin/sh"
        self.assertEqual(self.install("--yes").returncode, 0)
        content = profile.read_bytes()
        self.assertTrue(content.startswith(b"# before\n# BEGIN swayshell (Sway on tty1)\n"), content)
        self.assertTrue(content.endswith(b"# END swayshell (Sway on tty1)\nexport AFTER=1\n"), content)
        self.assertIn(b'exec "${SHELL:-/bin/sh}" -l', content)
        self.assertNotIn(b"trap", content)
        self.assertEqual(content.count(b"# BEGIN swayshell (Sway on tty1)"), 1)

    def test_an_old_login_block_in_a_profile_with_crlf_line_ends_is_found(self):
        profile = self.home / ".profile"
        old = self.OLD_TTY_LOGIN.replace(b"\n", b"\r\n")
        profile.write_bytes(b"# mine\r\n" + old + b"export AFTER=1\r\n")
        (self.home / ".bash_profile").write_bytes(b"# mine\n")
        result = self.install("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        content = profile.read_bytes()
        self.assertEqual(content.count(b"# BEGIN swayshell (Sway on tty1)"), 1)
        self.assertIn(b"kmscon-launch-gui sh -c", content)
        self.assertNotIn(b'   [ "$(tty 2>/dev/null)" = /dev/tty1 ]; then', content)
        self.assertTrue(content.startswith(b"# mine\r\n"))
        self.assertTrue(content.endswith(b"export AFTER=1\r\n"))

    def test_a_profile_that_cannot_be_refreshed_is_reported_and_the_install_goes_on(self):
        (self.home / ".bash_profile").write_bytes(b"# mine\n")
        good = self.home / ".bash_login"
        good.write_bytes(self.OLD_TTY_LOGIN)
        bad = self.home / ".profile"
        damaged = b"# BEGIN swayshell (Sway on tty1)\nexport KEEP=1\n"
        for label, content, mode in (("damaged block", damaged, 0o600),
                                     ("read-only profile", self.OLD_TTY_LOGIN, 0o400)):
            with self.subTest(label):
                if mode == 0o400 and os.geteuid() == 0:
                    self.skipTest("root writes read-only files")
                good.write_bytes(self.OLD_TTY_LOGIN)
                if bad.exists():
                    bad.chmod(0o600)
                bad.write_bytes(content)
                bad.chmod(mode)
                result = self.install("--yes")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(bad.read_bytes(), content)
                self.assertIn(str(bad), result.stderr)
                self.assertRegex(result.stderr, "no se actualizó el bloque|was not updated")
                # The reason is plain text: no Python quotes around the path, no "path: reason" pair.
                self.assertNotIn(f"'{bad}'", result.stderr)
                self.assertNotIn(f"{bad}: ", result.stderr)
                # The path appears once, also when the reason is a read-only profile.
                self.assertEqual(result.stderr.count(str(bad)), 1, result.stderr)
                # The other profile is refreshed all the same.
                self.assertIn(b"kmscon-launch-gui sh -c", good.read_bytes())
                bad.chmod(0o600)

    def test_a_profile_that_cannot_be_refreshed_does_not_stop_the_install_when_declined(self):
        profile = self.home / ".profile"
        damaged = b"# BEGIN swayshell (Sway on tty1)\nexport KEEP=1\n"
        profile.write_bytes(damaged)
        self.env["SHELL"] = "/bin/sh"
        result = self.install_with_login_answer(b"n\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(profile.read_bytes(), damaged)
        self.assertNotRegex(result.stderr, "no se actualizó el bloque|was not updated")

    def test_the_dry_run_predicts_what_the_install_does_with_a_damaged_block_in_the_profile_asked_about(self):
        profile = self.home / ".profile"
        damaged = b"# BEGIN swayshell (Sway on tty1)\nexport KEEP=1\n"
        profile.write_bytes(damaged)
        self.env["SHELL"] = "/bin/sh"
        # Answering yes the install stops at the damaged block; the dry run, which asks nothing, stops too.
        real = self.install_with_login_answer(b"\n")
        dry = self.install_with_login_answer(b"", options=("--dry-run",))
        self.assertNotEqual(real.returncode, 0, real.stderr)
        self.assertEqual(dry.returncode, real.returncode, dry.stderr)
        for result in (real, dry):
            self.assertIn(str(profile), result.stderr)
            self.assertNotRegex(result.stderr, self.SKIPPED_REFRESH)
            self.assertNotRegex(result.stderr, self.DRY_SKIPPED_REFRESH)
        self.assertNotRegex(dry.stdout, self.ANNOUNCED_REFRESH)
        self.assertEqual(profile.read_bytes(), damaged)
        # Where nothing is asked (no terminal) both warn and go on, each in its own words.
        real = self.install("--yes")
        self.assertEqual(real.returncode, 0, real.stderr)
        self.assertRegex(real.stderr, self.SKIPPED_REFRESH)
        self.assertNotRegex(real.stderr, self.DRY_SKIPPED_REFRESH)
        result = self.install("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stderr, self.DRY_SKIPPED_REFRESH)
        self.assertNotRegex(result.stderr, self.SKIPPED_REFRESH)

    def test_the_old_login_block_is_updated_in_another_profile_than_the_one_offered(self):
        # A .bash_profile made later does not take over the block an earlier install wrote in .profile.
        profile = self.home / ".profile"
        profile.write_bytes(self.OLD_TTY_LOGIN)
        (self.home / ".bash_profile").write_bytes(b"# mine\n")
        result = self.install("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"kmscon-launch-gui sh -c", profile.read_bytes())
        self.assertEqual((self.home / ".bash_profile").read_bytes(), b"# mine\n")
        self.assertEqual(self.install("--uninstall").returncode, 0)
        self.assertEqual(profile.read_bytes(), b"")
        self.assertEqual((self.home / ".bash_profile").read_bytes(), b"# mine\n")

    def refresh_login(self):
        return run_in_group([sys.executable, str(ROOT / "scripts/sway-autostart.py"), "--refresh-login"],
                            env=self.env, timeout=60)

    def test_the_login_refresh_fails_when_one_profile_cannot_be_updated(self):
        good = self.home / ".bash_login"
        good.write_bytes(self.OLD_TTY_LOGIN)
        bad = self.home / ".profile"
        damaged = b"# BEGIN swayshell (Sway on tty1)\nexport KEEP=1\n"
        bad.write_bytes(damaged)
        result = self.refresh_login()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(str(bad), result.stderr)
        self.assertEqual(bad.read_bytes(), damaged)
        self.assertIn(b"kmscon-launch-gui sh -c", good.read_bytes())

    def test_a_profile_that_cannot_be_resolved_does_not_stop_the_other_ones(self):
        good = self.home / ".profile"
        good.write_bytes(self.OLD_TTY_LOGIN)
        script = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))
        resolve = Path.resolve

        def failing(path, *args, **kwargs):
            if path.name == ".bash_profile":
                raise RuntimeError("Symlink loop")
            return resolve(path, *args, **kwargs)

        errors = io.StringIO()
        with patch.dict(os.environ, {**self.env, "SHELL": "/bin/bash", "ZDOTDIR": ""}), \
                patch.object(Path, "resolve", failing), contextlib.redirect_stderr(errors):
            self.assertFalse(script["refresh_login_blocks"]())
        self.assertIn(str(self.home / ".bash_profile"), errors.getvalue())
        self.assertIn(b"kmscon-launch-gui sh -c", good.read_bytes())

    def test_the_login_refresh_warns_about_a_zdotdir_it_cannot_know(self):
        (self.home / ".zshenv").write_text('export ZDOTDIR="$HOME/zsh"\n', encoding="utf-8")
        # An empty ZDOTDIR is not set by this environment: the file that assigns it still counts.
        for shell, zdotdir, warned in (("/bin/zsh", None, True), ("/bin/bash", None, False),
                                       ("/bin/zsh", "", True), ("/bin/zsh", str(self.home / "zsh"), False)):
            with self.subTest(shell=shell, zdotdir=zdotdir):
                self.env["SHELL"] = shell
                self.env.pop("ZDOTDIR", None)
                if zdotdir is not None:
                    self.env["ZDOTDIR"] = zdotdir
                result = self.refresh_login()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual("ZDOTDIR" in result.stderr, warned, result.stderr)

    def test_install_leaves_the_units_to_a_session_target_that_is_not_active_yet(self):
        self.set_sway_session()
        (self.home / "target-inactive").touch()
        # A copy of the project that runs a fake session script: the host may not have sway-systemd.
        self.executable("session.sh", "exit 0\n")
        installer = self.release_source() / "scripts/install.sh"
        installer.write_text(installer.read_text(encoding="utf-8").replace(
            "/usr/libexec/sway-systemd/session.sh", str(self.tools / "session.sh")), encoding="utf-8")
        direct = ["--user restart swayshell-polkit.service", "--user start swayshell.service"]
        for swaymsg_fails in (False, True):
            with self.subTest(swaymsg_fails=swaymsg_fails):
                if swaymsg_fails:
                    self.executable("swaymsg", 'case "$*" in *session.sh*) exit 1 ;; esac\n')
                self.log.unlink(missing_ok=True)
                result = self.run_command(installer)
                self.assertEqual(result.returncode, 0, result.stderr)
                calls = self.log.read_text(encoding="utf-8").splitlines()
                self.assertIn("--user stop swayshell.service swayshell-polkit.service", calls)
                # Without the script running, the installer starts them itself.
                self.assertEqual([call for call in calls if call in direct], direct if swaymsg_fails else [])

    def test_install_with_an_active_session_target_does_not_read_the_session_script_of_the_computer(self):
        self.set_sway_session()
        # The trace of Bash shows every file test, whether or not this computer has the script.
        result = self.run_command(shutil.which("bash", path=os.defpath), "-x", str(ROOT / "scripts/install.sh"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("systemctl --user is-active --quiet sway-session.target", result.stderr)
        self.assertNotIn("-x /usr/libexec/sway-systemd/session.sh ]]", result.stderr)

    def test_an_install_without_a_login_block_leaves_the_profiles_alone(self):
        profile = self.home / ".profile"
        profile.write_bytes(b"# mine\n")
        result = self.install("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(profile.read_bytes(), b"# mine\n")
        self.assertFalse((self.home / ".bash_profile").exists())

    def test_uninstall_restores_bar_after_autostart_block_was_removed(self):
        original = b"# keep this\r\nbar {\r\n    swaybar_command waybar\r\n}"
        self.write_sway_config(original)
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        body = self.sway_config.read_bytes().split(b"# BEGIN swayshell (scripts/install.sh)\n")[0]
        self.assertIn(b"#swayshell-disabled# bar {", body)
        body = body.removesuffix(b"\n")
        self.sway_config.write_bytes(body)

        result = self.install("--uninstall", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.sway_config.read_bytes(), body)

        for _ in range(2):
            result = self.install("--uninstall")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.sway_config.read_bytes(), original)

    def test_a_dangling_legacy_sway_config_does_not_hide_the_one_sway_loads(self):
        legacy = self.home / ".sway/config"
        legacy.parent.mkdir()
        legacy.symlink_to(self.home / "gone")
        original = b"bar {\n    swaybar_command waybar\n}\n"
        self.sway_config.parent.mkdir(parents=True)
        self.sway_config.write_bytes(original)

        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"BEGIN swayshell", self.sway_config.read_bytes())
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.sway_config.read_bytes(), original)
        self.assertTrue(legacy.is_symlink())
        self.assertFalse(legacy.exists())

    def test_install_and_uninstall_preserve_symlinked_sway_config(self):
        sway_config = self.home / ".sway/config"
        sway_config.parent.mkdir()
        dotfile = self.home / "sway dotfile"
        original = b"bar {\n    swaybar_command waybar\n}\n"
        dotfile.write_bytes(original)
        dotfile.chmod(0o640)
        sway_config.symlink_to(dotfile)

        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"BEGIN swayshell", dotfile.read_bytes())
        self.assertIn(b"#swayshell-disabled#     swaybar_command waybar\n", dotfile.read_bytes())
        self.assertFalse(self.sway_config.exists())
        self.assertTrue(sway_config.is_symlink())
        self.assertEqual(sway_config.with_name("config.swayshell.bak").read_bytes(), original)

        dotfile.write_bytes(dotfile.read_bytes() + b"# another edit\n")
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(sway_config.is_symlink())
        self.assertEqual(dotfile.read_bytes(), original + b"# another edit\n")
        self.assertEqual(stat.S_IMODE(dotfile.stat().st_mode), 0o640)

    def test_disables_only_top_level_bar_blocks_and_restores_original_bytes(self):
        leading = (b'# bar { full-line comment }\r\n'
                   b'set $example "bar {"\r\n'
                   b'mode "bar test" {\r\n    bar { example }\r\n}\r\n')
        bar = (b'  bar { # opener\r\n'
               b'    swaybar_command waybar\r\n'
               b'    colors {\r\n'
               b'        # } }\r\n'
               b'        background #112233\r\n'
               b'    }\r\n'
               b'    separator_symbol "\\"} #"\r\n'
               b"    status_command printf '{'\r\n"
               b'} # closer\r\n')
        second_bar = b'bar\r\n\r\n{\r\n    mode dock\r\n}\r\n'
        third_bar = b'bar { }\r\n'
        trailing = b'bar mode hide\r\n# untranslated byte: \xff'
        original = leading + bar + second_bar + third_bar + trailing
        self.write_sway_config(original)

        for _ in range(2):
            result = self.install()
            self.assertEqual(result.returncode, 0, result.stderr)
            installed = self.sway_config.read_bytes()
            body = installed.split(b"# BEGIN swayshell (scripts/install.sh)\n")[0]
            commented = b"".join(b"#swayshell-disabled# " + line
                                 for line in (bar + second_bar + third_bar).splitlines(keepends=True))
            self.assertEqual(body, leading + commented + trailing + b"\n")
            backup = self.sway_config.with_name("config.swayshell.bak")
            self.assertEqual(backup.read_bytes(), original)
            self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)

        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.sway_config.read_bytes(), backup.read_bytes())

    def test_bar_dry_run_preserves_existing_config_and_creates_no_backup(self):
        original = b"bar {\n    swaybar_command waybar\n}"
        self.write_sway_config(original)

        result = self.install("--dry-run")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Se comentarían", result.stdout)
        self.assertEqual(self.sway_config.read_bytes(), original)
        self.assertFalse(self.sway_config.with_name("config.swayshell.bak").exists())
        self.assertFalse(self.log.exists())

    def test_column_zero_comment_with_backslash_does_not_hide_bar_braces(self):
        comment = b"# nota \\\r\n"
        opener = b"bar {\r\n"
        options = b"    swaybar_command waybar\r\n"
        closer = b"}\r\n"
        trailing = b"# keep this"
        disabled = b"#swayshell-disabled# "
        for position, leading, inside in (("before opener", comment, b""),
                                          ("before closer", b"", comment)):
            with self.subTest(position=position):
                original = leading + opener + options + inside + closer + trailing
                self.write_sway_config(original)

                result = self.install()

                self.assertEqual(result.returncode, 0, result.stderr)
                body = self.sway_config.read_bytes().split(b"# BEGIN swayshell (scripts/install.sh)\n")[0]
                expected = leading + disabled + opener + disabled + options
                if inside:
                    expected += disabled + inside
                self.assertEqual(body, expected + disabled + closer + trailing + b"\n")

                result = self.install("--uninstall")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.sway_config.read_bytes(), original)

    def test_incomplete_bar_aborts_before_writing(self):
        original = b"bar {\n    swaybar_command waybar\n"
        self.write_sway_config(original)

        result = self.install()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("el bloque bar de la línea 1 está incompleto", result.stderr)
        self.assertEqual(self.sway_config.read_bytes(), original)
        self.assertFalse(self.sway_config.with_name("config.swayshell.bak").exists())
        self.assertFalse(self.log.exists())

    def test_does_not_follow_a_config_symlink_into_etc_for_installation(self):
        self.sway_config.parent.mkdir(parents=True)
        self.sway_config.symlink_to("/etc", target_is_directory=True)

        result = self.install()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("fuera de HOME", result.stderr)
        self.assertIn("-> /etc", result.stderr)
        self.assertEqual(self.sway_config.readlink(), Path("/etc"))
        self.assertFalse(self.log.exists())

    def test_keep_original_bar_only_adds_autostart(self):
        original = b"bar {\n    swaybar_command waybar\n}\n"
        self.write_sway_config(original)

        result = self.install("--keep-original-bar")

        self.assertEqual(result.returncode, 0, result.stderr)
        body = self.sway_config.read_bytes().split(b"# BEGIN swayshell (scripts/install.sh)\n")[0]
        self.assertEqual(body, original)

    def test_keep_original_bar_restores_previously_disabled_bar(self):
        original = b"# keep this\r\nbar {\r\n    swaybar_command waybar\r\n}"
        self.write_sway_config(original)
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        disabled = self.sway_config.read_bytes()
        self.assertIn(b"#swayshell-disabled# bar {", disabled)

        result = self.install("--keep-original-bar", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.sway_config.read_bytes(), disabled)

        for _ in range(2):
            result = self.install("--keep-original-bar")
            self.assertEqual(result.returncode, 0, result.stderr)
            body = self.sway_config.read_bytes().split(b"# BEGIN swayshell (scripts/install.sh)\n")[0]
            self.assertEqual(body, original + b"\n")

        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.sway_config.read_bytes(), original)

    def test_apply_refreshes_only_managed_client_colors_and_uninstall_restores_config(self):
        original = b"client.focused #010101 #020202 #030303 #040404 #050505"
        self.write_sway_config(original)
        self.config_dir.mkdir(parents=True)
        palette = self.config_dir / "palette.json"
        palette.write_text('{"base": "#203040", "accent": "#123456"}')
        result = self.install("--keep-original-bar")
        self.assertEqual(result.returncode, 0, result.stderr)
        installed = self.sway_config.read_bytes()
        self.assertIn(b"client.focused #123456 #203040", installed)

        palette.write_text('{"base": "#506070", "accent": "#abcdef\\nexec id"}')
        (self.config_dir / "config.json").write_text('{"bar": {"accent": "#665544"}}')
        for _ in range(2):
            result = self.cli("apply")
            self.assertEqual(result.returncode, 0, result.stderr)
            updated = self.sway_config.read_bytes()
            self.assertIn(b"client.focused #665544 #506070", updated)
            self.assertNotIn(b"exec id", updated)
            self.assertEqual(updated.splitlines()[0], original)
            self.assertEqual(updated.count(b"client.focused "), 2)
            self.assertEqual([line for line in installed.splitlines() if not line.startswith(b"client.")],
                             [line for line in updated.splitlines() if not line.startswith(b"client.")])
        palette.write_text('{"accent": "#a1b2c3", "critical": "#aa1122"}')
        (self.config_dir / "config.json").write_text('{"theme": {"source": "swayshell"}, "bar": {"panelMode": "light"}}')
        result = self.cli("apply")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"client.focused #a1b2c3 #f8fafc", self.sway_config.read_bytes())
        self.assertIn(b"client.urgent #aa1122 #f8fafc", self.sway_config.read_bytes())
        (self.config_dir / "config.json").write_text('{"theme": {"source": "builtin"}, "bar": {"panelMode": "light"}}')
        result = self.cli("apply")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"client.focused #1d4ed8 #f8fafc", self.sway_config.read_bytes())
        self.assertIn(b"client.urgent #a01436 #f8fafc", self.sway_config.read_bytes())
        self.assertFalse((self.home / "swaymsg.log").exists())
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.sway_config.read_bytes(), original)
        self.assertTrue(palette.is_file())

    def test_managed_block_has_no_panel_effects_and_removes_the_old_ones(self):
        legacy = (b"exec_always --no-startup-id swaymsg -q 'layer_effects swayshell-panel-glass blur enable'",
                  (b"exec_always --no-startup-id swaymsg -q 'layer_effects swayshell-panel-glass blur enable'"
                   b" && swaymsg -q 'blur_radius 8'"))
        end_marker = b"# END swayshell (scripts/install.sh)"
        for user_config in (b"set $mod Mod4\n", b"blur_radius 4\n"):
            with self.subTest(user_config=user_config):
                self.write_sway_config(user_config)
                self.assertEqual(self.install().returncode, 0)
                installed = self.sway_config.read_bytes()
                self.assertNotIn(b"layer_effects", installed)
                self.assertNotIn(b"blur_radius 8", installed)
                self.assertEqual(installed.count(b"blur_radius 4"), user_config.count(b"blur_radius 4"))
                end = installed.index(end_marker)
                for old in legacy:
                    with self.subTest(old=old):
                        stale = installed[:end] + old + b"\n" + installed[end:]
                        self.sway_config.write_bytes(stale)
                        self.assertEqual(self.cli("apply").returncode, 0)
                        self.assertEqual(self.sway_config.read_bytes(), installed)
                        self.sway_config.write_bytes(stale)
                        self.assertEqual(self.install().returncode, 0)
                        self.assertEqual(self.sway_config.read_bytes(), installed)

    def test_warns_about_direct_bar_execs_and_leaves_them_intact(self):
        original = (b'exec --no-startup-id "/usr/bin/waybar" -l error\n'
                    b'exec_always TEST_MODE=1 /usr/bin/swaybar&\n'
                    b'exec \\\n    eww daemon\n'
                    b'exec_always ags run\n'
                    b'exec echo waybar\n'
                    b'# exec waybar\n')
        self.write_sway_config(original)

        result = self.install()

        self.assertEqual(result.returncode, 0, result.stderr)
        for program in ("waybar", "swaybar", "eww", "ags"):
            self.assertIn(f"lanza {program}", result.stderr)
        self.assertEqual(result.stderr.count("lanza "), 4)
        self.assertIn("línea 1", result.stderr)
        self.assertIn("línea 5", result.stderr)
        self.assertTrue(self.sway_config.read_bytes().startswith(original))

    def test_active_sway_reloads_once_and_warns_about_running_waybar(self):
        self.write_sway_config(b"bar {\n    swaybar_command waybar\n}\n")
        self.set_sway_session()
        (self.home / "waybar-running").touch()
        self.executable("pkill", 'touch "$HOME/pkill-called"\n')
        swaymsg_log = self.home / "swaymsg.log"

        for flags in (("--dry-run",), ("--no-reload",), ()):
            result = self.install(*flags)
            self.assertEqual(result.returncode, 0, result.stderr)
            if "--dry-run" not in flags:
                self.assertIn("Waybar sigue en ejecución", result.stderr)
            if flags == ("--dry-run",):
                self.assertFalse(swaymsg_log.exists())
            elif flags == ("--no-reload",):
                calls = swaymsg_log.read_text().splitlines() if swaymsg_log.exists() else []
                self.assertNotIn("reload", calls)
                self.assertFalse([line for line in calls if "session.sh" in line])
        calls = swaymsg_log.read_text().splitlines()
        self.assertEqual([line for line in calls if line == "reload"], ["reload"])
        session = ("-q exec test ! -x /usr/libexec/sway-systemd/session.sh"
                   " || exec /usr/libexec/sway-systemd/session.sh")
        self.assertEqual([line for line in calls if "session.sh" in line], [session])
        for line in calls:
            self.assertTrue(
                line in {"reload", "-r -t get_version", session} or line.startswith("-q for_window "),
                line,
            )
        self.assertFalse((self.home / "pkill-called").exists())

    def test_a_configuration_sway_rejects_is_never_left_in_place(self):
        self.set_sway_session()
        refuses_the_block = '! grep -qs "BEGIN swayshell" "$3"\n'
        # The empty control file passes: Sway starts, and the file being checked is what is wrong.
        for validator, original in (('[ "$3" = /dev/null ]\n', b"# user settings\n"),
                                    (refuses_the_block, b"# user settings\n"), (refuses_the_block, None)):
            with self.subTest(validator=validator, original=original):
                if original is None:
                    self.sway_config.unlink()
                else:
                    self.write_sway_config(original)
                self.executable("sway", validator)
                result = self.install()
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("tiene errores", result.stderr)
                if original is None:
                    self.assertFalse(self.sway_config.exists())
                else:
                    self.assertEqual(self.sway_config.read_bytes(), original)
                log = self.home / "swaymsg.log"
                self.assertNotIn("reload", log.read_text().splitlines() if log.exists() else [])
                # Checked before writing: nothing else of the installation is left behind either.
                for path in (self.cli_link, self.unit_dir / "swayshell.service",
                             self.config_home / "xdg-desktop-portal/sway-portals.conf",
                             self.config_dir / "keybindings.conf", self.config_dir / "outputs.conf",
                             self.sway_config.with_name("config.swayshell.bak")):
                    self.assertFalse(os.path.lexists(path), path)
                self.assertEqual(list(self.sway_config.parent.glob(".swayshell-check-*")), [])

    def test_a_file_rejected_only_once_written_is_restored_and_reported_as_partial(self):
        self.set_sway_session()
        original = b"# user settings\n"
        self.write_sway_config(original)
        accepts_the_candidate = 'case $3 in */.swayshell-check-*|/dev/null) exit 0 ;; esac\n'
        edited = 'echo "# edited meanwhile" >> "$3"\n'
        for extra, message in (("", "tiene errores"), (edited, "no se pudo restaurar")):
            with self.subTest(message=message):
                self.executable("sway", accepts_the_candidate + extra + 'exit 1\n')
                result = self.install()
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn(message, result.stderr)
                self.assertIn("quedó a medias", result.stderr)
                content = self.sway_config.read_bytes()
                if extra:
                    # The edit made while Sway was checking is kept, not overwritten.
                    self.assertTrue(content.endswith(b"# edited meanwhile\n"), content)
                else:
                    self.assertEqual(content, original)

    def test_a_final_check_that_rejects_does_not_claim_a_failed_reload(self):
        self.set_sway_session()
        self.write_sway_config(b"# user settings\n")
        self.executable("sway", 'if [ "$3" != /dev/null ] && '
                        'grep -qs "start swayshell.service" "$HOME/systemctl.log"; then exit 1; fi\n')
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("tiene errores y no se ha recargado", result.stderr)
        self.assertNotIn("falló swaymsg reload", result.stderr)
        self.assertIn(b"# BEGIN swayshell", self.sway_config.read_bytes())
        self.assertNotIn("reload", (self.home / "swaymsg.log").read_text().splitlines())

    def test_a_sway_that_cannot_start_to_check_does_not_stop_the_installation(self):
        self.set_sway_session()
        self.write_sway_config(b"# user settings\n")
        self.executable("sway", '[ "$1" != --validate ]\n')
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Sway no pudo arrancar", result.stderr)
        self.assertIn(b"# BEGIN swayshell", self.sway_config.read_bytes())
        self.assertIn("reload", (self.home / "swaymsg.log").read_text().splitlines())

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
        # A wiring of the user that does not start the target: the host's sway-systemd cannot pick the verb.
        # It must be kept: without --keep-original-bar the installer disables the system includes.
        self.write_sway_config(self.SESSION_WIRING + b"50-systemd-user.conf\n")
        result = self.install("--keep-original-bar")
        self.assertEqual(result.returncode, 0, result.stderr)
        prefix = "exec --no-startup-id "
        commands = [line.removeprefix(prefix) for line in self.sway_config.read_text().splitlines()
                    if line.startswith(prefix)]
        self.assertEqual(len(commands), 3)
        self.assertTrue(commands[0].startswith("systemctl --user import-environment"))
        self.assertEqual(commands[1], "~/.local/bin/swayshellctl exe-saves-startup")
        self.assertEqual(commands[2], "~/.local/bin/swayshellctl first-steps")
        script = self.home / "autostart"
        # Only the service commands: First steps would wait here for a shell that never answers.
        # The installer writes try-restart where the host has the session file of sway-systemd (that
        # choice has its own test): run the restart variant everywhere.
        start = commands[0].replace(" try-restart ", " restart ")
        script.write_text(f"#!/bin/sh\n{start}\n{commands[1]}\n", encoding="utf-8")
        script.chmod(0o700)
        (self.home / "reset-fails").touch()
        self.env.update(WAYLAND_DISPLAY="wayland-test", SWAYSOCK="/fake/sway.sock")
        self.log.unlink()

        result = self.run_command(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.state_home / "swayshell/exe-saves").exists())
        self.assertEqual(self.log.read_text().splitlines(), [
            "--user import-environment WAYLAND_DISPLAY SWAYSOCK",
            "--user reset-failed swayshell.service",
            "--user restart swayshell.service",
        ])

    @unittest.skipIf(os.getuid() == 0, "root puede escribir pese a los permisos del archivo")
    def test_current_block_reinstalls_without_write_permission_and_uninstall_checks_it(self):
        self.write_sway_config(b"# keep this\n")
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        installed = self.sway_config.read_bytes()
        for path, mode in ((self.sway_config, 0o400), (self.sway_config.parent, 0o500)):
            with self.subTest(path=path):
                previous_mode = path.stat().st_mode
                path.chmod(mode)
                try:
                    for flags in (("--dry-run",), ()):
                        result = self.install(*flags)
                        self.assertEqual(result.returncode, 0, result.stderr)
                    self.log.unlink()
                    for flags in (("--dry-run",), ()):
                        result = self.install("--uninstall", *flags)
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn(str(path), result.stderr)
                        self.assertFalse(self.log.exists())
                    self.assertTrue((self.unit_dir / "swayshell.service").is_file())
                    self.assertEqual(self.sway_config.read_bytes(), installed)
                finally:
                    path.chmod(previous_mode)

    def test_dry_run_never_writes_or_calls_systemctl(self):
        result = self.install("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("próximo inicio de sesión en Sway", result.stdout)

        self.set_sway_session()
        result = self.install("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(self.sway_config), result.stdout)
        self.assertIn(str(self.cli_link), result.stdout)
        self.assertIn("Se importaría el entorno de Sway", result.stdout)
        self.assertFalse(self.config_home.exists())
        self.assertFalse(self.state_home.exists())
        self.assertFalse(self.log.exists())
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.log.unlink()
        config = self.sway_config.read_bytes()
        result = self.install("--uninstall", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(self.sway_config), result.stdout)
        self.assertIn(str(self.home / ".sway/config"), result.stdout)
        self.assertEqual(self.sway_config.read_bytes(), config)
        self.assertTrue(self.cli_link.is_symlink())
        self.assertFalse(self.log.exists())

    def test_key_helper_is_installed_removed_and_preserves_foreign_files(self):
        keys = self.home / ".local/bin/swayshell-keys"
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(keys.is_symlink())
        self.assertEqual(keys.resolve(), ROOT / "scripts/sway-keys.sh")
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(keys.is_symlink())
        keys.write_text("user helper\n")
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(str(keys), result.stderr)
        self.assertEqual(keys.read_text(), "user helper\n")
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(keys.read_text(), "user helper\n")

    def test_reinstall_with_missing_command_links_does_not_warn(self):
        keys = self.home / ".local/bin/swayshell-keys"
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.cli_link.unlink()
        keys.unlink()
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.said("cli.keys_link_unusable", result.stderr, path=keys), result.stderr)
        self.assertTrue(self.cli_link.is_symlink())
        self.assertEqual(keys.resolve(), ROOT / "scripts/sway-keys.sh")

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
        runtime = json.loads(self.state_path.read_bytes())
        self.assertEqual(runtime["bar"]["height"], 34)

        runtime["bar"]["look"] = "other"
        self.state_path.write_text(json.dumps(runtime), encoding="utf-8")
        result = self.cli("apply", "--if-missing")
        self.assertEqual(result.returncode, 0, result.stderr)
        bar = json.loads(self.state_path.read_bytes())["bar"]
        self.assertEqual((bar["look"], bar["height"]), ("swayshell", 34))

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

        with (patch.dict(publish.__globals__, revision=lambda *_: "old",
                         wait_for_revision=interrupt, restore=restore),
              self.assertRaisesRegex(cli["ConfigError"], "interrumpida")):
            publish(self.state_path, {}, config, {"version": 1}, None)
        self.assertEqual(config.read_bytes(), b"{}\n")
        self.assertEqual(self.state_path.read_bytes(), b'{"revision": "old"}\n')
        self.assertIs(signal.getsignal(signal.SIGINT), old_handler)

    @staticmethod
    def package_maps():
        text = (ROOT / "scripts/install.sh").read_text(encoding="utf-8")
        bodies = [body for body in re.findall(r"packages=\((.*?)\)\n", text, re.DOTALL) if body]
        return [dict(re.findall(r"\[([\w-]+)\]=([\w+.-]+)", body)) for body in bodies]

    # Maintainer tools that never run on the user's session, so they need no package on the installer maps.
    DEVELOPMENT_ONLY = frozenset(("scripts/bundle-icons.py",))

    @classmethod
    def used_executables(cls):
        found = set()
        absolute = re.compile(r"[\"'](?:/usr)?/s?bin/([A-Za-z0-9_.+-]+)[\"']")
        named = re.compile(r"\b(?:which|executable)\(\"([a-z][a-z0-9_.+-]+)\"")
        for directory in ("shell", "lib", "bin", "scripts"):
            for path in (ROOT / directory).rglob("*"):
                if not path.is_file() or path.suffix in {".pyc", ".svg", ".png", ".json"}:
                    continue
                if path.relative_to(ROOT).as_posix() in cls.DEVELOPMENT_ONLY:
                    continue
                try:
                    text = path.read_text(encoding="utf-8")
                except UnicodeDecodeError:
                    continue
                found.update(absolute.findall(text))
                found.update(named.findall(text))
        return found

    def test_every_executable_used_by_the_shell_has_a_package_on_both_distributions(self):
        maps = self.package_maps()
        self.assertEqual(len(maps), 2)
        used = self.used_executables()
        self.assertIn("qrencode", used)
        self.assertIn("wl-copy", used)
        for name in sorted(used - BASE_SYSTEM - CATALOG_MANAGED - FLATHUB_BROWSERS.keys()):
            key = PACKAGE_KEY.get(name, name)
            # The first map is Fedora's.
            for package_map in maps[1:] if name in ARCH_ONLY_BROWSERS else maps:
                with self.subTest(executable=name):
                    self.assertIn(key, package_map, "no package for " + name)

    def test_browsers_without_a_package_come_from_flathub(self):
        catalog = runpy.run_path(str(ROOT / "shell/modules/startmenu/maintenance.py"))
        for name, key in FLATHUB_BROWSERS.items():
            with self.subTest(executable=name):
                paths, *packages = catalog["BROWSER_TOOLS"][key]
                self.assertIn("/usr/bin/" + name, paths)
                self.assertEqual(packages, [(), ()])
                self.assertIn(key, catalog["TOOL_FALLBACK_FLATPAKS"])

    def test_browsers_packaged_by_arch_only_come_from_flathub_on_fedora(self):
        catalog = runpy.run_path(str(ROOT / "shell/modules/startmenu/maintenance.py"))
        fedora_map, arch_map = self.package_maps()
        for name, (key, package) in ARCH_ONLY_BROWSERS.items():
            with self.subTest(executable=name):
                paths, *packages = catalog["BROWSER_TOOLS"][key]
                self.assertIn("/usr/bin/" + name, paths)
                self.assertEqual(packages, [(), (package,)])
                self.assertIn(key, catalog["TOOL_FALLBACK_FLATPAKS"])
                self.assertEqual(arch_map.get(name), package)
                self.assertNotIn(name, fedora_map)

    def test_file_operation_tools_have_correct_packages_on_both_distributions(self):
        maps = self.package_maps()
        self.assertEqual(len(maps), 2)
        expected = {"rm": "coreutils", "install": "coreutils", "sudo": "sudo"}
        for distribution, package_map in zip(("Fedora", "Arch"), maps):
            for tool, package in expected.items():
                with self.subTest(distribution=distribution, tool=tool):
                    self.assertEqual(package_map.get(tool), package)

    def test_ss_comes_from_iproute_on_fedora_and_iproute2_on_arch(self):
        fedora, arch = self.package_maps()
        self.assertEqual(fedora.get("ss"), "iproute")
        self.assertEqual(arch.get("ss"), "iproute2")

    def test_disk_tools_have_correct_packages_on_both_distributions(self):
        expected = {"cp": "coreutils", "mkdir": "coreutils", "mv": "coreutils", "rmdir": "coreutils",
                    "findmnt": "util-linux", "lsblk": "util-linux", "mount": "util-linux",
                    "udisksctl": "udisks2", "xdg-open": "xdg-utils", "pkexec": "polkit", "ntfs-3g": "ntfs-3g"}
        for package_map in self.package_maps():
            for tool, package in expected.items():
                with self.subTest(tool=tool, package=package):
                    self.assertEqual(package_map.get(tool), package)

    def test_start_menu_dependencies_have_their_package_on_both_distributions(self):
        fedora, arch = self.package_maps()
        for key, names in (("python3", ("python3", "python")),
                           ("python3-gobject-base", ("python3-gobject-base", "python-gobject")),
                           ("glib2", ("glib2", "glib2")),
                           ("bluez", ("bluez", "bluez")),
                           ("bluez-utils", ("bluez", "bluez-utils"))):
            with self.subTest(package=key):
                self.assertEqual((fedora.get(key), arch.get(key)), names)

    def test_desktop_and_thunar_packages_have_the_same_name_on_both_distributions(self):
        expected = {"tumbler": "tumbler", "papirus": "papirus-icon-theme",
                    "thunar-archive-plugin": "thunar-archive-plugin",
                    "file-roller": "file-roller", "gvfs-smb": "gvfs-smb"}
        for package_map in self.package_maps():
            for key, package in expected.items():
                with self.subTest(package=key):
                    self.assertEqual(package_map.get(key), package)

    def test_missing_shell_tools_are_listed_without_a_command_in_dry_run(self):
        for name in ("bash", "python3", "dirname"):
            (self.tools / name).symlink_to(shutil.which(name))
        self.env["PATH"] = str(self.tools)
        self.executable("git", "exit 0\n")
        self.write_sway_config(b"set $mod Mod4\n")
        result = self.install("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        for name in ("qrencode + wl-clipboard", "NetworkManager + curl + iputils", "pciutils",
                     "fwupd", "power-profiles-daemon", "brightnessctl + ddcutil", "polkit + udev"):
            self.assertIn(f"  - {name}.", result.stderr)
        self.assertNotIn("Comando de instalación", result.stderr)
        self.assertNotIn("[S/n]", result.stderr)
        self.assertFalse(self.log.exists())
        self.assertFalse(self.cli_link.exists())
