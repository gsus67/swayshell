"""Root rejection must precede interpreter lookup and checkout code execution."""
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.unit import profile_env  # noqa: E402,F401 - throwaway profile

ROOT = Path(__file__).resolve().parents[2]


class InstallRootTests(unittest.TestCase):
    def test_root_rejection_does_not_execute_path_tools(self):
        for name, message in (
            ("install.sh", "Ejecuta el instalador con tu usuario.\n"),
            ("bootstrap.sh", "Ejecuta el bootstrap con tu usuario.\n"),
        ):
            with self.subTest(script=name), tempfile.TemporaryDirectory() as temporary:
                directory = Path(temporary)
                marker = directory / "executed"
                for tool in ("python3", "dirname", "git"):
                    decoy = directory / tool
                    decoy.write_text(
                        '#!/bin/bash\nprintf invoked >> "$MARKER"\nexit 99\n',
                        encoding="utf-8",
                    )
                    decoy.chmod(0o700)
                source = (ROOT / "scripts" / name).read_text(encoding="utf-8")
                # Exercise the root branch without requiring elevated test privileges.
                source = re.sub(r"\bEUID\b", "0", source)
                for arguments in ((), ("--help",), ("--invalid",)):
                    with self.subTest(arguments=arguments):
                        result = subprocess.run(  # noqa: S603 - fixed Bash and repository script
                            ["/bin/bash", "--noprofile", "--norc", "-c", source, name, *arguments],
                            env={"PATH": temporary, "HOME": temporary, "MARKER": str(marker)},
                            cwd=directory, capture_output=True, text=True, check=False, timeout=5,
                        )
                        self.assertEqual(result.returncode, 1, result.stderr)
                        self.assertEqual(result.stderr, message)
                        self.assertEqual(result.stdout, "")
                        self.assertFalse(marker.exists(), "a PATH executable ran before rejection")


if __name__ == "__main__":
    unittest.main()
