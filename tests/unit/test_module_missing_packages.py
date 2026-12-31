"""Installing a module installs the programs it requires, and never says "activated" without them."""

import json
import re
import runpy
import sys
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "shell/modules/startmenu"))
sys.path.insert(0, str(ROOT / "shell/core"))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

import maintenance
import module_packages
import task_runner
from swayshell.config import SECTIONS, ConfigError
from swayshell.manifest import validate_manifest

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
                patch.object(maintenance, "package_names", return_value=set()), \
                self.assertRaisesRegex(module_packages.Refused, "openrgb"):
            module_packages.install_command(["openrgb"])

    def refusal(self, names, found):
        with patch.object(maintenance, "package_context", return_value=(maintenance.DNF5, ("fedora",))), \
                patch.object(maintenance, "available", return_value=True), \
                patch.object(maintenance, "package_names", return_value=set(found)), \
                self.assertRaises(module_packages.Refused) as refused:
            module_packages.install_command(names)
        return str(refused.exception)

    def test_a_kernel_package_is_named_and_nothing_is_installed(self):
        names = ["ffmpeg", "kernel-tools", "kernel-modules-extra"]
        self.assertEqual(self.refusal(names, ["ffmpeg"]),
                         module_packages.t("modules_manager.packages_blocked",
                                           packages="kernel-tools, kernel-modules-extra"))

    def test_only_the_unavailable_package_is_named(self):
        self.assertEqual(self.refusal(["ffmpeg", "nothere"], ["ffmpeg"]),
                         module_packages.t("modules_manager.packages_not_found", packages="nothere"))

    def refused_install(self, value, **patches):
        with patch.object(module_packages, "task_progress") as progress, \
                patch.object(module_packages.subprocess, "run") as run, \
                patch.object(module_packages.system_information, "package_installed", return_value=False), \
                patch.multiple(module_packages, **patches) if patches else nullcontext(), \
                patch("builtins.print"):
            code = module_packages.install(value)
        run.assert_not_called()
        return code, progress.note.call_args.args[0]

    def test_a_refusal_is_what_the_progress_window_ends_with(self):
        refuse = Mock(side_effect=module_packages.Refused("the reason"))
        self.assertEqual(self.refused_install("openrgb", install_command=refuse), (1, "the reason"))

    def test_more_than_the_limit_is_explained(self):
        value = " ".join(f"package{number}" for number in range(101))
        self.assertEqual(self.refused_install(value), (1, module_packages.t(
            "modules_manager.packages_too_many", count=101, limit=100)))

    def test_the_manifest_does_not_take_more_required_packages_than_the_window_installs(self):
        data = {"schema": 1, "id": "many", "name": "Many", "network": False, "defaultEnabled": False,
                "defaultSection": next(iter(SECTIONS)),
                "packages": {"required": [f"package{number}" for number in range(101)]}}
        with self.assertRaises(ConfigError) as refused:
            validate_manifest(data, Path("many"))
        self.assertEqual(str(refused.exception), module_packages.t("manifest.package_limit", limit=100))
        # Each optional package is one more query to the package database too.
        data["packages"] = {"optional": data["packages"]["required"]}
        with self.assertRaises(ConfigError) as refused:
            validate_manifest(data, Path("many"))
        self.assertEqual(str(refused.exception), module_packages.t("manifest.package_limit", limit=100))

    def test_an_invalid_name_runs_nothing(self):
        for value in ("", "-y", "openrgb --repofrompath=x", "openrgb /tmp/x.rpm"):
            with self.subTest(value=value), patch.object(module_packages.subprocess, "run") as run:
                self.assertEqual(module_packages.install(value), 2)
                run.assert_not_called()

    def install(self, code, value="openrgb", installed=(), apply_code=0):
        calls = []

        def run(command, **_options):
            calls.append(command)
            return Mock(returncode=code if command[0] == "install" else apply_code)

        with patch.object(module_packages, "install_command", side_effect=lambda names: ["install", *names]), \
                patch.object(module_packages.system_information, "package_installed",
                             side_effect=lambda name: name in installed), \
                patch.object(module_packages, "task_progress"), \
                patch.object(module_packages.subprocess, "run", side_effect=run), \
                patch("builtins.print"):
            return module_packages.install(value), calls

    def test_the_module_is_applied_only_after_the_packages_are_installed(self):
        code, calls = self.install(0)
        self.assertEqual((code, calls), (0, [["install", "openrgb"], maintenance.module_command("apply")]))
        # 126: the password dialog was dismissed.
        code, calls = self.install(126)
        self.assertEqual((code, calls), (126, [["install", "openrgb"]]))

    def test_what_is_already_installed_is_left_out_and_the_module_is_still_applied(self):
        apply = maintenance.module_command("apply")
        code, calls = self.install(0, "present openrgb", installed=("present",))
        self.assertEqual((code, calls), (0, [["install", "openrgb"], apply]))
        code, calls = self.install(0, "present", installed=("present",))
        self.assertEqual((code, calls), (0, [apply]))

    def test_a_failed_apply_is_the_result_of_the_engine(self):
        self.assertEqual(self.install(0, apply_code=1)[0], 1)
        self.assertEqual(self.install(0, "present", installed=("present",), apply_code=1)[0], 1)

    def test_the_runner_exits_with_an_error_when_this_engine_fails(self):
        def exit_code(name, action, engine_code):
            def shown(*_args, codes, **_options):
                codes.append(engine_code)
                return True

            with patch.object(task_runner, "run_task", shown), \
                    patch.object(task_runner, "component_ready", return_value=True):
                return task_runner.main([name, "en", action, "openrgb", "--", "/usr/bin/false"])

        self.assertEqual(exit_code("module_packages", "install", 0), 0)
        for engine_code in (1, 126, -15):
            with self.subTest(engine_code=engine_code):
                self.assertEqual(exit_code("module_packages", "install", engine_code), 1)
        # A menu action shows its own result in the progress window.
        self.assertEqual(exit_code("cleanup", "tmp", 1), 0)


class ModulePackagesListTests(unittest.TestCase):
    def test_only_the_required_packages_that_are_missing_are_listed(self):
        missing = CLI["packages_to_install"]
        with patch.dict(missing.__globals__, {"package_installed": lambda name: name == "present"}):
            self.assertEqual(missing({"required": ["present", "openrgb"], "optional": ["extra"]}), ["openrgb"])
            self.assertEqual(CLI["install_notice"]({"required": ["present"]}), "")
            self.assertIn("openrgb", CLI["install_notice"]({"required": ["openrgb"]}))

    def test_settings_name_the_missing_packages_as_this_distribution_does(self):
        report = [{"missing": ["python3", "openrgb"]}, {"missing": []}, {}]
        localize = CLI["localize_missing"]
        with patch.object(localize.__globals__["system_information"], "is_arch", return_value=True):
            localize(report)
        self.assertEqual(report, [{"missing": ["python", "openrgb"]}, {"missing": []}, {}])


class ModulePackagesWindowTests(unittest.TestCase):
    def test_a_module_that_lacks_packages_is_never_said_to_be_activated(self):
        self.assertIn('if (window.packagesNotice !== "")\n'
                      '                window.notice = missing ? "" : window.packagesNotice;', WINDOW)
        self.assertIn('modelData.status === "missing" ? "modules_manager.state_missing"', WINDOW)
        self.assertIn('window.askModule("packages", window.current)', WINDOW)

    def test_an_error_drops_the_success_that_was_waiting_for_the_list(self):
        for body in (r"function run\(.*?runner\.running = true;", r"if \(!ok\) \{\n\s*confirming.*?return;\n        \}",
                     r'"modules_manager\.list_failed";.*?return;',
                     r"if \(code !== 0 \|\| exitStatus !== 0\) \{\n\s*window\.packagesNotice.*?\} else"):
            with self.subTest(body=body):
                self.assertIn('packagesNotice = "";', re.search(body, WINDOW, re.DOTALL).group(0))

    def test_a_long_list_scrolls_instead_of_pushing_the_buttons_out(self):
        component = re.search(r"\n    component ScrollingText: Flickable \{.*?\n    \}\n", WINDOW, re.DOTALL).group(0)
        self.assertIn("Layout.preferredHeight: Math.min(content.implicitHeight, Theme.menuRowHeight * 3)", component)
        self.assertIn("contentHeight: content.implicitHeight", component)
        self.assertIn("clip: true", component)
        # The notice of what is missing and the question that lists what gets installed.
        self.assertRegex(WINDOW, r"ScrollingText \{\n\s*id: missingText\n")
        self.assertRegex(WINDOW, r'ScrollingText \{\n\s*visible: text !== ""\n')

    def test_the_scrolling_text_reached_with_tab_tells_a_screen_reader_what_it_says(self):
        component = re.search(r"\n    component ScrollingText: Flickable \{.*?\n    \}\n", WINDOW, re.DOTALL).group(0)
        self.assertIn("Accessible.role: Accessible.StaticText", component)
        self.assertIn(r'Accessible.name: Theme.plainText(content.text.replace(/\n/g, " "), 20000)', component)

    def test_the_setup_is_not_offered_while_required_programs_are_missing(self):
        button = re.search(r"IconButton \{(?:(?!IconButton \{).)*?onClicked: window\.finishSetup\(\)",
                           WINDOW, re.DOTALL).group(0)
        self.assertIn('window.current?.status !== "missing"', button)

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
