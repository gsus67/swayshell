"""Installing a module installs the programs it requires, and never says "activated" without them."""

import json
import re
import runpy
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "shell/modules/startmenu"))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

import maintenance
import module_packages

CLI = runpy.run_path(str(ROOT / "bin/swayshellctl"))
WINDOW = (ROOT / "shell/core/ModuleManagerWindow.qml").read_text(encoding="utf-8")


class ModulePackagesEngineTests(unittest.TestCase):
    def test_the_command_is_pkexec_with_the_names_after_the_separator(self):
        with patch.object(maintenance, "package_context", return_value=(maintenance.DNF5, ("fedora",))), \
                patch.object(maintenance, "available", return_value=True), \
                patch.object(maintenance, "package_names", return_value={"openrgb"}):
            command = module_packages.install_command(["openrgb"])
        self.assertEqual(command[:2], [maintenance.PKEXEC, maintenance.DNF5])
        self.assertIn("--repo=fedora", command)
        self.assertEqual(command[-3:], ["install", "--", "openrgb"])

    def test_a_name_that_is_not_in_the_repositories_installs_nothing(self):
        with patch.object(maintenance, "package_context", return_value=(maintenance.DNF5, ("fedora",))), \
                patch.object(maintenance, "available", return_value=True), \
                patch.object(maintenance, "package_names", return_value=set()):
            self.assertIsNone(module_packages.install_command(["openrgb"]))

    def test_an_invalid_name_runs_nothing(self):
        for value in ("", "-y", "openrgb --repofrompath=x", "openrgb /tmp/x.rpm"):
            with self.subTest(value=value), patch.object(module_packages.subprocess, "run") as run:
                self.assertEqual(module_packages.install(value), 2)
                run.assert_not_called()

    def install(self, code):
        calls = []

        def run(command, **_options):
            calls.append(command)
            return Mock(returncode=code)

        with patch.object(module_packages, "install_command", return_value=["install"]), \
                patch.object(module_packages, "task_progress"), \
                patch.object(module_packages.subprocess, "run", side_effect=run), \
                patch("builtins.print"):
            return module_packages.install("openrgb"), calls

    def test_the_module_is_applied_only_after_the_packages_are_installed(self):
        code, calls = self.install(0)
        self.assertEqual((code, calls), (0, [["install"], maintenance.module_command("apply")]))
        # 126: the password dialog was dismissed.
        code, calls = self.install(126)
        self.assertEqual((code, calls), (126, [["install"]]))


class ModulePackagesListTests(unittest.TestCase):
    def test_only_the_required_packages_that_are_missing_are_listed(self):
        missing = CLI["packages_to_install"]
        with patch.dict(missing.__globals__, {"package_installed": lambda name: name == "present"}):
            self.assertEqual(missing({"required": ["present", "openrgb"], "optional": ["extra"]}), ["openrgb"])
            self.assertEqual(CLI["install_notice"]({"required": ["present"]}), "")
            self.assertIn("openrgb", CLI["install_notice"]({"required": ["openrgb"]}))


class ModulePackagesWindowTests(unittest.TestCase):
    def test_a_module_that_lacks_packages_is_never_said_to_be_activated(self):
        self.assertIn('if (window.packagesNotice !== "")\n'
                      '                window.notice = missing ? "" : window.packagesNotice;', WINDOW)
        self.assertIn('modelData.status === "missing" ? "modules_manager.state_missing"', WINDOW)
        self.assertIn('window.askModule("packages", window.current)', WINDOW)

    def test_the_confirmations_name_the_programs_in_both_languages(self):
        for language in ("es", "en"):
            messages = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            for key in ("confirm_install", "confirm_enable", "confirm_packages", "packages_preview",
                        "packages_missing"):
                with self.subTest(language=language, key=key):
                    self.assertIn("{packages}", messages["modules_manager." + key])

    def test_the_yes_no_window_never_promises_an_installation_from_a_terminal(self):
        # The same text is shown when nothing installs them: "Authorize" alone, or --window from a terminal.
        for language, words in (("es", ("al activarlo", "desde una terminal no")),
                                ("en", ("when it enables", "from a terminal they are not"))):
            messages = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            for word in words:
                with self.subTest(language=language, word=word):
                    self.assertIn(word, messages["modules_manager.packages_preview"])

    def test_the_names_reach_the_engine_as_one_argument_without_a_shell(self):
        body = re.search(r"\n    function packagesCommand\(.*?\n    \}\n", WINDOW, re.DOTALL).group(0)
        self.assertIn('"module_packages", I18n.selectedLanguage, "install", names.join(" "), "--"', body)
        self.assertNotIn("sh", re.findall(r'"([^"]*)"', body))


if __name__ == "__main__":
    unittest.main()
