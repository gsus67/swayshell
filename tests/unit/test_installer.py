"""Installer window: file protocol, text fallback of install.sh and a QML probe."""
import json
import os
from pathlib import Path
import pty
import runpy
import select
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))
HELPER = runpy.run_path(str(ROOT / "scripts/installer_ui.py"))
CATALOG = {
    "lang": "es", "theme": "eleven", "ttyLogin": True,
    "themes": [{"id": "eleven"}, {"id": "other"}],
    "modules": [{"id": "on", "enabled": True}, {"id": "off", "enabled": False}],
    "optional": [{"id": "btop"}, {"id": "gvfs thunar"}],
}


class InstallerProtocolTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def state(self):
        return json.loads((self.directory / "state.json").read_text(encoding="utf-8"))

    def helper(self, *args, **env):
        return subprocess.run(  # noqa: S603 - bundled helper under test
            [sys.executable, "-B", str(ROOT / "scripts/installer_ui.py"), *args],
            env={**os.environ, **env}, capture_output=True, text=True, check=False, timeout=15,
        )

    def test_state_is_replaced_atomically_and_tracks_progress(self):
        HELPER["update"](self.directory, "assistant", "done", phase="install")
        first = (self.directory / "state.json").stat().st_ino
        HELPER["update"](self.directory, "dependencies", "running")
        self.assertNotEqual((self.directory / "state.json").stat().st_ino, first)
        self.assertEqual(self.state()["percent"], 30)
        self.assertEqual(sorted(path.name for path in self.directory.iterdir()), [".lock", "state.json"])
        HELPER["update"](self.directory, phase="error", error="1")
        self.assertEqual(self.state()["steps"]["dependencies"], "error")
        HELPER["update"](self.directory, phase="done")
        self.assertEqual(self.state()["percent"], 100)

    def test_answers_are_validated_against_the_catalog(self):
        resolve = HELPER["resolve_answers"]
        # Nothing valid: never an installation, and no optional package nor console login.
        defaults = resolve({}, CATALOG)
        self.assertEqual(defaults, {
            "action": "cancel", "lang": "es", "theme": "", "tty": "0",
            "optional": "", "enable": "", "disable": "",
        })
        for invalid in (None, [], "install", {"action": "Install"}, {"action": True}, {"action": "bogus"}):
            self.assertEqual(resolve(invalid, CATALOG)["action"], "cancel", invalid)
        self.assertEqual(resolve({"action": "install"}, CATALOG),
                         {**defaults, "action": "install"})
        hostile = {"action": "install", "lang": "$(id)", "theme": "; rm -rf ~", "optional": ["x"],
                   "modules": {"--help": True, "on": "no"}, "ttyLogin": "yes"}
        self.assertEqual(resolve(hostile, CATALOG), {**defaults, "action": "install"})
        chosen = {"action": "install", "lang": "en", "theme": "other",
                  "modules": {"on": False, "off": True}, "optional": ["btop"], "ttyLogin": True}
        self.assertEqual(resolve(chosen, CATALOG), {
            "action": "install", "lang": "en", "theme": "other", "tty": "1",
            "optional": "btop", "enable": "off", "disable": "on",
        })

    def test_waiting_gives_up_on_timeout_and_notices_a_closed_window(self):
        wait = HELPER["wait_answers"]
        self.assertIsNone(wait(self.directory, CATALOG, lambda: False, 60))
        # No answer in time is not an installation with defaults.
        self.assertIsNone(wait(self.directory, CATALOG, lambda: True, 0))
        HELPER["atomic_json"](self.directory / "answers.json", {"action": "cancel"})
        self.assertEqual(wait(self.directory, CATALOG, lambda: False, 60)["action"], "cancel")
        HELPER["atomic_json"](self.directory / "answers.json", {"action": "install"})
        self.assertEqual(wait(self.directory, CATALOG, lambda: True, 0)["action"], "install")
        (self.directory / "answers.json").write_text("not json", encoding="utf-8")
        self.assertEqual(wait(self.directory, CATALOG, lambda: True, 0)["action"], "cancel")

    def test_wait_command_reports_answers_timeout_and_closed_window(self):
        HELPER["atomic_json"](self.directory / "catalog.json", CATALOG)
        timeout = {"SWAYSHELL_INSTALLER_TIMEOUT": "0"}
        self.assertEqual(self.helper("wait", str(self.directory), str(os.getpid()), **timeout).returncode, 3)
        HELPER["atomic_json"](self.directory / "answers.json", {"action": "install"})
        result = self.helper("wait", str(self.directory), str(os.getpid()), **timeout)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("action=install\n", result.stdout)
        self.assertIn("optional=\n", result.stdout)
        finished = subprocess.Popen([sys.executable, "-c", ""])  # noqa: S603
        finished.wait()
        self.assertEqual(self.helper("wait", str(self.directory), str(finished.pid)).returncode, 3)

    def test_relay_keeps_a_private_log_and_refuses_links(self):
        source, sink = os.pipe()
        copy, output = os.pipe()
        for descriptor in (source, copy, output):
            self.addCleanup(os.close, descriptor)
        os.write(sink, b"one\n\x1b[1mtwo\x1b[0m\r\n")
        os.close(sink)
        log = self.directory / "install.log"
        HELPER["relay"](self.directory, log, source=source, output=output)
        self.assertEqual(stat.S_IMODE(log.stat().st_mode), 0o600)
        self.assertIn(b"two", os.read(copy, 4096))
        self.assertEqual(self.state()["log"], ["one", "two"])
        # An existing log with other permissions is made private again.
        log.chmod(0o644)
        again, sink = os.pipe()
        self.addCleanup(os.close, again)
        os.write(sink, b"three\n")
        os.close(sink)
        HELPER["relay"](self.directory, log, source=again, output=output)
        self.assertEqual(stat.S_IMODE(log.stat().st_mode), 0o600)
        self.assertEqual(log.read_bytes(), b"three\n")

    def test_relay_goes_on_when_the_log_cannot_be_used(self):
        log = self.directory / "install.log"
        link = self.directory / "link"
        link.symlink_to(log)
        for path in (link, self.directory / "missing/install.log"):
            source, sink = os.pipe()
            copy, output = os.pipe()
            for descriptor in (source, copy, output):
                self.addCleanup(os.close, descriptor)
            os.write(sink, b"still copied\n")
            os.close(sink)
            HELPER["relay"](self.directory, path, source=source, output=output)
            self.assertEqual(os.read(copy, 4096), b"still copied\n")
            self.assertEqual(self.state()["log"], ["still copied"])
        self.assertFalse(log.exists())

    def test_catalog_skips_essential_modules_and_keeps_package_groups(self):
        catalog = HELPER["build_catalog"](self.directory, ["gvfs thunar|Thunar + GVfs|install.optional_thunar"])
        self.assertNotIn("settings", [item["id"] for item in catalog["modules"]])
        self.assertIn(catalog["theme"], [item["id"] for item in catalog["themes"]])
        self.assertEqual(catalog["optional"],
                         [{"id": "gvfs thunar", "name": "Thunar + GVfs", "reason": "install.optional_thunar"}])


class InstallScriptWindowTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.runtime = self.home / "runtime"
        self.runtime.mkdir(mode=0o700)
        self.tools = self.home / "bin"
        self.tools.mkdir()
        self.config = self.home / "config"
        self.env = {
            **os.environ, "HOME": str(self.home), "SHELL": "/bin/bash", "LANG": "es_ES.UTF-8",
            "XDG_CONFIG_HOME": str(self.config), "XDG_STATE_HOME": str(self.home / "state"),
            "XDG_CACHE_HOME": str(self.home / "cache"), "XDG_RUNTIME_DIR": str(self.runtime),
            "PATH": f"{self.tools}{os.pathsep}{os.defpath}",
        }
        for key in ("SWAYSOCK", "WAYLAND_DISPLAY", "DISPLAY", "ZDOTDIR"):
            self.env.pop(key, None)
        for name in ("sway", "swaybg", "foot", "swaymsg"):
            self.executable(name, "exit 0\n")
        # No running swayshell unit; a display manager is active, so no console login question.
        self.executable("systemctl", 'case "$*" in "--user is-active"*) exit 3 ;; esac\n')
        self.executable("pgrep", "exit 1\n")
        self.executable("fc-list", 'printf "Cascadia Mono NF\\nNoto Sans Symbols 2\\n"\n')
        # Never reach the real sudo from a test.
        self.executable("sudo", 'printf "%s\\n" "$*" >> "$HOME/sudo.log"\n')

    def executable(self, name, script):
        path = self.tools / name
        path.write_text("#!/bin/sh\n" + script, encoding="utf-8")
        path.chmod(0o700)

    def window(self, answers):
        self.executable("quickshell", (
            '[ "$1" = --version ] && exit 0\n'
            'case "$*" in *installer.qml*) ;; *) exit 1 ;; esac\n'
            'directory=$SWAYSHELL_INSTALLER_DIR\n'
            f"printf '%s' '{json.dumps(answers)}' > \"$directory/answers.json\"\n"
            ': > "$directory/ready"\n'
            'i=0\n'
            'while [ "$i" -lt 600 ] && [ -d "$directory" ]; do\n'
            '  if grep -Eq \'"phase": ?"done"\' "$directory/state.json"; then\n'
            '    cp "$directory/state.json" "$HOME/final-state.json"; : > "$directory/seen"; exit 0\n'
            '  fi\n'
            '  sleep 0.1; i=$((i + 1))\n'
            'done\n'
        ))

    def install_in_terminal(self, keys=b""):
        master, terminal = pty.openpty()
        self.addCleanup(os.close, master)
        process = subprocess.Popen(  # noqa: S603 - local installer with fake tools
            [str(ROOT / "scripts/install.sh")], stdin=terminal, stdout=terminal, stderr=terminal,
            env=self.env, start_new_session=True,
        )
        os.close(terminal)
        os.write(master, keys)
        output = bytearray()
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if select.select([master], [], [], 0.1)[0]:
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                output += chunk
            elif process.poll() is not None:
                break
        try:
            process.wait(timeout=10)
        finally:
            process.kill()
        return process.returncode, output.decode("utf-8", "replace")

    def test_without_wayland_the_install_stays_in_text_mode(self):
        self.window({"action": "cancel"})
        code, output = self.install_in_terminal(b"n\n" * 4)
        self.assertEqual(code, 0, output)
        self.assertEqual(list(self.runtime.iterdir()), [])
        sudo_log = self.home / "sudo.log"
        self.assertNotIn("-v", sudo_log.read_text().splitlines() if sudo_log.exists() else [])
        self.assertFalse((self.home / "state/swayshell/install.log").exists())

    def test_cancel_in_the_window_changes_nothing(self):
        self.env["WAYLAND_DISPLAY"] = "wayland-test"
        self.window({"action": "cancel"})
        code, output = self.install_in_terminal()
        self.assertEqual(code, 1, output)
        self.assertIn("Instalación cancelada", output)
        # Nothing is missing, so no password is asked for.
        self.assertFalse((self.home / "sudo.log").exists())
        self.assertFalse((self.config / "swayshell").exists())
        self.assertEqual(list(self.runtime.iterdir()), [])

    def test_window_answers_drive_the_install(self):
        self.env["WAYLAND_DISPLAY"] = "wayland-test"
        self.window({"action": "install", "lang": "en", "optional": [], "ttyLogin": False})
        code, output = self.install_in_terminal()
        self.assertEqual(code, 0, output)
        state = json.loads((self.home / "final-state.json").read_text(encoding="utf-8"))
        self.assertEqual((state["phase"], state["percent"]), ("done", 100))
        self.assertEqual(json.loads((self.config / "swayshell/config.json").read_text())["lang"], "en")
        log = self.home / "state/swayshell/install.log"
        self.assertEqual(stat.S_IMODE(log.stat().st_mode), 0o600)
        self.assertEqual(list(self.runtime.iterdir()), [])


@unittest.skipUnless(shutil.which("quickshell"), "quickshell is not installed")
class InstallerWindowProbe(unittest.TestCase):
    def test_preview_walks_through_the_steps_without_qml_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            env = {
                **os.environ, "QT_QPA_PLATFORM": "offscreen", "XDG_RUNTIME_DIR": directory,
                "XDG_CONFIG_HOME": str(Path(directory) / "config"), "SWAYSHELL_INSTALLER_AUTO": "1",
            }
            for key in ("WAYLAND_DISPLAY", "SWAYSOCK"):
                env.pop(key, None)
            result = subprocess.run(  # noqa: S603 - bundled command under test
                [str(ROOT / "bin/swayshellctl"), "installer-preview"],
                env=env, capture_output=True, text=True, check=False, timeout=30,
            )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        self.assertIn("INSTALLER questions ", output)
        self.assertIn("INSTALLER done 100 en Done ", output)
        for problem in ("WARN scene", "ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
            self.assertNotIn(problem, output)


if __name__ == "__main__":
    unittest.main()
