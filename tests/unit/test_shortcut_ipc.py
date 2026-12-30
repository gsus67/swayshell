"""The panel shortcuts send their IPC without starting Python; errors still come from swayshellctl."""

import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

SHORTCUTS = {
    "startmenu": ["toggleStartMenu"],
    "search": ["toggleSearch"],
    "task-view": ["toggleTaskView"],
    "files": ["open", "thispc"],
}


def bound_commands():
    """The command of every panel shortcut, as the base config and the installer's block write it."""
    spec = importlib.util.spec_from_file_location("sway_autostart", ROOT / "scripts/sway-autostart.py")
    autostart = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(autostart)
    lines = (ROOT / "config/sway-base.conf").read_text(encoding="utf-8").splitlines()
    lines += [line.decode() for line in (autostart.OPEN_FILES, autostart.OPEN_TASK_VIEW)]
    commands = {}
    for line in lines:
        _, separator, command = line.partition(" exec --no-startup-id ")
        if line.startswith("bindsym ") and separator and command.split()[-1] in SHORTCUTS:
            commands.setdefault(command.split()[-1], set()).add(command)
    return commands


class ShortcutIpcTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.tools = self.home / "tools"
        self.local = self.home / ".local/bin"
        for path in (self.tools, self.local):
            path.mkdir(parents=True)
        (self.local / "swayshell-keys").symlink_to(ROOT / "scripts/sway-keys.sh")
        (self.local / "swayshellctl").symlink_to(ROOT / "bin/swayshellctl")
        self.python_log = self.home / "python.log"
        self.calls = self.home / "ipc.log"
        self.executable("python3", f'printf "started\\n" >> "$HOME/python.log"\nexec "{sys.executable}" "$@"\n')
        self.quickshell('echo true\n')
        self.environment = {"HOME": str(self.home), "PATH": f"{self.tools}:/usr/bin:/bin", "LANG": "en_US.UTF-8"}

    def executable(self, name, body):
        path = self.tools / name
        path.write_text(f"#!/bin/sh\n{body}", encoding="utf-8")
        path.chmod(0o700)

    def quickshell(self, body):
        self.executable("quickshell", f'printf "%s\\n" "$*" >> "$HOME/ipc.log"\n{body}')

    def press(self, action, **environment):
        command, = bound_commands()[action]
        return subprocess.run(["/bin/sh", "-c", command], env={**self.environment, **environment},  # noqa: S603 - fixed shell, repository binding
                              capture_output=True, text=True, timeout=30, check=False)

    def ipc(self, arguments, shell=ROOT / "shell/shell.qml"):
        return f"ipc -p {shell} call swayshell {' '.join(arguments)}"

    def test_every_panel_shortcut_sends_its_ipc_without_python(self):
        for action, arguments in SHORTCUTS.items():
            with self.subTest(action=action):
                self.calls.unlink(missing_ok=True)
                result = self.press(action)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
                self.assertEqual(self.calls.read_text().splitlines(), [self.ipc(arguments)])
                self.assertFalse(self.python_log.exists())

    def test_installed_shell_path_selects_the_instance(self):
        for variable, config in (({}, self.home / ".config"), ({"XDG_CONFIG_HOME": str(self.home / "xdg")},
                                                             self.home / "xdg"),
                                 ({"XDG_CONFIG_HOME": "relative"}, self.home / ".config")):
            with self.subTest(variable=variable):
                app = config / "swayshell/app"
                app.parent.mkdir(parents=True, exist_ok=True)
                if not app.is_symlink():
                    app.symlink_to(ROOT)
                self.calls.unlink(missing_ok=True)
                self.assertEqual(self.press("startmenu", **variable).returncode, 0)
                self.assertEqual(self.calls.read_text().splitlines(),
                                 [self.ipc(["toggleStartMenu"], app / "shell/shell.qml")])

    def test_qs_is_used_when_there_is_no_quickshell(self):
        (self.tools / "quickshell").rename(self.tools / "qs")
        for name in ("readlink", "timeout", "env"):
            (self.tools / name).symlink_to(Path("/usr/bin") / name)
        self.assertEqual(self.press("startmenu", PATH=str(self.tools)).returncode, 0)
        self.assertEqual(self.calls.read_text().splitlines(), [self.ipc(["toggleStartMenu"])])

    def test_failed_ipc_reports_the_error_of_swayshellctl(self):
        self.quickshell("exit 1\n")
        for action in SHORTCUTS:
            with self.subTest(action=action):
                expected = subprocess.run([str(self.local / "swayshellctl"), action], env=self.environment,  # noqa: S603 - repository CLI, fixed actions
                                          capture_output=True, text=True, timeout=30, check=False)
                result = self.press(action)
                self.assertNotEqual(expected.returncode, 0)
                self.assertEqual((result.returncode, result.stderr), (expected.returncode, expected.stderr))

    def test_unavailable_task_view_reports_the_error_of_swayshellctl(self):
        self.quickshell("echo false\n")
        result = self.press("task-view")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Crystalshell", result.stderr)

    def test_hung_shell_is_not_toggled_a_second_time(self):
        self.quickshell("exec sleep 30\n")
        result = self.press("startmenu")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(result.stderr.strip())
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)

    def test_apply_at_service_start_creates_the_missing_keys_link(self):
        keys = self.local / "swayshell-keys"
        keys.unlink()
        subprocess.run([str(self.local / "swayshellctl"), "apply", "--if-missing"], env=self.environment,  # noqa: S603 - repository CLI, fixed arguments
                       capture_output=True, timeout=60, check=True)
        self.assertEqual(os.readlink(keys), str(ROOT / "scripts/sway-keys.sh"))

    def test_apply_never_replaces_a_file_or_links_for_another_copy(self):
        keys = self.local / "swayshell-keys"
        keys.unlink()
        keys.write_text("mine", encoding="utf-8")
        command = [str(ROOT / "bin/swayshellctl"), "apply", "--if-missing"]
        subprocess.run(command, env=self.environment, capture_output=True, timeout=60, check=True)  # noqa: S603 - repository CLI, fixed arguments
        self.assertEqual(keys.read_text(encoding="utf-8"), "mine")
        keys.unlink()
        (self.local / "swayshellctl").unlink()
        subprocess.run(command, env=self.environment, capture_output=True, timeout=60, check=True)  # noqa: S603 - repository CLI, fixed arguments
        self.assertFalse(os.path.lexists(keys))

    def test_apply_warns_when_the_keys_link_cannot_answer_and_replaces_nothing(self):
        app = self.home / ".config/swayshell/app"
        app.parent.mkdir(parents=True)
        app.symlink_to(ROOT)
        cli, keys = self.local / "swayshellctl", self.local / "swayshell-keys"
        other = self.home / "other"
        other.write_text("#!/bin/sh\n", encoding="utf-8")
        command = [str(ROOT / "bin/swayshellctl"), "apply", "--if-missing"]

        def apply():
            return subprocess.run(command, env=self.environment, capture_output=True, text=True,  # noqa: S603 - repository CLI, fixed arguments
                                  timeout=60, check=True).stderr

        self.assertNotIn(str(keys), apply())
        for name, target in (("broken", self.home / "gone"), ("another copy", other), ("plain file", None),
                             ("loop", keys)):
            with self.subTest(keys=name):
                keys.unlink()
                if target is None:
                    keys.write_text("mine", encoding="utf-8")
                else:
                    keys.symlink_to(target)
                self.assertIn(str(keys), apply())
                if target is None:
                    self.assertEqual(keys.read_text(encoding="utf-8"), "mine")
                else:
                    self.assertEqual(os.readlink(keys), str(target))
        keys.unlink()
        for name, target in (("another copy", other), ("broken", self.home / "gone"), ("missing", None)):
            with self.subTest(cli=name):
                cli.unlink(missing_ok=True)
                if target is not None:
                    cli.symlink_to(target)
                self.assertIn(str(keys), apply())
                self.assertFalse(os.path.lexists(keys))


if __name__ == "__main__":
    unittest.main()
