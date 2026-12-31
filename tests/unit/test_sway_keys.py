import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.probe_process import popen_in_group, read_line

HELPER = ROOT / "scripts/sway-keys.sh"


class SwayKeysTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name) / "home with spaces;$(false)"
        self.home.mkdir()
        self.bin = Path(temporary.name) / "bin"
        self.bin.mkdir()
        self.log = Path(temporary.name) / "calls"
        self.clipboard = Path(f"{self.log}.wl-copy")
        self.runtime = Path(temporary.name) / "run"
        self.runtime.mkdir(mode=0o700)
        self.env = {**os.environ, "HOME": str(self.home), "LOG": str(self.log),
                    "XDG_RUNTIME_DIR": str(self.runtime),
                    "XDG_CONFIG_HOME": str(self.home / ".config"),
                    "LC_ALL": "",  # The host's override would hide the locale each test sets.
                    "PATH": f"{self.bin}:/usr/bin:/bin"}
        self.stub("grim", 'printf "grim <%s>\\n" "$@" >> "$LOG"\n'
                  '[ "${FAIL_GRIM:-0}" = 0 ] || exit 1\n'
                  'for last; do :; done\nprintf PNGDATA > "$last"\n')
        self.stub("notify-send", 'printf "notify <%s>\\n" "$@" >> "$LOG"\n')
        self.stub("slurp", '[ "${CANCEL:-0}" = 0 ] || { echo "selection cancelled" >&2; exit 1; }\n'
                  'printf "%s\\n" "10,20 300x200"\n')
        self.stub("wl-copy", 'printf "wl-copy <%s>\\n" "$@" >> "$LOG.wl-copy"\n'
                  'printf "stdin <%s>\\n" "$(cat)" >> "$LOG.wl-copy"\n')

    def stub(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/sh\n" + body)
        path.chmod(0o700)

    def run_helper(self, action):
        # cwd is the fake home so a relative `touch x` from an evaluated value lands
        # on the marker the tests watch.
        return subprocess.run(  # noqa: S603 - repository helper with a test action
            [str(HELPER), action], env=self.env, cwd=str(self.home),
            capture_output=True, text=True, check=False, timeout=60)

    def captures(self):
        return list((self.home / "Pictures/Screenshots").glob("swayshell-*.png"))

    def test_full_capture_notifies_exact_path_and_uses_private_unique_files(self):
        for _ in range(2):
            result = self.run_helper("full")
            self.assertEqual(result.returncode, 0, result.stderr)
        files = self.captures()
        self.assertEqual(len(files), 2)
        log = self.log.read_text()
        for file in files:
            self.assertEqual(file.stat().st_mode & 0o777, 0o600)
            self.assertIn(f"grim <-->\ngrim <{file}>\n", log)
            self.assertIn(f"notify <{file}>\n", log)
        self.assertEqual(files[0].parent.stat().st_mode & 0o777, 0o700)

    def test_notification_doubles_backslashes_in_the_path(self):
        # notify-send interprets backslash escapes, so each one is doubled.
        self.home = self.home.parent / "a\\nb\\\\c"
        self.home.mkdir()
        self.env["HOME"] = str(self.home)
        self.env["XDG_CONFIG_HOME"] = str(self.home / ".config")
        result = self.run_helper("full")
        self.assertEqual(result.returncode, 0, result.stderr)
        file = self.captures()[0]
        self.assertIn(f"grim <{file}>\n", self.log.read_text())
        self.assertIn("notify <" + str(file).replace("\\", "\\\\") + ">\n", self.log.read_text())

    def test_shift_print_saves_the_whole_screen_without_a_selector(self):
        self.env["CANCEL"] = "1"  # A call to slurp would cancel the capture.
        result = self.run_helper("region")
        self.assertEqual(result.returncode, 0, result.stderr)
        file, = self.captures()
        self.assertTrue(self.log.read_text().startswith(f"grim <-->\ngrim <{file}>\nnotify <"))

    def test_notification_uses_configured_language_before_locale(self):
        config = self.home / ".config/swayshell/config.json"
        config.parent.mkdir(parents=True)
        for language, locale, title in (("en", "es_ES.UTF-8", "Screenshot saved"),
                                        ("es", "en_US.UTF-8", "Captura guardada")):
            with self.subTest(language=language):
                config.write_text(json.dumps({"lang": language}))
                self.env.update(LC_MESSAGES=locale, LANG=locale)
                self.log.unlink(missing_ok=True)
                result = self.run_helper("region")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"notify <{title}>\n", self.log.read_text())

    def test_notification_falls_back_to_message_locale_then_lang(self):
        for messages, lang, title in (("es_ES.UTF-8", "en_US.UTF-8", "Captura guardada"),
                                      ("en_US.UTF-8", "es_ES.UTF-8", "Screenshot saved"),
                                      ("", "es_ES.UTF-8", "Captura guardada"),
                                      ("", "fr_FR.UTF-8", "Captura guardada"),
                                      ("", "en", "Screenshot saved"),
                                      ("", "en-GB", "Screenshot saved"),
                                      ("", "en.UTF-8", "Screenshot saved"),
                                      ("", "en@euro", "Screenshot saved"),
                                      ("", "english", "Captura guardada"),
                                      ("", "", "Captura guardada")):
            with self.subTest(messages=messages, lang=lang):
                self.env.update(LC_MESSAGES=messages, LANG=lang)
                self.log.unlink(missing_ok=True)
                result = self.run_helper("region")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"notify <{title}>\n", self.log.read_text())

    def test_notification_with_damaged_config_follows_the_installer_rule(self):
        config = self.home / ".config/swayshell/config.json"
        config.parent.mkdir(parents=True)
        for content, locale, title in (
            (b"{broken", "en_US.UTF-8", "Screenshot saved"), (b"\xff\xfe", "fr_FR.UTF-8", "Captura guardada"),
            (b"[]", "en_US.UTF-8", "Screenshot saved"), (b'{"lang": "fr"}', "en_US.UTF-8", "Screenshot saved"),
            (b'{"a": 1, "a": 2}', "en_US.UTF-8", "Screenshot saved"),
            (b'{"x": 1e999}', "es_ES.UTF-8", "Captura guardada"),
            (b'{"lang": "en", "bar": 5}', "es_ES.UTF-8", "Screenshot saved"),
        ):
            with self.subTest(content=content, locale=locale):
                config.write_bytes(content)
                self.env.update(LC_MESSAGES=locale, LANG=locale)
                self.log.unlink(missing_ok=True)
                result = self.run_helper("region")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"notify <{title}>\n", self.log.read_text())

    def test_notification_without_python_follows_the_installer_rule(self):
        # The fallback when the interpreter cannot answer is the same rule, written in the shell.
        for locale, title in (("en_US.UTF-8", "Screenshot saved"), ("fr_FR.UTF-8", "Captura guardada")):
            with self.subTest(locale=locale):
                self.stub("python3", "exit 1\n")
                self.env.update(LC_MESSAGES=locale, LANG=locale)
                self.log.unlink(missing_ok=True)
                result = self.run_helper("region")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"notify <{title}>\n", self.log.read_text())

    def test_notification_locale_override_wins_over_message_locale(self):
        self.env.update(LC_ALL="es_ES.UTF-8", LC_MESSAGES="en_US.UTF-8", LANG="en_US.UTF-8")
        result = self.run_helper("region")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("notify <Captura guardada>\n", self.log.read_text())

    def test_print_selects_an_area_saves_it_and_copies_it_as_png(self):
        self.stub("grim", 'printf "grim <%s>\\n" "$@" >> "$LOG"\n'
                  'for last; do :; done\nprintf PNGDATA > "$last"\n')
        result = self.run_helper("full")
        self.assertEqual(result.returncode, 0, result.stderr)
        file, = self.captures()
        self.assertIn(f"grim <-g>\ngrim <10,20 300x200>\ngrim <-->\ngrim <{file}>\n", self.log.read_text())
        self.assertEqual(file.read_text(), "PNGDATA")
        self.assertEqual(self.clipboard.read_text(),
                         "wl-copy <--type>\nwl-copy <image/png>\nstdin <PNGDATA>\n")

    def test_print_announces_the_copy_in_the_configured_language(self):
        for python in (True, False):
            if not python:
                self.stub("python3", "exit 1\n")
            for locale, title in (("en_US.UTF-8", "Screenshot copied"),
                                  ("es_ES.UTF-8", "Captura copiada")):
                with self.subTest(python=python, locale=locale):
                    self.env.update(LC_MESSAGES=locale, LANG=locale)
                    self.log.unlink(missing_ok=True)
                    self.assertEqual(self.run_helper("full").returncode, 0)
                    self.assertIn(f"notify <{title}>\n", self.log.read_text())

    def test_shift_print_saves_without_touching_the_clipboard(self):
        self.assertEqual(self.run_helper("region").returncode, 0)
        self.assertEqual(len(self.captures()), 1)
        self.assertFalse(self.clipboard.exists())

    def test_failed_copy_keeps_the_file_and_says_it_was_not_copied(self):
        self.stub("wl-copy", "cat >/dev/null\nexit 4\n")
        saved = 0
        for python in (True, False):
            if not python:
                self.stub("python3", "exit 1\n")
            for locale, title in (("en_US.UTF-8", "Screenshot saved; it could not be copied"),
                                  ("es_ES.UTF-8", "Captura guardada; no se pudo copiar")):
                with self.subTest(python=python, locale=locale):
                    self.env.update(LC_MESSAGES=locale, LANG=locale)
                    self.log.unlink(missing_ok=True)
                    self.assertNotEqual(self.run_helper("full").returncode, 0)
                    saved += 1
                    self.assertEqual(len(self.captures()), saved)
                    self.assertIn(f"notify <{title}>\n", self.log.read_text())

    def test_unsaveable_capture_is_announced_and_print_still_copies_it(self):
        self.stub("grim", 'for last; do :; done\nprintf PNGDATA > "$last"\n')
        pictures = self.home / "Pictures"
        for blocked in ("mkdir", "mktemp"):
            if blocked == "mkdir":
                pictures.write_text("not a folder")
            else:
                # A folder without write permission; a stub because root ignores the mode.
                pictures.unlink()
                self.stub("mktemp", 'case "$*" in */Screenshots/*) exit 1 ;; esac\n'
                          'exec /usr/bin/mktemp "$@"\n')
            for python in (True, False):
                if python:
                    (self.bin / "python3").unlink(missing_ok=True)
                else:
                    self.stub("python3", "exit 1\n")
                for action, locale, title in (
                        ("full", "en_US.UTF-8", "Screenshot copied; it could not be saved"),
                        ("full", "es_ES.UTF-8", "Captura copiada; no se pudo guardar"),
                        ("region", "en_US.UTF-8", "Screenshot failed"),
                        ("region", "es_ES.UTF-8", "No se pudo capturar la pantalla")):
                    with self.subTest(blocked=blocked, python=python, action=action, locale=locale):
                        self.env.update(LC_MESSAGES=locale, LANG=locale)
                        self.log.unlink(missing_ok=True)
                        self.clipboard.unlink(missing_ok=True)
                        self.assertNotEqual(self.run_helper(action).returncode, 0)
                        self.assertIn(f"notify <{title}>\n", self.log.read_text())
                        if action == "full":
                            self.assertIn("stdin <PNGDATA>\n", self.clipboard.read_text())
                        else:
                            self.assertFalse(self.clipboard.exists())
                        self.assertEqual(self.captures(), [])
                        self.assertEqual(list(self.runtime.glob("swayshell-clip-*")), [])

    def test_a_capture_that_cannot_be_written_is_still_copied(self):
        # Only the screenshots folder fails, as with a full disk; the runtime folder works.
        for failure, body in (("error", "printf PART > \"$last\"; exit 1"),
                              ("empty", "exit 0")):
            self.stub("grim", 'for last; do :; done\n'
                      f'case $last in */Screenshots/*) {body} ;; esac\n'
                      'printf PNGDATA > "$last"\n')
            for action, title in (("full", "Screenshot copied; it could not be saved"),
                                  ("region", "Screenshot failed")):
                with self.subTest(failure=failure, action=action):
                    self.env.update(LC_MESSAGES="en_US.UTF-8", LANG="en_US.UTF-8")
                    self.log.unlink(missing_ok=True)
                    self.clipboard.unlink(missing_ok=True)
                    self.assertNotEqual(self.run_helper(action).returncode, 0)
                    self.assertEqual(self.log.read_text(), f"notify <-->\nnotify <{title}>\n")
                    if action == "full":
                        self.assertIn("stdin <PNGDATA>\n", self.clipboard.read_text())
                    else:
                        self.assertFalse(self.clipboard.exists())
                    self.assertEqual(self.captures(), [])
                    self.assertEqual(list(self.runtime.glob("swayshell-clip-*")), [])

    def test_an_empty_image_is_never_announced_as_a_capture(self):
        self.stub("grim", "exit 0\n")
        for action in ("full", "region"):
            with self.subTest(action=action):
                self.env.update(LC_MESSAGES="en_US.UTF-8", LANG="en_US.UTF-8")
                self.log.unlink(missing_ok=True)
                self.assertNotEqual(self.run_helper(action).returncode, 0)
                self.assertEqual(self.log.read_text(),
                                 "notify <-->\nnotify <Screenshot failed>\n")
                self.assertFalse(self.clipboard.exists())
                self.assertEqual(self.captures(), [])
                self.assertEqual(list(self.runtime.glob("swayshell-clip-*")), [])

    def test_a_second_press_while_selecting_opens_no_other_selector(self):
        with (self.runtime / "swayshell-capture.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = self.run_helper("full")
            self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertFalse(self.log.exists())
        self.assertFalse(self.clipboard.exists())
        self.assertEqual(self.captures(), [])

    def test_the_selection_lock_is_released_once_the_area_is_chosen(self):
        self.stub("grim", f'flock -n "{self.runtime}/swayshell-capture.lock" true || exit 9\n'
                  'for last; do :; done\nprintf PNGDATA > "$last"\n')
        result = self.run_helper("full")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_missing_capture_packages_are_offered_in_a_terminal(self):
        # An update does not run the installer: the key itself offers what is missing.
        self.stub("dnf5", "exit 99\n")
        self.stub("foot", 'printf "foot <%s>\\n" "$@" >> "$LOG"\n')
        (self.bin / "slurp").unlink()
        (self.bin / "wl-copy").unlink()
        self.env.update(PATH=str(self.bin), LC_ALL="es_ES.UTF-8")
        result = self.run_helper("full")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.log.read_text(), self.install_offer("slurp", "wl-clipboard"))
        self.assertEqual(self.captures(), [])

    def install_offer(self, *packages):
        """What the foot stub logs for the Spanish offer of these packages."""
        notice = ("Se van a instalar estos paquetes porque las capturas de pantalla los necesitan: "
                  + " ".join(packages))
        words = ("--hold", "-T", "Instalar · swayshell", "-o", "locked-title=yes",
                 "-a", "swayshell-maintenance", "--",
                 "/usr/bin/sh", "-c", 'printf "%s\\n\\n" "$1"; shift; exec "$@"', "sh", notice,
                 "/usr/bin/sudo", "--", "/usr/bin/dnf5", "install", *packages)
        return "".join(f"foot <{word}>\n" for word in words)

    def test_the_install_terminal_says_what_is_installed_and_why(self):
        # The stub runs the terminal's command with echo in place of sudo and dnf5.
        self.stub("dnf5", "exit 99\n")
        self.stub("foot", 'printf "title <%s>\\n" "$3"\n'
                  'while [ "$1" != -- ]; do shift; done\nshift\n'
                  'exec "$1" "$2" "$3" "$4" "$5" /usr/bin/echo ran\n')
        (self.bin / "slurp").unlink()
        self.env["PATH"] = str(self.bin)
        python = self.bin / "python3"
        for with_python in (True, False):
            if with_python:
                python.symlink_to("/usr/bin/python3")
            else:
                python.unlink()
            for lang, locale in (("en", "en_US.UTF-8"), ("es", "es_ES.UTF-8")):
                with self.subTest(python=with_python, lang=lang):
                    strings = json.loads((ROOT / f"i18n/{lang}.json").read_text())
                    self.env.update(LC_MESSAGES=locale, LANG=locale)
                    result = self.run_helper("full")
                    self.assertEqual(result.returncode, 0, result.stderr)
                    notice = strings["screenshot.install_notice"].replace("{packages}", "slurp")
                    self.assertEqual(result.stdout,
                                     f"title <{strings['install.package_terminal_title']}>\n"
                                     f"{notice}\n\nran\n")

    def test_the_install_terminal_does_not_inherit_the_private_umask(self):
        self.stub("dnf5", "exit 99\n")
        self.stub("foot", 'umask >> "$LOG"\n')
        (self.bin / "slurp").unlink()
        self.env["PATH"] = str(self.bin)
        result = self.run_helper("full")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.log.read_text(), "0022\n")

    def test_a_missing_notify_send_alone_is_offered_too(self):
        # The capture happens anyway; a clip that works never notifies, so it offers nothing.
        self.stub("dnf5", "exit 99\n")
        self.stub("foot", 'printf "foot <%s>\\n" "$@" >> "$LOG"\n')
        self.stub("grim", 'printf "grim\\n" >> "$LOG"\nfor last; do :; done\n'
                  'if [ "$last" = - ]; then printf PNGDATA; else printf PNGDATA > "$last"; fi\n')
        (self.bin / "notify-send").unlink()
        for tool in ("cat", "date", "mkdir", "mktemp", "rm"):
            (self.bin / tool).symlink_to(f"/usr/bin/{tool}")
        self.env.update(PATH=str(self.bin), LC_ALL="es_ES.UTF-8")
        offer = self.install_offer("libnotify")
        for action, saved, expected in (("full", 1, "grim\n" + offer),
                                        ("region", 2, "grim\n" + offer),
                                        ("clip", 2, "grim\n")):
            with self.subTest(action=action):
                self.log.unlink(missing_ok=True)
                result = self.run_helper(action)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.log.read_text(), expected)
                self.assertEqual(len(self.captures()), saved)

    def test_a_failed_capture_without_notify_send_offers_it(self):
        self.stub("dnf5", "exit 99\n")
        self.stub("foot", 'printf "foot <%s>\\n" "$@" >> "$LOG"\n')
        self.stub("grim", "exit 1\n")
        (self.bin / "notify-send").unlink()
        for tool in ("cat", "date", "mkdir", "mktemp", "rm"):
            (self.bin / tool).symlink_to(f"/usr/bin/{tool}")
        self.env.update(PATH=str(self.bin), LC_ALL="es_ES.UTF-8")
        for action in ("full", "region", "clip"):
            with self.subTest(action=action):
                self.log.unlink(missing_ok=True)
                result = self.run_helper(action)
                self.assertEqual(result.returncode, 0, result.stderr)  # The terminal's status.
                self.assertEqual(self.log.read_text(), self.install_offer("libnotify"))
                self.assertEqual(self.captures(), [])
                # The terminal replaces the script: no private file may be left behind.
                self.assertEqual(list(self.runtime.iterdir()), [])

    def test_a_failed_clip_capture_is_announced(self):
        self.env["LC_ALL"] = "es_ES.UTF-8"
        for case, grim, copy_status in (("grim fails", "exit 3\n", 0),
                                        ("empty image", "exit 0\n", 0),
                                        ("copy fails", "printf PNGDATA\n", 4)):
            with self.subTest(case=case):
                self.stub("grim", grim)
                self.stub("wl-copy", f"cat >/dev/null\nexit {copy_status}\n")
                self.log.unlink(missing_ok=True)
                self.assertEqual(self.run_helper("clip").returncode, 1)
                self.assertEqual(self.log.read_text(),
                                 "notify <-->\nnotify <No se pudo capturar la pantalla>\n")
                self.assertEqual(list(self.runtime.iterdir()), [])

    def open_install_terminal(self, action):
        """Press a key with something missing and leave its terminal open."""
        self.stub("dnf5", "exit 99\n")
        self.stub("foot", 'printf "foot\\n" >> "$LOG"\n'
                  '[ -z "${HOLD:-}" ] || { echo ready; read -r _ || :; }\n')
        for tool in ("cat", "date", "flock", "mkdir", "mktemp", "rm"):
            (self.bin / tool).symlink_to(f"/usr/bin/{tool}")
        self.env["PATH"] = str(self.bin)
        # Entered after the temporary directory was created, so it ends before that is removed.
        terminal = self.enterContext(popen_in_group(
            [str(HELPER), action], env={**self.env, "HOLD": "1"}, cwd=str(self.home),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True))
        self.assertEqual(read_line(terminal.stdout, timeout=60), b"ready\n")
        return terminal

    def test_print_works_again_while_the_install_terminal_is_still_open(self):
        (self.bin / "slurp").rename(self.bin / "slurp.missing")
        terminal = self.open_install_terminal("full")
        (self.bin / "slurp.missing").rename(self.bin / "slurp")  # Installed; foot stays open.
        result = self.run_helper("full")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.captures()), 1)
        self.assertIsNone(terminal.poll())

    def test_no_key_opens_a_second_install_terminal(self):
        (self.bin / "grim").unlink()
        terminal = self.open_install_terminal("region")
        for action in ("region", "clip", "full"):
            with self.subTest(action=action):
                result = self.run_helper(action)
                self.assertEqual((result.returncode, result.stderr), (0, ""))
                self.assertEqual(self.log.read_text(), "foot\n")
        terminal.communicate(timeout=60)
        self.assertEqual(self.run_helper("region").returncode, 0)
        self.assertEqual(self.log.read_text(), "foot\nfoot\n")

    def test_shell_tests_are_separated_from_their_operators(self):
        self.assertNotRegex(HELPER.read_text(), r"(&&|\|\|)\[")

    def test_without_an_installer_a_missing_notify_send_does_not_block_the_capture(self):
        (self.bin / "notify-send").unlink()
        for tool in ("date", "mkdir", "mktemp", "rm"):
            (self.bin / tool).symlink_to(f"/usr/bin/{tool}")
        self.env["PATH"] = str(self.bin)
        result = self.run_helper("region")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.captures()), 1)

    def test_clip_copies_full_screen_png_without_file_or_notification(self):
        # wl-copy reads a temporary file after grim finishes, but each stub keeps its own log.
        self.stub("wl-copy", 'printf "wl-copy <%s>\\n" "$@" >> "$LOG.wl-copy"\n'
                  'printf "stdin <%s>\\n" "$(cat)" >> "$LOG.wl-copy"\n')
        self.stub("grim", 'printf "grim <%s>\\n" "$@" >> "$LOG"\nprintf PNGDATA\n')
        result = self.run_helper("clip")
        self.assertEqual(result.returncode, 0, result.stderr)
        log = self.log.read_text()
        self.assertEqual(log, "grim <-->\ngrim <->\n")
        self.assertEqual(Path(f"{self.log}.wl-copy").read_text(),
                         "wl-copy <--type>\nwl-copy <image/png>\nstdin <PNGDATA>\n")
        self.assertFalse((self.home / "Pictures").exists())

    def test_clip_fails_without_calling_wl_copy_when_grim_fails(self):
        self.stub("wl-copy", 'printf "wl-copy\\n" >> "$LOG.wl-copy"\ncat >/dev/null\n')
        self.stub("grim", 'printf "grim <%s>\\n" "$@" >> "$LOG"\nprintf PARTIAL\nexit 3\n')
        runtime = self.home / "runtime"
        runtime.mkdir()
        self.env["XDG_RUNTIME_DIR"] = str(runtime)
        result = self.run_helper("clip")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(Path(f"{self.log}.wl-copy").exists())
        self.assertEqual(list(runtime.iterdir()), [])
        self.assertFalse((self.home / "Pictures").exists())

    def test_clip_with_empty_grim_output_fails_without_calling_wl_copy(self):
        self.stub("wl-copy", 'printf "wl-copy\\n" >> "$LOG.wl-copy"\ncat >/dev/null\n')
        self.stub("grim", "exit 0\n")
        result = self.run_helper("clip")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(Path(f"{self.log}.wl-copy").exists())

    def test_clip_reports_wl_copy_failure_and_removes_temporary_file(self):
        runtime = self.home / "runtime"
        runtime.mkdir()
        self.env["XDG_RUNTIME_DIR"] = str(runtime)
        self.stub("grim", "printf PNGDATA\n")
        self.stub("wl-copy", "cat >/dev/null\nexit 4\n")
        self.assertNotEqual(self.run_helper("clip").returncode, 0)
        self.assertEqual(list(runtime.iterdir()), [])

    def test_clip_ignores_a_relative_runtime_folder(self):
        # The helper runs in the home folder, where this relative name exists.
        runtime = self.home / "runtime"
        runtime.mkdir()
        self.env["XDG_RUNTIME_DIR"] = "runtime"
        self.stub("grim", "printf PNGDATA\n")
        self.stub("wl-copy", 'cat >/dev/null\nls runtime >> "$LOG.wl-copy"\n')
        result = self.run_helper("clip")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(Path(f"{self.log}.wl-copy").read_text(), "")

    def test_print_never_uses_a_relative_runtime_folder(self):
        # Neither the locks nor the copy of a capture that cannot be saved.
        runtime = self.home / "runtime"
        runtime.mkdir()
        self.env["XDG_RUNTIME_DIR"] = "runtime"
        self.stub("wl-copy", 'cat >/dev/null\nls runtime >> "$LOG.wl-copy"\n')
        self.assertEqual(self.run_helper("full").returncode, 0)
        self.assertEqual(list(runtime.iterdir()), [])
        shutil.rmtree(self.home / "Pictures")
        (self.home / "Pictures").write_text("not a folder")
        self.clipboard.unlink()
        self.assertNotEqual(self.run_helper("full").returncode, 0)
        self.assertEqual(self.clipboard.read_text(), "")  # Copied, with nothing listed there.
        self.assertEqual(list(runtime.iterdir()), [])

    def test_the_install_offer_never_locks_in_a_relative_runtime_folder(self):
        runtime = self.home / "runtime"
        runtime.mkdir()
        self.stub("dnf5", "exit 99\n")
        self.stub("foot", "exit 0\n")
        (self.bin / "slurp").unlink()
        (self.bin / "flock").symlink_to("/usr/bin/flock")
        self.env.update(PATH=str(self.bin), XDG_RUNTIME_DIR="runtime")
        result = self.run_helper("full")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list(runtime.iterdir()), [])

    def test_no_lock_in_a_runtime_folder_of_another_user(self):
        shared = Path("/tmp")  # noqa: S108 - writable by all, owned by root
        if shared.stat().st_uid == os.getuid():
            self.skipTest("the user running the tests owns the shared folder")
        self.env["XDG_RUNTIME_DIR"] = str(shared)
        self.stub("flock", 'printf "flock\\n" >> "$LOG"\n')
        result = self.run_helper("full")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("flock\n", self.log.read_text())

    def test_relative_config_home_reads_the_default_user_dirs(self):
        self.write_user_dirs('XDG_PICTURES_DIR="$HOME/Fotos"\n')
        self.env["XDG_CONFIG_HOME"] = "relative"
        (self.home / "relative").mkdir()
        (self.home / "relative/user-dirs.dirs").write_text('XDG_PICTURES_DIR="$HOME/Otras"\n')
        self.assertEqual(self.run_helper("full").returncode, 0)
        self.assertEqual(len(list((self.home / "Fotos/Screenshots").glob("swayshell-*.png"))), 1)
        self.assertFalse((self.home / "Otras").exists())

    def write_user_dirs(self, text):
        path = self.home / ".config/user-dirs.dirs"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_screenshots_use_xdg_pictures_dir_without_creating_pictures(self):
        self.write_user_dirs('# comment\nXDG_PICTURES_DIR="$HOME/Imágenes"\n')
        result = self.run_helper("full")
        self.assertEqual(result.returncode, 0, result.stderr)
        folder = self.home / "Imágenes/Screenshots"
        self.assertEqual(len(list(folder.glob("swayshell-*.png"))), 1)
        self.assertFalse((self.home / "Pictures").exists())
        self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
        self.assertEqual(folder.parent.stat().st_mode & 0o777, 0o755)

    def test_existing_pictures_folder_keeps_its_permissions(self):
        pictures = self.home / "Imágenes"
        pictures.mkdir(mode=0o750)
        pictures.chmod(0o750)
        self.write_user_dirs('XDG_PICTURES_DIR="$HOME/Imágenes"\n')
        self.assertEqual(self.run_helper("full").returncode, 0)
        self.assertEqual(pictures.stat().st_mode & 0o777, 0o750)
        self.assertEqual((pictures / "Screenshots").stat().st_mode & 0o777, 0o700)

    def test_absolute_xdg_pictures_dir_under_home_is_accepted(self):
        self.write_user_dirs(f'XDG_PICTURES_DIR="{self.home}/Fotos/"\n')
        self.assertEqual(self.run_helper("full").returncode, 0)
        self.assertEqual(len(list((self.home / "Fotos/Screenshots").glob("swayshell-*.png"))), 1)

    def test_untrusted_user_dirs_is_never_executed_and_falls_back_to_pictures(self):
        marker = self.home / "x"
        outside = Path(self.home.parent) / "outside"
        for index, text in enumerate((
                f'XDG_PICTURES_DIR="$(touch {marker.name})"\n',
                'XDG_PICTURES_DIR="$HOME/$(touch x)"\n',
                'XDG_PICTURES_DIR="$HOME/`touch x`"\n',
                'XDG_PICTURES_DIR="$HOME/../escape"\n',
                'XDG_PICTURES_DIR="$HOME/a/../b"\n',
                f'XDG_PICTURES_DIR="{outside}"\n',
                'XDG_PICTURES_DIR="$HOME"\n',
                'XDG_PICTURES_DIR="$HOME/"\n',
                'XDG_PICTURES_DIR="relative/dir"\n',
                'XDG_PICTURES_DIR="$HOME/back\\\\slash"\n',
                'touch x\nXDG_PICTURES_DIR=$HOME/Fotos\n',
        )):
            with self.subTest(index=index, text=text):
                self.write_user_dirs(text)
                for entry in self.home.iterdir():
                    if entry.name != ".config":
                        shutil.rmtree(entry)
                self.assertEqual(self.run_helper("full").returncode, 0)
                self.assertFalse(marker.exists())
                self.assertFalse(outside.exists())
                self.assertFalse((self.home / "escape").exists())
                self.assertFalse((self.home / "Fotos").exists())
                self.assertEqual(len(self.captures()), 1)

    def test_without_an_installer_the_missing_packages_are_named(self):
        # No dnf5 (or no terminal): warn, and take whatever capture is still possible.
        for tool in ("cat", "date", "flock", "mkdir", "mktemp", "rm"):
            (self.bin / tool).symlink_to(f"/usr/bin/{tool}")
        (self.bin / "python3").symlink_to("/usr/bin/python3")
        self.env.update(PATH=str(self.bin), LC_MESSAGES="es_ES.UTF-8", LANG="es_ES.UTF-8")
        strings = json.loads((ROOT / "i18n/es.json").read_text())
        for action, missing, packages, saved, copied in (
                ("full", ("slurp",), "slurp", True, True),
                ("full", ("wl-copy",), "wl-clipboard", True, False),
                ("full", ("slurp", "wl-copy"), "slurp wl-clipboard", True, False),
                ("full", ("grim",), "grim", False, False),
                ("region", ("grim",), "grim", False, False),
                ("clip", ("wl-copy",), "wl-clipboard", False, False),
                ("clip", ("grim",), "grim", False, False)):
            for installer in (None, "dnf5", "foot"):
                with self.subTest(action=action, missing=missing, installer=installer):
                    for name in missing:
                        (self.bin / name).rename(self.bin / f"{name}.missing")
                    if installer:  # Only one of the two: nothing can offer the install.
                        self.stub(installer, "exit 99\n")
                    shutil.rmtree(self.home / "Pictures", ignore_errors=True)
                    self.log.unlink(missing_ok=True)
                    self.clipboard.unlink(missing_ok=True)
                    result = self.run_helper(action)
                    self.assertEqual((result.returncode, result.stderr), (0, ""))
                    log = self.log.read_text()
                    notice = strings["screenshot.missing_packages"].replace("{packages}", packages)
                    self.assertTrue(log.startswith(f"notify <-->\nnotify <{notice}>\n"), log)
                    self.assertEqual(len(self.captures()), int(saved))
                    self.assertEqual(self.clipboard.exists(), copied)
                    # A selected area only when slurp is there to select it.
                    self.assertEqual("grim <-g>\n" in log, saved and "slurp" not in missing)
                    for name in missing:
                        (self.bin / f"{name}.missing").rename(self.bin / name)
                    if installer:
                        (self.bin / installer).unlink()

    def test_the_missing_packages_notice_needs_no_python(self):
        self.stub("python3", "exit 1\n")
        (self.bin / "wl-copy").unlink()
        for tool in ("date", "mkdir", "mktemp", "rm"):
            (self.bin / tool).symlink_to(f"/usr/bin/{tool}")
        self.env["PATH"] = str(self.bin)
        for lang, locale in (("en", "en_US.UTF-8"), ("es", "es_ES.UTF-8")):
            with self.subTest(lang=lang):
                strings = json.loads((ROOT / f"i18n/{lang}.json").read_text())
                self.env.update(LC_MESSAGES=locale, LANG=locale)
                self.log.unlink(missing_ok=True)
                self.assertEqual(self.run_helper("clip").returncode, 0)
                notice = strings["screenshot.missing_packages"].replace("{packages}",
                                                                        "wl-clipboard")
                self.assertEqual(self.log.read_text(), f"notify <-->\nnotify <{notice}>\n")

    def test_cancel_creates_no_file_and_sends_no_notification(self):
        self.env["CANCEL"] = "1"
        self.assertEqual(self.run_helper("full").returncode, 0)
        self.assertEqual(self.captures(), [])
        self.assertFalse(self.log.exists())
        self.assertFalse(self.clipboard.exists())
        self.assertFalse((self.home / "Pictures").exists())

    def test_a_failed_selector_is_announced_and_captures_nothing(self):
        self.stub("slurp", 'echo "failed to create display" >&2\nexit 1\n')
        self.env.update(LC_MESSAGES="en_US.UTF-8", LANG="en_US.UTF-8")
        self.assertEqual(self.run_helper("full").returncode, 1)
        self.assertEqual(self.log.read_text(), "notify <-->\nnotify <Screenshot failed>\n")
        self.assertEqual(self.captures(), [])
        self.assertFalse(self.clipboard.exists())
        self.assertFalse((self.home / "Pictures").exists())

    def test_a_selector_warning_does_not_spoil_the_chosen_area(self):
        self.stub("slurp", 'echo "some warning" >&2\nprintf "%s\\n" "10,20 300x200"\n')
        result = self.run_helper("full")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("grim <-g>\ngrim <10,20 300x200>\n", self.log.read_text())

    def test_missing_capture_dependencies_without_notify_send_exit_quietly(self):
        self.env["PATH"] = str(self.bin)
        (self.bin / "notify-send").unlink()
        (self.bin / "grim").unlink()
        result = self.run_helper("full")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        result = self.run_helper("region")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(self.captures(), [])
        self.assertFalse(self.log.exists())

    def test_capture_failure_removes_partial_file_and_says_so(self):
        self.env["FAIL_GRIM"] = "1"
        for python in (True, False):
            if not python:
                self.stub("python3", "exit 1\n")
            for locale, title in (("en_US.UTF-8", "Screenshot failed"),
                                  ("es_ES.UTF-8", "No se pudo capturar la pantalla")):
                for action in ("full", "region"):
                    with self.subTest(python=python, locale=locale, action=action):
                        self.env.update(LC_MESSAGES=locale, LANG=locale)
                        self.log.unlink(missing_ok=True)
                        self.assertNotEqual(self.run_helper(action).returncode, 0)
                        self.assertEqual(self.captures(), [])
                        self.assertFalse(self.clipboard.exists())
                        self.assertIn(f"notify <-->\nnotify <{title}>\n", self.log.read_text())

    def stub_players(self, **statuses):
        self.stub("busctl", 'case "$*" in\n'
                  '  *list) printf "%s\\n" "org.example.Other 123" '
                  '"org.mpris.MediaPlayer2.test 123" "org.mpris.MediaPlayer2.other 456" '
                  '"org.mpris.MediaPlayer2.third 789" ;;\n'
                  '  "--user --timeout=2 get-property "*) case " $PLAYING " in\n'
                  '      *" $4 "*) printf "%s\\n" \'s "Playing"\' ;;\n'
                  '      *) case "$4" in\n'
                  '          "$PAUSED") printf "%s\\n" \'s "Paused"\' ;;\n'
                  '          *) printf "%s\\n" \'s "Stopped"\' ;;\n'
                  '        esac ;;\n'
                  '    esac ;;\n'
                  '  *) printf "busctl <%s>\\n" "$@" >> "$LOG" ;;\nesac\n')
        self.env["PLAYING"] = statuses.get("playing", "")
        self.env["PAUSED"] = statuses.get("paused", "")

    def assert_media_target(self, expected):
        for action, method in (("play", "PlayPause"), ("pause", "Pause"),
                               ("next", "Next"), ("previous", "Previous")):
            with self.subTest(action=action, expected=expected):
                self.log.unlink(missing_ok=True)
                self.assertEqual(self.run_helper(action).returncode, 0)
                log = self.log.read_text()
                self.assertEqual(log.count("busctl <call>\n"), 1)
                self.assertIn(f"busctl <{expected}>\n", log)
                self.assertIn(f"busctl <{method}>\n", log)
                self.assertIn("busctl <--timeout=2>\n", log)
                for other in ("test", "other", "third"):
                    if f"org.mpris.MediaPlayer2.{other}" != expected:
                        self.assertNotIn(f"org.mpris.MediaPlayer2.{other}>", log)

    def test_media_calls_first_mpris_player_when_none_is_active(self):
        self.stub_players()
        self.assert_media_target("org.mpris.MediaPlayer2.test")

    def test_media_follows_playing_mpris_player(self):
        self.stub_players(playing="org.mpris.MediaPlayer2.other",
                          paused="org.mpris.MediaPlayer2.test")
        self.assert_media_target("org.mpris.MediaPlayer2.other")

    def test_media_with_two_playing_players_uses_first_listed(self):
        self.stub_players(playing="org.mpris.MediaPlayer2.other org.mpris.MediaPlayer2.third")
        self.assert_media_target("org.mpris.MediaPlayer2.other")

    def test_media_prefers_paused_player_over_stopped_ones(self):
        self.stub_players(paused="org.mpris.MediaPlayer2.third")
        self.assert_media_target("org.mpris.MediaPlayer2.third")

    def test_media_without_players_and_invalid_actions_are_harmless(self):
        self.stub("busctl", "exit 0\n")
        self.assertEqual(self.run_helper("play").returncode, 0)
        self.assertEqual(self.run_helper("invalid").returncode, 2)
        self.assertFalse(self.log.exists())

    def test_bindings_keep_media_locked_and_screenshots_unlocked(self):
        config = (ROOT / "config/sway-base.conf").read_text()
        for key in ("XF86AudioRaiseVolume", "XF86AudioLowerVolume",
                    "XF86MonBrightnessUp", "XF86MonBrightnessDown"):
            self.assertRegex(config, rf"(?m)^bindsym --locked {key} exec ")
        for key in ("XF86AudioMute", "XF86AudioMicMute", "XF86AudioPlay",
                    "XF86AudioPause", "XF86AudioNext", "XF86AudioPrev"):
            self.assertIn(f"bindsym --locked --no-repeat {key} exec ", config)
        for key, action in (("Print", "full"), ("Shift+Print", "region"),
                            ("Ctrl+Print", "clip")):
            self.assertIn(f"bindsym --no-repeat {key} exec ~/.local/bin/swayshell-keys {action}", config)
        self.assertNotIn("--repeat", config)
        self.assertIn("wpctl set-volume -l 1.0 @DEFAULT_AUDIO_SINK@ 5%+", config)
        self.assertIn("wpctl set-volume -l 1.0 @DEFAULT_AUDIO_SINK@ 5%-", config)
        for step in ("5%+", "5%-"):
            self.assertIn(f"command -v brightnessctl >/dev/null 2>&1 && brightnessctl set {step}", config)

    def test_installer_maps_and_deploys_optional_helper(self):
        installer = (ROOT / "scripts/install.sh").read_text()
        for name in ("grim", "slurp"):
            self.assertEqual(installer.count(f"[{name}]={name}"), 2)
        # The capture tools come with the base installation, not with an optional group.
        self.assertIn("for dependency in papirus tumbler grim slurp wl-copy notify-send; do", installer)
        self.assertIn('ln -sT -- "$root/scripts/sway-keys.sh" "$keys"', installer)
        self.assertIn('owns_link "$keys" "$root/scripts/sway-keys.sh"', installer)
        self.assertIn('for link in "$app" "$cli" "$keys"', installer)
        for lang in ("en", "es"):
            strings = json.loads((ROOT / f"i18n/{lang}.json").read_text())
            self.assertTrue(strings["screenshot.saved"])
            self.assertTrue(strings["screenshot.copied"])
            self.assertTrue(strings["screenshot.copy_failed"])


if __name__ == "__main__":
    unittest.main()
