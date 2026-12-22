"""No test run may reach the profile of whoever runs the tests (inherited HOME and XDG_* variables)."""
import ast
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
from tests.unit.profile_env import MISE_DIRECTORIES, SESSION_VARIABLES, isolated_environment  # noqa: E402
from tests.unit import test_install, test_installer  # noqa: E402

# The two ways a module puts the repository on sys.path, needed when its file is run or discovered alone.
ROOT_ON_PATH = ("sys.path.insert(0, str(ROOT))", "sys.path.insert(0, str(Path(__file__).resolve().parents[2]))")


def imports_the_profile_first(source):
    """Whether only the standard library, constants and sys.path run before the profile is replaced."""
    root_on_path = False
    for node in ast.parse(source).body:
        if isinstance(node, ast.ImportFrom) and (node.module == "tests.unit.profile_env" or (
                node.module == "tests.unit" and any(alias.name == "profile_env" for alias in node.names))):
            return root_on_path
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [node.module or ""] if isinstance(node, ast.ImportFrom) else [alias.name for alias in node.names]
            if any(name.partition(".")[0] not in sys.stdlib_module_names for name in names):
                return False
        elif isinstance(node, ast.Expr):
            text = ast.unparse(node)
            root_on_path = root_on_path or text in ROOT_ON_PATH
            docstring = isinstance(node.value, ast.Constant)
            if not docstring and not text.startswith("sys.path.insert("):
                return False
        elif not isinstance(node, ast.Assign) or "runpy." in ast.unparse(node):
            return False
    return False


# Includes a variable nobody lists by name: every XDG_* must go.
INHERITED = ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR",
             "XDG_CONFIG_DIRS", "XDG_DATA_DIRS", "XDG_SOMETHING_NEW", *SESSION_VARIABLES)


class ProfileIsolationTests(unittest.TestCase):
    def setUp(self):
        self.canary = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {name: str(self.canary / name) for name in INHERITED}))

    def inherited(self, environment):
        """What still leads to the canary profile; the folders of mise are meant to be kept."""
        kept = [name for name, _base, _default in MISE_DIRECTORIES]
        return {name: value for name, value in environment.items()
                if str(self.canary) in value and name not in kept}

    def prepared(self, case):
        """The fixture of a real installer test, set up as its own tests would get it."""
        case.setUp()
        self.addCleanup(case.doCleanups)
        leaked = self.inherited(case.env)
        self.assertEqual(leaked, {},f"{type(case).__name__} passes the inherited profile on")
        return case

    def assert_untouched(self):
        self.assertEqual(sorted(str(path.relative_to(self.canary)) for path in self.canary.rglob("*")), [])

    def test_importing_the_test_package_drops_the_inherited_profile(self):
        # A fresh interpreter, as a test run is: tests/unit/__init__.py must move it elsewhere.
        result = subprocess.run(  # noqa: S603 - this interpreter, fixed code
            [sys.executable, "-c", "import json, os, tests.unit; print(json.dumps(dict(os.environ)))"],
            cwd=ROOT, env=dict(os.environ), capture_output=True, text=True, check=True, timeout=30)
        environment = json.loads(result.stdout)
        self.assertEqual(self.inherited(environment), {})
        self.assert_untouched()

    def test_every_test_module_replaces_the_profile_before_running_project_code(self):
        # `discover -p X` and `python3 tests/unit/test_x.py` do not import tests/unit/__init__.py on their own.
        modules = sorted((ROOT / "tests/unit").rglob("test_*.py"))
        self.assertIn(Path(__file__).name, [path.name for path in modules])
        unprotected = [path.name for path in modules
                       if not imports_the_profile_first(path.read_text(encoding="utf-8"))]
        self.assertEqual(unprotected, [], "put ROOT on sys.path and import tests.unit.profile_env first")

    def test_a_module_loaded_on_its_own_drops_the_inherited_profile(self):
        # As both of those load it: tests/unit on sys.path instead of the repository.
        code = ("import os, runpy, sys; sys.path[0] = os.path.abspath('tests/unit'); "
                "runpy.run_path('tests/unit/test_wallpapers.py', run_name='probe'); print(os.environ['HOME'])")
        result = subprocess.run(  # noqa: S603 - this interpreter, fixed code
            [sys.executable, "-c", code],
            cwd=ROOT, env=dict(os.environ), capture_output=True, text=True, check=True, timeout=30)
        self.assertNotIn(str(self.canary), result.stdout)
        self.assert_untouched()

    def test_mise_keeps_its_folders_when_home_moves(self):
        profile = self.canary / "profile"
        xdg = {"XDG_DATA_HOME": str(self.canary / "data"), "XDG_CONFIG_HOME": str(self.canary / "config")}
        own = {"MISE_DATA_DIR": str(self.canary / "tools"), "MISE_CONFIG_DIR": str(self.canary / "settings")}
        for defined, expected in (
            ({}, (profile / ".local/share/mise", profile / ".config/mise")),
            (xdg, (self.canary / "data/mise", self.canary / "config/mise")),
            ({**xdg, **own}, (self.canary / "tools", self.canary / "settings")),
        ):
            expected = tuple(map(str, expected))
            with self.subTest(defined=sorted(defined)), tempfile.TemporaryDirectory() as home:
                with patch.dict(os.environ, {"HOME": str(profile), **defined}, clear=True):
                    first = isolated_environment(home)
                # isolate_profile() isolates again on top of the run: the folders must not move then.
                with patch.dict(os.environ, first, clear=True):
                    again = isolated_environment(home)
                for environment in (first, again):
                    self.assertEqual((environment["MISE_DATA_DIR"], environment["MISE_CONFIG_DIR"]), expected)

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
