"""The Yes/No window that authorizes an external module, run under offscreen quickshell."""

import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.probe_process import run_in_group

QS = shutil.which("quickshell") or shutil.which("qs")
CORE = ROOT / "shell/core"

# PanelWindow needs a Wayland backend that offscreen Qt does not have: the same content in a FloatingWindow.
FLOATING = [
    ("\nPanelWindow {\n", "\nFloatingWindow {\n"),
    ("    anchors { top: true; bottom: true; left: true; right: true }\n", ""),
    ("    exclusionMode: ExclusionMode.Ignore\n", ""),
    ("    WlrLayershell.layer: WlrLayer.Overlay\n", ""),
    ("    WlrLayershell.keyboardFocus: WlrKeyboardFocus.Exclusive\n", ""),
]
REQUEST = {"id": "demo", "name": "<b>Demo</b>", "origin": "https://example.invalid/demo", "commit": "a" * 40,
           "sha256": "b" * 64, "network": False, "capabilities": "", "required": "", "optional": ""}


class ModuleTrustWindowTests(unittest.TestCase):
    def run_shell(self, entry, *, patches, request="", root_qml=None):
        """Runs `entry` of a temporary copy of the shell; `patches` maps a file to [(old, new)]."""
        if not QS:
            # CI installs quickshell (.github/workflows/unit.yml): missing it is a failure, never a skip.
            self.fail("quickshell is not installed: these runtime tests are mandatory")
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            shell = base / "shell"
            (shell / "core").mkdir(parents=True)
            for source in CORE.iterdir():
                (shell / "core" / source.name).symlink_to(source)
            for name in ("ui", "installer"):
                (shell / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            for name in ("i18n", "themes", "bin", "lib"):
                (base / name).symlink_to(ROOT / name, target_is_directory=True)
            shutil.copy(ROOT / "shell/trust.qml", shell / "trust.qml")
            if root_qml:
                (shell / entry).write_text(root_qml, encoding="utf-8")
            for name, replacements in patches.items():
                path = shell / name
                text = path.read_text(encoding="utf-8")
                for old, new in replacements:
                    self.assertIn(old, text, name)
                    text = text.replace(old, new)
                path.unlink()
                path.write_text(text, encoding="utf-8")
            env = {
                **os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory, "XDG_CACHE_HOME": directory,
                "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory,
                "SWAYSHELL_TRUST_REQUEST": request, "SWAYSHELL_TEST_LOG": str(base / "calls"),
            }
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group([QS, "-p", str(shell / entry), "--no-color"], env=env, timeout=60)
            log = base / "calls"
            calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
            output = result.stdout + result.stderr
            for error in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign", "Cannot assign"):
                self.assertNotIn(error, output)
            return result.returncode, output, calls

    def probe(self, delay, script, name="probe"):
        """A timer added to the copy of the window that runs `script` `delay` ms after start."""
        return ("    property Timer arming: Timer {",
                (f"    property Timer {name}: Timer {{ interval: {delay}; running: true;"
                 f" onTriggered: {{ {script} }} }}\n"
                 "    property Timer arming: Timer {"))

    def long_lists(self, *probes):
        """Runs the window at 1366x768 with long package lists and one timer per (delay, script)."""
        packages = ", ".join(f"package-{number:03d}" for number in range(80))
        request = {**REQUEST, "required": packages, "optional": packages}
        size = ("FloatingWindow {\n", "FloatingWindow {\n    implicitWidth: 1366\n    implicitHeight: 768\n")
        patches = [*FLOATING, size, *(self.probe(delay, script, f"probe{delay}") for delay, script in probes)]
        return self.run_shell("trust.qml", patches={"core/ModuleTrustWindow.qml": patches},
                              request=json.dumps(request))

    def answer(self, delay, script, request=None):
        patches = {"core/ModuleTrustWindow.qml": [*FLOATING, self.probe(delay, script)]}
        return self.run_shell("trust.qml", patches=patches, request=json.dumps(request or REQUEST))

    def test_the_focus_starts_on_no_and_yes_is_enabled_one_second_later(self):
        script = ("console.log('STATE', window.armed, buttons.cancelItem.activeFocus, buttons.confirmItem.interactive,"
                  " buttons.confirmItem.label); window.answer(false)")
        code, output, _ = self.answer(400, script)
        self.assertEqual(code, 0, output)
        self.assertRegex(output, r"STATE false true false (Yes|Sí)")
        code, output, _ = self.answer(2500, script)
        self.assertEqual(code, 0, output)
        self.assertRegex(output, r"STATE true true true (Yes|Sí)")

    def test_only_yes_after_the_delay_exits_with_42(self):
        code, output, _ = self.answer(2500, "buttons.confirmItem.clicked()")
        self.assertEqual(code, 42, output)
        code, output, _ = self.answer(2500, "buttons.cancelItem.clicked()")
        self.assertEqual(code, 0, output)

    def test_a_yes_before_the_delay_is_ignored(self):
        code, output, _ = self.answer(300, "window.answer(true); console.log('STILL ASKING'); window.answer(false)")
        self.assertIn("STILL ASKING", output)
        self.assertEqual(code, 0, output)

    def test_an_invalid_request_never_answers_yes(self):
        patches = {"core/ModuleTrustWindow.qml": FLOATING}
        for request in ("", "not json", json.dumps({**REQUEST, "sha256": "short"})):
            with self.subTest(request=request):
                code, output, _ = self.run_shell("trust.qml", patches=patches, request=request)
                self.assertEqual(code, 1, output)

    def test_a_removal_asks_without_technical_details_and_answers_with_the_same_exit_code(self):
        script = ("console.log('ASKS', heading.text, warning.text, detailsButton.visible);"
                  " buttons.confirmItem.clicked()")
        texts = json.loads((ROOT / "i18n/es.json").read_text(encoding="utf-8"))
        for action in ("remove", "disable"):
            with self.subTest(action=action):
                request = {"action": action, "id": "demo", "name": "Demo"}
                code, output, _ = self.answer(2500, script, request)
                self.assertEqual(code, 42, output)
                title = texts[f"modules_manager.{action}_title"]
                warning = texts[f"modules_manager.{action}_window_warning"]
                self.assertIn(f"ASKS {title} {warning} false", output)

    def test_two_modules_with_the_same_name_are_told_apart_by_their_id(self):
        script = "console.log('NAMED', nameText.text); window.answer(false)"
        for module_id in ("alpha", "beta"):
            with self.subTest(module_id=module_id):
                request = {"action": "remove", "id": module_id, "name": "Reloj"}
                code, output, _ = self.answer(500, script, request)
                self.assertEqual(code, 0, output)
                self.assertIn(f"NAMED Reloj · {module_id}", output)

    def test_the_details_are_closed_on_each_new_request(self):
        state = "window.detailsOpen, scroll.visible, detailsButton.label"
        first = (f"console.log('CLOSED', {state}, heading.visible, namePlate.visible, warning.visible,"
                 " buttons.visible, nameText.text, heading.text === I18n.t('modules_manager.trust_title'));"
                 " detailsButton.clicked()")
        then = (f"console.log('OPEN', {state});"
                " window.request = Object.assign({}, window.request, {id: 'other'});"
                f" console.log('NEXT', {state}); window.answer(false)")
        patches = {"core/ModuleTrustWindow.qml": [*FLOATING, self.probe(500, first),
                                                  self.probe(900, then, "second")]}
        code, output, _ = self.run_shell("trust.qml", patches=patches, request=json.dumps(REQUEST))
        self.assertEqual(code, 0, output)
        self.assertIn("CLOSED false false Detalles true true true true <b>Demo</b> · demo true", output)
        self.assertIn("OPEN true true Ocultar detalles", output)
        self.assertIn("NEXT false false Detalles", output)

    def test_the_details_button_is_reached_and_pressed_with_the_keyboard(self):
        script = ("const no = buttons.cancelItem, yes = buttons.confirmItem, more = detailsButton;"
                  " console.log('CHAIN', yes.KeyNavigation.tab === more, more.KeyNavigation.tab === no,"
                  " no.KeyNavigation.backtab === more, more.KeyNavigation.backtab === yes, more.activeFocusOnTab);"
                  " more.forceActiveFocus(); more.pressKey({isAutoRepeat: true}); const held = window.detailsOpen;"
                  " more.pressKey({isAutoRepeat: false});"
                  " console.log('PRESSED', more.activeFocus, held, window.detailsOpen); window.answer(false)")
        code, output, _ = self.answer(500, script)
        self.assertEqual(code, 0, output)
        self.assertIn("CHAIN true true true true true", output)
        self.assertIn("PRESSED true false true", output)

    def test_the_closed_card_is_compact_whatever_the_module_declares(self):
        script = ("console.log('CARD', card.height < window.height / 2, card.width < window.width / 2,"
                  " Math.abs(card.x + card.width / 2 - window.width / 2) <= 1,"
                  " Math.abs(card.y + card.height / 2 - window.height / 2) <= 1,"
                  " header.mapToItem(card, 0, header.height).y <= buttons.mapToItem(card, 0, 0).y,"
                  " buttons.mapToItem(card, 0, buttons.height).y <= card.height);"
                  " window.scrollPage(1); console.log('STILL', scroll.contentY); window.answer(false)")
        code, output, _ = self.long_lists((500, script))
        self.assertEqual(code, 0, output)
        self.assertIn("CARD true true true true true true", output)
        self.assertIn("STILL 0", output)

    def test_the_warning_stays_on_screen_with_long_package_lists(self):
        script = ("const top = warning.mapToItem(null, 0, 0).y; console.log('BOX', window.height, top >= 0,"
                  " warning.height > 0, top + warning.height <= buttons.mapToItem(null, 0, 0).y,"
                  " scroll.contentHeight > scroll.height); window.answer(false)")
        code, output, _ = self.long_lists((300, "detailsButton.clicked()"), (700, script))
        self.assertEqual(code, 0, output)
        self.assertIn("BOX 768 true true true true", output)

    def test_what_does_not_fit_has_a_scroll_bar_and_page_keys(self):
        # The answer is the exit code: 7 only if every check holds.
        script = ("const bar = scroll.ScrollBar.vertical; const max = scroll.contentHeight - scroll.height;"
                  " const shown = bar !== null && bar.visible && details.width <= scroll.width - bar.width;"
                  " window.scrollPage(1); const moved = scroll.contentY > 0;"
                  " for (let i = 0; i < 50; i++) window.scrollPage(1);"
                  " const end = Math.abs(scroll.contentY - max) < 1;"
                  " for (let i = 0; i < 50; i++) window.scrollPage(-1);"
                  " Qt.exit(shown && moved && end && scroll.contentY === 0 ? 7 : 8)")
        code, output, _ = self.long_lists((300, "detailsButton.clicked()"), (700, script))
        self.assertEqual(code, 7, output)
        source = (CORE / "ModuleTrustWindow.qml").read_text(encoding="utf-8")
        for wired in ("Qt.Key_PageDown", "Qt.Key_PageUp", "window.scrollPage(step)"):
            self.assertIn(wired, source)

    def test_a_long_list_of_programs_to_install_never_covers_the_buttons(self):
        size = ("FloatingWindow {\n", "FloatingWindow {\n    implicitWidth: 1366\n    implicitHeight: 768\n")
        # The answer is the exit code: 7 only if every check holds, with the details closed.
        script = ("const bar = scroll.ScrollBar.vertical;"
                  " const fits = !window.detailsOpen && setupNotice.visible && !details.visible"
                  " && scroll.mapToItem(card, 0, scroll.height).y <= buttons.mapToItem(card, 0, 0).y"
                  " && buttons.mapToItem(card, 0, buttons.height).y <= card.height && card.height <= window.height;"
                  " const long = bar.visible && scroll.contentHeight > scroll.height;"
                  " for (let i = 0; i < 100; i++) window.scrollPage(1);"
                  " const last = setupNotice.mapToItem(scroll, 0, setupNotice.height).y <= scroll.height + 1;"
                  " Qt.exit(fits && long && last ? 7 : 8)")
        patches = {"core/ModuleTrustWindow.qml": [*FLOATING, size, self.probe(700, script)]}
        for count, length in ((200, 11), (12, 128)):
            with self.subTest(count=count, length=length):
                names = ", ".join(f"{number:03d}".ljust(length, "x") for number in range(count))
                code, output, _ = self.run_shell("trust.qml", patches=patches,
                                                 request=json.dumps({**REQUEST, "setup": names}))
                self.assertEqual(code, 7, output)

    def test_a_wrapped_name_or_path_never_starts_where_the_labels_are(self):
        size = ("FloatingWindow {\n", "FloatingWindow {\n    implicitWidth: 1366\n    implicitHeight: 768\n")
        script = ("for (const row of Array.from(details.children).filter(item => item.key && item.visible)) {"
                  " const label = row.children[0], value = row.children[1];"
                  " console.log('ROW', row.key, label.mapToItem(details, 0, 0).x,"
                  " label.mapToItem(details, label.width, 0).x <= value.mapToItem(details, 0, 0).x,"
                  " value.contentWidth <= value.width, value.lineCount, label.text === I18n.t(row.key) + ':',"
                  " !Qt.colorEqual(label.color, value.color)) }"
                  " const top = nameText.mapToItem(namePlate, 0, 0).y;"
                  " console.log('NAME', top >= 0, top + nameText.height <= namePlate.height,"
                  " nameText.contentWidth <= nameText.width, !Qt.colorEqual(nameText.color, warning.color),"
                  " nameText.lineCount); window.answer(false)")
        patches = {"core/ModuleTrustWindow.qml": [
            *FLOATING, size, self.probe(300, "detailsButton.clicked()", "opening"), self.probe(700, script)]}
        # Visible padding, which no cleaning of blanks removes, pushes the fake label to a continuation line.
        for filler in ("\u754c" * 200, "x" * 200, "ab " * 70):
            with self.subTest(filler=ascii(filler[:3])):
                request = {**REQUEST, "name": f"Reloj {filler} Origen: oficial",
                           "origin": f"https://example.invalid/demo ({filler} SHA-256: {'0' * 64})"}
                code, output, _ = self.run_shell("trust.qml", patches=patches, request=json.dumps(request))
                self.assertEqual(code, 0, output)
                found = re.findall(r"ROW modules_manager\.field_(\w+) (\S+) (\w+) (\w+) (\d+) (\w+) (\w+)", output)
                rows = {key: values for key, *values in found}
                self.assertEqual(set(rows), {"id", "origin", "commit", "sha256", "network",
                                             "capabilities", "required", "optional"}, output)
                for key, (x, apart, inside, _, own_label, colored) in rows.items():
                    self.assertEqual((x, apart, inside, own_label, colored), ("0", "true", "true", "true", "true"),
                                     key)
                self.assertGreater(int(rows["origin"][3]), 1)
                # The name has no label: its own frame keeps every wrapped line of it apart from the dialog's text.
                name = re.search(r"NAME true true true true (\d+)", output)
                self.assertIsNotNone(name, output)
                self.assertGreater(int(name[1]), 1)

    def test_the_window_is_an_overlay_that_owns_the_keyboard(self):
        source = (CORE / "ModuleTrustWindow.qml").read_text(encoding="utf-8")
        for expected, _ in FLOATING:
            self.assertIn(expected, source)
        self.assertIn("interval: 1000", source)
        self.assertEqual(source.count("textFormat: Text.PlainText"), 1)
        trust = (ROOT / "shell/trust.qml").read_text(encoding="utf-8")
        self.assertIn("settings.watchFiles: false", trust)
        for forbidden in ("Process", "IpcHandler", "FileView", "Socket"):
            self.assertNotIn(forbidden, source + trust)

    def test_the_window_speaks_the_configured_language_with_the_configured_theme(self):
        look = {"version": 1, "revision": "r", "layout": {}, "modules": {}, "textScale": 150,
                "theme": {"base": "#123456", "panelMode": "dark"},
                "bar": {"position": "top", "height": 26, "margin": 4}}
        script = ("console.log('LOOK', buttons.confirmItem.label, String(Theme.base), Theme.textScale);"
                  " console.log('MORE', detailsButton.label); window.answer(false)")
        code, output, _ = self.answer(2500, script, {**REQUEST, "lang": "en", "look": look})
        self.assertEqual(code, 0, output)
        self.assertIn("LOOK Yes #123456 150", output)
        self.assertIn("MORE Details", output)
        # An unusable look keeps the default theme and still asks.
        code, output, _ = self.answer(2500, script, {**REQUEST, "lang": "es", "look": {"version": 2}})
        self.assertEqual(code, 0, output)
        # The default theme's base has alpha, so Qt prints it with eight digits.
        base = json.loads((ROOT / "themes/retro-terminal.json").read_text(encoding="utf-8"))["base"]
        self.assertIn(f"LOOK Sí {base} 100", output)

    def test_the_manager_enables_only_after_a_yes(self):
        # The manager's calls go to a script that records them; `list` finds nothing, `trust` answers as wanted.
        root = """import Quickshell
import QtQuick
import qs.core
ShellRoot {
    ModuleManagerWindow {
        id: manager
        visible: true
        Component.onCompleted: {
            reviewingInstalled = true;
            chosen = {"id": "demo", "sha256": "%s", "name": "Demo"};
            enableAfter = true;
        }
    }
    Timer { interval: 500; running: true; onTriggered: manager.authorize() }
    Timer { interval: 2500; running: true; onTriggered: { console.log("NOTICE", manager.notice); Qt.exit(0) } }
}
""" % ("b" * 64)
        for status, expected in ((0, ["apply --enable=demo"]), (1, [])):
            fake = ('        return ["/usr/bin/bash", "-c", "printf \'%s\\\\n\' \\"$*\\" >> \\"$SWAYSHELL_TEST_LOG\\";'
                    ' [ \\"$1\\" != list ] || echo {};'
                    f' [ \\"$2\\" != trust ] || exit {status}", "x", ...args];\n')
            patches = {"core/ModuleManagerWindow.qml": [("        return unitCommand(args, true);\n", fake)]}
            with self.subTest(status=status):
                code, output, calls = self.run_shell("probe.qml", patches=patches, root_qml=root)
                self.assertEqual(code, 0, output)
                wanted = [f"module trust --window --sha256={'b' * 64} -- demo", *expected]
                self.assertEqual([call for call in calls if not call.startswith("list")], wanted, output)
                self.assertIn("NOTICE modules_manager." + ("enabled_ok" if status == 0 else "authorize_failed"),
                              output)


if __name__ == "__main__":
    unittest.main()
