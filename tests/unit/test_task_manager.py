"""The resource monitor window: its temporary profile never outlives it."""

import os
import signal
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

sys.path.insert(0, str(ROOT / "lib"))

from swayshell import task_manager


class RunBtopTest(unittest.TestCase):
    def test_closing_the_window_removes_the_temporary_profile(self):
        palette = task_manager.palette_from_argument("")
        for number in (signal.SIGHUP, signal.SIGTERM):
            with self.subTest(signal=number), TemporaryDirectory() as runtime:
                ignored = []

                def handler(received, _frame, ignored=ignored):
                    ignored.append(received)

                self.addCleanup(signal.signal, number, signal.signal(number, handler))
                profiles = []

                def run(argv, *, env, number=number, profiles=profiles, **_):
                    profiles.append(Path(env["XDG_CONFIG_HOME"]))
                    if argv[-1] != "--help":
                        os.kill(os.getpid(), number)
                    return subprocess.CompletedProcess(argv, 0, stdout="")

                with patch.dict(os.environ, {"XDG_RUNTIME_DIR": runtime}), \
                        patch.object(task_manager.subprocess, "run", side_effect=run), \
                        self.assertRaises(SystemExit) as stopped:
                    task_manager.run_btop("/usr/bin/btop", palette)
                self.assertEqual(stopped.exception.code, 128 + number)
                self.assertFalse(profiles[0].exists())
                self.assertIs(signal.getsignal(number), handler)
                self.assertEqual(ignored, [])


if __name__ == "__main__":
    unittest.main()
