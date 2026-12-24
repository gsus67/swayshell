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
        # Loads IconButton and the modules that tell the state through stateKind (temperature, battery, vpn).
        # It loads the fixed accent of the start menu and the system menu too, which is no state. A BarModule
        # sets visualState: warning over a contentColor of its own. The tray and network modules set
        # visualState: warning and no contentColor of their own. Active is loaded alone, where it fills with
        # the accent in catppuccin and changes nothing in swayshell, and with a state of its own, which the
        # accent fill replaces. A module without a panel is loaded last: it takes no focus and no pointer.
        # Each button is given the focus, which puts it on barHover like the pointer does (onBarHover reads
        # `hovered || activeFocus`; an offscreen window has no pointer to move, so the pointer is tested
        # through the focus). Where the ink does not read there the caption takes the foreground and a mark of
        # its own form shows, inside the button and under the text; where it reads the ink stays and nothing
        # is drawn. Every theme, mode, bar look, bar background and bar height is sampled.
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
            result = run_in_group([QS, "-p", str(shell / "shell.qml"), "--no-color"], env=env, timeout=60)
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ERROR:", "ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
                self.assertNotIn(error, output)
            samples = [sample for line in output.splitlines() if "MARK_PROBE " in line
                       for sample in json.loads(line.split("MARK_PROBE ", 1)[1])]
        # The form follows the ink shown (docs/MODULOS.md, rule 4): a single line for warning, and for urgent,
        # which takes the warning ink; a double line for critical.
        expected_shapes = {"warning": "single", "critical": "double", "urgent": "single", "accent": "dot",
                           "muted": "", "foreground": "", "fixed accent": "",
                           "critical kind on the warning ink": "double", "accent kind on the muted ink": "dot",
                           "temperature warning": "single", "temperature critical": "double",
                           "battery critical": "double", "vpn connecting": "single", "vpn active": "dot",
                           "start menu": "", "system menu": "",
                           "module warning on another ink": "single", "tray attention": "single",
                           "network error": "single", "module active": "", "module plain": "",
                           "module active with state": "single", "module without panel": "single",
                           "hidden glyph": "", "hidden glyph module": ""}
        themes = {"eleven", "cielo", "crystalshell", "retro-terminal"}
        # Every case is sampled once in every theme, mode, look, background and bar height of the probe.
        self.assertEqual(len({(s["name"], s["theme"], s["variant"]) for s in samples}), len(samples))
        self.assertEqual({s["name"] for s in samples}, set(expected_shapes))
        self.assertEqual({s["theme"].split(" ")[0] for s in samples}, themes)
        self.assertEqual({s["theme"].split(" ")[1] for s in samples}, {"light", "dark"})
        self.assertEqual({s["variant"].split(" ")[0] for s in samples}, {"swayshell", "catppuccin"})
        self.assertEqual({s["variant"].split(" ")[1] for s in samples}, {"solid", "glass", "transparent"})
        self.assertEqual(len({s["variant"] for s in samples}), 6)
        self.assertEqual(len(samples), len(expected_shapes) * len(themes) * 2 * 6)
        marked = {}
        for sample in samples:
            name, theme = sample["name"], sample["theme"]
            with self.subTest(button=name, theme=theme, variant=sample["variant"]):
                self.assertEqual(sample["shape"], expected_shapes[name])
                # Without the pointer or the focus nothing is drawn and the caption keeps its ink.
                self.assertFalse(sample["idle"]["hovered"])
                self.assertFalse(sample["idle"]["marked"])
                # An accent fill (visualState active outside swayshell) paints its own ink and drops the state.
                active = name in ("module active", "module active with state")
                self.assertEqual(sample["filled"], active and sample["variant"].startswith("catppuccin"))
                self.assertEqual(sample["idle"]["bold"], sample["filled"])
                self.assertEqual(sample["idle"]["caption"], sample["accentText"] if sample["filled"] else sample["ink"])
                # The background is the accent fill where active fills, and no background anywhere else. The
                # workspace square belongs to the workspace indicator alone, so no module here draws it.
                self.assertEqual(sample["idle"]["background"],
                                 sample["accentFill"] if sample["filled"] else sample["clear"])
                self.assertFalse(sample["showMarker"])
                self.assertFalse(sample["idle"]["marker"])
                self.assertFalse(sample["focused"]["marker"])
                # visualState warning takes the warning ink whatever contentColor the module sets.
                if name in ("module warning on another ink", "tray attention", "network error",
                            "module without panel"):
                    self.assertEqual(sample["ink"], sample["warningInk"])
                # Only a module with a panel is a control: it enters with the tab key and answers the pointer
                # (the hover and tap handlers are on). Without a panel it does neither.
                inert = name == "module without panel"
                self.assertEqual(sample["tabbable"], not inert)
                self.assertEqual(sample["interactive"], not inert)
                self.assertEqual(sample["handlers"], {"count": 2, "enabled": 0 if inert else 2})
                focused = sample["focused"]
                # A hidden glyph (transparent ink) stays transparent under the focus and the pointer, in every
                # theme: the foreground must not be painted over what the module draws in its place.
                if name.startswith("hidden glyph"):
                    self.assertTrue(sample["fits"])
                    self.assertEqual(sample["idle"]["glyphAlpha"], 0)
                    self.assertEqual(focused["glyphAlpha"], 0)
                    self.assertEqual(focused["captionAlpha"], 0)
                    self.assertEqual(focused["caption"], sample["ink"])
                # The probe gives the module without a panel no focus: it is sampled as it stands.
                self.assertEqual(focused["marked"], sample["shape"] != "" and not sample["fits"]
                                 and not sample["filled"] and not inert)
                self.assertEqual(focused["markVisible"], focused["marked"])
                if inert:
                    self.assertFalse(focused["hovered"])
                    self.assertEqual(focused["caption"], sample["ink"])
                    self.assertEqual(focused["lines"], 0)
                if focused["marked"]:
                    marked.setdefault(name, set()).add(theme)
                    # The ink gives way to the foreground and the mark has its own form and a visible size.
                    self.assertEqual(focused["caption"], sample["foreground"])
                    self.assertGreater(focused["markWidth"], 0)
                    self.assertGreater(focused["markHeight"], 0)
                    self.assertEqual(focused["lines"], {"single": 1, "double": 2, "dot": 1}[sample["shape"]])
                    self.assertEqual(focused["lineColor"], sample["foreground"])
                    self.assertEqual(focused["dot"], sample["shape"] == "dot")
                    # The mark sits inside the button, under the body of the text (its baseline) and under
                    # the painted icon. Only the descenders of a label may reach it, in the shortest bar.
                    self.assertGreaterEqual(focused["markLeft"], 0)
                    self.assertLessEqual(focused["markLeft"] + focused["markWidth"], focused["width"])
                    self.assertGreaterEqual(focused["markTop"], focused["baseline"])
                    self.assertGreaterEqual(focused["markTop"], focused["iconBottom"])
                    self.assertLessEqual(focused["markTop"] + focused["markHeight"], focused["height"])
                    self.assertLessEqual(focused["markHeight"], 3)
                else:
                    if sample["filled"]:
                        self.assertEqual(focused["caption"], sample["accentText"])
                    elif not inert:
                        self.assertEqual(focused["caption"], sample["ink"] if sample["fits"] else sample["foreground"])
                    self.assertEqual(focused["lines"], 0)
        # The cases the review measured: in these themes warning and critical do not read, yet differ in form.
        for name in ("warning", "critical", "temperature warning", "temperature critical"):
            self.assertTrue({"eleven light", "eleven dark"} <= marked.get(name, set()), name)
        # The fixed accent of the menus and the muted and plain inks are no state: they never have a mark.
        for name in ("muted", "foreground", "fixed accent", "start menu", "system menu"):
            self.assertEqual(marked.get(name, set()), set(), name)
        # The modules that use visualState warning are marked too, in the themes where the warning ink does not read.
        for name in ("module warning on another ink", "tray attention", "network error"):
            self.assertTrue({"eleven light", "eleven dark"} <= marked.get(name, set()), name)
        # The kind, not the color, decides the form: one ink with two kinds gives two shapes, two inks with
        # one kind give one. The drawn mark is compared too, wherever both samples are marked.
        drawn = drawn_warning = kept_by_swayshell = lost_by_fill = 0
        by_case = {(s["name"], s["theme"], s["variant"]): s for s in samples}
        for theme, variant in sorted({(s["theme"], s["variant"]) for s in samples}):
            with self.subTest(theme=theme, variant=variant):
                warning = by_case[("warning", theme, variant)]
                critical = by_case[("critical", theme, variant)]
                accent = by_case[("accent", theme, variant)]
                muted = by_case[("muted", theme, variant)]
                critical_on_warning = by_case[("critical kind on the warning ink", theme, variant)]
                accent_on_muted = by_case[("accent kind on the muted ink", theme, variant)]
                # One ink, two kinds: two shapes.
                self.assertEqual(critical_on_warning["ink"], warning["ink"])
                self.assertNotEqual(critical_on_warning["shape"], warning["shape"])
                self.assertEqual(accent_on_muted["ink"], muted["ink"])
                self.assertNotEqual(accent_on_muted["shape"], muted["shape"])
                # Two inks, one kind: one shape.
                self.assertNotEqual(critical_on_warning["ink"], critical["ink"])
                self.assertEqual(critical_on_warning["shape"], critical["shape"])
                self.assertNotEqual(accent_on_muted["ink"], accent["ink"])
                self.assertEqual(accent_on_muted["shape"], accent["shape"])
                for one, other, same in ((critical_on_warning, warning, False), (accent_on_muted, muted, False),
                                         (critical_on_warning, critical, True), (accent_on_muted, accent, True)):
                    if one["focused"]["marked"] and other["focused"]["marked"]:
                        drawn += 1
                        forms = [(s["focused"]["lines"], s["focused"]["dot"]) for s in (one, other)]
                        if same:
                            self.assertEqual(forms[0], forms[1])
                        else:
                            self.assertNotEqual(forms[0], forms[1])
                # The form tells the ink shown: the warning ink, however it is asked for (urgent, visualState
                # warning over any contentColor, with or without a panel), has the form of a warning, never
                # that of a critical. The drawn mark is compared wherever both samples are marked.
                for asked in ("urgent", "module warning on another ink", "tray attention", "network error",
                              "module without panel"):
                    other = by_case[(asked, theme, variant)]
                    self.assertEqual(other["ink"], warning["ink"])
                    self.assertEqual(other["shape"], warning["shape"])
                    self.assertNotEqual(other["shape"], critical["shape"])
                    if other["focused"]["marked"] and warning["focused"]["marked"]:
                        drawn_warning += 1
                        self.assertEqual((other["focused"]["lines"], other["focused"]["dot"]),
                                         (warning["focused"]["lines"], warning["focused"]["dot"]))
                        self.assertNotEqual(other["focused"]["lines"], critical["focused"]["lines"])
                plain = by_case[("module plain", theme, variant)]
                module_active = by_case[("module active", theme, variant)]
                with_state = by_case[("module active with state", theme, variant)]
                if variant.startswith("swayshell"):
                    # Active changes nothing here: the same background (none), ink, weight and focus as a module
                    # that is not active, and no square.
                    self.assertEqual(module_active["idle"], plain["idle"])
                    self.assertEqual(module_active["focused"], plain["focused"])
                    self.assertEqual(module_active["idle"]["background"], module_active["clear"])
                    self.assertFalse(module_active["idle"]["marker"])
                    self.assertFalse(module_active["filled"])
                    # With a state of its own it is marked like any other module with that state.
                    self.assertEqual(with_state["focused"]["marked"], warning["focused"]["marked"])
                    kept_by_swayshell += warning["focused"]["marked"]
                else:
                    # The accent fill replaces the ink and the mark: with a state of its own, none is drawn,
                    # not even under the pointer or the focus, where a module without the fill would draw it.
                    self.assertNotEqual(module_active["idle"]["background"], plain["idle"]["background"])
                    self.assertTrue(with_state["filled"])
                    self.assertFalse(with_state["focused"]["marked"])
                    self.assertEqual(with_state["focused"]["lines"], 0)
                    self.assertEqual(with_state["focused"]["caption"], with_state["accentText"])
                    lost_by_fill += warning["focused"]["marked"]
        self.assertGreater(drawn, 0)
        self.assertGreater(drawn_warning, 0)
        self.assertGreater(kept_by_swayshell, 0)
        self.assertGreater(lost_by_fill, 0)
        # Without a panel there is no pointer or focus, so no theme draws a mark.
        self.assertEqual(marked.get("module without panel", set()), set())


MARK_PROBE = """
import QtQuick
import Quickshell
import qs.core
import qs.ui

ShellRoot {
    id: root
    readonly property var themes: [["eleven", "light"], ["eleven", "dark"], ["cielo", "light"], ["cielo", "dark"],
        ["crystalshell", "light"], ["crystalshell", "dark"], ["retro-terminal", "light"], ["retro-terminal", "dark"]]
    // The two bar looks, the three bar backgrounds and the bar heights (24 gives the shortest control).
    readonly property var variants: [
        {look: "swayshell", mode: "solid", height: 26}, {look: "swayshell", mode: "glass", height: 26},
        {look: "swayshell", mode: "transparent", height: 40}, {look: "catppuccin", mode: "solid", height: 24},
        {look: "catppuccin", mode: "glass", height: 40}, {look: "catppuccin", mode: "transparent", height: 26}
    ]
    readonly property var cases: [
        {name: "warning", button: warning}, {name: "critical", button: critical}, {name: "urgent", button: urgent},
        {name: "accent", button: accent}, {name: "muted", button: muted}, {name: "foreground", button: plain},
        {name: "fixed accent", button: fixed},
        {name: "critical kind on the warning ink", button: criticalOnWarning},
        {name: "accent kind on the muted ink", button: accentOnMuted},
        // The glyph a module hides (quick settings with its status icons) has the transparent ink: it stays so.
        {name: "hidden glyph", button: hiddenGlyph}, {name: "hidden glyph module", loader: moduleHiddenGlyph},
        {name: "temperature warning", loader: tempWarning}, {name: "temperature critical", loader: tempCritical},
        {name: "battery critical", loader: battery}, {name: "vpn connecting", loader: vpnConnecting},
        {name: "vpn active", loader: vpnActive}, {name: "start menu", loader: startMenu},
        {name: "system menu", loader: systemMenu},
        {name: "module warning on another ink", loader: moduleWarning}, {name: "tray attention", loader: trayAttention},
        {name: "network error", loader: networkError}, {name: "module active", loader: moduleActive},
        {name: "module plain", loader: modulePlain}, {name: "module active with state", loader: moduleActiveState},
        // No panel: no pointer and no tab stop. The probe gives it no focus (inert) and samples it as it stands.
        {name: "module without panel", loader: moduleNoPanel, inert: true}
    ]

    FloatingWindow {
        implicitWidth: 900
        implicitHeight: 300
        Item { id: sink }
        // Offscreen the pointer rests at the corner of the window: no button may sit there, or it would
        // be under the pointer in the sample taken "without the pointer".
        Column {
            x: 100
            y: 100
            Row {
                IconButton { id: warning; compact: true; label: "A"; contentColor: Theme.warning; stateKind: "warning" }
                IconButton { id: critical; compact: true; label: "B"; contentColor: Theme.critical; stateKind: "critical" }
                IconButton { id: urgent; compact: true; label: "C"; urgent: true }
                IconButton { id: accent; compact: true; label: "D"; contentColor: Theme.accent; stateKind: "accent" }
                IconButton { id: muted; compact: true; label: "E"; contentColor: Theme.muted }
                IconButton { id: plain; compact: true; label: "F" }
                IconButton { id: fixed; compact: true; label: "G"; contentColor: Theme.accent }
                IconButton { id: criticalOnWarning; compact: true; label: "H"; contentColor: Theme.warning; stateKind: "critical" }
                IconButton { id: accentOnMuted; compact: true; label: "I"; contentColor: Theme.muted; stateKind: "accent" }
                IconButton { id: hiddenGlyph; compact: true; icon: "J"; contentColor: Theme.clear }
            }
            Row {
                Loader { id: tempWarning; Component.onCompleted: setSource(MODULES_URL + "/temperature/Widget.qml", root.props({temperature: {available: true, severity: "warning"}})) }
                Loader { id: tempCritical; Component.onCompleted: setSource(MODULES_URL + "/temperature/Widget.qml", root.props({temperature: {available: true, severity: "critical"}})) }
                Loader { id: battery; Component.onCompleted: setSource(MODULES_URL + "/battery/Widget.qml", root.props({battery: {available: true, percent: 5, entries: [{status: "Discharging"}]}})) }
                Loader { id: vpnConnecting; Component.onCompleted: setSource(MODULES_URL + "/vpn/Widget.qml", root.props({vpn: {iconState: "connecting"}})) }
                Loader { id: vpnActive; Component.onCompleted: setSource(MODULES_URL + "/vpn/Widget.qml", root.props({vpn: {iconState: "active"}})) }
                Loader { id: startMenu; Component.onCompleted: setSource(MODULES_URL + "/startmenu/Widget.qml", root.props({})) }
                Loader { id: systemMenu; Component.onCompleted: setSource(MODULES_URL + "/systemmenu/Widget.qml", root.props({})) }
            }
            Row {
                // BarModule with visualState "warning" and a contentColor of its own: the warning ink wins.
                Loader { id: moduleWarning; sourceComponent: BarModule { settings: ({}); screen: null; services: ({}); hasPanel: true; showText: true; text: "X"; visualState: "warning"; contentColor: Theme.accent } }
                Loader { id: trayAttention; Component.onCompleted: setSource(MODULES_URL + "/tray/Widget.qml", root.props({tray: {items: [], attention: true}, overflow: [{}]})) }
                Loader { id: networkError; Component.onCompleted: setSource(MODULES_URL + "/network/Widget.qml", root.props({network: {available: true, error: "failed", icon: "N", status: ""}})) }
                // visualState "active": filled with the accent in catppuccin, no change in swayshell.
                Loader { id: moduleActive; sourceComponent: BarModule { settings: ({}); screen: null; services: ({}); hasPanel: true; showText: true; text: "X"; visualState: "active" } }
                // The same module with no visualState: what "active changes nothing" is compared with.
                Loader { id: modulePlain; sourceComponent: BarModule { settings: ({}); screen: null; services: ({}); hasPanel: true; showText: true; text: "X" } }
                // Active with a state of its own: in catppuccin the accent fill replaces the ink and the mark.
                Loader { id: moduleActiveState; sourceComponent: BarModule { settings: ({}); screen: null; services: ({}); hasPanel: true; showText: true; text: "X"; visualState: "active"; contentColor: Theme.warning; stateKind: "warning" } }
                // The quick settings module with its status icons: its generic glyph has the transparent ink.
                Loader { id: moduleHiddenGlyph; sourceComponent: BarModule { settings: ({}); screen: null; services: ({}); hasPanel: true; icon: "K"; contentColor: Theme.clear } }
                // No panel: not a control, so no tab stop, no pointer and no mark whatever its state.
                Loader { id: moduleNoPanel; sourceComponent: BarModule { settings: ({}); screen: null; services: ({}); hasPanel: false; showText: true; text: "X"; visualState: "warning" } }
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
        const caption = items.find(it => it.objectName === "caption");
        const glyph = items.find(it => it.objectName === "glyph");
        const lines = items.filter(it => it.objectName.startsWith("mark") && it.visible);
        return {
            hovered: button.hovered, marked: button.stateMarked, caption: caption.color.toString(),
            captionAlpha: caption.color.a, glyphAlpha: glyph ? glyph.color.a : -1,
            background: button.color.toString(),
            // The workspace square is the first child of the button, drawn only when showWorkspaceMarker.
            marker: button.children[0].visible,
            bold: caption.font.bold,
            markVisible: mark.visible && mark.width > 0 && mark.height > 0, markWidth: mark.width,
            markHeight: mark.height, lines: mark.visible ? lines.length : 0,
            lineColor: lines.length > 0 ? lines[0].color.toString() : "",
            dot: mark.visible && lines.length === 1 && lines[0].width === lines[0].height,
            width: button.width, height: button.height, markLeft: mark.x, markTop: mark.y,
            // Where the body of the text ends (its baseline) and where the painted icon ends, on the button.
            baseline: caption.mapToItem(button, 0, 0).y + caption.baselineOffset,
            iconBottom: glyph && glyph.visible ? glyph.mapToItem(button, 0, 0).y + (glyph.height + glyph.inkSize) / 2 : 0
        };
    }

    // Samples every case under one theme, mode, bar look, background and height: first with nothing focused,
    // then with each one focused in turn. Returns false while the window has not yet given the focus.
    function sampleAll(combo) {
        const theme = themes[Math.floor(combo / variants.length)];
        const variant = variants[combo % variants.length];
        const buttons = cases.map(entry => buttonOf(entry));
        if (buttons.some(button => !button))
            return false;
        sink.forceActiveFocus();
        const idle = buttons.map(button => look(button));
        const out = [];
        for (let i = 0; i < cases.length; i++) {
            if (!cases[i].inert) {
                buttons[i].forceActiveFocus();
                if (!buttons[i].activeFocus)
                    return false;
            }
            const ink = buttons[i].stateInk;
            const handlers = buttons[i].data.filter(item => item.cursorShape !== undefined || item.tapCount !== undefined);
            out.push({
                name: cases[i].name, theme: theme.join(" "), idle: idle[i], focused: look(buttons[i]),
                variant: [variant.look, variant.mode, variant.height].join(" "), shape: buttons[i].stateShape,
                ink: ink.toString(), foreground: Theme.barForeground.toString(), fits: Theme.barHoverFits(ink),
                warningInk: Theme.warning.toString(), accentText: Theme.accentText.toString(),
                filled: buttons[i].accentFilled, clear: Theme.clear.toString(),
                accentFill: Theme.barAccentFill.toString(), showMarker: buttons[i].showWorkspaceMarker,
                tabbable: buttons[i].activeFocusOnTab, interactive: buttons[i].interactive,
                handlers: {count: handlers.length, enabled: handlers.filter(item => item.enabled).length}
            });
        }
        console.log("MARK_PROBE " + JSON.stringify(out));
        return true;
    }

    Timer {
        interval: 40
        repeat: true
        running: true
        property int combo: 0
        // 0 applies the theme, 1 lets the layout settle, 2 takes the samples.
        property int phase: 0
        property int ticks: 0
        onTriggered: {
            try {
                if (++ticks > 600)
                    throw new Error("Tiempo agotado");
                if (phase === 0) {
                    const theme = root.themes[Math.floor(combo / root.variants.length)];
                    const variant = root.variants[combo % root.variants.length];
                    Theme.themeName = theme[0];
                    Theme.panelMode = theme[1];
                    Theme.barLook = variant.look;
                    Theme.barHeight = variant.height;
                    Theme.background = {mode: variant.mode, color: "auto"};
                    phase = 1;
                } else if (phase === 1) {
                    phase = 2;
                } else if (root.sampleAll(combo)) {
                    phase = 0;
                    if (++combo === root.themes.length * root.variants.length) {
                        stop();
                        Qt.quit();
                    }
                }
            } catch (error) {
                console.error(error);
                stop();
                Qt.exit(1);
            }
        }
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
