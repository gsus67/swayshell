"""The confirmation to install or remove a module is bound to the module it was asked for."""

import json
import re
import sys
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


class BoundConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.source = WINDOW.read_text(encoding="utf-8")

    def test_the_remove_button_records_the_module_instead_of_only_the_kind(self):
        self.assertNotIn('window.confirming = "remove"', self.source)
        self.assertNotIn('window.confirming = "install"', self.source)
        self.assertIn('window.askModule("remove", window.current)', self.source)
        self.assertIn('window.askModule("install", window.chosen)', self.source)
        ask = function_body(self.source, "askModule")
        self.assertLess(ask.index("confirmingId = entry.id"), ask.index("confirming = operation"))
        # The name is third-party text: plain and cut.
        self.assertIn("plain(entry.name ?? entry.id, 80)", ask)
        self.assertIn("plain(entry.id, 64)", ask)

    def test_confirming_removes_the_asked_module_and_never_the_selected_one(self):
        remove = function_body(self.source, "confirmRemove")
        self.assertIn("const target = confirmingId", remove)
        self.assertIn("target !== selectedId", remove)
        self.assertIn('"--", target]', remove)
        self.assertNotIn('"--", selectedId', remove)
        # The confirmation button does not read the selection any more.
        start = self.source.index("onConfirmed:")
        self.assertIn("window.confirmRemove()", self.source[start:start + 500])
        self.assertNotIn("window.selectedId", self.source[start:start + 500])

    def test_changing_the_selection_or_the_review_cancels_the_confirmation(self):
        selected = re.search(r"onSelectedIdChanged: \{.*?\n    \}\n", self.source, re.DOTALL).group(0)
        self.assertIn('confirming === "remove" && selectedId !== confirmingId', selected)
        self.assertIn('confirming = ""', selected)
        chosen = re.search(r"onChosenChanged: \{.*?\n    \}\n", self.source, re.DOTALL).group(0)
        self.assertIn('confirming === "install" && (chosen?.id !== confirmingId', chosen)
        self.assertIn("chosen?.sha256 !== confirmingSha", chosen)
        cleared = re.search(r"onConfirmingChanged: \{.*?\n    \}\n", self.source, re.DOTALL).group(0)
        self.assertIn('confirmingId = ""', cleared)

    def test_installing_checks_that_the_reviewed_module_is_the_asked_one(self):
        confirm = function_body(self.source, "confirm")
        self.assertIn("const target = confirmingId", confirm)
        self.assertIn("chosen.id !== target", confirm)

    def test_installing_requires_the_content_that_was_reviewed_when_it_was_asked(self):
        # The reviewed SHA-256 is kept when the question is asked, only for an install, and is dropped with it.
        ask = function_body(self.source, "askModule")
        self.assertIn('confirmingSha = operation === "install" ? String(entry.sha256 ?? "") : ""', ask)
        self.assertLess(ask.index("confirmingSha ="), ask.index("confirming = operation"))
        cleared = re.search(r"onConfirmingChanged: \{.*?\n    \}\n", self.source, re.DOTALL).group(0)
        self.assertIn('confirmingSha = ""', cleared)
        # Confirming compares the content of the review now with the one asked, and installs the asked one.
        confirm = function_body(self.source, "confirm")
        self.assertIn("const reviewed = confirmingSha", confirm)
        self.assertLess(confirm.index("const reviewed = confirmingSha"), confirm.index('confirming = ""'))
        self.assertRegex(confirm, r"/\^\[0-9a-f\]\{64\}\$/\.test\(reviewed\)")
        self.assertIn("chosen.sha256 !== reviewed", confirm)
        self.assertIn('"--sha256=" + reviewed', confirm)
        # Nothing is installed with the hash of whatever is under review at the moment of confirming.
        self.assertNotIn('"--sha256=" + chosen.sha256', confirm)

    def test_the_permission_question_names_the_device_in_both_languages(self):
        # The device comes from the stored target, as third-party text: plain and cut, as the shown field.
        start = self.source.index('permit: "modules_manager.confirm_permit"')
        shown = self.source[start:start + 900]
        self.assertIn("device: window.plain(window.permissionTarget?.subsystem, 16)", shown)
        self.assertIn("window.plain(window.permissionTarget?.vendor, 4)", shown)
        self.assertIn("window.plain(window.permissionTarget?.product, 4)", shown)
        for language in ("es", "en"):
            data = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            for key in ("modules_manager.confirm_permit", "modules_manager.confirm_unpermit"):
                self.assertIn("{device}", data[key], (language, key))
                self.assertNotIn("{module}", data[key], (language, key))

    def test_the_question_names_the_module_in_both_languages(self):
        self.assertIn("module: window.confirmingLabel,", self.source)
        for language in ("es", "en"):
            data = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            for key in ("modules_manager.confirm_remove", "modules_manager.confirm_install"):
                self.assertIn("{module}", data[key], (language, key))


if __name__ == "__main__":
    unittest.main()
