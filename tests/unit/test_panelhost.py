import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
QS = shutil.which("quickshell") or shutil.which("qs")
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.probe_process import run_in_group

REGEX_AFTER_WORDS = frozenset((
    "return", "typeof", "case", "in", "of", "new", "delete", "void", "throw", "else", "do", "instanceof", "yield", "await",
))
REGEX_AFTER_CHARS = frozenset("(,=:[!&|?{};+-*%<>~^")


def is_word_char(char):
    return char.isalnum() or char in "_$"


def regex_end(text, start):
    """Index just past the regular expression literal that starts at `start` (a `/`), or 0 if there is none on this line."""
    index, in_class = start + 1, False
    while index < len(text):
        char = text[index]
        if char == "\n":
            return 0
        if char == "\\":
            index += 2
            continue
        if char == "[":
            in_class = True
        elif char == "]":
            in_class = False
        elif char == "/" and not in_class:
            return index + 1
        index += 1
    return 0


def lex(text):
    """(index, kind) of each character of a JavaScript/QML text; kind is `code`, `string`, `comment` or `regex`.

    A `/` opens a regular expression literal (and not a division) when the token before it cannot end an operand:
    no token, an operator or opening bracket, or a keyword such as `return`. A quote or a `/*` inside a literal is
    then neither a string nor a comment, and a `/` inside a `[...]` class does not close it."""
    index, last = 0, ""
    while index < len(text):
        char, pair = text[index], text[index:index + 2]
        if char in "\"'`":
            end = index + 1
            while end < len(text) and text[end] != char:
                end += 2 if text[end] == "\\" else 1
            end, kind, last = min(end + 1, len(text)), "string", '"'
        elif pair in ("//", "/*"):
            end = text.find("\n" if pair == "//" else "*/", index + 2)
            end, kind = len(text) if end < 0 else end + (0 if pair == "//" else 2), "comment"
        elif char == "/" and (not last or last in REGEX_AFTER_CHARS or last in REGEX_AFTER_WORDS) and regex_end(text, index):
            end, kind, last = regex_end(text, index), "regex", "0"
        else:
            if char.isspace():
                pass
            elif is_word_char(char):
                joined = last and is_word_char(last[-1]) and is_word_char(text[index - 1])
                last = last + char if joined else char
            else:
                last = char * 2 if char in "+-" and last == char else char
            end, kind = index + 1, "code"
        for position in range(index, end):
            yield position, kind
        index = end


def outside_strings(text):
    """(index, character, depth) of each character outside a string, comment or regular expression, with the bracket depth it sits at."""
    depth = 0
    for index, kind in lex(text):
        if kind != "code":
            continue
        char = text[index]
        if char in ")]}":
            depth -= 1
        yield index, char, depth
        if char in "([{":
            depth += 1


def split_outside(text, separator):
    """Splits at the separator characters that are outside strings and brackets."""
    parts, start = [], 0
    for index, char, depth in outside_strings(text):
        if char == separator and depth == 0:
            parts.append(text[start:index])
            start = index + 1
    parts.append(text[start:])
    return parts


def blank_comments(text):
    """The text with the `//` and `/* */` comments replaced by spaces (newlines kept, so the lines do not move)."""
    return "".join(
        ("\n" if char == "\n" else " ") if kind == "comment" else char
        for (_, kind), char in zip(lex(text), text)
    )


def parameter_lists(text):
    """(start, end) of each `( ... )` outside strings that is the parameter list of a `function` or of an arrow function."""
    pairs, stack = [], []
    for index, char, _ in outside_strings(text):
        if char == "(":
            stack.append(index)
        elif char == ")" and stack:
            pairs.append((stack.pop(), index))
    return sorted(
        (start, end) for start, end in pairs
        if re.search(r"\bfunction\b\s*\w*\s*$", text[:start])
        or re.match(r"\s*(:\s*[\w.]+\s*)?=>", text[end + 1:])
    )


def annotated_defaults(text):
    """(line, parameter) of each `name: type = value` parameter in the `function` and arrow-function signatures of a QML text."""
    text = blank_comments(text)
    found = []
    for start, end in parameter_lists(text):
        for parameter in split_outside(text[start + 1:end], ","):
            head, *default = split_outside(parameter, "=")
            if default and ":" in head:
                found.append((text.count("\n", 0, start) + 1, " ".join(parameter.split())))
    return found


def probe_host():
    """PanelHost en una ventana normal de 800x600, con teclado y ratón de prueba."""
    host = (ROOT / "shell/core/PanelHost.qml").read_text(encoding="utf-8")
    host = host.replace('import "BarGeometry.js"', 'import "core/BarGeometry.js"')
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
        "    function click(item, x, y, button) { keys.mouseClick(item, x, y, button ?? Qt.LeftButton, 0, 0); }\n\n"
        "    function close():",
    )
    return host.replace("        MouseArea {", "        TestEvent { id: keys }\n\n        MouseArea {", 1)


class PanelHostTests(unittest.TestCase):
    @unittest.skipUnless(QS, "quickshell requerido para probar PanelHost")
    def test_quickshell_mouse_back_returns_to_quick_settings_over_any_control(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shell = root / "shell"
            shell.mkdir()
            (shell / "core").symlink_to(ROOT / "shell/core", target_is_directory=True)
            (shell / "ui").symlink_to(ROOT / "shell/ui", target_is_directory=True)
            (root / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            (root / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            (shell / "ProbeHost.qml").write_text(probe_host(), encoding="utf-8")
            # A control that takes every button: only something above it can still see Back.
            (shell / "TestPanel.qml").write_text("""
import QtQuick

Item {
    required property var settings
    required property var screen
    required property var services
    property var received: []
    implicitWidth: 240
    implicitHeight: 120

    MouseArea {
        anchors.fill: parent
        acceptedButtons: Qt.AllButtons
        onClicked: mouse => parent.received = parent.received.concat([mouse.button])
    }
}
""", encoding="utf-8")
            (shell / "shell.qml").write_text("""
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    property var stoodIn: ["display"]
    property var opened: []
    QtObject { id: appearance; property bool running: false }

    ProbeHost {
        id: host
        services: ({
            appearance,
            standsInFor: (button, output) => button === "quicksettings" ? root.stoodIn : [],
            openModule: (id, output) => { root.opened.push(id); return true; }
        })
    }

    function report() {
        const panel = host.panelItem;
        const click = button => host.click(panel, panel.width / 2, panel.height / 2, button);
        click(Qt.BackButton);
        click(Qt.ExtraButton4);
        click(Qt.LeftButton);
        const stoodIn = {opened: root.opened.slice(), received: panel.received.slice()};
        // With its own button on the bar there is nothing to go back to.
        root.stoodIn = [];
        click(Qt.BackButton);
        return {stoodIn, own: {opened: root.opened, received: panel.received},
                expected: [Qt.LeftButton, Qt.BackButton]};
    }

    // Every path ends the process: a failure is reported, never left running.
    Timer {
        interval: 200
        running: true
        onTriggered: host.toggle({id: "display", settings: {}, panel: Qt.resolvedUrl("TestPanel.qml")},
                                 Quickshell.screens[0], 100, 30, "top")
    }

    Timer {
        interval: 1000
        running: true
        onTriggered: {
            try {
                console.log("BACK " + JSON.stringify(root.report()));
            } catch (error) {
                console.log("BACK_ERROR " + error);
            }
            Qt.quit();
        }
    }

    Timer {
        interval: 8000
        running: true
        onTriggered: {
            console.log("BACK_ERROR watchdog");
            Qt.exit(1);
        }
    }
}
""", encoding="utf-8")
            env = {**os.environ, "HOME": directory, "QT_QPA_PLATFORM": "offscreen",
                   "QT_QPA_PLATFORMTHEME": "generic", "QT_QUICK_BACKEND": "software",
                   "XDG_RUNTIME_DIR": directory, "XDG_CACHE_HOME": directory,
                   "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            try:
                result = run_in_group(
                    [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                    env=env, timeout=20,
                )
            except subprocess.TimeoutExpired as error:
                self.fail(f"Panel probe timed out\n{error.stdout!r}\n{error.stderr!r}")
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertNotIn("BACK_ERROR", output)
            for error in ("ReferenceError", "TypeError", "Binding loop"):
                self.assertNotIn(error, output)
            report = json.loads(next(line.split("BACK ", 1)[1]
                                     for line in output.splitlines() if "BACK " in line))
            left, back = report["expected"]
            self.assertEqual(report["stoodIn"],
                             {"opened": ["quicksettings", "quicksettings"], "received": [left]})
            self.assertEqual(report["own"],
                             {"opened": ["quicksettings", "quicksettings"], "received": [left, back]})

    @unittest.skipUnless(QS, "quickshell requerido para probar el botón de cerrar")
    def test_quickshell_every_panel_has_a_close_button(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shell = root / "shell"
            shell.mkdir()
            (shell / "core").symlink_to(ROOT / "shell/core", target_is_directory=True)
            (shell / "ui").symlink_to(ROOT / "shell/ui", target_is_directory=True)
            (root / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            (root / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            (shell / "ProbeHost.qml").write_text(probe_host(), encoding="utf-8")
            (shell / "TestPanel.qml").write_text("""
import QtQuick

Item {
    required property var settings
    required property var screen
    required property var services
    implicitWidth: 240
    implicitHeight: 120
}
""", encoding="utf-8")
            (shell / "shell.qml").write_text("""
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root

    ProbeHost { id: host; services: ({}) }

    function open() {
        host.toggle({id: "test", panel: Qt.resolvedUrl("TestPanel.qml"), settings: {}},
                    Quickshell.screens[0], 100, 30, "top");
        for (const child of host.panelContainer.children)
            if (child.objectName === "panelClose")
                return child;
        throw new Error("the panel has no close button");
    }

    function report() {
        let button = open();
        const content = host.panelItem.mapToItem(host.panelContainer, 0, 0);
        const found = {name: button.Accessible.name, expected: I18n.t("common.close"),
            role: button.Accessible.role === Accessible.Button, tab: button.activeFocusOnTab,
            clear: content.y >= button.y + button.height};
        host.click(button, button.width / 2, button.height / 2);
        found.clicked = !host.isOpen;
        for (const [name, key] of [["entered", Qt.Key_Return], ["spaced", Qt.Key_Space],
                                   ["escaped", Qt.Key_Escape]]) {
            button = open();
            button.forceActiveFocus();
            found[name + "Focus"] = button.activeFocus;
            host.press(key);
            found[name] = !host.isOpen;
        }
        return found;
    }

    // Every path ends the process: a failure is reported, never left running.
    Timer {
        interval: 500
        running: true
        onTriggered: {
            try {
                console.log("CLOSE " + JSON.stringify(root.report()));
            } catch (error) {
                console.log("CLOSE_ERROR " + error);
            }
            Qt.quit();
        }
    }
}
""", encoding="utf-8")
            env = {**os.environ, "HOME": directory, "QT_QPA_PLATFORM": "offscreen",
                   "QT_QPA_PLATFORMTHEME": "generic", "QT_QUICK_BACKEND": "software",
                   "XDG_RUNTIME_DIR": directory, "XDG_CACHE_HOME": directory,
                   "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                env=env, timeout=20,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertNotIn("CLOSE_ERROR", output)
            for error in ("ReferenceError", "TypeError", "Binding loop"):
                self.assertNotIn(error, output)
            report = json.loads(next(line.split("CLOSE ", 1)[1]
                                     for line in output.splitlines() if "CLOSE " in line))
            self.assertEqual(report.pop("name"), report.pop("expected"))
            self.assertEqual(report, dict.fromkeys(
                ("role", "tab", "clear", "clicked", "enteredFocus", "entered",
                 "spacedFocus", "spaced", "escapedFocus", "escaped"), True))

    @unittest.skipUnless(QS, "quickshell requerido para probar la vista de tareas")
    def test_quickshell_arrows_return_from_the_close_button_to_the_thumbnails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shell = root / "shell"
            shell.mkdir()
            (shell / "core").symlink_to(ROOT / "shell/core", target_is_directory=True)
            (shell / "ui").symlink_to(ROOT / "shell/ui", target_is_directory=True)
            (root / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            (root / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            (shell / "ProbeHost.qml").write_text(probe_host(), encoding="utf-8")
            (shell / "shell.qml").write_text("""
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root

    QtObject {
        id: fakeTaskbar
        property var applications: ({entries: []})
        property var values: [
            {id: 5, title: "Web", appId: "web", workspace: "1", workspaceNumber: 1, active: false},
            {id: 7, title: "Editor", appId: "editor", workspace: "2", workspaceNumber: 2, active: true}
        ]
        function activate(item) {}
        function icon(item) { return ""; }
    }

    ProbeHost { id: host; services: ({taskbar: fakeTaskbar}) }

    function find(item, name) {
        if (item.objectName === name)
            return item;
        for (const child of item.children) {
            const found = find(child, name);
            if (found)
                return found;
        }
        return null;
    }

    function report() {
        host.toggle({id: "taskview", panel: Qt.resolvedUrl("core/TaskViewPanel.qml"), settings: {}},
                    Quickshell.screens[0], 100, 30, "top");
        const view = host.panelItem;
        const button = find(host.panelContainer, "panelClose");
        const lit = () => [5, 7].filter(id => find(view, "taskViewWindow-" + id).selected);
        const found = [];
        for (const key of [Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down]) {
            for (let tabs = 0; tabs < 3 && !button.activeFocus; tabs++)
                host.press(Qt.Key_Tab);
            const onButton = [button.activeFocus, lit()];
            host.press(key);
            found.push(onButton.concat([button.activeFocus, lit(), host.isOpen]));
        }
        // Once back, the arrows move among the thumbnails again.
        host.press(Qt.Key_Left);
        found.push(lit());
        return found;
    }

    // Every path ends the process: a failure is reported, never left running.
    Timer {
        interval: 500
        running: true
        onTriggered: {
            try {
                console.log("ARROWS " + JSON.stringify(root.report()));
            } catch (error) {
                console.log("ARROWS_ERROR " + error);
            }
            Qt.quit();
        }
    }
}
""", encoding="utf-8")
            env = {**os.environ, "HOME": directory, "QT_QPA_PLATFORM": "offscreen",
                   "QT_QPA_PLATFORMTHEME": "generic", "QT_QUICK_BACKEND": "software",
                   "XDG_RUNTIME_DIR": directory, "XDG_CACHE_HOME": directory,
                   "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            env.pop("SWAYSOCK", None)
            result = run_in_group(
                [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                env=env, timeout=20,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertNotIn("ARROWS_ERROR", output)
            for error in ("ReferenceError", "TypeError", "Binding loop"):
                self.assertNotIn(error, output)
            report = json.loads(next(line.split("ARROWS ", 1)[1]
                                     for line in output.splitlines() if "ARROWS " in line))
            # On the button no thumbnail is lit; an arrow takes the keyboard back to the last choice.
            self.assertEqual(report, [[True, [], False, [7], True]] * 4 + [[5]])

    def test_the_close_glyph_is_only_drawn_by_the_shared_close_button(self):
        drawn = [str(path.relative_to(ROOT)) for path in sorted((ROOT / "shell").rglob("*.qml"))
                 if 'label: "×"' in path.read_text(encoding="utf-8")]
        self.assertEqual(drawn, ["shell/ui/CloseButton.qml"])

    @unittest.skipUnless(QS, "quickshell requerido para probar los paneles flotantes")
    def test_quickshell_only_eleven_and_crystal_float_panels(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shell = root / "shell"
            shell.mkdir()
            (shell / "core").symlink_to(ROOT / "shell/core", target_is_directory=True)
            (shell / "ui").symlink_to(ROOT / "shell/ui", target_is_directory=True)
            (root / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            (root / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            (shell / "ProbeHost.qml").write_text(probe_host(), encoding="utf-8")
            (shell / "TestPanel.qml").write_text("""
import QtQuick

Item {
    required property var settings
    required property var screen
    required property var services
    implicitWidth: 240
    implicitHeight: 120
}
""", encoding="utf-8")
            (shell / "shell.qml").write_text("""
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root

    ProbeHost { id: host; services: ({}) }

    function open(id, position, along, edge) {
        host.close();
        host.toggle({id: id, panel: Qt.resolvedUrl("TestPanel.qml"), settings: {}},
                    Quickshell.screens[0], along, edge, position);
        const box = host.panelContainer;
        return [box.x, box.y, box.width, box.height];
    }

    function inspect() {
        const found = {gap: Theme.panelGap, radius: Theme.panelRadius, shadows: 0};
        const accent = String(Theme.accent);
        for (const child of host.panelContainer.children) {
            if (child.objectName === "panelShadow")
                found.shadows++;
            // Size, then the distance to the right and to the top edge of the panel.
            if (child.objectName === "panelClose")
                found.close = [child.width, child.height,
                    host.panelContainer.width - child.x - child.width, child.y];
            if (child.objectName === "panelOutline") {
                const line = child.border.color;
                found.outline = {width: child.border.width, accent: String(line) === accent,
                    spread: Math.max(line.r, line.g, line.b) - Math.min(line.r, line.g, line.b)};
            }
        }
        return found;
    }

    function measure(name) {
        const gap = Theme.panelGap;
        host.startMenuPosition = "button";
        const report = {
            top: open("test", "top", 40, 48 + gap),
            bottom: open("test", "bottom", 40, 552 - gap),
            left: open("test", "left", 40, 48 + gap),
            right: open("test", "right", 40, 752 - gap),
            look: inspect()
        };
        host.startMenuPosition = "center";
        report.centered = open("startmenu", "bottom", 40, 552 - gap);
        host.startMenuPosition = "button";
        // The Start menu next to its button, on each side of the screen.
        report.menus = [open("startmenu", "top", 300, 48 + gap), open("startmenu", "bottom", 300, 552 - gap),
                        open("startmenu", "left", 300, 48 + gap), open("startmenu", "right", 300, 752 - gap)];
        report.anchored = [open("test", "top", 300, 48 + gap), open("test", "bottom", 300, 552 - gap),
                           open("test", "left", 300, 48 + gap), open("test", "right", 300, 752 - gap)];
        report.farEnd = [open("test", "top", 790, 48 + gap), open("test", "bottom", 790, 552 - gap),
                         open("test", "left", 590, 48 + gap), open("test", "right", 590, 752 - gap)];
        open("test", "top", 40, 48 + gap);
        host.panelItem.implicitWidth = 776;
        report.tight = [host.panelContainer.x, host.panelContainer.width];
        host.panelItem.implicitWidth = 900;
        report.wide = [host.panelContainer.x, host.panelContainer.width];
        host.close();
        console.log("FLOATING " + name + " " + JSON.stringify(report));
    }

    Timer {
        property var steps: [["eleven", "plano", 8], ["gotas", "gotas", 8], ["crystal", "plano", 16],
                             ["other", "gotas", 0]]
        property int step: 0
        property int ticks: 0
        interval: 40
        repeat: true
        running: true
        onTriggered: {
            if (step === steps.length) {
                Qt.quit();
                return;
            }
            const [name, style, radius] = steps[step];
            Theme.themeName = name === "other" ? "retro-terminal"
                : name === "crystal" ? "crystalshell" : "eleven";
            Theme.barStyle = style;
            // The theme file reloads asynchronously after a switch.
            if (host.backdropArea.width !== 800 || (Theme.panelRadius !== radius && ++ticks < 100))
                return;
            measure(name);
            step++;
        }
    }
}
""", encoding="utf-8")
            env = {**os.environ, "HOME": directory, "QT_QPA_PLATFORM": "offscreen",
                   "QT_QPA_PLATFORMTHEME": "generic", "QT_QUICK_BACKEND": "software",
                   "XDG_RUNTIME_DIR": directory, "XDG_CACHE_HOME": directory,
                   "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                env=env, timeout=15,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop"):
                self.assertNotIn(error, output)
            reports = {}
            for line in output.splitlines():
                if "FLOATING " in line:
                    name, payload = line.split("FLOATING ", 1)[1].split(" ", 1)
                    reports[name] = json.loads(payload)

            for name in ("eleven", "gotas"):
                with self.subTest(theme=name):
                    report = reports[name]
                    # 800x600, 48 px bar, 248x156 panel (close button strip included): next to its control,
                    # 12 px away from bar and edges.
                    self.assertEqual(report["look"]["gap"], 12)
                    self.assertEqual(report["top"], [12, 60, 248, 156])
                    self.assertEqual(report["bottom"], [12, 384, 248, 156])
                    self.assertEqual(report["left"], [60, 12, 248, 156])
                    self.assertEqual(report["right"], [492, 12, 248, 156])
                    self.assertEqual(report["look"]["close"], [28, 28, 4, 4])
                    self.assertEqual(report["menus"], report["anchored"])
                    self.assertEqual(report["centered"], [276, 222, 248, 156])
                    self.assertEqual(report["anchored"], [[176, 60, 248, 156], [176, 384, 248, 156],
                                                          [60, 222, 248, 156], [492, 222, 248, 156]])
                    self.assertEqual(report["farEnd"], [[540, 60, 248, 156], [540, 384, 248, 156],
                                                        [60, 432, 248, 156], [492, 432, 248, 156]])
                    self.assertEqual(report["look"]["radius"], 8)
                    self.assertGreater(report["look"]["shadows"], 0)
                    outline = report["look"]["outline"]
                    self.assertEqual((outline["width"], outline["accent"]), (1, False))
                    self.assertLess(outline["spread"], 0.05)

            # 800x600, 48 px bar, 256x164 panel: under its control, 8 px away from bar and edges.
            crystal = reports["crystal"]
            self.assertEqual(crystal["look"]["gap"], 8)
            self.assertEqual(crystal["look"]["radius"], 16)
            self.assertEqual(crystal["top"], [8, 56, 256, 164])
            self.assertEqual(crystal["bottom"], [8, 380, 256, 164])
            self.assertEqual(crystal["left"], [56, 8, 256, 164])
            self.assertEqual(crystal["right"], [488, 8, 256, 164])
            self.assertEqual(crystal["look"]["close"], [28, 28, 8, 8])
            self.assertEqual(crystal["menus"], crystal["anchored"])
            self.assertEqual(crystal["centered"], [272, 218, 256, 164])
            self.assertEqual(crystal["anchored"], [[172, 56, 256, 164], [172, 380, 256, 164],
                                                   [56, 218, 256, 164], [488, 218, 256, 164]])
            self.assertEqual(crystal["farEnd"], [[536, 56, 256, 164], [536, 380, 256, 164],
                                                 [56, 428, 256, 164], [488, 428, 256, 164]])
            # Too wide for both margins: centred. Wider than the screen: cut to it.
            self.assertEqual(crystal["tight"], [4, 792])
            self.assertEqual(crystal["wide"], [0, 800])
            self.assertGreater(crystal["look"]["shadows"], 0)
            outline = crystal["look"]["outline"]
            self.assertEqual((outline["width"], outline["accent"]), (1, False))
            self.assertLess(outline["spread"], 0.05)

            other = reports["other"]
            self.assertEqual(other["look"]["gap"], 8)
            self.assertEqual(other["top"], [0, 56, 240, 149])
            self.assertEqual(other["bottom"], [0, 395, 240, 149])
            self.assertEqual(other["left"], [56, 0, 240, 149])
            self.assertEqual(other["look"]["close"], [28, 28, 1, 1])
            self.assertEqual(other["menus"], other["anchored"])
            self.assertEqual(other["centered"], [280, 225.5, 240, 149])
            self.assertEqual(other["look"]["shadows"], 0)
            self.assertEqual((other["look"]["outline"]["width"], other["look"]["outline"]["accent"]), (1, True))

    @unittest.skipUnless(QS, "quickshell requerido para probar la entrada de los paneles")
    def test_quickshell_panels_animate_in_only_on_eleven_and_crystal(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shell = root / "shell"
            shell.mkdir()
            (shell / "core").symlink_to(ROOT / "shell/core", target_is_directory=True)
            (shell / "ui").symlink_to(ROOT / "shell/ui", target_is_directory=True)
            (root / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            (root / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            (shell / "ProbeHost.qml").write_text(probe_host(), encoding="utf-8")
            (shell / "TestPanel.qml").write_text("""
import QtQuick

Item {
    required property var settings
    required property var screen
    required property var services
    implicitWidth: 240
    implicitHeight: 120
}
""", encoding="utf-8")
            (shell / "shell.qml").write_text("""
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    property var report: ({})

    ProbeHost { id: host; services: ({}) }

    // [opacity, shift from the final spot along x, along y, geometry x, geometry y]
    function state() {
        const box = host.panelContainer;
        const drawn = box.mapToItem(box.parent, 0, 0);
        return [box.opacity, drawn.x - box.x, drawn.y - box.y, box.x, box.y];
    }

    function open(position, along, edge) {
        host.close();
        host.toggle({id: "test", panel: Qt.resolvedUrl("TestPanel.qml"), settings: {}},
                    Quickshell.screens[0], along, edge, position);
    }

    Timer {
        property var steps: [
            ["eleven", "eleven", true, "top"], ["crystal", "crystalshell", true, "bottom"],
            ["left", "eleven", true, "left"], ["right", "crystalshell", true, "right"],
            ["disabled", "eleven", false, "top"], ["other", "retro-terminal", true, "top"]]
        property int step: 0
        property int phase: 0
        interval: 300
        repeat: true
        running: true
        onTriggered: {
            if (step === steps.length) {
                console.log("ENTRY " + JSON.stringify(root.report));
                Qt.quit();
                return;
            }
            const [name, theme, enabled, position] = steps[step];
            if (phase === 0) {
                // The theme file reloads asynchronously: open on the next tick.
                Theme.themeName = theme;
                Theme.panelAnimation = enabled;
                phase = 1;
            } else if (phase === 1) {
                root.open(position, 40, position === "bottom" ? 500 : position === "right" ? 700 : 60);
                root.report[name] = {start: root.state()};
                phase = 2;
            } else {
                root.report[name].end = root.state();
                host.close();
                // Without animation the panel is unloaded in the same call.
                root.report[name].unloaded = host.panelItem === null && !host.panelContainer.visible;
                phase = 0;
                step++;
            }
        }
    }
}
""", encoding="utf-8")
            env = {**os.environ, "HOME": directory, "QT_QPA_PLATFORM": "offscreen",
                   "QT_QPA_PLATFORMTHEME": "generic", "QT_QUICK_BACKEND": "software",
                   "XDG_RUNTIME_DIR": directory, "XDG_CACHE_HOME": directory,
                   "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                env=env, timeout=15,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop"):
                self.assertNotIn(error, output)
            report = json.loads(next(line.split("ENTRY ", 1)[1]
                                     for line in output.splitlines() if "ENTRY " in line))
            # Sign of the first offset along x and y: every panel comes out of its bar.
            directions = {"eleven": (0, -1), "crystal": (0, 1), "left": (-1, 0), "right": (1, 0)}
            for name, expected in directions.items():
                with self.subTest(animated=name):
                    start, end = report[name]["start"], report[name]["end"]
                    self.assertLess(start[0], 1)
                    signs = tuple((value > 0) - (value < 0) for value in start[1:3])
                    self.assertEqual(signs, expected)
                    self.assertEqual(end[:3], [1, 0, 0])
                    # The geometry itself never moves.
                    self.assertEqual(start[3:], end[3:])
                    # Animated panels stay loaded until they have left.
                    self.assertFalse(report[name]["unloaded"])
            for name in ("disabled", "other"):
                with self.subTest(still=name):
                    self.assertEqual(report[name]["start"][:3], [1, 0, 0])
                    self.assertTrue(report[name]["unloaded"])

    @unittest.skipUnless(QS, "quickshell requerido para probar la salida de los paneles")
    def test_quickshell_panels_animate_out_before_unloading(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shell = root / "shell"
            shell.mkdir()
            (shell / "core").symlink_to(ROOT / "shell/core", target_is_directory=True)
            (shell / "ui").symlink_to(ROOT / "shell/ui", target_is_directory=True)
            (root / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            (root / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            # The probe needs the window and the animation, which have no public handle.
            host = probe_host().replace(
                "    readonly property Item panelItem:",
                "    readonly property var window: backdrop\n"
                "    readonly property var motion: entrance\n"
                "    readonly property Item panelItem:",
            )
            (shell / "ProbeHost.qml").write_text(host, encoding="utf-8")
            (shell / "TestPanel.qml").write_text("""
import QtQuick

Item {
    required property var settings
    required property var screen
    required property var services
    property int presses: 0
    implicitWidth: 240
    implicitHeight: 120
    Keys.onPressed: presses++
}
""", encoding="utf-8")
            (shell / "shell.qml").write_text("""
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    property var report: ({})
    property var item: null
    property int hides: 0
    property int step: 0

    ProbeHost { id: host; services: ({}) }

    Connections {
        target: host.window
        function onVisibleChanged() {
            if (!host.window.visible)
                root.hides++;
        }
    }

    function open(id) {
        host.toggle({id: id, panel: Qt.resolvedUrl("TestPanel.qml"), settings: {}},
                    Quickshell.screens[0], 40, 60, "top");
    }

    // [opacity, shift from the final spot along x, along y, geometry x, geometry y]
    function state() {
        const box = host.panelContainer;
        const drawn = box.mapToItem(box.parent, 0, 0);
        return [box.opacity, drawn.x - box.x, drawn.y - box.y, box.x, box.y];
    }

    function now() {
        return {open: host.isOpen, entry: host.entry?.id ?? null, loaded: host.panelItem !== null,
            visible: host.panelContainer.visible, window: host.window.visible, drawn: state()};
    }

    property var steps: [
        [400, () => Theme.themeName = "eleven"],
        [400, () => open("a")],
        [400, () => {
            report.opened = now();
            host.press(Qt.Key_A);
            report.keysOpen = host.panelItem.presses;
            item = host.panelItem;
            // A slow exit leaves room to look at it half way.
            host.motion.animation.duration = 1000;
            host.close();
            report.leaving = now();
            report.leaving.same = host.panelItem === item;
            host.press(Qt.Key_B);
            report.keysLeaving = item.presses;
        }],
        [500, () => {
            // Closing again, as IPC may, neither snaps nor restarts the exit.
            host.close();
            host.press(Qt.Key_Escape);
            report.midway = now();
        }],
        [900, () => {
            report.left = now();
            // Still slow: the next steps leave each entrance time to finish.
            open("a");
        }],
        [1300, () => host.close()],
        [500, () => {
            item = host.panelItem;
            report.turning = now();
            hides = 0;
            open("a");
            report.reopened = now();
            report.reopened.fresh = host.panelItem !== item;
            host.press(Qt.Key_C);
            report.keysReopened = host.panelItem.presses;
        }],
        [1300, () => {
            report.settled = now();
            report.hides = hides;
            host.close();
        }],
        [500, () => {
            host.motion.animation.duration = 150;
            open("b");
            report.switched = now();
        }],
        [400, () => {
            report.switchedEnd = now();
            host.startMenuPosition = "center";
            open("startmenu");
        }],
        [400, () => {
            report.centered = now();
            host.motion.animation.duration = 1000;
            host.close();
        }],
        [500, () => {
            report.centeredLeaving = now();
            host.unload();
            report.unloaded = now();
        }],
        [100, () => {
            Theme.panelAnimation = false;
            open("a");
            host.close();
            report.still = now();
            console.log("EXIT " + JSON.stringify(report));
            Qt.quit();
        }]
    ]

    Timer {
        running: true
        interval: root.steps[0][0]
        onTriggered: {
            root.steps[root.step][1]();
            if (++root.step < root.steps.length) {
                interval = root.steps[root.step][0];
                restart();
            }
        }
    }
}
""", encoding="utf-8")
            env = {**os.environ, "HOME": directory, "QT_QPA_PLATFORM": "offscreen",
                   "QT_QPA_PLATFORMTHEME": "generic", "QT_QUICK_BACKEND": "software",
                   "XDG_RUNTIME_DIR": directory, "XDG_CACHE_HOME": directory,
                   "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                env=env, timeout=25,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("WARN scene", "ReferenceError", "TypeError", "Binding loop"):
                self.assertNotIn(error, output)
            report = json.loads(next(line.split("EXIT ", 1)[1]
                                     for line in output.splitlines() if "EXIT " in line))

            opened = report["opened"]
            self.assertEqual(opened["drawn"][:3], [1, 0, 0])
            self.assertEqual(report["keysOpen"], 1)

            # Closed for the shell at once, but still drawn and without the keyboard.
            leaving = report["leaving"]
            self.assertEqual((leaving["open"], leaving["entry"]), (False, None))
            self.assertEqual((leaving["loaded"], leaving["visible"], leaving["window"], leaving["same"]),
                             (True, True, True, True))
            self.assertEqual(report["keysLeaving"], 1)

            # The entrance backwards: fading and returning to its edge.
            midway = report["midway"]
            opacity, shift_x, shift_y = midway["drawn"][:3]
            self.assertTrue(0 < opacity < 1, opacity)
            self.assertEqual(shift_x, 0)
            self.assertLess(shift_y, 0)
            self.assertEqual(midway["drawn"][3:], opened["drawn"][3:])

            left = report["left"]
            self.assertEqual((left["loaded"], left["visible"], left["window"]), (False, False, False))

            # Reopening turns the fade around without unmapping the window.
            reopened = report["reopened"]
            self.assertEqual((reopened["open"], reopened["window"], reopened["fresh"]), (True, True, True))
            self.assertAlmostEqual(reopened["drawn"][0], report["turning"]["drawn"][0])
            self.assertGreater(reopened["drawn"][0], 0)
            self.assertEqual(report["keysReopened"], 1)
            settled = report["settled"]
            self.assertEqual((settled["open"], settled["loaded"], settled["drawn"][:3]), (True, True, [1, 0, 0]))
            self.assertEqual(report["hides"], 0)

            # Another panel replaces the leaving one and enters from the start.
            self.assertEqual(report["switched"]["entry"], "b")
            self.assertLess(report["switched"]["drawn"][0], 0.05)
            self.assertEqual(report["switchedEnd"]["drawn"][:3], [1, 0, 0])

            # A centred panel leaves from where it was.
            self.assertEqual(report["centeredLeaving"]["drawn"][3:], report["centered"]["drawn"][3:])

            for name in ("unloaded", "still"):
                with self.subTest(immediate=name):
                    self.assertEqual((report[name]["loaded"], report[name]["window"]), (False, False))

    def test_no_qml_parameter_with_a_default_value_has_a_type_annotation(self):
        # One criterion for every QML file: Qt rejects `name: type = value` ("Type annotations on default
        # parameters are not supported", also checked in the real-Theme probe below), so a parameter
        # with a default is never annotated. The other parameters and the return type may be
        # (`function run(action: string, value = ""): void`), which is what tests rely on when they
        # extract methods with `): type {`.
        files = sorted([*ROOT.glob("shell/**/*.qml"), *ROOT.glob("tests/smoke/**/*.qml")])
        self.assertGreater(len(files), 50)
        found = []
        for path in files:
            text = path.read_text(encoding="utf-8")
            for line, parameter in annotated_defaults(text):
                found.append(f"{path.relative_to(ROOT)}:{line}: {parameter}")
        self.assertEqual(found, [])

    def test_the_annotated_default_finder_tells_the_two_forms_apart(self):
        text = (
            "function a(x: int = 1) {}\n"
            "function b(x, y: string = \")\") {}\n"
            "function c(x: var, y = foo(1, 2)): void {}\n"
            "function d(x = {a: 1}, y: bool = false): bool {}\n"
            "function (z: real = 0.5) {}\n"
            "function ok(x: var, y: bool, z = \"a: b\", w = null): string {}\n"
            "function e(\n    x: int,\n    y: int = 2\n) {}\n"
            "property var f: (b: string = \"\") => b\n"
            "property var g: (a: int, b = 1): int => a\n"
            "property var h: (a: int, b: int = 1): int => a\n"
            "property var i: x => x\n"
            "property var j: foo(a: int = 1)\n"
            "// function k(x: int = 1) {}\n"
            "/* function l(x: int = 1) {} */ function m(x = 1 /* y: int = 2 */) {}\n"
            "function n(x = \"// y: int = 3\", y = 1) {} // it's a comment\n"
            "function o(x: int = 1) {}\n"
        )
        self.assertEqual(annotated_defaults(text), [
            (1, "x: int = 1"), (2, 'y: string = ")"'), (4, "y: bool = false"), (5, "z: real = 0.5"),
            (7, "y: int = 2"), (11, 'b: string = ""'), (13, "b: int = 1"), (19, "x: int = 1"),
        ])

    def test_the_scanner_reads_regular_expression_literals_as_neither_strings_nor_comments(self):
        # A quote or a `/*` inside a regex literal must not open a string or a comment (which would hide or
        # invent the signatures after it), while a `/` that divides must not open a regex.
        text = (
            "function a(x = /'/, y: int = 1) {}\n"
            "function b(x = /\\/\\*/, y: int = 2) {}\n"
            "function c(x = /[/\"]/g, y: int = 3) {}\n"
            "function d(x = \"s\".replace(/\"/g, ''), y: int = 4) {}\n"
            "function e(x = 8 / 2, y = 4 / 2, z: int = 5) {}\n"
            "function f(x = (1) / 2, y = a[0] / 2, z: int = 6) { return /'/.test(x) }\n"
            "function g(x = /a/ /* y: int = 7 */, y: int = 8) {} // /'/\n"
            "function h(x = 1, y = count++ / 2, z: int = 9) {}\n"
            "function i(x = 1 / 2 // c'\n, y: int = 10) {}\n"
            "function j(x = 1 /*/ y: int = 11 */, y: int = 12) {}\n"
        )
        self.assertEqual([parameter for _, parameter in annotated_defaults(text)], [
            "y: int = 1", "y: int = 2", "y: int = 3", "y: int = 4", "z: int = 5", "z: int = 6", "y: int = 8",
            "z: int = 9", "y: int = 10", "y: int = 12",
        ])
        self.assertEqual([line for line, _ in annotated_defaults(text)], [1, 2, 3, 4, 5, 6, 7, 8, 9, 11])

    def test_the_scanner_blanks_comments_but_not_regular_expressions(self):
        self.assertEqual(
            blank_comments("a = /'/ // it's\nb = /\\/\\*/ /* c */ + 1\n"),
            "a = /'/ " + " " * len("// it's") + "\nb = /\\/\\*/ " + " " * len("/* c */") + " + 1\n",
        )
        self.assertEqual(
            blank_comments("x / 2 // c\ny = a / b / c"),
            "x / 2 " + " " * len("// c") + "\ny = a / b / c",
        )
        # `/*/` opens a comment that its own `/` does not close: the `*/` must be searched after the opener.
        self.assertEqual(blank_comments("a /*/ x */ b"), "a " + " " * len("/*/ x */") + " b")
        self.assertEqual(split_outside("/,/, a, /[,]/, 2", ","), ["/,/", " a", " /[,]/", " 2"])
        self.assertEqual([char for _, char, _ in outside_strings("a = /[(]/ b")], ["a", " ", "=", " ", " ", "b"])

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
        self.assertIn("border.width: Theme.floatingPanels ? 1 : Theme.borderWidth", panel_body)
        self.assertIn("border.color: Theme.floatingPanels ? Theme.panelOutline : Theme.accent", panel_body)
        smoke = (ROOT / "tests/smoke/shell.qml").read_text(encoding="utf-8")
        self.assertNotIn("PopupWindow", smoke)

    @unittest.skipUnless(QS, "quickshell requerido para probar PanelHost")
    def test_quickshell_panels_have_no_blur_property_and_no_glass_window(self):
        # The real Theme and the real PanelHost (only its window type is swapped): the panels are one
        # opaque window, with no blur setting in the theme and no second window behind the panel.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shell = root / "shell"
            shell.mkdir()
            (shell / "core").symlink_to(ROOT / "shell/core", target_is_directory=True)
            (shell / "ui").symlink_to(ROOT / "shell/ui", target_is_directory=True)
            (root / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            (root / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            (shell / "ProbeHost.qml").write_text(probe_host(), encoding="utf-8")
            (shell / "TestPanel.qml").write_text("""
import QtQuick

Item {
    required property var settings
    required property var screen
    required property var services
    implicitWidth: 240
    implicitHeight: 120
}
""", encoding="utf-8")
            (shell / "shell.qml").write_text("""
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    QtObject { id: appearance; property bool running: false }

    ProbeHost {
        id: host
        services: ({appearance})
    }

    function report() {
        const keys = [];
        for (const key in Theme)
            keys.push(key);
        host.toggle({id: "probe", settings: {}, panel: Qt.resolvedUrl("TestPanel.qml")},
                    Quickshell.screens[0], 100, 30, "top");
        return {blur: Theme.panelBlur === undefined, blurry: keys.filter(key => /blur/i.test(key)),
                open: host.isOpen, themeKeys: keys.length};
    }

    // Every path ends the process: a failure is reported, never left running.
    Timer {
        interval: 200
        running: true
        onTriggered: {
            try {
                console.log("GLASS " + JSON.stringify(root.report()));
            } catch (error) {
                console.log("GLASS_ERROR " + error);
            }
            Qt.quit();
        }
    }

    Timer {
        interval: 8000
        running: true
        onTriggered: {
            console.log("GLASS_ERROR watchdog");
            Qt.exit(1);
        }
    }
}
""", encoding="utf-8")
            env = {**os.environ, "HOME": directory, "QT_QPA_PLATFORM": "offscreen",
                   "QT_QPA_PLATFORMTHEME": "generic", "QT_QUICK_BACKEND": "software",
                   "XDG_RUNTIME_DIR": directory, "XDG_CACHE_HOME": directory,
                   "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            try:
                result = run_in_group(
                    [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                    env=env, timeout=20,
                )
            except subprocess.TimeoutExpired as error:
                self.fail(f"Panel probe timed out\n{error.stdout!r}\n{error.stderr!r}")
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertNotIn("GLASS_ERROR", output)
            for error in ("ReferenceError", "TypeError", "Binding loop"):
                self.assertNotIn(error, output)
            report = json.loads(next(line.split("GLASS ", 1)[1]
                                     for line in output.splitlines() if "GLASS " in line))
            self.assertTrue(report["open"], report)
            # Enumerating the singleton must really list its properties, or the next check proves nothing.
            self.assertGreater(report["themeKeys"], 20, report)
            self.assertTrue(report["blur"], "Theme tiene una propiedad panelBlur")
            self.assertEqual(report["blurry"], [])
            self.assertEqual(probe_host().count("FloatingWindow {"), 1,
                             "el panel es una sola ventana, sin ventana de cristal")
        # The window type is swapped above, so the layer-shell namespace is checked on the real file.
        source = (ROOT / "shell/core/PanelHost.qml").read_text(encoding="utf-8")
        self.assertNotIn("swayshell-panel-glass", source)
        self.assertNotIn("panelBlur", source)
        self.assertEqual(source.count("PanelWindow {"), 1)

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
            # Start imports the settings panel ("../settings"): the partial tree must carry that directory too.
            (menu.parent / "settings").symlink_to(ROOT / "shell/modules/settings", target_is_directory=True)
            (root / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            (root / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)

            (shell / "ProbeHost.qml").write_text(probe_host(), encoding="utf-8")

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
                    root.require(host.panelContainer.width === 240 && host.panelContainer.height === 149,
                                 "unexpected panel size: " + host.panelContainer.width + "x" + host.panelContainer.height);
                    host.click(host.panelContainer, 10, 10);
                    root.require(host.isOpen, "clicking inside panel must not close it");
                    host.panelItem.dynamicHeight = 260;
                    root.require(host.panelContainer.height === 289 && host.panelContainer.visible && host.isOpen,
                                 "panel did not resize dynamically");
                    host.click(host.backdropArea, 5, 5);
                    phase = 2;
                }} else if (phase === 2 && !host.isOpen) {{
                    root.require(!host.panelContainer.visible && host.panelItem === null,
                                 "closing did not hide and unload panel");
                    for (const [position, along, edge, x, y] of [
                        ["left", 585, 36, 36, 451],
                        ["right", 15, 764, 524, 0],
                        ["bottom", 15, 564, 0, 415],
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
                    root.require(host.panelContainer.x === 280 && host.panelContainer.y === 225.5,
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
            result = run_in_group(
                [QS, "-p", str(shell / "shell.qml"), "--no-color", "--verbose"],
                env=env, timeout=12,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("PANELHOST_PASSED", output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Cannot assign", "Unable to assign",
                          "is not available", "Type annotations on default parameters are not supported"):
                self.assertNotIn(error, output)


if __name__ == "__main__":
    unittest.main()
