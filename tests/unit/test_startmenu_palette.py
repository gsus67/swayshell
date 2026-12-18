"""The centred search palette of the Crystal theme."""

import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
QS = shutil.which("quickshell")


class SearchPaletteTests(unittest.TestCase):
    def test_shell_command_only_opens_the_palette_in_crystal(self):
        shell = (ROOT / "shell/shell.qml").read_text(encoding="utf-8")
        handler = shell[shell.index("function toggleSearch()"):shell.index("function firstSteps()")]
        self.assertIn("sessionLockScreen.locked || !Theme.crystal", handler)
        host = (ROOT / "shell/core/PanelHost.qml").read_text(encoding="utf-8")
        self.assertIn("panelItem?.searchPalette === true", host)

    def test_the_panel_does_not_declare_a_member_called_palette(self):
        # `palette` belongs to Qt Quick Controls: declaring it prints "Member palette ... overrides" at start.
        declaration = re.compile(r"^\s*(?:readonly\s+)?property\s+\w+\s+palette\s*:", re.MULTILINE)
        for path in ("shell/modules/startmenu/Panel.qml", "shell/modules/quicksettings/Panel.qml"):
            with self.subTest(path=path):
                self.assertIsNone(declaration.search((ROOT / path).read_text(encoding="utf-8")))
        panel = (ROOT / "shell/modules/startmenu/Panel.qml").read_text(encoding="utf-8")
        self.assertIn("property bool searchPalette: false", panel)
        for path in ("shell/shell.qml", "shell/core/PanelHost.qml", "shell/modules/startmenu/Panel.qml"):
            with self.subTest(path=path):
                self.assertNotRegex((ROOT / path).read_text(encoding="utf-8"),
                                    r"(?:panelItem\??|panel)\.palette\b")

    def test_search_outside_crystal_returns_silently_before_opening_anything(self):
        # Pins the current behaviour: `toggleSearch` stays void (no answer for the CLI) and its guard
        # returns before the Start panel is opened or closed.
        shell = (ROOT / "shell/shell.qml").read_text(encoding="utf-8")
        start = shell.index("function toggleSearch()")
        handler = shell[start:shell.index("function firstSteps()")]
        self.assertTrue(handler.startswith("function toggleSearch(): void {"), handler[:60])
        guard = "if (sessionLockScreen.locked || !Theme.crystal)\n                return;\n"
        self.assertIn(guard, handler)
        before_guard = handler[:handler.index(guard)]
        for action in ("open(", "close(", "openPalette(", "return true", "return false"):
            self.assertNotIn(action, before_guard)
        after_guard = handler[handler.index(guard) + len(guard):]
        self.assertNotIn("return true", after_guard)
        self.assertNotIn("return false", after_guard)
        comment = shell[shell.rindex("\n\n", 0, start):start]
        self.assertIn("without telling the caller", comment)
        # The CLI counts any answer of the IPC call as done for `search`, unlike `task-view`.
        cli = (ROOT / "bin/swayshellctl").read_text(encoding="utf-8")
        self.assertIn('"search": ("toggleSearch",)', cli)
        self.assertEqual(cli.count('result.stdout.strip() == "false"'), 1)

    def test_managed_shortcut_is_free_in_the_base_config(self):
        base = (ROOT / "config/sway-base.conf").read_text(encoding="utf-8")
        bound = [line for line in base.splitlines() if line.startswith("bindsym $mod+p ")]
        self.assertEqual(bound, ["bindsym $mod+p exec --no-startup-id ~/.local/bin/swayshellctl search"])

    @unittest.skipUnless(QS, "Quickshell requerido")
    def test_live_palette_searches_calculates_launches_and_closes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = root / "shell"
            session.mkdir()
            for name in ("core", "ui", "modules", "icons"):
                (session / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            for name in ("i18n", "themes", "bin", "lib"):
                (root / name).symlink_to(ROOT / name, target_is_directory=True)
            (session / "shell.qml").write_text(PROBE, encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": str(root / "config"),
                   "XDG_STATE_HOME": str(root / "state")}
            env.pop("WAYLAND_DISPLAY", None)
            result = subprocess.run(  # noqa: S603 - resolved quickshell, local probe written here
                [QS, "-p", str(session / "shell.qml"), "--no-color"],
                capture_output=True, text=True, timeout=15, env=env)
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("PALETTE_OK", output)
            self.assertNotIn("TypeError", output)
            self.assertNotIn("ReferenceError", output)


PROBE = r'''
import QtQuick
import Quickshell
import qs.core
import "modules/startmenu" as Start
ShellRoot {
    id: root
    function check(value, message) { if (!value) throw new Error(message); }
    function key(code) { panel.handleKey({key: code, modifiers: 0, isAutoRepeat: false}); }
    QtObject {
        id: power
        property string armedAction: ""
        property bool busy: false
        property string message: ""
        property string lockReason: ""
        function refreshHibernate() {}
        function can(action) { return true; }
        function needsConfirmation(action) { return action !== "lock"; }
        function arm(action) { armedAction = action; }
        function cancel() { armedAction = ""; }
    }
    Window {
        visible: true; width: 800; height: 700
        Start.Panel {
            id: panel
            width: implicitWidth; height: implicitHeight
            settings: ({}); screen: ({width: 800, height: 700}); services: ({power})
        }
    }
    Timer {
        running: true; interval: 100; repeat: true
        property int ticks: 0
        property bool started: false
        onTriggered: {
            if (++ticks > 70) { console.error("PALETTE_TIMEOUT"); Qt.exit(1); return; }
            try {
                if (!started) {
                    Theme.themeName = "crystalshell";
                    panel.openPalette();
                    started = true;
                    return;
                }
                if (panel.applications.loading || !panel.applications.entries.length)
                    return;
                running = false;
                root.check(panel.searchPalette && !panel.homeShown, "Palette replaces the Crystal home view");
                root.check(panel.implicitWidth === 640 && panel.implicitHeight === 440, "Palette size");
                panel.applications.entries = [{id: "zeta.desktop", name: "Zeta Editor", path: "/nonexistent",
                    generic: "Editor", keywords: [], icon: ""}];
                panel.applications.preferences = {pinned: ["zeta.desktop"], recent: []};
                root.check(panel.visibleEntries.map(e => e.id).join() === "zeta.desktop",
                    "An empty query suggests pinned apps once");
                const field = panel.searchField;
                field.text = "zeta";
                root.check(panel.visibleEntries[0]?.id === "zeta.desktop", "Applications are found");
                field.text = I18n.t("startmenu.appearance");
                root.check(panel.visibleEntries.some(e => e.id === "appearance"), "Menu rows are found");
                field.text = "2+3*4";
                const result = panel.visibleEntries[0];
                root.check(result.calcResult === "14" && result.label === "14", "Calculation comes first");
                root.check(panel.interactive(result), "Result can be activated");
                field.text = I18n.t("startmenu.appearance");
                panel.activate(panel.visibleEntries.find(e => e.id === "appearance"));
                root.check(panel.page === "appearance" && panel.searchPalette, "A submenu opens inside the palette");
                field.text = "2+2";
                root.key(Qt.Key_Escape);
                root.check(panel.closing, "Escape closes at once");
                panel.closing = false;
                panel.openPalette();
                root.check(panel.page === "root" && field.text === "", "Opening again starts clean");
                field.text = "2+2";
                root.key(Qt.Key_Return);
                root.check(panel.closing, "Enter copies the result and closes");
                root.check(Quickshell.clipboardText === "4", "The result is in the clipboard");
                panel.closing = false;
                Theme.themeName = "swayshell";
                root.check(!panel.searchPalette, "Leaving Crystal resets the palette");
                field.text = "";
                field.text = "2+2";
                root.check(!panel.visibleEntries.some(e => e.calcResult !== undefined),
                    "The normal menu does not calculate");
                console.log("PALETTE_OK");
                Qt.quit();
            } catch (error) {
                console.error(error.message);
                Qt.exit(1);
            }
        }
    }
}
'''
