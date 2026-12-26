"""The first-login script that the ISO leaves in /etc/profile.d: when it asks, and what it never does."""
import hashlib
import io
import os
import pty
import select
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

SCRIPT = ROOT / "config/iso/swayshell-primer-inicio.sh"
LEAKS = 'type swayshell_primer_inicio >/dev/null 2>&1 && echo FUNCTION; echo "[${directory-U}${tarball-U}${sums-U}${bootstrap-U}${answer-U}${english-U}${state-U}${declined-U}]"; echo ENDED'


class FirstLoginTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.home = self.base / "home"
        self.home.mkdir()
        self.bin = self.base / "bin"
        self.bin.mkdir()
        self.share = self.base / "share"
        self.share.mkdir()
        self.log = self.base / "log"
        shell = shutil.which("bash")
        (self.bin / "bash").symlink_to(shell)
        (self.bin / "mkdir").symlink_to(shutil.which("mkdir"))
        # Every external program the script could start is a stub that records that it ran (`id` and `tty`; the
        # script must not need `tty` at all, it reads XDG_VTNR).
        self.calls = self.base / "calls"
        for name, body in (("id", 'printf "%s\\n" "${FAKE_UID:-1000}"\n'), ("tty", 'printf "%s\\n" "/dev/tty1"\n')):
            stub = self.bin / name
            stub.write_text(f'#!{shell}\nprintf "%s\\n" {name} >> "$CALLS"\n{body}', encoding="utf-8")
            stub.chmod(0o700)
        self.tarball = self.share / "swayshell-v1.tar.gz"
        self.tarball.write_bytes(b"release")
        self.sums = self.share / "SHA256SUMS"
        self.sums.write_text("0" * 64 + "  swayshell-v1.tar.gz\n", encoding="utf-8")
        self.bootstrap = self.share / "bootstrap.sh"
        self.bootstrap.write_text(
            'printf "args <%s>\\n" "$*" >> "$LOG"\nprintf "release <%s>\\n" "${SWAYSHELL_RELEASE-unset}" >> "$LOG"\n'
            'exit "${BOOT_STATUS:-0}"\n', encoding="utf-8")
        # The production paths are fixed; only the copies under test are redirected.
        text = SCRIPT.read_text(encoding="utf-8")
        text = text.replace("/usr/share/swayshell", str(self.share)).replace("/usr/bin/bash", str(self.bin / "bash"))
        self.script = self.base / "primer-inicio.sh"
        self.script.write_text(text, encoding="utf-8")
        self.env = {"HOME": str(self.home), "PATH": str(self.bin), "LOG": str(self.log), "CALLS": str(self.calls),
                    "XDG_VTNR": "1"}
        self.marker = self.home / ".local/state/swayshell/primer-inicio-omitido"
        self.complete = self.home / ".local/state/swayshell/instalacion-completa"
        self.source = self.home / ".local/share/swayshell-src"
        self.sh = shutil.which("sh")

    def run_login(self, answer="s\n", *, terminal=True, command=LEAKS, **env):
        """Source the script as a login shell does, on a terminal that already holds the answer."""
        variables = {**self.env, **env}
        if terminal:
            master, slave = pty.openpty()
            self.addCleanup(os.close, master)
            self.addCleanup(os.close, slave)
            os.write(master, answer.encode())
            streams = {"stdin": slave, "stdout": slave, "stderr": slave}
        else:
            streams = {"stdin": subprocess.DEVNULL, "stdout": subprocess.PIPE, "stderr": subprocess.STDOUT}
        result = subprocess.run(  # noqa: S603 - the shell sources the script under test
            [self.sh, "-c", f'. "$1"; {command}', "sh", str(self.script)],
            env=variables, check=False, timeout=15, **streams)
        if not terminal:
            return result.stdout.decode()
        output = b""
        while select.select([master], [], [], 0)[0]:
            try:
                chunk = os.read(master, 4096)
            except OSError:
                break
            if not chunk:
                break
            output += chunk
        return output.decode()

    def logged(self):
        return self.log.read_text(encoding="utf-8") if self.log.exists() else ""

    def assertSilent(self, output):
        self.assertNotIn("[S/n]", output)
        self.assertNotIn("[Y/n]", output)
        self.assertIn("ENDED", output)
        self.assertEqual(self.logged(), "")
        self.assertFalse(self.marker.exists())

    def test_offers_the_install_and_runs_the_bootstrap_on_a_yes(self):
        for answer in ("s\n", "\n", "S\n", "si\n", "SI\n", "sí\n", "Sí\n", "SÍ\n", "y\n", "Y\n", "yes\n", "YES\n", "Yes\n"):
            with self.subTest(answer=answer):
                self.log.unlink(missing_ok=True)
                output = self.run_login(answer, FAKE_UID="1000", BOOT_STATUS="0")
                self.assertIn("¿Instalarlo ahora? [S/n]", output)
                self.assertIn("ENDED", output)
                self.assertEqual(self.logged(), f"args <--from-file {self.tarball} --sums {self.sums}>\nrelease <>\n")
                self.assertFalse(self.marker.exists())
                self.assertNotIn("no terminó", output)

    def test_it_asks_in_english_when_the_system_speaks_english(self):
        for variables in ({"LANG": "en_US.UTF-8"}, {"LC_ALL": "en", "LANG": "es_ES.UTF-8"}, {"LC_MESSAGES": "en_GB"}):
            with self.subTest(variables=variables):
                self.marker.unlink(missing_ok=True)
                output = self.run_login("n\n", **variables)
                self.assertIn("Install it now? [Y/n]", output)
                self.assertIn("To install it later, run: bash", output)
                self.assertNotIn("Entendido", output)
        self.marker.unlink(missing_ok=True)
        output = self.run_login("n\n", LANG="fr_FR.UTF-8")
        self.assertIn("[S/n]", output)

    def test_a_refusal_is_remembered_and_not_asked_again(self):
        output = self.run_login("n\n")
        self.assertIn("Entendido. Para instalarlo más tarde, ejecuta: bash", output)
        self.assertIn(f"{self.bootstrap} --from-file {self.tarball} --sums {self.sums}", output)
        self.assertTrue(self.marker.is_file())
        self.assertEqual(self.logged(), "")
        again = self.run_login("s\n")
        self.assertNotIn("[S/n]", again)
        self.assertIn("ENDED", again)
        self.assertEqual(self.logged(), "")
        for answer in ("no\n", "N\n", "NO\n"):
            with self.subTest(answer=answer):
                self.marker.unlink()
                self.run_login(answer)
                self.assertTrue(self.marker.is_file())

    def test_the_refusal_is_recorded_under_the_fixed_state_path_whatever_xdg_state_home_says(self):
        for state in (str(self.base / "state"), "relative/state", "/"):
            with self.subTest(state=state):
                self.run_login("n\n", XDG_STATE_HOME=state)
                self.assertTrue(self.marker.is_file())
                self.marker.unlink()
        self.assertFalse((self.base / "state").exists())
        self.assertFalse((self.base / "relative").exists())

    def test_an_unclear_answer_is_asked_again_and_says_why_nothing_was_installed(self):
        # «o» and «x» are not an answer: the user is told so and asked again, never left with silence.
        for answer in ("o\nx\nquizá\n", "sy\nx\nq\n"):
            with self.subTest(answer=answer):
                output = self.run_login(answer)
                self.assertEqual(output.count("¿Instalarlo ahora? [S/n]"), 3)
                self.assertEqual(output.count("Respuesta no reconocida: responde s (sí) o n (no)."), 2)
                self.assertIn("Respuesta no reconocida: no se instaló nada.", output)
                self.assertIn(f"ejecuta: bash {self.bootstrap} --from-file {self.tarball} --sums {self.sums}", output)
                self.assertIn("ENDED", output)
                self.assertEqual(self.logged(), "")
                self.assertFalse(self.marker.exists())
        english = self.run_login("o\nx\nq\n", LANG="en_US.UTF-8")
        self.assertEqual(english.count("Install it now? [Y/n]"), 3)
        self.assertEqual(english.count("Answer not recognised: reply y (yes) or n (no)."), 2)
        self.assertIn("Answer not recognised: nothing was installed.", english)
        self.assertIn("To install it later, run: bash", english)
        self.assertEqual(self.logged(), "")
        self.assertFalse(self.marker.exists())

    def test_a_valid_answer_after_a_mistake_is_honoured(self):
        output = self.run_login("o\nSÍ\n")
        self.assertEqual(output.count("Respuesta no reconocida: responde s (sí) o n (no)."), 1)
        self.assertEqual(self.logged(), f"args <--from-file {self.tarball} --sums {self.sums}>\nrelease <>\n")
        self.log.unlink()
        output = self.run_login("x\nn\n")
        self.assertIn("Entendido.", output)
        self.assertTrue(self.marker.is_file())
        self.assertEqual(self.logged(), "")

    def test_no_answer_records_nothing_installs_nothing_and_says_so(self):
        output = self.run_login("\x04")
        self.assertIn("No se instaló nada (sin respuesta). Se volverá a ofrecer en tu próximo inicio de sesión.", output)
        self.assertIn("ENDED", output)
        self.assertEqual(self.logged(), "")
        self.assertFalse(self.marker.exists())
        english = self.run_login("\x04", LANG="en")
        self.assertIn("Nothing was installed (no answer). It will be offered again at your next login.", english)
        self.assertEqual(self.logged(), "")

    def test_the_mark_is_looked_for_where_install_sh_writes_it(self):
        # The prompt runs from /etc/profile.d, before ~/.bash_profile can export XDG_STATE_HOME, so the prompt
        # and install.sh (complete_mark_path) both use the fixed $HOME/.local/state, whatever the variable says.
        elsewhere = str(self.base / "elsewhere")
        self.complete.parent.mkdir(parents=True)
        self.complete.touch()
        for state in ("/", "relative", elsewhere):
            with self.subTest(state=state):
                self.assertSilent(self.run_login(XDG_STATE_HOME=state))
        self.complete.unlink()
        self.assertIn("[S/n]", self.run_login("n\n", XDG_STATE_HOME=elsewhere))
        self.assertTrue(self.marker.is_file())
        install = (ROOT / "scripts/install.sh").read_text(encoding="utf-8")
        function = install[install.index("complete_mark_path() {"):]
        function = function[:function.index("\n}\n")]
        self.assertNotIn("XDG_STATE_HOME", function)
        self.assertIn("$HOME/.local/state/swayshell/instalacion-completa", function)
        code = [line for line in SCRIPT.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("#")]
        self.assertNotIn("XDG_STATE_HOME", "\n".join(code))
        self.assertIn("state=$HOME/.local/state", [line.strip() for line in code])

    def test_a_failed_install_says_so_and_asks_again_next_time(self):
        output = self.run_login("s\n", BOOT_STATUS="1")
        self.assertIn("La instalación no terminó. Se volverá a ofrecer en tu próximo inicio de sesión.", output)
        self.assertIn("ENDED", output)
        self.assertFalse(self.marker.exists())
        english = self.run_login("s\n", BOOT_STATUS="1", LANG="en")
        self.assertIn("The installation did not finish. It will be offered again at your next login.", english)
        self.assertIn("ENDED", english)
        self.assertIn("[Y/n]", english)

    def use_the_real_bootstrap(self, install_body):
        """Put the repository's bootstrap.sh and a real release tarball whose install.sh runs install_body."""
        for name in ("dirname", "env", "mktemp", "mv", "rm", "cp", "sha256sum", "date"):
            if not (self.bin / name).exists():
                (self.bin / name).symlink_to(shutil.which(name))
        if not (self.bin / "python3").exists():
            (self.bin / "python3").symlink_to(sys.executable)
        self.bootstrap.write_text((ROOT / "scripts/bootstrap.sh").read_text(encoding="utf-8"), encoding="utf-8")
        body = install_body.encode()
        with tarfile.open(self.tarball, "w:gz") as bundle:
            member = tarfile.TarInfo("swayshell/scripts/install.sh")
            member.mode = 0o700
            member.size = len(body)
            bundle.addfile(member, io.BytesIO(body))
        digest = hashlib.sha256(self.tarball.read_bytes()).hexdigest()
        self.sums.write_text(f"{digest}  {self.tarball.name}\n", encoding="utf-8")

    def test_a_failed_or_interrupted_install_does_not_count_as_done_and_is_offered_again(self):
        # The real bootstrap publishes ~/.local/share/swayshell-src BEFORE it runs install.sh, so the copy is
        # there whether or not the installation finished: only the mark that install.sh writes at its end counts.
        self.use_the_real_bootstrap("exit 1\n")
        output = self.run_login("s\n")
        self.assertIn("La instalación no terminó. Se volverá a ofrecer en tu próximo inicio de sesión.", output)
        self.assertTrue((self.source / "scripts/install.sh").is_file())  # the copy is there ...
        self.assertFalse(self.complete.exists())  # ... but nothing finished
        for variables, question in (({}, "[S/n]"), ({"LANG": "en"}, "[Y/n]")):
            with self.subTest(variables=variables):
                # No answer (the terminal closes) records nothing, so the next login asks again too.
                self.assertIn(question, self.run_login("\x04", **variables))
                self.assertFalse(self.marker.exists())
        # The offer says the truth: at the next login it is made, it runs, and this time it finishes.
        self.use_the_real_bootstrap(
            'mark=$HOME/.local/state/swayshell/instalacion-completa\n'
            'mkdir -p -- "${mark%/*}" && : > "$mark"\n')
        output = self.run_login("s\n")
        self.assertIn("¿Instalarlo ahora? [S/n]", output)
        self.assertNotIn("no terminó", output)
        self.assertTrue(self.complete.is_file())
        self.assertTrue(list(self.source.parent.glob("swayshell-src.previous.*")))  # the half copy was kept
        self.assertSilent(self.run_login())  # and now it is installed: nothing more is offered

    def test_it_does_nothing_where_it_must_not_act(self):
        self.complete.parent.mkdir(parents=True)
        self.complete.touch()
        self.assertSilent(self.run_login())  # already installed: the mark of install.sh is there
        self.complete.unlink()
        (self.source / ".git").mkdir(parents=True)  # a Git copy is the user's own: the bootstrap refuses it
        self.assertSilent(self.run_login())
        (self.source / ".git").rmdir()
        self.source.rmdir()
        self.source.symlink_to(self.base)  # a link is refused as well
        self.assertSilent(self.run_login())
        self.source.unlink()

        self.assertSilent(self.run_login(FAKE_UID="0"))
        for vtnr in ("2", "7", "0", "", "11", "tty1", "1 ", " 1", "01", "1\n"):
            with self.subTest(XDG_VTNR=vtnr):
                self.assertSilent(self.run_login(XDG_VTNR=vtnr))
        with_vt = self.env
        self.env = {name: value for name, value in with_vt.items() if name != "XDG_VTNR"}  # a session with no VT
        self.assertSilent(self.run_login())
        self.env = with_vt
        self.assertSilent(self.run_login(WAYLAND_DISPLAY="wayland-1"))
        self.assertSilent(self.run_login(DISPLAY=":0"))
        self.assertSilent(self.run_login(HOME="relative"))
        self.assertSilent(self.run_login(HOME=str(self.base / "missing")))
        not_a_terminal = self.run_login(terminal=False)
        self.assertNotIn("[S/n]", not_a_terminal)
        self.assertIn("ENDED", not_a_terminal)
        self.assertEqual(self.logged(), "")

    def started(self):
        """The external programs the last logins started, one name per line."""
        return self.calls.read_text(encoding="utf-8") if self.calls.exists() else ""

    def test_no_process_is_started_unless_the_offer_is_about_to_be_made(self):
        # The script runs on every login: whatever can be decided from the shell itself is decided before any
        # program starts. Only when all of it says "offer" does it run `id -u` (once); it never runs `tty`.
        self.marker.parent.mkdir(parents=True)
        self.complete.touch()
        self.assertSilent(self.run_login())  # already installed
        self.complete.unlink()
        self.marker.touch()
        refused = self.run_login()  # refused before
        self.assertNotIn("[S/n]", refused)
        self.assertIn("ENDED", refused)
        self.assertEqual(self.logged(), "")
        self.marker.unlink()
        for name in ("tarball", "sums", "bootstrap"):
            path = getattr(self, name)
            saved = self.base / "saved"
            path.rename(saved)
            self.assertSilent(self.run_login())  # a file of the release is missing
            saved.rename(path)
        for variables in ({"XDG_VTNR": "2"}, {"XDG_VTNR": ""}, {"WAYLAND_DISPLAY": "wayland-1"}, {"DISPLAY": ":0"},
                          {"HOME": "relative"}, {"HOME": str(self.base / "missing")}):
            with self.subTest(variables=variables):
                self.assertSilent(self.run_login(**variables))
        self.run_login(terminal=False)  # not a terminal
        self.assertEqual("", self.started(), "a process was started when nothing had to be offered")
        # root is told apart by `id -u`, the one process, and is left alone
        self.assertSilent(self.run_login(FAKE_UID="0"))
        self.assertEqual("id\n", self.started())
        self.calls.unlink()
        # a normal user at the offer: `id -u` once, no `tty`
        self.assertIn("[S/n]", self.run_login("n\n"))
        self.assertEqual("id\n", self.started())

    def test_the_script_reads_the_console_from_xdg_vtnr_and_does_not_run_tty(self):
        text = SCRIPT.read_text(encoding="utf-8")
        code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
        self.assertIn('[ "${XDG_VTNR:-}" = 1 ]', code)
        self.assertNotRegex(code, r"\btty\b(?!1)")
        self.assertEqual(1, code.count("$(id -u)"))
        # the program is the last check before the prompt, after every check that needs none
        position = code.index("$(id -u)")
        for check in ('[ -t 0 ]', 'XDG_VTNR', 'WAYLAND_DISPLAY', 'HOME', 'swayshell-src', 'instalacion-completa', 'declined', 'SHA256SUMS'):
            self.assertLess(code.index(check), position, check)
        self.assertNotIn("$(", code[:position])  # no command substitution before it

    def test_it_does_nothing_without_exactly_one_tarball_and_its_files(self):
        second = self.share / "swayshell-v2.tar.gz"
        second.write_bytes(b"other")
        self.assertSilent(self.run_login())
        second.unlink()
        for path in (self.tarball, self.sums, self.bootstrap):
            with self.subTest(path=path.name):
                saved = self.base / "saved"
                path.rename(saved)
                self.assertSilent(self.run_login())
                path.symlink_to(saved)
                self.assertSilent(self.run_login())
                path.unlink()
                saved.rename(path)
        self.assertIn("[S/n]", self.run_login("n\n"))

    def test_it_leaves_no_variables_or_functions_and_keeps_the_session(self):
        for answer in ("s\n", "n\n", "x\n\x04"):
            with self.subTest(answer=answer):
                self.marker.unlink(missing_ok=True)
                output = self.run_login(answer)
                self.assertNotIn("FUNCTION", output)
                self.assertIn("[UUUUUUUU]", output)
                self.assertIn("ENDED", output)
        self.assertIn("[UUUUUUUU]", self.run_login(FAKE_UID="0"))

    def test_the_script_never_asks_for_privileges_and_runs_the_bootstrap_without_a_release_tag(self):
        text = SCRIPT.read_text(encoding="utf-8")
        for word in ("sudo", "pkexec", "su -", "curl", "wget", "dnf", "git "):
            with self.subTest(word=word):
                self.assertNotIn(word, text)
        self.assertIn("SWAYSHELL_RELEASE='' /usr/bin/bash", text)

    def test_it_is_valid_standard_shell(self):
        for shell in {shutil.which("sh"), shutil.which("dash"), shutil.which("bash")} - {None}:
            with self.subTest(shell=shell):
                result = subprocess.run(  # noqa: S603 - syntax check of the script under test
                    [shell, "-n", str(SCRIPT)], capture_output=True, text=True, check=False, timeout=15)
                self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
