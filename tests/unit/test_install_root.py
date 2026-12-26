"""Root rejection must precede interpreter lookup and checkout code execution."""
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile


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
                for arguments in ((), ("--help",), ("--invalid",), ("--from-file", "/x", "--sums", "/y")):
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

    def test_root_rejection_speaks_the_system_language_in_both_scripts(self):
        # The same rule in both scripts, modifiers such as en@quot included.
        spanish = {"install.sh": "Ejecuta el instalador con tu usuario.\n",
                   "bootstrap.sh": "Ejecuta el bootstrap con tu usuario.\n"}
        english = {"install.sh": "Run the installer as your own user.\n",
                   "bootstrap.sh": "Run the bootstrap as your own user.\n"}
        for name in spanish:
            source = re.sub(r"\bEUID\b", "0", (ROOT / "scripts" / name).read_text(encoding="utf-8"))
            for variables, expected in (
                ({}, spanish), ({"LANG": "en"}, english), ({"LANG": "en_US.UTF-8"}, english),
                ({"LANG": "en@quot"}, english), ({"LANG": "en_GB@euro"}, english),
                ({"LC_ALL": "en@quot", "LANG": "es_ES.UTF-8"}, english),
                ({"LC_MESSAGES": "es_ES.UTF-8", "LANG": "en_US.UTF-8"}, spanish),
                ({"LANG": "fr_FR.UTF-8"}, spanish),
            ):
                with self.subTest(script=name, variables=variables), tempfile.TemporaryDirectory() as temporary:
                    result = subprocess.run(  # noqa: S603 - fixed Bash and repository script
                        ["/bin/bash", "--noprofile", "--norc", "-c", source, name],
                        env={"PATH": temporary, "HOME": temporary, **variables},
                        cwd=temporary, capture_output=True, text=True, check=False, timeout=5,
                    )
                    self.assertEqual(result.returncode, 1, result.stderr)
                    # Bash itself warns, before the script runs, when LC_ALL names a locale that the host
                    # has not generated (en@quot): that line is the host's, the script's message follows.
                    stderr = "".join(line for line in result.stderr.splitlines(keepends=True)
                                     if not line.startswith("/bin/bash: warning: setlocale: "))
                    self.assertEqual(stderr, expected[name])
                    self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
