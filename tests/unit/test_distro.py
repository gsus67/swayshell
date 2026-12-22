from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.unit import profile_env  # noqa: E402,F401 - throwaway profile
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))
from swayshell import distro


class DistributionTests(unittest.TestCase):
    def test_os_release_names_the_distribution(self):
        for release, expected in (
            ({"ID": "fedora", "NAME": "Fedora Linux"}, "fedora"),
            ({"ID": "arch"}, "arch"),
            ({"ID": "cachyos", "ID_LIKE": "arch"}, "arch"),
            ({"ID": "other", "ID_LIKE": "rhel arch"}, "arch"),
            ({"ID": "other", "ID_LIKE": "rhel fedora"}, ""),
            ({"ID": "archlinuxlike"}, ""),
            ({}, ""),
        ):
            with self.subTest(release=release), patch("platform.freedesktop_os_release", return_value=release):
                self.assertEqual(distro.distribution(), expected)
                self.assertIs(distro.is_arch(), expected == "arch")

    def test_an_unreadable_os_release_is_no_known_distribution(self):
        for error in (FileNotFoundError(2, "missing"), PermissionError(13, "denied"),
                      UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")):
            with self.subTest(error=type(error).__name__), \
                    patch("platform.freedesktop_os_release", side_effect=error):
                self.assertEqual(distro.os_release(), {})
                self.assertEqual(distro.distribution(), "")
                self.assertIs(distro.is_arch(), False)

    def test_the_about_panel_does_not_load_the_start_menu_maintenance_module(self):
        # system_details.py only needs the distribution: importing maintenance pulled in the whole
        # start menu (and its own imports) just to read os-release.
        code = ("import importlib.util, sys\n"
                "spec = importlib.util.spec_from_file_location('system_details', sys.argv[1])\n"
                "module = importlib.util.module_from_spec(spec)\n"
                "spec.loader.exec_module(module)\n"
                "module.is_arch()\n"
                "sys.exit(1 if 'maintenance' in sys.modules else 0)\n")
        result = subprocess.run(  # noqa: S603 - fixed interpreter running a fixed script
            [sys.executable, "-I", "-B", "-c", code, str(ROOT / "shell/modules/about/system_details.py")],
            capture_output=True, check=False, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
