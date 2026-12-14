import errno
import os
from pathlib import Path
import pty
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


ROOT = Path(__file__).resolve().parents[2]
ORIGIN = "https://github.com/gsus67/swayshell.git"


class InstallerPackagesTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.bin = self.home / "bin"
        self.bin.mkdir()
        self.source = self.home / ".local/share/swayshell-src"
        self.log = self.home / "commands"
        self.env = {
            "HOME": str(self.home), "PATH": str(self.bin),
            "LOG": str(self.log), "STUB_BIN": str(self.bin),
        }
        self.etc_keys = self.home / "etc/pki/rpm-gpg"
        self.share_keys = self.home / "usr/share/pki/rpm-gpg"
        for directory in (self.etc_keys, self.share_keys):
            directory.mkdir(parents=True)
        self.etc_key = self.etc_keys / "RPM-GPG-KEY-fedora-45-x86_64"
        self.share_key = self.share_keys / self.etc_key.name
        self.etc_key.touch()
        self.stub("rpm", 'if [[ $* == "-E %fedora" ]]; then printf "45\\n"; fi\n')
        self.stub("uname", '[[ $1 == -m ]] && printf "x86_64\\n"\n')
        # Keep the production lookup fixed to system directories and redirect only the test copies.
        checkout = self.home / "checkout"
        (checkout / "scripts").mkdir(parents=True)
        for name in ("bin", "config", "i18n", "lib", "shell", "systemd", "scripts/sway-autostart.py"):
            (checkout / name).symlink_to(ROOT / name)
        for name in ("install.sh", "bootstrap.sh"):
            script = (ROOT / "scripts" / name).read_text(encoding="utf-8")
            for original, directory in (("/etc/pki/rpm-gpg", self.etc_keys),
                                        ("/usr/share/pki/rpm-gpg", self.share_keys)):
                script = script.replace(original, shlex.quote(str(directory)))
            path = checkout / "scripts" / name
            path.write_text(script, encoding="utf-8")
            path.chmod(0o700)
        self.install_script = checkout / "scripts/install.sh"
        self.bootstrap_script = checkout / "scripts/bootstrap.sh"
        for name in ("bash", "dirname", "env", "mkdir", "install", "ln", "cmp", "readlink", "mktemp", "mv", "rm"):
            (self.bin / name).symlink_to(shutil.which(name))
        (self.bin / "python3").symlink_to(sys.executable)
        self.stub("swaybg")
        self.stub("dnf", 'printf "dnf <%s>\\n" "$@" >> "$LOG"\n'
                  'case ${!#} in\n'
                  '  git) mv "$STUB_BIN/git.next" "$STUB_BIN/git" ;;\n'
                  '  foot|btop) ln -s sway "$STUB_BIN/${!#}" ;;\n'
                  '  cascadia-mono-nf-fonts|google-noto-sans-symbols-2-fonts)\n'
                  '    for arg in "$@"; do\n'
                  '      case $arg in\n'
                  '        cascadia-mono-nf-fonts) printf "Cascadia Mono NF\\n" >> "$HOME/fonts.list" ;;\n'
                  '        google-noto-sans-symbols-2-fonts) printf "Noto Sans Symbols 2\\n" >> "$HOME/fonts.list" ;;\n'
                  '      esac\n'
                  '    done\n'
                  '    printf \'%s\\n\' "#!$STUB_BIN/bash" '
                  '\'while IFS= read -r line; do printf "%s\\n" "$line"; done < "$HOME/fonts.list"\' > "$HOME/fc-list.tmp"\n'
                  '    install -m 700 "$HOME/fc-list.tmp" "$STUB_BIN/fc-list"\n'
                  '    rm -f "$HOME/fc-list.tmp" ;;\n'
                  '  papirus-icon-theme) ln -s sway "$STUB_BIN/thunar" ;;\n'
                  '  xdg-utils) ln -s sway "$STUB_BIN/xdg-mime"; ln -s sway "$STUB_BIN/${@: -2:1}" ;;\n'
                  '  mousepad|imv|mpv) ln -s sway "$STUB_BIN/${!#}" ;;\n'
                  'esac\n')
        self.stub("sudo", 'printf "sudo <%s>\\n" "$@" >> "$LOG"\n'
                  '[[ $1 == /usr/bin/dnf ]] || exit 90\n'
                  'shift\nexec "$STUB_BIN/dnf" "$@"\n')
        self.stub("systemctl", '[[ $2 != is-active ]]\n')
        self.stub("mise")
        self.stub("swaybg")
        # Present by default, so these tests only see the prompts they are about; the optional feature
        # groups that offer them are covered in test_install.
        for name in ("qrencode", "wl-copy", "nmcli", "curl", "ping", "wg", "firewall-cmd", "lspci", "fwupdmgr",
                     "powerprofilesctl", "brightnessctl", "pipewire", "wpctl", "pkexec", "udevadm", "swaylock",
                     "swayidle", "pgrep", "notify-send", "bwrap", "icotool", "wrestool", "gio", "gsettings",
                     "update-desktop-database"):
            self.stub(name)

    def stub(self, name, body="exit 0\n"):
        path = self.bin / name
        path.write_text(f"#!{shutil.which('bash')}\n{body}", encoding="utf-8")
        path.chmod(0o700)

    def stub_fonts(self, *families):
        (self.home / "fonts.list").write_text("".join(f"{family}\n" for family in families), encoding="utf-8")
        self.stub("fc-list", 'while IFS= read -r line; do printf "%s\\n" "$line"; done < "$HOME/fonts.list"\n')

    def foot(self):
        self.stub("foot", 'printf "foot <%s>\\n" "$@" >> "$LOG"\n'
                  '[[ $1 == -T && -n $2 && $3 == -o && $4 == locked-title=yes ]] || exit 90\n'
                  'shift 4\n'
                  '[[ $1 == -a && $2 == swayshell-maintenance && $3 == -- ]] || exit 90\n'
                  'shift 3\nexec "$@"\n')

    def floating_terminal(self):
        self.foot()
        self.env["SWAYSOCK"] = str(self.home / "sway.sock")
        os.mknod(self.env["SWAYSOCK"], stat.S_IFSOCK | 0o600)
        self.stub("swaymsg", 'printf "swaymsg <%s>\\n" "$@" >> "$LOG"\n')

    def fake_git(self, name="git", *, origin=ORIGIN, dirty=False, local_config=""):
        self.stub(name, f'log={shlex.quote(str(self.log))}\n'
                  'printf "git <%s>\\n" "$@" >> "$log"\n'
                  '[[ $GIT_CONFIG_GLOBAL == /dev/null && $GIT_CONFIG_NOSYSTEM == 1 ]] || exit 90\n'
                  'while true; do case $1 in\n'
                  '  -c|-C) shift 2 ;; --git-dir=*|--work-tree=*) shift ;; *) break ;; esac; done\n'
                  'case $1 in\n'
                  '  config) case " $* " in\n'
                  f'    *" --list "*) printf "%s\\n" core.bare remote.origin.url {shlex.quote(local_config)} ;;\n'
                  f'    *) printf "%s\\n" {shlex.quote(origin)} ;; esac ;;\n'
                  f'  status) printf "%s" {shlex.quote("?? local-file" if dirty else "")} ;;\n'
                  '  symbolic-ref) printf "refs/heads/main\\n" ;;\n'
                  '  clone) dest=${!#}; mkdir -p -- "$dest/scripts"\n'
                  '    printf \'printf "installer <%%s>\\\\n" "$@" >> "$LOG"\\n\' > "$dest/scripts/install.sh" ;;\n'
                  'esac\n')

    def bootstrap(self, *args):
        source = self.bootstrap_script.read_text(encoding="utf-8")
        return subprocess.run(  # noqa: S603 - Bash executes the local script under test
            [str(self.bin / "bash"), "-s", "--", *args], input=source, env=self.env,
            capture_output=True, text=True, start_new_session=True, check=False, timeout=15,
        )

    def install(self, *args):
        return subprocess.run(  # noqa: S603 - fixed local installer
            [str(self.install_script), *args], env=self.env,
            stdin=subprocess.DEVNULL, capture_output=True, text=True,
            start_new_session=True, check=False, timeout=15,
        )

    def test_missing_git_defaults_to_no_with_piped_input(self):
        result = self.bootstrap()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("[S/n]", result.stderr)
        self.assertFalse(self.log.exists())
        self.assertFalse(self.source.exists())

    def run_in_terminal(self, script, answer, *, piped=False, prompt=b"[S/n]"):
        reader, writer = os.pipe()
        pid, terminal = pty.fork()
        if pid == 0:
            os.close(writer)
            if piped:
                os.dup2(reader, 0)
            os.close(reader)
            args = ["bash", "-s"] if piped else ["bash", str(script)]
            os.execve(self.bin / "bash", args, self.env)  # noqa: S606 - fixed Bash and local script
        os.close(reader)
        self.addCleanup(os.close, terminal)
        output = bytearray()
        answered = False
        finished = 0
        deadline = time.monotonic() + 15
        try:
            with os.fdopen(writer, "wb") as pipe:
                if piped:
                    pipe.write(script.read_bytes())
            while time.monotonic() < deadline:
                ready, _, _ = select.select([terminal], [], [], max(0, deadline - time.monotonic()))
                if not ready:
                    self.fail("Bootstrap did not exit")
                try:
                    chunk = os.read(terminal, 4096)
                except OSError as error:
                    if error.errno != errno.EIO:
                        raise
                    break
                if not chunk:
                    break
                output.extend(chunk)
                if not answered and prompt in output:
                    self.assertIn(f"{self.bin / 'sudo'} /usr/bin/dnf".encode(), output)
                    os.write(terminal, answer)
                    answered = True
            else:
                self.fail("Bootstrap did not exit")
            finished, status = os.waitpid(pid, 0)
        finally:
            if not finished:
                os.kill(pid, signal.SIGKILL)
                os.waitpid(pid, 0)
        return os.waitstatus_to_exitcode(status), output.decode()

    def test_missing_git_accepts_enter_from_tty_while_script_is_piped(self):
        self.floating_terminal()
        self.fake_git("git.next")
        status, output = self.run_in_terminal(self.bootstrap_script, b"\n", piped=True)
        self.assertEqual(status, 0, output)
        log = self.log.read_text()
        self.assertIn("dnf <git>", log)
        self.assertIn("foot <-a>\nfoot <swayshell-maintenance>\nfoot <-->", log)
        self.assertIn(f"git <{ORIGIN}>", log)
        self.assertIn("installer <>", log)
        printed = next(line for line in output.splitlines() if line.startswith(str(self.bin / "sudo")))
        executed = [line.removeprefix("sudo <").removesuffix(">") for line in log.splitlines()
                    if line.startswith("sudo <")]
        self.assertEqual(shlex.split(printed), [str(self.bin / "sudo"), *executed])

    def test_missing_git_accepts_explicit_yes_from_tty(self):
        self.floating_terminal()
        self.fake_git("git.next")
        status, output = self.run_in_terminal(self.bootstrap_script, b" \tS \t\n", piped=True)
        self.assertEqual(status, 0, output)
        log = self.log.read_text()
        self.assertIn("dnf <git>", log)
        self.assertIn("foot <-a>", log)

    def test_bootstrap_installs_git_in_the_current_terminal_outside_sway(self):
        self.fake_git("git.next")
        status, output = self.run_in_terminal(self.bootstrap_script, b"\n", piped=True)
        self.assertEqual(status, 0, output)
        self.assertIn("dnf <git>", self.log.read_text())
        self.assertNotIn("foot <", self.log.read_text())

    def test_bootstrap_yes_skips_git_install_without_a_terminal_or_sway(self):
        self.fake_git("git.next")
        result = self.bootstrap("--yes")
        self.assertNotEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.log.exists())
        self.assertFalse(self.source.exists())

    def test_missing_git_rejects_declines_unknown_answers_and_tty_eof(self):
        for answer in (b"n\n", b"no\n", b"N\n", b"NO\n", b"No\n", b"nO\n", b"nope\n", b"n \n", b"\x04"):
            with self.subTest(answer=answer):
                status, output = self.run_in_terminal(self.bootstrap_script, answer, piped=True)
                installed = self.log.exists()
                self.log.unlink(missing_ok=True)
                self.assertNotEqual(status, 0, output)
                self.assertFalse(installed)

    def test_required_package_accepts_only_enter_or_explicit_yes_from_tty(self):
        self.floating_terminal()
        self.stub_fonts("Cascadia Mono NF", "Noto Sans Symbols 2")
        for name in ("quickshell", "sway", "chromium", "flatpak", "btop",
                     "bluetoothctl", "wlsunset", "fastfetch", "fzf", "thunar", "mousepad", "imv", "mpv", "xdg-mime"):
            self.stub(name)
        script = self.install_script
        accepted_answers = (b"\n", b"s\n", b"S\n", b" \tSI \t\n", b"y\n", b"YES\n")
        declined_answers = (b"n\n", b"no\n", b"N\n", b"NO\n", b"No\n", b"nO\n", b"nope\n", b"n \n", b"\x04")
        for answer in (*accepted_answers, *declined_answers):
            with self.subTest(answer=answer):
                accepted = answer in accepted_answers
                self.fake_git("git.next")
                status, output = self.run_in_terminal(script, answer)
                commands = self.log.read_text() if self.log.exists() else ""
                self.log.unlink(missing_ok=True)
                (self.bin / "git").unlink(missing_ok=True)
                self.assertEqual(status == 0, accepted, output)
                if accepted:
                    self.assertIn("dnf <git>", commands)
                else:
                    self.assertEqual(commands, "")

    def test_required_foot_refuses_redirected_input_without_tty(self):
        for name in ("quickshell", "sway", "git"):
            self.stub(name)
        for answer in ("", "\n", "unexpected\n"):
            with self.subTest(answer=answer):
                result = subprocess.run(  # noqa: S603 - fixed local installer
                    [str(self.install_script)], env=self.env, input=answer,
                    capture_output=True, text=True, start_new_session=True, check=False, timeout=15,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.log.exists())

    def existing_source(self):
        (self.source / ".git").mkdir(parents=True)
        (self.source / ".git/config").touch()
        (self.source / "scripts").mkdir()
        (self.source / "scripts/install.sh").write_text('printf "ran\\n" >> "$LOG"\n')

    def test_foreign_origin_is_refused_without_fetching(self):
        self.existing_source()
        self.fake_git(origin="https://example.invalid/other.git")
        result = self.bootstrap("--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("origin", result.stderr)
        self.assertNotIn("example.invalid", result.stderr)
        self.assertNotIn("git <fetch>", self.log.read_text())

    def test_dirty_tree_is_refused_without_fetching(self):
        self.existing_source()
        self.fake_git(dirty=True)
        result = self.bootstrap("--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cambios locales", result.stderr)
        self.assertNotIn("git <fetch>", self.log.read_text())

    def test_local_url_rewrites_are_refused(self):
        self.existing_source()
        self.fake_git(local_config="url.https://example.invalid/.insteadof")
        result = self.bootstrap("--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("git <fetch>", self.log.read_text())

    def test_clean_tree_fetches_and_fast_forwards_before_installing(self):
        self.existing_source()
        self.fake_git()
        result = self.bootstrap("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        log = self.log.read_text()
        self.assertIn("git <--ff-only>", log)
        self.assertLess(log.index("git <fetch>"), log.index("git <merge>"))
        self.assertTrue(log.endswith("ran\n"))

    def test_optionals_are_declined_without_tty_and_installation_continues(self):
        for name in ("quickshell", "sway", "foot", "git", "brave-browser"):
            self.stub(name)
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Necesario para Web apps y Mensajería", result.stderr)
        self.assertEqual(result.stderr.count("[S/n]"), 11)
        self.assertIn("Nerd Font + Noto Sans Symbols 2", result.stderr)
        self.assertIn("btop", result.stderr)
        self.assertIn("No disponible", result.stderr)
        self.assertNotIn("Chromium", result.stderr)
        self.assertFalse(self.log.exists())
        self.assertTrue((self.home / ".local/bin/swayshellctl").is_symlink())

    def test_optional_fonts_accepts_enter_from_tty_and_installs_in_floating_foot(self):
        self.floating_terminal()
        for name in ("quickshell", "sway", "git", "chromium", "flatpak", "btop",
                     "bluetoothctl", "wlsunset", "fastfetch", "fzf", "thunar",
                     "mousepad", "imv", "mpv", "xdg-mime"):
            self.stub(name)
        status, output = self.run_in_terminal(self.install_script, b"\n")
        self.assertEqual(status, 0, output)
        self.assertIn("Nerd Font + Noto Sans Symbols 2", output)
        self.assertIn("[S/n]", output)
        self.assertNotIn("No disponible", output)
        log = self.log.read_text()
        self.assertIn("foot <-a>\nfoot <swayshell-maintenance>\nfoot <-->", log)
        self.assertIn("dnf <--repo=fedora>\ndnf <--repo=updates>", log)
        self.assertIn("dnf <--exclude=kernel,kernel-*>", log)
        self.assertIn("dnf <cascadia-mono-nf-fonts>\ndnf <google-noto-sans-symbols-2-fonts>", log)

    def test_missing_mise_is_deferred_without_an_interactive_terminal_or_with_yes(self):
        (self.bin / "mise").unlink()
        self.floating_terminal()
        self.stub("foot", 'printf "foot <%s>\\n" "$@" >> "$LOG"\n')
        self.stub_fonts("Cascadia Mono NF", "Noto Sans Symbols 2")
        for name in ("quickshell", "sway", "git", "chromium", "flatpak", "btop",
                     "bluetoothctl", "wlsunset", "fastfetch", "fzf", "thunar",
                     "mousepad", "imv", "mpv", "xdg-mime"):
            self.stub(name)
        for args in ((), ("--yes",)):
            with self.subTest(args=args):
                result = self.install(*args)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("mise es una dependencia", result.stderr)
                self.assertFalse(self.log.exists())

    def test_optional_fonts_declines_no_and_eof_from_tty_and_continues(self):
        self.floating_terminal()
        for name in ("quickshell", "sway", "git", "chromium", "flatpak", "btop",
                     "bluetoothctl", "wlsunset", "fastfetch", "fzf", "thunar",
                     "mousepad", "imv", "mpv", "xdg-mime"):
            self.stub(name)
        for answer in (b"n\n", b"\x04"):
            with self.subTest(answer=answer):
                status, output = self.run_in_terminal(self.install_script, answer)
                self.assertEqual(status, 0, output)
                self.assertIn("Nerd Font + Noto Sans Symbols 2", output)
                self.assertIn("No disponible", output)
                self.assertFalse(self.log.exists())

    def test_optional_fonts_skips_installed_families_and_offers_only_missing_package(self):
        for name in ("quickshell", "sway", "foot", "git", "chromium", "flatpak", "btop",
                     "bluetoothctl", "wlsunset", "fastfetch", "fzf", "thunar",
                     "mousepad", "imv", "mpv", "xdg-mime"):
            self.stub(name)
        for installed in (("Cascadia Mono NF", "Noto Sans Symbols 2"),
                          ("Cascadia Mono NF,Cascadia Mono NF SemiBold", "Symbola"),
                          ("Cascadia Mono NF", "DejaVu Sans")):
            with self.subTest(installed=installed):
                self.stub_fonts(*installed)
                result = self.install("--yes", "--dry-run")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn("cascadia-mono-nf-fonts", result.stderr)
                self.assertNotIn("google-noto-sans-symbols-2-fonts", result.stderr)
        self.stub_fonts("Noto Sans Symbols 2")
        only_nerd = self.install("--yes", "--dry-run")
        self.assertEqual(only_nerd.returncode, 0, only_nerd.stderr)
        self.assertIn("install cascadia-mono-nf-fonts", only_nerd.stderr)
        self.assertNotIn("google-noto-sans-symbols-2-fonts", only_nerd.stderr)
        self.stub_fonts("JetBrainsMono Nerd Font")
        only_symbols = self.install("--yes", "--dry-run")
        self.assertEqual(only_symbols.returncode, 0, only_symbols.stderr)
        self.assertIn("install google-noto-sans-symbols-2-fonts", only_symbols.stderr)
        self.assertNotIn("cascadia-mono-nf-fonts", only_symbols.stderr)
        self.stub_fonts("DejaVu Sans")
        without_nerd = self.install("--yes", "--dry-run")
        self.assertEqual(without_nerd.returncode, 0, without_nerd.stderr)
        self.assertIn("install cascadia-mono-nf-fonts", without_nerd.stderr)
        self.assertNotIn("google-noto-sans-symbols-2-fonts", without_nerd.stderr)

    def test_optional_btop_accepts_enter_from_tty(self):
        self.floating_terminal()
        self.stub_fonts("Cascadia Mono NF", "Noto Sans Symbols 2")
        for name in ("quickshell", "sway", "git", "chromium", "flatpak",
                     "bluetoothctl", "wlsunset", "fastfetch", "fzf", "thunar", "mousepad", "imv", "mpv", "xdg-mime"):
            self.stub(name)
        status, output = self.run_in_terminal(self.install_script, b"\n")
        self.assertEqual(status, 0, output)
        self.assertIn("[S/n]", output)
        self.assertIn("dnf <btop>", self.log.read_text())
        self.assertTrue((self.bin / "btop").is_symlink())

    def test_dry_run_leaves_home_untouched_and_prints_exact_command(self):
        self.stub("quickshell")
        self.stub("sway")
        self.stub("git")
        before = set(self.home.rglob("*"))
        result = self.install("--yes", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        command = next(line for line in result.stderr.splitlines() if line.startswith(str(self.bin / "sudo")))
        args = shlex.split(command)
        self.assertEqual(args[:2], [str(self.bin / "sudo"), "/usr/bin/dnf"])
        self.assertIn("--repo=fedora", args)
        self.assertIn("--repo=updates", args)
        self.assertIn("--exclude=kernel,kernel-*", args)
        self.assertEqual(args[-2:], ["install", "foot"])
        self.assertEqual(set(self.home.rglob("*")), before)

    def test_dnf_uses_the_first_regular_fedora_key_for_both_repositories(self):
        self.share_key.touch()
        for key in (self.etc_key, self.share_key):
            for run in (self.install, self.bootstrap):
                with self.subTest(key=key, script=run.__name__):
                    result = run("--yes", "--dry-run")
                    self.assertEqual(result.returncode, 0, result.stderr)
                    command = next(line for line in result.stderr.splitlines() if line.startswith(str(self.bin / "sudo")))
                    args = shlex.split(command)
                    self.assertEqual([arg for arg in args if ".gpgkey=" in arg], [
                        f"--setopt={repo}.gpgkey=file://{key}" for repo in ("fedora", "updates")
                    ])
                    for repo, channel in (("fedora", "fedora-$releasever"), ("updates", "updates-released-f$releasever")):
                        self.assertIn(f"--setopt={repo}.sslverify=True", args)
                        self.assertIn(f"--setopt={repo}.pkg_gpgcheck=True", args)
                        self.assertIn(f"--setopt={repo}.metalink=https://mirrors.fedoraproject.org/metalink?repo={channel}&arch=$basearch", args)
            if key == self.etc_key:
                key.unlink()
                key.mkdir()

    def test_missing_fedora_key_aborts_without_running_dnf(self):
        self.etc_key.unlink()
        config = self.home / ".config/swayshell/config.json"
        config.parent.mkdir(parents=True)
        for language, error in (("es", "No se encontró la clave de firma"),
                                ("en", "The Fedora package signature key was not found")):
            self.env["LANG"] = language
            config.write_text(f'{{"lang": "{language}"}}', encoding="utf-8")
            for run in (self.install, self.bootstrap):
                with self.subTest(language=language, script=run.__name__):
                    result = run("--yes")
                    self.assertNotEqual(result.returncode, 0, result.stderr)
                    self.assertIn(error, result.stderr)
                    self.assertFalse(self.log.exists())
                    self.assertFalse(self.source.exists())
                    self.assertFalse((self.home / ".local/bin/swayshellctl").exists())

    def test_yes_installs_optional_thunar_group_inside_foot(self):
        self.floating_terminal()
        self.stub_fonts("Cascadia Mono NF", "Noto Sans Symbols 2")
        for name in ("quickshell", "sway", "git", "chromium-browser", "flatpak", "btop",
                     "bluetoothctl", "wlsunset", "fastfetch", "fzf"):
            self.stub(name)
        result = self.install("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        log = self.log.read_text()
        self.assertIn("dnf <Thunar>\ndnf <gvfs>\ndnf <papirus-icon-theme>", log)
        self.assertIn("dnf <mousepad>\ndnf <xdg-utils>", log)
        self.assertIn("dnf <imv>", log)
        self.assertIn("dnf <mpv>", log)
        self.assertTrue(log.startswith(
            'swaymsg <-q>\nswaymsg <for_window [app_id="^swayshell-maintenance$"] floating enable>\n'
            'foot <-T>\nfoot <Instalar · swayshell>\nfoot <-o>\nfoot <locked-title=yes>\n'
            'foot <-a>\nfoot <swayshell-maintenance>\nfoot <-->\n'
        ))
        self.assertNotIn("Chromium", result.stderr)
        self.assertNotIn("[S/n]", result.stderr)

    def test_missing_foot_can_be_installed_in_the_current_terminal(self):
        self.stub_fonts("Cascadia Mono NF", "Noto Sans Symbols 2")
        for name in ("quickshell", "sway", "git", "chromium", "flatpak", "btop",
                     "bluetoothctl", "wlsunset", "fastfetch", "fzf", "thunar",
                     "mousepad", "imv", "mpv", "xdg-mime"):
            self.stub(name)
        script = self.install_script
        for answer in (b"n\n", b"\x04"):
            with self.subTest(answer=answer):
                status, output = self.run_in_terminal(script, answer)
                self.assertNotEqual(status, 0, output)
                self.assertFalse(self.log.exists())

        status, output = self.run_in_terminal(script, b"\n")
        self.assertEqual(status, 0, output)
        self.assertIn("dnf <foot>", self.log.read_text())
        self.assertTrue((self.bin / "foot").exists())

    def test_install_yes_skips_packages_without_a_terminal_or_sway(self):
        for name in ("quickshell", "sway", "git"):
            self.stub(name)
        result = self.install("--yes")
        self.assertNotEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.log.exists())

    def test_default_app_seeding_uses_configured_language_then_lang(self):
        self.stub_fonts("Cascadia Mono NF", "Noto Sans Symbols 2")
        for name in ("quickshell", "sway", "foot", "git", "chromium", "flatpak", "btop",
                     "bluetoothctl", "wlsunset", "fastfetch", "fzf", "thunar",
                     "mousepad", "imv", "mpv", "xdg-mime"):
            self.stub(name)
        (self.bin / "python3").unlink()
        self.stub("python3", 'if [[ $2 == */default_apps.py ]]; then\n'
                  '  shift 2; printf "%s\\n" "$@" >> "$LOG"; exit 0\nfi\n'
                  f'exec {shlex.quote(sys.executable)} "$@"\n')
        config = self.home / ".config/swayshell/config.json"
        config.parent.mkdir(parents=True)
        for settings, locale, expected in (('{"lang":"en"}', "es_ES.UTF-8", "en"),
                                            ('{"lang":"es"}', "en_US.UTF-8", "es"),
                                            ("{}", "en_US.UTF-8", "en"),
                                            ("{}", "fr_FR.UTF-8", "es")):
            with self.subTest(settings=settings, locale=locale):
                self.log.unlink(missing_ok=True)
                config.write_text(settings)
                self.env["LANG"] = locale
                result = self.install()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.log.read_text().splitlines(),
                                 ["seed", expected, "editor", "seed", expected, "images",
                                  "seed", expected, "video"])

    def test_dry_run_can_list_python_without_a_translator(self):
        for name in ("quickshell", "sway", "foot", "git"):
            self.stub(name)
        (self.bin / "python3").unlink()
        result = self.install("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("install python3", result.stderr)
        self.assertFalse(self.log.exists())

    def test_bootstrap_dry_run_does_not_install_git_or_create_checkout(self):
        before = set(self.home.rglob("*"))
        result = self.bootstrap("--yes", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("/usr/bin/dnf", result.stderr)
        self.assertIn(str(self.source), result.stdout)
        self.assertEqual(set(self.home.rglob("*")), before)
