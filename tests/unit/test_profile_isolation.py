"""No test run may reach the profile of whoever runs the tests (inherited HOME and XDG_* variables)."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import test_install, test_installer  # noqa: E402
from tests.unit.profile_env import SESSION_VARIABLES  # noqa: E402

# Includes a variable nobody lists by name: every XDG_* must go.
INHERITED = ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR",
             "XDG_CONFIG_DIRS", "XDG_DATA_DIRS", "XDG_SOMETHING_NEW", *SESSION_VARIABLES)


class ProfileIsolationTests(unittest.TestCase):
    def setUp(self):
        self.canary = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {name: str(self.canary / name) for name in INHERITED}))

    def prepared(self, case):
        """The fixture of a real installer test, set up as its own tests would get it."""
        case.setUp()
        self.addCleanup(case.doCleanups)
        leaked = {name: value for name, value in case.env.items() if str(self.canary) in value}
        self.assertEqual(leaked, {}, f"{type(case).__name__} passes the inherited profile on")
        return case

    def assert_untouched(self):
        self.assertEqual(sorted(str(path.relative_to(self.canary)) for path in self.canary.rglob("*")), [])

    def test_importing_the_test_package_drops_the_inherited_profile(self):
        # A fresh interpreter, as a test run is: tests/unit/__init__.py must move it elsewhere.
        result = subprocess.run(  # noqa: S603 - this interpreter, fixed code
            [sys.executable, "-c", "import json, os, tests.unit; print(json.dumps(dict(os.environ)))"],
            cwd=ROOT, env=dict(os.environ), capture_output=True, text=True, check=True, timeout=30)
        environment = json.loads(result.stdout)
        leaked = {name: value for name, value in environment.items() if str(self.canary) in value}
        self.assertEqual(leaked, {})
        self.assert_untouched()

    def test_installing_writes_the_launcher_and_thumbnailer_only_into_the_throwaway_profile(self):
        case = self.prepared(test_install.InstallTests())
        result = case.install("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_untouched()
        # The installer registers Proton only with the system's XDG tools; without them nothing is written.
        if not all(Path(tool).is_file() for tool in ("/usr/bin/xdg-mime", "/usr/bin/update-desktop-database")):
            self.skipTest("xdg-utils or desktop-file-utils is not installed: nothing to register")
        data = case.home / ".local/share"
        for name in ("applications/swayshell-run-exe.desktop", "swayshell/swayshell-run-exe.sh",
                     "thumbnailers/swayshell-exe.thumbnailer"):
            self.assertTrue((data / name).is_file(), name)

    def test_installer_window_fixture_does_not_inherit_the_profile(self):
        self.prepared(test_installer.InstallScriptWindowTests())
        self.assert_untouched()

    def test_installer_window_probe_does_not_inherit_the_theme_or_platform_of_the_session(self):
        # A Gtk theme of the session needs a display, which the run does not have: "cannot open display".
        session = {"QT_QPA_PLATFORM": "wayland;xcb", "QT_QPA_PLATFORMTHEME": "gtk3", "QT_STYLE_OVERRIDE": "gtk2",
                   "QT_QUICK_CONTROLS_STYLE": "session-style", "GTK_THEME": "session-theme",
                   "GDK_BACKEND": "wayland"}
        self.enterContext(patch.dict(os.environ, {**session, "QT_LOGGING_RULES": "qml.debug=true"}))
        seen = {}

        def record(args, env, timeout):
            seen.update(env)
            return subprocess.CompletedProcess(args, 0, "INSTALLER questions \nINSTALLER done 100 en Done \n", "")

        self.enterContext(patch.object(test_installer, "run_in_group", record))
        test_installer.InstallerWindowProbe(
            "test_preview_walks_through_the_steps_without_qml_errors"
        ).test_preview_walks_through_the_steps_without_qml_errors()
        inherited = {name: seen[name] for name, value in session.items() if seen.get(name) == value}
        self.assertEqual(inherited, {})
        self.assertEqual((seen["QT_QPA_PLATFORM"], seen["QT_QPA_PLATFORMTHEME"]), ("offscreen", "generic"))
        # CI needs it to read what the QML probes print.
        self.assertEqual(seen["QT_LOGGING_RULES"], "qml.debug=true")


if __name__ == "__main__":
    unittest.main()
