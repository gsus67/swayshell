"""The package check behind `requires`: rpm on Fedora, pacman with Arch names on Arch."""

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import runpy
import subprocess
import sys
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.unit import profile_env  # noqa: E402,F401 - throwaway profile
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))

from swayshell import system_information  # noqa: E402 - path set above


class PackageInstalledTest(unittest.TestCase):
    def check(self, name, *, arch, tools=("pacman", "rpm"), returncode=0):
        """Run the helper with a fake distribution and PATH; return (result, executed commands)."""
        with patch.object(system_information, "is_arch", return_value=arch), \
                patch.object(system_information.shutil, "which",
                             side_effect=lambda tool: f"/usr/bin/{tool}" if tool in tools else None), \
                patch.object(system_information.subprocess, "run",
                             return_value=subprocess.CompletedProcess([], returncode)) as run:
            result = system_information.package_installed(name)
        return result, [call.args[0] for call in run.call_args_list]

    def test_fedora_asks_rpm_for_the_manifest_name(self):
        for name in ("python3", "python3-gobject-base", "NetworkManager", "glib2"):
            self.assertEqual(self.check(name, arch=False), (True, [["/usr/bin/rpm", "-q", "--", name]]))

    def test_arch_asks_pacman_for_the_arch_name(self):
        for name, arch_name in (("python3", "python"), ("python3-gobject-base", "python-gobject"),
                                ("NetworkManager", "networkmanager"), ("glib2", "glib2")):
            self.assertEqual(self.check(name, arch=True),
                             (True, [["/usr/bin/pacman", "-Qq", "--", arch_name]]))

    def test_arch_needs_both_bluez_packages(self):
        # pacman fails when any of the queried names is absent.
        for present, installed in (({"bluez", "bluez-utils"}, True), ({"bluez"}, False),
                                   ({"bluez-utils"}, False), (set(), False)):
            with self.subTest(present=present), \
                    patch.object(system_information, "is_arch", return_value=True), \
                    patch.object(system_information.shutil, "which", return_value="/usr/bin/pacman"), \
                    patch.object(system_information.subprocess, "run",
                                 side_effect=lambda args, **_: subprocess.CompletedProcess(
                                     args, 0 if set(args[3:]) <= present else 1)) as run:
                self.assertIs(system_information.package_installed("bluez"), installed)
                run.assert_called_once()
                self.assertEqual(run.call_args.args[0],
                                 ["/usr/bin/pacman", "-Qq", "--", "bluez", "bluez-utils"])

    def test_fedora_asks_only_for_bluez(self):
        self.assertEqual(self.check("bluez", arch=False), (True, [["/usr/bin/rpm", "-q", "--", "bluez"]]))

    def test_an_absent_package_is_not_installed(self):
        # Any failure counts: not found (1), another error (2) or a manager killed by a signal (-9).
        for arch in (True, False):
            for returncode in (1, 2, -9):
                with self.subTest(arch=arch, returncode=returncode):
                    self.assertIs(self.check("glib2", arch=arch, returncode=returncode)[0], False)

    def test_without_the_package_tool_nothing_runs(self):
        # The other distribution's tool is on PATH and must not stand in for the missing one.
        self.assertEqual(self.check("glib2", arch=True, tools=("rpm",)), (False, []))
        self.assertEqual(self.check("glib2", arch=False, tools=("pacman",)), (False, []))

    def test_the_query_is_quiet_and_bounded(self):
        for arch in (True, False):
            with patch.object(system_information, "is_arch", return_value=arch), \
                    patch.object(system_information.shutil, "which", return_value="/usr/bin/tool"), \
                    patch.object(system_information.subprocess, "run",
                                 return_value=subprocess.CompletedProcess([], 0)) as run:
                system_information.package_installed("glib2")
            self.assertEqual(run.call_args.kwargs, {
                "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "timeout": 5, "check": False,
            })

    def cli_output(self, arch, call):
        cli = runpy.run_path(str(ROOT / "bin/swayshellctl"), run_name="swayshellctl_under_test")
        output = StringIO()
        with patch.object(system_information, "is_arch", return_value=arch), redirect_stdout(output):
            call(cli)
        return output.getvalue()

    def test_missing_package_notices_use_the_names_of_this_distribution(self):
        report = [{"id": "probe", "status": "missing", "reason": "x",
                   "missing": ["python3", "python3-gobject-base", "glib2"],
                   "optional": ["NetworkManager", "bluez"]}]
        for arch, required, optional in (
                (True, "python, python-gobject, glib2", "networkmanager, bluez, bluez-utils"),
                (False, "python3, python3-gobject-base, glib2", "NetworkManager, bluez")):
            with self.subTest(arch=arch):
                lines = self.cli_output(arch, lambda cli: cli["status_output"](report)).splitlines()
                self.assertEqual(len(lines), 3, lines)
                self.assertTrue(lines[1].endswith(": " + required), lines)
                self.assertTrue(lines[2].endswith(": " + optional), lines)

    def test_module_information_uses_the_names_of_this_distribution(self):
        module = {"id": "probe", "name": "Probe", "network": False, "permissions": [], "widget": "Widget.qml",
                  "panel": "", "defaultSection": "right", "defaultEnabled": False, "settings": {},
                  "packages": {"required": ["python3-gobject-base"], "optional": ["NetworkManager", "bluez"]}}
        arch = self.cli_output(True, lambda cli: cli["module_info"](module, "probe"))
        self.assertIn("python-gobject", arch)
        self.assertIn("networkmanager", arch)
        self.assertIn("bluez, bluez-utils", arch)
        self.assertNotIn("python3-gobject-base", arch)
        self.assertNotIn("NetworkManager", arch)
        fedora = self.cli_output(False, lambda cli: cli["module_info"](module, "probe"))
        self.assertIn("python3-gobject-base", fedora)
        self.assertIn("NetworkManager", fedora)
        self.assertNotIn("python-gobject", fedora)
        self.assertNotIn("bluez-utils", fedora)

    def test_the_cli_resolves_modules_with_this_check(self):
        cli = runpy.run_path(str(ROOT / "bin/swayshellctl"), run_name="swayshellctl_under_test")
        with patch.object(system_information, "is_arch", return_value=True), \
                patch.object(system_information.shutil, "which", return_value="/usr/bin/pacman"), \
                patch.object(system_information.subprocess, "run",
                             return_value=subprocess.CompletedProcess([], 0)) as run:
            cli["package_installed"].cache_clear()
            self.addCleanup(cli["package_installed"].cache_clear)
            self.assertIs(cli["package_installed"]("python3"), True)
            self.assertIs(cli["package_installed"]("python3"), True)
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], ["/usr/bin/pacman", "-Qq", "--", "python"])


if __name__ == "__main__":
    unittest.main()
