"""Envoltorio: ejecuta los tests node del módulo about y comprueba i18n y module.json."""

import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
ABOUT = ROOT / "shell" / "modules" / "about"
QS = shutil.which("quickshell") or shutil.which("qs")
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.probe_process import run_in_group


def _keys(path: Path) -> set[str]:
    return set(json.loads(path.read_text(encoding="utf-8")).keys())


class AboutModuleTests(unittest.TestCase):
    def test_node_suites(self):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node no disponible")
        for name in ("keybindings.test.js", "about.test.js"):
            with self.subTest(suite=name):
                # Binario node de shutil.which, lista fija, sin shell ni entrada externa.
                result = subprocess.run(  # noqa: S603 - resolved node, fixed local tests, no shell
                    [node, str(ROOT / "tests" / "unit" / name)],
                    capture_output=True,
                    text=True,
                    timeout=60,
                    check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr[-2000:])

    def test_module_manifest(self):
        manifest = json.loads((ABOUT / "module.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["id"], "about")
        self.assertEqual(manifest["schema"], 1)
        self.assertFalse(manifest["defaultEnabled"])
        for field in ("widget", "panel", "nameKey"):
            self.assertIn(field, manifest)
        for qml in (manifest["widget"], manifest["panel"]):
            self.assertTrue((ABOUT / qml).is_file(), qml)

    def test_i18n_parity_for_about_keys(self):
        es = {k for k in _keys(ROOT / "i18n" / "es.json") if k.startswith(("about.", "module.about."))}
        en = {k for k in _keys(ROOT / "i18n" / "en.json") if k.startswith(("about.", "module.about."))}
        self.assertTrue(es, "no hay claves about.* en es.json")
        self.assertEqual(es, en)

    def test_qml_i18n_literals_exist(self):
        import re

        es = _keys(ROOT / "i18n" / "es.json")
        pattern = re.compile(r'I18n\.t\("((?:about|module\.about)\.[a-z_.]+)"')
        used: set[str] = set()
        for qml in ABOUT.glob("*.qml"):
            used.update(pattern.findall(qml.read_text(encoding="utf-8")))
        self.assertTrue(used)
        self.assertEqual(used - es, set())

    def test_shortcut_i18n_parity_and_themed_controls(self):
        es = {k for k in _keys(ROOT / "i18n" / "es.json") if k.startswith("startmenu.shortcut_")}
        en = {k for k in _keys(ROOT / "i18n" / "en.json") if k.startswith("startmenu.shortcut_")}
        self.assertEqual(es, en)
        for suffix in ("splith", "splitv", "layout_stacking", "layout_tabbed", "layout_toggle_split"):
            self.assertIn(f"startmenu.shortcut_{suffix}", es)
        source = (ABOUT / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn("ThemedField", source)
        self.assertIn("ShortcutRow", source)
        self.assertNotIn("Controls.TextField", source)
        self.assertNotIn('"  ·  "', source)


class SwayIncludesTests(unittest.TestCase):
    def setUp(self):
        self.expand = runpy.run_path(str(ABOUT / "read_sway_config.py"))["expand_config"]

    def test_preserves_include_order_and_reads_relative_to_the_active_config(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "user" / "config"
            config.parent.mkdir()
            snippet_dir = root / "system" / "snippets"
            snippet_dir.mkdir(parents=True)
            (config.parent / "snippets").symlink_to(snippet_dir, target_is_directory=True)
            (snippet_dir / "10.conf").write_text("set $mod Mod4\ninclude ../nested.conf\n")
            (snippet_dir / "20.conf").write_text("bindsym $mod+t exec default\n")
            (snippet_dir.parent / "nested.conf").write_text('mode "resize" {\n    bindsym t nop\n}\n')
            keys_path = root / "config with spaces" / "keybindings.conf"
            keys_path.parent.mkdir()
            keys_path.write_text("bindsym $mod+t exec generated\n")
            text = f"include snippets/*.conf\nbindsym $mod+t exec user\ninclude '{keys_path}'\n"
            config.symlink_to(snippet_dir.parent / "config")
            result = self.expand(text, config, keys_path)
            self.assertTrue(result["managed"])
            self.assertEqual(result["config"].splitlines(), ["set $mod Mod4", 'mode "resize" {',
                             "    bindsym t nop", "}", "bindsym $mod+t exec default", "bindsym $mod+t exec user"])

    def test_dynamic_include_is_refused_and_missing_managed_include_is_read_only(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaisesRegex(ValueError, "dynamic include"):
                self.expand("include $(echo example)", root / "config", root / "keys.conf")
            self.assertFalse(self.expand("include keys.conf", root / "config", root / "keys.conf")["managed"])

    def test_the_managed_include_is_found_through_a_linked_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            real = root / "var" / "home"
            real.mkdir(parents=True)
            (root / "home").symlink_to(real, target_is_directory=True)
            (real / "keys.conf").write_text("bindsym x nop\n")
            (root / "alias.conf").symlink_to(real / "keys.conf")
            keys_path = root / "home" / "keys.conf"
            self.assertTrue(self.expand(f"include {real / 'keys.conf'}", root / "config", keys_path)["managed"])
            # A link to the file itself is not the managed include.
            self.assertFalse(self.expand(f"include {root / 'alias.conf'}", root / "config", keys_path)["managed"])

    def test_includes_follow_hyphenated_variables_and_variables_built_from_others(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "my-snippets").mkdir()
            (root / "my-snippets" / "10.conf").write_text("bindsym x nop\n")
            text = f"set $base-dir {root}\nset $snips $base-dir/my-snippets\ninclude $snips/*.conf\n"
            result = self.expand(text, root / "config", root / "keys.conf")
            self.assertIn("bindsym x nop", result["config"].splitlines())


@unittest.skipUnless(QS, "Quickshell requerido para comprobar Acerca de")
class AboutUiTests(unittest.TestCase):
    def run_probe(self, root, config, qml):
        for name in ("ui", "core"):
            if not (root / name).exists():
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
        (root / "shell.qml").write_text(qml)
        environment = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                       "XDG_RUNTIME_DIR": str(root), "XDG_CONFIG_HOME": str(config), "XDG_CACHE_HOME": str(root)}
        environment.pop("WAYLAND_DISPLAY", None)
        result = run_in_group(
            [QS, "-p", str(root / "shell.qml"), "--no-color"], env=environment,
            timeout=10,
        )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        for error in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign", "Cannot assign"):
            self.assertNotIn(error, output)
        return output

    def test_system_info_generates_only_the_missing_fastfetch_config(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "modules").symlink_to(ROOT / "shell/modules", target_is_directory=True)
            existing = root / "existing" / "fastfetch.jsonc"
            existing.parent.mkdir()
            previous = b'// Personal\n{"logo":"none"}\n'
            existing.write_bytes(previous)
            (root / "blocked" / "fastfetch.jsonc").mkdir(parents=True)
            self.run_probe(root, root, SYSTEM_PROBE)
            self.assertEqual(existing.read_bytes(), previous)
            self.assertTrue((root / "blocked" / "fastfetch.jsonc").is_dir())
            generated = (root / "missing" / "nested" / "fastfetch.jsonc").read_text().split("\n", 1)[1]
            self.assertIn("kernel", json.loads(generated)["modules"])

    def fake_sway(self, root, validator):
        """Put a `sway` running `validator`, a `swaymsg` and a `notify-send` in front of the real ones."""
        fakes = root / "bin"
        fakes.mkdir()
        loaded = root / "config"
        loaded.touch()
        version = json.dumps({"loaded_config_file_name": str(loaded)})
        for name, body in (("sway", validator),
                           ("swaymsg", f"[ \"$1\" = reload ] || printf '%s' '{version}'"),
                           ("notify-send", "exit 0")):
            path = fakes / name
            path.write_text(f"#!/usr/bin/sh\nprintf '%s\\n' \"{name} $*\" >> '{root / 'calls'}'\n{body}\n")
            path.chmod(0o700)
        environment = patch.dict(os.environ, {
            "PATH": f"{fakes}{os.pathsep}{os.environ.get('PATH', os.defpath)}",
            "SWAYSOCK": str(root / "sway.sock"), "XDG_STATE_HOME": str(root / "state"),
        })
        environment.start()
        self.addCleanup(environment.stop)

    def test_the_save_helper_digests_invalid_utf8_like_the_editor(self):
        helper = runpy.run_path(str(ROOT / "shell/core/save_keybindings.py"), run_name="helper")
        cases = [
            b"a\x80b", b"a\xc3b", b"a\xe2\x82b", b"a\xf0\x9f\x98b", b"a\xc0\xafb", b"a\xe0\x80\xafb",
            b"a\xed\xa0\x80b", b"a\xff\xfeb", b"a\xf4\x90\x80\x80b", b"a\xf5\x80\x80\x80b", b"ab\xe2\x82",
            b"caf\xe9\n", b"a\0b", b"a\xef\xbf\xbeb", b"\xef\xbb\xbfa", b"\xef\xbb\xbf\xef\xbb\xbfa",
        ]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            views = []
            for index, content in enumerate(cases):
                path = root / f"case{index}"
                path.write_bytes(content)
                views.append(f"FileView {{ path: {json.dumps(str(path))}; blockLoading: true; "
                             f"Component.onCompleted: console.info('DIGEST', {index}, Qt.md5(text())) }}\n")
            output = self.run_probe(root, root, (
                "import QtQuick\nimport Quickshell\nimport Quickshell.Io\nShellRoot {\n" + "".join(views)
                + "Timer { running: true; interval: 200; onTriggered: Qt.quit() }\n}\n"
            ))
        editor = {int(index): value for index, value in re.findall(r"DIGEST (\d+) ([0-9a-f]{32})", output)}
        self.assertEqual(len(editor), len(cases), output)
        for index, content in enumerate(cases):
            with self.subTest(content=content):
                self.assertEqual(helper["digest"](content), editor[index])

    def shortcut_fixture(self, root, validator="exit 0"):
        """A copy of the shortcut editor with the real save helper and a fake Sway."""
        about = root / "modules/about"
        shutil.copytree(ABOUT, about, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(ROOT / "shell/core", root / "core", ignore=shutil.ignore_patterns("__pycache__"))
        panel = about / "Panel.qml"
        panel.write_text(panel.read_text().replace("    id: panel", "    id: panel\n    property alias editor: keys"))
        (about / "read_sway_config.py").write_text(
            "import json\nprint(json.dumps({'managed': True, 'config': "
            "'bindsym Mod4+x exec selected\\nbindsym Mod4+Shift+t focus left'}))\n"
        )
        helper = str(ROOT / "shell/core/save_keybindings.py")
        # The helper names its notifier by full path: hand it the fake one of `fake_sway`.
        (root / "core/save_keybindings.py").write_text(
            "import runpy, sys\n"
            f"helper = runpy.run_path({helper!r}, run_name='helper')\n"
            f"helper['main'].__globals__['NOTIFY'] = {str(root / 'bin/notify-send')!r}\n"
            "sys.exit(helper['main'](sys.argv[1:]))\n"
        )
        self.fake_sway(root, validator)
        keys = root / "swayshell" / "keybindings.conf"
        keys.parent.mkdir()
        keys.touch()
        return keys

    def test_shortcut_capture_conflict_type_and_restore(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            keys = self.shortcut_fixture(root)
            output = self.run_probe(root, root, SHORTCUT_PROBE)
            self.assertIn("SHORTCUT_PASSED", output)
            self.assertNotIn("unbindsym", keys.read_text())
            self.assertNotIn("bindsym", keys.read_text())

    def test_shortcut_rejected_by_sway_restores_the_file_and_says_why(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            # Fails on every file but the empty control one: Sway starts, and that file is wrong.
            keys = self.shortcut_fixture(root, '[ "$3" = /dev/null ]')
            output = self.run_probe(root, root, REJECTED_SHORTCUT_PROBE)
            self.assertIn("SHORTCUT_REJECTED", output)
            self.assertEqual(keys.read_text(), "")

    def test_closing_the_panel_while_sway_checks_still_restores_the_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            release = root / "release"
            keys = self.shortcut_fixture(
                root, f"while [ ! -e '{release}' ]; do /usr/bin/sleep 0.02; done\n[ \"$3\" = /dev/null ]",
            )
            output = self.run_probe(root, root, CLOSED_SHORTCUT_PROBE)
            self.assertIn("PANEL_CLOSED", output)
            self.assertIn("sway --validate", (root / "calls").read_text())
            self.assertIn("bindsym", keys.read_text())
            release.touch()
            deadline = time.monotonic() + 8
            while keys.read_text() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertEqual(keys.read_text(), "")
            self.assertNotIn("swaymsg reload", (root / "calls").read_text())
            while "notify-send -- swayshell" not in (root / "calls").read_text() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertIn("notify-send -- swayshell", (root / "calls").read_text())

    def test_shortcut_saved_without_a_check_says_so_and_is_kept(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            keys = self.shortcut_fixture(root, "exit 1")
            probe = REJECTED_SHORTCUT_PROBE.replace('"sway.config_invalid"', '"sway.validate_start_failed"')
            output = self.run_probe(root, root, probe.replace('keys.fileText === ""', 'keys.fileText !== ""'))
            self.assertIn("SHORTCUT_REJECTED", output)
            self.assertNotEqual(keys.read_text(), "")


SYSTEM_PROBE = """
import QtQuick
import Quickshell
import qs.core
import "modules/about" as About

ShellRoot {
    readonly property string root: Quickshell.env("XDG_CONFIG_HOME")
    SystemInfoService { id: missing; configDir: root + "/missing/nested" }
    SystemInfoService { id: existing; configDir: root + "/existing" }
    SystemInfoService { configDir: root + "/blocked" }
    About.Panel { id: panel; settings: ({}); services: ({}); screen: null; width: 360; height: 250 }
    Timer {
        running: true
        repeat: true
        interval: 60
        property int ticks: 0

        onTriggered: {
            if (++ticks === 1) panel.view = "system";
            if (ticks === 2) panel.view = "shortcuts";
            if (ticks > 4 && missing.configReady && existing.configReady && missing.memory > 0) {
                Qt.quit();
            } else if (ticks > 45) {
                console.error("About timed out", missing.configReady, existing.configReady, missing.memory);
                Qt.exit(1);
            }
        }
    }
}
"""

REJECTED_SHORTCUT_PROBE = """
import QtQuick
import Quickshell
import "modules/about" as About

ShellRoot {
    FloatingWindow {
        implicitWidth: 360
        implicitHeight: 400
        About.Panel {
            id: panel
            width: parent.width
            height: 800
            settings: ({})
            services: ({})
            screen: null
            Component.onCompleted: view = "shortcuts"
        }
        Timer {
            interval: 40
            repeat: true
            running: true
            property bool sent: false
            property int ticks: 0

            onTriggered: {
                const keys = panel.editor;
                if (++ticks > 100) {
                    console.error("Rejection timed out", keys.messageKey);
                    Qt.exit(1);
                } else if (!sent && keys.editable) {
                    sent = true;
                    keys.beginEdit(0);
                    keys.typedText = "Ctrl + F6";
                    keys.confirmEdit();
                } else if (sent && keys.messageKey === "sway.config_invalid" && !keys.busy
                           && keys.fileText === "") {
                    console.info("SHORTCUT_REJECTED");
                    Qt.quit();
                }
            }
        }
    }
}
"""

CLOSED_SHORTCUT_PROBE = """
import QtQuick
import Quickshell
import "modules/about" as About

ShellRoot {
    FloatingWindow {
        implicitWidth: 360
        implicitHeight: 400
        Loader {
            id: loader
            width: parent.width
            sourceComponent: About.Panel {
                height: 800
                settings: ({})
                services: ({})
                screen: null
                Component.onCompleted: view = "shortcuts"
            }
        }
        Timer {
            interval: 40
            repeat: true
            running: true
            property bool sent: false
            property int ticks: 0
            property int checking: 0

            onTriggered: {
                if (++ticks > 150) {
                    console.error("Closing timed out");
                    Qt.exit(1);
                } else if (!sent) {
                    const keys = loader.item.editor;
                    if (!keys.editable) return;
                    sent = true;
                    keys.beginEdit(0);
                    keys.typedText = "Ctrl + F6";
                    keys.confirmEdit();
                } else if (loader.active) {
                    if (++checking > 25) loader.active = false;
                } else {
                    console.info("PANEL_CLOSED");
                    Qt.quit();
                }
            }
        }
    }
}
"""

SHORTCUT_PROBE = """
import QtQuick
import QtQuick.Controls.Basic as Controls
import QtTest
import Quickshell
import "modules/about" as About

ShellRoot {
    FloatingWindow {
        implicitWidth: 360
        implicitHeight: 400
        About.Panel {
            id: panel
            width: parent.width
            height: 800
            settings: ({})
            services: ({})
            screen: null
            Component.onCompleted: view = "shortcuts"
        }
        TestEvent { id: events }
        Timer {
            interval: 40
            repeat: true
            running: true
            property int step: 0
            property int ticks: 0
            property int overflowTick: 0
            property real fullWidth: 0

            function findByName(item, name, visibleOnly = false) {
                if (!item) return null;
                if (item.objectName === name && (!visibleOnly || item.visible)) return item;
                const list = item.children || [];
                for (let i = 0; i < list.length; i++) {
                    const found = findByName(list[i], name, visibleOnly);
                    if (found) return found;
                }
                return null;
            }

            function expect(condition, description) {
                if (condition) return true;
                console.error(description, panel.editor.draft, panel.editor.messageKey);
                Qt.exit(1);
                return false;
            }

            onTriggered: {
                const keys = panel.editor;
                if (!expect(++ticks < 100, "Shortcut test timed out")) return;
                if (!keys.editable) return;
                if (step === 0) {
                    const search = findByName(panel, "shortcutSearch");
                    const scroll = findByName(panel, "shortcutScrollBar");
                    if (!expect(search && scroll && !scroll.visible,
                                "Shortcut scrollbar should be hidden when content fits")) return;
                    fullWidth = search.width;
                    panel.height = 120;
                    overflowTick = ticks;
                    step++;
                } else if (step === 1) {
                    if (ticks - overflowTick < 20) return;
                    const search = findByName(panel, "shortcutSearch");
                    const row = findByName(panel, "shortcutRow");
                    if (!expect(search && row && search.width === row.width && search.x === row.x
                                && row.comboLabel === "Super + X" && row.actionLabel === "",
                                "Shortcut search and row layout mismatch")) return;
                    const scroll = findByName(panel, "shortcutScrollBar");
                    const command = findByName(panel, "shortcutCommand", true);
                    if (!expect(scroll && scroll.visible && scroll.policy === Controls.ScrollBar.AlwaysOn
                                && scroll.contentItem.opacity === 1 && search.width < fullWidth,
                                "Shortcut scrollbar is not persistent")) return;
                    if (!expect(command && command.text === "exec selected" && command.textFormat === Text.PlainText,
                                "Shortcut command visibility mismatch")) return;
                    panel.height = 800;
                    keys.beginEdit(0);
                    keys.toggleModifier("Mod4");
                    const input = findByName(panel, "shortcutInput").textInput;
                    input.forceActiveFocus();
                    events.keyClick(Qt.Key_Q, 0, 0);
                    if (!expect(keys.draft === "Super + Q" && keys.draftCombo === "Mod4+q"
                                && keys.canConfirm, "Typed key lost selected Super")) return;
                    keys.toggleModifier("Shift");
                    if (!expect(keys.draft === "Super + Shift + Q" && keys.draftCombo === "Mod4+Shift+q",
                                "Toggling Shift lost the typed key")) return;
                    keys.toggleModifier("Shift");
                    keys.toggleModifier("Mod4");
                    if (!expect(keys.draft === "Q" && keys.canConfirm,
                                "Removing Super lost the typed key")) return;
                    keys.toggleModifier("Mod4");
                    keys.cancelEdit();
                    keys.beginEdit(0);
                    events.keyPress(Qt.Key_Super_L, 0, 0);
                    if (!expect(keys.draft === "", "Modifier selected before release")) return;
                    events.keyRelease(Qt.Key_Super_L, 0, 0);
                    if (!expect(keys.draft === "Super", "Releasing Super did not show the modifier")) return;
                    events.keyClick(Qt.Key_Q, 0, 0);
                    if (!expect(keys.draftCombo === "Mod4+q", "Tapped Super was lost")) return;
                    events.keyClick(Qt.Key_W, 0, 0);
                    if (!expect(keys.draft === "Super + W", "Changing the key cleared Super")) return;
                    events.keyClick(Qt.Key_Escape, 0, 0);
                    if (!expect(keys.editIndex < 0 && keys.draft === "", "Escape did not cancel the draft")) return;

                    keys.beginEdit(0);
                    events.keyClick(Qt.Key_Q, Qt.MetaModifier, 0);
                    if (!expect(keys.draftCombo === "Mod4+q", "Super from Qt's flags was lost")) return;
                    events.keyClick(Qt.Key_Escape, 0, 0);

                    keys.beginEdit(0);
                    events.keyPress(Qt.Key_Super_R, 0, 0);
                    events.keyClick(Qt.Key_Q, 0, 0);
                    events.keyRelease(Qt.Key_Super_R, 0, 0);
                    if (!expect(keys.draftCombo === "Mod4+q", "Held Super without flags was lost")) return;
                    events.keyClick(Qt.Key_Escape, 0, 0);

                    keys.beginEdit(0);
                    events.keyClick(Qt.Key_Meta, 0, 0);
                    events.keyClick(Qt.Key_Shift, 0, 0);
                    events.keyClick(Qt.Key_T, Qt.ControlModifier, 0);
                    if (!expect(keys.draftCombo === "Mod4+Control+Shift+t", "Held and tapped modifiers were not combined")) return;
                    events.keyClick(Qt.Key_Escape, 0, 0);

                    keys.beginEdit(0);
                    events.keyClick(Qt.Key_Meta, 0, 0);
                    events.keyClick(Qt.Key_Shift, 0, 0);
                    events.keyClick(Qt.Key_T, 0, 0);
                    keys.removeLast();
                    if (!expect(keys.draft === "Super + Shift", "Removing the key changed modifiers")) return;
                    events.keyClick(Qt.Key_T, 0, 0);
                    events.keyClick(Qt.Key_Return, 0, 0);
                    if (!expect(keys.pending !== null && keys.fileText === "", "Conflict was not deferred")) return;
                    events.keyClick(Qt.Key_Right, 0, 0);
                    events.keyClick(Qt.Key_Return, 0, 0);
                    step++;
                } else if (step === 2 && keys.messageKey === "about.keys.saved") {
                    const search = findByName(panel, "shortcutSearch");
                    const scroll = findByName(panel, "shortcutScrollBar");
                    if (!expect(!scroll.visible && search.width === fullWidth,
                                "Shortcut scrollbar left space when content fit again")) return;
                    if (!expect(keys.bindings.length === 1 && keys.bindings[0].combo === "Mod4+Shift+t",
                                "Effective binding was not replaced")) return;
                    if (!expect(keys.fileText.includes("bindsym Mod4+Shift+t exec selected"),
                                "Captured binding was not written")) return;
                    keys.beginEdit(0);
                    keys.typedText = "Super+invalid_key";
                    if (!expect(!keys.canConfirm, "Invalid typed key was accepted")) return;
                    keys.toggleModifier("Mod4");
                    const input = findByName(panel, "shortcutInput").textInput;
                    input.forceActiveFocus();
                    input.selectAll();
                    events.keyClick(Qt.Key_Q, 0, 0);
                    if (!expect(keys.canConfirm, "Valid typed key was rejected")) return;
                    keys.toggleModifier("Shift");
                    events.keyClick(Qt.Key_Return, 0, 0);
                    step++;
                } else if (step === 3 && keys.messageKey === "about.keys.saved") {
                    const edited = keys.bindings.findIndex(binding => binding.combo === "Mod4+Shift+q");
                    if (!expect(edited >= 0 && keys.fileText.includes("bindsym Mod4+Shift+q exec selected"),
                                "Typed Shift binding was not applied")) return;
                    keys.beginEdit(edited);
                    keys.toggleModifier("Mod4");
                    keys.typedText = "q";
                    const confirm = findByName(panel, "shortcutConfirm");
                    if (!expect(confirm && confirm.interactive && keys.draft === "Super + Q",
                                "Confirm button did not accept the complete combination")) return;
                    confirm.clicked();
                    step++;
                } else if (step === 4 && keys.messageKey === "about.keys.saved") {
                    const edited = keys.bindings.findIndex(binding => binding.combo === "Mod4+q");
                    if (!expect(edited >= 0 && keys.fileText.includes("bindsym Mod4+q exec selected"),
                                "Typed binding was not applied")) return;
                    keys.beginEdit(edited);
                    keys.typedText = "Ctrl + F6";
                    keys.confirmEdit();
                    step++;
                } else if (step === 5 && keys.messageKey === "about.keys.saved") {
                    const edited = keys.bindings.findIndex(binding => binding.combo === "Control+F6");
                    if (!expect(edited >= 0 && keys.fileText.includes("bindsym Control+F6 exec selected"),
                                "Explicit typed combination was not applied")) return;
                    keys.beginEdit(edited);
                    keys.restoreDefault();
                    step++;
                } else if (step === 6 && keys.messageKey === "about.keys.saved") {
                    if (!expect(keys.bindings.map(binding => binding.combo).join(",") === "Mod4+x,Mod4+Shift+t",
                                "Default shortcuts were not restored")) return;
                    console.info("SHORTCUT_PASSED");
                    Qt.quit();
                }
            }
        }
    }
}
"""


if __name__ == "__main__":
    unittest.main()
