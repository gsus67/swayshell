import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.unit import profile_env  # noqa: E402,F401 - throwaway profile

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("system_details", ROOT / "shell/modules/about/system_details.py")
details = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(details)
RPM_COUNT = ("/usr/bin/rpm", "-qa", "--qf", ".\n")


class PackageCountTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.pacman = self.root / "local"
        for name in ("bash-5.2", "sway-1.10"):
            (self.pacman / name).mkdir(parents=True)
        (self.pacman / "ALPM_DB_VERSION").write_text("9\n", encoding="utf-8")

    def counted(self, release):
        """package_count() where os-release is `release` (a dict, or an exception to raise), and the rpm calls."""
        patched = {"side_effect": release} if isinstance(release, BaseException) else {"return_value": release}
        with patch("platform.freedesktop_os_release", **patched), \
                patch.object(details, "command", return_value=".\n.\n.\n") as run:
            return details.package_count(pacman=self.pacman), run

    def test_only_the_os_release_names_arch(self):
        for release, expected in (
            ({"ID": "arch"}, True),
            ({"ID": "cachyos", "ID_LIKE": "arch"}, True),
            ({"ID": "other", "ID_LIKE": "rhel arch"}, True),
            ({"ID": "fedora", "NAME": "Fedora Linux"}, False),
            ({"ID": "other", "ID_LIKE": "rhel fedora"}, False),
            ({"ID": "archlinuxlike"}, False),
            ({}, False),
        ):
            with self.subTest(release=release), patch("platform.freedesktop_os_release", return_value=release):
                self.assertIs(details.is_arch(), expected)

    def test_an_unreadable_os_release_is_not_arch_and_does_not_break(self):
        for error in (FileNotFoundError(2, "missing"), PermissionError(13, "denied"),
                      UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")):
            with self.subTest(error=type(error).__name__):
                with patch("platform.freedesktop_os_release", side_effect=error):
                    self.assertIs(details.is_arch(), False)
                count, run = self.counted(error)
                self.assertEqual(count, 3)
                run.assert_called_once_with(*RPM_COUNT)

    def test_fedora_counts_rpm_packages_even_if_a_pacman_directory_exists(self):
        count, run = self.counted({"ID": "fedora"})
        self.assertEqual(count, 3)
        run.assert_called_once_with(*RPM_COUNT)

    def test_arch_counts_the_pacman_directories_and_never_runs_rpm(self):
        for release in ({"ID": "arch"}, {"ID": "cachyos", "ID_LIKE": "arch"}):
            with self.subTest(release=release):
                count, run = self.counted(release)
                self.assertEqual(count, 2)
                run.assert_not_called()
        with patch.object(details, "command") as run:
            self.assertEqual(details.package_count(arch=True, pacman=self.root / "missing"), 0)
        run.assert_not_called()

    def test_the_distribution_is_asked_only_when_no_answer_is_given(self):
        with patch("platform.freedesktop_os_release", side_effect=AssertionError("must not be asked")), \
                patch.object(details, "command", return_value=".\n") as run:
            self.assertEqual(details.package_count(arch=False, pacman=self.pacman), 1)
            run.assert_called_once_with(*RPM_COUNT)
            self.assertEqual(details.package_count(arch=True, pacman=self.pacman), 2)


if __name__ == "__main__":
    unittest.main()
