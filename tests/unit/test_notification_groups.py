from pathlib import Path
import shutil
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

NODE = shutil.which("node")


@unittest.skipUnless(NODE, "node requerido")
class NotificationGroupsTests(unittest.TestCase):
    def test_node_grouping_contract(self):
        subprocess.run(  # noqa: S603 - fixed local test, executable resolved on PATH
            [NODE, str(ROOT / "tests/unit/notification_groups.test.js")],
            check=True, capture_output=True, text=True, timeout=60,
        )


if __name__ == "__main__":
    unittest.main()
