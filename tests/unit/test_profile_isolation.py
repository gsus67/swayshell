"""No test run may reach the profile of whoever runs the tests (inherited HOME and XDG_* variables).

Two layers, and both are checked here. The `tests` package (#318) gives the run its own XDG_DATA_HOME,
XDG_STATE_HOME, XDG_CACHE_HOME and XDG_CONFIG_HOME, so that a program a test starts (flatpak creates
`flatpak/repo`, the QML test runner `qmlcache`, the input method settings) writes in a throwaway directory; it
guarantees nothing more: HOME, XDG_RUNTIME_DIR and the data and configuration directories of mise stay as the
caller has them. `tests.unit` (#258) then moves the whole run to a throwaway HOME with no XDG_* variable
inherited, so the XDG directories default to folders inside it.
"""
import ast
import contextlib
import io
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import unittest
import warnings
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit.profile_env import (
    MISE_DIRECTORIES,
    PROFILE_MARKER,
    PROFILE_PREFIX,
    SESSION_VARIABLES,
    isolated_environment,
    open_up_inside,
    remove_profile,
)

# isort: split
import tests
from tests.unit import test_exe_handler, test_install, test_installer
from tests.unit.probe_process import (
    STOP_SIGNALS,
    popen_in_group,
    read_line,
    run_in_group,
)

# The two ways a module puts the repository on sys.path, needed when its file is run or discovered alone.
ROOT_ON_PATH = ("sys.path.insert(0, str(ROOT))", "sys.path.insert(0, str(Path(__file__).resolve().parents[2]))")


def is_text(node):
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def is_repository_path(node, paths):
    """The repository, a name already bound to a path in it, or one of those `/` a literal."""
    if isinstance(node, ast.Name):
        return node.id in paths
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        return is_repository_path(node.left, paths) and is_text(node.right)
    return ast.unparse(node) == "Path(__file__).resolve().parents[2]"


def is_program_lookup(node):
    """`shutil.which("name")`, or several of them joined by `or`."""
    if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
        return all(map(is_program_lookup, node.values))
    return (isinstance(node, ast.Call) and ast.unparse(node.func) == "shutil.which"
            and len(node.args) == 1 and is_text(node.args[0]) and not node.keywords)


def is_path_insert(node, paths):
    """`sys.path.insert(0, str(<path in the repository>))`."""
    if not (isinstance(node, ast.Call) and ast.unparse(node.func) == "sys.path.insert"
            and len(node.args) == 2 and ast.unparse(node.args[0]) == "0" and not node.keywords):
        return False
    folder = node.args[1]
    return (isinstance(folder, ast.Call) and ast.unparse(folder.func) == "str" and len(folder.args) == 1
            and not folder.keywords and is_repository_path(folder.args[0], paths))


def imports_the_profile_first(source):
    """Whether nothing but what a module needs to find the repository runs before the profile is replaced.

    That is: the docstring, imports of the standard library, one name at a time bound to a literal text, a path
    in the repository or a program lookup, and putting a path of the repository on sys.path.
    """
    root_on_path = False
    paths = set()
    for node in ast.parse(source).body:
        if isinstance(node, ast.ImportFrom) and (node.module == "tests.unit.profile_env" or (
                node.module == "tests.unit" and any(alias.name == "profile_env" for alias in node.names))):
            return root_on_path
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [node.module or ""] if isinstance(node, ast.ImportFrom) else [alias.name for alias in node.names]
            if any(name.partition(".")[0] not in sys.stdlib_module_names for name in names):
                return False
        elif isinstance(node, ast.Expr):
            if not (is_text(node.value) or is_path_insert(node.value, paths)):
                return False
            root_on_path = root_on_path or ast.unparse(node) in ROOT_ON_PATH
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if is_repository_path(node.value, paths):
                paths.add(name)
            elif is_text(node.value) or is_program_lookup(node.value):
                paths.discard(name)
            else:
                return False
        else:
            return False
    return False


# Spelled out here on purpose, not taken from SESSION_VARIABLES: dropping one of them there must fail the test.
SESSION_CHANNELS = ("PULSE_SERVER", "PULSE_COOKIE", "PIPEWIRE_REMOTE", "PIPEWIRE_RUNTIME_DIR", "SSH_AUTH_SOCK",
                    "SSH_AGENT_PID", "GNUPGHOME", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "PYTHONUSERBASE",
                    "NOTIFY_SOCKET", "XAUTHORITY", "GDK_BACKEND", "GTK_THEME")
# Includes a variable nobody lists by name: every XDG_* must go.
INHERITED = ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR",
             "XDG_CONFIG_DIRS", "XDG_DATA_DIRS", "XDG_SOMETHING_NEW", *SESSION_VARIABLES, *SESSION_CHANNELS)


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
        self.assertEqual(leaked, {}, f"{type(case).__name__} passes the inherited profile on")
        return case

    def assert_untouched(self):
        self.assertEqual(sorted(str(path.relative_to(self.canary)) for path in self.canary.rglob("*")), [])

    def test_importing_the_test_package_drops_the_inherited_profile(self):
        # A fresh interpreter, as a test run is: tests/unit/__init__.py must move it elsewhere.
        result = subprocess.run(
            [sys.executable, "-c", "import json, os, tests.unit; print(json.dumps(dict(os.environ)))"],
            cwd=ROOT, env=dict(os.environ), capture_output=True, text=True, check=True, timeout=30)
        environment = json.loads(result.stdout)
        self.assertEqual(self.inherited(environment), {})
        self.assert_untouched()

    def test_the_import_order_check_accepts_only_what_modules_need_before_the_profile(self):
        root = "ROOT = Path(__file__).resolve().parents[2]\n"
        insert = "sys.path.insert(0, str(ROOT))\n"
        profile = "from tests.unit import profile_env\n"
        for before in (
            "",
            '"""Docstring."""\nimport os\nfrom pathlib import Path\n',
            'PAGE = ROOT / "shell" / "page.qml"\nOTHER = PAGE / "more"\n',
            'QS = shutil.which("quickshell")\n',
            'QS = shutil.which("quickshell") or shutil.which("qs")\n',
            'ORIGIN = "https://example.invalid/repository.git"\n',
            'sys.path.insert(0, str(ROOT / "lib"))\n',
            'sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lib"))\n',
            'MODULE = ROOT / "shell"\nsys.path.insert(0, str(MODULE))\n',
        ):
            with self.subTest(accepted=before):
                self.assertTrue(imports_the_profile_first(root + before + insert + profile))
        for before in (
            "H = Path.home()\n",
            "E = dict(os.environ)\n",
            'R = subprocess.run(["true"])\n',
            "ROOT = Path.home()\n",
            'H = os.environ["HOME"]\n',
            'H = Path("~").expanduser()\n',
            "H: Path = Path.home()\n",
            'H = ROOT / os.environ["HOME"]\n',
            'H = Path.home() / "file"\n',
            'ROOT.joinpath("file").write_text("x")\n',
            "QS = shutil.which(os.environ['SHELL'])\n",
            'QS = shutil.which("quickshell", path=os.environ["HOME"])\n',
            'QS = shutil.which("quickshell") or Path.home()\n',
            'A = B = shutil.which("quickshell")\n',
            "sys.path.insert(0, str(Path.home()))\n",
            "sys.path.insert(0, os.getcwd())\n",
            'ROOT = "elsewhere"\nsys.path.insert(0, str(ROOT))\n',
            "from tests.unit import test_install\n",
            "with open(os.devnull) as sink:\n    pass\n",
            "def early():\n    pass\n",
        ):
            with self.subTest(rejected=before):
                self.assertFalse(imports_the_profile_first(root + before + insert + profile))
        with self.subTest("the repository is not on sys.path"):
            self.assertFalse(imports_the_profile_first(root + profile))

    def test_a_child_of_an_isolated_run_reuses_its_profile(self):
        # A killed child cannot clean up, so it must not create a profile of its own.
        code = "import json, os, tests.unit; print(json.dumps(dict(os.environ)))"

        def child(environment):
            result = subprocess.run(  # noqa: S603 - this interpreter, fixed code
                [sys.executable, "-c", code],
                cwd=ROOT, env=environment, capture_output=True, text=True, check=True, timeout=30)
            return json.loads(result.stdout)

        scratch = self.enterContext(tempfile.TemporaryDirectory())
        base = {**os.environ, "TMPDIR": scratch}
        base.pop(PROFILE_MARKER, None)
        base["HOME"] = str(self.canary / "HOME")
        # The first run makes a profile and removes it on exit; keep it, as a run still going would.
        with tempfile.TemporaryDirectory(prefix=PROFILE_PREFIX) as running:
            isolated = {**base, "HOME": running, PROFILE_MARKER: running}
            reused = child(isolated)
            self.assertEqual(reused["HOME"], running)
            self.assertTrue(Path(running).is_dir(), "a child removed the profile of its parent")
            # Reusing the folder does not mean trusting the variables: they are cleaned again.
            self.assertEqual(self.inherited(child({**isolated, "XDG_DATA_HOME": str(self.canary / "data")})), {})
            # HOME moved since (a test with its own profile, or the canary here): a new one.
            self.assertNotEqual(child({**isolated, "HOME": base["HOME"]})["HOME"], running)
        # Only a throwaway folder that still exists is reused, never whatever the marker names.
        for name, stale in (("not a throwaway profile", str(self.canary)),
                            ("removed", str(self.canary / f"{PROFILE_PREFIX}gone"))):
            with self.subTest(name):
                self.assertNotEqual(child({**base, "HOME": stale, PROFILE_MARKER: stale})["HOME"], stale)
        self.assertEqual(os.listdir(scratch), [])
        self.assert_untouched()

    def test_a_run_does_not_inherit_the_language_of_the_caller(self):
        # With no `lang` in config.json the programs use the language of the system (#397): an inherited
        # en_US would turn the Spanish messages the tests expect into English.
        code = ("import json, os, sys, tests.unit; sys.path.insert(0, 'lib'); "
                "from swayshell.i18n import system_language; "
                "print(json.dumps({**{name: os.environ.get(name) for name in "
                "('LANG', 'LC_ALL', 'LC_MESSAGES', 'LANGUAGE')}, 'language': system_language()}))")

        def child(environment):
            result = subprocess.run(  # noqa: S603 - this interpreter, fixed code
                [sys.executable, "-c", code],
                cwd=ROOT, env=environment, capture_output=True, text=True, check=True, timeout=30)
            return json.loads(result.stdout)

        scratch = self.enterContext(tempfile.TemporaryDirectory())
        english = {"LANG": "en_US.UTF-8", "LC_ALL": "en_US.UTF-8", "LC_MESSAGES": "en_GB.UTF-8", "LANGUAGE": "en"}
        base = {**os.environ, "TMPDIR": scratch, "HOME": str(self.canary / "HOME"), **english}
        base.pop(PROFILE_MARKER, None)
        self.assertEqual(child(base), {"LANG": "C.UTF-8", "LC_ALL": None, "LC_MESSAGES": None, "LANGUAGE": None,
                                       "language": "es"})
        # A child of the run keeps what its test chose for it.
        with tempfile.TemporaryDirectory(prefix=PROFILE_PREFIX) as running:
            kept = child({**base, "HOME": running, PROFILE_MARKER: running})
            self.assertEqual({name: kept[name] for name in english}, english)
            self.assertEqual(kept["language"], "en")
        self.assertEqual(os.listdir(scratch), [])
        self.assert_untouched()

    def test_a_run_ended_by_a_termination_signal_removes_its_profile(self):
        # The default action of SIGTERM, SIGHUP and SIGQUIT skips atexit: a timeout would leave the profile in
        # TMPDIR. PR_SET_DUMPABLE off: dying from SIGQUIT must not leave a core dump behind.
        code = ("import ctypes, os, signal; ctypes.CDLL(None).prctl(4, ctypes.c_ulong(0)); "
                "signal.signal(signal.SIGHUP, signal.SIG_DFL); signal.signal(signal.SIGQUIT, signal.SIG_DFL); "
                "import tests.unit; "
                "print(os.environ['HOME'], flush=True); signal.pause()")
        scratch = self.enterContext(tempfile.TemporaryDirectory())
        environment = {**os.environ, "TMPDIR": scratch}
        environment.pop(PROFILE_MARKER, None)
        for number in (signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT):
            with self.subTest(signal=number.name):
                with popen_in_group([sys.executable, "-c", code], cwd=ROOT, env=environment,
                                    stdout=subprocess.PIPE) as run:
                    home = read_line(run.stdout, timeout=30).decode().strip()
                    self.assertEqual(Path(home).parent, Path(scratch))
                    self.assertTrue(Path(home).name.startswith(PROFILE_PREFIX))
                    self.assertTrue(Path(home).is_dir())
                    (Path(home) / "left-by-a-test").write_text("x", encoding="utf-8")
                    run.send_signal(number)
                    self.assertEqual(run.wait(timeout=30), -number)
                self.assertEqual(os.listdir(scratch), [])
        self.assert_untouched()

    def test_a_run_that_ends_normally_removes_its_profile(self):
        scratch = self.enterContext(tempfile.TemporaryDirectory())
        result = subprocess.run(
            [sys.executable, "-c", "import tests.unit"], cwd=ROOT, env={**os.environ, "TMPDIR": scratch},
            capture_output=True, text=True, check=True, timeout=30)
        self.assertEqual(result.stderr, "")
        self.assertEqual(os.listdir(scratch), [])

    def test_a_forked_child_does_not_remove_the_profile_of_its_parent(self):
        # A child made with fork inherits the exit hook and the signal handlers of the run: when it ends (or is
        # stopped) the profile its parent still uses must stay, and only the parent removes it.
        code = ("import json, os, signal, sys, tests.unit\n"
                "home = os.environ['HOME']\n"
                "pid = os.fork()\n"
                "if pid == 0:\n"
                "    if sys.argv[1] == 'signal':\n"
                "        os.kill(os.getpid(), signal.SIGTERM)\n"
                "        signal.pause()\n"
                "    sys.exit(0)\n"
                "status = os.waitpid(pid, 0)[1]\n"
                "print('forked:' + json.dumps({'home': home, 'kept': os.path.isdir(home), 'status': status}))\n")
        for how, expected in (("exit", 0), ("signal", signal.SIGTERM)):
            with self.subTest(child_ends_by=how), tempfile.TemporaryDirectory() as scratch:
                environment = {**os.environ, "TMPDIR": scratch}
                environment.pop(PROFILE_MARKER, None)
                result = subprocess.run(  # noqa: S603 - this interpreter, fixed code
                    [sys.executable, "-c", code, how], cwd=ROOT, env=environment, capture_output=True, text=True,
                    check=True, timeout=30)
                line, = (line for line in result.stdout.splitlines() if line.startswith("forked:"))
                printed = json.loads(line.removeprefix("forked:"))
                self.assertEqual(Path(printed["home"]).parent, Path(scratch))
                self.assertEqual(printed["status"], expected)  # the child did end that way
                self.assertTrue(printed["kept"], "a forked child removed the profile of its parent")
                self.assertEqual(os.listdir(scratch), [])  # and the parent removed it on exit
        self.assert_untouched()

    def test_removing_a_profile_opens_up_what_a_test_made_unwritable(self):
        home = Path(tempfile.mkdtemp(prefix=PROFILE_PREFIX))
        self.addCleanup(shutil.rmtree, home, True)
        locked = home / "locked"
        locked.mkdir()
        (locked / "file").write_text("x", encoding="utf-8")
        locked.chmod(0o500)
        with contextlib.redirect_stderr(io.StringIO()) as report:
            remove_profile(home)
        self.assertEqual(report.getvalue(), "")
        self.assertFalse(home.exists())

    def test_removing_a_profile_opens_up_folders_locked_one_inside_another(self):
        # An unreadable folder hides the next one: each pass can only reach one level deeper.
        home = Path(tempfile.mkdtemp(prefix=PROFILE_PREFIX))
        self.addCleanup(shutil.rmtree, home, True)
        folders = [home / "a"]
        for name in "bcdefg":
            folders.append(folders[-1] / name)
        folders[-1].mkdir(parents=True)
        (folders[-1] / "file").write_text("x", encoding="utf-8")
        for folder in reversed(folders):
            folder.chmod(0o000)
        with contextlib.redirect_stderr(io.StringIO()) as report:
            remove_profile(home)
        self.assertEqual(report.getvalue(), "")
        self.assertFalse(home.exists())

    def test_removing_a_profile_never_changes_what_a_link_inside_it_points_to(self):
        outside = Path(self.enterContext(tempfile.TemporaryDirectory()))
        target = outside / "file"
        target.write_text("x", encoding="utf-8")
        target.chmod(0o600)
        folder = outside / "folder"
        folder.mkdir(mode=0o755)
        home = Path(tempfile.mkdtemp(prefix=PROFILE_PREFIX))
        self.addCleanup(shutil.rmtree, home, True)
        locked = home / "locked"
        locked.mkdir()
        (locked / "link").symlink_to(target)
        (locked / "folder-link").symlink_to(folder)
        locked.chmod(0o500)
        with contextlib.redirect_stderr(io.StringIO()):
            remove_profile(home)
        self.assertFalse(home.exists())
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o755)

    def test_removing_a_profile_never_changes_the_folder_that_holds_it(self):
        parent = Path(self.enterContext(tempfile.TemporaryDirectory()))
        parent.chmod(0o755)
        home = parent / (PROFILE_PREFIX + "locked")
        home.mkdir()
        (home / "file").write_text("x", encoding="utf-8")
        home.chmod(0o000)
        with contextlib.redirect_stderr(io.StringIO()):
            remove_profile(home)
        self.assertFalse(home.exists())
        self.assertEqual(stat.S_IMODE(parent.stat().st_mode), 0o755)

    def test_a_link_to_a_folder_outside_is_not_opened_up_even_when_it_is_the_failing_path(self):
        outside = Path(self.enterContext(tempfile.TemporaryDirectory()))
        outside.chmod(0o500)
        self.addCleanup(outside.chmod, 0o700)
        home = Path(tempfile.mkdtemp(prefix=PROFILE_PREFIX))
        self.addCleanup(shutil.rmtree, home, True)
        (home / "link").symlink_to(outside)
        open_up_inside(home, str(home / "link"))
        self.assertEqual(stat.S_IMODE(outside.stat().st_mode), 0o500)

    def test_a_profile_that_cannot_be_removed_is_reported_not_hidden(self):
        home = Path(tempfile.mkdtemp(prefix=PROFILE_PREFIX))
        self.addCleanup(shutil.rmtree, home, True)
        (home / "file").write_text("x", encoding="utf-8")
        with patch("os.unlink", side_effect=PermissionError("denied")), \
                contextlib.redirect_stderr(io.StringIO()) as report:
            remove_profile(home)
        self.assertIn(str(home / "file"), report.getvalue())
        self.assertIn("denied", report.getvalue())

    def test_the_profile_is_removed_and_reported_on_python_3_11_too(self):
        # shutil.rmtree(onexc=) exists from 3.12 and the documented minimum is 3.11, which has onerror= only.
        home = Path(tempfile.mkdtemp(prefix=PROFILE_PREFIX))
        self.addCleanup(shutil.rmtree, home, True)
        locked = home / "locked"
        locked.mkdir()
        (locked / "file").write_text("x", encoding="utf-8")
        locked.chmod(0o500)
        with patch("tests.unit.profile_env.sys.version_info", (3, 11, 0)), warnings.catch_warnings(), \
                contextlib.redirect_stderr(io.StringIO()) as report:
            warnings.simplefilter("ignore", DeprecationWarning)
            remove_profile(home)
        self.assertEqual(report.getvalue(), "")
        self.assertFalse(home.exists())
        home.mkdir()
        (home / "file").write_text("x", encoding="utf-8")
        with patch("tests.unit.profile_env.sys.version_info", (3, 11, 0)), warnings.catch_warnings(), \
                patch("os.unlink", side_effect=PermissionError("denied")), \
                contextlib.redirect_stderr(io.StringIO()) as report:
            warnings.simplefilter("ignore", DeprecationWarning)
            remove_profile(home)
        self.assertIn(str(home / "file"), report.getvalue())
        self.assertIn("denied", report.getvalue())

    def test_the_runtime_folder_is_created_only_when_nobody_brings_one(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as own:
            brought = isolated_environment(home, own)
            self.assertEqual(brought["XDG_RUNTIME_DIR"], own)
            self.assertEqual(os.listdir(home), [])
            default = isolated_environment(home)
            self.assertEqual(default["XDG_RUNTIME_DIR"], str(Path(home) / "xdg-runtime"))
            self.assertEqual(stat.S_IMODE((Path(home) / "xdg-runtime").stat().st_mode), 0o700)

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
        # In CI the workflow installs them, so missing ones are a failure there, never a skipped check.
        exe_handler = test_exe_handler.exe_handler
        tools = (exe_handler.XDG_MIME, exe_handler.UPDATE_DATABASE, exe_handler.UPDATE_MIME)
        missing = [tool for tool in tools if not Path(tool).is_file()]
        if missing and os.environ.get("GITHUB_ACTIONS") == "true":
            self.fail(f"The workflow must install {', '.join(missing)}: the launcher is not checked without them")
        if missing:
            self.skipTest("xdg-utils, desktop-file-utils or shared-mime-info is not installed: nothing to register")
        # Whatever XDG_DATA_HOME the caller had, the data home of the profile is the default one inside HOME.
        data = case.home / ".local/share"
        for name in ("applications/swayshell-run-exe.desktop", "thumbnailers/swayshell-exe.thumbnailer"):
            self.assertTrue((data / name).is_file(), name)
        # The launcher runs the code under test in place: no copy of the script is made (earlier versions did).
        launcher = (data / "applications/swayshell-run-exe.desktop").read_text(encoding="utf-8")
        self.assertIn(str(ROOT / "shell/modules/startmenu/exe_handler.py"), launcher)
        self.assertFalse((data / "swayshell/swayshell-run-exe.sh").exists())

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
            # What the probe asserts: scale 100 asks for 720x520, which fits the 1920x1080 screen minus 32.
            output = "INSTALLER questions \nINSTALLER window 100 720x520 1920x1080\nINSTALLER done 100 en Done \n"
            return subprocess.CompletedProcess(args, 0, output, "")

        self.enterContext(patch.object(test_installer, "run_in_group", record))
        test_installer.InstallerWindowProbe(
            "test_preview_walks_through_the_steps_without_qml_errors"
        ).test_preview_walks_through_the_steps_without_qml_errors()
        inherited = {name: seen[name] for name, value in session.items() if seen.get(name) == value}
        self.assertEqual(inherited, {})
        self.assertEqual((seen["QT_QPA_PLATFORM"], seen["QT_QPA_PLATFORMTHEME"]), ("offscreen", "generic"))
        # CI needs it to read what the QML probes print.
        self.assertEqual(seen["QT_LOGGING_RULES"], "qml.debug=true")


MODULE = ROOT / "shell/modules/startmenu"


def documented_commands(text):
    """The `unittest discover` commands of a guide, also those a backslash splits over several lines."""
    joined = re.sub(r"[ \t]*\\[ \t]*\n\s*", " ", text)
    return [match.group().rstrip() for match in re.finditer(r"unittest discover\b[^`\n]*", joined)]


# A unittest run that imports the tests, with the signal handlers the caller would have, over a module whose
# first test waits and whose second one leaves a mark if the run goes on.
RUN = """
import ctypes
import signal
import sys
import unittest

# PR_SET_DUMPABLE off: dying from SIGQUIT must not leave a core dump behind.
if ctypes.CDLL(None).prctl(4, ctypes.c_ulong(0)):
    sys.exit("prctl failed")
signal.signal(getattr(signal, sys.argv[2]), signal.SIG_DFL)
sys.path.insert(0, sys.argv[1])
import tests

sys.path.insert(0, sys.argv[3])
unittest.main(module="waiting_tests", argv=["unittest"])
"""

WAITING_TESTS = """
import os
import time
import unittest
from pathlib import Path


class Waiting(unittest.TestCase):
    def test_a_waits_to_be_stopped(self):
        print(os.environ["XDG_DATA_HOME"], flush=True)
        time.sleep(60)

    def test_b_runs_only_if_the_run_goes_on(self):
        Path(os.environ["RUN_CONTINUED"]).write_text("yes", encoding="utf-8")
"""

# A flatpak that writes where the real one does, whatever it is asked.
FAKE_FLATPAK = """#!/bin/sh
mkdir -p "$XDG_DATA_HOME/flatpak/repo" "$XDG_STATE_HOME/flatpak" \\
    "$XDG_CACHE_HOME/flatpak/system-cache" "$XDG_CONFIG_HOME/fcitx"
"""

# What the start menu does on every probe, run by a child that was started from someone else's profile.
CHILD = """
import json
import os
import runpy
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
import tests

sys.path.insert(0, sys.argv[2])
helper = runpy.run_path(str(Path(sys.argv[2]) / "maintenance.py"))
helper["flathub_scope"].__globals__["FLATPAK"] = sys.argv[3]  # run_path returns a copy of the globals
helper["flathub_scope"]()
helper["flatpak_catalog"](False)
helper["tool_removal"]("localsend", "--user")
variables = ("XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME")
print("isolation:" + json.dumps({
    "directories": {name: os.environ[name] for name in variables},
    "written": {name: any(Path(os.environ[name]).iterdir()) for name in variables},
}))
"""


class PackageXdgDirectoriesTests(unittest.TestCase):
    """The two layers of isolation: this run has both, and the `tests` package (#318) is also run alone.

    The first test looks at this very run, which imported `tests.unit` and so has the throwaway HOME of the
    second layer. Three more (the caller's profile, mise, the stop signals) start a program that imports only
    `tests` and see what that package alone gives it: the four XDG directories in a throwaway directory, and
    nothing more. The rest work in this process: they call `tests.remove_profile`, read the guides for the
    documented commands, or compare the constants of the two layers.
    """

    def test_this_run_does_not_use_the_profile_it_was_started_from(self):
        # This run imported tests.unit, which moved it to a throwaway HOME and dropped every XDG_* variable
        # (the package's directories included): the XDG directories default to folders inside that profile.
        home = Path(os.environ["HOME"])
        self.assertTrue(home.name.startswith(PROFILE_PREFIX), home)
        self.assertTrue(home.is_relative_to(Path(tempfile.gettempdir())), home)
        self.assertEqual(os.environ.get(PROFILE_MARKER), str(home))
        for name, _subdirectory in tests.XDG_DIRECTORIES:
            with self.subTest(variable=name):
                self.assertNotIn(name, os.environ)

    def test_importing_the_tests_replaces_the_profile_of_the_caller(self):
        with tempfile.TemporaryDirectory() as directory:
            profile = Path(directory) / "profile"
            tools = Path(directory) / "tools"
            tools.mkdir()
            flatpak = tools / "flatpak"
            flatpak.write_text(FAKE_FLATPAK, encoding="utf-8")
            flatpak.chmod(0o700)
            environment = {**os.environ}
            for name, subdirectory in tests.XDG_DIRECTORIES:
                (profile / subdirectory).mkdir(parents=True)
                environment[name] = str(profile / subdirectory)
            result = run_in_group([sys.executable, "-c", CHILD, str(ROOT), str(MODULE), str(flatpak)],
                                  timeout=60, env=environment, cwd=directory)
            self.assertEqual(result.returncode, 0, result.stderr)
            line, = (line for line in result.stdout.splitlines() if line.startswith("isolation:"))
            printed = json.loads(line.removeprefix("isolation:"))
            root = Path(printed["directories"]["XDG_DATA_HOME"]).parent
            for name, subdirectory in tests.XDG_DIRECTORIES:
                with self.subTest(variable=name):
                    self.assertEqual(Path(printed["directories"][name]), root / subdirectory)
                    self.assertNotEqual(root / subdirectory, profile / subdirectory)
                    # The program ran and wrote, in the throwaway directory.
                    self.assertTrue(printed["written"][name])
            # Nothing was written in the profile the child was started with, and the throwaway one is gone.
            self.assertEqual(sorted(profile.rglob("*")), sorted(profile / name for _, name in tests.XDG_DIRECTORIES))
            self.assertFalse(root.exists())

    def test_mise_keeps_looking_in_the_profile_of_the_caller(self):
        # A run started through a mise shim finds its interpreter in the data directory of mise: moving
        # XDG_DATA_HOME must not take it away. What the caller already set for mise is not touched.
        code = ("import json, os, sys\nsys.path.insert(0, sys.argv[1])\nimport tests\n"
                "print('mise:' + json.dumps({n: os.environ.get(n) for n in ('MISE_DATA_DIR', 'MISE_CONFIG_DIR')}))")
        with tempfile.TemporaryDirectory() as directory:
            profile = Path(directory) / "profile"
            environment = {name: value for name, value in os.environ.items() if not name.startswith("MISE_")}
            environment.update({"XDG_DATA_HOME": str(profile / "data"), "XDG_CONFIG_HOME": str(profile / "config"),
                                "HOME": str(Path(directory) / "home")})
            for label, extra, expected in (
                    ("derived", {}, {"MISE_DATA_DIR": str(profile / "data/mise"),
                                     "MISE_CONFIG_DIR": str(profile / "config/mise")}),
                    ("relative", {"XDG_DATA_HOME": "relative", "XDG_CONFIG_HOME": ""},
                     {"MISE_DATA_DIR": str(Path(directory) / "home/.local/share/mise"),
                      "MISE_CONFIG_DIR": str(Path(directory) / "home/.config/mise")}),
                    ("preset", {"MISE_DATA_DIR": "/kept/data", "MISE_CONFIG_DIR": "/kept/config"},
                     {"MISE_DATA_DIR": "/kept/data", "MISE_CONFIG_DIR": "/kept/config"}),
            ):
                with self.subTest(case=label):
                    result = run_in_group([sys.executable, "-c", code, str(ROOT)], timeout=60,
                                          env={**environment, **extra}, cwd=directory)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    line, = (line for line in result.stdout.splitlines() if line.startswith("mise:"))
                    printed = json.loads(line.removeprefix("mise:"))
                    self.assertEqual(printed, expected)
                    # Neither one is inside the throwaway profile that replaced the XDG directories.
                    self.assertFalse(any("swayshell-tests-" in value for value in printed.values()))

    def test_a_signal_stops_the_run_and_removes_the_throwaway_profile(self):
        for name in (signal.Signals(number).name for number in tests.STOP_SIGNALS):
            with self.subTest(signal=name), tempfile.TemporaryDirectory() as directory:
                (Path(directory) / "waiting_tests.py").write_text(WAITING_TESTS, encoding="utf-8")
                mark = Path(directory) / "continued"
                with popen_in_group(
                        [sys.executable, "-c", RUN, str(ROOT), name, directory], stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL, cwd=directory, env={**os.environ, "RUN_CONTINUED": str(mark)},
                ) as child:
                    data = Path(read_line(child.stdout, timeout=30).decode().strip())
                    self.assertTrue(data.is_dir(), data)
                    child.send_signal(getattr(signal, name))
                    # It ends by the signal, not by an exception the running test takes for an error, and the
                    # next test does not run.
                    self.assertEqual(child.wait(timeout=30), -getattr(signal, name))
                    self.assertFalse(mark.exists())
                    self.assertFalse(data.parent.exists())

    def test_only_the_process_that_made_the_profile_removes_it(self):
        with tempfile.TemporaryDirectory() as directory:
            tests.remove_profile(directory, os.getpid() + 1)  # as a forked child that inherited the exit hook
            self.assertTrue(Path(directory).is_dir())
            tests.remove_profile(directory, os.getpid())
            self.assertFalse(Path(directory).exists())
            Path(directory).mkdir()  # for the context manager

    def test_a_command_split_over_several_lines_is_found(self):
        text = (
            "run:\n"
            "  python3 -m unittest \\\n"
            "    discover -s tests/unit \\\n"
            "    -p 'test_x.py'\n"
            "then `python3 -m unittest discover -t .` ok\n"
        )
        self.assertEqual(
            documented_commands(text),
            ["unittest discover -s tests/unit -p 'test_x.py'", "unittest discover -t ."],
        )

    def test_the_documented_commands_import_the_tests_package(self):
        # With `-t .` the discovery imports the modules as `tests.unit.<module>`, with both packages loaded before
        # any of them; every module also loads the isolation on its own, but the guides keep the one command.
        found = []
        guides = [
            *(ROOT / name for name in ("AGENTS.md", "CLAUDE.md", "CONTRIBUTING.md", "README.md")),
            *sorted((ROOT / "docs").rglob("*.md")),
            *sorted((ROOT / ".github").rglob("*.yml")),
        ]
        for guide in guides:
            found.extend((guide.name, text) for text in documented_commands(guide.read_text(encoding="utf-8")))
        self.assertTrue(found)
        for path, text in found:
            with self.subTest(path=path, command=text):
                self.assertRegex(text, r"-t \.(\s|$)")

    def test_the_stop_signals_are_the_ones_the_probes_end_their_groups_on(self):
        self.assertEqual(tests.STOP_SIGNALS, STOP_SIGNALS)
        self.assertIn(signal.SIGQUIT, tests.STOP_SIGNALS)


if __name__ == "__main__":
    unittest.main()
