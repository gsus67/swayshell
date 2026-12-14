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
    def test_startmenu_functions_with_defaults_have_no_type_annotations(self):
        panel = (ROOT / "shell/modules/startmenu/Panel.qml").read_text(encoding="utf-8")
        signatures = re.findall(r"\bfunction\s+\w+\s*\([^)]*\)\s*(?::\s*\w+)?", panel)
        for signature in signatures:
            if "=" in signature:
                self.assertNotIn(":", signature)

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
        blur = source[source.index("id: panelBlur"):]
        self.assertIn('WlrLayershell.namespace: "swayshell-panel-glass"', blur)
        self.assertIn("Theme.panelBlur", blur)
        self.assertIn("mask: Region {}", blur)
        self.assertIn("implicitWidth: panel.width", blur)
        self.assertIn("implicitHeight: panel.height", blur)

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
            menu = shell / "modules/startmenu"
            shutil.copytree(ROOT / "shell/modules/startmenu", menu,
                            ignore=shutil.ignore_patterns("__pycache__", "maintenance.py"))
            (root / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            (root / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)

            host = (ROOT / "shell/core/PanelHost.qml").read_text(encoding="utf-8")
            host = host.replace('import "BarGeometry.js"', 'import "core/BarGeometry.js"')
            host = host.replace("import Quickshell.Wayland", "import QtTest\nimport qs.core")
            host = host[:host.index("    // The blur surface")] + "}\n"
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

            source = (ROOT / "shell/shell.qml").read_text(encoding="utf-8")
            ipc = source[source.index("    IpcHandler {"):source.index("    PanelHost {")]
            ipc = ipc.replace("    IpcHandler {", "    IpcHandler {\n        id: ipc", 1)

            panel_qml = shell / "TestPanel.qml"
            panel_qml.write_text("""
import QtQuick

Item {
    required property var settings
    required property var screen
    required property var services
    property real dynamicHeight: 120
    property real dynamicWidth: 240
    implicitWidth: dynamicWidth
    implicitHeight: dynamicHeight
}
""", encoding="utf-8")

            (shell / "shell.qml").write_text(f"""
import QtQuick
import Quickshell
import Quickshell.Io
import qs.core

ShellRoot {{
    id: root
    property string loadedRevision: ""
    readonly property alias panelHost: host
    signal panelRequested(string moduleId, string output)
    onPanelRequested: (moduleId, output) => {{
        if (moduleId === startButton.entry.id && output === startButton.screen.name)
            startButton.openPanel();
    }}

    QtObject {{ id: workspaceService; property string focusedOutput: "" }}
    QtObject {{ id: sessionLockScreen; property bool locked: false }}
    {ipc}

    Window {{
        visible: true
        width: 800
        height: 26

        ModuleHost {{
            id: startButton
            height: parent.height
            entry: ({{id: "startmenu", settings: {{}},
                widget: {json.dumps((menu / "Widget.qml").as_uri())},
                panel: {json.dumps((menu / "Panel.qml").as_uri())}}})
            services: ({{}})
            screen: Quickshell.screens[0]
            onPanelRequested: host.toggle(entry, screen, width / 2, height, "top")
        }}
    }}

    QtObject {{ id: appearance; property bool running: false }}

    ProbeHost {{
        id: host
        services: ({{appearance}})
    }}

    function require(condition, message) {{
        if (!condition)
            throw new Error(message);
    }}

    Timer {{
        property int phase: 0
        property int ticks: 0
        property int menuOpens: 0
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
                                Quickshell.screens[0], 400, 30, "top");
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
                    for (const [position, along, edge, x, y] of [
                        ["left", 585, 36, 36, 480],
                        ["right", 15, 764, 524, 0],
                        ["bottom", 15, 564, 0, 444],
                    ]) {{
                        host.toggle({{id: "test", panel: {json.dumps(panel_qml.as_uri())}, settings: {{}}}},
                                    Quickshell.screens[0], along, edge, position);
                        root.require(host.panelContainer.x === x && host.panelContainer.y === y,
                                     "incorrect geometry on " + position + ": "
                                     + host.panelContainer.x + "," + host.panelContainer.y);
                        host.panelItem.dynamicWidth = 900;
                        host.panelItem.dynamicHeight = 700;
                        const bounds = host.panelContainer;
                        root.require(bounds.x >= 0 && bounds.y >= 0
                            && bounds.x + bounds.width <= 800 && bounds.y + bounds.height <= 600,
                            "oversize panel extends offscreen on " + position);
                        root.require(position === "left" ? bounds.x === edge
                            : position === "right" ? bounds.x + bounds.width === edge
                            : bounds.y + bounds.height === edge, "oversize panel covered the bar on " + position);
                        host.close();
                    }}
                    host.startMenuPosition = "center";
                    host.toggle({{id: "startmenu", panel: {json.dumps(panel_qml.as_uri())}, settings: {{}}}},
                                Quickshell.screens[0], 40, 30, "left");
                    phase = 3;
                }} else if (phase === 3 && host.isOpen) {{
                    root.require(host.panelContainer.x === 280 && host.panelContainer.y === 240,
                                 "the start menu must center on both axes when opened");
                    host.press(Qt.Key_Escape);
                    phase = 4;
                }} else if (phase === 4 && !host.isOpen && startButton.contractValid) {{
                    host.startMenuPosition = menuOpens === 0 ? "button" : "center";
                    host.click(startButton, startButton.width / 2, startButton.height / 2);
                    root.require(host.isOpen && host.entry.id === "startmenu", "the bar click did not open Start");
                    menuOpens++;
                    phase = 5;
                }} else if (phase === 5 && host.backdropArea.width === 800) {{
                    // The open overlay receives the second click at the same screen point.
                    host.click(host.backdropArea, startButton.width / 2, startButton.height / 2);
                    root.require(!host.isOpen && host.panelItem === null, "the second bar click did not close Start");
                    if (menuOpens === 2) {{
                        ipc.open("startmenu");
                        phase = 6;
                    }} else {{
                        phase = 4;
                    }}
                }} else if (phase === 6) {{
                    root.require(ipc.isOpen() && host.panelItem?.visible && host.entry.id === "startmenu",
                                 "IPC open did not leave Start visible");
                    ipc.open("startmenu");
                    root.require(ipc.isOpen(), "IPC open must leave Start open when called twice");
                    ipc.toggleStartMenu();
                    root.require(!ipc.isOpen(), "IPC toggle did not close Start");
                    ipc.toggleStartMenu();
                    phase = 7;
                }} else if (phase === 7) {{
                    root.require(ipc.isOpen() && host.panelItem?.visible && host.entry.id === "startmenu",
                                 "IPC toggle did not leave Start visible");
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
                [QS, "-p", str(shell / "shell.qml"), "--no-color", "--verbose"],
                env=env, capture_output=True, text=True, timeout=12,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("PANELHOST_PASSED", output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Cannot assign", "Unable to assign",
                          "is not available", "Type annotations on default parameters are not supported"):
                self.assertNotIn(error, output)


if __name__ == "__main__":
    unittest.main()
