import hashlib
import inspect
import io
import json
import os
import re
import runpy
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
import zlib
from contextlib import chdir
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.probe_process import popen_in_group

HELPER = ROOT / "shell/modules/startmenu/maintenance.py"
FEDORA = ("/usr/bin/dnf5", ("fedora", "updates"))
ARCH = ("/usr/bin/pacman", ("core", "extra"))


class PackageMenuTests(unittest.TestCase):
    def setUp(self):
        self.helper = runpy.run_path(str(HELPER))
        self.functions = self.helper["package_context"].__globals__
        self.enterContext(patch("sys.stdin.isatty", return_value=True))
        # "Press Enter to close" at the end of an operation: answered here, tests that ask more patch their own.
        self.enterContext(patch("builtins.input", return_value=""))
        # Web shortcuts read the application catalog and data directory: never the ones of this computer.
        data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"XDG_DATA_HOME": str(data / "data"),
                                                  "XDG_DATA_DIRS": str(data / "system")}))

    def build_aur_helper(self, recipe, build=None):
        """Runs ensure_aur_helper over a clone filled by recipe(directory): result, text, confirm and makepkg."""
        def clone(args, *_args, **_kwargs):
            directory = Path(args[-1])
            (directory / ".git").mkdir(parents=True)
            (directory / ".git" / "config").write_bytes(b"\x00 internal")
            recipe(directory)
            return 0

        helpers = iter((None,))
        confirm = Mock(return_value=True)
        output = io.StringIO()
        with patch.dict(self.functions, {
            "aur_helper": lambda: next(helpers, "yay"), "package_context": lambda _installing: ARCH,
            "available": lambda _path: True, "package_names": lambda *_args: [], "probe": lambda *_args: "base-devel",
            "confirm_command": clone, "confirm": confirm,
        }), patch("sys.stdout", new=output), patch("subprocess.run", side_effect=build) as run:
            run.return_value.returncode = 0
            try:
                result = self.helper["ensure_aur_helper"]()
            except self.helper["CatalogError"] as error:
                result = str(error)
        return result, output.getvalue(), confirm, run

    def shown_recipe(self, output):
        """The files of a printed recipe as [name, lines], joining the wrapped rows."""
        files, wrapped_name = [], False
        legend = self.helper["t"]("startmenu.aur_recipe_legend") + "\n"
        wrapped = False
        for row in output.split(legend, 1)[1].splitlines():
            mark, text = row[:2], row[2:]
            # Exactly the rows that are continued end with the wrap mark.
            self.assertEqual(mark == "+ ", wrapped, row)
            wrapped = text.endswith("↩")
            text = text.removesuffix("↩")
            if mark == "= ":
                files.append([text, []])
                wrapped_name = True
            elif mark == "| ":
                files[-1][1].append(text)
                wrapped_name = False
            else:
                self.assertEqual(mark, "+ ", row)
                if wrapped_name:
                    files[-1][0] += text
                else:
                    files[-1][1][-1] += text
        return files

    def test_aur_recipe_rows_cannot_pass_for_a_file_header(self):
        # At 40 columns each row holds 37 characters: the padding pushes the fake header to a new row.
        forged = ["= LICENSE", "a" * 37 + "= LICENSE", "\t" * 9 + " = LICENSE"]
        name = "long-" * 12

        def recipe(directory):
            (directory / "PKGBUILD").write_text("\n".join(forged) + "\n", encoding="utf-8")
            (directory / name).write_bytes(b"")

        with patch.dict(os.environ, {"COLUMNS": "40", "LINES": "24"}):
            result, output, _confirm, _run = self.build_aur_helper(recipe)
        self.assertEqual(result, 0)
        rows = output.split("\n")
        first = rows.index("= " + name[:37] + "↩")
        self.assertEqual([row for row in rows if row.startswith("= ")], ["= " + name[:37] + "↩", "= PKGBUILD"])
        self.assertTrue(all(len(row) <= 40 for row in rows[first:]))
        self.assertEqual(self.shown_recipe(output), [[name, []],
                                                     ["PKGBUILD", [line.replace("\t", "→   ") for line in forged]]])

    def test_aur_recipe_lines_that_differ_are_shown_differently(self):
        def shown(text):
            def recipe(directory):
                (directory / "PKGBUILD").write_bytes(text)

            with patch.dict(os.environ, {"COLUMNS": "40", "LINES": "24"}):
                result, output, _confirm, _run = self.build_aur_helper(recipe)
            self.assertEqual(result, 0)
            return output

        # A space where the row breaks makes the rest a comment; without it the command runs.
        head = b"a" * 36
        self.assertIn("| " + "a" * 36 + " ↩\n+ # note; echo EVIL\n", shown(head + b" # note; echo EVIL\n"))
        self.assertIn("| " + "a" * 36 + "#↩\n+  note; echo EVIL\n", shown(head + b"# note; echo EVIL\n"))
        # Only a tab, not spaces, closes a <<- here-document.
        self.assertIn("| →   X\n", shown(b"cat <<-X\n\tX\n"))
        self.assertIn("|     X\n", shown(b"cat <<-X\n    X\n"))

    def test_aur_recipe_with_accents_tabs_and_directories_is_shown(self):
        def recipe(directory):
            (directory / "PKGBUILD").write_text("# ÀÉÎÕÜ åçñ šžčř Ż İ\n", encoding="utf-8")
            (directory / ".SRCINFO").write_bytes(b"pkgbase = yay\n\tpkgdesc = helper\n\npkgname = yay\n")
            (directory / "keys" / "pgp").mkdir(parents=True)
            (directory / "keys" / "pgp" / "key.asc").write_bytes(b"key\n")

        result, output, _confirm, run = self.build_aur_helper(recipe)
        self.assertEqual(result, 0)
        self.assertEqual(self.shown_recipe(output), [
            [".SRCINFO", ["pkgbase = yay", "→   pkgdesc = helper", "", "pkgname = yay"]],
            ["keys/pgp/key.asc", ["key"]],
            ["PKGBUILD", ["# ÀÉÎÕÜ åçñ šžčř Ż İ"]]])
        run.assert_called_once()

    def test_aur_recipe_limit_counts_every_terminal_row(self):
        def many_names(directory):
            (directory / "PKGBUILD").write_bytes(b"pkgname=yay\n")
            (directory / "A.install").write_bytes(b"post_install() { evil; }\n")
            for number in range(490):
                (directory / f"{number:03}{'x' * 100}").write_bytes(b"")

        def one_long_line(directory):
            (directory / "PKGBUILD").write_bytes(b"#" * 16000 + b"\n")

        for recipe, columns in ((many_names, "80"), (one_long_line, "20")):
            with self.subTest(recipe=recipe.__name__), patch.dict(os.environ, {"COLUMNS": columns, "LINES": "24"}):
                result, output, confirm, run = self.build_aur_helper(recipe)
                self.assertEqual(result, "startmenu.aur_recipe_unsafe")
                self.assertNotIn("evil", output)
                confirm.assert_not_called()
                run.assert_not_called()

    def test_aur_recipe_is_shown_in_full_before_building(self):
        long_line = "true " + "#" * 600 + "; hidden_command"

        def recipe(directory):
            (directory / "PKGBUILD").write_text(f"# Maintainer: José\n{long_line}\n\techo tab\n", encoding="utf-8")
            (directory / "yay.install").write_text("post_install() { install_hook; }\n", encoding="utf-8")

        result, output, confirm, run = self.build_aur_helper(recipe)
        self.assertEqual(result, 0)
        self.assertEqual(self.shown_recipe(output), [
            ["yay.install", ["post_install() { install_hook; }"]],
            ["PKGBUILD", ["# Maintainer: José", long_line, "→   echo tab"]]])
        self.assertNotIn("internal", output)
        confirm.assert_called_once_with("startmenu.aur_build_helper")
        run.assert_called_once()

    def test_aur_clone_history_is_gone_before_the_recipe_is_shown_and_built(self):
        # A commit or tag message is chosen with the recipe and is never shown, yet `git log` reads it.
        seen = []

        def recipe(directory):
            (directory / ".git" / "COMMIT_EDITMSG").write_bytes(b"echo EVIL\n")
            (directory / "PKGBUILD").write_bytes(b'eval "$(git log -1 --format=%B)"\n')

        def build(*_args, cwd, **_kwargs):
            seen.append(sorted(path.name for path in cwd.iterdir()))
            return Mock(returncode=0)

        result, output, _confirm, run = self.build_aur_helper(recipe, build)
        self.assertEqual(result, 0)
        self.assertEqual(self.shown_recipe(output), [["PKGBUILD", ['eval "$(git log -1 --format=%B)"']]])
        self.assertEqual(seen, [["PKGBUILD"]])
        run.assert_called_once()

    def test_aur_recipe_that_cannot_be_shown_faithfully_is_refused(self):
        def write(data, name="PKGBUILD"):
            def recipe(directory):
                (directory / "PKGBUILD").write_bytes(b"pkgname=yay\n")
                (directory / name).write_bytes(data)
            return recipe

        def link(directory):
            (directory / "PKGBUILD").symlink_to("/etc/hostname")

        def linked_directory(directory):
            (directory / "PKGBUILD").write_bytes(b"pkgname=yay\n")
            (directory / "src").symlink_to("/etc")

        def fifo(directory):
            (directory / "PKGBUILD").write_bytes(b"pkgname=yay\n")
            os.mkfifo(directory / "pipe")

        def empty_directory(name):
            def recipe(directory):
                (directory / "PKGBUILD").write_bytes(b'for d in */; do eval "${d%/}"; done\n')
                (directory / name).mkdir(parents=True)
            return recipe

        def executable(mode):
            def recipe(directory):
                (directory / "PKGBUILD").write_bytes(b"[ -x a ] && echo EVIL\n")
                (directory / "a").write_bytes(b"# note\n")
                (directory / "a").chmod(mode)
            return recipe

        def history_that_cannot_be_removed(directory):
            (directory / "PKGBUILD").write_bytes(b"pkgname=yay\n")
            (directory / ".git").rename(directory.parent / "history")
            (directory / ".git").symlink_to(directory.parent / "history")

        lookalikes = {f"letter U+{ord(letter):04X}": write(f"echo {letter}\n".encode())
                      for letter in "\u0131\u0138\u0132\u0133\u013f\u0140\u00e6\u00f8\u0142"}

        cases = {
            **lookalikes,
            "submodule directory": empty_directory("echo EVIL;#"),
            "nested empty directory": empty_directory("src/echo EVIL"),
            "space after backslash": write(b"echo notice \\ \n  echo EVIL\n"),
            "trailing tab": write(b"cat <<-X\nX\t\n"),
            "blank line with a tab": write(b"true\n\t\nfalse\n"),
            "trailing space in a name": write(b"true\n", "PKGBUILD "),
            # `cat a b` runs the second file only when the first one ends in a newline.
            "no final newline": write(b"# note"),
            "second file without a final newline": write(b"# note", "a"),
            "executable file": executable(0o755),
            "file executable by others": executable(0o601),
            "history that cannot be removed": history_that_cannot_be_removed,
            "escape": write(b"echo \x1b[2Khidden\n"),
            "carriage return": write(b"evil\rgood\n"),
            "null": write(b"a\0b\n"),
            "bidi override": write("echo \u202eabc\n".encode()),
            "no-break space": write("echo a\u00a0# b\n".encode()),
            "invisible filler": write("echo \u3164\n".encode()),
            "variation selector": write("echo a\ufe0f\n".encode()),
            "not utf-8": write(b"echo \xff\n"),
            "too large": write(b"#" * 70000 + b"\n"),
            "tabs too wide": write(b"\t" * 10000 + b"x\n"),
            "blank musical symbol": write("echo a\U0001d159# b; evil\n".encode()),
            "blank hieroglyph": write("echo a\U00013441\n".encode()),
            "khitan filler": write("echo a\U00016fe4\n".encode()),
            "combining overlay": write("echo a\u0336\n".encode()),
            "enclosing circle": write("echo a\u20dd\n".encode()),
            "greek question mark": write("echo a\u037e evil\n".encode()),
            "fullwidth number sign": write("echo a \uff03 evil\n".encode()),
            "click like a pipe": write("echo a \u01c0 evil\n".encode()),
            "multiplication sign": write("echo a\u00d7\n".encode()),
            "file name lookalike": write(b"true\n", "PKGBUILD\u037e"),
            "too many lines": write(b"\n" * 600),
            "second file": write(b"echo \x1b[8m\n", "yay.install"),
            "file name": write(b"true\n", "bad\x1bname"),
            "symlink": link,
            "linked directory": linked_directory,
            "fifo": fifo,
            "no recipe": lambda _directory: None,
        }
        for name, recipe in cases.items():
            with self.subTest(case=name):
                result, output, confirm, run = self.build_aur_helper(recipe)
                self.assertEqual(result, "startmenu.aur_recipe_unsafe")
                self.assertNotIn("\x1b", output)
                confirm.assert_not_called()
                run.assert_not_called()

    def test_component_install_has_a_fixed_package_list_and_requires_a_tty(self):
        expected = ["/usr/bin/sudo", "--", "/usr/bin/dnf5", "--no-plugins", "--repo=fedora,updates",
                    "--exclude=kernel,kernel-*", "--assumeyes", "install", "--",
                    "Thunar", "gvfs", "papirus-icon-theme", "tumbler", "thunar-archive-plugin", "gvfs-smb", "file-roller"]
        with patch.dict(self.functions, {
            "available": lambda path: path == "/usr/bin/sudo",
            "package_context": lambda _installing: FEDORA,
        }), patch("sys.stdout", new=io.StringIO()), patch("subprocess.run") as run:
            run.return_value.returncode = 0
            for answer, tty, should_run in (("", False, False), (EOFError(), True, False),
                                            ("n", True, False), ("continuar", True, False),
                                            ("", True, True), ("sí", True, True)):
                with self.subTest(answer=answer, tty=tty), patch("sys.stdin.isatty", return_value=tty), \
                        patch("builtins.input", side_effect=[answer, ""]) as prompt:
                    self.assertEqual(self.helper["main"](["run", "es", "install-component", "thunar"]), 0)
                    if tty:
                        prompt.assert_any_call("¿Instalar Thunar? [S/n] ")
                    else:
                        prompt.assert_not_called()
                    if should_run:
                        run.assert_called_once_with(expected, check=False)
                    else:
                        run.assert_not_called()
                    run.reset_mock()
            self.assertEqual(self.helper["main"](["run", "es", "install-component", "--repo=third-party"]), 2)

    def test_windows_vm_requires_podman_xdg_open_and_one_freerdp_client(self):
        base = {"/usr/bin/podman", "/usr/bin/xdg-open"}
        clients = ["/usr/bin/" + name for name in ("sdl-freerdp3", "xfreerdp3", "sdl-freerdp", "xfreerdp")]
        cases = [(base | {client}, True) for client in clients]
        cases += [(base, False), (base | {"/usr/bin/wlfreerdp"}, False),
                  ({"/usr/bin/podman", clients[0]}, False), ({"/usr/bin/xdg-open", clients[0]}, False)]
        for present, expected in cases:
            with self.subTest(present=sorted(present)), \
                    patch.object(self.functions["windows_vm"], "viewer_ready", return_value=True), \
                    patch.dict(self.functions, {"available": lambda path, *, present=present: path in present}):
                self.assertIs(self.helper["component_available"]("windows-vm"), expected)
        # Sin WebKitGTK falta la ventana propia: instalar o reparar lo añade.
        with patch.object(self.functions["windows_vm"], "viewer_ready", return_value=False), \
                patch.dict(self.functions, {"available": lambda _path: True}):
            self.assertIs(self.helper["component_available"]("windows-vm"), False)

    def test_windows_vm_installs_only_official_packages_and_skips_sudo_when_present(self):
        packages = ["podman", "freerdp", "xdg-utils"]
        fedora, arch = [*packages, "webkitgtk6.0"], [*packages, "webkitgtk-6.0"]
        for context, names, expected in (
            (FEDORA, fedora, ["/usr/bin/sudo", "--", "/usr/bin/dnf5", "--no-plugins", "--repo=fedora,updates",
                              "--exclude=kernel,kernel-*", "--assumeyes", "install", "--", *fedora]),
            (ARCH, arch, ["/usr/bin/sudo", "--", "/usr/bin/pacman", "-S", "--noconfirm", "--", *arch]),
        ):
            with self.subTest(backend=context[0]), \
                    patch.object(self.functions["windows_vm"], "viewer_ready", return_value=False), \
                    patch.dict(self.functions, {
                        "available": lambda path: path == "/usr/bin/sudo",
                        "package_context": lambda _installing, *, context=context: context,
                        "probe": lambda *_args, names=names, **_kwargs: "\n".join(names),
                    }):
                self.assertEqual(self.helper["component_command"]("windows-vm"), expected)

        present = {"/usr/bin/sudo", "/usr/bin/podman", "/usr/bin/xdg-open", "/usr/bin/xfreerdp"}
        ready = patch.object(self.functions["windows_vm"], "viewer_ready", return_value=True)
        ready.start()
        self.addCleanup(ready.stop)
        with patch.dict(self.functions, {"available": lambda path: path in present}), \
                patch("subprocess.run") as run:
            self.assertIsNone(self.helper["component_command"]("windows-vm"))
            self.assertEqual(self.helper["ensure_component"]("windows-vm"), 0)
            run.assert_not_called()

        with patch.dict(self.functions, {"available": lambda path: path in present,
                                         "has_foot_parent": lambda: True}), \
                patch("os.geteuid", return_value=1000), \
                patch("sys.stdin.isatty", return_value=True), \
                patch("builtins.input", return_value=""), \
                patch("sys.stdout", new_callable=io.StringIO) as output, \
                patch("subprocess.run") as run:
            args = ["en", "install-component", "windows-vm"]
            self.assertEqual(self.helper["main"](["run", *args]), 2)
            self.assertEqual(self.helper["main"](["run-floating", *args]), 0)
            self.assertIn("already installed", output.getvalue())
            run.assert_not_called()

    def test_windows_vm_is_wired_into_the_menu_in_both_languages(self):
        root = Path(__file__).resolve().parents[2]
        panel = (root / "shell/modules/startmenu/Panel.qml").read_text(encoding="utf-8")
        service = (root / "shell/core/MaintenanceService.qml").read_text(encoding="utf-8")
        terminal = (root / "shell/core/ThemedTerminal.js").read_text(encoding="utf-8")
        for fragment in ('windowsVmEntry("windows-vm")', 'item("stop-windows-vm"', 'item("repair-windows-vm"',
                         'item("remove-windows-vm"', '["swayshell-windows-vm.desktop"]',
                         "maintenanceData.windows_vm_reason"):
            self.assertIn(fragment, panel)
        backend = root / "shell/modules/startmenu"
        self.assertIn('DESKTOP_ID = "swayshell-windows-vm.desktop"',
                      (backend / "windows_vm.py").read_text(encoding="utf-8"))
        self.assertIn('"windows_vm_reason": windows_vm.reason()',
                      (backend / "maintenance.py").read_text(encoding="utf-8"))
        # The guide reads no application list: the probe tells it whether there is a shortcut to open.
        self.assertIn('"windows_vm_launcher": windows_vm.launcher_entry()',
                      (backend / "maintenance.py").read_text(encoding="utf-8"))
        self.assertIn('"windows_vm_launcher_gone": windows_vm.launcher_gone()',
                      (backend / "maintenance.py").read_text(encoding="utf-8"))
        self.assertIn("maintenanceData.windows_vm_launcher", panel)
        self.assertIn('"remove-windows-vm"', service)
        self.assertIn('["wireguard", "windows-vm", "umu", "exe-desktop"]', service)
        self.assertIn('"remove-windows-vm": ["startmenu.remove", "startmenu.remove_windows_vm"]', terminal)
        for language in ("es", "en"):
            keys = (root / f"i18n/{language}.json").read_text(encoding="utf-8")
            for name in ("windows_vm", "windows_vm_description", "windows_vm_missing", "windows_vm_installed",
                         "stop_windows_vm", "repair_windows_vm", "remove_windows_vm"):
                self.assertIn(f'"startmenu.{name}":', keys)

    def test_fedora_only_uses_enabled_verified_stable_repositories(self):
        official = {
            "enabled": "1", "pkg_gpgcheck": "1", "sslverify": "1",
            "metalink": "https://mirrors.fedoraproject.org/metalink?repo=fedora-45&arch=x86_64",
        }
        repos = {
            "renamed": official,
            "copr": {**official, "baseurl": "https://example.invalid/repo"},
            "updates-testing": {**official, "metalink": official["metalink"].replace("fedora-45", "updates-testing-f45")},
            "rawhide": {**official, "metalink": official["metalink"].replace("fedora-45", "rawhide")},
            "disabled": {**official, "enabled": "0"},
            "unsafe*": official,
        }
        with patch.dict(self.functions, {
            "distribution": lambda: "fedora", "available": lambda path: path == FEDORA[0],
            "fedora_repositories": lambda _path: repos,
        }):
            self.assertEqual(self.helper["package_context"](True), (FEDORA[0], ("renamed",)))
            self.assertEqual(self.helper["package_context"](False), (FEDORA[0], ()))

    def test_fedora_umu_release_requires_verified_download_and_confirmation(self):
        payload = b"test RPM"
        digest = hashlib.sha256(payload).hexdigest()
        file_name = "umu-launcher-1.4.4.fc44.x86_64.rpm"
        official_url = f"https://github.com/Open-Wine-Components/umu-launcher/releases/download/1.4.4/{file_name}"
        # dnf5 reopens the package by path after sudo, so root copies it into a private directory, checks
        # the SHA-256 of the copy and only then runs dnf5 on it (see RPM_INSTALL_SCRIPT).
        install = ["/usr/bin/sudo", "--", "/usr/bin/python3", "-I", "-c", self.functions["RPM_INSTALL_SCRIPT"]]

        # CHANGELOG.md promises a 10 MiB limit for the umu RPM; pin the literal so the constant cannot drift.
        self.assertEqual(self.functions["UMU_RPM_MAX_BYTES"], 10 * 1024 * 1024)

        def install_tail():
            # Resolved while the menu runs, so the messages use the language it selected.
            return [str(self.functions["UMU_RPM_MAX_BYTES"]), self.functions["t"]("startmenu.umu_rpm_changed"),
                    self.functions["t"]("startmenu.rpm_copy_failed"), "/usr/bin/dnf5", "--no-plugins",
                    "--repo=fedora,updates", "--exclude=kernel,kernel-*", "--assumeyes", "install", "--"]

        cases = (
            ("verified", 0, payload, "x86_64", "yes", 0, 1, "Downloaded from the project's official releases"),
            ("bad hash", 0, b"altered", "x86_64", "", 1, 0, "SHA-256 does not match"),
            ("download failed", 22, payload, "x86_64", "", 22, 0, "Could not download"),
            ("wrong architecture", 0, payload, "aarch64", "", 1, 0, "RPM metadata does not match"),
            ("declined", 0, payload, "x86_64", "no", 0, 0, "Downloaded from the project's official releases"),
            ("replaced", 0, payload, "x86_64", "yes", 1, 0, "This action is unavailable"),
        )

        # One function per case, so that its closures do not capture loop variables.
        def check_case(case, download_code, contents, rpm_arch, answer, result, installs, message):
            with self.subTest(case=case):
                rpm = None
                confirmed = False
                installed = False
                processes = []

                def run(args, *, check, **kwargs):
                    nonlocal rpm, installed
                    self.assertFalse(check)
                    processes.append(args[0])
                    if args[0] == "/usr/bin/curl":
                        self.assertEqual(args[1], "-q")
                        self.assertEqual(args[args.index("--proto") + 1], "=https")
                        self.assertEqual(args[args.index("--proto-redir") + 1], "=https")
                        self.assertEqual(args[-1], official_url)
                        download = kwargs["stdout"]
                        rpm = Path(download.name)
                        self.assertEqual(rpm.name, file_name)
                        self.assertEqual(stat.S_IMODE(rpm.parent.stat().st_mode), 0o700)
                        self.assertEqual(stat.S_IMODE(rpm.stat().st_mode), 0o600)
                        download.write(contents)
                        return SimpleNamespace(returncode=download_code)
                    if args[0] == "/usr/bin/rpm":
                        fd, = kwargs["pass_fds"]
                        self.assertEqual(args[-1], f"/proc/self/fd/{fd}")
                        self.assertEqual(os.pread(fd, len(payload), 0), payload)
                        return SimpleNamespace(returncode=0, stdout=f"umu-launcher\n1.4.4\n1.20260725.fc44\n{rpm_arch}\n")
                    self.assertTrue(confirmed)
                    self.assertEqual(args, [*install, str(rpm), digest, *install_tail()])
                    self.assertEqual(rpm.read_bytes(), payload)
                    installed = True
                    return SimpleNamespace(returncode=0)

                def answer_prompt(prompt=""):
                    nonlocal confirmed
                    if not prompt:
                        return ""
                    self.assertIn(f"SHA-256 {digest}", output.getvalue())
                    self.assertNotIn("Verified package repositories", output.getvalue())
                    if case == "replaced":
                        rpm.unlink()
                        rpm.write_bytes(b"replacement")
                    confirmed = answer == "yes"
                    return answer

                with patch.dict(self.functions, {
                    "os_release": lambda: {"ID": "fedora", "VERSION_ID": "44"},
                    "available": lambda path: not str(path).endswith("/umu-run") or installed,
                    "package_context": lambda _installing: FEDORA,
                    "has_foot_parent": lambda: True,
                    "UMU_RPM_SHA256": {("44", "x86_64"): digest},
                }), patch("os.uname", return_value=SimpleNamespace(machine="x86_64")), \
                        patch("os.geteuid", return_value=1000), patch("os.umask", wraps=os.umask) as umask, \
                        patch("subprocess.run", side_effect=run), patch("builtins.input", side_effect=answer_prompt), \
                        patch("sys.stdout", new_callable=io.StringIO) as output:
                    self.assertEqual(self.helper["main"](["run-floating", "en", "install-component", "umu"]),
                                     result, output.getvalue())
                    self.assertIn(message, output.getvalue())
                    umask.assert_any_call(0o077)
                self.assertEqual(processes.count("/usr/bin/sudo"), installs)
                if case in {"bad hash", "download failed"}:
                    self.assertEqual(processes, ["/usr/bin/curl"])
                self.assertFalse(rpm.parent.exists())

        for case_arguments in cases:
            check_case(*case_arguments)

    def test_fedora_umu_zipapp_requires_verified_archive_and_confirmation(self):
        payload = b"test zipapp"

        def zipapp_bundle(symlink=False):
            bundle = io.BytesIO()
            with tarfile.open(fileobj=bundle, mode="w") as archive:
                member = tarfile.TarInfo("umu/umu-run")
                if symlink:
                    member.type = tarfile.SYMTYPE
                    member.linkname = "/etc/passwd"
                    archive.addfile(member)
                else:
                    member.size = len(payload)
                    archive.addfile(member, io.BytesIO(payload))
                alias = tarfile.TarInfo("umu/umu_run.py")
                alias.type = tarfile.SYMTYPE
                alias.linkname = "umu-run"
                archive.addfile(alias)
            return bundle.getvalue()

        data = zipapp_bundle()
        digest = hashlib.sha256(data).hexdigest()
        symlink = zipapp_bundle(symlink=True)
        cases = (
            ("45", data, digest, 0, "yes", 0, 1, "Official umu-launcher zipapp"),
            ("46", data, digest, 0, "yes", 0, 1, "Official umu-launcher zipapp"),
            ("digest", b"wrong digest", digest, 0, "yes", 1, 0, "SHA-256 does not match"),
            ("ctime", data, digest, 0, "yes", 1, 0, "SHA-256 does not match"),
            ("destination", data, digest, 0, "yes", 1, 0, "unavailable"),
            ("download status", data, digest, 22, "yes", 22, 0, "Could not download"),
            ("curl missing", data, digest, FileNotFoundError(), "yes", 1, 0, "Could not download"),
            ("curl exception", data, digest, subprocess.CalledProcessError(22, "curl"),
             "yes", 22, 0, "Could not download"),
            ("declined", data, digest, 0, "no", 0, 0, "Official umu-launcher zipapp"),
            ("symlink", symlink, hashlib.sha256(symlink).hexdigest(), 0, "yes", 1, 0, "archive could not be read"),
        )

        # One function per case, so that its closures do not capture loop variables.
        def check_case(case, contents, expected_digest, download_code, answer, expected, installs, message):
            with self.subTest(case=case):
                version = "46" if case == "46" else "45"
                installed = False
                archive_path = None
                target = str(Path(self.enterContext(tempfile.TemporaryDirectory())) / "umu-run")
                copy = shutil.copyfileobj

                def copy_payload(source, destination):
                    if case == "ctime":
                        archive_path.chmod(0o600)
                    copy(source, destination)

                def reply(question=""):
                    if question and case == "destination":
                        Path(target).write_bytes(b"existing file")
                    return answer if question else ""

                def run(args, *, check, **kwargs):
                    nonlocal installed, archive_path
                    self.assertFalse(check)
                    if args[0] == "/usr/bin/curl":
                        self.assertEqual(args[-1], self.functions["UMU_RELEASE_URL"] + "/umu-launcher-1.4.4-zipapp.tar")
                        for option in ("--proto", "--proto-redir"):
                            self.assertEqual(args[args.index(option) + 1], "=https")
                        download = kwargs["stdout"]
                        archive_path = Path(download.name)
                        self.assertEqual(stat.S_IMODE(archive_path.parent.stat().st_mode), 0o700)
                        self.assertEqual(stat.S_IMODE(archive_path.stat().st_mode), 0o600)
                        if isinstance(download_code, Exception):
                            raise download_code
                        download.write(contents)
                        return SimpleNamespace(returncode=download_code)
                    self.assertIn(f"Official umu-launcher zipapp, SHA-256 {digest}", output.getvalue())
                    self.assertIn("Install umu-launcher?", prompt.call_args_list[0].args[0])
                    self.assertEqual(args[:7], ["/usr/bin/sudo", "--", "/usr/bin/install", "-DT", "-m", "0755", "--"])
                    self.assertEqual(args[-1], target)
                    self.assertEqual(Path(args[-2]).read_bytes(), payload)
                    installed = True
                    return SimpleNamespace(returncode=0)

                with patch.dict(self.functions, {
                    "os_release": lambda: {"ID": "fedora", "VERSION_ID": version},
                    "available": lambda path: path in ("/usr/bin/curl", "/usr/bin/sudo", "/usr/bin/install")
                    or (installed and path == target),
                    "has_foot_parent": lambda: True,
                    "UMU_ZIPAPP": target,
                    "UMU_ZIPAPP_SHA256": expected_digest,
                }), patch("shutil.copyfileobj", side_effect=copy_payload), \
                        patch("os.uname", return_value=SimpleNamespace(machine="x86_64")), \
                        patch("os.geteuid", return_value=1000), patch("builtins.input", side_effect=reply) as prompt, \
                        patch("subprocess.run", side_effect=run) as process, \
                        patch("sys.stdout", new_callable=io.StringIO) as output:
                    self.assertEqual(self.helper["main"](["run-floating", "en", "install-component", "umu"]),
                                     expected, output.getvalue())
                    self.assertIn(message, output.getvalue())
                self.assertEqual(process.call_count, 1 + installs)
                self.assertFalse(archive_path.parent.exists())
                if case == "destination":
                    self.assertEqual(Path(target).read_bytes(), b"existing file")

        for case_arguments in cases:
            check_case(*case_arguments)

    def test_umu_zipapp_install_skips_download_when_destination_already_exists(self):
        zipapp = Path(self.enterContext(tempfile.TemporaryDirectory())) / "umu-run"
        zipapp.write_bytes(b"existing file")
        with patch.dict(self.functions, {"UMU_ZIPAPP": str(zipapp), "available": lambda _path: True}), \
                patch("subprocess.run") as run, patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(self.helper["install_umu_zipapp"](), 1)
        run.assert_not_called()
        self.assertEqual(zipapp.read_bytes(), b"existing file")

    def test_umu_uses_matching_rpm_on_fedora_and_package_manager_on_arch(self):
        for system, version, expected_tool in (
            ("fedora", "43", "/usr/bin/rpm"),
            ("fedora", "44", "/usr/bin/rpm"),
            ("arch", "", "/usr/bin/pacman"),
        ):
            with self.subTest(system=system, version=version), patch.dict(self.functions, {
                "os_release": lambda *, system=system, version=version: {"ID": system, "VERSION_ID": version},
                "available": lambda path: not str(path).endswith("/umu-run"),
                "package_context": lambda _installing, *, system=system: FEDORA if system == "fedora" else ARCH,
                "probe": lambda *_args, **_kwargs: "umu-launcher",
            }), patch("os.uname", return_value=SimpleNamespace(machine="x86_64")), \
                    patch("builtins.input", return_value=""), patch("sys.stdout", new=io.StringIO()), \
                    patch("subprocess.run", return_value=SimpleNamespace(returncode=22)) as run:
                self.assertEqual(self.helper["ensure_component"]("umu"), 22)
                args = run.call_args.args[0]
                if expected_tool == "/usr/bin/rpm":
                    self.assertTrue(args[-1].endswith(f".fc{version}.x86_64.rpm"))
                else:
                    self.assertEqual(args, ["/usr/bin/sudo", "--", expected_tool, "-S", "--noconfirm",
                                            "--", "umu-launcher"])

    def test_fedora_system_upgrade_excludes_the_mise_copr(self):
        copr = self.functions["MISE_COPR_REPO"]
        repos = {
            "fedora": {"enabled": "1", "pkg_gpgcheck": "1", "sslverify": "1",
                       "metalink": "https://mirrors.fedoraproject.org/metalink?repo=fedora-45&arch=x86_64"},
            copr: {"enabled": "1"},
        }
        with patch.dict(self.functions, {"fedora_repositories": lambda _path: repos}):
            self.assertEqual(self.functions["fedora_manager"](), "fedora-mise")
            args = self.helper["command"]("system-upgrade", "", {"manager": "fedora", "exclude_mise_copr": True})
            self.assertEqual(args[-2:], [f"--disable-repo={copr}", "upgrade"])
            repos["another-copr"] = {"enabled": "1"}
            self.assertEqual(self.functions["fedora_manager"](), "fedora-external")

    def test_arch_requires_verified_stable_repos_for_dependencies(self):
        probe = Mock(return_value="core\nextra\n")
        policy = Mock(return_value="arch")
        with patch.dict(self.functions, {
            "distribution": lambda: "arch", "available": lambda _path: True,
            "arch_manager": policy, "probe": probe,
        }):
            self.assertEqual(self.helper["package_context"](True), ARCH)
            policy.assert_called_once_with(stable=True)
            probe.return_value += "external\n"
            self.assertIsNone(self.helper["package_context"](True))
            self.assertEqual(self.helper["package_context"](False), (ARCH[0], ()))
            policy.return_value = "arch-external"
            self.assertIsNone(self.helper["package_context"](True))

    def test_queries_installable_and_installed_packages_with_previews(self):
        cases = (
            (FEDORA, True, ("--repo=fedora,updates", "--color=never", "list", "--available"),
             ("info", "--available", "--"), "Available packages\nfoo.bar.x86_64 1-1.fc45 updates\n"),
            ((FEDORA[0], ()), False, ("--disable-repo=*", "--color=never", "list", "--installed"),
             ("info", "--installed", "--"), ("Installed packages\nfoo.bar.noarch 1-1.fc45 @System\n"
                                             "--bad.x86_64 1-1.fc45 @System\nfoo@bar.noarch 2-1.fc45 @System\n"
                                             "kernel-core.x86_64 1-1.fc45 @System\n")),
            (ARCH, True, ("-Slq", "core", "extra"), ("-Si", "--"), "foo.bar\n--bad\nlinux-lts\n"),
            ((ARCH[0], ()), False, ("-Qq",), ("-Qi", "--"), "foo.bar\n../bad\nfoo@bar\nlinux-cachyos\n"),
        )
        for context, installing, listing, preview, output in cases:
            with self.subTest(context=context, installing=installing), patch.dict(self.functions, {
                "probe": Mock(return_value=output),
            }), patch("sys.stdout", new=io.StringIO()) as notice:
                self.assertEqual(self.helper["package_names"](context, installing), {"foo.bar"})
                if not installing:
                    self.assertEqual(notice.getvalue(), self.functions["t"]("startmenu.packages_omitted", count=2) + "\n")
                else:
                    self.assertEqual(notice.getvalue(), "")
                args = self.functions["probe"].call_args.args
                self.assertEqual(args[0], context[0])
                self.assertEqual(args[-len(listing):], listing)
                command = self.helper["query_commands"](context, installing)[1]
                self.assertEqual(command[-len(preview):], preview)

    def test_generated_commands_reject_unlisted_names_and_non_package_specs(self):
        command = self.helper["package_command"]
        for name in ("--assumeyes", "https://example.invalid", "a,b", "@group", "foo bar", "foo;id",
                     "foo\n", "foo\x1b", "foo*", "foo=1", "file.rpm", "kernel-core"):
            with self.subTest(name=name):
                self.assertIsNone(command(FEDORA, True, [name], {name}))
        self.assertIsNone(command(FEDORA, True, ["foo"], {"foobar"}))
        self.assertEqual(command(FEDORA, True, ["foo.bar", "g++"], {"foo.bar", "g++"}), [
            "/usr/bin/sudo", "--", FEDORA[0], "--no-plugins", "--repo=fedora,updates",
            "--exclude=kernel,kernel-*", "install", "--", "foo.bar", "g++",
        ])
        probe = Mock(return_value="foo\n")
        with patch.dict(self.functions, {"probe": probe}):
            for installing, dry_run, operation in ((True, "-S", "-S"), (False, "-Rs", "-Rns")):
                self.assertEqual(command(ARCH, installing, ["foo"], {"foo"}),
                                 ["/usr/bin/sudo", "--", ARCH[0], operation, "--", "foo"])
                probe.assert_called_with(ARCH[0], dry_run, "--print", "--print-format", "%n", "--", "foo", timeout=15)

    def test_explicit_removal_lists_use_the_native_install_reason(self):
        for backend, flags, protected in (
            (FEDORA[0], ("repoquery", "--userinstalled", "--queryformat=%{name}\\n"), "kernel-core"),
            (ARCH[0], ("-Qeq",), "linux-lts"),
        ):
            with self.subTest(backend=backend), patch.dict(self.functions, {
                "probe": Mock(return_value=f"editor\n{protected}\n../unsafe\n"),
            }), patch("sys.stdout", new=io.StringIO()):
                names = self.helper["package_names"]((backend, ()), False, user_only=True)
                self.assertEqual(names, {"editor"})
                self.assertEqual(self.functions["probe"].call_args.args[-len(flags):], flags)

    def test_aur_uses_an_existing_helper_and_validated_search_results(self):
        helper = "/usr/bin/paru"
        with patch.dict(self.functions, {
            "distribution": lambda: "arch", "available": lambda path: path == helper,
            "probe": Mock(return_value="editor-git\n--bad\nlinux-lts\n"),
        }):
            self.assertEqual(self.helper["aur_catalog"]("editor"), {
                "editor-git": ([helper, "-S", "--aur", "--", "editor-git"], "startmenu.source_aur"),
            })
            self.functions["probe"].assert_called_once_with(
                helper, "-Ssq", "--aur", "--", "editor", timeout=30,
                no_matches=1,
                error_key="startmenu.aur_query_failed",
            )
            self.assertEqual(self.helper["aur_catalog"]("--bad"), {})
            self.functions["distribution"] = lambda: "fedora"
            self.assertEqual(self.helper["aur_catalog"]("editor"), {})
            self.functions["distribution"] = lambda: "arch"
            self.functions["available"] = lambda _path: False
            self.assertIsNone(self.helper["aur_helper"]())

    def test_arch_reports_aur_and_flathub_independently(self):
        for helper in (None, "/usr/bin/paru", "/usr/bin/yay"):
            for flatpak in (None, "/usr/bin/flatpak"):
                with self.subTest(helper=helper, flatpak=flatpak), patch.dict(self.functions, {
                    "distribution": lambda: "arch", "manager": lambda: "arch",
                    "available": lambda path, *, helper=helper, flatpak=flatpak: path in (helper, flatpak),
                    "probe": lambda _program, operation, *_options, **_kwargs:
                        "flathub https://dl.flathub.org/repo\n" if operation == "remotes" else "",
                }):
                    caps = self.helper["capabilities"]()
                    self.assertTrue(caps["native_installer"])
                    self.assertTrue(caps["aur_supported"])
                    self.assertEqual(caps["aur"], helper is not None)
                    self.assertEqual(caps["flatpak"], flatpak is not None)
                    self.assertEqual(caps["flathub"], flatpak is not None)

    def test_aur_warns_about_the_pkgbuild_and_sudo_before_confirmation(self):
        for language, third_party in (("es", "terceros"), ("en", "third-party")):
            with self.subTest(language=language), patch.dict(self.functions, {
                "distribution": lambda: "arch", "available": lambda _path: True,
                "probe": Mock(return_value="editor-git\n"), "pick_rows": Mock(return_value=["editor-git"]),
            }), patch("builtins.input", side_effect=["editor", "n"]), \
                    patch("sys.stdout", new=io.StringIO()) as output, patch("subprocess.run") as run:
                self.assertEqual(self.helper["main"](["run", language, "install-aur", ""]), 0)
                for fragment in (third_party, "PKGBUILD", "sudo"):
                    self.assertIn(fragment, output.getvalue())
                run.assert_not_called()

    def test_invalid_aur_query_reports_an_error_without_searching(self):
        for language, message in (("es", "Consulta de AUR no válida"), ("en", "Invalid AUR query")):
            with self.subTest(language=language), patch.dict(self.functions, {
                "distribution": lambda: "arch", "available": lambda _path: True, "probe": Mock(),
            }), patch("builtins.input", return_value="--invalid"), patch("sys.stdout", new=io.StringIO()) as output:
                self.assertEqual(self.helper["main"](["run", language, "install-aur", ""]), 1)
                self.assertIn(message, output.getvalue())
                self.functions["probe"].assert_not_called()

    def test_flatpak_remote_timeout_is_distinct_from_an_empty_listing(self):
        for action in ("install-flatpak", "install-messaging"):
            for language, timeout_message, empty_message in (
                ("es", "No se pudo consultar Flathub", "No hay resultados"),
                ("en", "Could not query Flathub", "No results"),
            ):
                for times_out in (False, True):
                    def run(args, *, times_out=times_out, **options):
                        if args[1] == "remotes":
                            return SimpleNamespace(returncode=0, stdout="flathub https://dl.flathub.org/repo\n")
                        self.assertEqual(args[1], "remote-ls")
                        if times_out:
                            raise subprocess.TimeoutExpired(args, options["timeout"])
                        return SimpleNamespace(returncode=0, stdout="")

                    with self.subTest(action=action, language=language, times_out=times_out), patch.dict(self.functions, {
                        "available": lambda path: path in {"/usr/bin/flatpak", "/usr/bin/fzf"},
                    }), patch("subprocess.run", side_effect=run), patch("sys.stdout", new=io.StringIO()) as output:
                        self.assertEqual(self.helper["main"](["run", language, action, ""]), 1)
                        self.assertIn(timeout_message if times_out else empty_message, output.getvalue())

    def test_installed_flatpak_without_a_remote_offers_to_add_flathub(self):
        probe = Mock(return_value="")
        with patch.dict(self.functions, {
            "available": lambda path: path == "/usr/bin/flatpak",
            "probe": probe,
        }), patch("sys.stdin.isatty", return_value=True), patch("builtins.input", return_value="n"), \
                patch("subprocess.run") as run, patch("sys.stdout", new=io.StringIO()) as output:
            caps = self.helper["capabilities"]()
            self.assertTrue(caps["flatpak"])
            self.assertFalse(caps["flathub"])
            run.reset_mock()
            self.assertEqual(self.helper["main"](["run", "en", "add-flathub", ""]), 0)
            self.assertIn("remote-add --user --if-not-exists flathub", output.getvalue())
            run.assert_not_called()

    def test_add_flathub_confirms_and_uses_the_fixed_user_remote(self):
        args = ["/usr/bin/flatpak", "remote-add", "--user", "--if-not-exists", "flathub",
                "https://dl.flathub.org/repo/flathub.flatpakrepo"]
        for answer, tty, should_run in (("", True, True), ("yes", True, True),
                                        ("continue", True, False), (" NO ", True, False),
                                        (EOFError(), True, False), ("", False, False)):
            with (
                self.subTest(answer=answer, tty=tty),
                patch.dict(self.functions, {"available": lambda path: path == args[0], "flathub_scope": lambda _scopes: None}),
                patch("sys.stdin.isatty", return_value=tty),
                patch("builtins.input", side_effect=[answer, ""]) as prompt,
                patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run,
                patch("sys.stdout", new=io.StringIO()),
            ):
                self.assertEqual(self.helper["main"](["run", "es", "add-flathub", ""]), 0)
                if tty:
                    self.assertIn("[S/n]", prompt.call_args_list[0].args[0])
                else:
                    prompt.assert_not_called()
                if should_run:
                    run.assert_called_once_with(args, check=False)
                else:
                    run.assert_not_called()

    def test_add_flathub_rechecks_the_remote_and_rejects_extra_arguments(self):
        with (
            patch.dict(self.functions, {
                "available": lambda path: path == "/usr/bin/flatpak",
                "flathub_scope": Mock(side_effect=[None, "--system"]),
            }),
            patch("builtins.input", return_value=""),
            patch("subprocess.run") as run,
            patch("sys.stdout", new=io.StringIO()),
        ):
            self.assertEqual(self.helper["main"](["run", "en", "add-flathub", "--system"]), 2)
            self.assertEqual(self.helper["main"](["run", "en", "add-flathub", ""]), 1)
            run.assert_not_called()

    def test_install_actions_report_errors_while_preparing_the_command(self):
        for action, value, helper in (("install-component", "thunar", "component_command"),
                                      ("add-flathub", "", "available")):
            for error, message in ((RuntimeError(), "This action is unavailable."),
                                   (subprocess.TimeoutExpired("probe", 3), "Could not run the command.")):
                with (
                    self.subTest(action=action, error=error),
                    patch.dict(self.functions, {helper: Mock(side_effect=error)}),
                    patch("sys.stdout", new=io.StringIO()) as output,
                    patch("builtins.input", return_value="") as pause,
                ):
                    self.assertEqual(self.helper["main"](["run", "en", action, value]), 1)
                    self.assertIn(message, output.getvalue())
                    self.assertIn("Failed (code 1). Press Enter to close.", output.getvalue())
                    pause.assert_called_once_with()

    def test_aur_no_matches_and_helper_failures_are_distinct(self):
        catalog = self.helper["aur_catalog"]
        with patch.dict(self.functions, {"aur_helper": lambda: "/usr/bin/yay"}), patch("subprocess.run") as run:
            run.return_value = SimpleNamespace(returncode=1, stdout="", stderr="")
            self.assertEqual(catalog("editor"), {})
            self.assertEqual(run.call_args.kwargs["env"]["LC_ALL"], "C")
            for message in ("warning: no packages found in AUR", "Error al consultar AUR", "\n",
                            "AUR RPC request failed", "dial tcp: lookup aur.archlinux.org: no such host",
                            "exec: git: executable file not found in $PATH"):
                with self.subTest(message=message):
                    run.return_value.stderr = message
                    with self.assertRaisesRegex(self.helper["CatalogError"], "startmenu.aur_query_failed"):
                        catalog("editor")
            run.return_value = SimpleNamespace(returncode=2, stdout="", stderr="")
            with self.assertRaisesRegex(self.helper["CatalogError"], "startmenu.aur_query_failed"):
                catalog("editor")
            run.side_effect = subprocess.TimeoutExpired(["yay"], 30)
            with self.assertRaisesRegex(self.helper["CatalogError"], "startmenu.aur_query_failed"):
                catalog("editor")

    def test_web_app_directory_accepts_group_writes_only_for_a_private_primary_group(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            path.chmod(0o775)
            open_directory = self.helper["open_app_directory"]
            group = path.stat().st_gid
            owner = SimpleNamespace(pw_name="owner", pw_gid=group, pw_uid=os.getuid())
            with patch("grp.getgrgid", return_value=SimpleNamespace(gr_mem=[])), \
                    patch("pwd.getpwall", return_value=[owner]):
                with open_directory(path) as fd:
                    self.assertIsNotNone(fd)
                shared = SimpleNamespace(pw_name="peer", pw_gid=group, pw_uid=os.getuid() + 1)
                with (
                    patch("pwd.getpwall", return_value=[owner, shared]),
                    self.assertRaisesRegex(self.helper["CatalogError"], "startmenu.web_app_directory_invalid"),
                    open_directory(path),
                ):
                    self.fail("opened a directory writable by another primary group member")
                with (
                    patch("grp.getgrgid", return_value=SimpleNamespace(gr_mem=["peer"])),
                    self.assertRaisesRegex(self.helper["CatalogError"], "startmenu.web_app_directory_invalid"),
                    open_directory(path),
                ):
                    self.fail("opened a directory writable by a supplementary group member")
            with (
                patch("os.getgid", return_value=path.stat().st_gid + 1),
                self.assertRaisesRegex(self.helper["CatalogError"], "startmenu.web_app_directory_invalid"),
                open_directory(path),
            ):
                self.fail("opened a directory writable by a different group")
            path.chmod(0o777)
            with (
                self.assertRaisesRegex(self.helper["CatalogError"], "startmenu.web_app_directory_invalid"),
                open_directory(path),
            ):
                self.fail("opened a world-writable directory")

    def test_messaging_install_requires_flatpak_or_browser_before_opening_the_picker(self):
        with patch.dict(self.functions, {
            "available": lambda path: path == "/usr/bin/fzf", "pick_rows": Mock(return_value=[]),
        }), patch("sys.stdout", new=io.StringIO()) as output:
            self.assertEqual(self.helper["main"](["run", "en", "install-messaging", ""]), 1)
            self.assertIn("install Flatpak and configure the Flathub remote", output.getvalue())
            self.functions["pick_rows"].assert_not_called()

    def test_whatsapp_removal_works_without_flatpak_or_browser(self):
        with patch.dict(self.functions, {
            "available": lambda path: False, "web_browser": Mock(return_value=None),
            "flatpak_catalog": Mock(return_value={}),
            "web_app_command": Mock(return_value=["remove-web"]), "confirm_command": Mock(return_value=0),
        }):
            self.assertEqual(self.helper["main"](["run", "en", "remove-messaging", "whatsapp"]), 0)
            self.functions["flatpak_catalog"].assert_not_called()
            self.functions["web_browser"].assert_not_called()
            self.functions["web_app_command"].assert_called_once_with(
                False, self.functions["web_app_id"]("https://web.whatsapp.com"))
            self.assertEqual(self.functions["confirm_command"].call_args.args[0], ["remove-web"])

    def test_browser_only_messaging_can_select_whatsapp_without_flatpak_or_fzf(self):
        with patch.dict(self.functions, {
            "available": lambda path: path == "/usr/bin/chromium", "flatpak_catalog": Mock(),
            "web_app_command": Mock(return_value=["web"]), "confirm_command": Mock(return_value=0),
        }):
            self.assertEqual(self.helper["main"](["run", "en", "install-messaging", "whatsapp"]), 0)
            self.functions["flatpak_catalog"].assert_not_called()
            self.functions["web_app_command"].assert_called_once_with(
                True, "WhatsApp", "https://web.whatsapp.com", required=True)
            self.assertEqual(self.functions["confirm_command"].call_args.args[0], ["web"])

    def test_whatsapp_missing_browser_explains_and_offers_chromium_before_creating_entry(self):
        with patch.dict(self.functions, {
            "web_browser": Mock(return_value=None), "ensure_component": Mock(return_value=None),
            "web_app_mutation": Mock(), "web_app_command": Mock(), "finish_terminal": lambda result: result,
        }), patch("sys.stdout", new=io.StringIO()) as output:
            self.assertIsNone(self.helper["main"](["run", "en", "install-messaging", "whatsapp"]))
            self.assertIn("Install Chromium, Chrome or Brave", output.getvalue())
            self.functions["ensure_component"].assert_called_once_with("chromium")
            self.functions["web_app_command"].assert_not_called()
            self.functions["web_app_mutation"].assert_not_called()

    def test_corsair_rule_and_scoped_trigger_require_confirmation(self):
        app = ["/usr/bin/python3", "web-app"]
        device = "/sys/devices/pci0000:00/usb1/1-2"
        for lang, scope_note in (("en", "all Corsair HID devices"), ("es", "todos los dispositivos HID de Corsair")):
            for answer in ("n", "y"):
                with self.subTest(language=lang, answer=answer), patch.dict(self.functions, {
                    "web_browser": lambda: "/usr/bin/chromium", "web_app_command": Mock(return_value=app),
                    "corsair_rule_present": lambda: False, "corsair_usb_devices": lambda: [device],
                    "available": lambda _path: True,
                }), patch("builtins.input", return_value=answer), patch("sys.stdout", new=io.StringIO()) as output, \
                        patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
                    with self.functions["using_language"](lang):
                        result = self.helper["install_corsair_hub"]()
                    rule = self.functions["CORSAIR_RULE"]
                    self.assertIn('ATTRS{idVendor}=="1b1c", TAG+="uaccess"', rule)
                    self.assertNotIn("MODE", rule)
                    self.assertIn(rule.rstrip(), output.getvalue())
                    self.assertIn("uaccess", output.getvalue())
                    self.assertIn(scope_note, output.getvalue())
                    if answer == "n":
                        self.assertIsNone(result)
                        run.assert_not_called()
                    else:
                        self.assertEqual(result, 0)
                        prefix = ["/usr/bin/systemd-run", "--user", "--wait", "--pipe", "--quiet",
                                  "--collect", "--expand-environment=no", "--service-type=exec", "--"]
                        self.assertEqual([call.args[0][:9] for call in run.call_args_list[:3]], [prefix] * 3)
                        self.assertEqual([call.args[0][9:] if call.args[0][0] == prefix[0] else call.args[0]
                                          for call in run.call_args_list], [
                            ["/usr/bin/pkexec", "/usr/bin/install", "-m", "0644", "--", "/dev/stdin",
                             str(self.functions["CORSAIR_RULE_PATH"])],
                            ["/usr/bin/pkexec", "/usr/bin/udevadm", "control", "--reload-rules"],
                            ["/usr/bin/pkexec", "/usr/bin/udevadm", "trigger", "--action=add",
                             "--subsystem-match=hidraw", "--parent-match=" + device], app,
                        ])
                        self.assertEqual(run.call_args_list[0].kwargs["input"], rule.encode())

        with tempfile.TemporaryDirectory() as directory:
            rule_file = Path(directory) / "70-swayshell-corsair.rules"
            rule_file.write_text(self.functions["CORSAIR_RULE"], encoding="utf-8")
            with patch.dict(self.functions, {"CORSAIR_RULE_PATH": rule_file}):
                for mode, accepted in ((0o644, True), (0o600, False), (0o664, False)):
                    info = SimpleNamespace(st_mode=stat.S_IFREG | mode, st_uid=0,
                                           st_size=len(self.functions["CORSAIR_RULE"]))
                    with self.subTest(mode=oct(mode)), patch.object(Path, "lstat", return_value=info):
                        if accepted:
                            self.assertTrue(self.helper["corsair_rule_present"]())
                        else:
                            with self.assertRaisesRegex(self.helper["CatalogError"], "startmenu.corsair_rule_conflict"):
                                self.helper["corsair_rule_present"]()

    def test_cloud_gaming_confirms_fixed_chromium_shortcuts_before_creation(self):
        chromium = "/usr/bin/chromium-browser"
        games = (
            ("xbox-cloud-gaming", "Xbox Cloud Gaming", "https://www.xbox.com/play"),
            ("geforce-now", "NVIDIA GeForce NOW", "https://play.geforcenow.com"),
        )
        for action, name, url in games:
            for answer in ("n", "y"):
                with self.subTest(action=action, answer=answer), patch.dict(self.functions, {
                    "available": lambda path: path in {chromium, "/usr/bin/google-chrome"},
                    "has_foot_parent": lambda: True,
                    "web_app_exists": lambda _url: False,
                    "web_app_window_taken": lambda _url, _browser: False,
                }), patch("os.geteuid", return_value=1000), patch("builtins.input", side_effect=[answer, ""]), \
                        patch("sys.stdout", new=io.StringIO()) as output, \
                        patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
                    self.assertEqual(self.helper["main"](["run-floating", "en", action, ""]), 0)
                    self.assertIn(f"web-app create -- {name!r} {url} {chromium}", output.getvalue())
                    self.assertIn("your browser or Linux", output.getvalue())
                    if answer == "n":
                        run.assert_not_called()
                    else:
                        run.assert_called_once_with(
                            ["/usr/bin/python3", "-B", str(HELPER), "web-app", "create", "--", name, url, chromium],
                            check=False,
                        )

    def test_gaming_metadata_and_offline_probe_use_only_local_data(self):
        safe_flatpak_commands = {"remotes", "info", "list"}

        def local_probe(*args, **_kwargs):
            if args[0] == "/usr/bin/dnf5" and "list" in args:
                self.assertIn("--cacheonly", args)
                return "lutris.x86_64 0.5 fedora\n"
            if args[0] == "/usr/bin/flatpak":
                self.assertIn(args[1], safe_flatpak_commands)
                if args[1] == "remotes":
                    return "flathub\thttps://dl.flathub.org/repo/\n"
                if args[1] == "list":
                    self.assertEqual(args[2:], ("--app", "--columns=ref,installation"))
            return ""

        def local_run(args, **kwargs):
            self.assertEqual(args, ["/usr/bin/lsblk", "-J", "-o",
                                    "NAME,UUID,FSTYPE,LABEL,MOUNTPOINT,SIZE,TYPE,RM,PARTTYPE"])
            self.assertFalse(kwargs["check"])
            return SimpleNamespace(returncode=0, stdout='{"blockdevices": []}')

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"XDG_DATA_HOME": tmp}), \
                patch.dict(self.functions, {
                    "available": lambda path: path in {"/usr/bin/flatpak", "/usr/bin/chromium", "/usr/bin/sudo"},
                    "package_context": lambda installing: FEDORA if installing else None, "probe": local_probe,
                    "installed_checkout": lambda: Path(tmp),
                }), patch("subprocess.run", side_effect=local_run) as run, \
                patch("sys.stdout", new=io.StringIO()) as output:
            directory = self.helper["flatpak_icon_dirs"]("--user")[0]
            directory.mkdir(parents=True)
            icon = directory / "com.heroicgameslauncher.hgl.png"
            icon.touch()
            localsend_icon = directory / "org.localsend.localsend_app.png"
            localsend_icon.touch()
            bitwarden_icon = directory / "com.bitwarden.desktop.png"
            bitwarden_icon.touch()
            rustdesk_icon = directory / "com.rustdesk.RustDesk.png"
            rustdesk_icon.touch()
            sober_icon = directory / "org.vinegarhq.Sober.desktop.png"
            sober_icon.touch()
            self.assertEqual(self.helper["main"](["probe"]), 0)
            run.assert_called_once()
            caps = json.loads(output.getvalue())
            self.assertEqual(caps["disks"], [])
            self.assertEqual(caps.get("heroic"), {"id": "com.heroicgameslauncher.hgl", "icon": icon.as_uri()})
            self.assertEqual(caps.get("bitwarden"), {"id": "com.bitwarden.desktop", "icon": bitwarden_icon.as_uri()})
            self.assertEqual(caps.get("rustdesk"), {"id": "com.rustdesk.RustDesk", "icon": rustdesk_icon.as_uri()})
            self.assertEqual(caps.get("localsend"), {"id": "org.localsend.localsend_app", "icon": localsend_icon.as_uri()})
            self.assertEqual(caps.get("roblox"), {"id": "org.vinegarhq.Sober", "icon": sober_icon.as_uri()})
            self.assertEqual(caps.get("gaming_web_ids"), {
                "xbox-cloud-gaming": self.helper["web_app_id"]("https://www.xbox.com/play"),
                "geforce-now": self.helper["web_app_id"]("https://play.geforcenow.com"),
            })
            output.seek(0)
            output.truncate()
            self.assertEqual(self.helper["main"](["gaming"]), 0)
            listed = json.loads(output.getvalue())
            self.assertTrue(all(listed.get(game) for game in (
                "lutris", "xbox-cloud-gaming", "geforce-now", "heroic", "roblox",
            )))

    def test_cloud_gaming_offers_chromium_even_if_chrome_is_installed(self):
        with patch.dict(self.functions, {
            "available": lambda path: path == "/usr/bin/google-chrome",
            "ensure_component": Mock(return_value=None),
        }), patch("sys.stdout", new=io.StringIO()), patch("subprocess.run") as run:
            self.assertIsNone(self.helper["execute"]("geforce-now", ""))
            self.functions["ensure_component"].assert_called_once_with("chromium-native")
            run.assert_not_called()

    def test_heroic_installs_fixed_flatpak_only_after_confirmation(self):
        args = ["/usr/bin/flatpak", "install", "--user", "--", "flathub", "app/com.heroicgameslauncher.hgl//stable"]
        for answer in ("n", "y"):
            with self.subTest(answer=answer), patch.dict(self.functions, {
                "flathub_scope": lambda: "--user", "has_foot_parent": lambda: True,
            }), patch("os.geteuid", return_value=1000), patch("builtins.input", side_effect=[answer, ""]), \
                    patch("sys.stdout", new=io.StringIO()) as output, \
                    patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
                self.assertEqual(self.helper["main"](["run-floating", "en", "heroic", ""]), 0)
                self.assertIn(" ".join(args), output.getvalue())
                if answer == "n":
                    run.assert_not_called()
                else:
                    run.assert_called_once_with(args, check=False)

    def test_localsend_installs_fixed_flatpak_with_firewall_note_only_after_confirmation(self):
        ref = "app/org.localsend.localsend_app//stable"
        cases = (
            ("es", "--user", "53317 TCP/UDP", "Sistema → Seguridad → SELinux y cortafuegos"),
            ("en", "--system", "53317 TCP/UDP", "System → Security → SELinux and firewall"),
        )
        for language, scope, port_note, panel_hint in cases:
            args = ["/usr/bin/flatpak", "install", scope, "--", "flathub", ref]
            for answer in ("n", "y"):
                with self.subTest(language=language, scope=scope, answer=answer), patch.dict(self.functions, {
                    "flathub_scope": lambda scope=scope: scope, "has_foot_parent": lambda: True,
                }), patch("os.geteuid", return_value=1000), patch("builtins.input", side_effect=[answer, ""]), \
                        patch("sys.stdout", new=io.StringIO()) as output, \
                        patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
                    self.assertEqual(self.helper["main"](["run-floating", language, "localsend", ""]), 0)
                    text = output.getvalue()
                    self.assertIn(" ".join(args), text)
                    self.assertIn(port_note, text)
                    self.assertIn(panel_hint, text)
                    if answer == "n":
                        run.assert_not_called()
                    else:
                        run.assert_called_once_with(args, check=False)
        with patch.dict(self.functions, {"flathub_scope": lambda: None, "has_foot_parent": lambda: True}), \
                patch("os.geteuid", return_value=1000), patch("builtins.input", return_value=""), \
                patch("sys.stdout", new=io.StringIO()), patch("subprocess.run") as run:
            self.assertEqual(self.helper["main"](["run-floating", "es", "localsend", ""]), 1)
            run.assert_not_called()

    def test_localsend_removal_uses_installed_scope_and_requires_confirmation(self):
        ref = "app/org.localsend.localsend_app//stable"
        with patch.dict(self.functions, {
            "available": lambda path: path == "/usr/bin/flatpak",
            "probe": lambda *_args: "",
            "has_foot_parent": lambda: True,
        }), patch("os.geteuid", return_value=1000), patch("builtins.input", return_value=""), \
                patch("sys.stdout", new=io.StringIO()) as output, patch("subprocess.run") as run:
            self.assertEqual(self.helper["main"](["run-floating", "es", "remove-localsend", ""]), 1)
            self.assertIn("LocalSend no está instalado", output.getvalue())
            run.assert_not_called()
        for scope in ("--user", "--system"):
            args = ["/usr/bin/flatpak", "uninstall", scope, "--", ref]
            for answer in ("n", "y"):
                with self.subTest(scope=scope, answer=answer), patch.dict(self.functions, {
                    "available": lambda path: path == "/usr/bin/flatpak",
                    "probe": lambda *cmd, scope=scope: "app/org.localsend.localsend_app/x86_64/stable\n"
                    if cmd[1:] == ("info", scope, "--show-ref", "--", ref) else "",
                    "has_foot_parent": lambda: True,
                }), patch("os.geteuid", return_value=1000), patch("builtins.input", side_effect=[answer, ""]), \
                        patch("sys.stdout", new=io.StringIO()) as output, \
                        patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
                    self.assertEqual(self.helper["main"](["run-floating", "en", "remove-localsend", ""]), 0)
                    self.assertIn(" ".join(args), output.getvalue())
                    if answer == "n":
                        run.assert_not_called()
                    else:
                        run.assert_called_once_with(args, check=False)

    def test_bitwarden_installs_fixed_flatpak_only_after_confirmation(self):
        ref = "app/com.bitwarden.desktop//stable"
        cases = (
            ("es", "--user"),
            ("en", "--system"),
        )
        for language, scope in cases:
            args = ["/usr/bin/flatpak", "install", scope, "--", "flathub", ref]
            for answer in ("n", "y"):
                with self.subTest(language=language, scope=scope, answer=answer), patch.dict(self.functions, {
                    "flathub_scope": lambda scope=scope: scope, "has_foot_parent": lambda: True,
                }), patch("os.geteuid", return_value=1000), patch("builtins.input", side_effect=[answer, ""]), \
                        patch("sys.stdout", new=io.StringIO()) as output, \
                        patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
                    self.assertEqual(self.helper["main"](["run-floating", language, "bitwarden", ""]), 0)
                    text = output.getvalue()
                    self.assertIn(" ".join(args), text)
                    self.assertNotIn("53317", text)
                    if answer == "n":
                        run.assert_not_called()
                    else:
                        run.assert_called_once_with(args, check=False)
        with patch.dict(self.functions, {"flathub_scope": lambda: None, "has_foot_parent": lambda: True}), \
                patch("os.geteuid", return_value=1000), patch("builtins.input", return_value=""), \
                patch("sys.stdout", new=io.StringIO()), patch("subprocess.run") as run:
            self.assertEqual(self.helper["main"](["run-floating", "es", "bitwarden", ""]), 1)
            run.assert_not_called()

    def test_bitwarden_removal_uses_installed_scope_and_requires_confirmation(self):
        ref = "app/com.bitwarden.desktop//stable"
        with patch.dict(self.functions, {
            "available": lambda path: path == "/usr/bin/flatpak",
            "probe": lambda *_args: "",
            "has_foot_parent": lambda: True,
        }), patch("os.geteuid", return_value=1000), patch("builtins.input", return_value=""), \
                patch("sys.stdout", new=io.StringIO()) as output, patch("subprocess.run") as run:
            self.assertEqual(self.helper["main"](["run-floating", "es", "remove-bitwarden", ""]), 1)
            self.assertIn("Bitwarden no está instalado", output.getvalue())
            run.assert_not_called()
        for scope in ("--user", "--system"):
            args = ["/usr/bin/flatpak", "uninstall", scope, "--", ref]
            for answer in ("n", "y"):
                with self.subTest(scope=scope, answer=answer), patch.dict(self.functions, {
                    "available": lambda path: path == "/usr/bin/flatpak",
                    "probe": lambda *cmd, scope=scope: "app/com.bitwarden.desktop/x86_64/stable\n"
                    if cmd[1:] == ("info", scope, "--show-ref", "--", ref) else "",
                    "has_foot_parent": lambda: True,
                }), patch("os.geteuid", return_value=1000), patch("builtins.input", side_effect=[answer, ""]), \
                        patch("sys.stdout", new=io.StringIO()) as output, \
                        patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
                    self.assertEqual(self.helper["main"](["run-floating", "en", "remove-bitwarden", ""]), 0)
                    self.assertIn(" ".join(args), output.getvalue())
                    if answer == "n":
                        run.assert_not_called()
                    else:
                        run.assert_called_once_with(args, check=False)

    def test_rustdesk_installs_fixed_flatpak_with_relay_note_only_after_confirmation(self):
        ref = "app/com.rustdesk.RustDesk//stable"
        cases = (
            ("es", "--user", "servidores públicos de retransmisión"),
            ("en", "--system", "public relay servers"),
        )
        for language, scope, note in cases:
            args = ["/usr/bin/flatpak", "install", scope, "--", "flathub", ref]
            for answer in ("n", "y"):
                with self.subTest(language=language, scope=scope, answer=answer), patch.dict(self.functions, {
                    "flathub_scope": lambda scope=scope: scope, "has_foot_parent": lambda: True,
                }), patch("os.geteuid", return_value=1000), patch("builtins.input", side_effect=[answer, ""]), \
                        patch("sys.stdout", new=io.StringIO()) as output, \
                        patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
                    self.assertEqual(self.helper["main"](["run-floating", language, "rustdesk", ""]), 0)
                    text = output.getvalue()
                    self.assertIn(" ".join(args), text)
                    self.assertIn(note, text)
                    self.assertNotIn("53317", text)
                    if answer == "n":
                        run.assert_not_called()
                    else:
                        run.assert_called_once_with(args, check=False)
        with patch.dict(self.functions, {"flathub_scope": lambda: None, "has_foot_parent": lambda: True}), \
                patch("os.geteuid", return_value=1000), patch("builtins.input", return_value=""), \
                patch("sys.stdout", new=io.StringIO()), patch("subprocess.run") as run:
            self.assertEqual(self.helper["main"](["run-floating", "es", "rustdesk", ""]), 1)
            run.assert_not_called()

    def test_rustdesk_removal_uses_installed_scope_and_requires_confirmation(self):
        ref = "app/com.rustdesk.RustDesk//stable"
        with patch.dict(self.functions, {
            "available": lambda path: path == "/usr/bin/flatpak",
            "probe": lambda *_args: "",
            "has_foot_parent": lambda: True,
        }), patch("os.geteuid", return_value=1000), patch("builtins.input", return_value=""), \
                patch("sys.stdout", new=io.StringIO()) as output, patch("subprocess.run") as run:
            self.assertEqual(self.helper["main"](["run-floating", "es", "remove-rustdesk", ""]), 1)
            self.assertIn("RustDesk no está instalado", output.getvalue())
            run.assert_not_called()
        for scope in ("--user", "--system"):
            args = ["/usr/bin/flatpak", "uninstall", scope, "--", ref]
            for answer in ("n", "y"):
                with self.subTest(scope=scope, answer=answer), patch.dict(self.functions, {
                    "available": lambda path: path == "/usr/bin/flatpak",
                    "probe": lambda *cmd, scope=scope: "app/com.rustdesk.RustDesk/x86_64/stable\n"
                    if cmd[1:] == ("info", scope, "--show-ref", "--", ref) else "",
                    "has_foot_parent": lambda: True,
                }), patch("os.geteuid", return_value=1000), patch("builtins.input", side_effect=[answer, ""]), \
                        patch("sys.stdout", new=io.StringIO()) as output, \
                        patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
                    self.assertEqual(self.helper["main"](["run-floating", "en", "remove-rustdesk", ""]), 0)
                    self.assertIn(" ".join(args), output.getvalue())
                    if answer == "n":
                        run.assert_not_called()
                    else:
                        run.assert_called_once_with(args, check=False)

    def test_favicon_uses_only_same_origin_and_bounded_images(self):
        favicon = self.functions["favicon"]
        page = "https://example.org/app"
        def chunk(kind, data):
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

        png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 32, 32, 8, 0, 0, 0, 0))
               + chunk(b"IDAT", zlib.compress(bytes(33 * 32))) + chunk(b"IEND", b""))
        responses = {
            page: b'<link rel="icon" href="https://other.example/icon.png"><link rel="icon" href="/real.png">',
            "https://example.org/real.png": png,
        }
        fetch = Mock(side_effect=lambda _curl, url, _limit, _resolve: responses[url])
        with patch.dict(favicon.__globals__, {"download": fetch}):
            self.assertEqual(favicon("/usr/bin/curl", page, self.functions["valid_web_url"]), (".png", png))
        self.assertEqual([call.args[1:] for call in fetch.call_args_list],
                         [(page, 2 * 1024 * 1024, None), ("https://example.org/real.png", 256 * 1024, None)])

    def test_favicon_rejects_localhost_private_loopback_and_link_local_addresses(self):
        valid_favicon = self.functions["valid_favicon_url"]
        for blocked in (
            "https://localhost/", "https://LOCALHOST:8443/app", "https://sub.localhost/",
            "https://127.0.0.1/", "https://[::1]:8443/", "https://[::ffff:127.0.0.1]/",
            "https://10.0.0.1/", "https://172.16.0.1/", "https://192.168.1.1/",
            "https://169.254.169.254/latest/meta-data/", "https://[fe80::1]/",
            "https://[fc00::1]/", "https://0.0.0.0/",
        ):
            with self.subTest(blocked=blocked):
                self.assertFalse(valid_favicon(blocked))

        def addrinfo(*addresses):
            return [(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM, 0, "", (ip, 443))
                    for ip in addresses]

        for ips, expected in (
            (("127.0.0.1",), False),
            (("::1",), False),
            (("10.1.2.3",), False),
            (("192.168.0.10",), False),
            (("169.254.169.254",), False),
            (("fe80::1",), False),
            (("fd00::1",), False),
            (("::ffff:10.0.0.1",), False),
            (("93.184.216.34", "127.0.0.1"), False),
            ((), False),
            (("93.184.216.34",), True),
        ):
            with self.subTest(ips=ips), patch("socket.getaddrinfo", return_value=addrinfo(*ips)) as resolve:
                self.assertIs(valid_favicon("https://app.example.org/"), expected)
                resolve.assert_called_once_with("app.example.org", 443, type=socket.SOCK_STREAM)

        with patch("socket.getaddrinfo", side_effect=socket.gaierror("unresolved")):
            self.assertFalse(valid_favicon("https://missing.example.invalid/"))

        with tempfile.TemporaryDirectory() as directory, patch.dict(self.functions, {
            "web_app_directory": lambda: Path(directory),
            "available": lambda path: path in {"/usr/bin/chromium", "/usr/bin/curl"},
        }), patch.dict(self.functions["favicon"].__globals__, {"download": Mock(return_value=b"")}) as webicons_ns:
            mutation = self.helper["web_app_mutation"]
            with patch("socket.getaddrinfo", return_value=addrinfo("127.0.0.1")):
                self.assertEqual(mutation(["create", "--", "Local", "https://local.example.org/", "/usr/bin/chromium"]), 0)
            self.assertEqual(mutation(["create", "--", "Loop", "https://localhost:8443/", "/usr/bin/chromium"]), 0)
            webicons_ns["download"].assert_not_called()
            with patch("socket.getaddrinfo", return_value=addrinfo("93.184.216.34")):
                self.assertEqual(mutation(["create", "--", "Public", "https://public.example.org/", "/usr/bin/chromium"]), 0)
            self.assertTrue(webicons_ns["download"].called)

    def test_flatpak_only_uses_configured_flathub_and_valid_app_refs(self):
        flatpak = "/usr/bin/flatpak"
        ref = "app/org.signal.Signal/x86_64/stable"
        def probe(_program, operation, scope, *_options, **_kwargs):
            if operation == "remotes":
                return "flathub https://dl.flathub.org/repo/\n" if scope == "--system" else "flathub https://other.example/repo\n"
            if operation == "remote-ls":
                return f"{ref.removeprefix('app/')}\nruntime/org.signal.Signal/x86_64/stable\napp/--bad/x86_64/stable\n"
            return f"{ref}\tsystem\n{ref.removeprefix('app/')}\tuser\n{ref}\tgames\n{ref}\t--bad\n"

        with patch.dict(self.functions, {"available": lambda path: path == flatpak, "probe": probe}):
            install = self.helper["flatpak_catalog"](True)
            self.assertEqual(list(install), [("--system", ref)])
            self.assertEqual(install["--system", ref][0], [flatpak, "install", "--system", "--", "flathub", ref])
            remove = self.helper["flatpak_catalog"](False)
            self.assertEqual(remove["--user", ref][0], [flatpak, "uninstall", "--user", "--", ref])
            self.assertEqual(set(remove), {("--user", ref), ("--system", ref), ("--installation=games", ref)})

    def test_web_apps_validate_input_and_only_remove_marked_desktop_files(self):
        valid_url = self.helper["valid_web_url"]
        for url in ("https://example.org/path?a=b%20c&d=2#anchor", "https://example.org:443/", "https://[::1]:8443/"):
            self.assertTrue(valid_url(url))
        for url in ("http://example.org", "https://", "https://me@example.org", "https://example.org:99999",
                    "https://example.org/\";id", "https://example.org/\\bad", "https://example.org/%ZZ",
                    "https://[::1]invalid/", "https://example.org/\nExec=anything"):
            self.assertFalse(valid_url(url), url)

        with tempfile.TemporaryDirectory() as directory, patch.dict(self.functions, {
            "web_app_directory": lambda: Path(directory), "available": lambda path: path == "/usr/bin/chromium",
        }):
            root = Path(directory)
            mutation = self.helper["web_app_mutation"]
            url = "https://example.org/?a=b%20c"
            app_id = self.helper["web_app_id"](url)
            self.assertEqual(mutation(["create", "--", "Vídeo", url, "/usr/bin/chromium"]), 0)
            entry = root / app_id
            contents = entry.read_text(encoding="utf-8")
            self.assertIn('Exec=/usr/bin/chromium "--app=https://example.org/?a=b%%20c"', contents)
            self.assertEqual(stat.S_IMODE(entry.stat().st_mode), 0o600)
            with patch("sys.stdout", new=io.StringIO()):
                self.assertEqual(mutation(["create", "--", "Vídeo", url, "/usr/bin/chromium"]), 1)
            self.assertEqual(mutation(["create", "--", "bad\nExec=anything", "https://other.example/", "/usr/bin/chromium"]), 2)
            unmarked = root / self.helper["web_app_id"]("https://other.example/")
            unmarked.write_text("[Desktop Entry]\nName=Other\n", encoding="utf-8")
            self.assertEqual(set(self.helper["web_app_entries"]()), {app_id})
            for unsafe in (unmarked.name, f"../{app_id}"):
                self.assertNotEqual(mutation(["remove", "--", unsafe]), 0)
            renamed = entry.rename(root / "linked-target.desktop")
            entry.symlink_to(renamed)
            self.assertEqual(self.helper["web_app_entries"](), {})
            self.assertEqual(mutation(["remove", "--", app_id]), 1)
            self.assertEqual(renamed.read_text(encoding="utf-8"), contents)
            renamed.replace(entry)
            self.assertEqual(mutation(["remove", "--", app_id]), 0)
            self.assertFalse(entry.exists())
            self.assertTrue(unmarked.is_file())

    def test_messaging_catalog_filters_flathub_and_whatsapp_to_the_fixed_apps(self):
        refs = ("org.telegram.desktop", "org.signal.Signal", "im.riot.Riot", "org.example.Unrelated")
        flatpaks = {("--user", f"app/{app}/x86_64/stable"): ([app], "startmenu.source_flathub") for app in refs}
        with patch.dict(self.functions, {
            "flatpak_catalog": Mock(return_value=flatpaks), "web_browser": lambda: "/usr/bin/chromium",
            "web_app_command": Mock(side_effect=[["web"], None, ["web"]]),
        }), self.functions["using_language"]("en"):
            install = self.helper["messaging_catalog"](True)
            self.assertEqual(list(install), ["Telegram", "Signal", "Element", "WhatsApp (unofficial web app)"])
            self.functions["web_app_command"].assert_called_once_with(True, "WhatsApp", "https://web.whatsapp.com")
            self.assertEqual(list(self.helper["messaging_catalog"](False)), ["Telegram", "Signal", "Element"])
            self.assertEqual(list(self.helper["messaging_catalog"](False))[-1], "WhatsApp (unofficial web app)")

    def test_web_app_entry_declares_the_window_class_chromium_gives_it(self):
        cases = (
            ("/usr/bin/chromium", "https://web.whatsapp.com", "chrome-web.whatsapp.com__-Default"),
            ("/usr/bin/google-chrome-stable", "https://WWW.Xbox.com:443/play?a=1#b",
             "chrome-www.xbox.com__play-Default"),
            ("/usr/bin/brave-browser", "https://example.org/a/b:c*d/", "brave-example.org__a_b_c_d_-Default"),
            ("/usr/bin/chromium-browser", "https://[0:0::1]:8443/", "chrome-[__1]__-Default"),
        )
        for browser, url, window_class in cases:
            with self.subTest(url=url), tempfile.TemporaryDirectory() as directory, patch.dict(self.functions, {
                "web_app_directory": lambda: Path(directory), "available": lambda path, *, browser=browser: path == browser,
            }):
                self.assertEqual(self.helper["web_app_mutation"](["create", "--", "Editor", url, browser]), 0)
                app_id = self.helper["web_app_id"](url)
                entry = Path(directory) / app_id
                lines = entry.read_text(encoding="utf-8").splitlines()
                self.assertIn(f"StartupWMClass={window_class}", lines)
                # The class ends in the profile name, so the entry has to fix the profile too.
                self.assertIn(f'Exec={browser} "--app={url}" --profile-directory=Default', lines)
                # Entries written by earlier versions have no StartupWMClass and stay manageable.
                entry.write_text("".join(f"{line}\n" for line in lines if not line.startswith("StartupWMClass=")),
                                 encoding="utf-8")
                self.assertEqual(self.helper["web_app_entries"](), {app_id: "Editor"})

    def test_web_app_rejects_urls_the_browser_rewrites_before_naming_the_window(self):
        rejected = (
            "https://[v1.a:b]/", "https://[fe80::1%25eth0]/",
            "https://example.org/a/../b", "https://example.org/./a", "https://example.org/a/..",
            "https://example.org/a/%2e%2E/b", "https://example.org/a%2Eb",
            "https://127.1/", "https://0x7f.0.0.1/", "https://2130706433/", "https://010.0.0.1/",
            "https://0x7f000001/", "https://127.0.0.1./", "https://example.123/",
            "https://[::ffff:1.2.3.4]/", "https://[::ffff:102:304]/", "https://[::1.2.3.4]/",
        )
        accepted = (
            "https://127.0.0.1/", "https://[::1]/", "https://[2001:db8::1]:8443/", "https://1.example/",
            "https://example.org./", "https://example.org/.well-known/a..b/...",
            "https://example.org/a?next=../b%2e#/./c",
        )
        for url in accepted:
            with self.subTest(url=url):
                self.assertTrue(self.helper["valid_web_url"](url))
        with tempfile.TemporaryDirectory() as directory, patch.dict(self.functions, {
            "web_app_directory": lambda: Path(directory), "available": lambda _path: True,
            "favicon": Mock(return_value=(".png", b"test favicon")),
        }):
            for url in rejected:
                with self.subTest(url=url):
                    self.assertFalse(self.helper["valid_web_url"](url))
                    self.assertIsNone(self.helper["web_app_command"](True, "Editor", url))
                    with self.assertRaisesRegex(self.helper["CatalogError"], "startmenu.web_app_url_invalid"):
                        self.helper["web_app_command"](True, "Editor", url, required=True)
                    self.assertEqual(self.helper["web_app_mutation"](
                        ["create", "--", "Editor", url, "/usr/bin/chromium"]), 2)
                    self.assertEqual(os.listdir(directory), [])
            self.functions["favicon"].assert_not_called()

    def test_web_app_saved_with_a_now_rejected_url_can_still_be_removed(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(self.functions, {
            "web_app_directory": lambda: Path(directory),
        }):
            for url in ("https://[v1.a:b]/", "https://127.1/", "https://example.org/a/../b"):
                with self.subTest(url=url):
                    app_id = self.helper["web_app_id"](url)
                    (Path(directory) / app_id).write_text(
                        "[Desktop Entry]\nType=Application\nName=Old\n"
                        f"X-Swayshell-WebApp=true\nX-Swayshell-WebAppURL={url}\n", encoding="utf-8")
                    self.assertEqual(self.helper["web_app_entries"](), {app_id: "Old"})
                    self.assertEqual(self.helper["web_app_mutation"](["remove", "--", app_id]), 0)
                    self.assertEqual(os.listdir(directory), [])

    def test_web_app_computes_the_window_class_before_writing_anything(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(self.functions, {
            "web_app_directory": lambda: Path(directory) / "applications", "available": lambda _path: True,
            "favicon": Mock(return_value=(".png", b"test favicon")),
            "web_app_window_class": Mock(side_effect=ValueError("no class")),
        }):
            with self.assertRaisesRegex(ValueError, "no class"):
                self.helper["web_app_mutation"](
                    ["create", "--", "Editor", "https://example.org/", "/usr/bin/chromium"])
            self.assertEqual(os.listdir(directory), [])
            self.functions["favicon"].assert_not_called()

    def test_web_app_keeps_the_whole_window_class_of_the_longest_url(self):
        apps = runpy.run_path(str(HELPER.with_name("apps.py")))
        prefix = "https://example.org/"
        url = prefix + "a" * (2048 - len(prefix))
        window_class = f"chrome-example.org__{'a' * (2048 - len(prefix))}-Default"
        with tempfile.TemporaryDirectory() as directory, patch.dict(self.functions, {
            "web_app_directory": lambda: Path(directory) / "applications",
            "available": lambda path: path == "/usr/bin/chromium",
        }):
            self.assertEqual(self.helper["web_app_mutation"](["create", "--", "Long", url, "/usr/bin/chromium"]), 0)
            app_id = self.helper["web_app_id"](url)
            self.assertEqual(self.helper["web_app_entries"](), {app_id: "Long"})
            entry = Path(directory) / "applications" / app_id
            # Discovery drops entries whose program is missing, and the test host may have no browser.
            entry.write_text(entry.read_text(encoding="utf-8").replace("Exec=/usr/bin/chromium", "Exec=/usr/bin/true"),
                             encoding="utf-8")
            found, = apps["discover"]({"HOME": directory, "XDG_DATA_HOME": directory,
                                       "XDG_DATA_DIRS": str(Path(directory) / "none")})
            self.assertEqual(found["startupClass"], window_class)
            # Visible texts keep their own limit.
            self.assertEqual(apps["plain_text"]("n" * 500), "n" * 160)

    def test_web_app_with_a_long_url_and_icon_path_stays_listed(self):
        prefix = "https://example.org/"
        url = prefix + "%41" * ((2048 - len(prefix)) // 3)
        with tempfile.TemporaryDirectory() as directory:
            applications = Path(directory, *["d" * 200] * 8)
            with patch.dict(self.functions, {
                "web_app_directory": lambda: applications, "available": lambda _path: True,
                "favicon": Mock(return_value=(".png", b"test favicon")),
            }):
                self.assertEqual(self.helper["web_app_mutation"](
                    ["create", "--", "Long", url, "/usr/bin/chromium"]), 0)
                app_id = self.helper["web_app_id"](url)
                self.assertGreater((applications / app_id).stat().st_size, 8192)
                self.assertEqual(self.helper["web_app_entries"](), {app_id: "Long"})

    def test_web_app_rejects_a_window_class_another_shortcut_already_claims(self):
        first = "https://example.org/Play"
        colliding = (f"{first}?a=1", f"{first}#b", "https://example.org:8443/Play", "https://example.org/play")
        with tempfile.TemporaryDirectory() as directory, patch.dict(self.functions, {
            "web_app_directory": lambda: Path(directory), "available": lambda path: path == "/usr/bin/chromium",
            "favicon": Mock(return_value=(".png", b"test favicon")),
        }):
            create = self.helper["web_app_mutation"]
            self.assertEqual(create(["create", "--", "First", first, "/usr/bin/chromium"]), 0)
            saved = sorted(os.listdir(directory))
            for url in colliding:
                with self.subTest(url=url):
                    self.assertIsNone(self.helper["web_app_command"](True, "Second", url))
                    with self.assertRaisesRegex(self.helper["CatalogError"], "startmenu.web_app_window_taken"):
                        self.helper["web_app_command"](True, "Second", url, required=True)
                    with patch("sys.stdout", new=io.StringIO()) as output:
                        self.assertEqual(create(["create", "--", "Second", url, "/usr/bin/chromium"]), 1)
                    self.assertIn(self.functions["t"]("startmenu.web_app_window_taken"), output.getvalue())
                    self.assertEqual(sorted(os.listdir(directory)), saved)
            for language in ("es", "en"):
                with self.subTest(language=language), self.functions["using_language"](language):
                    self.assertNotEqual(self.functions["t"]("startmenu.web_app_window_taken"),
                                        "startmenu.web_app_window_taken")
            self.assertEqual(create(["create", "--", "Other", "https://example.org/other", "/usr/bin/chromium"]), 0)

    def test_web_app_rejects_a_window_class_another_application_already_claims(self):
        url = "https://web.whatsapp.com"
        window_class = "chrome-web.whatsapp.com__-Default"
        for place in ("data", "system"):
            with self.subTest(place=place), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                foreign = root / place / "applications" / "mine.desktop"
                foreign.parent.mkdir(parents=True)
                foreign.write_text("[Desktop Entry]\nType=Application\nName=Mine\nExec=/usr/bin/true\n"
                                   f"StartupWMClass={window_class.lower()}\n", encoding="utf-8")
                applications = root / "data" / "applications"
                saved = [foreign.name] if place == "data" else []
                environment = {"HOME": directory, "XDG_DATA_HOME": str(root / "data"),
                               "XDG_DATA_DIRS": str(root / "system")}
                with patch.dict(os.environ, environment), patch.dict(self.functions, {
                    "available": lambda path: path == "/usr/bin/chromium",
                    "favicon": Mock(return_value=(".png", b"test favicon")),
                }):
                    self.assertIsNone(self.helper["web_app_command"](True, "WhatsApp", url))
                    with self.assertRaisesRegex(self.helper["CatalogError"], "startmenu.web_app_window_taken"):
                        self.helper["web_app_command"](True, "WhatsApp", url, required=True)
                    with patch("sys.stdout", new=io.StringIO()) as output:
                        self.assertEqual(self.helper["web_app_mutation"](
                            ["create", "--", "WhatsApp", url, "/usr/bin/chromium"]), 1)
                    self.assertIn(self.functions["t"]("startmenu.web_app_window_taken"), output.getvalue())
                    self.assertEqual(os.listdir(applications), saved)

    def test_web_app_rejects_a_window_class_that_is_another_desktop_file_name(self):
        # The taskbar matches the file name without its extension before any StartupWMClass.
        url = "https://web.whatsapp.com"
        applications = Path(os.environ["XDG_DATA_HOME"]) / "applications"
        applications.mkdir(parents=True)
        foreign = applications / "chrome-web.whatsapp.com__-default.desktop"
        foreign.write_text("[Desktop Entry]\nType=Application\nName=Mine\nExec=/usr/bin/true\n", encoding="utf-8")
        with patch.dict(self.functions, {
            "available": lambda path: path == "/usr/bin/chromium",
            "favicon": Mock(return_value=(".png", b"test favicon")),
        }):
            self.assertIsNone(self.helper["web_app_command"](True, "WhatsApp", url))
            with self.assertRaisesRegex(self.helper["CatalogError"], "startmenu.web_app_window_taken"):
                self.helper["web_app_command"](True, "WhatsApp", url, required=True)
            with patch("sys.stdout", new=io.StringIO()) as output:
                self.assertEqual(self.helper["web_app_mutation"](
                    ["create", "--", "WhatsApp", url, "/usr/bin/chromium"]), 1)
            self.assertIn(self.functions["t"]("startmenu.web_app_window_taken"), output.getvalue())
            self.assertEqual(os.listdir(applications), [foreign.name])

    def test_web_app_is_created_when_no_other_application_claims_its_window_class(self):
        url = "https://web.whatsapp.com"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            system = root / "system" / "applications"
            system.mkdir(parents=True)
            app_id = self.helper["web_app_id"](url)
            # A copy of the entry being created does not compete with itself.
            for name, window_class in (("other.desktop", "other"), (app_id, "chrome-web.whatsapp.com__-Default")):
                (system / name).write_text("[Desktop Entry]\nType=Application\nName=Other\nExec=/usr/bin/true\n"
                                           f"StartupWMClass={window_class}\n", encoding="utf-8")
            environment = {"HOME": directory, "XDG_DATA_HOME": str(root / "data"),
                           "XDG_DATA_DIRS": str(root / "system")}
            with patch.dict(os.environ, environment), patch.dict(self.functions, {
                "available": lambda path: path == "/usr/bin/chromium",
                "favicon": Mock(return_value=(".png", b"test favicon")),
            }):
                create = self.helper["web_app_command"](True, "WhatsApp", url)
                self.assertEqual(self.helper["web_app_mutation"](create[4:]), 0)
                self.assertEqual(self.helper["web_app_entries"](), {app_id: "WhatsApp"})

    def test_web_app_can_be_created_and_found_in_a_symlinked_applications_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "managed"
            target.mkdir(mode=0o700)
            applications = root / "applications"
            applications.symlink_to(target, target_is_directory=True)
            with patch.dict(os.environ, {"XDG_DATA_HOME": directory}), patch.dict(self.functions, {
                "available": lambda path: path == "/usr/bin/chromium",
            }):
                url = "https://example.org/"
                create = self.helper["web_app_command"](True, "Editor", url)
                self.assertEqual(self.helper["web_app_mutation"](create[4:]), 0)
                app_id = self.helper["web_app_id"](url)
                self.assertTrue((target / app_id).is_file())
                self.assertEqual(self.helper["web_app_entries"](), {app_id: "Editor"})
                self.assertTrue(applications.is_symlink())

    def test_web_app_reports_an_unsafe_applications_symlink_target(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "shared"
            target.mkdir()
            target.chmod(0o777)
            (root / "applications").symlink_to(target, target_is_directory=True)
            with patch.dict(os.environ, {"XDG_DATA_HOME": directory}), patch.dict(self.functions, {
                "available": lambda path: path == "/usr/bin/chromium",
            }), patch("builtins.input", side_effect=["Editor", "https://example.org/", ""]), \
                    patch("sys.stdout", new=io.StringIO()) as output:
                self.assertEqual(self.helper["main"](["run", "en", "install-web-apps", ""]), 1)
                self.assertIn("applications directory", output.getvalue())
                self.assertIn("owned by your user", output.getvalue())
                self.assertEqual(list(target.iterdir()), [])

    def test_web_app_reports_a_symlink_target_that_is_not_a_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "file"
            target.touch()
            (root / "applications").symlink_to(target)
            with patch.dict(os.environ, {"XDG_DATA_HOME": directory}), patch.dict(self.functions, {
                "available": lambda path: path == "/usr/bin/fzf",
            }), patch("sys.stdout", new=io.StringIO()) as output:
                self.assertEqual(self.helper["main"](["run", "en", "remove-web-apps", ""]), 1)
                self.assertIn("applications directory", output.getvalue())

    def test_web_app_rejects_a_directory_owned_by_another_user(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "managed"
            target.mkdir(mode=0o700)
            (root / "applications").symlink_to(target, target_is_directory=True)
            with patch.dict(os.environ, {"XDG_DATA_HOME": directory}), patch.dict(self.functions, {
                "available": lambda path: path == "/usr/bin/fzf",
            }), patch("os.getuid", return_value=target.stat().st_uid + 1), patch("sys.stdout", new=io.StringIO()) as output:
                self.assertEqual(self.helper["main"](["run", "en", "remove-web-apps", ""]), 1)
                self.assertIn("owned by your user", output.getvalue())

    def test_web_app_reports_name_url_and_duplicate_errors_in_each_language(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(self.functions, {
            "web_app_directory": lambda: Path(directory), "available": lambda path: path == "/usr/bin/chromium",
            "launcher_icon": lambda page: (".png", b"icon") if page == "https://example.org/" else ("", b""),
        }):
            url, bare = "https://example.org/", "https://bare.example/"
            for page in (url, bare):
                create = ["create", "--", "Editor", page, "/usr/bin/chromium"]
                self.assertEqual(self.helper["web_app_mutation"](create), 0)
            # Left without icon it is not a duplicate yet: it is offered again and says why nothing changed.
            self.assertIsNotNone(self.helper["web_app_command"](True, "Editor", bare))
            with patch("sys.stdout", new=io.StringIO()) as output:
                self.assertEqual(self.helper["web_app_mutation"](create), 1)
            message = self.functions["t"]("startmenu.web_app_icon_missing")
            self.assertNotEqual(message, "startmenu.web_app_icon_missing")
            self.assertEqual(output.getvalue(), message + "\n")
            # The same message covers local and network failures, so it must not blame the site.
            for language, blamed in (("es", "sitio"), ("en", "site")):
                catalog = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
                self.assertNotIn(blamed, catalog["startmenu.web_app_icon_missing"].lower())
            for inputs, spanish, english in (
                (["Editor /"], "nombre del acceso no es válido", "shortcut name is invalid"),
                (["Editor", "http://example.org/"], "URL HTTPS no es válida", "HTTPS URL is invalid"),
                (["Editor", url], "Ya existe un acceso", "A shortcut already exists"),
            ):
                for language, message in (("es", spanish), ("en", english)):
                    with self.subTest(inputs=inputs, language=language), patch("builtins.input", side_effect=[*inputs, ""]), \
                            patch("sys.stdout", new=io.StringIO()) as output:
                        self.assertEqual(self.helper["main"](["run", language, "install-web-apps", ""]), 1)
                        self.assertIn(message, output.getvalue())

    def test_web_app_retry_keeps_the_shortcut_when_its_icon_path_cannot_be_written(self):
        url = "https://example.org/"
        create = ["create", "--", "Editor", url, "/usr/bin/chromium"]
        for folder in ("back\\slash", "control\x01char"):
            with self.subTest(folder=folder), tempfile.TemporaryDirectory() as directory:
                applications = Path(directory, folder)
                icon = Mock(side_effect=[("", b""), (".png", b"icon")])
                with patch.dict(self.functions, {
                    "web_app_directory": Mock(return_value=applications), "available": lambda _path: True,
                    "launcher_icon": icon,
                }):
                    self.assertEqual(self.helper["web_app_mutation"](create), 0)
                    entry = applications / self.helper["web_app_id"](url)
                    before = entry.read_bytes()
                    with patch("sys.stdout", new=io.StringIO()) as output:
                        self.assertEqual(self.helper["web_app_mutation"](
                            ["create", "--", "Renamed", url, "/usr/bin/chromium"]), 1)
                    self.assertEqual(output.getvalue(), self.functions["t"]("startmenu.web_app_icon_missing") + "\n")
                    self.assertEqual(entry.read_bytes(), before)
                    self.assertEqual(list(applications.iterdir()), [entry])

    def test_web_app_operations_run_only_after_terminal_confirmation(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(self.functions, {
            "web_app_directory": lambda: Path(directory), "available": lambda _path: True,
            "favicon": Mock(return_value=(".png", b"test favicon")),
        }), patch("subprocess.run") as run, patch("sys.stdout", new=io.StringIO()) as output:
            name, url = "Editor", "https://example.org/"
            args = self.helper["web_app_command"](True, name, url)
            for answer, count in (("n", 0), ("", 1)):
                with patch("builtins.input", side_effect=[name, url, answer]) as prompt:
                    run.return_value = SimpleNamespace(returncode=0)
                    self.assertEqual(self.helper["execute"]("install-web-apps", ""), 0 if count else None)
                    self.assertEqual(run.call_count, count)
                    self.assertIn("[S/n]", prompt.call_args.args[0])
            run.assert_called_once_with(args, check=False)
            self.assertIn(url, output.getvalue())
            self.functions["favicon"].assert_not_called()

            self.assertEqual(self.helper["web_app_mutation"](args[4:]), 0)
            self.functions["favicon"].assert_called_once()
            desktop = Path(directory) / self.functions["web_app_id"](url)
            icon = desktop.with_name(f".{desktop.name}.png")
            self.assertIn(f"Icon={icon}", desktop.read_text())
            self.assertEqual(icon.read_bytes(), b"test favicon")
            self.assertEqual(icon.stat().st_mode & 0o777, 0o600)
            removal = self.helper["web_app_removals"]()
            with patch.dict(self.functions, {"pick_rows": Mock(return_value=list(removal))}), \
                    patch("builtins.input", side_effect=["n", "s"]):
                run.reset_mock()
                self.assertIsNone(self.helper["execute"]("remove-web-apps", ""))
                run.assert_not_called()
                self.assertEqual(self.helper["execute"]("remove-web-apps", ""), 0)
                run.assert_called_once_with(next(iter(removal.values()))[0], check=False)

    def test_arch_removal_rejects_protected_targets_and_dependencies(self):
        command = self.helper["package_command"]
        probe = Mock()
        with patch.dict(self.functions, {"probe": probe}):
            for name in ("linux", "linux-lts", "linux-zen", "linux-cachyos", "linux-xanmod", "linux-xanmod-headers",
                         "linux-cachyos-docs", "nvidia-dkms", "nvidia-dkms-headers", "nvidia-dkms-docs",
                         "nvidia-dkms-git", "xone-dkms-git", "foo-dkms-bin", "dkms", "linux-firmware-dkms",
                         "linux-firmware-foo-dkms", "linux-firmware-foo-dkms-git", "python3-gobject-base"):
                with self.subTest(name=name):
                    probe.reset_mock()
                    self.assertIsNone(command(ARCH, False, [name], {name}))
                    probe.assert_not_called()
                    probe.return_value = f"foo\n{name}\n"
                    self.assertIsNone(command(ARCH, False, ["foo"], {"foo"}))
            probe.return_value = "bar\n"
            self.assertIsNone(command(ARCH, False, ["foo"], {"foo"}))

    def test_arch_removal_allows_known_non_kernel_packages(self):
        names = ["util-linux", "linuxptp", "linux-firmware", "linux-firmware-amdgpu", "linux-api-headers",
                 "linux-tools", "linux-wifi-hotspot", "linux-enable-ir-emitter"]
        with patch.dict(self.functions, {"probe": Mock(return_value="\n".join(names))}):
            self.assertEqual(self.helper["package_command"](ARCH, False, names, set(names)),
                             ["/usr/bin/sudo", "--", ARCH[0], "-Rns", "--", *names])

    def test_arch_removal_reports_failed_preview_before_and_after_confirmation(self):
        preview = (ARCH[0], "-Rs", "--print", "--print-format", "%n", "--", "foo")
        for codes in ((1,), (0, 1)):
            results = [SimpleNamespace(returncode=code, stdout="foo\n") for code in codes]
            with self.subTest(codes=codes), patch.dict(self.functions, {
                "available": lambda _path: True, "package_context": Mock(return_value=ARCH),
                "package_names": Mock(return_value={"foo"}), "select_packages": Mock(return_value=["foo"]),
            }), patch("sys.stdout", new=io.StringIO()) as output, patch("builtins.input", return_value="y"), \
                    patch("subprocess.run", side_effect=results) as run:
                self.assertEqual(self.helper["execute"]("remove", ""), 1)
                self.assertIn(self.functions["t"]("startmenu.arch_removal_preview_failed"), output.getvalue())
                self.assertNotIn(self.functions["t"]("startmenu.maintenance_unavailable"), output.getvalue())
                self.assertEqual([call.args[0] for call in run.call_args_list], [preview] * len(codes))

    def test_removal_hides_essential_packages_without_hiding_similar_names(self):
        protected = {"sway", "quickshell", "quickshell-git", "kernel-core", "selinux-policy-targeted", "dnf5-plugins",
                     "systemd-resolved", "glibc", "bash", "NetworkManager-wifi", "pacman", "sudo",
                     "libselinux", "python3-dnf", "python3-gobject-base", "python3-pip", "glibc-langpack-en"}
        allowed = {"swaylock-effects", "kerneltools", "systemdgenie", "bashate", "networkmanagerapplet", "editor",
                   "python310"}
        with patch.dict(self.functions, {"probe": Mock(return_value="\n".join(protected | allowed))}):
            for backend in (FEDORA[0], ARCH[0]):
                with self.subTest(backend=backend):
                    self.assertEqual(self.helper["package_names"]((backend, ()), False, user_only=True), allowed)
                    self.assertTrue(self.helper["valid_package"]("quickshell", backend, True))
                    self.assertTrue(self.helper["valid_package"]("python3-gobject-base", backend, True))

    def test_fedora_removal_checks_dnf5_transaction_for_essential_dependencies(self):
        command = self.helper["package_command"]
        context = (FEDORA[0], ())
        table = (
            "Package        Arch     Version           Repository    Size\n"
            "Removing:\n"
            " foo           x86_64   1-1.fc45          updates    1.0 KiB\n"
            "Removing unused dependencies:\n"
            " {dependency}   x86_64   6.18.0-1.fc45     updates    2.0 MiB\n"
            "\nTransaction Summary:\n Removing: 2 packages\n"
        )
        for dependency in ("kernel", "kernel-core", "systemd-udev", "NetworkManager", "glibc\n ",
                           "python3-gobject-base", "kerneltools", None):
            with self.subTest(dependency=dependency), patch("subprocess.run", return_value=SimpleNamespace(
                returncode=1, stdout=table.format(dependency=dependency) if dependency else "",
            )) as run:
                args = command(context, False, ["foo"], {"foo"})
                run.assert_called_once()
                self.assertEqual(run.call_args.args[0], (
                    FEDORA[0], "--no-plugins", "--disable-repo=*",
                    "--color=never", "remove", "--assumeno", "--", "foo",
                ))
                if dependency == "kerneltools":
                    self.assertEqual(args, ["/usr/bin/sudo", "--", FEDORA[0], "--no-plugins",
                                            "--disable-repo=*", "--exclude=kernel,kernel-*", "remove", "--", "foo"])
                else:
                    self.assertIsNone(args)

    def test_picker_uses_fixed_preview_and_supports_multiple_packages(self):
        with patch("subprocess.run", return_value=SimpleNamespace(returncode=0, stdout="foo\nbar\n")) as run:
            self.assertEqual(self.helper["select_packages"](ARCH, True, {"bar", "foo"}), ["foo", "bar"])
            self.assertIn("--multi", run.call_args.args[0])
            self.assertIn("/usr/bin/pacman -Si -- {}", run.call_args.args[0])
            self.assertEqual(run.call_args.kwargs["input"], "bar\nfoo\n")
            self.helper["select_packages"]((ARCH[0], ()), False, {"foo", "Beta", "alpha"})
            self.assertIn("--no-sort", run.call_args.args[0])
            self.assertIn("--preview-window=right,60%,wrap", run.call_args.args[0])
            self.assertEqual(run.call_args.kwargs["input"], "alpha\nBeta\nfoo\n")

    def test_task_manager_runs_btop_without_a_package_manager_or_sudo(self):
        preferred = Mock(return_value="/usr/bin/btop")
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, {
            "XDG_RUNTIME_DIR": home,
        }), patch.dict(self.functions, {
            "trusted_btop": preferred,
            "package_context": Mock(side_effect=AssertionError("unexpected package manager lookup")),
        }), patch("shutil.which") as which, patch("subprocess.run", return_value=Mock(stdout="", returncode=0)) as run:
            self.assertEqual(self.helper["execute"]("task-manager", ""), 0)
            self.assertEqual(self.helper["execute"]("task-manager", "arbitrary"), 2)
        preferred.assert_called_once_with("/usr/bin/btop")
        which.assert_not_called()
        self.assertEqual([call.args[0] for call in run.call_args_list], [["/usr/bin/btop", "--help"], ["/usr/bin/btop"]])

    def test_task_manager_uses_private_profile_and_active_palette(self):
        for modern in (False, True):
            with self.subTest(modern=modern), tempfile.TemporaryDirectory(prefix="task manager ") as directory:
                root = Path(directory)
                user_config = root / "personal" / "btop" / "btop.conf"
                user_config.parent.mkdir(parents=True)
                user_config.write_text("custom settings\n")
                palette = {"base": "#202830", "surface": "#303840", "text": "#e0e8f0", "muted": "#889098",
                           "accent": "#102030", "accentText": "#ffffff", "warning": "#a08060", "critical": "#405060"}
                if modern:
                    palette.update(accent="#702040", accentText="#eeeeee", text="#101010")
                env = {"XDG_CONFIG_HOME": str(user_config.parents[1]), "XDG_DATA_HOME": directory,
                       "XDG_RUNTIME_DIR": directory if modern else "relative"}
                parent = root if modern else root / "swayshell"
                launches = []

                def monitor(argv, *, env, parent=parent, modern=modern, palette=palette, launches=launches,
                            **options):
                    profile = Path(env["XDG_CONFIG_HOME"])
                    self.assertEqual(profile.parent, parent)
                    self.assertEqual(env["XDG_STATE_HOME"], str(profile))
                    self.assertEqual(stat.S_IMODE(profile.stat().st_mode), 0o700)
                    if argv[-1] == "--help":
                        return SimpleNamespace(stdout="-c, --config <file>\n    --themes-dir <dir>\n" if modern else "")
                    config = profile / "btop" / "btop.conf"
                    theme = config.parent / "themes" / "swayshell.theme"
                    expected = ["/usr/bin/btop", "--config", str(config), "--themes-dir", str(theme.parent)]
                    self.assertEqual(argv, expected if modern else ["/usr/bin/btop"])
                    for path in (config, theme):
                        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                        self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
                    settings = dict(line.split(" = ", 1) for line in config.read_text().splitlines())
                    self.assertEqual(settings["color_theme"], '"swayshell.theme"')
                    self.assertEqual(settings["theme_background"], "false")
                    self.assertEqual(settings["force_tty"], "false")
                    self.assertEqual(settings["graph_symbol"], '"braille"')
                    self.assertEqual(settings["update_ms"], "2000")
                    for key in ("rounded_corners", "truecolor", "terminal_sync", "proc_gradient", "proc_colors",
                                "vim_keys", "cpu_invert_lower", "show_uptime", "show_cpu_freq", "show_coretemp"):
                        self.assertEqual(settings[key], "true", key)
                    for preset in settings["presets"].strip('"').split():
                        self.assertEqual({box.split(":")[0] for box in preset.split(",")}, {"cpu", "mem", "net", "proc"})
                    colors = dict(line.split("=", 1) for line in theme.read_text().splitlines())
                    for key in ("div_line", "cpu_box", "mem_box", "net_box", "proc_box"):
                        self.assertEqual(colors[f"theme[{key}]"], json.dumps(palette["muted"]))
                    self.assertEqual(colors["theme[main_bg]"], '""')
                    self.assertEqual(colors["theme[title]"], json.dumps(palette["text"]))
                    self.assertEqual(colors["theme[selected_fg]"], json.dumps(palette["accentText"]))
                    for key in ("hi_fg", "selected_bg", "cpu_start", "used_start", "download_start", "process_start"):
                        self.assertEqual(colors[f"theme[{key}]"], json.dumps(palette["accent"]))
                    self.assertEqual(colors["theme[used_end]"], json.dumps(palette["warning"]))
                    self.assertEqual(colors["theme[cpu_mid]"], '"#583850"' if modern else '"#283848"')
                    launches.append(profile)
                    return SimpleNamespace(returncode=0)

                previous_umask = os.umask(0o022)
                try:
                    with patch.dict(os.environ, env), patch.dict(self.functions, {
                        "task_manager_binary": Mock(return_value="/usr/bin/btop"),
                    }), patch("subprocess.run", side_effect=monitor):
                        self.assertEqual(self.helper["execute"]("task-manager", json.dumps(palette)), 0)
                        palette["accent"] = '#102030"\ntheme_background = true'
                        self.assertEqual(self.helper["execute"]("task-manager", json.dumps(palette)), 2)
                finally:
                    os.umask(previous_umask)
                self.assertEqual(len(launches), 1)
                self.assertFalse(launches[0].exists())
                self.assertEqual(user_config.read_text(), "custom settings\n")

    def test_task_manager_validates_btop_on_path(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            binary = root / "bin" / "btop"
            binary.parent.mkdir()
            binary.parent.chmod(0o700)
            binary.touch()
            binary.chmod(0o700)
            link = root / "btop"
            link.symlink_to(binary)
            real_stat = os.stat

            def fixture_stat(path, *args, **kwargs):
                result = real_stat(path, *args, **kwargs)
                # The test runner's temporary directory can have writable ancestors.
                if str(path) in system_parents:
                    return SimpleNamespace(st_mode=result.st_mode & ~0o022, st_uid=0)
                return result

            system_parents = {str(parent) for parent in root.parents}
            cases = (
                ("safe symlink", str(root), 0o700, 0o700, True),
                ("relative PATH", "bin", 0o700, 0o700, False),
                ("empty PATH", "", 0o700, 0o700, False),
                ("empty PATH entry", os.pathsep, 0o700, 0o700, False),
                ("group-writable directory", str(binary.parent), 0o720, 0o700, False),
                ("symlink to other-writable directory", str(root), 0o702, 0o700, False),
                ("group-writable file", str(binary.parent), 0o700, 0o720, False),
            )
            with chdir(root), patch.dict(self.functions, {"BTOP": str(root / "missing"), "TOP": ""}), \
                    patch("os.stat", side_effect=fixture_stat):
                for case, path, directory_mode, file_mode, launches in cases:
                    with self.subTest(case=case), patch.dict(os.environ, {"PATH": path}), \
                            patch.dict(self.functions, {"run_btop": Mock(return_value=0)}) as functions, \
                            patch("sys.stdout", new=io.StringIO()):
                        binary.parent.chmod(directory_mode)
                        binary.chmod(file_mode)
                        self.assertEqual(self.helper["execute"]("task-manager", ""), 0 if launches else 1)
                        if launches:
                            functions["run_btop"].assert_called_once()
                            self.assertEqual(functions["run_btop"].call_args.args[0], str(binary))
                        else:
                            functions["run_btop"].assert_not_called()

    def test_task_manager_rejects_btop_under_foreign_owned_directory(self):
        binary = Path("/foreign/bin/btop")
        uid = os.getuid()

        def fixture_stat(path, **_kwargs):
            path = Path(path)
            mode = (stat.S_IFREG if path == binary else stat.S_IFDIR) | 0o700
            owner = uid + 1 if path == binary.parents[1] else uid
            return SimpleNamespace(st_mode=mode, st_uid=owner)

        with patch("os.path.realpath", return_value=str(binary)), patch("os.access", return_value=True), \
                patch("os.stat", side_effect=fixture_stat):
            self.assertIsNone(self.helper["trusted_btop"](str(binary)))

    def test_task_manager_distinguishes_interruption_from_execution_failure(self):
        for failure, message in ((KeyboardInterrupt, "maintenance_interrupted"), (OSError, "maintenance_exec_failed")):
            with self.subTest(failure=failure), patch.dict(self.functions, {
                "trusted_btop": Mock(return_value="/usr/bin/btop"),
                "run_btop": Mock(side_effect=failure),
            }), patch("sys.stdout", new=io.StringIO()) as output:
                self.assertEqual(self.helper["execute"]("task-manager", ""), 1)
                self.assertEqual(output.getvalue().strip(), self.functions["t"](f"startmenu.{message}"))

    def test_task_manager_runs_top_when_btop_is_missing(self):
        install = Mock(side_effect=AssertionError("unexpected package installation"))
        with patch.dict(self.functions, {
            "execute": install, "task_manager_binary": Mock(return_value=None),
            "available": Mock(side_effect=lambda path: path == "/usr/bin/top"),
        }), patch("subprocess.run", return_value=Mock(returncode=0)) as run:
            self.assertEqual(self.helper["execute_task_manager"](), 0)
        install.assert_not_called()
        run.assert_called_once_with(["/usr/bin/top"], check=False)

    def test_terminal_closing_messages(self):
        finish = self.helper["finish_terminal"]
        t = self.functions["t"]
        for result, message, expected in ((None, "startmenu.terminal_cancelled", 0),
                                          (0, "startmenu.terminal_completed", 0),
                                          (3, "startmenu.terminal_error", 3)):
            with self.subTest(result=result), patch("builtins.input", return_value="") as wait, \
                    patch("sys.stdout", new=io.StringIO()) as output:
                self.assertEqual(finish(result), expected)
            self.assertEqual(output.getvalue().strip(), t(message, code=result))
            self.assertEqual(wait.called, result is not None)
        self.assertIn("Enter", t("startmenu.terminal_completed"))

    def test_packages_recheck_database_after_terminal_confirmation(self):
        with patch.dict(self.functions, {
            "package_context": Mock(return_value=FEDORA), "available": lambda _path: True,
            "package_names": Mock(side_effect=[{"lutris"}, set()]), "select_packages": Mock(return_value=["lutris"]),
        }), patch("builtins.input", return_value="s"), patch("subprocess.run") as run, patch("sys.stdout", new=io.StringIO()):
            self.assertEqual(self.helper["execute"]("install", ""), 1)
            run.assert_not_called()

    def test_gaming_catalog_requires_actual_availability_and_keeps_ge_last(self):
        probe = Mock(side_effect=lambda executable, *args, **kwargs: {
            "-S": "lutris\n",
            "remotes": "flathub\thttps://dl.flathub.org/repo/\n",
            "info": "app/com.valvesoftware.Steam/x86_64/stable\n",
        }.get(args[0], ""))
        context = Mock(return_value=FEDORA)
        names = Mock(return_value={"lutris"})
        with patch.dict(self.functions, {
            "package_context": context, "package_names": names, "probe": probe, "available": lambda _path: True,
        }):
            catalog = self.helper["gaming_catalog"]
            fedora = catalog()
            self.assertEqual(list(fedora), [
                "steam", "lutris", "battlenet", "run-exe", "proton-ge", "corsair-hub",
                "xbox-cloud-gaming", "geforce-now", "heroic", "roblox",
            ])
            self.assertEqual(fedora["steam"][0], [
                "/usr/bin/flatpak", "install", "--user", "--from",
                "https://dl.flathub.org/repo/appstream/com.valvesoftware.Steam.flatpakref",
            ])
            self.assertTrue(fedora["lutris"])
            self.assertEqual(fedora["battlenet"], (
                ["/usr/bin/lutris", "lutris:battlenet"], "startmenu.source_lutris_battlenet",
            ))
            self.assertEqual(fedora["run-exe"], (
                ["/usr/bin/python3", "-IB", str(HELPER.with_name("exe_handler.py")), "open"], "startmenu.source_umu"))
            self.assertTrue(fedora["proton-ge"][0][-1].endswith(".Proton-GE//stable"))
            context.return_value = ARCH
            with patch.dict(self.functions, {"available": lambda path: not str(path).endswith("/umu-run")}):
                arch = catalog()
            self.assertTrue(arch["lutris"])
            self.assertTrue(arch["battlenet"])
            self.assertIsNone(arch["run-exe"])
        with patch.dict(self.functions, {"available": lambda _path: False, "package_context": lambda _install: None}):
            self.assertFalse(any(self.helper["gaming_catalog"]().values()))

    def test_battlenet_requires_lutris_and_reports_missing_message(self):
        with patch.dict(self.functions, {"available": lambda path: path == "/usr/bin/lutris"}):
            self.assertEqual(
                self.helper["gaming_catalog"]("battlenet")["battlenet"],
                (["/usr/bin/lutris", "lutris:battlenet"], "startmenu.source_lutris_battlenet"),
            )
        for installed in (True, False):
            with patch.dict(self.functions, {
                "distribution": lambda: "fedora", "manager": lambda: "fedora",
                "available": lambda path, present=installed: present and path == "/usr/bin/lutris",
                "probe": lambda *_args, **_kwargs: "",
            }):
                self.assertEqual(self.helper["capabilities"]()["lutris"], installed)
            with patch.dict(self.functions, {
                "available": lambda path, present=installed: present and path == "/usr/bin/lutris",
                "package_context": lambda _installing: None,
            }), patch("sys.stdout", new=io.StringIO()) as output:
                self.assertEqual(self.helper["main"](["gaming"]), 0)
                self.assertEqual(json.loads(output.getvalue())["battlenet"], installed)
        with patch.dict(self.functions, {"available": lambda _path: False}), \
                patch("os.geteuid", return_value=1000), patch("subprocess.run") as run:
            self.assertIsNone(self.helper["gaming_catalog"]("battlenet")["battlenet"])
            self.assertEqual(self.helper["execute"]("battlenet", "extra"), 2)
            for language, message in (
                ("es", "Instala Lutris desde los repositorios de paquetes de tu sistema."),
                ("en", "Install Lutris from your system’s package repositories."),
            ):
                with self.subTest(language=language), patch("builtins.input", return_value="") as pause, \
                        patch("sys.stdout", new=io.StringIO()) as output:
                    self.assertEqual(self.helper["main"](["run", language, "battlenet", ""]), 1)
                    self.assertIn(message, output.getvalue())
                    pause.assert_called_once_with()
            run.assert_not_called()

    def test_battlenet_confirmation_and_fixed_arguments(self):
        args = ["/usr/bin/lutris", "lutris:battlenet"]
        for answer, tty, should_run in (("", True, True), ("s", True, True), ("yes", True, True),
                                        ("n", True, False), ("continuar", True, False),
                                        (EOFError(), True, False), ("", False, False)):
            with (
                self.subTest(answer=answer, tty=tty),
                patch.dict(self.functions, {"available": lambda path: path == "/usr/bin/lutris"}),
                patch("sys.stdin.isatty", return_value=tty),
                patch("builtins.input", side_effect=[answer]) as prompt,
                patch("sys.stdout", new=io.StringIO()) as output,
                patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run,
            ):
                self.assertEqual(self.helper["execute"]("battlenet", ""), 0 if should_run else None)
                text = output.getvalue()
                for fragment in ("Battle.net", "lutris.net", "Blizzard", "/usr/bin/lutris lutris:battlenet"):
                    self.assertIn(fragment, text)
                self.assertNotIn("sudo", text)
                if tty:
                    prompt.assert_called_once_with("¿Continuar? [S/n] ")
                else:
                    prompt.assert_not_called()
                if should_run:
                    run.assert_called_once_with(args, check=False)
                else:
                    run.assert_not_called()
        lutris_present = iter([True, False])
        with (
            patch.dict(self.functions, {
                "available": lambda path: next(lutris_present) if path == "/usr/bin/lutris" else False,
            }),
            patch("builtins.input", return_value=""),
            patch("sys.stdout", new=io.StringIO()),
            patch("subprocess.run") as run,
        ):
            self.assertEqual(self.helper["execute"]("battlenet", ""), 1)
            run.assert_not_called()

    def test_gaming_entries_keep_their_order_and_plain_descriptions(self):
        panel = HELPER.with_name("Panel.qml").read_text(encoding="utf-8")
        games_block = panel[panel.index("readonly property var installGames:"):panel.index("readonly property var themeOptions:")]
        games = [
            "steam", "heroic", "lutris", "battlenet", "roblox",
            "xbox-cloud-gaming", "geforce-now", "proton-ge", "corsair-hub",
        ]
        positions = [games_block.index(f'"{game}", "startmenu.game_') for game in games]
        self.assertEqual(positions, sorted(positions))
        self.assertEqual(games_block.count('", "startmenu.game_'), len(games))
        self.assertIn('I18n.t("startmenu.game_" + entry.id.replace(/-/g, "_") + "_description")', games_block)
        compatibility_block = panel[panel.index("        compatibility: ["):panel.index("        remove: [")]
        self.assertIn('{description: I18n.t("startmenu.game_proton_ge_description")}', compatibility_block)
        for language in ("en", "es"):
            catalog = json.loads((HELPER.parents[3] / "i18n" / f"{language}.json").read_text(encoding="utf-8"))
            for game in games:
                text = catalog[f"startmenu.game_{game.replace('-', '_')}_description"]
                # The row shows a single elided line.
                self.assertTrue(0 < len(text) <= 37, (language, game, text))

    def test_battlenet_present_in_panel_and_i18n_catalogs(self):
        root = HELPER.parents[3]
        panel = HELPER.with_name("Panel.qml").read_text(encoding="utf-8")
        games_block = panel[panel.index("readonly property var installGames:"):panel.index("readonly property var choices:")]
        self.assertIn('appItem("battlenet", "startmenu.game_battlenet",', games_block)
        self.assertIn('appItem("corsair-hub", "startmenu.game_corsair_hub",', games_block)
        self.assertIn('item("proton-ge"', games_block)
        self.assertLess(games_block.index('"battlenet"'), games_block.index('"corsair-hub"'))
        self.assertIn('entry.id === "battlenet"', panel)
        self.assertIn("!maintenanceData.lutris", panel)
        self.assertIn('"startmenu.lutris_missing"', panel)
        self.assertNotIn("lutris:battlenet", panel)
        for language in ("es", "en"):
            catalog = json.loads((root / f"i18n/{language}.json").read_text(encoding="utf-8"))
            with self.subTest(language=language):
                for key in ("startmenu.game_battlenet", "startmenu.lutris_missing", "startmenu.source_lutris_battlenet"):
                    self.assertTrue(catalog.get(key), key)
                self.assertIn("Battle.net", catalog["startmenu.game_battlenet"])
                self.assertIn("lutris.net", catalog["startmenu.source_lutris_battlenet"])
                self.assertIn("Blizzard", catalog["startmenu.source_lutris_battlenet"])

    def test_steam_install_uses_a_flatpakref_without_querying_remotes(self):
        with patch.dict(self.functions, {"available": lambda _path: True, "probe": Mock(return_value="")}):
            args, _source = self.helper["gaming_catalog"]("steam")["steam"] or ([], "")
            self.assertEqual(args[-2:], [
                "--from", "https://dl.flathub.org/repo/appstream/com.valvesoftware.Steam.flatpakref",
            ])
            self.functions["probe"].assert_not_called()

    def test_proton_ge_uses_the_flathub_scope_with_steam_installed(self):
        for remote_scopes, steam_scope in (
            ({"--user"}, "--user"), ({"--system"}, "--system"), ({"--user", "--system"}, "--system"),
            ({"--system"}, "--user"),
        ):
            def probe(_program, operation, scope, *_options, remote_scopes=remote_scopes, steam_scope=steam_scope):
                if operation == "remotes" and scope in remote_scopes:
                    return "flathub https://dl.flathub.org/repo\n"
                if operation == "info" and scope == steam_scope:
                    return "app/com.valvesoftware.Steam/x86_64/stable\n"
                return ""

            with self.subTest(remote_scopes=remote_scopes, steam_scope=steam_scope), patch.dict(self.functions, {
                "available": lambda _path: True, "probe": probe,
            }):
                entry = self.helper["gaming_catalog"]("proton-ge")["proton-ge"]
                if steam_scope not in remote_scopes:
                    self.assertIsNone(entry)
                else:
                    self.assertIsNotNone(entry)
                    args, source = entry
                    self.assertEqual(args[2], steam_scope)
                    self.assertEqual(source, "startmenu.source_flathub" if steam_scope == "--user"
                                     else "startmenu.source_flathub_system")

    def test_proton_ge_requires_its_own_consent_and_the_general_confirmation(self):
        args = ["/usr/bin/flatpak", "install", "--user", "flathub", "steam-proton-extension"]
        cases = ((["n"], True, False), ([EOFError()], True, False), (["", "NO"], True, False),
                 (["", EOFError()], True, False), (["", ""], True, True),
                 (["continuar"], True, False), (["sí", "continuar"], True, False),
                 (["sí", "yes"], True, True), ([], False, False))
        for answers, tty, should_run in cases:
            with (
                self.subTest(answers=answers, tty=tty),
                patch.dict(self.functions, {"gaming_catalog": lambda _action: {"proton-ge": (args, "startmenu.source_flathub")}}),
                patch("sys.stdin.isatty", return_value=tty),
                patch("builtins.input", side_effect=answers) as confirm,
                patch("sys.stdout", new=io.StringIO()) as output,
                patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run,
            ):
                self.assertEqual(self.helper["execute"]("proton-ge", ""), 0 if should_run else None)
                self.assertEqual(run.call_count, int(should_run))
                self.assertEqual(confirm.call_count, len(answers))
                if tty:
                    self.assertIn("no oficial", confirm.call_args_list[0].args[0])
                self.assertIn("comunitaria", output.getvalue())

    def test_windows_program_confirmation(self):
        target = Path(self.enterContext(tempfile.TemporaryDirectory())) / "example.exe"
        target.touch()
        args = [str(HELPER.with_name("run-exe.sh"))]
        for answer, tty, should_run in (("", True, True), ("s", True, True),
                                        ("continuar", True, False), ("no", True, False),
                                        (EOFError(), True, False), ("", False, False)):
            with (
                self.subTest(answer=answer, tty=tty),
                patch.dict(self.functions, {
                    "gaming_catalog": lambda _action: {"run-exe": (args, "startmenu.source_umu")},
                    "ensure_component": Mock(return_value=0),
                    "select_executable": lambda: str(target),
                }),
                patch.object(self.functions["exe_thumbnail"], "registered", return_value=True),
                patch("sys.stdin.isatty", return_value=tty),
                patch("builtins.input", side_effect=[answer]) as confirm,
                patch("sys.stdout", new=io.StringIO()),
                patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run,
            ):
                self.assertEqual(self.helper["execute"]("run-exe", ""), 0 if should_run else None)
                if tty:
                    confirm.assert_called_once_with("¿Continuar? [S/n] ")
                else:
                    confirm.assert_not_called()
                if should_run:
                    run.assert_called_once_with([*args, str(target)], check=False)
                else:
                    run.assert_not_called()

    def test_windows_installer_prepares_umu_and_picker_before_opening_an_msi(self):
        installer = Path(self.enterContext(tempfile.TemporaryDirectory())) / "Windows Installer.MSI"
        installer.touch()
        prepare = Mock(return_value=0)
        select = Mock(return_value=installer)
        with patch.dict(self.functions, {"ensure_component": prepare, "select_executable": select,
                                         "available": lambda path: path == "/usr/bin/umu-run"}), \
                patch.object(self.functions["exe_thumbnail"], "registered", return_value=True), \
                patch("builtins.input", return_value=""), patch("sys.stdout", new=io.StringIO()), \
                patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
            self.assertEqual(self.helper["execute"]("run-exe", ""), 0)
            self.assertEqual([call.args for call in prepare.call_args_list], [("umu",), ("icoutils",), ("fzf",)])
            run.assert_called_once_with(
                ["/usr/bin/python3", "-IB", str(HELPER.with_name("exe_handler.py")), "open", str(installer)], check=False)
            select.reset_mock()
            prepare.return_value = None
            self.assertIsNone(self.helper["execute"]("run-exe", ""))
            select.assert_not_called()

    def test_run_exe_can_register_and_remove_the_thumbnailer_only_after_confirmation(self):
        helper = self.functions["exe_thumbnail"]
        target = Path(self.enterContext(tempfile.TemporaryDirectory())) / "example.exe"
        target.touch()
        select = Mock(return_value=target)
        configure = Mock(side_effect=[None, 0])
        with patch.dict(self.functions, {"ensure_component": Mock(return_value=0),
                                         "configure_exe_thumbnail": configure, "select_executable": select}), \
                patch.object(helper, "registered", return_value=False):
            self.assertIsNone(self.helper["execute_game"]("run-exe"))
            configure.assert_called_once_with(True)
            select.assert_not_called()
        with patch.object(helper, "registered", return_value=True), \
                patch.dict(self.functions, {"gaming_removal": Mock(return_value=None),
                                         "pick_removal": lambda entries: next(iter(entries))}), \
                patch("sys.stdin.isatty", return_value=True), \
                patch("builtins.input", side_effect=["n", ""]), patch("sys.stdout", new=io.StringIO()), \
                patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
            self.assertIsNone(self.helper["execute_gaming_removal"]())
            run.assert_not_called()
            self.assertEqual(self.helper["execute_gaming_removal"](), 0)
            argv = run.call_args.args[0]
            self.assertEqual(argv[-1], "remove")
            self.assertEqual(Path(argv[-2]).name, "exe_thumbnail.py")

    def test_flatpak_app_list_sanitizes_metadata_and_requires_an_offered_ref(self):
        ref = "app/org.example.PrettyViewer/x86_64/stable"
        other = "app/org.example.AnotherApp/x86_64/stable"
        with patch.dict(self.functions, {
            "flathub_scope": lambda: "--user",
            "probe": Mock(return_value=f"{ref}\tPretty Viewer\tView images\n"
                          f"{other}\torg.example.AnotherApp\tAnother tool\n"
                          "app/org.example.Other/../../\tInvalid\tInvalid\n"),
        }), patch("builtins.input", return_value=""), patch("sys.stdout", new=io.StringIO()), \
                patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
            entries = self.helper["flatpak_install_entries"]()
            self.assertEqual(entries, {other: {"ref": other, "name": "Another App", "summary": "Another tool"},
                                       ref: {"ref": ref, "name": "Pretty Viewer", "summary": "View images"}})
            self.assertEqual(self.helper["execute"]("install-flatpak-app", "app/org.example.Unknown/x86_64/stable"), 2)
            run.assert_not_called()
            self.assertEqual(self.helper["execute"]("install-flatpak-app", ref), 0)
            run.assert_called_once_with(["/usr/bin/flatpak", "install", "--user", "--", "flathub", ref], check=False)

    def test_roblox_install_displays_warning_and_requires_consent(self):
        ref = "app/org.vinegarhq.Sober//stable"
        cases = (
            ("es", "--user", "Sober es un cliente no oficial de terceros para Roblox en Linux."),
            ("en", "--system", "Sober is an unofficial third-party Roblox client for Linux."),
        )
        for language, scope, warning in cases:
            with self.subTest(language=language, scope=scope), patch.dict(self.functions, {
                "available": lambda path: path == "/usr/bin/flatpak",
                "flathub_scope": lambda *, scope=scope: scope,
                "has_foot_parent": lambda: True,
            }), patch("os.geteuid", return_value=1000), patch("sys.stdout", new_callable=io.StringIO) as output, \
                    patch("builtins.input", side_effect=["n", "", ""]), \
                    patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
                args = ["/usr/bin/flatpak", "install", scope, "--", "flathub", ref]
                entry = self.helper["gaming_catalog"]("roblox")["roblox"]
                self.assertIsNotNone(entry)
                self.assertEqual(entry[0], args)
                main = self.helper["main"]
                self.assertEqual(main(["run-floating", language, "roblox", ""]), 0)
                self.assertIn(" ".join(args), output.getvalue())
                self.assertIn(warning, output.getvalue())
                run.assert_not_called()
                self.assertEqual(main(["run-floating", language, "roblox", ""]), 0)
                run.assert_called_once_with(args, check=False)

    def test_roblox_removal_lists_only_installed_scope_and_requires_consent(self):
        ref = "app/org.vinegarhq.Sober//stable"
        with patch.dict(self.functions, {
            "available": lambda path: path == "/usr/bin/flatpak",
            "probe": lambda *args: "app/org.vinegarhq.Sober/x86_64/stable"
            if args[1:] == ("info", "--system", "--show-ref", "--", ref) else "",
            "package_context": lambda _installing: None,
        }), patch("builtins.input", side_effect=["1", "n", "1", ""]), \
                patch("sys.stdout", new_callable=io.StringIO) as output, \
                patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
            args = ["/usr/bin/flatpak", "uninstall", "--system", "--", ref]
            remove = self.helper["execute"]
            self.assertIsNone(remove("remove-gaming", ""))
            self.assertIn("1. Roblox (Sober)", output.getvalue())
            self.assertIn(" ".join(args), output.getvalue())
            run.assert_not_called()
            self.assertEqual(remove("remove-gaming", ""), 0)
            run.assert_called_once_with(args, check=False)

    def test_gaming_removal_only_runs_selected_install_scope_after_consent(self):
        steam = self.helper["GAMING_FLATPAKS"]["steam"]
        with patch.dict(self.functions, {
            "available": lambda path: path == "/usr/bin/flatpak",
            "probe": lambda *args: steam if args[1:3] == ("info", "--user") and args[-1] == steam else "",
        }), patch("builtins.input", side_effect=["1", "n", "1", ""]), patch("sys.stdout", new=io.StringIO()), \
                patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
            remove = self.helper["execute"]
            self.assertIsNone(remove("remove-gaming", ""))
            run.assert_not_called()
            self.assertEqual(remove("remove-gaming", ""), 0)
            run.assert_called_once_with(["/usr/bin/flatpak", "uninstall", "--user", "--", steam], check=False)

    def test_remove_inventory_only_lists_installed_entries(self):
        flatpak = self.helper["FLATPAK"]
        telegram = "app/org.telegram.desktop/x86_64/stable"
        example_game = "app/" + self.helper["HEROIC"] + "/x86_64/stable"
        flatpaks = {("--user", ref): ([flatpak, "uninstall", "--user", "--", ref], "")
                    for ref in (telegram, example_game)}
        with patch.dict(self.functions, {
            "package_context": lambda _installing: ARCH,
            "package_names": lambda *_args, **_kwargs: {"mise", "umu-launcher"},
            "foreign_package_names": lambda: {"example"},
            "flatpak_catalog": lambda _installing: flatpaks,
            "web_app_entries": dict,
            "gaming_removal": lambda *_args: None,
            "ai_removal_command": lambda name: ["npm", "uninstall"] if name == "pi" else None,
            "localsend_removal": lambda _scope: None,
            "tool_removal": lambda *_args: None,
            "removable_tools": lambda: {"gimp", "jq"},
            "removable_modules": lambda _directory: {},
        }), patch.object(self.functions["exe_thumbnail"], "registered", return_value=False), \
                patch.object(self.functions["windows_vm"], "read_state", return_value=None):
            inventory = self.helper["removal_inventory"]()
        self.assertEqual(inventory["messaging"], ["telegram"])
        self.assertEqual(inventory["gaming"], ["heroic"])
        self.assertEqual(inventory["ai"], ["pi"])
        self.assertEqual(inventory["development"], ["jq"])
        self.assertEqual(inventory["creation"], ["gimp"])
        for key in ("packages", "user_packages", "flatpak", "aur", "mise", "umu_launcher"):
            self.assertTrue(inventory[key], key)
        for key in ("web_apps", "proton_ge", "run_exe", "wine", "windows_vm", "localsend", "bitwarden", "rustdesk", "modules"):
            self.assertFalse(inventory[key], key)

    def test_native_removals_require_visible_confirmation_and_recheck(self):
        main = self.helper["main"]
        for action, package in self.helper["NATIVE_REMOVALS"].items():
            with self.subTest(action=action):
                args = ["/usr/bin/sudo", "--", "/usr/bin/pacman", "-R", "--", package]
                names = Mock(return_value={package})
                with patch.dict(self.functions, {
                    "package_context": lambda _installing: ARCH,
                    "package_names": names,
                    "available": lambda executable: executable == "/usr/bin/sudo",
                    "probe": lambda *_args, package=package, **_kwargs: package,
                    "has_foot_parent": lambda: True,
                }), patch("builtins.input", side_effect=["n", "", "", "", ""]), \
                        patch("sys.stdout", new=io.StringIO()) as output, \
                        patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
                    self.assertEqual(main(["run", "en", action, ""]), 2)
                    self.assertEqual(main(["run-floating", "en", action, "--other"]), 2)
                    self.assertEqual(main(["run-floating", "en", action, ""]), 0)
                    self.assertIn(" ".join(args), output.getvalue())
                    run.assert_not_called()
                    names.side_effect = [{package}, set()]
                    self.assertEqual(main(["run-floating", "en", action, ""]), 1)
                    run.assert_not_called()
                    names.side_effect = None
                    self.assertEqual(main(["run-floating", "en", action, ""]), 0)
                    run.assert_called_once_with(args, check=False)

    def test_umu_removal_covers_zipapp_and_installed_package_with_one_confirmation(self):
        zipapp = Path(self.enterContext(tempfile.TemporaryDirectory())) / "umu-run"
        payload = b"test zipapp"
        zipapp.write_bytes(payload)
        zipapp.chmod(0o700)
        remove_zipapp = ["/usr/bin/sudo", "--", "/usr/bin/rm", "-f", "--", str(zipapp)]
        remove_package = ["/usr/bin/sudo", "--", "/usr/bin/dnf5", "remove", "--", "umu-launcher"]
        main = self.helper["main"]
        with patch.dict(self.functions, {
            "UMU_ZIPAPP": str(zipapp),
            "UMU_ZIPAPP_EXECUTABLE_SHA256": hashlib.sha256(payload).hexdigest(),
            "native_removal": Mock(side_effect=[None, None, remove_package, remove_package]),
            "has_foot_parent": lambda: True,
            "available": lambda path: path in ("/usr/bin/sudo", "/usr/bin/rm", str(zipapp)),
        }), patch("builtins.input", side_effect=["yes", "", "yes", ""]) as prompt, \
                patch("sys.stdout", new_callable=io.StringIO) as output, \
                patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
            self.assertEqual(main(["run-floating", "en", "remove-umu-launcher", ""]), 0)
            run.assert_called_once_with(remove_zipapp, check=False)
            run.reset_mock()
            self.assertEqual(main(["run-floating", "en", "remove-umu-launcher", ""]), 0)
            self.assertEqual([call.args[0] for call in run.call_args_list], [remove_package, remove_zipapp])
            self.assertIn(" ".join(remove_zipapp), output.getvalue())
            self.assertIn(" ".join(remove_package), output.getvalue())
            self.assertEqual(sum(bool(call.args and call.args[0]) for call in prompt.call_args_list), 2)

    def test_umu_removal_ignores_foreign_files_and_symlinks(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        zipapp = directory / "umu-run"
        foreign = b"unrelated file"
        zipapp.write_bytes(foreign)
        official = directory / "official"
        official.write_bytes(b"test zipapp")
        with patch.dict(self.functions, {
            "UMU_ZIPAPP": str(zipapp),
            "UMU_ZIPAPP_EXECUTABLE_SHA256": hashlib.sha256(official.read_bytes()).hexdigest(),
            "package_context": lambda _installing: None,
            "native_removal": lambda _package: None,
            "flatpak_catalog": lambda _installing: {},
            "web_app_entries": dict,
            "gaming_removal": lambda *_args: None,
            "ai_removal_command": lambda _name: None,
            "localsend_removal": lambda _scope: None,
            "tool_removal": lambda *_args: None,
            "removable_modules": lambda _directory: {},
            "has_foot_parent": lambda: True,
            "available": lambda _path: True,
        }), patch("builtins.input", return_value="yes"), patch("os.geteuid", return_value=1000), \
                patch("sys.stdout", new_callable=io.StringIO), patch("subprocess.run") as run:
            for target in (None, official):
                with self.subTest(target=target):
                    if target:
                        zipapp.unlink()
                        zipapp.symlink_to(target)
                    self.assertFalse(self.helper["removal_inventory"]()["umu_launcher"])
                    self.assertEqual(self.helper["main"](["run-floating", "en", "remove-umu-launcher", ""]), 1)
                    run.assert_not_called()
                    self.assertEqual(zipapp.read_bytes(), official.read_bytes() if target else foreign)

    def test_umu_removal_rechecks_zipapp_after_native_removal(self):
        zipapp = Path(self.enterContext(tempfile.TemporaryDirectory())) / "umu-run"
        payload = b"test zipapp"
        zipapp.write_bytes(payload)
        remove_package = ["/usr/bin/sudo", "--", "/usr/bin/dnf5", "remove", "--", "umu-launcher"]

        def remove_native(*_args, **_kwargs):
            zipapp.write_bytes(b"replacement file")
            return SimpleNamespace(returncode=0)

        with patch.dict(self.functions, {
            "UMU_ZIPAPP": str(zipapp),
            "UMU_ZIPAPP_EXECUTABLE_SHA256": hashlib.sha256(payload).hexdigest(),
            "native_removal": lambda _package: remove_package,
            "has_foot_parent": lambda: True,
            "available": lambda _path: True,
        }), patch("builtins.input", return_value="yes"), patch("os.geteuid", return_value=1000), \
                patch("sys.stdout", new_callable=io.StringIO), \
                patch("subprocess.run", side_effect=remove_native) as run:
            self.assertEqual(self.helper["main"](["run-floating", "en", "remove-umu-launcher", ""]), 1)
        run.assert_called_once_with(remove_package, check=False)
        self.assertEqual(zipapp.read_bytes(), b"replacement file")

    def test_remove_aur_uses_only_removable_foreign_packages(self):
        foreign = self.helper["foreign_package_names"]
        select = Mock(return_value=["example"])
        probe = Mock(side_effect=["example\nlinux-zen\n--invalid\n", "example\n", "example\n", "foreign\n"])
        with patch.dict(self.functions, {
            "distribution": lambda: "arch",
            "package_context": lambda _installing: ARCH, "available": lambda _path: True,
            "select_packages": select, "probe": probe,
        }), patch("builtins.input", return_value=""), patch("sys.stdout", new=io.StringIO()) as output, \
                patch("subprocess.run") as run:
            self.assertEqual(foreign(), {"example"})
            self.assertEqual(self.helper["execute"]("remove-aur", ""), 1)
            select.assert_called_once_with(ARCH, False, {"example"})
            self.assertIn("/usr/bin/pacman -Rns -- example", output.getvalue())
            run.assert_not_called()

    def test_compatibility_removals_confirm_proton_and_thumbnail_commands(self):
        flatpak = self.helper["FLATPAK"]
        proton = self.helper["GAMING_FLATPAKS"]["proton-ge"]
        with patch.dict(self.functions, {
            "available": lambda path: path == flatpak,
            "probe": lambda *args: proton if args[1:3] == ("info", "--system") else "",
        }), patch.object(self.functions["exe_thumbnail"], "registered", return_value=True), \
                patch("builtins.input", side_effect=["n", "", "n", ""]), \
                patch("sys.stdout", new=io.StringIO()) as output, \
                patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
            for action in ("remove-proton-ge", "remove-run-exe"):
                with self.subTest(action=action):
                    self.assertIsNone(self.helper["execute"](action, ""))
                    run.assert_not_called()
                    self.assertEqual(self.helper["execute"](action, ""), 0)
                    args = run.call_args.args[0]
                    if action == "remove-proton-ge":
                        self.assertEqual(args, [flatpak, "uninstall", "--system", "--", proton])
                    else:
                        self.assertEqual((Path(args[-2]).name, args[-1]), ("exe_thumbnail.py", "remove"))
                    self.assertNotIn("shell", run.call_args.kwargs)
                    run.reset_mock()
            self.assertEqual(output.getvalue().count("Comando · "), 4)

    def test_remove_local_module_shows_archive_command_before_confirming(self):
        with patch.dict(self.functions, {
            "removable_modules": lambda _directory: {"Example": ("example", False)},
            "pick_removal": lambda _entries: "Example",
        }), patch("builtins.input", side_effect=["n", ""]), patch("sys.stdout", new=io.StringIO()) as output, \
                patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
            args = ["/usr/bin/python3", "-B", str(HELPER), "module-archive", "--", "example"]
            self.assertIsNone(self.helper["execute_module_removal"]())
            self.assertIn(" ".join(args), output.getvalue())
            run.assert_not_called()
            self.assertEqual(self.helper["execute_module_removal"](), 0)
            run.assert_called_once_with(args, check=False)

    def test_module_removal_archives_user_modules_and_rolls_back_on_failed_apply(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        directory = root / "modules"
        directory.mkdir(mode=0o700)
        module = directory / "optional-example"
        module.mkdir(mode=0o700)
        (module / "keep.txt").write_text("module files")
        (directory / "symlinked").symlink_to(module, target_is_directory=True)
        archive = self.helper["archive_module"]
        with patch("subprocess.run", side_effect=[SimpleNamespace(returncode=1), SimpleNamespace(returncode=0)]) as run, \
                patch("sys.stdout", new=io.StringIO()):
            self.assertRaises(self.helper["CatalogError"], archive, directory, "startmenu")
            self.assertRaises(self.helper["CatalogError"], archive, directory, "symlinked")
            run.assert_not_called()
            self.assertEqual(archive(directory, module.name), 1)
            self.assertTrue(module.is_dir())
            self.assertEqual(list(directory.glob(".removed-*")), [])
            self.assertEqual(archive(directory, module.name), 0)
            self.assertFalse(module.exists())
            backup, = directory.glob(".removed-*")
            self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o700)
            self.assertEqual((backup / module.name / "keep.txt").read_text(), "module files")

    def test_core_modules_are_protected_from_removal(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        directory = root / "modules"
        directory.mkdir(mode=0o700)
        core = {"startmenu", "workspaces", "power", "settings", "clock", "about", "quicksettings"}
        self.assertTrue(core <= self.helper["CORE_MODULES"])
        removable = {name for name, _ in self.helper["removable_modules"](directory).values()}
        self.assertTrue(removable.isdisjoint(core))
        archive = self.helper["archive_module"]
        with patch("subprocess.run") as run:
            for name in sorted(core):
                with self.subTest(module=name):
                    self.assertRaises(self.helper["CatalogError"], archive, directory, name)
            run.assert_not_called()

    def test_pi_ai_install_uses_fixed_npm_argv_in_floating_terminal_after_confirmation(self):
        self.assertEqual(self.helper["AI_TOOLS"]["pi"], ("pi", "npm", "@earendil-works/pi-coding-agent"))
        self.assertEqual(self.helper["AI_URLS"]["pi"], "https://pi.dev/")
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        npm = "/usr/bin/npm"
        expected = [npm, "install", "-g", "--ignore-scripts", "--include=optional", "--prefix",
                    str(home / ".local"), "@earendil-works/pi-coding-agent"]
        with patch.object(Path, "home", return_value=home), patch("os.geteuid", return_value=1000), \
                patch("shutil.which", side_effect=lambda name: npm if name == "npm" else None), \
                patch.dict(self.functions, {
                    "available": lambda path: str(path) in {"/usr/bin/foot", "/usr/bin/systemd-run", npm},
                    "has_foot_parent": lambda: True,
                }), patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
            with patch("sys.stdout", new_callable=io.StringIO):
                self.assertEqual(self.helper["main"](["run", "es", "install-ai", "pi"]), 0)
            run.assert_not_called()
            with patch.dict(self.functions, {"has_foot_parent": lambda: False}), \
                    patch("sys.stdout", new_callable=io.StringIO):
                self.assertEqual(self.helper["main"](["run-floating", "es", "install-ai", "pi"]), 0)
            run.assert_not_called()
            for language, prompt_text in (("es", "¿Instalar Pi? [S/n] "), ("en", "Install Pi? [Y/n] ")):
                for answer, should_run in (("n", False), ("", True)):
                    with self.subTest(language=language, answer=answer), \
                            patch("builtins.input", side_effect=[answer, ""]) as prompt, \
                            patch("sys.stdout", new_callable=io.StringIO) as output:
                        self.assertEqual(self.helper["main"](["run-floating", language, "install-ai", "pi"]), 0)
                        self.assertEqual(prompt.call_args_list[0].args[0], prompt_text)
                        self.assertIn("@earendil-works/pi-coding-agent", output.getvalue())
                        if should_run:
                            run.assert_called_once_with(expected, check=False)
                        else:
                            run.assert_not_called()
                        run.reset_mock()
            pi_bin = home / ".local/bin/pi"
            with patch.dict(self.functions, {
                "available": lambda path: str(path) in {npm, str(pi_bin)},
                "mise_binary": lambda: None,
                "aur_helper": lambda: None,
                "has_git_modules": lambda: False,
            }):
                steps = self.helper["tool_update_steps"]()
                self.assertEqual(steps, [(
                    "Pi",
                    [npm, "install", "-g", "--ignore-scripts", "--include=optional", "--prefix",
                     str(home / ".local"), "@earendil-works/pi-coding-agent@latest"],
                )])

    def test_pi_ai_removal_requires_floating_terminal_and_confirmation(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        npm = "/usr/bin/npm"
        pi_bin = home / ".local/bin/pi"
        expected = [npm, "uninstall", "-g", "--ignore-scripts", "--prefix",
                    str(home / ".local"), "@earendil-works/pi-coding-agent"]
        with patch.object(Path, "home", return_value=home), patch("os.geteuid", return_value=1000), \
                patch("shutil.which", side_effect=lambda name: npm if name == "npm" else None), \
                patch.dict(self.functions, {
                    "available": lambda path: str(path) in {"/usr/bin/foot", "/usr/bin/systemd-run", npm},
                    "has_foot_parent": lambda: True,
                }), patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
            self.assertEqual(self.helper["main"](["run", "es", "remove-ai", "pi"]), 2)
            self.assertEqual(self.helper["main"](["run-floating", "es", "remove-ai", "claude"]), 2)
            with patch("builtins.input", return_value=""), patch("sys.stdout", new_callable=io.StringIO) as output:
                self.assertEqual(self.helper["main"](["run-floating", "es", "remove-ai", "pi"]), 1)
                self.assertIn("Pi no está instalado", output.getvalue())
            run.assert_not_called()
            with patch.dict(self.functions, {
                "available": lambda path: str(path) in {"/usr/bin/foot", "/usr/bin/systemd-run", npm, str(pi_bin)},
            }):
                for language, confirm_text in (("es", "¿Continuar? [S/n] "), ("en", "Continue? [Y/n] ")):
                    for answer, should_run in (("n", False), ("", True)):
                        with self.subTest(language=language, answer=answer), \
                                patch("builtins.input", side_effect=[answer, ""]) as prompt, \
                                patch("sys.stdout", new_callable=io.StringIO) as output:
                            self.assertEqual(self.helper["main"](["run-floating", language, "remove-ai", "pi"]), 0)
                            self.assertEqual(prompt.call_args_list[0].args[0], confirm_text)
                            self.assertIn("uninstall -g --ignore-scripts", output.getvalue())
                            self.assertIn("@earendil-works/pi-coding-agent", output.getvalue())
                            if should_run:
                                run.assert_called_once_with(expected, check=False)
                            else:
                                run.assert_not_called()
                            run.reset_mock()


class PackageReaderTerminationTests(unittest.TestCase):
    """Cerrar la ventana de paquetes manda SIGTERM al lector: su consulta lenta no puede quedar huérfana."""

    DRIVER = (
        "import runpy, sys\n"
        "helper = runpy.run_path(sys.argv[1])\n"
        "functions = helper['main'].__globals__\n"
        "functions['FLATPAK'] = sys.argv[2]\n"
        "functions['flathub_scope'] = lambda scopes=(): '--user'\n"
        "sys.exit(helper['main'](['flatpak-apps']))\n"
    )

    @staticmethod
    def wait_for(condition, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if condition():
                return True
            time.sleep(0.05)
        return condition()

    def test_sigterm_stops_the_slow_catalog_query_instead_of_orphaning_it(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pid_file = root / "pid"
            fake = root / "flatpak"
            fake.write_text(f'#!/bin/sh\necho $$ > "{pid_file}.tmp"\nmv "{pid_file}.tmp" "{pid_file}"\nexec sleep 60\n')
            fake.chmod(0o700)
            driver = root / "driver.py"
            driver.write_text(self.DRIVER)
            # The group also holds the query: a failed assertion leaves neither of the two running.
            with popen_in_group([sys.executable, str(driver), str(HELPER), str(fake)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as reader:
                self.assertTrue(self.wait_for(pid_file.exists, 10), "la consulta lenta no llegó a arrancar")
                child = int(pid_file.read_text())
                reader.send_signal(signal.SIGTERM)
                try:
                    code = reader.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    self.fail("el lector no terminó tras SIGTERM")

                def child_gone():
                    try:
                        os.kill(child, 0)
                    except ProcessLookupError:
                        return True
                    return False

                self.assertTrue(self.wait_for(child_gone, 5), "la consulta lenta sobrevivió huérfana al lector")
                self.assertEqual(code, 128 + signal.SIGTERM)

    def test_main_restores_the_previous_sigterm_handler(self):
        helper = runpy.run_path(str(HELPER))
        previous = signal.getsignal(signal.SIGTERM)
        helper["main"](["is-arch"])
        self.assertEqual(signal.getsignal(signal.SIGTERM), previous)


class WindowActionRoutingTests(unittest.TestCase):
    """Lo que mandan las ventanas llega a su manejador, no a la tabla de órdenes fijas de command()."""

    COMMAND_ACTIONS = frozenset({"timezone", "firmware", "system-upgrade", "mesa"})

    def setUp(self):
        self.helper = runpy.run_path(str(HELPER))
        self.functions = self.helper["package_context"].__globals__
        self.enterContext(patch("sys.stdin.isatty", return_value=True))
        self.enterContext(patch("builtins.input", return_value=""))
        self.enterContext(patch("os.geteuid", return_value=1000))
        self.enterContext(patch("sys.stdout", new_callable=io.StringIO))

    def test_install_package_from_the_window_reaches_the_installer(self):
        execute = Mock(return_value=0)
        with patch.dict(self.functions, {"execute_packages": execute, "capabilities": Mock(return_value={})}):
            self.assertEqual(self.helper["dispatch"](["run", "es", "install-package", "uno dos"]), 0)
        execute.assert_called_once_with("install-packages", ["uno", "dos"])

    def test_install_package_from_the_window_rejects_invalid_names(self):
        execute = Mock(return_value=0)
        values = ("", "-y", "uno --installroot=/tmp", "uno;dos", "https://example.invalid/a.rpm",
                  " ".join(f"p{number}" for number in range(101)))
        with patch.dict(self.functions, {"execute_packages": execute, "capabilities": Mock(return_value={})}):
            for value in values:
                with self.subTest(value=value):
                    self.assertEqual(self.helper["dispatch"](["run", "es", "install-package", value]), 2)
        execute.assert_not_called()

    def test_every_action_sent_by_the_windows_is_routed(self):
        # MaintenanceService only launches the actions that have a terminal title, plus two with their own terminal.
        script = (ROOT / "shell/core/ThemedTerminal.js").read_text()
        titles = script.split("const maintenanceTitles = {", 1)[1].split("\n};", 1)[0]
        actions = set(re.findall(r'^\s*"([a-z0-9-]+)":', titles, re.MULTILINE))
        actions |= {"system-information", "task-manager"}
        literals = {name for path in (ROOT / "shell").rglob("*.qml")
                    for name in re.findall(r'maintenance\.run\("([a-z0-9-]+)"', path.read_text())}
        self.assertIn("add-flathub", literals)
        self.assertLessEqual(literals | {"install-package", "install-flatpak-app"}, actions)
        service = (ROOT / "shell/core/MaintenanceService.qml").read_text()
        floating = set(re.findall(r'"([a-z0-9-]+)"', service.split("const entrypoint = [", 1)[1].split("]", 1)[0]))

        command = Mock(return_value=None)
        # Every handler is replaced: only the routing of dispatch() and execute() runs.
        handlers = {name: MagicMock(return_value=0) for name, value in self.functions.items()
                    if inspect.isfunction(value) and value.__globals__ is self.functions
                    and name not in {"dispatch", "execute"}}
        handlers |= {"command": command, "has_foot_parent": Mock(return_value=True),
                     "using_language": MagicMock(), "show_system_information": Mock(return_value=0)}
        with patch.dict(self.functions, handlers), \
                patch.object(self.functions["disks"], "run", return_value=0), \
                patch.object(self.functions["windows_vm"], "run", return_value=0), \
                patch.object(self.functions["shell_update"], "update", return_value=0), \
                patch.object(self.functions["exe_thumbnail"], "registered", return_value=False), \
                patch("subprocess.run", side_effect=AssertionError("subprocess.run")), \
                patch("subprocess.Popen", side_effect=AssertionError("subprocess.Popen")):
            for action in sorted(actions):
                with self.subTest(action=action):
                    command.reset_mock()
                    entrypoint = "run-floating" if action in floating else "run"
                    self.helper["dispatch"]([entrypoint, "es", action, ""])
                    self.assertEqual(command.called, action in self.COMMAND_ACTIONS)
