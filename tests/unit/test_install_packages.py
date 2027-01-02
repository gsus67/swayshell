import errno
import hashlib
import io
import os
import pty
import re
import select
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ORIGIN = "https://github.com/gsus67/swayshell.git"
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.probe_process import end_group, reap
from tests.unit.signal_probe import signal_group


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
            "LOG": str(self.log), "STUB_BIN": str(self.bin), "SWAYSHELL_RELEASE": "v1",
        }
        self.etc_keys = self.home / "etc/pki/rpm-gpg"
        self.share_keys = self.home / "usr/share/pki/rpm-gpg"
        for directory in (self.etc_keys, self.share_keys):
            directory.mkdir(parents=True)
        self.etc_key = self.etc_keys / "RPM-GPG-KEY-fedora-45-x86_64"
        self.share_key = self.share_keys / self.etc_key.name
        self.etc_key.touch()
        # Absent unless a test creates them: the host's own Bluetooth hardware must not show through.
        self.btusb = self.home / "sys/bus/usb/drivers/btusb"
        self.sys_bluetooth = self.home / "sys/class/bluetooth"
        self.btintel_pcie = self.home / "sys/bus/pci/drivers/btintel_pcie"
        self.serdev = self.home / "sys/bus/serial/drivers"
        self.sys_rfkill = self.home / "sys/class/rfkill"
        self.stub("rpm", 'if [[ $* == "-E %fedora" ]]; then printf "45\\n"; fi\n')
        self.stub("uname", '[[ $1 == -m ]] && printf "x86_64\\n"\n')
        # Keep the production lookup fixed to system directories and redirect only the test copies.
        checkout = self.home / "checkout"
        (checkout / "scripts").mkdir(parents=True)
        (checkout / ".git").mkdir()
        for name in ("bin", "config", "i18n", "lib", "shell", "systemd", "scripts/sway-autostart.py"):
            (checkout / name).symlink_to(ROOT / name)
        for name in ("install.sh", "bootstrap.sh"):
            script = (ROOT / "scripts" / name).read_text(encoding="utf-8")
            for original, directory in (("/etc/pki/rpm-gpg", self.etc_keys),
                                        ("/usr/share/pki/rpm-gpg", self.share_keys),
                                        ("/sys/bus/usb/drivers/btusb", self.btusb),
                                        ("/sys/class/bluetooth", self.sys_bluetooth),
                                        ("/sys/bus/pci/drivers/btintel_pcie", self.btintel_pcie),
                                        ("/sys/bus/serial/drivers", self.serdev),
                                        ("/sys/class/rfkill", self.sys_rfkill)):
                script = script.replace(original, shlex.quote(str(directory)))
            script = script.replace("/usr/sbin/ufw", shlex.quote(str(self.bin / "ufw")))
            path = checkout / "scripts" / name
            path.write_text(script, encoding="utf-8")
            path.chmod(0o700)
        self.install_script = checkout / "scripts/install.sh"
        self.bootstrap_script = checkout / "scripts/bootstrap.sh"
        for name in ("bash", "dirname", "env", "mkdir", "install", "ln", "cmp", "readlink", "mktemp", "mv", "rm", "cp", "sha256sum", "date", "setsid"):
            (self.bin / name).symlink_to(shutil.which(name))
        (self.bin / "python3").symlink_to(sys.executable)
        self.stub("swaybg")
        self.stub("dnf", 'printf "dnf <%s>\\n" "$@" >> "$LOG"\n'
                  'for package in "$@"; do\n'
                  'case $package in\n'
                  '  git) mv "$STUB_BIN/git.next" "$STUB_BIN/git" ;;\n'
                  '  bubblewrap) ln -s sway "$STUB_BIN/bwrap" ;;\n'
                  '  icoutils) ln -s sway "$STUB_BIN/icotool"; ln -s sway "$STUB_BIN/wrestool" ;;\n'
                  '  foot|btop|fastfetch|fuzzel|gvfs|papirus-icon-theme|mousepad|imv|mpv) ln -s sway "$STUB_BIN/$package" ;;\n'
                  '  Thunar) ln -s sway "$STUB_BIN/thunar" ;;\n'
                  '  xdg-utils) ln -s sway "$STUB_BIN/xdg-mime" ;;\n'
                  '  iwlbluetooth-firmware) : > "$HOME/bluetooth-firmware" ;;\n'
                  '  bluez) [[ ! -f $STUB_BIN/bluetoothctl.next ]] || mv "$STUB_BIN/bluetoothctl.next" "$STUB_BIN/bluetoothctl" ;;\n'
                  '  cascadia-mono-nf-fonts) printf "Cascadia Mono NF\\n" >> "$HOME/fonts.list" ;;\n'
                  '  google-noto-sans-symbols-2-fonts) printf "Noto Sans Symbols 2\\n" >> "$HOME/fonts.list" ;;\n'
                  'esac\n'
                  'done\n'
                  'if [[ -f $HOME/fonts.list && ! -x $STUB_BIN/fc-list ]]; then\n'
                  '    printf \'%s\\n\' "#!$STUB_BIN/bash" '
                  '\'while IFS= read -r line; do printf "%s\\n" "$line"; done < "$HOME/fonts.list"\' > "$HOME/fc-list.tmp"\n'
                  '    install -m 700 "$HOME/fc-list.tmp" "$STUB_BIN/fc-list"\n'
                  '    rm -f "$HOME/fc-list.tmp"\n'
                  'fi\n')
        self.stub("sudo", 'printf "sudo <%s>\\n" "$@" >> "$LOG"\n'
                  '[[ $1 == /usr/bin/dnf ]] || exit 90\n'
                  'shift\nexec "$STUB_BIN/dnf" "$@"\n')
        self.stub("systemctl", '[[ $2 != is-active ]]\n')
        self.stub("mise")
        self.stub("swaybg")
        # Present by default, so these tests only see the prompts they are about; the optional feature
        # groups that offer them are covered in test_install.
        for name in ("fuzzel", "qrencode", "wl-copy", "nmcli", "curl", "ping", "wg", "firewall-cmd", "ss", "lspci", "fwupdmgr",
                     "powerprofilesctl", "brightnessctl", "ddcutil", "pipewire", "wpctl", "pactl", "pkexec", "udevadm", "swaylock",
                     "swayidle", "pgrep", "grim", "slurp", "notify-send", "bwrap", "icotool", "wrestool", "gio", "gsettings",
                     "update-desktop-database", "update-mime-database", "lsblk", "findmnt", "mount", "udisksctl",
                     "xdg-open", "ntfs-3g.probe", "podman"):
            self.stub(name)
        # The .exe thumbnails already switched on: their question is not one of these prompts.
        self.env["XDG_DATA_HOME"] = str(self.home / "data")
        self.thumbnailer = self.home / "data/thumbnailers/swayshell-exe.thumbnailer"
        self.thumbnailer.parent.mkdir(parents=True)
        self.thumbnailer.touch()

        self.release_assets = self.home / "release-assets"
        self.release_assets.mkdir()
        self.env["RELEASE_ASSETS"] = str(self.release_assets)
        self.make_release()
        self.stub("curl", 'output=; status=false\n'
                  'while (( $# )); do case $1 in\n'
                  '  --output) output=$2; shift 2 ;;\n'
                  '  --write-out) status=true; shift 2 ;;\n'
                  '  https:*) url=$1; shift ;; *) shift ;; esac; done\n'
                  'asset=$RELEASE_ASSETS/${url##*/}\n'
                  'if [[ -f $asset ]]; then cp -- "$asset" "$output"; '
                  'if $status; then printf 200; fi\n'
                  'else if $status; then printf 404; else exit 22; fi; fi\n')

    def make_release(self, body=None, mode=0o700):
        if body is None:
            body = 'printf "installer <%s>\\n" "$@" >> "$LOG"\n'
        data = body.encode()
        archive = self.release_assets / "swayshell-v1.tar.gz"
        with tarfile.open(archive, "w:gz") as bundle:
            member = tarfile.TarInfo("swayshell/scripts/install.sh")
            member.mode = mode
            member.size = len(data)
            bundle.addfile(member, io.BytesIO(data))
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        (self.release_assets / "SHA256SUMS").write_text(f"{digest}  {archive.name}\n")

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
                  # The stable channel (the default) asks for the release tags, then for the commit it fetched.
                  '  ls-remote) printf "%s\\trefs/tags/v1.2.3\\n" 1111111111111111111111111111111111111111 ;;\n'
                  '  rev-parse) printf "1111111111111111111111111111111111111111\\n" ;;\n'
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

    def test_release_without_git_never_installs_git(self):
        result = self.bootstrap("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.log.read_text(), "installer <--yes>\n")
        self.assertIn("solo detecta corrupción", result.stderr)

    def test_release_installer_does_not_require_git(self):
        (self.install_script.parent.parent / ".git").rmdir()
        result = self.install("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("dnf <git>", self.log.read_text() if self.log.exists() else "")
        self.assertNotIn(" git ", result.stderr)

    def test_published_signature_without_verifier_fails_closed_in_both_languages(self):
        for extension, verifier in (("minisig", "minisign"), ("asc", "gpg")):
            signature = self.release_assets / ("SHA256SUMS." + extension)
            signature.touch()
            # The installer's rule: English only for en, en_*, en-*, en.* and en@*.
            for language, message in (("es", "Firma publicada: falta"), ("en", "Published signature:"),
                                      ("en@euro", "Published signature:"), ("en-GB", "Published signature:"),
                                      ("en.UTF-8", "Published signature:"), ("fr_FR", "Firma publicada: falta")):
                with self.subTest(extension=extension, language=language):
                    self.env["LANG"] = language
                    result = self.bootstrap("--yes")
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(message, result.stderr)
                    self.assertIn(verifier, result.stderr)
                    self.assertIn("--allow-unsigned", result.stderr)
                    self.assertFalse(self.source.exists())
            signature.unlink()

    def test_allow_unsigned_is_explicit_and_does_not_override_required_signature(self):
        (self.release_assets / "SHA256SUMS.minisig").touch()
        result = self.bootstrap("--require-signature", "--allow-unsigned")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.source.exists())
        result = self.bootstrap("--yes", "--allow-unsigned")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("solo detecta corrupción", result.stderr)

    def test_missing_signatures_fail_when_required(self):
        for args in (("--require-signature",), ("--require-signature", "--allow-unsigned")):
            result = self.bootstrap(*args)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Se exige una firma", result.stderr)
            self.assertFalse(self.source.exists())

    def test_digest_errors_have_clear_messages(self):
        sums = self.release_assets / "SHA256SUMS"
        valid = sums.read_text()
        for language, duplicate, malformed in (("es", "duplicado", "malformado"),
                                                 ("en", "Duplicate", "Malformed")):
            self.env["LANG"] = language
            for content, error in ((valid + valid, duplicate),
                                   ("bad  swayshell-v1.tar.gz\n", malformed),
                                   (valid.rstrip() + " extra\n", malformed)):
                sums.write_text(content)
                result = self.bootstrap("--yes")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(error, result.stderr)
                self.assertFalse(self.source.exists())

    def test_invalid_home_aborts_without_looping_or_writing(self):
        for home in ("", "/", "////", "relative"):
            self.env["HOME"] = home
            for run in (self.bootstrap, self.install):
                with self.subTest(home=home, script=run.__name__):
                    result = run("--dry-run")
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("HOME", result.stderr)
                    self.assertFalse(self.log.exists())

    def test_release_replacement_preserves_previous_tree(self):
        real_mv = shutil.which("mv")
        (self.bin / "mv").unlink()
        self.stub("mv", 'printf "move <%s>\\n" "$@" >> "$LOG"\n'
                  + f'exec {shlex.quote(real_mv)} "$@"\n')
        # A separate TMPDIR must never be used for the extracted source.
        elsewhere = self.home / "elsewhere"
        elsewhere.mkdir()
        self.env["TMPDIR"] = str(elsewhere)
        result = self.bootstrap("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.make_release('printf "new installer\\n" >> "$LOG"\n')
        result = self.bootstrap("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        log = self.log.read_text()
        self.assertIn(str(self.source.parent / ".swayshell-release."), log)
        self.assertNotIn(str(elsewhere), log)
        self.assertIn("new installer", log)
        self.assertEqual(list(elsewhere.iterdir()), [])
        backups = list(self.source.parent.glob("swayshell-src.previous.*"))
        self.assertEqual(len(backups), 1)
        self.assertIn("installer <%s>", (backups[0] / "scripts/install.sh").read_text())
        self.assertIn(str(backups[0]), result.stderr)

    def test_release_with_the_same_content_but_other_file_modes_replaces_the_tree(self):
        # Identical bytes with a different mode are not an identical release: the new modes must land.
        result = self.bootstrap("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        installer = self.source / "scripts/install.sh"
        self.assertEqual(installer.stat().st_mode & 0o777, 0o700)
        self.make_release(mode=0o750)
        result = self.bootstrap("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(installer.stat().st_mode & 0o777, 0o750)
        backups = list(self.source.parent.glob("swayshell-src.previous.*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual((backups[0] / "scripts/install.sh").stat().st_mode & 0o777, 0o700)

    def test_every_bootstrap_function_that_sets_status_declares_it_local(self):
        # An undeclared `status=$?` is a global: it leaks into, and out of, the other functions.
        text = self.bootstrap_script.read_text(encoding="utf-8")
        functions = re.findall(r"^([a-z_]+)\(\) \{\n(.*?)^\}$", text, re.MULTILINE | re.DOTALL)
        self.assertIn("main", [name for name, _ in functions])
        for name, body in functions:
            if re.search(r"^\s*status=", body, re.MULTILINE):
                self.assertRegex(body, r"(?m)^\s*local\b[^\n]*\bstatus\b", name)

    def test_nonexistent_home_fails_promptly_in_both_languages(self):
        self.env["HOME"] = "/nonexistent/x"
        for language, message in (("es", "HOME debe existir"), ("en", "HOME must exist")):
            self.env["LANG"] = language
            result = self.bootstrap("--dry-run")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(message, result.stderr)
            self.assertFalse(self.log.exists())

    def test_piped_bootstrap_installer_reads_terminal(self):
        body = 'printf "Installer prompt:"; IFS= read -r answer; printf "answer=%s\\n" "$answer" >> "$LOG"\n'
        for updating in (False, True):
            with self.subTest(updating=updating):
                if updating:
                    shutil.rmtree(self.source)
                    self.existing_source()
                    self.fake_git()
                    (self.source / "scripts/install.sh").write_text(body)
                else:
                    self.make_release(body)
                status, output = self.run_in_terminal(
                    self.bootstrap_script, b"terminal-answer\n", piped=True, prompt=b"Installer prompt:")
                self.assertEqual(status, 0, output)
                self.assertIn("answer=terminal-answer", self.log.read_text())
                self.log.unlink()

    def test_missing_python_fails_before_downloading(self):
        (self.bin / "python3").unlink()
        for language, message in (("es", "Falta python3"), ("en", "python3 is missing")):
            self.env["LANG"] = language
            result = self.bootstrap("--yes")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(message, result.stderr)
            self.assertFalse(self.source.exists())
            self.assertFalse(self.source.parent.exists())

    def test_non_git_source_preserves_user_files(self):
        self.source.mkdir(parents=True)
        (self.source / "user-file").write_text("keep me")
        result = self.bootstrap("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        backups = list(self.source.parent.glob("swayshell-src.previous.*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual((backups[0] / "user-file").read_text(), "keep me")
        self.assertIn(str(backups[0]), result.stderr)

    def test_previous_copy_name_collision_preserves_both_copies(self):
        (self.bin / "date").unlink()
        self.stub("date", 'printf "20261214T120000Z\\n"\n')
        previous = self.source.with_name("swayshell-src.previous.20261214T120000Z")
        previous.mkdir(parents=True)
        (previous / "first").write_text("first copy")
        self.source.write_text("second copy")
        result = self.bootstrap("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((previous / "first").read_text(), "first copy")
        self.assertEqual(Path(str(previous) + ".1").read_text(), "second copy")

    def test_release_checksum_mismatch_never_extracts_or_executes(self):
        self.fake_git()
        archive = self.release_assets / "swayshell-v1.tar.gz"
        archive.write_bytes(archive.read_bytes() + b"corrupt")
        result = self.bootstrap("--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SHA-256", result.stderr)
        self.assertFalse(self.source.exists())
        self.assertNotIn("installer <", self.log.read_text() if self.log.exists() else "")

    def test_release_missing_or_duplicate_digest_is_rejected(self):
        self.fake_git()
        sums = self.release_assets / "SHA256SUMS"
        valid = sums.read_text()
        for content in ("", valid + valid, valid.replace("swayshell-v1", "other")):
            with self.subTest(content=content):
                sums.write_text(content)
                result = self.bootstrap("--yes")
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.source.exists())

    def test_release_requires_an_explicit_tag_without_downloading(self):
        self.fake_git()
        self.env.pop("SWAYSHELL_RELEASE")
        for tag in ("", "main", "../v1", "latest"):
            args = ["--release", tag] if tag else []
            result = self.bootstrap(*args)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(self.source.exists())

    def test_release_signature_failure_never_executes_installer(self):
        self.fake_git()
        for verifier, extension, setting in (
            ("minisign", "minisig", "SWAYSHELL_MINISIGN_KEY"),
            ("gpg", "asc", "SWAYSHELL_GPG_KEYRING"),
        ):
            with self.subTest(verifier=verifier):
                signature = self.release_assets / ("SHA256SUMS." + extension)
                signature.write_text("invalid signature")
                self.env[setting] = str(signature)
                self.stub(verifier, 'printf "verified\\n" > "$HOME/verification"; exit 1\n')
                result = self.bootstrap("--yes")
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue((self.home / "verification").exists())
                self.assertFalse(self.source.exists())
                signature.unlink()
                (self.bin / verifier).unlink()

    def test_published_signature_requires_a_trusted_key(self):
        self.fake_git()
        (self.release_assets / "SHA256SUMS.minisig").write_text("fixture")
        self.stub("minisign", 'touch "$HOME/verifier-ran"\n')
        result = self.bootstrap("--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("clave pública", result.stderr)
        self.assertFalse(self.source.exists())
        self.assertFalse((self.home / "verifier-ran").exists())

    def test_a_signature_that_cannot_be_checked_does_not_block_the_other_or_allow_unsigned(self):
        keyring = self.home / "trusted.gpg"
        keyring.touch()
        minisign_key = {"SWAYSHELL_MINISIGN_KEY": "trusted-test-key"}
        gpg_key = {"SWAYSHELL_GPG_KEYRING": str(keyring)}
        both, tools = ("minisig", "asc"), ("minisign", "gpg")
        environment = dict(self.env)
        for signatures, installed, keys, args, verified in (
            (("asc",), tools, {}, ("--allow-unsigned",), ""),
            (("minisig",), tools, {}, ("--allow-unsigned",), ""),
            (both, tools, gpg_key, (), "gpg\n"),
            (both, ("gpg",), gpg_key, (), "gpg\n"),
            (both, tools, minisign_key, (), "minisign\n"),
            (both, tools, {**minisign_key, **gpg_key}, (), "minisign\ngpg\n"),
        ):
            with self.subTest(signatures=signatures, installed=installed, keys=sorted(keys)):
                self.env = {**environment, **keys}
                for tool in tools:
                    (self.bin / tool).unlink(missing_ok=True)
                for tool in installed:
                    self.stub(tool, f'printf "{tool}\\n" >> "$LOG"\n')
                for extension in both:
                    signature = self.release_assets / ("SHA256SUMS." + extension)
                    signature.unlink(missing_ok=True)
                    if extension in signatures:
                        signature.write_text("fixture")
                shutil.rmtree(self.source, ignore_errors=True)
                self.log.unlink(missing_ok=True)
                result = self.bootstrap("--yes", *args)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.log.read_text(), verified + "installer <--yes>\n")
                self.assertEqual("Firma omitida" in result.stderr, not verified, result.stderr)

    def test_signature_transport_failure_cannot_downgrade_to_checksum_only(self):
        self.fake_git()
        self.stub("minisign")
        source = (self.bin / "curl").read_text()
        source = source.replace('asset=$RELEASE_ASSETS/${url##*/}',
                                'if [[ $url == *.minisig ]]; then printf 500; exit 0; fi\n'
                                'asset=$RELEASE_ASSETS/${url##*/}')
        (self.bin / "curl").write_text(source)
        result = self.bootstrap("--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("comprobar la firma", result.stderr)
        self.assertFalse(self.source.exists())

    def test_release_signature_success_precedes_installer_and_is_idempotent(self):
        self.fake_git()
        (self.release_assets / "SHA256SUMS.minisig").write_text("fixture")
        self.env["SWAYSHELL_MINISIGN_KEY"] = "trusted-test-key"
        self.stub("minisign", 'printf "verified\\n" >> "$LOG"\n')
        for _ in range(2):
            result = self.bootstrap("--yes")
            self.assertEqual(result.returncode, 0, result.stderr)
        lines = self.log.read_text().splitlines()
        self.assertEqual(lines, ["verified", "installer <--yes>"] * 2)
        self.assertEqual(list(self.source.parent.glob("swayshell-src.previous.*")), [])

    def test_release_rejects_archive_links_before_extraction(self):
        self.fake_git()
        archive = self.release_assets / "swayshell-v1.tar.gz"
        with tarfile.open(archive, "w:gz") as bundle:
            member = tarfile.TarInfo("swayshell/escape")
            member.type = tarfile.SYMTYPE
            member.linkname = str(self.home)
            bundle.addfile(member)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        (self.release_assets / "SHA256SUMS").write_text(f"{digest}  {archive.name}\n")
        for language, message in (("es", "Archivo de release inseguro"), ("en", "Unsafe release archive")):
            self.env["LANG"] = language
            result = self.bootstrap("--yes")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(message, result.stderr)
            self.assertFalse(self.source.exists())

    def test_release_missing_installer_is_localized(self):
        archive = self.release_assets / "swayshell-v1.tar.gz"
        with tarfile.open(archive, "w:gz") as bundle:
            bundle.addfile(tarfile.TarInfo("swayshell/README"))
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        (self.release_assets / "SHA256SUMS").write_text(f"{digest}  {archive.name}\n")
        for language, message in (("es", "Falta el instalador del release"), ("en", "Missing release installer")):
            self.env["LANG"] = language
            result = self.bootstrap("--yes")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(message, result.stderr)
            self.assertFalse(self.source.exists())

    # Installing from files already on the system (swayshell-iso leaves them): the checks of a release,
    # nothing downloaded.
    def local_release(self, *args):
        """Run the bootstrap on the release that make_release built, with curl failing if it is ever called."""
        self.env.pop("SWAYSHELL_RELEASE", None)
        self.stub("curl", "exit 99\n")
        return self.bootstrap("--yes", "--from-file", str(self.release_assets / "swayshell-v1.tar.gz"),
                              "--sums", str(self.release_assets / "SHA256SUMS"), *args)

    def test_from_file_installs_without_downloading_anything(self):
        for language, warning in (("es", "solo detecta corrupción"), ("en", "only detects corruption")):
            with self.subTest(language=language):
                self.env["LANG"] = language
                result = self.local_release()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(warning, result.stderr)
                self.assertTrue((self.source / "scripts/install.sh").is_file())
                self.assertEqual(list(self.source.parent.glob(".swayshell-release.*")), [])
        self.assertEqual(self.log.read_text(), "installer <--yes>\n" * 2)

    def test_from_file_is_idempotent(self):
        for _ in range(3):
            result = self.local_release()
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.log.read_text(), "installer <--yes>\n" * 3)
        self.assertEqual(list(self.source.parent.glob("swayshell-src.previous.*")), [])

    def test_from_file_ignores_lines_of_other_files_in_the_sums(self):
        sums = self.release_assets / "SHA256SUMS"
        sums.write_text(f"{'0' * 64}  swayshell.iso\n{sums.read_text()}")
        result = self.local_release()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.log.read_text(), "installer <--yes>\n")

    def test_from_file_tolerates_the_line_of_the_other_release_file_in_any_order(self):
        sums = self.release_assets / "SHA256SUMS"
        tarball_line = sums.read_text()
        iso_line = f"{hashlib.sha256(b'iso').hexdigest()}  swayshell-v1-x86_64.iso\n"
        for label, text in (("iso-last", tarball_line + iso_line), ("iso-first", iso_line + tarball_line)):
            with self.subTest(order=label):
                if self.log.exists():
                    self.log.unlink()
                sums.write_text(text)
                result = self.local_release()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.log.read_text(), "installer <--yes>\n")

    def test_from_file_does_not_trust_the_line_of_another_file_for_the_tarball(self):
        sums = self.release_assets / "SHA256SUMS"
        digest = hashlib.sha256(b"not the tarball").hexdigest()
        sums.write_text(f"{digest}  swayshell-v1-x86_64.iso\n")
        result = self.local_release()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("Falta SHA-256 del release", result.stderr)
        self.assertFalse(self.source.exists())
        self.assertFalse(self.log.exists())

    def test_from_file_rejects_a_tampered_tarball_in_both_languages(self):
        archive = self.release_assets / "swayshell-v1.tar.gz"
        archive.write_bytes(archive.read_bytes() + b"x")
        for language, message in (("es", "SHA-256 no coincide"), ("en", "SHA-256 mismatch")):
            with self.subTest(language=language):
                self.env["LANG"] = language
                result = self.local_release()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(message, result.stderr)
                self.assertFalse(self.source.exists())
                self.assertFalse(self.log.exists())

    def test_from_file_rejects_a_missing_or_wrong_digest_line(self):
        sums = self.release_assets / "SHA256SUMS"
        good = sums.read_text()
        for text, message in (("", "Falta SHA-256 del release"), (f"{'a' * 64}  other.tar.gz\n", "Falta SHA-256 del release"),
                              (good + good, "SHA-256 duplicado"), (f"{'a' * 63}  swayshell-v1.tar.gz\n", "SHA-256 malformado"),
                              (f"{'0' * 64}  swayshell-v1.tar.gz\n", "SHA-256 no coincide")):
            with self.subTest(text=text):
                sums.write_text(text)
                result = self.local_release()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(message, result.stderr)
                self.assertFalse(self.source.exists())
                self.assertFalse(self.log.exists())

    def test_from_file_rejects_archive_links_before_extraction(self):
        archive = self.release_assets / "swayshell-v1.tar.gz"
        with tarfile.open(archive, "w:gz") as bundle:
            member = tarfile.TarInfo("swayshell/escape")
            member.type = tarfile.SYMTYPE
            member.linkname = str(self.home)
            bundle.addfile(member)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        (self.release_assets / "SHA256SUMS").write_text(f"{digest}  {archive.name}\n")
        result = self.local_release()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("Archivo de release inseguro", result.stderr)
        self.assertFalse(self.source.exists())

    def test_from_file_and_sums_go_together_and_refuse_the_download_options(self):
        archive = str(self.release_assets / "swayshell-v1.tar.gz")
        sums = str(self.release_assets / "SHA256SUMS")
        both = ("--from-file", archive, "--sums", sums)
        cases = (
            (("--from-file", archive), {}, "Usa --from-file y --sums juntos", "Use --from-file and --sums together"),
            (("--sums", sums), {}, "Usa --from-file y --sums juntos", "Use --from-file and --sums together"),
            (("--from-file", "", "--sums", sums), {}, "Usa --from-file y --sums juntos", "Use --from-file and --sums together"),
            (("--from-file",), {}, "Falta la ruta del tarball", "Missing tarball path"),
            (("--sums",), {}, "Falta la ruta de SHA256SUMS", "Missing SHA256SUMS path"),
            ((*both, "--release", "v1"), {}, ": --release.", ": --release."),
            ((*both, "--allow-unsigned"), {}, ": --allow-unsigned.", ": --allow-unsigned."),
            ((*both, "--require-signature"), {}, ": --require-signature.", ": --require-signature."),
            (both, {"SWAYSHELL_RELEASE": "v1"}, ": SWAYSHELL_RELEASE.", ": SWAYSHELL_RELEASE."),
        )
        self.stub("curl", "exit 99\n")
        base = dict(self.env)
        base.pop("SWAYSHELL_RELEASE", None)
        for args, extra, spanish, english in cases:
            for language, message in (("es", spanish), ("en", english)):
                with self.subTest(args=args, extra=extra, language=language):
                    self.env = {**base, **extra, "LANG": language}
                    result = self.bootstrap("--yes", *args)
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn(message, result.stderr)
                    self.assertFalse(self.source.exists())
                    self.assertFalse(self.log.exists())

    def test_from_file_needs_regular_files_with_the_release_name(self):
        archive = self.release_assets / "swayshell-v1.tar.gz"
        sums = self.release_assets / "SHA256SUMS"
        link = self.home / "swayshell-v2.tar.gz"
        link.symlink_to(archive)
        sums_link = self.home / "SUMS-LINK"
        sums_link.symlink_to(sums)
        renamed = self.home / "release.tar.gz"
        shutil.copy(archive, renamed)
        directory = self.home / "swayshell-v3.tar.gz"
        directory.mkdir()
        self.env.pop("SWAYSHELL_RELEASE", None)
        self.stub("curl", "exit 99\n")
        cases = (
            ((str(self.home / "missing.tar.gz"), str(sums)), "archivos regulares"),
            ((str(link), str(sums)), "archivos regulares"),
            ((str(archive), str(sums_link)), "archivos regulares"),
            ((str(directory), str(sums)), "archivos regulares"),
            ((str(renamed), str(sums)), "swayshell-ETIQUETA.tar.gz"),
        )
        for (tarball, digests), message in cases:
            for mode in ("--yes", "--dry-run"):
                with self.subTest(tarball=tarball, sums=digests, mode=mode):
                    result = self.bootstrap(mode, "--from-file", tarball, "--sums", digests)
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn(message, result.stderr)
                    self.assertFalse(self.source.exists())
                    self.assertFalse(self.log.exists())

    def test_from_file_dry_run_names_the_plan_and_changes_nothing(self):
        result = self.local_release("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("sin descargar nada", result.stdout)
        self.assertFalse(self.source.exists())
        self.assertFalse(self.log.exists())
        self.env["LANG"] = "en"
        result = self.local_release("--dry-run")
        self.assertIn("without downloading anything", result.stdout)

    def test_from_file_is_refused_over_a_git_checkout(self):
        self.existing_source()
        self.fake_git()
        result = self.local_release()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("ya contiene una copia Git", result.stderr)
        self.assertIn(": --from-file --sums.", result.stderr)
        self.assertFalse(self.log.exists())

    def test_bootstrap_accepts_parent_link_resolving_to_home(self):
        self.fake_git()
        (self.home / ".local").mkdir()
        (self.home / ".local/share").symlink_to(self.home, target_is_directory=True)
        before = set(self.home.rglob("*"))
        result = self.bootstrap("--yes", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(set(self.home.rglob("*")), before)
        result = self.bootstrap("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.home / "swayshell-src/scripts/install.sh").is_file())

    def test_bootstrap_rejects_parent_escape_without_writes(self):
        self.fake_git()
        with tempfile.TemporaryDirectory() as outside:
            (self.home / ".local").symlink_to(outside)
            result = self.bootstrap("--yes", "--dry-run")
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(list(Path(outside).iterdir()), [])

    def test_missing_git_defaults_to_no_with_piped_input(self):
        self.existing_source()
        result = self.bootstrap()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("[S/n]", result.stderr)
        self.assertFalse(self.log.exists())
        self.assertTrue((self.source / ".git").is_dir())

    def run_in_terminal(self, script, answer, *script_args, piped=False, redirect_stdin=False, prompt=b"[S/n]",
                        typed_ahead=b""):
        """Run the script in a terminal; each question gets the next reply, typed once it is on screen.

        The installer discards what was typed before a question, so replies are never sent together.
        `answer` is one reply, or a sequence with one per question.
        """
        replies = [answer] if isinstance(answer, bytes) else list(answer)
        reader, writer = os.pipe()
        pid, terminal = pty.fork()
        if pid == 0:
            os.close(writer)
            if piped:
                os.dup2(reader, 0)
            elif redirect_stdin:
                with open(os.devnull, "rb") as detached:
                    os.dup2(detached.fileno(), 0)
            os.close(reader)
            args = ["bash", "-s"] if piped else ["bash", str(script)]
            os.execve(self.bin / "bash", [*args, *script_args], self.env)  # noqa: S606 - fixed Bash and local script
        os.close(reader)
        self.addCleanup(os.close, terminal)
        output = bytearray()
        asked = 0
        finished = False
        deadline = time.monotonic() + 15
        try:
            with os.fdopen(writer, "wb") as pipe:
                # Queued before the piped script arrives, so before any question can be on screen.
                os.write(terminal, typed_ahead)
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
                if output.count(prompt) > asked:
                    self.assertLess(asked, len(replies), f"Unexpected question: {output.decode(errors='replace')}")
                    os.write(terminal, replies[asked])
                    asked += 1
            else:
                self.fail("Bootstrap did not exit")
            status = reap(pid, timeout=15)
            finished = True
        finally:
            if not finished:
                os.kill(pid, signal.SIGKILL)  # even if it has not made its session yet
                end_group(pid)  # pty.fork made it the leader: what it started goes with it
                reap(pid, timeout=15)
        return os.waitstatus_to_exitcode(status), output.decode()

    def test_missing_git_accepts_enter_from_tty_while_script_is_piped(self):
        self.existing_source()
        self.floating_terminal()
        self.fake_git("git.next")
        status, output = self.run_in_terminal(self.bootstrap_script, b"\n", piped=True)
        self.assertEqual(status, 0, output)
        log = self.log.read_text()
        self.assertIn("dnf <git>", log)
        self.assertIn("foot <-a>\nfoot <swayshell-maintenance>\nfoot <-->", log)
        self.assertNotIn("git <clone>", log)
        self.assertIn("ran", log)
        printed = next(line for line in output.splitlines() if line.startswith(str(self.bin / "sudo")))
        executed = [line.removeprefix("sudo <").removesuffix(">") for line in log.splitlines()
                    if line.startswith("sudo <")]
        self.assertEqual(shlex.split(printed), [str(self.bin / "sudo"), *executed])

    def test_missing_git_discards_an_enter_typed_before_the_question(self):
        self.existing_source()
        self.fake_git("git.next")
        # With python3 and with the shell fallback.
        for python in (True, False):
            with self.subTest(python=python):
                if not python:
                    (self.bin / "python3").unlink()
                status, output = self.run_in_terminal(self.bootstrap_script, b"n\n", piped=True, typed_ahead=b"\n")
                self.assertNotEqual(status, 0, output)
                self.assertIn("[S/n]", output)
                self.assertFalse(self.log.exists(), output)

    def test_missing_git_accepts_explicit_yes_from_tty(self):
        self.existing_source()
        self.floating_terminal()
        self.fake_git("git.next")
        status, output = self.run_in_terminal(self.bootstrap_script, b" \tS \t\n", piped=True)
        self.assertEqual(status, 0, output)
        log = self.log.read_text()
        self.assertIn("dnf <git>", log)
        self.assertIn("foot <-a>", log)

    def test_bootstrap_installs_git_in_the_current_terminal_outside_sway(self):
        self.existing_source()
        self.fake_git("git.next")
        status, output = self.run_in_terminal(self.bootstrap_script, b"\n", piped=True)
        self.assertEqual(status, 0, output)
        self.assertIn("dnf <git>", self.log.read_text())
        self.assertNotIn("foot <", self.log.read_text())

    def test_bootstrap_yes_skips_git_install_without_a_terminal_or_sway(self):
        self.existing_source()
        self.fake_git("git.next")
        result = self.bootstrap("--yes")
        self.assertNotEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.log.exists())
        self.assertTrue((self.source / ".git").is_dir())

    def test_missing_git_rejects_declines_unknown_answers_and_tty_eof(self):
        self.existing_source()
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
        # A Git checkout is only updated: the bootstrap refuses a release tag there.
        self.env.pop("SWAYSHELL_RELEASE", None)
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

    def test_clean_git_tree_updates_in_place_without_release_downloads(self):
        self.existing_source()
        self.fake_git()
        self.stub("curl", "exit 99\n")
        inode = (self.source / ".git").stat().st_ino
        for _ in range(2):
            result = self.bootstrap("--yes")
            self.assertEqual(result.returncode, 0, result.stderr)
        log = self.log.read_text()
        self.assertIn("git <fetch>", log)
        self.assertIn("git <--ff-only>", log)
        self.assertIn("ran", log)
        self.assertEqual((self.source / ".git").stat().st_ino, inode)
        self.assertEqual(list(self.source.parent.glob("swayshell-src.previous.*")), [])

    def test_git_checkout_rejects_release_options_instead_of_ignoring_them(self):
        self.existing_source()
        self.fake_git()
        self.stub("curl", "exit 99\n")
        cases = (
            (("--release", "v1"), {}, "--release"),
            (("--release", ""), {}, "--release"),
            (("--require-signature",), {}, "--require-signature"),
            (("--allow-unsigned",), {}, "--allow-unsigned"),
            ((), {"SWAYSHELL_RELEASE": "v1"}, "SWAYSHELL_RELEASE"),
            (("--release", "v1", "--require-signature", "--allow-unsigned"), {},
             "--release --require-signature --allow-unsigned"),
        )
        base = dict(self.env)
        for language, message in (("es", "ya contiene una copia Git"), ("en", "already contains a Git checkout")):
            for args, extra, named in cases:
                for mode in ("--yes", "--dry-run"):
                    with self.subTest(language=language, args=args, extra=extra, mode=mode):
                        self.env = {**base, **extra, "LANG": language}
                        result = self.bootstrap(mode, *args)
                        self.assertEqual(result.returncode, 1, result.stderr)
                        self.assertIn(message, result.stderr)
                        self.assertIn(f": {named}.", result.stderr)
                        self.assertIn(str(self.source), result.stderr)
                        self.assertEqual(result.stdout, "")
                        # Nothing ran: neither Git nor the installer.
                        self.assertFalse(self.log.exists())

    def test_git_checkout_rejects_release_options_before_installing_git(self):
        self.existing_source()
        self.floating_terminal()
        self.fake_git("git.next")
        result = self.bootstrap("--yes", "--release", "v1")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("--release", result.stderr)
        self.assertNotIn("sudo", result.stderr)
        self.assertFalse(self.log.exists())

    def test_git_checkout_accepts_an_empty_release_variable(self):
        self.existing_source()
        self.fake_git()
        self.env["SWAYSHELL_RELEASE"] = ""
        result = self.bootstrap("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ran", self.log.read_text())

    # The channel (docs/ACTUALIZACIONES.md) decides where a rerun moves a Git checkout. These use real Git
    # against a local upstream that the `git` stub puts in place of the official origin.
    def real_git(self, *args):
        env = {"PATH": "/usr/bin", "HOME": str(self.home), "GIT_CONFIG_GLOBAL": "/dev/null",
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_ALLOW_PROTOCOL": "file",
               "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
        result = subprocess.run(  # noqa: S603 - fixed Git on fixture repositories
            ["/usr/bin/git", *args], env=env, capture_output=True, text=True, check=False, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def real_upstream(self, *history, lightweight=("v0.0.1",)):
        """Commits on main, in order: (name, tags). A commit's installer logs its name and arguments."""
        self.env.pop("SWAYSHELL_RELEASE", None)
        self.upstream = self.home / "upstream"
        self.real_git("init", "-q", "-b", "main", str(self.upstream))
        commits = []
        for name, tags in history:
            script = self.upstream / "scripts/install.sh"
            script.parent.mkdir(exist_ok=True)
            script.write_text(f'printf "{name} <%s>\\n" "$@" >> "$LOG"\n', encoding="utf-8")
            self.real_git("-C", str(self.upstream), "add", "scripts/install.sh")
            self.real_git("-C", str(self.upstream), "commit", "-q", "-m", name)
            for tag in tags:
                self.real_git("-C", str(self.upstream), "tag", *(() if tag in lightweight else ("-a", "-m", tag)), tag)
            commits.append(self.real_git("-C", str(self.upstream), "rev-parse", "HEAD"))
        # Only the official origin is replaced, and only for the transport; its URL stays in the checkout.
        self.stub("git", 'out=()\nwhile (( $# )); do\n'
                  '  if [[ $1 == -c && ( $2 == protocol.allow=never || $2 == protocol.https.allow=always ) ]]; then\n'
                  '    shift 2; continue; fi\n'
                  f'  if [[ $1 == {shlex.quote(ORIGIN)} ]]; then out+=({shlex.quote(str(self.upstream))}); '
                  'else out+=("$1"); fi\n'
                  '  shift\ndone\n'
                  'GIT_ALLOW_PROTOCOL=file exec /usr/bin/git "${out[@]}"\n')
        return commits

    def real_checkout(self, tag=None, *, depth=True):
        """A checkout as the installers leave it: a clone (at a release tag, adopted as main) or the quick install."""
        arguments = ["clone", "-q", *(("--depth", "1") if depth else ()), *(("--branch", tag) if tag else ())]
        self.real_git(*arguments, f"file://{self.upstream}", str(self.source))
        if tag:
            self.real_git("-C", str(self.source), "switch", "-q", "-c", "main")
            self.real_git("-C", str(self.source), "config", "branch.main.remote", "origin")
            self.real_git("-C", str(self.source), "config", "branch.main.merge", "refs/heads/main")
        self.real_git("-C", str(self.source), "remote", "set-url", "origin", ORIGIN)

    def head(self):
        return self.real_git("-C", str(self.source), "rev-parse", "HEAD")

    def set_channel(self, content):
        config = self.home / ".config/swayshell/config.json"
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(content, encoding="utf-8")

    def test_rerun_keeps_a_stable_install_on_the_latest_release_instead_of_main(self):
        commits = self.real_upstream(("one", ("v0.0.1",)), ("two", ("v0.0.2",)), ("dev", ()))
        for content in (None, '{"updateChannel": "stable"}'):
            with self.subTest(config=content):
                shutil.rmtree(self.source, ignore_errors=True)
                self.log.unlink(missing_ok=True)
                self.real_checkout("v0.0.1")
                if content is not None:
                    self.set_channel(content)
                result = self.bootstrap("--yes")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.head(), commits[1])
                self.assertNotEqual(self.head(), commits[2])
                self.assertEqual(self.log.read_text(), "two <--yes>\n")
                # Running it again changes nothing.
                self.assertEqual(self.bootstrap("--yes").returncode, 0)
                self.assertEqual(self.head(), commits[1])

    def test_stable_picks_the_highest_release_by_number_and_ignores_other_tags(self):
        commits = self.real_upstream(
            ("c1", ("v0.0.1",)), ("c2", ("v0.0.9",)), ("c3", ("v0.0.10",)),
            ("c4", ("v0.0.11-rc1", "v01.0.0", "latest")), ("dev", ()))
        self.real_checkout("v0.0.1")
        result = self.bootstrap("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.head(), commits[2])
        self.assertEqual(self.log.read_text(), "c3 <--yes>\n")

    def test_main_channel_still_follows_main(self):
        commits = self.real_upstream(("one", ("v0.0.1",)), ("two", ("v0.0.2",)), ("dev", ()))
        self.real_checkout("v0.0.1")
        self.set_channel('{"updateChannel": "main"}')
        result = self.bootstrap("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.head(), commits[2])
        self.assertEqual(self.log.read_text(), "dev <--yes>\n")

    def test_an_interruption_waits_for_the_merge_and_then_ends_the_bootstrap(self):
        started, done = self.home / "merge.started", self.home / "merge.done"
        for channel, expected in (("stable", 1), ("main", 2)):
            for number in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
                with self.subTest(channel=channel, signal=number.name):
                    for path in (self.source, self.home / "upstream"):
                        shutil.rmtree(path, ignore_errors=True)
                    for path in (self.log, started, done):
                        path.unlink(missing_ok=True)
                    commits = self.real_upstream(("one", ("v0.0.1",)), ("two", ("v0.0.2",)), ("dev", ()))
                    self.real_checkout("v0.0.1")
                    self.set_channel(f'{{"updateChannel": "{channel}"}}')
                    # La fusión tarda; la señal va al grupo del bootstrap mientras está en marcha.
                    git = self.bin / "git"
                    slow = (f'if [[ " ${{out[*]}} " == *" merge --ff-only "* ]]; then : > {shlex.quote(str(started))}; '
                            f'/usr/bin/sleep 1.5; : > {shlex.quote(str(done))}; fi\n')
                    last = "GIT_ALLOW_PROTOCOL=file exec"
                    git.write_text(git.read_text(encoding="utf-8").replace(last, slow + last), encoding="utf-8")
                    with self.bootstrap_script.open("rb") as script:
                        status, output = signal_group(
                            [str(self.bin / "bash"), "-s", "--", "--yes"], started, number,
                            stdin=script, env=self.env)
                    self.assertEqual(status, -number, output)
                    self.assertTrue(done.exists(), output)
                    self.assertEqual(self.head(), commits[expected])
                    # Interrumpido no sigue: el instalador no llega a ejecutarse.
                    self.assertFalse(self.log.exists(), output)

    def test_xdg_config_home_selects_the_channel(self):
        commits = self.real_upstream(("one", ("v0.0.1",)), ("two", ("v0.0.2",)), ("dev", ()))
        self.real_checkout("v0.0.1")
        config = self.home / "xdg/swayshell/config.json"
        config.parent.mkdir(parents=True)
        config.write_text('{"updateChannel": "main"}', encoding="utf-8")
        self.set_channel('{"updateChannel": "stable"}')
        self.env["XDG_CONFIG_HOME"] = str(self.home / "xdg")
        self.assertEqual(self.bootstrap("--yes").returncode, 0)
        self.assertEqual(self.head(), commits[2])

    def test_stable_never_leaves_a_checkout_that_is_ahead_of_the_release(self):
        # The quick install clones main, which is ahead of the last release: shallow hides why.
        for depth in (True, False):
            with self.subTest(depth=depth):
                shutil.rmtree(self.source, ignore_errors=True)
                shutil.rmtree(self.home / "upstream", ignore_errors=True)
                self.log.unlink(missing_ok=True)
                commits = self.real_upstream(("one", ("v0.0.1",)), ("two", ()), ("dev", ()))
                self.real_checkout(depth=depth)
                result = self.bootstrap("--yes")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.head(), commits[2])
                self.assertIn("por delante del último release estable", result.stderr)
                self.assertEqual(self.log.read_text(), "dev <--yes>\n")

    def test_stable_refuses_a_shallow_checkout_that_diverged_from_the_release(self):
        # A depth-1 copy of main whose origin then rewrote main and published v0.0.2 on the new history:
        # the copy hides why it cannot fast-forward, but it is not ahead of anything.
        self.real_upstream(("one", ("v0.0.1",)), ("dev", ()))
        self.real_checkout()
        old = self.head()
        shutil.rmtree(self.home / "upstream")
        commits = self.real_upstream(("fresh", ("v0.0.2",)), ("fresh-dev", ()))
        self.assertNotIn(old, commits)
        for language, message, ahead in (("es", "avance rápido al último release", "por delante"),
                                         ("en", "fast-forwarded to the latest release", "already ahead")):
            with self.subTest(language=language):
                self.env["LANG"] = language
                result = self.bootstrap("--yes")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(message, result.stderr)
                self.assertNotIn(ahead, result.stderr)
                self.assertEqual(self.head(), old)
                self.assertFalse(self.log.exists())

    def test_stable_refuses_a_complete_checkout_that_diverged_from_the_release(self):
        commits = self.real_upstream(("one", ("v0.0.1",)), ("two", ("v0.0.2",)))
        self.real_checkout("v0.0.1", depth=False)
        (self.source / "local").write_text("local commit\n", encoding="utf-8")
        self.real_git("-C", str(self.source), "add", "local")
        self.real_git("-C", str(self.source), "commit", "-q", "-m", "local")
        local = self.head()
        for language, message in (("es", "avance rápido al último release"), ("en", "fast-forwarded to the latest release")):
            self.env["LANG"] = language
            result = self.bootstrap("--yes")
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn(message, result.stderr)
            self.assertEqual(self.head(), local)
            self.assertNotEqual(local, commits[1])
            self.assertFalse(self.log.exists())

    def test_stable_without_published_releases_never_falls_back_to_main(self):
        commits = self.real_upstream(("one", ()), ("dev", ()))
        self.real_checkout(depth=False)
        self.real_git("-C", str(self.source), "reset", "-q", "--hard", commits[0])
        for language, message in (("es", "No hay tags estables"), ("en", "No stable vX.Y.Z tags")):
            self.env["LANG"] = language
            result = self.bootstrap("--yes")
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn(message, result.stderr)
            self.assertEqual(self.head(), commits[0])
            self.assertFalse(self.log.exists())

    def test_an_invalid_channel_stops_before_touching_the_checkout(self):
        commits = self.real_upstream(("one", ("v0.0.1",)), ("dev", ()))
        self.real_checkout("v0.0.1")
        for content in ('{"updateChannel": "beta"}', '{"updateChannel": null}', "not json", "[]"):
            for language, message in (("es", "canal válido"), ("en", "valid channel")):
                with self.subTest(config=content, language=language):
                    self.set_channel(content)
                    self.env["LANG"] = language
                    result = self.bootstrap("--yes")
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn(message, result.stderr)
                    self.assertEqual(self.head(), commits[0])
                    self.assertFalse(self.log.exists())

    def test_dry_run_changes_nothing_for_either_channel(self):
        commits = self.real_upstream(("one", ("v0.0.1",)), ("two", ("v0.0.2",)), ("dev", ()))
        self.real_checkout("v0.0.1")
        cases = (
            (None, "es", "canal stable", "sin pasar a main"),
            ('{"updateChannel": "stable"}', "en", "stable channel", "never to main"),
            ('{"updateChannel": "main"}', "es", "canal main", "hasta main"),
            ('{"updateChannel": "main"}', "en", "main channel", "to main of"),
        )
        for content, language, channel, destination in cases:
            with self.subTest(config=content, language=language):
                if content is not None:
                    self.set_channel(content)
                self.env["LANG"] = language
                result = self.bootstrap("--dry-run")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(str(self.source), result.stdout)
                self.assertIn(channel, result.stdout)
                self.assertIn(destination, result.stdout)
                self.assertEqual(self.head(), commits[0])
                self.assertFalse(self.log.exists())

    def guard_git(self, guard):
        """Run `guard` (Bash, with "$@" the Git arguments) before the Git that follows the fixture origin."""
        real = self.bin / "git-real"
        if not real.exists():
            (self.bin / "git").rename(real)
        # The bootstrap runs Git under `env -i`: STUB_BIN is gone there, so the path is fixed in the stub.
        self.stub("git", guard + f'exec {shlex.quote(str(real))} "$@"\n')

    def test_dry_run_never_touches_the_network_for_either_channel(self):
        commits = self.real_upstream(("one", ("v0.0.1",)), ("two", ("v0.0.2",)), ("dev", ()))
        self.real_checkout("v0.0.1")
        self.guard_git('for argument in "$@"; do case $argument in\n'
                       '  ls-remote|fetch|clone|pull|push) : > "$HOME/network"; exit 99 ;;\n'
                       'esac; done\n')
        shutil.rmtree(self.upstream)
        for content in (None, '{"updateChannel": "main"}'):
            for language in ("es", "en"):
                with self.subTest(config=content, language=language):
                    if content is not None:
                        self.set_channel(content)
                    self.env["LANG"] = language
                    result = self.bootstrap("--dry-run")
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertFalse((self.home / "network").exists())
                    self.assertEqual(self.head(), commits[0])
                    self.assertFalse(self.log.exists())

    def test_dry_run_mentions_the_checkout_that_is_ahead_or_diverged_on_stable(self):
        self.real_upstream(("one", ("v0.0.1",)), ("dev", ()))
        self.real_checkout("v0.0.1")
        for language, ahead, diverged in (("es", "ya va por delante", "desviada"),
                                          ("en", "already ahead", "diverged")):
            with self.subTest(language=language):
                self.env["LANG"] = language
                result = self.bootstrap("--dry-run")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(ahead, result.stdout)
                self.assertIn(diverged, result.stdout)

    def test_stable_follows_a_release_that_was_rewritten_upstream(self):
        commits = self.real_upstream(("one", ("v0.0.1",)), ("two", ("v0.0.2",)))
        self.real_checkout("v0.0.1")
        self.assertEqual(self.bootstrap("--yes").returncode, 0)
        self.assertEqual(self.head(), commits[1])
        # The origin publishes v0.0.2 again on a sibling of the commit the copy already fetched.
        upstream = str(self.upstream)
        self.real_git("-C", upstream, "switch", "-q", "-c", "rewrite", commits[0])
        (self.upstream / "scripts/install.sh").write_text('printf "rewritten <%s>\n" "$@" >> "$LOG"\n', encoding="utf-8")
        self.real_git("-C", upstream, "commit", "-q", "-a", "-m", "rewritten")
        rewritten = self.real_git("-C", upstream, "rev-parse", "HEAD")
        self.real_git("-C", upstream, "tag", "-f", "v0.0.2", rewritten)
        self.real_git("-C", str(self.source), "reset", "-q", "--hard", commits[0])
        self.log.unlink()
        result = self.bootstrap("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.head(), rewritten)
        self.assertEqual(self.log.read_text(), "rewritten <--yes>\n")

    def test_stable_leaves_a_local_tag_of_the_same_name_alone(self):
        commits = self.real_upstream(("one", ("v0.0.1",)), ("two", ("v0.0.2",)))
        self.real_checkout("v0.0.1")
        self.real_git("-C", str(self.source), "tag", "v0.0.2", commits[0])
        result = self.bootstrap("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.head(), commits[1])
        self.assertEqual(self.real_git("-C", str(self.source), "rev-parse", "refs/tags/v0.0.2"), commits[0])

    def test_stable_refuses_a_release_tag_that_is_not_a_commit(self):
        commits = self.real_upstream(("one", ("v0.0.1",)), ("two", ()))
        tree = self.real_git("-C", str(self.upstream), "rev-parse", "HEAD^{tree}")
        self.real_git("-C", str(self.upstream), "tag", "v0.0.2", tree)
        self.real_checkout("v0.0.1")
        for language, message in (("es", "no es un commit"), ("en", "is not a commit")):
            with self.subTest(language=language):
                self.env["LANG"] = language
                result = self.bootstrap("--yes")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(message, result.stderr)
                self.assertEqual(self.head(), commits[0])
                self.assertFalse(self.log.exists())

    def test_stable_stops_when_the_releases_cannot_be_queried_or_fetched(self):
        commits = self.real_upstream(("one", ("v0.0.1",)), ("two", ("v0.0.2",)))
        self.real_checkout("v0.0.1")
        self.guard_git('for argument in "$@"; do case $argument in\n'
                       '  fetch) echo "fatal: injected" >&2; exit 128 ;;\n'
                       'esac; done\n')
        for language, message in (("es", "No se pudo traer el release v0.0.2"), ("en", "Could not fetch the v0.0.2 release")):
            with self.subTest(step="fetch", language=language):
                self.env["LANG"] = language
                result = self.bootstrap("--yes")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(message, result.stderr)
                self.assertEqual(self.head(), commits[0])
                self.assertFalse(self.log.exists())
        shutil.rmtree(self.upstream)
        for language, message in (("es", "No se pudieron consultar los releases"), ("en", "Could not query the published releases")):
            with self.subTest(step="ls-remote", language=language):
                self.guard_git("")
                self.env["LANG"] = language
                result = self.bootstrap("--yes")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(message, result.stderr)
                self.assertEqual(self.head(), commits[0])
                self.assertFalse(self.log.exists())

    def test_stable_reports_a_git_failure_comparing_a_complete_copy_as_a_failure(self):
        self.real_upstream(("one", ("v0.0.1",)), ("two", ("v0.0.2",)))
        self.real_checkout("v0.0.1", depth=False)
        (self.source / "local").write_text("local commit\n", encoding="utf-8")
        self.real_git("-C", str(self.source), "add", "local")
        self.real_git("-C", str(self.source), "commit", "-q", "-m", "local")
        local = self.head()
        # Only the walk from the release (the one that tells ahead from diverged) fails fatally.
        self.guard_git('args=("$@")\nfor index in "${!args[@]}"; do\n'
                       '  if [[ ${args[index]} == --is-ancestor && ${args[index + 1]} != HEAD ]]; then\n'
                       '    echo "fatal: injected" >&2; exit 128; fi\n'
                       'done\n')
        for language, message in (("es", "Git falló al comparar"), ("en", "Git failed while comparing")):
            with self.subTest(language=language):
                self.env["LANG"] = language
                result = self.bootstrap("--yes")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(message, result.stderr)
                self.assertNotIn("avance rápido", result.stderr)
                self.assertNotIn("fast-forwarded", result.stderr)
                self.assertEqual(self.head(), local)
                self.assertFalse(self.log.exists())

    def test_stable_reports_a_git_failure_checking_for_a_fast_forward_as_a_failure(self):
        commits = self.real_upstream(("one", ("v0.0.1",)), ("two", ("v0.0.2",)))
        # Only the first check (is HEAD part of the release?) fails fatally, in a shallow and a complete copy.
        for depth in (True, False):
            shutil.rmtree(self.source, ignore_errors=True)
            self.real_checkout("v0.0.1", depth=depth)
            self.guard_git('args=("$@")\nfor index in "${!args[@]}"; do\n'
                           '  if [[ ${args[index]} == --is-ancestor && ${args[index + 1]} == HEAD ]]; then\n'
                           '    echo "fatal: injected" >&2; exit 128; fi\n'
                           'done\n')
            for language, message in (("es", "Git falló al comparar"), ("en", "Git failed while comparing")):
                with self.subTest(shallow=depth, language=language):
                    self.env["LANG"] = language
                    result = self.bootstrap("--yes")
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn(message, result.stderr)
                    self.assertNotIn("avance rápido", result.stderr)
                    self.assertNotIn("fast-forwarded", result.stderr)
                    self.assertEqual(self.head(), commits[0])
                    self.assertFalse(self.log.exists())

    def test_main_distinguishes_a_diverged_copy_from_a_git_failure(self):
        self.real_upstream(("one", ("v0.0.1",)), ("dev", ()))
        self.set_channel('{"updateChannel": "main"}')
        for depth in (True, False):
            shutil.rmtree(self.source, ignore_errors=True)
            self.real_checkout("v0.0.1", depth=depth)
            (self.source / "local").write_text("local commit\n", encoding="utf-8")
            self.real_git("-C", str(self.source), "add", "local")
            self.real_git("-C", str(self.source), "commit", "-q", "-m", "local")
            local = self.head()
            # A real divergence (status 1) keeps its own message...
            self.guard_git("")
            for language, message in (("es", "no se puede actualizar por avance rápido"),
                                      ("en", "cannot be fast-forwarded")):
                with self.subTest(case="diverged", shallow=depth, language=language):
                    self.env["LANG"] = language
                    result = self.bootstrap("--yes")
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn(message, result.stderr)
                    self.assertNotIn("Git falló", result.stderr)
                    self.assertNotIn("Git failed", result.stderr)
                    self.assertEqual(self.head(), local)
                    self.assertFalse(self.log.exists())
            # ...and a fatal Git error (status 128) is reported as a Git failure, not as a divergence.
            self.guard_git('args=("$@")\nfor index in "${!args[@]}"; do\n'
                           '  if [[ ${args[index]} == --is-ancestor ]]; then\n'
                           '    echo "fatal: injected" >&2; exit 128; fi\n'
                           'done\n')
            for language, message in (("es", "Git falló al comparar la copia con main"),
                                      ("en", "Git failed while comparing the checkout with main")):
                with self.subTest(case="failure", shallow=depth, language=language):
                    self.env["LANG"] = language
                    result = self.bootstrap("--yes")
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn(message, result.stderr)
                    self.assertNotIn("avance rápido", result.stderr)
                    self.assertNotIn("fast-forwarded", result.stderr)
                    self.assertEqual(self.head(), local)
                    self.assertFalse(self.log.exists())

    def test_main_stops_with_a_message_when_main_cannot_be_fetched(self):
        self.real_upstream(("one", ("v0.0.1",)), ("dev", ()))
        self.set_channel('{"updateChannel": "main"}')
        self.real_checkout("v0.0.1")
        before = self.head()
        self.guard_git('for argument in "$@"; do case $argument in\n'
                       '  fetch) echo "fatal: injected" >&2; exit 128 ;;\n'
                       'esac; done\n')
        for language, message in (("es", "No se pudo traer main del origen."),
                                  ("en", "Could not fetch main from the origin.")):
            with self.subTest(language=language):
                self.env["LANG"] = language
                result = self.bootstrap("--yes")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(message, result.stderr)
                self.assertNotIn("Git falló", result.stderr)
                self.assertNotIn("Git failed", result.stderr)
                self.assertEqual(self.head(), before)
                self.assertFalse(self.log.exists())

    def test_dry_run_rejects_an_invalid_channel_like_a_real_run(self):
        commits = self.real_upstream(("one", ("v0.0.1",)), ("dev", ()))
        self.real_checkout("v0.0.1")
        for content in ('{"updateChannel": "beta"}', "not json"):
            for language, message in (("es", "canal válido"), ("en", "valid channel")):
                with self.subTest(config=content, language=language):
                    self.set_channel(content)
                    self.env["LANG"] = language
                    result = self.bootstrap("--dry-run")
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn(message, result.stderr)
                    self.assertEqual(result.stdout, "")
                    self.assertEqual(self.head(), commits[0])
                    self.assertFalse(self.log.exists())

    def test_optionals_are_declined_without_tty_and_installation_continues(self):
        for name in ("quickshell", "sway", "foot", "git", "brave-browser"):
            self.stub(name)
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Necesario para Aplicaciones web y Mensajería", result.stderr)
        self.assertEqual(result.stderr.count("[S/n]"), 1)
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
                self.assertIn("Instalar → Desarrollo → mise", result.stderr)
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
                self.assertNotIn("Nerd Font", result.stderr)
                self.assertNotIn("Noto Sans Symbols 2", result.stderr)
        self.stub_fonts("Noto Sans Symbols 2")
        only_nerd = self.install("--yes", "--dry-run")
        self.assertEqual(only_nerd.returncode, 0, only_nerd.stderr)
        self.assertIn("- Nerd Font.", only_nerd.stderr)
        self.assertNotIn("Noto Sans Symbols 2", only_nerd.stderr)
        self.stub_fonts("JetBrainsMono Nerd Font")
        only_symbols = self.install("--yes", "--dry-run")
        self.assertEqual(only_symbols.returncode, 0, only_symbols.stderr)
        self.assertIn("- Noto Sans Symbols 2.", only_symbols.stderr)
        self.assertNotIn("Nerd Font", only_symbols.stderr)
        self.stub_fonts("DejaVu Sans")
        without_nerd = self.install("--yes", "--dry-run")
        self.assertEqual(without_nerd.returncode, 0, without_nerd.stderr)
        self.assertIn("- Nerd Font.", without_nerd.stderr)
        self.assertNotIn("Noto Sans Symbols 2", without_nerd.stderr)

    def test_optionals_share_one_prompt_and_one_transaction(self):
        (self.bin / "fuzzel").unlink()
        self.floating_terminal()
        self.stub_fonts("Cascadia Mono NF", "Noto Sans Symbols 2")
        for name in ("quickshell", "sway", "git", "chromium", "flatpak",
                     "bluetoothctl", "wlsunset", "fzf", "thunar", "mousepad", "imv", "mpv", "xdg-mime"):
            self.stub(name)
        status, output = self.run_in_terminal(self.install_script, b"\n")
        self.assertEqual(status, 0, output)
        listed, prompt, _ = output.partition("¿Instalar todos los paquetes opcionales?")
        self.assertTrue(prompt, output)
        self.assertIn("btop", listed)
        self.assertIn("fastfetch", listed)
        self.assertEqual(output.count("[S/n]"), 1)
        log = self.log.read_text()
        self.assertEqual(log.count("dnf <install>"), 1)
        self.assertIn("dnf <btop>\ndnf <fastfetch>", log)
        self.assertIn("dnf <fuzzel>", log)

    def test_optional_decline_skips_all_packages_and_explains_whats_missing(self):
        self.floating_terminal()
        self.stub_fonts("Cascadia Mono NF", "Noto Sans Symbols 2")
        for name in ("quickshell", "sway", "git", "chromium", "flatpak", "bluetoothctl", "wlsunset",
                     "fzf", "thunar", "mousepad", "imv", "mpv", "xdg-mime"):
            self.stub(name)
        status, output = self.run_in_terminal(self.install_script, b"n\n")
        self.assertEqual(status, 0, output)
        self.assertEqual(output.count("[S/n]"), 1)
        self.assertIn("btop — No disponible. Monitor de procesos", output)
        self.assertIn("fastfetch — No disponible. Muestra los detalles", output)
        self.assertFalse(self.log.exists())

    def test_required_and_optional_prompts_confirm_separate_transactions(self):
        self.floating_terminal()
        self.fake_git("git.next")
        self.stub_fonts("Cascadia Mono NF", "Noto Sans Symbols 2")
        for name in ("quickshell", "sway", "chromium", "flatpak", "bluetoothctl", "wlsunset",
                     "fastfetch", "fzf", "thunar", "mousepad", "imv", "mpv", "xdg-mime"):
            self.stub(name)
        status, output = self.run_in_terminal(self.install_script, (b"\n", b"\n"))
        self.assertEqual(status, 0, output)
        prompts = [line for line in output.splitlines() if line.endswith("[S/n]")]
        self.assertEqual(prompts, ["¿Instalar las dependencias obligatorias? [S/n]",
                                   "¿Instalar todos los paquetes opcionales? [S/n]"])
        log = self.log.read_text()
        self.assertEqual(log.count("dnf <install>\n"), 2)
        self.assertIn("dnf <install>\ndnf <git>\n", log)
        self.assertTrue(log.endswith("dnf <install>\ndnf <btop>\n"), log)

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

    def test_icon_tools_share_the_required_confirmation_and_transaction(self):
        self.floating_terminal()
        self.leave_only_required_foot_missing()
        self.fake_git("git.next")
        for name in ("git", "bwrap", "icotool", "wrestool"):
            (self.bin / name).unlink()
        status, output = self.run_in_terminal(self.install_script, b"\n")
        self.assertEqual(status, 0, output)
        self.assertEqual(output.count("[S/n]"), 1, output)
        self.assertIn("¿Instalar las dependencias obligatorias?", output)
        log = self.log.read_text()
        self.assertEqual(log.count("dnf <install>\n"), 1)
        self.assertIn("dnf <install>\ndnf <git>\ndnf <bubblewrap>\ndnf <icoutils>\n", log)

    def test_missing_icon_package_does_not_stop_installation(self):
        self.floating_terminal()
        self.leave_only_required_foot_missing()
        self.fake_git("git.next")
        for name in ("git", "bwrap", "icotool", "wrestool"):
            (self.bin / name).unlink()
        (self.bin / "dnf").rename(self.bin / "dnf-available")
        self.stub("dnf", 'for package in "$@"; do [[ $package != icoutils ]] || exit 1; done\n'
                  'exec "$STUB_BIN/dnf-available" "$@"\n')
        status, output = self.run_in_terminal(self.install_script, b"\n")
        self.assertEqual(status, 0, output)
        self.assertEqual(output.count("[S/n]"), 1, output)
        self.assertIn("Aviso: faltan herramientas para los iconos de programas de Windows: icotool wrestool.", output)
        self.assertTrue((self.bin / "git").exists())
        self.assertTrue((self.bin / "bwrap").exists())
        self.assertTrue((self.home / ".local/bin/swayshellctl").exists())

    def test_icon_tools_are_installed_only_if_the_exe_thumbnails_are_accepted(self):
        self.floating_terminal()
        self.leave_only_required_foot_missing()
        self.fake_git("git.next")
        self.thumbnailer.unlink()
        for name in ("git", "bwrap", "icotool", "wrestool"):
            (self.bin / name).unlink()
        status, output = self.run_in_terminal(self.install_script, [b"\n", b"\n"])
        self.assertEqual(status, 0, output)
        self.assertEqual(output.count("[S/n]"), 2, output)
        self.assertIn("¿Activar las miniaturas de programas .exe?", output)
        log = self.log.read_text()
        self.assertIn("dnf <install>\ndnf <git>\n", log)
        self.assertIn("dnf <install>\ndnf <bubblewrap>\ndnf <icoutils>\n", log)
        self.assertIn("exe_thumbnail.py", self.thumbnailer.read_text())

    def test_refused_exe_thumbnails_install_no_icon_tools(self):
        self.floating_terminal()
        self.leave_only_required_foot_missing()
        self.fake_git("git.next")
        self.thumbnailer.unlink()
        for name in ("git", "bwrap", "icotool", "wrestool"):
            (self.bin / name).unlink()
        status, output = self.run_in_terminal(self.install_script, [b"\n", b"n\n"])
        self.assertEqual(status, 0, output)
        log = self.log.read_text()
        self.assertNotIn("bubblewrap", log)
        self.assertNotIn("icoutils", log)
        self.assertFalse(self.thumbnailer.exists())
        self.assertTrue((self.home / ".config/swayshell/exe-thumbnails-opt-out").exists())

    def test_missing_base_icons_and_thumbnails_do_not_stop_installation(self):
        self.floating_terminal()
        self.leave_only_required_foot_missing()
        self.fake_git("git.next")
        (self.bin / "git").unlink()
        self.stub("rpm", 'if [[ $1 == -E ]]; then echo 45; '
                  'elif [[ $3 == papirus-icon-theme ]]; then [[ -x $STUB_BIN/$3 ]]; '
                  'else [[ $3 != tumbler ]]; fi\n')
        (self.bin / "dnf").rename(self.bin / "dnf-available")
        self.stub("dnf", 'for package in "$@"; do [[ $package != tumbler ]] || exit 1; done\n'
                  'exec "$STUB_BIN/dnf-available" "$@"\n')
        status, output = self.run_in_terminal(self.install_script, b"\n")
        self.assertEqual(status, 0, output)
        self.assertIn("¿Instalar las dependencias obligatorias?", output)
        self.assertIn("Aviso: faltan iconos, miniaturas o herramientas de captura: tumbler.", output)
        self.assertIn("dnf <papirus-icon-theme>\n", self.log.read_text())
        self.assertTrue((self.bin / "git").exists())
        self.assertTrue((self.home / ".local/bin/swayshellctl").exists())

    def test_fuzzel_is_optional_and_skipped_when_already_installed(self):
        (self.bin / "fuzzel").unlink()
        for name in ("quickshell", "sway", "foot", "git"):
            self.stub(name)
        result = self.install("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("  - fuzzel. ", result.stderr)
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.log.exists())
        self.stub("fuzzel")
        result = self.install("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("  - fuzzel. ", result.stderr)

    def test_optional_dry_run_lists_all_missing_packages_and_their_reasons(self):
        for name in ("quickshell", "sway", "foot", "git", "curl", "pipewire"):
            self.stub(name)
        self.stub("rpm", 'if [[ $1 == -E ]]; then echo 45; '
                  'else [[ $3 != papirus-icon-theme && $3 != tuned-ppd ]]; fi\n')
        for name in ("fuzzel", "qrencode", "wl-copy", "nmcli", "ping", "wg", "firewall-cmd", "ss", "lspci", "fwupdmgr",
                     "powerprofilesctl", "brightnessctl", "ddcutil", "wpctl", "pactl", "pkexec", "udevadm", "swaylock",
                     "swayidle", "pgrep", "grim", "slurp", "notify-send", "bwrap", "icotool", "wrestool", "gio", "gsettings",
                     "update-desktop-database", "update-mime-database", "lsblk", "findmnt", "mount", "udisksctl",
                     "xdg-open", "ntfs-3g.probe", "podman"):
            (self.bin / name).unlink()
        config = self.home / ".config/swayshell/config.json"
        config.parent.mkdir(parents=True)
        config.write_text('{"lang": "en"}', encoding="utf-8")
        result = self.install("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Missing optional packages:", result.stderr)
        self.assertIn("- Podman. Needed for the Windows virtual machine", result.stderr)
        self.assertIn("- qrencode + wl-clipboard. Generates the hotspot QR code", result.stderr)
        listed = [line.removeprefix("  - ").partition(". ")[0] for line in result.stderr.splitlines()
                  if line.startswith("  - ")]
        self.assertEqual(listed, [
            "Nerd Font + Noto Sans Symbols 2", "Chromium", "flatpak", "btop", "bluez", "wlsunset/gammastep",
            "fastfetch", "fzf", "fuzzel", "Thunar", "Mousepad", "imv", "mpv", "qrencode + wl-clipboard",
            "NetworkManager + iputils", "WireGuard", "firewalld + iproute", "pciutils", "fwupd", "power-profiles-daemon",
            "Podman", "brightnessctl + ddcutil", "WirePlumber + pactl", "polkit + udev", "swaylock + swayidle + procps-ng",
            "util-linux + util-linux + util-linux + udisks2 + xdg-utils + ntfs-3g",
            "xdg-mime + gio (GLib) + gsettings (GLib) + desktop-file-utils + shared-mime-info",
        ])
        self.assertNotIn("[Y/n]", result.stderr)
        commands = [shlex.split(line) for line in result.stderr.splitlines() if line.startswith(str(self.bin / "sudo"))]
        self.assertEqual(len(commands), 2)
        standard, optional = commands
        self.assertEqual(standard[:2], [str(self.bin / "sudo"), "/usr/bin/dnf"])
        self.assertEqual(standard[standard.index("install") + 1:],
                         ["papirus-icon-theme", "grim", "slurp", "wl-clipboard", "libnotify", "bubblewrap", "icoutils"])
        self.assertIn("qrencode", optional[optional.index("install") + 1:])
        self.assertEqual(optional.count("glib2"), 1)
        for package in ("util-linux", "udisks2", "xdg-utils", "ntfs-3g"):
            self.assertEqual(optional.count(package), 1)
        self.assertNotIn("Unavailable.", result.stderr)
        self.assertFalse(self.log.exists())

    def test_power_profiles_package_is_not_offered_when_tuned_ppd_provides_the_service(self):
        for name in ("quickshell", "sway", "foot", "git"):
            self.stub(name)
        (self.bin / "powerprofilesctl").unlink()
        for installed, offered in (("true", False), ("false", True)):
            with self.subTest(tuned_ppd_installed=installed):
                self.stub("rpm", 'if [[ $1 == -E ]]; then echo 45; '
                          f'elif [[ $3 == tuned-ppd ]]; then {installed}; fi\n')
                result = self.install("--dry-run")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual("power-profiles-daemon" in result.stderr, offered, result.stderr)
                self.assertFalse(self.log.exists())

    def test_power_profiles_package_checks_tuned_ppd_with_pacman_only_on_arch(self):
        for name in ("quickshell", "sway", "foot", "git"):
            self.stub(name)
        (self.bin / "powerprofilesctl").unlink()
        self.stub("rpm", 'if [[ $1 == -E ]]; then echo 45; elif [[ $3 == tuned-ppd ]]; then false; fi\n')
        original = self.install_script.read_text(encoding="utf-8")
        self.assertIn("\narch_system=\n", original)
        for arch, installed, offered in (("yes", "true", False), ("yes", "false", True), ("no", "true", True)):
            with self.subTest(arch=arch, tuned_ppd_installed=installed):
                # The distribution is decided here, not by the machine running the test.
                self.install_script.write_text(
                    original.replace("\narch_system=\n", f"\narch_system={arch}\n"), encoding="utf-8")
                self.stub("pacman", f'if [[ $* == "-Qq -- tuned-ppd" ]]; then {installed}; else false; fi\n')
                result = self.install("--dry-run")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual("power-profiles-daemon" in result.stderr, offered, result.stderr)

    def test_the_pactl_package_has_its_name_in_each_distribution(self):
        (self.bin / "pactl").unlink()
        (self.bin / "python3").unlink()
        # The installer asks the maintenance module which system this is: the stub answers for it. The
        # question is the last argument, whatever options (-I, -B) the installer puts before the script.
        self.stub("python3", "last=${@: -1}\n"
                             "if [[ $last == is-arch || $last == installer-arch ]]; then [[ $SYSTEM == arch ]]; exit; fi\n"
                             f'exec {shlex.quote(sys.executable)} "$@"\n')
        for system, manager, package, other in (
                ("fedora", "/usr/bin/dnf", "pulseaudio-utils", "libpulse"),
                ("arch", "/usr/bin/pacman", "libpulse", "pulseaudio-utils")):
            with self.subTest(system=system):
                if system == "arch":
                    (self.bin / "dnf").unlink()
                    (self.bin / "rpm").unlink()
                    self.stub("pacman")
                self.env["SYSTEM"] = system
                result = self.install("--dry-run")
                self.assertEqual(result.returncode, 0, result.stderr)
                commands = [shlex.split(line) for line in result.stderr.splitlines()
                            if line.startswith(str(self.bin / "sudo"))]
                self.assertEqual({command[1] for command in commands}, {manager}, result.stderr)
                targets = [argument for command in commands for argument in command]
                self.assertIn(package, targets)
                self.assertNotIn(other, targets)
                self.assertFalse(self.log.exists())

    def gobject_system(self, system):
        """A host of this distribution where only the Python bindings and GLib may be missing."""
        # Every optional tool is present too, so no second package command is offered for them.
        for name in ("quickshell", "sway", "foot", "git", "chromium", "flatpak", "btop", "bluetoothctl",
                     "wlsunset", "fastfetch", "fzf", "thunar", "mousepad", "imv", "mpv", "xdg-mime"):
            self.stub(name)
        self.stub_fonts("Cascadia Mono NF", "Noto Sans Symbols 2")
        (self.bin / "python3").unlink()
        self.stub("python3", "last=${@: -1}\n"
                             "if [[ $last == is-arch || $last == installer-arch ]]; then [[ $SYSTEM == arch ]]; exit; fi\n"
                             f'exec {shlex.quote(sys.executable)} "$@"\n')
        self.env["SYSTEM"] = system
        if system == "arch":
            (self.bin / "dnf").unlink()
            (self.bin / "rpm").unlink()

    def pacman_without(self, package):
        self.stub("pacman", 'printf "%s\\n" "$*" >> "$HOME/pacman.log"\n'
                            f'[[ $* != "-Qq -- {package}" ]]\n')

    def test_arch_requires_and_offers_the_python_bindings_and_glib(self):
        self.gobject_system("arch")
        for absent in ("python-gobject", "glib2", "nothing"):
            with self.subTest(absent=absent):
                (self.home / "pacman.log").unlink(missing_ok=True)
                self.pacman_without(absent)
                result = self.install("--dry-run")
                self.assertEqual(result.returncode, 0, result.stderr)
                calls = (self.home / "pacman.log").read_text().splitlines()
                self.assertIn("-Qq -- python-gobject", calls)
                self.assertIn("-Qq -- glib2", calls)
                self.assertNotIn("python3-gobject-base", result.stderr)
                commands = [shlex.split(line) for line in result.stderr.splitlines()
                            if line.startswith(str(self.bin / "sudo"))]
                if absent == "nothing":
                    self.assertEqual(commands, [], result.stderr)
                    continue
                self.assertEqual([command[1:] for command in commands],
                                 [["/usr/bin/pacman", "-S", "--needed", "--noconfirm", "--", absent]])
                self.assertIn(f"Faltan dependencias obligatorias: {absent}.", result.stderr)
                self.assertFalse(self.log.exists())

    def test_arch_names_the_package_still_missing_after_the_transaction(self):
        self.gobject_system("arch")
        self.pacman_without("python-gobject")
        self.floating_terminal()
        # The transaction "succeeds" without installing anything.
        self.stub("sudo")
        result = self.install("--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stderr.count("Faltan dependencias obligatorias: python-gobject."), 2, result.stderr)
        self.assertNotIn("python3-gobject-base", result.stderr)

    def test_fedora_offers_its_own_bindings_name_and_never_asks_pacman(self):
        self.gobject_system("fedora")
        self.stub("rpm", 'if [[ $1 == -E ]]; then echo 45; else [[ $3 != python3-gobject-base ]]; fi\n')
        self.pacman_without("nothing")
        result = self.install("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Faltan dependencias obligatorias: python3-gobject-base.", result.stderr)
        command = next(line for line in result.stderr.splitlines() if line.startswith(str(self.bin / "sudo")))
        self.assertEqual(shlex.split(command)[-1], "python3-gobject-base")
        self.assertFalse((self.home / "pacman.log").exists())

    def test_arch_checks_and_offers_bluez_and_bluez_utils(self):
        self.gobject_system("arch")
        # bluetoothctl on PATH stands for bluez-utils; pacman is asked about the daemon package.
        for daemon, utils, offered in ((True, True, []), (False, True, ["bluez"]),
                                       (True, False, ["bluez-utils"]), (False, False, ["bluez", "bluez-utils"])):
            with self.subTest(bluez=daemon, bluez_utils=utils):
                self.pacman_without("nothing" if daemon else "bluez")
                if utils:
                    self.stub("bluetoothctl")
                else:
                    (self.bin / "bluetoothctl").unlink(missing_ok=True)
                result = self.install("--dry-run")
                self.assertEqual(result.returncode, 0, result.stderr)
                commands = [shlex.split(line) for line in result.stderr.splitlines()
                            if line.startswith(str(self.bin / "sudo"))]
                if not offered:
                    self.assertEqual(commands, [], result.stderr)
                    continue
                self.assertEqual([command[1:] for command in commands],
                                 [["/usr/bin/pacman", "-S", "--needed", "--noconfirm", "--", *offered]])
                self.assertIn(f"  - {' + '.join(offered)}. ", result.stderr)

    def test_the_ss_package_label_is_its_name_in_each_distribution(self):
        for system, label, package, other in (("fedora", "firewalld + iproute", "iproute", "iproute2"),
                                              ("arch", "firewalld + iproute2", "iproute2", "iproute")):
            with self.subTest(system=system):
                self.gobject_system(system)
                self.pacman_without("nothing")
                for name in ("firewall-cmd", "ss"):
                    (self.bin / name).unlink(missing_ok=True)
                result = self.install("--dry-run")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"  - {label}. ", result.stderr)
                self.assertNotIn(f"+ {other}.", result.stderr)
                command = next(line for line in result.stderr.splitlines()
                               if line.startswith(str(self.bin / "sudo")) and "firewalld" in line)
                arguments = shlex.split(command)
                self.assertIn(package, arguments)
                self.assertNotIn(other, arguments)

    def test_the_arch_ss_label_needs_an_arch_host_not_just_the_lack_of_dnf(self):
        # A Fedora host without dnf (an image-based one, say) must not be shown Arch's package name.
        self.gobject_system("fedora")
        for name in ("dnf", "rpm", "firewall-cmd", "ss"):
            (self.bin / name).unlink(missing_ok=True)
        self.pacman_without("nothing")
        result = self.install("--dry-run")
        self.assertIn("  - firewalld + iproute. ", result.stderr)
        self.assertNotIn("iproute2", result.stderr)

    def test_fedora_offers_only_bluez_for_bluetoothctl(self):
        self.gobject_system("fedora")
        (self.bin / "bluetoothctl").unlink()
        self.pacman_without("nothing")
        result = self.install("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        command = next(line for line in result.stderr.splitlines() if line.startswith(str(self.bin / "sudo")))
        self.assertEqual(shlex.split(command)[-1], "bluez")
        self.assertNotIn("bluez-utils", result.stderr)
        self.assertFalse((self.home / "pacman.log").exists())

    RELOAD = "sudo </usr/sbin/modprobe>\nsudo <-r>\nsudo <btusb>\nsudo </usr/sbin/modprobe>\nsudo <btusb>\n"
    ENABLE = "sudo </usr/bin/systemctl>\nsudo <enable>\nsudo <--now>\nsudo <bluetooth.service>\n"

    def bluetooth_host(self):
        """A Fedora host whose btusb adapter booted without the Intel Bluetooth firmware.

        Marker files in HOME change it: bluetooth-on (service enabled and active), controller,
        enable-fails, modprobe-fails and controller-stays-missing.
        """
        self.gobject_system("fedora")
        self.floating_terminal()
        (self.btusb / "1-14:1.0").mkdir(parents=True)
        self.sys_bluetooth.mkdir(parents=True)
        (self.bin / "timeout").symlink_to(shutil.which("timeout"))
        self.stub("sleep")
        self.stub("rpm", 'if [[ $1 == -E ]]; then echo 45; elif [[ $3 == iwlbluetooth-firmware ]]; then '
                  '[[ -f $HOME/bluetooth-firmware ]]; fi\n')
        self.stub("sudo", 'printf "sudo <%s>\\n" "$@" >> "$LOG"\n'
                  'case $1 in\n'
                  '  /usr/bin/dnf) shift; exec "$STUB_BIN/dnf" "$@" ;;\n'
                  '  /usr/bin/systemctl) [[ ! -f $HOME/enable-fails ]] && : > "$HOME/bluetooth-on" ;;\n'
                  '  /usr/sbin/modprobe) [[ ! -f $HOME/modprobe-fails ]] || exit 1\n'
                  '    if [[ $2 == btusb ]]; then : > "$HOME/btusb-loaded"; fi ;;\n'
                  '  *) exit 90 ;;\n'
                  'esac\n')
        self.stub("systemctl", 'if [[ $* == *bluetooth.service ]]; then [[ -f $HOME/bluetooth-on ]]; '
                  'else [[ $2 != is-active ]]; fi\n')
        self.stub("bluetoothctl", 'if [[ -f $HOME/controller || '
                  '( -f $HOME/btusb-loaded && ! -f $HOME/controller-stays-missing ) ]]; then '
                  'printf "Controller 00:11:22:33:44:55 host [default]\\n"; fi\n')

    def bluez_not_installed(self):
        (self.bin / "bluetoothctl").rename(self.bin / "bluetoothctl.next")

    def test_bluez_brought_by_this_run_is_enabled_before_btusb_is_reloaded(self):
        self.bluetooth_host()
        self.bluez_not_installed()
        result = self.install("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        log = self.log.read_text()
        self.assertIn("dnf <bluez>\ndnf <iwlbluetooth-firmware>\n", log)
        self.assertIn(self.ENABLE, log)
        self.assertIn(self.RELOAD, log)
        self.assertLess(log.index(self.ENABLE), log.index(self.RELOAD))
        self.assertNotIn("Reinicia el equipo", result.stderr)

    def test_new_bluetooth_firmware_reloads_btusb_and_says_why_it_needs_sudo(self):
        self.bluetooth_host()
        (self.home / "bluetooth-on").touch()
        result = self.install("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        log = self.log.read_text()
        self.assertIn("dnf <install>\ndnf <iwlbluetooth-firmware>\n", log)
        self.assertIn(self.RELOAD, log)
        self.assertNotIn(self.ENABLE, log)
        self.assertIn("recargar el controlador btusb con sudo", result.stderr)
        self.assertNotIn("activar bluetooth.service con sudo", result.stderr)

    def test_a_bluetooth_service_turned_off_on_purpose_stays_off(self):
        self.bluetooth_host()
        for firmware in (False, True):
            with self.subTest(firmware_already_installed=firmware):
                (self.home / "bluetooth-firmware").unlink(missing_ok=True)
                if firmware:
                    (self.home / "bluetooth-firmware").touch()
                self.log.unlink(missing_ok=True)
                result = self.install("--yes")
                self.assertEqual(result.returncode, 0, result.stderr)
                log = self.log.read_text() if self.log.exists() else ""
                self.assertNotIn(self.ENABLE, log)
                self.assertNotIn("modprobe", log)
                self.assertNotIn("con sudo", result.stderr)
                self.assertNotIn("Reinicia el equipo", result.stderr)

    def test_rejecting_the_optional_packages_leaves_bluetooth_alone(self):
        self.bluetooth_host()
        for installed in (True, False):
            with self.subTest(bluez_installed=installed):
                if not installed:
                    self.bluez_not_installed()
                # The optional packages and, without a display manager, starting Sway on tty1.
                status, output = self.run_in_terminal(self.install_script, [b"n\n"] * 3)
                self.assertEqual(status, 0, output)
                self.assertIn("iwlbluetooth-firmware", output)
                log = self.log.read_text() if self.log.exists() else ""
                self.assertNotIn("sudo <", log)

    def test_bluetooth_that_cannot_be_recovered_asks_for_a_restart_without_failing(self):
        self.bluetooth_host()
        for marker in ("modprobe-fails", "controller-stays-missing"):
            with self.subTest(marker=marker):
                for name in ("bluetooth-firmware", "btusb-loaded", "modprobe-fails"):
                    (self.home / name).unlink(missing_ok=True)
                (self.home / "bluetooth-on").touch()
                (self.home / marker).touch()
                result = self.install("--yes")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("Reinicia el equipo", result.stderr)

    def test_bluetooth_service_that_cannot_be_enabled_only_warns(self):
        self.bluetooth_host()
        self.bluez_not_installed()
        (self.home / "enable-fails").touch()
        result = self.install("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("activar bluetooth.service con sudo", result.stderr)
        self.assertIn("no se pudo activar bluetooth.service", result.stderr)
        self.assertNotIn("modprobe", self.log.read_text())

    def test_working_bluetooth_is_left_alone(self):
        self.bluetooth_host()
        for name in ("bluetooth-on", "controller"):
            (self.home / name).touch()
        result = self.install("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        log = self.log.read_text()
        self.assertNotIn(self.ENABLE, log)
        self.assertNotIn("modprobe", log)

    def test_btusb_is_not_reloaded_without_new_firmware(self):
        self.bluetooth_host()
        for name in ("bluetooth-on", "bluetooth-firmware"):
            (self.home / name).touch()
        result = self.install("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("modprobe", self.log.read_text() if self.log.exists() else "")
        self.assertNotIn("Reinicia el equipo", result.stderr)

    def test_new_firmware_for_a_pcie_or_uart_adapter_without_controller_asks_for_a_restart(self):
        self.bluetooth_host()
        (self.btusb / "1-14:1.0").rmdir()
        (self.home / "bluetooth-on").touch()
        adapters = {
            "pcie": self.btintel_pcie / "0000:00:14.7",
            "uart": self.serdev / "hci_uart_qca/serial0-0",
            "registered": self.sys_bluetooth / "hci0",
            "none": None,
        }
        for kind, device in adapters.items():
            if device:
                device.mkdir(parents=True)
            for controller in (False, True):
                with self.subTest(adapter=kind, controller=controller):
                    for name in ("bluetooth-firmware", "controller"):
                        (self.home / name).unlink(missing_ok=True)
                    if controller:
                        (self.home / "controller").touch()
                    self.log.unlink(missing_ok=True)
                    result = self.install("--yes")
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertNotIn("modprobe", self.log.read_text())
                    check = self.assertIn if device and not controller else self.assertNotIn
                    check("Reinicia el equipo", result.stderr)
            if device:
                device.rmdir()

    def test_a_blocked_adapter_is_reported_and_left_blocked(self):
        self.bluetooth_host()
        for name in ("bluetooth-on", "controller"):
            (self.home / name).touch()
        self.stub("rfkill", 'printf "rfkill <%s>\\n" "$@" >> "$LOG"\n')
        entry = self.sys_rfkill / "rfkill0"
        entry.mkdir(parents=True)
        for kind, soft, hard, blocked in (("bluetooth", 1, 0, True), ("bluetooth", 0, 1, True),
                                          ("bluetooth", 0, 0, False), ("wlan", 1, 1, False)):
            with self.subTest(kind=kind, soft=soft, hard=hard):
                for name, value in (("type", kind), ("soft", soft), ("hard", hard)):
                    (entry / name).write_text(f"{value}\n", encoding="utf-8")
                self.log.unlink(missing_ok=True)
                result = self.install("--yes")
                self.assertEqual(result.returncode, 0, result.stderr)
                check = self.assertIn if blocked else self.assertNotIn
                check("rfkill unblock bluetooth", result.stderr)
                log = self.log.read_text() if self.log.exists() else ""
                self.assertNotIn("rfkill", log)

    def test_dry_run_offers_the_bluetooth_firmware_and_changes_nothing(self):
        self.bluetooth_host()
        result = self.install("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("iwlbluetooth-firmware", result.stderr)
        self.assertFalse(self.log.exists())

    WIFI_PACKAGES = (
        "NetworkManager-wifi", "wpa_supplicant", "wireless-regdb", "iwlwifi-mvm-firmware", "iwlwifi-mld-firmware",
        "iwlwifi-dvm-firmware", "iwlegacy-firmware", "realtek-firmware", "atheros-firmware", "mt7xxx-firmware",
        "brcmfmac-firmware", "nxpwireless-firmware")

    def rpm_without(self, *absent):
        self.stub("rpm", 'if [[ $1 == -E ]]; then echo 45; else\n'
                  f'case " {" ".join(absent)} " in *" $3 "*) exit 1 ;; esac; fi\n')

    def wifi_targets(self):
        result = self.install("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.log.exists())
        targets = []
        for line in result.stderr.splitlines():
            if line.startswith(str(self.bin / "sudo")):
                command = shlex.split(line)
                targets += command[command.index("install") + 1:]
        return result, targets

    def test_fedora_offers_every_wifi_package_that_is_missing(self):
        self.gobject_system("fedora")
        # nmcli is present, so only the Wi-Fi support itself is missing: the case of a base system.
        self.rpm_without(*self.WIFI_PACKAGES, "iwd")
        config = self.home / ".config/swayshell/config.json"
        config.parent.mkdir(parents=True)
        for language, reason in (("es", "Si el Wi-Fi no funciona, instálalo y reinicia el equipo."),
                                 ("en", "If Wi-Fi does not work, install it and restart the computer.")):
            with self.subTest(language=language):
                config.write_text(f'{{"lang": "{language}"}}', encoding="utf-8")
                result, targets = self.wifi_targets()
                self.assertEqual(targets, list(self.WIFI_PACKAGES))
                line = next(line for line in result.stderr.splitlines()
                            if line.startswith(f"  - {' + '.join(self.WIFI_PACKAGES)}. "))
                self.assertIn(reason, line)

    def test_fedora_offers_only_the_missing_wifi_packages(self):
        self.gobject_system("fedora")
        for absent, offered in (((), []), (("iwlwifi-mvm-firmware",), ["iwlwifi-mvm-firmware"]),
                                # iwd installed or not, NetworkManager needs wpa_supplicant unless configured.
                                (("wpa_supplicant",), ["wpa_supplicant"]), (("iwd",), []),
                                (("wpa_supplicant", "iwd"), ["wpa_supplicant"])):
            with self.subTest(absent=absent):
                self.rpm_without(*absent)
                result, targets = self.wifi_targets()
                self.assertEqual(targets, offered, result.stderr)

    def test_arch_is_never_offered_the_fedora_wifi_packages(self):
        self.gobject_system("arch")
        self.pacman_without("nothing")
        result, targets = self.wifi_targets()
        self.assertEqual(targets, [], result.stderr)
        self.assertNotIn("Wi-Fi.", result.stderr)

    def test_yes_installs_the_missing_wifi_support(self):
        self.gobject_system("fedora")
        self.floating_terminal()
        self.rpm_without("NetworkManager-wifi", "iwlwifi-mvm-firmware")
        result = self.install("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("dnf <install>\ndnf <NetworkManager-wifi>\ndnf <iwlwifi-mvm-firmware>\n", self.log.read_text())

    def test_dnf_uses_the_first_regular_fedora_key_for_both_repositories(self):
        self.existing_source()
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
        self.existing_source()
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
                    self.assertTrue((self.source / ".git").exists())
                    self.assertFalse((self.home / ".local/bin/swayshellctl").exists())

    def test_yes_installs_base_icons_and_optional_thunar_group_inside_foot(self):
        self.floating_terminal()
        self.stub_fonts("Cascadia Mono NF", "Noto Sans Symbols 2")
        for name in ("quickshell", "sway", "git", "chromium-browser", "flatpak", "btop",
                     "bluetoothctl", "wlsunset", "fastfetch", "fzf"):
            self.stub(name)
        self.stub("rpm", 'if [[ $1 == -E ]]; then echo 45; '
                  'elif [[ $3 == gvfs || $3 == papirus-icon-theme ]]; then [[ -x $STUB_BIN/$3 ]]; fi\n')
        for name in ("gio", "gsettings"):
            (self.bin / name).unlink()
        result = self.install("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        log = self.log.read_text()
        self.assertIn("dnf <install>\ndnf <papirus-icon-theme>\n", log)
        self.assertIn("dnf <install>\ndnf <Thunar>\ndnf <gvfs>\n", log)
        self.assertEqual(log.count("dnf <papirus-icon-theme>\n"), 1)
        self.assertIn("dnf <mousepad>\ndnf <imv>\ndnf <mpv>", log)
        # "install" is the dnf subcommand: one transaction for the base extras, one for the optionals.
        self.assertEqual(log.count("dnf <install>\n"), 2)
        for package in ("xdg-utils", "glib2"):
            self.assertEqual(log.count(f"dnf <{package}>\n"), 1)
        self.assertTrue(log.startswith(
            'swaymsg <-q>\nswaymsg <for_window [app_id="^swayshell-maintenance$"] floating enable>\n'
            'foot <-T>\nfoot <Instalar · swayshell>\nfoot <-o>\nfoot <locked-title=yes>\n'
            'foot <-a>\nfoot <swayshell-maintenance>\nfoot <-->\n'
        ))
        self.assertNotIn("Chromium", result.stderr)
        self.assertNotIn("[S/n]", result.stderr)

    def leave_only_required_foot_missing(self):
        self.stub_fonts("Cascadia Mono NF", "Noto Sans Symbols 2")
        for name in ("quickshell", "sway", "git", "chromium", "flatpak", "btop",
                     "bluetoothctl", "wlsunset", "fastfetch", "fzf", "thunar",
                     "mousepad", "imv", "mpv", "xdg-mime"):
            self.stub(name)

    def test_required_installation_falls_back_to_terminal_after_one_confirmation(self):
        self.leave_only_required_foot_missing()
        script = self.install_script
        for answer in (b"n\n", b"\x04"):
            with self.subTest(answer=answer):
                status, output = self.run_in_terminal(script, answer)
                self.assertNotEqual(status, 0, output)
                self.assertFalse(self.log.exists())

        status, output = self.run_in_terminal(script, b"\n")
        self.assertEqual(status, 0, output)
        self.assertEqual(output.count("[S/n]"), 1)
        log = self.log.read_text()
        self.assertEqual(log.count("dnf <install>\n"), 1)
        self.assertIn("dnf <install>\ndnf <foot>\n", log)
        self.assertNotIn("foot <", log)

    def test_required_installation_uses_dev_tty_with_redirected_stdin(self):
        self.leave_only_required_foot_missing()
        self.stub("sudo", '[[ -t 0 && -t 1 && -t 2 ]] || exit 90\n'
                  'printf "sudo <%s>\\n" "$@" >> "$LOG"\n'
                  'shift\nexec "$STUB_BIN/dnf" "$@"\n')
        status, output = self.run_in_terminal(self.install_script, b"yes\n", redirect_stdin=True)
        self.assertEqual(status, 0, output)
        self.assertIn("dnf <install>\ndnf <foot>\n", self.log.read_text())

    def test_optional_installation_uses_current_terminal_after_confirmation(self):
        self.leave_only_required_foot_missing()
        self.stub("foot")
        (self.bin / "btop").unlink()
        status, output = self.run_in_terminal(self.install_script, b"yes\n")
        self.assertEqual(status, 0, output)
        self.assertEqual(output.count("[S/n]"), 1)
        self.assertIn("dnf <install>\ndnf <btop>\n", self.log.read_text())

    def test_optional_installation_with_yes_uses_dev_tty_with_redirected_stdin(self):
        self.leave_only_required_foot_missing()
        self.stub("foot")
        (self.bin / "btop").unlink()
        self.stub("sudo", '[[ -t 0 && -t 1 && -t 2 ]] || exit 90\n'
                  'shift\nexec "$STUB_BIN/dnf" "$@"\n')
        status, output = self.run_in_terminal(self.install_script, b"", "--yes", redirect_stdin=True)
        self.assertEqual(status, 0, output)
        self.assertNotIn("[S/n]", output)
        self.assertIn("dnf <install>\ndnf <btop>\n", self.log.read_text())

    def test_optional_installation_with_yes_skips_packages_without_a_terminal(self):
        self.leave_only_required_foot_missing()
        self.stub("foot")
        (self.bin / "btop").unlink()
        result = self.install("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("btop — No disponible", result.stderr)
        self.assertFalse(self.log.exists())

    def test_failed_optional_batch_retries_packages_and_reports_failures(self):
        self.leave_only_required_foot_missing()
        self.floating_terminal()
        for name in ("btop", "fastfetch"):
            (self.bin / name).unlink()
        (self.bin / "dnf").rename(self.bin / "dnf.ok")
        self.stub("dnf", 'printf "%s\\n" "${!#}" >> "$HOME/attempts"\n'
                  'case " $* " in *" fastfetch "*) exit 42 ;; esac\n'
                  'exec "$STUB_BIN/dnf.ok" "$@"\n')
        status, output = self.run_in_terminal(self.install_script, b"yes\n")
        self.assertEqual(status, 0, output)
        self.assertEqual(output.count("[S/n]"), 1)
        self.assertEqual((self.home / "attempts").read_text().splitlines(), ["fastfetch", "btop", "fastfetch"])
        self.assertIn("Falló el lote de paquetes opcionales (código 42)", output)
        self.assertIn("No se pudo instalar el paquete opcional fastfetch (código 42)", output)
        self.assertIn("fastfetch — No disponible", output)
        self.assertNotIn("btop — No disponible", output)

    def test_missing_optional_portal_does_not_block_other_packages_or_installation(self):
        self.leave_only_required_foot_missing()
        self.floating_terminal()
        self.stub("rpm", 'if [[ $* == "-E %fedora" ]]; then printf "45\\n"; '
                  'elif [[ $* == "-q -- xdg-desktop-portal-wlr" || '
                  '$* == "-q -- gnome-keyring" ]]; then exit 1; fi\n')
        (self.bin / "dnf").rename(self.bin / "dnf.ok")
        self.stub("dnf", 'printf "%s\\n" "${!#}" >> "$HOME/attempts"\n'
                  'case " $* " in *" xdg-desktop-portal-wlr "*) exit 42 ;; esac\n'
                  'exec "$STUB_BIN/dnf.ok" "$@"\n')
        status, output = self.run_in_terminal(self.install_script, b"yes\n")
        self.assertEqual(status, 0, output)
        self.assertEqual((self.home / "attempts").read_text().splitlines(),
                         ["gnome-keyring", "xdg-desktop-portal-wlr", "gnome-keyring"])
        self.assertIn("No se pudo instalar el paquete opcional xdg-desktop-portal-wlr", output)
        log = self.log.read_text()
        self.assertIn("foot <--", log)
        self.assertIn("dnf <gnome-keyring>", log)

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
        # The installer runs it as `python3 -I -B default_apps.py seed LANGUAGE ROLE`.
        self.stub("python3", 'if [[ $1 == -I && $2 == -B && $3 == */default_apps.py ]]; then\n'
                  '  shift 3; printf "%s\\n" "$@" >> "$LOG"; exit 0\nfi\n'
                  f'exec {shlex.quote(sys.executable)} "$@"\n')
        config = self.home / ".config/swayshell/config.json"
        config.parent.mkdir(parents=True)
        for settings, locale, expected in (('{"lang":"en"}', "es_ES.UTF-8", "en"),
                                            ('{"lang":"es"}', "en_US.UTF-8", "es"),
                                            ("{}", "en_US.UTF-8", "en"),
                                            ("{}", "fr_FR.UTF-8", "es"),
                                            # A damaged file fixes no language: the system's decides, and the
                                            # installer neither repairs nor replaces it.
                                            (b"{broken", "en_US.UTF-8", "en"),
                                            (b"{broken", "fr_FR.UTF-8", "es"),
                                            (b"\xff\xfe", "en_US.UTF-8", "en"),
                                            (b"[]", "en_US.UTF-8", "en"),
                                            (b'{"lang": "es", "lang": "es"}', "en_US.UTF-8", "en"),
                                            (b'{"lang": "es", "x": 1e999}', "en_US.UTF-8", "en"),
                                            (b'{"lang": "fr"}', "en_US.UTF-8", "en"),
                                            # Valid JSON that fixes a language keeps it, whatever else is wrong.
                                            (b'{"lang": "es", "bar": 5}', "en_US.UTF-8", "es")):
            with self.subTest(settings=settings, locale=locale):
                self.log.unlink(missing_ok=True)
                config.write_bytes(settings if isinstance(settings, bytes) else settings.encode())
                self.env["LANG"] = locale
                result = self.install()
                self.assertEqual(result.returncode, 0, result.stderr)
                if isinstance(settings, bytes):
                    self.assertEqual(config.read_bytes(), settings)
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
        self.assertNotIn("/usr/bin/dnf", result.stderr)
        self.assertIn(str(self.source), result.stdout)
        self.assertEqual(set(self.home.rglob("*")), before)
