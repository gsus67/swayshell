import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
QS = shutil.which("quickshell") or shutil.which("qs")


class PanelHostTests(unittest.TestCase):
    def test_panel_host_renders_panel_as_item_inside_backdrop_without_popup_window(self):
        source = (ROOT / "shell/core/PanelHost.qml").read_text(encoding="utf-8")
        self.assertNotIn("PopupWindow", source)
        self.assertNotIn("asynchronous: true", source)
        self.assertNotRegex(source, r"\bactive:\s*host\.entry\s*!==\s*null\b")

        backdrop_start = source.index("PanelWindow {")
        backdrop = source[backdrop_start:]
        self.assertRegex(backdrop, r"\bid:\s*backdrop\b")
        self.assertRegex(backdrop, r"\bItem\s*\{\s*id:\s*panel\b")
        self.assertIn("visible: host.panelItem !== null", backdrop)
        self.assertIn("Keys.forwardTo: host.panelItem ? [host.panelItem] : []", backdrop)
        self.assertIn("Keys.onEscapePressed: host.close()", backdrop)

        panel_body = backdrop[backdrop.index("Item {"):]
        self.assertLess(panel_body.index("MouseArea {"), panel_body.index("Loader {"))
        self.assertIn("color: Theme.panelBackground", panel_body)
        self.assertIn("radius: Theme.panelRadius", panel_body)
        self.assertIn("clip: Theme.panelRadius > 0", panel_body)
        self.assertIn("border.width: Theme.borderWidth", panel_body)
        self.assertIn("border.color: Theme.accent", panel_body)

        smoke = (ROOT / "tests/smoke/shell.qml").read_text(encoding="utf-8")
        self.assertNotIn("PopupWindow", smoke)

    @unittest.skipUnless(QS, "quickshell requerido para probar PanelHost")
    def test_quickshell_panel_host_resizes_and_handles_clicks_inside_backdrop(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shell = root / "shell"
            shell.mkdir()
            (shell / "core").symlink_to(ROOT / "shell/core", target_is_directory=True)
            (shell / "ui").symlink_to(ROOT / "shell/ui", target_is_directory=True)
            (root / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            (root / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)

            host = (ROOT / "shell/core/PanelHost.qml").read_text(encoding="utf-8")
            host = host.replace("import Quickshell.Wayland", "import QtTest\nimport qs.core")
            host = host.replace("PanelWindow {", "FloatingWindow {")
            start = host.index("        anchors { top:")
            end = host.index("        color: Theme.clear", start)
            host = host[:start] + "        implicitWidth: 800\n        implicitHeight: 600\n" + host[end:]
            host = host.replace(
                "    readonly property Item panelItem:",
                "    readonly property Item panelContainer: panel\n"
                "    readonly property Item backdropArea: dismiss\n"
                "    readonly property Item panelItem:",
            )
            host = host.replace(
                "    function close():",
                "    function press(key) { keys.keyClick(key, 0, 0); }\n"
                "    function click(item, x, y) { keys.mouseClick(item, x, y, Qt.LeftButton, 0, 0); }\n\n"
                "    function close():",
            )
            host = host.replace("        MouseArea {", "        TestEvent { id: keys }\n\n        MouseArea {", 1)
            (shell / "ProbeHost.qml").write_text(host, encoding="utf-8")

            panel_qml = shell / "TestPanel.qml"
            panel_qml.write_text("""
import QtQuick

Item {
    required property var settings
    required property var screen
    required property var services
    property real dynamicHeight: 120
    implicitWidth: 240
    implicitHeight: dynamicHeight
}
""", encoding="utf-8")

            (shell / "shell.qml").write_text(f"""
import QtQuick
import Quickshell
import qs.core

ShellRoot {{
    id: root

    Window {{ visible: true; width: 100; height: 100 }}

    ProbeHost {{
        id: host
        services: ({{}})
    }}

    function require(condition, message) {{
        if (!condition)
            throw new Error(message);
    }}

    Timer {{
        property int phase: 0
        property int ticks: 0
        property bool verifying: false
        interval: 40
        repeat: true
        running: true
        onTriggered: {{
            if (verifying)
                return;
            verifying = true;
            try {{
                if (++ticks > 120)
                    throw new Error("timed out at phase " + phase);
                if (phase === 0) {{
                    root.require(!host.isOpen && !host.panelContainer.visible, "panel must start hidden");
                    host.toggle({{id: "test", panel: {json.dumps(panel_qml.as_uri())}, settings: {{}}}},
                                Quickshell.screens[0], 400, 30, false);
                    phase = 1;
                }} else if (phase === 1 && host.isOpen && host.backdropArea.width === 800) {{
                    root.require(host.panelContainer.visible, "panel item must be visible when open");
                    root.require(host.panelContainer.x === 280 && host.panelContainer.y === 30,
                                 "unexpected panel position: " + host.panelContainer.x + "," + host.panelContainer.y);
                    root.require(host.panelContainer.width === 240 && host.panelContainer.height === 120,
                                 "unexpected panel size: " + host.panelContainer.width + "x" + host.panelContainer.height);
                    host.click(host.panelContainer, 10, 10);
                    root.require(host.isOpen, "clicking inside panel must not close it");
                    host.panelItem.dynamicHeight = 260;
                    root.require(host.panelContainer.height === 260 && host.panelContainer.visible && host.isOpen,
                                 "panel did not resize dynamically");
                    host.click(host.backdropArea, 5, 5);
                    phase = 2;
                }} else if (phase === 2 && !host.isOpen) {{
                    root.require(!host.panelContainer.visible && host.panelItem === null,
                                 "closing did not hide and unload panel");
                    host.toggle({{id: "test", panel: {json.dumps(panel_qml.as_uri())}, settings: {{}}}},
                                Quickshell.screens[0], 400, 30, false);
                    phase = 3;
                }} else if (phase === 3 && host.isOpen) {{
                    host.press(Qt.Key_Escape);
                    phase = 4;
                }} else if (phase === 4 && !host.isOpen) {{
                    console.log("PANELHOST_PASSED");
                    stop();
                    Qt.quit();
                }}
            }} catch (error) {{
                console.error("PANELHOST_FAILED", phase, error);
                stop();
                Qt.exit(1);
            }} finally {{
                verifying = false;
            }}
        }}
    }}
}}
""", encoding="utf-8")

            env = {**os.environ, "HOME": directory, "QT_QPA_PLATFORM": "offscreen",
                   "QT_QPA_PLATFORMTHEME": "generic", "QT_QUICK_BACKEND": "software",
                   "XDG_RUNTIME_DIR": directory, "XDG_CACHE_HOME": directory,
                   "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = subprocess.run(  # noqa: S603 - resolved quickshell, fixed local QML test
                [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                env=env, capture_output=True, text=True, timeout=12,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("PANELHOST_PASSED", output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Cannot assign", "Unable to assign"):
                self.assertNotIn(error, output)


if __name__ == "__main__":
    unittest.main()
