"""The XDG directories of the test run are not those of the profile of whoever runs it (#318).

A program a test starts (flatpak creates `flatpak/repo`, the QML test runner `qmlcache`, the input method
settings) writes in the XDG directories. Importing the `tests` package gives the run its own XDG_DATA_HOME,
XDG_STATE_HOME, XDG_CACHE_HOME and XDG_CONFIG_HOME, and the commands that document how to run the suite
import it. Nothing more is guaranteed: HOME, XDG_RUNTIME_DIR, and the data and configuration directories of mise
stay as the caller has them.
"""

import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import tests
from tests.unit.probe_process import (
    STOP_SIGNALS,
    popen_in_group,
    read_line,
    run_in_group,
)

ROOT = Path(__file__).resolve().parents[2]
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


class ProfileIsolationTests(unittest.TestCase):
    def test_this_run_does_not_use_the_profile_it_was_started_from(self):
        root = Path(os.environ.get("XDG_DATA_HOME", "")).parent
        self.assertTrue(root.name.startswith("swayshell-tests-"), root)
        self.assertTrue(root.is_relative_to(Path(tempfile.gettempdir())), root)
        for name, subdirectory in tests.XDG_DIRECTORIES:
            with self.subTest(variable=name):
                directory = Path(os.environ.get(name, ""))
                self.assertEqual(directory, root / subdirectory)
                self.assertTrue(directory.is_dir())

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
        # Without `-t .` the discovery is not guaranteed to import `tests` (nor is `python3 tests/unit/x.py`,
        # which runs the file as a script), and the run would use the XDG directories of the caller.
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
