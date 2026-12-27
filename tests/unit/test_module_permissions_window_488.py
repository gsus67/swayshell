"""#488: late answers, the text of the permission view and the arguments of `module udev-apply`."""

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

WINDOW = ROOT / "shell/core/ModuleManagerWindow.qml"


def function_body(source, name):
    """The text of a QML function, up to the next function of the same indentation."""
    match = re.search(r"\n    function " + re.escape(name) + r"\(.*?\n    \}\n", source, re.DOTALL)
    if match is None:
        raise AssertionError(name)
    return match.group(0)


class PermissionViewTests(unittest.TestCase):
    def setUp(self):
        self.source = WINDOW.read_text(encoding="utf-8")

    def test_a_late_reading_is_dropped_when_the_person_left_or_the_driver_changed(self):
        finish = function_body(self.source, "finish")
        guard = finish.index('operation === "udev_plan" && (permissionId === ""')
        self.assertIn("runner.permissionFor !== permissionId", finish[guard:guard + 200])
        # The guard comes before anything that sets the reading or the notice of the plan.
        self.assertLess(guard, finish.index("permission = plan"))
        self.assertLess(guard, finish.index('notice = "modules_manager.permission_failed"'))
        # The driver is recorded when the call starts, not when it ends.
        self.assertIn('runner.permissionFor = operation === "udev_plan" ? permissionId : ""',
                      function_body(self.source, "run"))

    def test_a_late_scan_or_review_does_not_come_back_after_the_window_was_closed(self):
        finish = function_body(self.source, "finish")
        self.assertIn('(operation === "scan" || operation === "inspect") && runner.generation !== generation',
                      finish)
        close = function_body(self.source, "close")
        self.assertIn("generation += 1", close)
        self.assertIn('inspectingId = ""', close)
        self.assertIn("runner.generation = generation", function_body(self.source, "run"))

    def test_the_introduction_is_hidden_when_the_driver_has_no_step(self):
        match = re.search(r"StatusText \{[^{}]*?text: I18n\.t\(\"modules_manager\.permission_intro\"\)[^{}]*?\}",
                          self.source, re.DOTALL)
        self.assertIsNotNone(match)
        self.assertIn("visible: window.permission?.available !== false", match.group(0))

    def test_the_text_of_a_rule_with_other_text_depends_on_whether_it_can_be_installed(self):
        self.assertIn("modules_manager.permission_other_text_blocked", self.source)
        start = self.source.index('=== "other"')
        shown = self.source[start:start + 700]
        # The same condition as the button: connected and not refused.
        self.assertIn("connected === true", shown)
        self.assertIn('blocked, 400) === ""', shown)
        self.assertLess(shown.index("modules_manager.permission_other_text\""),
                        shown.index("modules_manager.permission_other_text_blocked"))
        for language in ("es", "en"):
            data = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            self.assertIn("modules_manager.permission_other_text_blocked", data)
        # It does not promise that removing the file allows installing the rule.
        english = json.loads((ROOT / "i18n/en.json").read_text(encoding="utf-8"))
        self.assertIn("to be able to install", english["modules_manager.permission_other_text"])
        self.assertNotIn("to be able to install", english["modules_manager.permission_other_text_blocked"])


class UdevApplyArgumentsTests(unittest.TestCase):
    def run_ctl(self, *arguments):
        with tempfile.TemporaryDirectory() as home:
            environment = {**os.environ, "XDG_CONFIG_HOME": home, "XDG_STATE_HOME": home, "HOME": home}
            return subprocess.run(  # noqa: S603 - this interpreter and the repository script
                [sys.executable, str(ROOT / "bin/swayshellctl"), "module", "udev-apply",
                                   *arguments], capture_output=True, text=True, timeout=60, check=False,
                                  env=environment, stdin=subprocess.DEVNULL)

    def test_a_removal_does_not_accept_a_hash_it_would_ignore(self):
        result = self.run_ctl("--remove", "--subsystem", "usb", "--vendor", "1a86", "--product", "5722",
                              "--sha256", "0" * 64)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("--sha256", result.stderr)
        self.assertIn("--remove", result.stderr)
        # Nothing was started: no JSON answer of `change` was printed.
        self.assertEqual(result.stdout, "")

    def test_an_installation_without_a_hash_asks_for_it_instead_of_saying_the_rule_changed(self):
        # Without --sha256 nothing was reviewed: "the rule changed" would be false. An empty hash is no hash either:
        # the type of the option refuses it first, with its own (true) message.
        base = ("--subsystem", "usb", "--vendor", "0416", "--product", "5302")
        missing = self.run_ctl(*base)
        self.assertEqual(missing.returncode, 2, missing.stderr)
        self.assertRegex(missing.stderr, re.compile(r"--sha256.*(obligatorio|required)", re.DOTALL))
        self.assertEqual(missing.stdout, "")
        empty = self.run_ctl(*base, "--sha256", "")
        self.assertEqual(empty.returncode, 2, empty.stderr)
        self.assertRegex(empty.stderr, re.compile(r"--sha256", re.DOTALL))
        self.assertEqual(empty.stdout, "")
        for result in (missing, empty):
            self.assertNotRegex(result.stderr, re.compile(r"ya no coincide|no longer match", re.DOTALL))

    def test_the_messages_about_the_hash_exist_in_both_languages_with_a_space_after_the_colon(self):
        for language in ("es", "en"):
            data = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            for key in ("cli.module_udev_remove_sha256", "cli.module_udev_sha256_required"):
                self.assertIn(key, data)
                self.assertRegex(data[key], re.compile(r"^--sha256.*?: \S", re.DOTALL))
                self.assertNotRegex(data[key], re.compile(r":\S", re.DOTALL))


if __name__ == "__main__":
    unittest.main()
