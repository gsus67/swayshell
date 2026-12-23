import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which("node")


class ClockRollbackTest(unittest.TestCase):
    @unittest.skipUnless(NODE, "node requerido")
    def test_node(self):
        result = subprocess.run(  # noqa: S603 - resolved Node, fixed local test
            [NODE, "--test", str(ROOT / "tests/unit/clock_rollback.test.js")],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
