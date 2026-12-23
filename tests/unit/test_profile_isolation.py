"""The test run does not write in the profile of whoever runs it (#318).

Some tests of the start menu reach a real program (flatpak) that creates `flatpak/repo` in XDG_DATA_HOME.
Importing the `tests` package gives the run its own XDG_DATA_HOME and XDG_STATE_HOME.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

import tests
from tests.unit.probe_process import run_in_group

ROOT = Path(__file__).resolve().parents[2]

# What a user's own profile looks like to the child: it must be left exactly as it was.
CHILD = """
import os
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
import tests

for variable in ("XDG_DATA_HOME", "XDG_STATE_HOME"):
    directory = Path(os.environ[variable])
    (directory / "flatpak" / "repo").mkdir(parents=True)
    print(variable, directory)
print("root", tests.ISOLATED_PROFILE)
"""


class ProfileIsolationTests(unittest.TestCase):
    def test_this_run_does_not_use_the_profile_it_was_started_from(self):
        root = tests.ISOLATED_PROFILE
        for variable, name in (("XDG_DATA_HOME", "data"), ("XDG_STATE_HOME", "state")):
            with self.subTest(variable):
                directory = Path(os.environ[variable])
                self.assertEqual(directory, root / name)
                self.assertTrue(directory.is_dir())
                self.assertTrue(root.is_relative_to(Path(tempfile.gettempdir())))
                for default in (Path.home() / ".local/share", Path.home() / ".local/state"):
                    self.assertNotEqual(directory, default)
                    self.assertFalse(directory.is_relative_to(default))

    def test_importing_the_tests_replaces_the_profile_of_the_caller(self):
        with tempfile.TemporaryDirectory() as directory:
            profile = Path(directory)
            environment = {**os.environ, "XDG_DATA_HOME": str(profile / "data"),
                           "XDG_STATE_HOME": str(profile / "state")}
            for name in ("data", "state"):
                (profile / name).mkdir()
            result = run_in_group([sys.executable, "-c", CHILD, str(ROOT)], timeout=60, env=environment,
                                  cwd=directory)
            self.assertEqual(result.returncode, 0, result.stderr)
            printed = dict(line.split(" ", 1) for line in result.stdout.splitlines())
            root = Path(printed["root"])
            self.assertEqual(Path(printed["XDG_DATA_HOME"]), root / "data")
            self.assertEqual(Path(printed["XDG_STATE_HOME"]), root / "state")
            # Nothing was written in the profile the child was started with, and the throwaway one is gone.
            self.assertEqual(sorted(profile.rglob("*")), [profile / "data", profile / "state"])
            self.assertFalse(root.exists())


if __name__ == "__main__":
    unittest.main()
