import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.probe_process import run_in_group

QS = shutil.which("quickshell") or shutil.which("qs")
MODULES = ("gpu", "cpu", "memory", "bluetooth", "network", "audio", "brightness")


class BarModulesThemeTests(unittest.TestCase):
    def test_module_colors_and_opacity_come_from_theme(self):
        for module in MODULES:
            for path in (ROOT / "shell/modules" / module).glob("*.qml"):
                source = path.read_text(encoding="utf-8")
                with self.subTest(module=module, file=path.name):
                    bindings = re.findall(r"\b(?:color|opacity):\s*([^\n;}]+(?:\n[ \t]+[?:][^\n;}]+)*)", source)
                    for binding in bindings:
                        self.assertNotRegex(binding, r"""["'](?:#[\da-fA-F]{3,8}|[a-zA-Z]+)["']""")
                        self.assertNotRegex(binding, r"\b(?:Qt|QColor)\.(?:rgba?|hs[lv]a?|color)\(")
                        if not re.fullmatch(r"[01]", binding.strip()):
                            self.assertIn("Theme.", binding)

    @unittest.skipUnless(QS, "quickshell requerido para probar los módulos de barra")
    def test_widgets_and_panels_follow_live_theme_and_background_modes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shell = root / "shell"
            shell.mkdir()
            for name in ("core", "ui", "modules"):
                (shell / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            for name in ("themes", "i18n"):
                (root / name).symlink_to(ROOT / name, target_is_directory=True)
            # The offscreen platform cannot create layer-shell windows.
            host = (ROOT / "shell/core/PanelHost.qml").read_text(encoding="utf-8")
            host = host.replace('import "BarGeometry.js"', 'import "core/BarGeometry.js"')
            host = host.replace("import Quickshell.Wayland\n", "")
            host = host.replace("PanelWindow {", "FloatingWindow {")
            start = host.index("        anchors { top:")
            end = host.index("        color: Theme.clear", start)
            host = host[:start] + "        implicitWidth: 800\n        implicitHeight: 600\n" + host[end:]
            (shell / "ProbeHost.qml").write_text(host, encoding="utf-8")
            probe = PROBE.replace("MODULE_IDS", json.dumps(MODULES))
            probe = probe.replace("MODULES_URL", json.dumps((shell / "modules").as_uri()))
            (shell / "shell.qml").write_text(probe, encoding="utf-8")
            env = {**os.environ, "HOME": directory, "QT_QPA_PLATFORM": "offscreen",
                   "QT_QPA_PLATFORMTHEME": "generic", "QT_QUICK_BACKEND": "software",
                   "XDG_RUNTIME_DIR": directory, "XDG_CACHE_HOME": directory,
                   "XDG_CONFIG_HOME": directory}
            for key in ("WAYLAND_DISPLAY", "SWAYSOCK", "I3SOCK"):
                env.pop(key, None)
            result = run_in_group(
                [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                env=env, timeout=15,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ERROR:", "ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
                self.assertNotIn(error, output)
            snapshots = {
                module: samples
                for module, samples in (json.loads(line.split("MODULE_THEME ", 1)[1])
                                        for line in output.splitlines() if "MODULE_THEME " in line)
            }
            self.assertEqual(set(snapshots), set(MODULES))
            for name, samples in snapshots.items():
                with self.subTest(module=name):
                    retro, solid, glass, transparent = samples
                    for state in samples:
                        self.assertEqual(state["widgetInk"], state["themeBarInk"])
                        self.assertEqual(state["frame"], state["themeFrame"])
                        self.assertEqual(state["outline"], state["themeAccent"])
                        self.assertTrue(state["contentThemed"])
                    self.assertNotEqual(retro["widgetInk"], solid["widgetInk"])
                    self.assertNotEqual(retro["frame"], solid["frame"])
                    self.assertNotEqual(retro["outline"], solid["outline"])
                    self.assertLess(retro["radius"], solid["radius"])
                    # The asked level (panel, bar) is cut to the contrast limit of the theme.
                    def cut(asked_percent, limit):
                        return 1 - min(asked_percent, limit) / 100

                    for state, panel_alpha, bar_alpha in (
                        (solid, 1, 1),
                        (glass, cut(20, glass["panelLimit"]), cut(40, glass["barLimit"])),
                        (transparent, cut(28, transparent["panelLimit"]), cut(70, transparent["barLimit"])),
                    ):
                        self.assertAlmostEqual(state["panelAlpha"], panel_alpha, places=3)
                        self.assertAlmostEqual(state["barAlpha"], bar_alpha, places=3)
                    # The limit belongs to the theme, not to the mode.
                    self.assertEqual(glass["panelLimit"], transparent["panelLimit"])
                    self.assertEqual(glass["barLimit"], transparent["barLimit"])
                    limit = glass["panelLimit"]
                    # The inset fill follows the panel level: the same when the limit cuts both asked levels
                    # (20 and 28 %) to the same value, thinner in transparent mode when it leaves them apart.
                    if min(20, limit) == min(28, limit):
                        self.assertAlmostEqual(transparent["insetAlpha"], glass["insetAlpha"], places=3)
                        self.assertAlmostEqual(transparent["composedAlpha"], glass["composedAlpha"], places=3)
                    else:
                        self.assertLess(transparent["insetAlpha"], glass["insetAlpha"])
                        self.assertLess(transparent["composedAlpha"], glass["composedAlpha"])
                    # Even the filled controls must let the desktop show through, unless the theme allows no glass.
                    for state in (glass, transparent):
                        if limit > 0:
                            self.assertLess(state["composedAlpha"], 1)
                        else:
                            self.assertAlmostEqual(state["composedAlpha"], 1, places=3)

    @unittest.skipUnless(QS, "quickshell requerido para probar la marca de estado")
    def test_bar_button_state_ink_and_mark_under_the_focus_in_the_real_qml(self):
        # Loads IconButton and the modules that pass a state ink through contentColor (temperature, battery,
        # vpn) and gives each the focus, which puts it on barHover like the pointer does. Where the ink does
        # not read there, the caption takes the foreground and a mark of its own form shows; where it reads,
        # the ink stays and nothing is drawn; the muted state never has a mark.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shell = root / "shell"
            shell.mkdir()
            for name in ("core", "ui", "modules"):
                (shell / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            for name in ("themes", "i18n"):
                (root / name).symlink_to(ROOT / name, target_is_directory=True)
            (shell / "shell.qml").write_text(
                MARK_PROBE.replace("MODULES_URL", json.dumps((shell / "modules").as_uri())), encoding="utf-8")
            env = {**os.environ, "HOME": directory, "QT_QPA_PLATFORM": "offscreen",
                   "QT_QPA_PLATFORMTHEME": "generic", "QT_QUICK_BACKEND": "software",
                   "XDG_RUNTIME_DIR": directory, "XDG_CACHE_HOME": directory,
                   "XDG_CONFIG_HOME": directory}
            for key in ("WAYLAND_DISPLAY", "SWAYSOCK", "I3SOCK"):
                env.pop(key, None)
            result = run_in_group([QS, "-p", str(shell / "shell.qml"), "--no-color"], env=env, timeout=30)
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ERROR:", "ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
                self.assertNotIn(error, output)
            samples = [json.loads(line.split("MARK_PROBE ", 1)[1])
                       for line in output.splitlines() if "MARK_PROBE " in line]
        expected_shapes = {"warning": "single", "critical": "double", "urgent": "double", "accent": "dot",
                           "muted": "", "foreground": "", "temperature warning": "single",
                           "temperature critical": "double", "battery critical": "double",
                           "vpn connecting": "single", "vpn active": "dot"}
        self.assertEqual({sample["name"] for sample in samples}, set(expected_shapes))
        marked = {}
        for sample in samples:
            name, theme = sample["name"], sample["theme"]
            with self.subTest(button=name, theme=theme):
                self.assertEqual(sample["shape"], expected_shapes[name])
                # Without the pointer or the focus nothing is drawn and the caption keeps its ink.
                self.assertFalse(sample["idle"]["hovered"])
                self.assertFalse(sample["idle"]["marked"])
                self.assertEqual(sample["idle"]["caption"], sample["ink"])
                focused = sample["focused"]
                self.assertEqual(focused["marked"], sample["shape"] != "" and not sample["fits"]
                                 and sample["ink"] != sample["foreground"])
                self.assertEqual(focused["markVisible"], focused["marked"])
                if focused["marked"]:
                    marked.setdefault(name, set()).add(theme)
                    # The ink gives way to the foreground and the mark has its own form and a visible size.
                    self.assertEqual(focused["caption"], sample["foreground"])
                    self.assertGreater(focused["markWidth"], 0)
                    self.assertGreater(focused["markHeight"], 0)
                    self.assertEqual(focused["lines"], {"single": 1, "double": 2, "dot": 1}[sample["shape"]])
                    self.assertEqual(focused["lineColor"], sample["foreground"])
                    self.assertEqual(focused["dot"], sample["shape"] == "dot")
                else:
                    self.assertEqual(focused["caption"], sample["ink"] if sample["fits"] else sample["foreground"])
                    self.assertEqual(focused["lines"], 0)
        # The cases the review measured: in these themes warning and critical do not read, yet differ in form.
        for name in ("warning", "critical", "temperature warning", "temperature critical"):
            self.assertTrue({"eleven light", "eleven dark"} <= marked.get(name, set()), name)
        self.assertEqual(marked.get("muted", set()), set())
        self.assertEqual(marked.get("foreground", set()), set())


MARK_PROBE = """
import QtQuick
import Quickshell
import qs.core
import qs.ui

ShellRoot {
    id: root
    readonly property var themes: [["eleven", "light"], ["eleven", "dark"], ["cielo", "light"], ["cielo", "dark"]]
    readonly property var cases: [
        {name: "warning", button: warning}, {name: "critical", button: critical}, {name: "urgent", button: urgent},
        {name: "accent", button: accent}, {name: "muted", button: muted}, {name: "foreground", button: plain},
        {name: "temperature warning", loader: tempWarning}, {name: "temperature critical", loader: tempCritical},
        {name: "battery critical", loader: battery}, {name: "vpn connecting", loader: vpnConnecting},
        {name: "vpn active", loader: vpnActive}
    ]

    FloatingWindow {
        implicitWidth: 700
        implicitHeight: 300
        // Offscreen the pointer rests at the corner of the window: no button may sit there, or it would
        // be under the pointer in the sample taken "without the pointer".
        Column {
            x: 100
            y: 100
            Row {
                IconButton { id: warning; compact: true; label: "A"; contentColor: Theme.warning }
                IconButton { id: critical; compact: true; label: "B"; contentColor: Theme.critical }
                IconButton { id: urgent; compact: true; label: "C"; urgent: true }
                IconButton { id: accent; compact: true; label: "D"; contentColor: Theme.accent }
                IconButton { id: muted; compact: true; label: "E"; contentColor: Theme.muted }
                IconButton { id: plain; compact: true; label: "F" }
            }
            Row {
                Loader { id: tempWarning; Component.onCompleted: setSource(MODULES_URL + "/temperature/Widget.qml", root.props({temperature: {available: true, severity: "warning"}})) }
                Loader { id: tempCritical; Component.onCompleted: setSource(MODULES_URL + "/temperature/Widget.qml", root.props({temperature: {available: true, severity: "critical"}})) }
                Loader { id: battery; Component.onCompleted: setSource(MODULES_URL + "/battery/Widget.qml", root.props({battery: {available: true, percent: 5, entries: [{status: "Discharging"}]}})) }
                Loader { id: vpnConnecting; Component.onCompleted: setSource(MODULES_URL + "/vpn/Widget.qml", root.props({vpn: {iconState: "connecting"}})) }
                Loader { id: vpnActive; Component.onCompleted: setSource(MODULES_URL + "/vpn/Widget.qml", root.props({vpn: {iconState: "active"}})) }
            }
        }
    }

    function props(services) {
        return {settings: ({}), screen: null, services: services, hasPanel: true, showText: true, text: "X"};
    }

    function descendants(item) {
        return [item].concat(...item.children.map(child => descendants(child)));
    }

    function buttonOf(entry) {
        if (entry.button)
            return entry.button;
        return entry.loader.item ? descendants(entry.loader.item).find(it => it.stateShape !== undefined) : null;
    }

    function look(button) {
        const items = descendants(button);
        const mark = items.find(it => it.objectName === "stateMark");
        const lines = items.filter(it => it.objectName.startsWith("mark") && it.visible);
        return {
            hovered: button.hovered, marked: button.stateMarked, caption: items.find(it => it.objectName === "caption").color.toString(),
            markVisible: mark.visible && mark.width > 0 && mark.height > 0, markWidth: mark.width,
            markHeight: mark.height, lines: mark.visible ? lines.length : 0,
            lineColor: lines.length > 0 ? lines[0].color.toString() : "",
            dot: mark.visible && lines.length === 1 && lines[0].width === lines[0].height
        };
    }

    Timer {
        interval: 60
        repeat: true
        running: true
        property int theme: 0
        property int entry: 0
        property int phase: 0
        property int ticks: 0
        onTriggered: {
            try {
                if (++ticks > 400)
                    throw new Error("Tiempo agotado");
                const item = root.cases[entry];
                const button = root.buttonOf(item);
                if (!button)
                    return;
                if (phase === 0) {
                    Theme.themeName = root.themes[theme][0];
                    Theme.panelMode = root.themes[theme][1];
                    Theme.background = {mode: "solid", color: "auto"};
                    phase = 1;
                } else if (phase === 1) {
                    button.focus = false;
                    sample = {idle: root.look(button)};
                    button.forceActiveFocus();
                    phase = 2;
                } else if (button.activeFocus) {
                    sample.focused = root.look(button);
                    const ink = button.stateInk;
                    Object.assign(sample, {
                        name: item.name, theme: root.themes[theme].join(" "), shape: button.stateShape,
                        ink: ink.toString(), foreground: Theme.barForeground.toString(),
                        fits: Theme.barHoverFits(ink)
                    });
                    console.log("MARK_PROBE " + JSON.stringify(sample));
                    phase = 1;
                    if (++entry === root.cases.length) {
                        entry = 0;
                        phase = 0;
                        if (++theme === root.themes.length) {
                            stop();
                            Qt.quit();
                        }
                    }
                }
            } catch (error) {
                console.error(error);
                stop();
                Qt.exit(1);
            }
        }
        property var sample: ({})
    }
}
"""


PROBE = """
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    readonly property var modules: MODULE_IDS
    readonly property var services: ({
        cpu: {available: true, percent: 20, load: [], cores: []},
        gpu: {available: true, percent: 40, cards: [
            {name: "GPU", percent: 40, used: 0, total: 0, temperature: null}]},
        memory: {available: true, snapshot: {percent: 30}},
        bluetooth: {available: true, powered: true, busy: false, devices: [], message: "",
            refreshDevices() {}, watch() {}, unwatch() {}},
        audio: {available: true, sinkReady: false, icon: Icons.glyph("audio-unavailable")},
        brightness: backlight,
        network: network
    })
    QtObject {
        id: backlight
        property bool available: true
        property bool writable: true
        property int percent: 50
    }
    NetworkService { id: network; moduleEnabled: false; available: true }

    function entry(name) {
        return {id: name, widget: MODULES_URL + "/" + name + "/Widget.qml",
            panel: MODULES_URL + "/" + name + "/Panel.qml", settings: {}};
    }

    FloatingWindow {
        implicitWidth: 500
        implicitHeight: 80
        Row {
            Repeater {
                id: widgets
                model: root.modules
                ModuleHost {
                    required property string modelData
                    entry: root.entry(modelData)
                    services: root.services
                    screen: null
                    height: implicitHeight
                }
            }
        }
    }
    ProbeHost { id: panels; services: root.services }

    function descendants(item) {
        return [item].concat(...item.children.map(child => descendants(child)));
    }

    function snapshot(index) {
        const widget = widgets.itemAt(index).widget;
        const caption = descendants(widget).find(it => it.textFormat !== undefined);
        const panel = panels.panelItem;
        const frame = panel.parent.parent;
        const background = frame.children[0];
        const outline = frame.children[frame.children.length - 1];
        const items = descendants(panel);
        const fill = root.modules[index] === "brightness"
            ? items.find(it => it.handle && it.background)?.background
            : root.modules[index] === "network"
                ? items.find(it => it.label === I18n.t("network.tab_hotspot"))
                : items.find(it => it.objectName === "rowBackground");
        const colors = [Theme.surface, Theme.surfaceGlass, Theme.clear].map(color => color.toString());
        return {
            widgetInk: caption.color.toString(), themeBarInk: Theme.barForeground.toString(),
            frame: background.color.toString(), themeFrame: Theme.panelBackground.toString(),
            outline: outline.border.color.toString(), themeAccent: Theme.accent.toString(),
            radius: background.radius, barAlpha: Theme.barBackground.a,
            panelLimit: Theme.glassContrastLimit, barLimit: Theme.barContrastLimit,
            panelAlpha: background.color.a, insetAlpha: fill.color.a,
            composedAlpha: 1 - (1 - background.color.a) * (1 - fill.color.a),
            contentThemed: colors.includes(fill.color.toString())
                || (fill.color.r === Theme.surface.r && fill.color.g === Theme.surface.g
                    && fill.color.b === Theme.surface.b)
        };
    }

    Timer {
        interval: 40
        repeat: true
        running: true
        property int index: 0
        property int step: 0
        property int ticks: 0
        property var samples: []
        onTriggered: {
            try {
                if (++ticks > 170)
                    throw new Error("Tiempo agotado en " + root.modules[index] + " / " + step);
                if (!widgets.itemAt(index)?.wanted)
                    return;
                if (step === 0) {
                    Theme.themeName = "retro-terminal";
                    Theme.panelMode = "dark";
                    Theme.background = {mode: "solid", color: "auto"};
                    panels.toggle(root.entry(root.modules[index]), Quickshell.screens[0], 250, 28, "top");
                } else if (!panels.isOpen) {
                    return;
                } else if (step === 1) {
                    samples.push(root.snapshot(index));
                    Theme.themeName = "cielo";
                    Theme.panelMode = "light";
                } else if (step === 2) {
                    samples.push(root.snapshot(index));
                    Theme.background = {mode: "glass", color: "auto"};
                } else if (step === 3) {
                    samples.push(root.snapshot(index));
                    Theme.background = {mode: "transparent", color: "auto"};
                } else {
                    samples.push(root.snapshot(index));
                    console.log("MODULE_THEME " + JSON.stringify([root.modules[index], samples]));
                    panels.close();
                    samples = [];
                    step = -1;
                    if (++index === root.modules.length) {
                        stop();
                        Qt.quit();
                    }
                }
                step++;
            } catch (error) {
                console.error(error);
                stop();
                Qt.exit(1);
            }
        }
    }
}
"""
