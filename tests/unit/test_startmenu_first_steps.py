"""First steps page: saved dismissal, session start and the Start menu rows."""

import json
import os
import runpy
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

sys.path.insert(0, str(ROOT / "lib"))

from tests.unit.probe_process import run_in_group

from swayshell.config import ConfigError, change_first_steps, validate_config

CLI = runpy.run_path(str(ROOT / "bin/swayshellctl"))
GLOBALS = CLI["main"].__globals__
QS = shutil.which("quickshell")


class ConfigTests(unittest.TestCase):
    def test_validate_config_accepts_only_a_boolean_dismissal(self):
        for good in ({}, {"firstSteps": {}}, {"firstSteps": {"dismissed": True}},
                     {"firstSteps": {"dismissed": False}}):
            with self.subTest(config=good):
                validate_config(good)
        for bad in ({"firstSteps": 1}, {"firstSteps": {"dismissed": "yes"}},
                    {"firstSteps": {"dismissed": 1}}, {"firstSteps": {"other": True}}):
            with self.subTest(config=bad), self.assertRaises(ConfigError):
                validate_config(bad)

    def test_change_first_steps_keeps_the_original_untouched(self):
        raw = {"version": 1, "bar": {"position": "top"}}
        self.assertEqual(change_first_steps(raw, "dismissed")["firstSteps"], {"dismissed": True})
        self.assertEqual(change_first_steps(raw, "shown")["firstSteps"], {"dismissed": False})
        self.assertEqual(raw, {"version": 1, "bar": {"position": "top"}})
        for value in ("", "yes", None):
            with self.subTest(value=value), self.assertRaises(ConfigError):
                change_first_steps(raw, value)


class CliTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.env = {"XDG_STATE_HOME": str(self.root / "state"), "XDG_CONFIG_HOME": str(self.root / "config")}
        self.config_path = self.root / "config/swayshell/config.json"

    def run_cli(self, *args, **globals_):
        output, self.err = StringIO(), StringIO()
        with patch.dict(os.environ, self.env, clear=True), patch("sys.argv", ["swayshellctl", *args]), \
                patch.dict(GLOBALS, service_active=lambda: False, revision=lambda *a: None,
                           package_installed=lambda _: False, **globals_), \
                patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0)), \
                redirect_stdout(output), redirect_stderr(self.err):
            try:
                code = CLI["main"]()
            except (ConfigError, SystemExit) as error:
                self.err.write(str(error))
                code = error.code if isinstance(error, SystemExit) and error.code else 1
        return code, output.getvalue()

    def listed(self):
        code, output = self.run_cli("list", "--settings")
        self.assertEqual(code, 0, self.err.getvalue())
        return json.loads(output)["firstStepsDismissed"]

    def test_dismissal_is_saved_in_config_json_and_listed(self):
        self.assertIs(self.listed(), False)
        self.assertEqual(self.run_cli("set", "first-steps", "dismissed")[0], 0, self.err.getvalue())
        self.assertEqual(json.loads(self.config_path.read_text())["firstSteps"], {"dismissed": True})
        self.assertIs(self.listed(), True)
        # No other state file records it.
        self.assertNotIn("firstSteps", (self.root / "state/swayshell/resolved.json").read_text())
        self.assertEqual(self.run_cli("set", "first-steps", "shown")[0], 0, self.err.getvalue())
        self.assertIs(self.listed(), False)
        self.assertNotEqual(self.run_cli("set", "first-steps", "maybe")[0], 0)

    def session_start(self, answers):
        calls, waits = [], []

        def shell_ipc(_executable, method, *arguments, timeout):
            calls.append((method, arguments))
            answer = answers.pop(0) if answers else None
            return None if answer is None else subprocess.CompletedProcess([], 0, answer + "\n", "")

        with patch("time.sleep", waits.append):
            code, _ = self.run_cli("first-steps", shell_ipc=shell_ipc)
        return code, calls, waits

    def test_session_start_waits_for_the_shell_and_opens_the_page_once(self):
        code, calls, waits = self.session_start([None, "false", "true", "true"])
        self.assertEqual(code, 0, self.err.getvalue())
        self.assertEqual(calls, [("firstSteps", ())] * 3)
        self.assertEqual(len(waits), 2)
        # Opening it does not dismiss it.
        self.assertFalse(self.config_path.exists())

    def test_session_start_gives_up_quietly_when_the_shell_never_answers(self):
        code, calls, _ = self.session_start([])
        self.assertEqual(code, 1)
        self.assertEqual(len(calls), CLI["FIRST_STEPS_ATTEMPTS"])

    def test_session_start_does_nothing_once_dismissed(self):
        self.config_path.parent.mkdir(parents=True)
        self.config_path.write_text(json.dumps({"firstSteps": {"dismissed": True}}))
        code, calls, _ = self.session_start(["true"])
        self.assertEqual((code, calls), (0, []))


class SessionTests(unittest.TestCase):
    def test_sway_opens_it_once_per_session_and_binds_the_window_switch(self):
        base = (ROOT / "config/sway-base.conf").read_text().splitlines()
        # The managed block reaches every installation. "exec", not "exec_always":
        # reloading Sway must not bring the page back.
        managed = (ROOT / "scripts/sway-autostart.py").read_text()
        self.assertIn('b"exec --no-startup-id ~/.local/bin/swayshellctl first-steps"', managed)
        self.assertIn("EXE_SAVES_STARTUP, FIRST_STEPS_STARTUP,", managed)
        # Window switching lives with the other defaults, which only take free combinations.
        self.assertIn('b"bindsym Mod1+Tab focus next"', managed)
        self.assertIn('b"bindsym Mod1+Shift+Tab focus prev"', managed)
        self.assertFalse([line for line in base if "Tab focus" in line])

    def test_texts_exist_in_both_languages_without_jargon(self):
        catalogs = {lang: json.loads((ROOT / f"i18n/{lang}.json").read_text()) for lang in ("es", "en")}
        keys = {lang: {key for key in catalog if "first_steps" in key} for lang, catalog in catalogs.items()}
        self.assertEqual(keys["es"], keys["en"])
        self.assertTrue(keys["es"])
        for lang, catalog in catalogs.items():
            for key in keys[lang]:
                with self.subTest(lang=lang, key=key):
                    for word in ("Thunar", "Flatpak", "IPC", "shell", "Sway"):
                        self.assertNotIn(word.lower(), catalog[key].lower().split())


@unittest.skipUnless(QS, "Quickshell requerido")
class PanelTests(unittest.TestCase):
    def probe(self, config):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = root / "shell"
            session.mkdir()
            for name in ("core", "ui", "icons"):
                (session / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            for name in ("i18n", "themes", "bin", "lib", "config"):
                (root / name).symlink_to(ROOT / name, target_is_directory=True)
            shutil.copytree(ROOT / "shell/modules", session / "modules")
            # The real helper asks this machine's flatpak, which writes in the profile. With no removable tool:
            # the page lists the six steps, and Windows only once its launcher exists.
            (session / "modules/startmenu/maintenance.py").write_text(STUB_PANEL_HELPER, encoding="utf-8")
            (session / "shell.qml").write_text(PROBE, encoding="utf-8")
            home = root / "home-config"
            (home / "swayshell").mkdir(parents=True)
            (home / "swayshell/config.json").write_text(json.dumps(config))
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": str(home),
                   "XDG_STATE_HOME": str(root / "state"), "XDG_DATA_HOME": str(root / "data"),
                   "XDG_CACHE_HOME": str(root / "cache"),
                   "FIRST_STEPS_DISMISSED": "1" if config.get("firstSteps", {}).get("dismissed") else ""}
            for name in ("data", "cache"):
                (root / name).mkdir()
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(session / "shell.qml"), "--no-color"],
                timeout=30, env=env)
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("FIRST_STEPS_OK", output)
            # The flatpak of this machine would have left its repository and cache here.
            self.assertEqual([path.name for path in (root / "data").rglob("flatpak")], [], output)
            self.assertEqual([path.name for path in (root / "cache").rglob("flatpak")], [], output)
            self.assertNotIn("TypeError", output)
            self.assertNotIn("ReferenceError", output)

    def test_page_steps_dismissal_and_navigation_in_every_theme(self):
        self.probe({})

    def test_dismissed_page_stays_reachable_without_the_dismiss_row(self):
        self.probe({"firstSteps": {"dismissed": True}})


@unittest.skipUnless(QS, "Quickshell requerido")
class LoginQueryTests(unittest.TestCase):
    """The guide opens at every login, so showing it must not probe the system."""

    def run_guide(self, scenario):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = root / "shell"
            session.mkdir()
            for name in ("core", "modules"):
                shutil.copytree(ROOT / "shell" / name, session / name)
            for name in ("ui", "icons"):
                (session / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            for name in ("i18n", "themes", "lib", "config"):
                (root / name).symlink_to(ROOT / name, target_is_directory=True)
            # What opening the menu reads: each program records that it ran.
            (root / "bin").mkdir()
            control = root / "bin/swayshellctl"
            control.write_text('#!/bin/sh\necho "swayshellctl $*" >> "$GUIDE_READS"\n'
                               f'exec {shlex.quote(str(ROOT / "bin/swayshellctl"))} "$@"\n', encoding="utf-8")
            control.chmod(0o700)
            (session / "modules/startmenu/apps.py").write_text(STUB_CATALOG, encoding="utf-8")
            (session / "shell.qml").write_text(LOGIN_PROBE, encoding="utf-8")
            (session / "modules/startmenu/maintenance.py").write_text(STUB_HELPER, encoding="utf-8")
            launcher = root / "systemd-run"
            launcher.write_text('#!/bin/sh\necho "launch $*" >> "$GUIDE_LOG"\n', encoding="utf-8")
            launcher.chmod(0o700)
            service = session / "core/MaintenanceService.qml"
            source = service.read_text(encoding="utf-8")
            self.assertIn('"/usr/bin/systemd-run"', source)
            service.write_text(source.replace("/usr/bin/systemd-run", str(launcher)), encoding="utf-8")
            (root / "state/swayshell").mkdir(parents=True)
            (root / "state/swayshell/windows-vm.json").write_text("{}")
            log = root / "queries.log"
            reads = root / "reads.log"
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": str(root / "home-config"),
                   "XDG_STATE_HOME": str(root / "state"), "GUIDE_LOG": str(log), "GUIDE_SCENARIO": scenario,
                   "GUIDE_READS": str(reads),
                   # By file URL, as the shell loads module panels: their sibling types resolve.
                   "GUIDE_PANEL": (session / "modules/startmenu/Panel.qml").as_uri()}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group([QS, "-p", str(session / "shell.qml"), "--no-color"], timeout=30, env=env)
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("LOGIN_OK", output)
            self.assertNotIn("TypeError", output)
            self.assertNotIn("ReferenceError", output)
            self.reads = set(reads.read_text().splitlines()) if reads.exists() else set()
            return log.read_text().splitlines() if log.exists() else []

    def test_showing_the_guide_probes_nothing(self):
        self.assertEqual(self.run_guide("guide"), [])
        # docs/STARTMENU.md names what opening the guide does read.
        self.assertEqual(self.reads, {"swayshellctl list --settings"})

    def test_searching_drops_the_windows_step_that_was_waiting(self):
        # Typing, or typing and erasing again, before the probe answers.
        for scenario in ("typed", "erased"):
            with self.subTest(scenario=scenario):
                self.assertEqual(self.run_guide(scenario), ["probe"])

    def test_a_windows_step_whose_row_goes_away_is_forgotten(self):
        self.assertEqual(self.run_guide("gone"), ["probe"])

    def test_the_windows_step_asks_first_and_then_opens(self):
        queries = self.run_guide("windows")
        self.assertEqual([line.split()[0] for line in queries[:2]], ["probe", "launch"], queries)
        self.assertIn("windows-vm", queries[1])

    def test_a_windows_step_chosen_before_the_probe_runs_nothing_if_the_list_is_unread(self):
        # The list failed, or its first read is pending: choosing asks the probe, then the step stays inactive.
        for scenario in ("windows-failed", "windows-loading"):
            with self.subTest(scenario=scenario):
                self.assertEqual(self.run_guide(scenario), ["probe"])

    def test_pressing_the_power_button_in_the_guide_does_not_ask_twice(self):
        # The dropdown asked on its own press: the probe that the next step triggers must not repeat
        # it (the scenario fails on a second hibernation check).
        queries = self.run_guide("power")
        self.assertEqual([line.split()[0] for line in queries[:2]], ["probe", "launch"], queries)

    def test_the_files_step_asks_first_and_then_opens(self):
        # No Thunar launcher in the catalog, as when the user hid it: the probe decides.
        queries = self.run_guide("files")
        self.assertEqual([line.split()[0] for line in queries], ["probe", "launch"], queries)
        self.assertIn("gtk-appearance.py files computer:///", queries[1])

    def test_a_missing_thunar_is_reported_only_after_asking(self):
        self.assertEqual(self.run_guide("no-thunar"), ["probe"])

    def test_choosing_another_step_drops_the_one_that_was_waiting(self):
        self.assertEqual(self.run_guide("replaced"), ["probe"])

    def test_the_menu_reaches_quickshell_only_through_the_core(self):
        for path in (ROOT / "shell/modules/startmenu").glob("*.qml"):
            with self.subTest(path=path.name):
                self.assertNotIn("import Quickshell", path.read_text(encoding="utf-8"))

    def test_searching_or_opening_start_asks_once(self):
        for scenario in ("search", "start"):
            with self.subTest(scenario=scenario):
                self.assertEqual(self.run_guide(scenario), ["probe"])

    def test_a_menu_closed_at_once_asks_nothing(self):
        # Closed in the same turn it opened: nothing deferred may outlive the panel.
        self.assertEqual(self.run_guide("closed"), [])


STUB_HELPER = r'''
import json
import os
import sys

with open(os.environ["GUIDE_LOG"], "a", encoding="utf-8") as log:
    log.write(sys.argv[1] + "\n")
found = os.environ["GUIDE_SCENARIO"] != "gone"
print(json.dumps({"foot": True, "terminal": True, "windows_vm": found, "removals": {"windows_vm": found},
                  "thunar": os.environ["GUIDE_SCENARIO"] != "no-thunar"}))
'''


STUB_PANEL_HELPER = r'''
import json

print(json.dumps({"foot": True, "terminal": True, "thunar": True, "removals": {}}))
'''


STUB_CATALOG = r'''
import os

with open(os.environ["GUIDE_READS"], "a", encoding="utf-8") as log:
    log.write("apps.py\n")
print("[]")
'''


LOGIN_PROBE = r'''
import QtQuick
import Quickshell
import qs.core
ShellRoot {
    id: root
    readonly property string scenario: Quickshell.env("GUIDE_SCENARIO")
    property int hibernateChecks: 0
    function check(value, message) { if (!value) throw new Error(message); }
    function row(id) { return loader.item.visibleEntries.find(entry => entry.id === id); }
    function app(id) { return {id: id, name: id, path: "/nonexistent", generic: "", keywords: [], icon: ""}; }
    QtObject {
        id: power
        property string armedAction: ""
        property bool busy: false
        property string message: ""
        property string lockReason: ""
        function refreshHibernate() { root.hibernateChecks++; }
        function can(action) { return true; }
        function offered(action) { return can(action); }
        function needsConfirmation(action) { return action !== "lock"; }
        function cancel() { armedAction = ""; }
    }
    QtObject {
        id: apps
        property var entries: [root.app("foot.desktop")]
        property var pinnedIds: []
        property var recentIds: []
        property bool moreOpen: false
        property bool preferencesFailed: false
        // The list the catalog reads: failed, or still waiting for its first answer, in these scenarios.
        property bool loaded: false
        property bool loading: root.scenario === "windows-loading"
        property bool failed: root.scenario === "windows-failed"
        signal launchFinished(bool success, var origin)
        function appIcon(ids, candidates, generic, themeFirst) { return ""; }
        function busy() { return false; }
        function refresh() {}
        function launch(entry, origin) { return true; }
        function togglePinned(entry) {}
        function setMoreOpen(open) {}
    }
    Window {
        visible: true; width: 800; height: 700
        Loader { id: loader }
    }
    Timer {
        running: true; interval: 100; repeat: true
        property int phase: 0
        property int ticks: 0
        property int settled: 0
        onTriggered: {
            if (++ticks > 200) { console.error("LOGIN_TIMEOUT", phase); Qt.exit(1); return; }
            try {
                if (phase === 0) {
                    // As shell.qml does: the panel is created and its page named right after.
                    loader.setSource(Quickshell.env("GUIDE_PANEL"), {settings: ({}),
                        screen: ({name: "OUT-1", width: 800, height: 700}),
                        services: ({power: power, taskbar: ({applications: apps}),
                            openModule: () => true})});
                    if (root.scenario === "closed")
                        loader.active = false;
                    else if (root.scenario !== "start")
                        loader.item.setPage("first-steps");
                    phase = 1;
                } else if (root.scenario === "closed") {
                    if (++settled === 10) {
                        root.check(root.hibernateChecks === 0, "A closed menu asks nothing");
                        console.log("LOGIN_OK"); Qt.quit();
                    }
                } else if (phase === 1 && ++settled === 10) {
                    const panel = loader.item;
                    if (root.scenario === "start") {
                        root.check(root.hibernateChecks === 1, "Start asks on opening");
                    } else {
                        root.check(root.hibernateChecks === 0, "The guide asks nothing");
                        root.check(!!root.row("step-windows"), "An unfinished install keeps its row");
                        // The catalog omits a hidden launcher: it cannot tell that Thunar is missing.
                        root.check(panel.unavailableReason(root.row("step-files")) === "",
                            "No launcher listed is not a reason to dim the files step");
                        if (["files", "no-thunar", "replaced"].includes(root.scenario)) {
                            panel.activate(root.row("step-files"));
                            root.check(panel.pendingStep === "step-files", "The files step waits for the probe");
                            if (root.scenario === "replaced")
                                panel.activate(root.row("step-wifi"));
                        } else if (root.scenario === "search") {
                            panel.searchField.text = "firefox";
                        } else if (root.scenario !== "guide") {
                            if (root.scenario === "power") {
                                // The power dropdown of Eleven and Crystal asks on its button press.
                                panel.checkPower();
                                root.check(root.hibernateChecks === 1, "The button press asks");
                            }
                            root.check(panel.interactive(root.row("step-windows")), "The row can be chosen");
                            panel.activate(root.row("step-windows"));
                            root.check(panel.pendingStep === "step-windows", "The step waits for the probe");
                            if (root.scenario.startsWith("windows-")) {
                                // Before the probe the unread list is not said: neither Unknown nor Loading.
                                root.check(!root.row("step-windows").unknownState
                                    && panel.statusMessage !== I18n.t("startmenu.apps_unknown")
                                    && panel.statusMessage !== I18n.t("startmenu.loading"),
                                    "The step says nothing about the list before the probe");
                            }
                            if (root.scenario === "typed" || root.scenario === "erased")
                                panel.searchField.text = "firefox";
                            if (root.scenario === "erased")
                                panel.searchField.text = "";
                        }
                    }
                    phase = 2;
                    settled = 0;
                // Waits for the probe, or for the launch that closes the menu, not just for a delay.
                } else if (phase === 2 && (root.scenario === "guide"
                        || (["windows", "files", "power"].includes(root.scenario) ? loader.item.closing
                            : loader.item.maintenanceData.foot === true)) && ++settled === 20) {
                    root.check(root.hibernateChecks === (root.scenario === "guide" ? 0 : 1), "One hibernation check");
                    root.check(loader.item.pendingStep === "", "Nothing is left waiting");
                    if (["typed", "erased", "gone", "no-thunar", "replaced"].includes(root.scenario))
                        root.check(!loader.item.closing, "The dropped step does not open anything");
                    if (root.scenario.startsWith("windows-")) {
                        // Once asked the step is the machine row: with no answer about the list, it runs nothing.
                        const step = root.row("step-windows");
                        root.check(step && !loader.item.interactive(step), "An unread list leaves the step inactive");
                        root.check(loader.item.unavailableReason(step) === (root.scenario === "windows-failed"
                            ? "startmenu.apps_unknown" : "startmenu.loading"),
                            "Why: " + loader.item.unavailableReason(step));
                        root.check(!loader.item.closing, "The step opens nothing");
                    }
                    if (root.scenario === "no-thunar")
                        root.check(loader.item.unavailableReason(root.row("step-files")) === "startmenu.thunar_missing",
                            "Once asked, a missing Thunar dims the files step");
                    if (root.scenario === "guide") {
                        loader.item.launchApp(root.app("foot.desktop"));
                        root.check(loader.item.closing && loader.item.localMessage === "",
                            "A started launch closes the menu without saying it is busy");
                    }
                    console.log("LOGIN_OK"); Qt.quit();
                }
            } catch (error) {
                console.error("LOGIN_FAIL", phase, error); Qt.exit(1);
            }
        }
    }
}
'''


PROBE = r'''
import QtQuick
import Quickshell
import qs.core
import "modules/startmenu" as Start
ShellRoot {
    id: root
    readonly property bool dismissed: Quickshell.env("FIRST_STEPS_DISMISSED") === "1"
    property var opened: []
    property var saved: []
    function check(value, message) { if (!value) throw new Error(message); }
    QtObject {
        id: power
        property string armedAction: ""
        property bool busy: false
        property string message: ""
        property string lockReason: ""
        function refreshHibernate() {}
        function can(action) { return true; }
        function offered(action) { return can(action); }
        function needsConfirmation(action) { return action !== "lock"; }
        function cancel() { armedAction = ""; }
    }
    QtObject {
        id: writer
        property bool running: false
        property string messageKey: ""
        signal finished(bool success)
        function saveSetting(key, value) { root.saved = root.saved.concat([key + " " + value]); }
    }
    function openModule(moduleId, output) {
        root.opened = root.opened.concat([moduleId + " " + output]);
        return moduleId === "network";
    }
    Window {
        id: window
        visible: true; width: 800; height: 700
        Start.Panel {
            id: panel
            width: implicitWidth; height: implicitHeight
            settings: ({}); screen: ({name: "OUT-1", width: 800, height: 700})
            services: ({power: power, settingsWriter: writer, openModule: root.openModule})
        }
    }
    function row(id) { return panel.visibleEntries.find(entry => entry.id === id); }
    function ids() { return panel.visibleEntries.map(entry => entry.id).join(","); }
    function step(id) {
        panel.setPage("first-steps");
        const entry = row(id);
        check(entry && panel.interactive(entry), id + " must be usable: " + (entry && panel.unavailableReason(entry)));
        panel.activate(entry);
    }
    Timer {
        running: true; interval: 100; repeat: true
        property int phase: 0
        property int ticks: 0
        onTriggered: {
            if (++ticks > 200) { console.error("FIRST_STEPS_TIMEOUT", phase, root.ids()); Qt.exit(1); return; }
            try {
                if (phase === 0) {
                    // Opening Start never jumps to the page by itself: only the session start asks for it.
                    root.check(panel.page === "root", "Start opens on its root");
                    root.check(panel.categories.some(c => c.id === "first-steps" && c.submenu), "Category in Start");
                    panel.setPage("first-steps");
                    phase++;
                } else if (phase === 1 && !panel.maintenanceData.loading && panel.maintenanceData.terminal !== undefined
                        && (root.dismissed || root.row("step-dismiss")) && !panel.applications.loading) {
                    // Run once: quitting is not immediate and a second pass would repeat every step.
                    stop();
                    panel.applications.entries = [];
                    const base = "step-files,step-theme,step-wifi,step-apps,step-keys,step-quick";
                    if (root.dismissed) {
                        root.check(root.ids() === base, "Dismissed rows: " + root.ids());
                        root.check(panel.categories.some(c => c.id === "first-steps"), "Still reachable");
                        console.log("FIRST_STEPS_OK"); Qt.quit(); return;
                    }
                    root.check(root.ids() === base + ",step-dismiss", "Rows: " + root.ids());
                    root.check(panel.visibleEntries.every(e => !e.submenu && e.label && e.description), "Short texts");
                    root.check(panel.pageTitle !== "", "Page title");

                    root.step("step-theme");
                    root.check(panel.page === "themes", "Theme picker");
                    panel.back();
                    root.check(panel.page === "first-steps", "Back to the steps from themes: " + panel.page);
                    root.step("step-apps");
                    root.check(panel.page === "install", "Install section");
                    panel.back();
                    root.check(panel.page === "first-steps", "Back to the steps from install: " + panel.page);
                    root.check(panel.visibleEntries[3].id === "step-apps", "Rows keep their place");
                    root.step("step-keys");
                    root.check(panel.page === "shortcuts", "Shortcut list");
                    panel.back();
                    root.check(panel.page === "first-steps", "Back to the steps from shortcuts: " + panel.page);
                    panel.back();
                    root.check(panel.page === "root", "Back to Start");

                    root.step("step-wifi");
                    root.check(root.opened.join(";") === "network OUT-1", "Wi-Fi panel: " + root.opened);
                    root.step("step-quick");
                    root.check(root.opened[1] === "quicksettings OUT-1", "Quick settings asked for");
                    root.check(panel.page === "modules" && panel.statusMessage !== "",
                        "A module that is off explains where to turn it on");
                    panel.back();
                    root.check(panel.page === "first-steps", "Back to the steps from modules: " + panel.page);

                    panel.setPage("root");
                    panel.activate(panel.visibleEntries.find(e => e.id === "install"));
                    panel.back();
                    root.check(panel.page === "root", "The normal way into Install still returns to Start");

                    const shortcut = {id: "swayshell-windows-vm.desktop", name: "Windows",
                        path: "/nonexistent", generic: "", keywords: [], icon: ""};
                    // The probe is newer than the list: a shortcut it no longer sees adds no row.
                    panel.applications.entries = [shortcut];
                    panel.setPage("first-steps");
                    root.check(root.ids() === base + ",step-dismiss", "Stale shortcut: " + root.ids());
                    panel.setPage("root");
                    let maintenance = null;
                    for (let i = 0; i < panel.resources.length; i++)
                        if (panel.resources[i].launching !== undefined && panel.resources[i].data !== undefined)
                            maintenance = panel.resources[i];
                    const probed = maintenance.data;
                    maintenance.data = Object.assign({}, probed, {windows_vm_launcher: shortcut});
                    panel.setPage("first-steps");
                    root.check(root.ids() === base + ",step-windows,step-dismiss", "Windows row: " + root.ids());
                    root.check(panel.interactive(root.row("step-windows")), "Windows machine opens");
                    maintenance.data = probed;
                    panel.applications.entries = [];

                    for (const theme of ["eleven", "crystalshell"]) {
                        Theme.themeName = theme;
                        panel.setPage("first-steps");
                        root.check(!panel.homeShown && panel.visibleEntries.length === 7, "Page in " + theme);
                    }

                    panel.setPage("root");
                    const field = panel.searchField;
                    field.text = "Official Packages";
                    const found = panel.visibleEntries.filter(e => e.id === "install-packages").length;
                    root.check(found <= 1, "The steps must not index other pages twice: " + found);
                    field.clear();

                    panel.setPage("first-steps");
                    writer.running = true;
                    root.check(!panel.interactive(root.row("step-dismiss")), "No second save while writing");
                    writer.running = false;
                    root.step("step-dismiss");
                    root.check(root.saved.join(";") === "first-steps dismissed", "Saved: " + root.saved);
                    console.log("FIRST_STEPS_OK"); Qt.quit();
                }
            } catch (error) {
                console.error("FIRST_STEPS_FAIL", phase, error); Qt.exit(1);
            }
        }
    }
}
'''


if __name__ == "__main__":
    unittest.main()
