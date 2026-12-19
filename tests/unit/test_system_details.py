import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("system_details", ROOT / "shell/modules/about/system_details.py")
details = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(details)


class PackageCountTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.pacman = self.root / "local"
        for name in ("bash-5.2", "sway-1.10"):
            (self.pacman / name).mkdir(parents=True)
        (self.pacman / "ALPM_DB_VERSION").write_text("9\n", encoding="utf-8")

    def release(self, text):
        path = self.root / "os-release"
        path.write_text(text, encoding="utf-8")
        return path

    def test_only_the_os_release_names_arch(self):
        for text, expected in (
            ("ID=arch\n", True),
            ('ID="arch"\n', True),
            ('ID=cachyos\nID_LIKE="arch"\n', True),
            ("NAME=Fedora\nID=fedora\n", False),
            ('ID=other\nID_LIKE="rhel fedora"\n', False),
            ("ID=archlinuxlike\n", False),
            ("", False),
        ):
            with self.subTest(text=text):
                self.assertIs(details.is_arch(self.release(text)), expected)
        self.assertIs(details.is_arch(self.root / "missing"), False)

    def test_fedora_counts_rpm_packages_even_if_a_pacman_directory_exists(self):
        with patch.object(details, "is_arch", return_value=False), \
                patch.object(details, "command", return_value=".\n.\n.\n") as run:
            self.assertEqual(details.package_count(pacman=self.pacman), 3)
        run.assert_called_once_with("/usr/bin/rpm", "-qa", "--qf", ".\n")

    def test_arch_counts_the_pacman_directories_and_never_runs_rpm(self):
        with patch.object(details, "command") as run:
            self.assertEqual(details.package_count(arch=True, pacman=self.pacman), 2)
            self.assertEqual(details.package_count(arch=True, pacman=self.root / "missing"), 0)
        run.assert_not_called()

    def test_the_distribution_is_detected_when_no_answer_is_given(self):
        with patch.object(details, "is_arch", return_value=True) as detect, \
                patch.object(details, "command") as run:
            self.assertEqual(details.package_count(pacman=self.pacman), 2)
        detect.assert_called_once_with()
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
