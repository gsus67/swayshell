"""Application preferences and the live Eleven presentation."""

import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / "shell/modules/startmenu"
sys.path.insert(0, str(MODULE))
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.probe_process import popen_in_group, run_in_group

PREFERENCES = runpy.run_path(str(MODULE / "preferences.py"))
QS = shutil.which("quickshell")


class PreferenceTests(unittest.TestCase):
    def test_pins_recent_and_private_atomic_storage(self):
        with tempfile.TemporaryDirectory() as directory:
            env = {"XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            update = PREFERENCES["update"]
            self.assertEqual(update("list", environment=env), {"pinned": [], "recent": []})
            self.assertEqual(update("toggle", "editor.desktop", env)["pinned"], ["editor.desktop"])
            update("recent", "editor.desktop", env)
            update("recent", "files.desktop", env)
            self.assertEqual(update("recent", "editor.desktop", env)["recent"],
                             ["editor.desktop", "files.desktop"])
            self.assertEqual(update("toggle", "editor.desktop", env)["pinned"], [])
            state = Path(directory) / "swayshell/startmenu"
            self.assertEqual(state.stat().st_mode & 0o777, 0o700)
            self.assertEqual((state / "applications.json").stat().st_mode & 0o777, 0o600)
            self.assertEqual(sorted(path.name for path in state.iterdir()),
                             [".applications.lock", "applications.json"])
            self.assertEqual((state / ".applications.lock").stat().st_mode & 0o777, 0o600)

    def test_more_options_is_remembered(self):
        with tempfile.TemporaryDirectory() as directory:
            env = {"XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            update = PREFERENCES["update"]
            update("toggle", "editor.desktop", env)
            self.assertIs(update("expand", environment=env)["moreOpen"], True)
            self.assertIs(update("list", environment=env)["moreOpen"], True)
            self.assertEqual(update("recent", "files.desktop", env)["pinned"], ["editor.desktop"])
            self.assertIs(update("list", environment=env)["moreOpen"], True)
            self.assertNotIn("moreOpen", update("collapse", environment=env))
            self.assertNotIn("moreOpen", update("list", environment=env))

    def test_invalid_ids_and_symlinks_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            env = {"XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            update = PREFERENCES["update"]
            for value in ("../x.desktop", "/x.desktop", "a\nx.desktop", "x", "a\\x.desktop"):
                with self.subTest(value=value), self.assertRaises(ValueError):
                    update("toggle", value, env)
            update("list", environment=env)
            target = Path(directory) / "target"
            target.write_text('{"pinned": ["secret.desktop"]}')
            (Path(directory) / "swayshell/startmenu/applications.json").symlink_to(target)
            with self.assertRaises(OSError):
                update("toggle", "editor.desktop", env)
            self.assertEqual(json.loads(target.read_text())["pinned"], ["secret.desktop"])

    def test_relative_xdg_directories_are_ignored(self):
        update = PREFERENCES["update"]
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as elsewhere:
            legacy = Path(home) / ".local/state/swayshell/startmenu"
            legacy.mkdir(parents=True)
            (legacy / "applications.json").write_text('{"pinned": ["old.desktop"]}')
            env = {"XDG_CONFIG_HOME": "relative/config", "XDG_STATE_HOME": "relative/state"}
            previous = Path.cwd()
            os.chdir(elsewhere)
            try:
                with mock.patch.dict(os.environ, {"HOME": home}):
                    self.assertEqual(update("toggle", "new.desktop", env)["pinned"],
                                     ["old.desktop", "new.desktop"])
            finally:
                os.chdir(previous)
            saved = Path(home) / ".config/swayshell/startmenu/applications.json"
            self.assertEqual(json.loads(saved.read_text())["pinned"], ["old.desktop", "new.desktop"])
            self.assertEqual(list(Path(elsewhere).iterdir()), [])

    def test_pinning_beyond_the_limit_is_refused_and_unpinning_still_works(self):
        update = PREFERENCES["update"]
        limit = PREFERENCES["LIMIT"]
        with tempfile.TemporaryDirectory() as directory:
            env = {"XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            ids = [f"app{number}.desktop" for number in range(limit)]
            for value in ids:
                update("toggle", value, env)
            saved = Path(directory) / "swayshell/startmenu/applications.json"
            before = saved.read_bytes()
            with self.assertRaises(ValueError):
                update("toggle", "extra.desktop", env)
            self.assertEqual(saved.read_bytes(), before)
            self.assertEqual(update("list", environment=env)["pinned"], ids)
            result = subprocess.run(  # noqa: S603 - current interpreter and repository script
                [sys.executable, str(MODULE / "preferences.py"), "toggle", "extra.desktop"],
                env={**os.environ, **env}, capture_output=True, check=False, timeout=30)
            self.assertEqual(result.returncode, 1)
            self.assertEqual(saved.read_bytes(), before)
            self.assertEqual(update("toggle", ids[10], env)["pinned"], [*ids[:10], *ids[11:]])
            self.assertEqual(update("toggle", "extra.desktop", env)["pinned"][-1], "extra.desktop")

    def test_concurrent_writers_do_not_lose_entries(self):
        code = ("import sys; sys.path.insert(0, sys.argv[1]); from preferences import update\n"
                "for number in range(20): update('toggle', f'{sys.argv[2]}{number}.desktop')\n")
        with tempfile.TemporaryDirectory() as directory:
            env = {**os.environ, "XDG_CONFIG_HOME": directory}
            first, second = ([sys.executable, "-c", code, str(MODULE), prefix] for prefix in ("a", "b"))
            with popen_in_group(first, env=env) as one, popen_in_group(second, env=env) as other:
                self.assertEqual([one.wait(timeout=60), other.wait(timeout=60)], [0, 0])
            pinned = PREFERENCES["update"]("list", environment={"XDG_CONFIG_HOME": directory})["pinned"]
            self.assertEqual(sorted(pinned), sorted(f"{prefix}{number}.desktop"
                                                    for prefix in "ab" for number in range(20)))

    @unittest.skipUnless(QS, "Quickshell requerido")
    def test_live_layout_keyboard_shared_actions_and_theme_change(self):
        with tempfile.TemporaryDirectory() as directory:
            self.run_probe(*probe_session(directory, PROBE), "ELEVEN_OK")

    @unittest.skipUnless(QS, "Quickshell requerido")
    def test_more_options_survives_reopening_the_menu(self):
        with tempfile.TemporaryDirectory() as directory:
            command, env = probe_session(directory, MORE_PROBE)
            self.run_probe(command, env, "MORE_OK")
            self.run_probe(command, {**env, "PROBE_REOPEN": "1"}, "MORE_OK")

    def run_probe(self, command, env, marker):
        result = run_in_group(command, timeout=15, env=env)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        self.assertIn(marker, output)
        self.assertNotIn("TypeError", output)
        self.assertNotIn("ReferenceError", output)


def probe_session(directory, probe):
    """A throwaway shell tree that runs the probe with its own config, state and applications."""
    root = Path(directory)
    session = root / "shell"
    session.mkdir()
    for name in ("core", "ui", "modules", "icons"):
        (session / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
    for name in ("i18n", "themes", "bin", "lib"):
        (root / name).symlink_to(ROOT / name, target_is_directory=True)
    (session / "shell.qml").write_text(probe, encoding="utf-8")
    # The probes wait for installed applications; a bare system may have none.
    applications = root / "data" / "applications"
    applications.mkdir(parents=True)
    for name in ("editor", "files"):
        (applications / f"swayshell-probe-{name}.desktop").write_text(
            f"[Desktop Entry]\nType=Application\nName=Probe {name}\nExec=/usr/bin/true\n", encoding="utf-8")
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
           "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": str(root / "config"),
           "XDG_STATE_HOME": str(root / "state"), "XDG_DATA_HOME": str(root / "data")}
    env.pop("WAYLAND_DISPLAY", None)
    return [QS, "-p", str(session / "shell.qml"), "--no-color"], env


# The real preference writes, never faked: the queue, and More options across two shell runs.
MORE_PROBE = r'''
import QtQuick
import QtTest
import Quickshell
import qs.core
import "modules/startmenu" as Start
ShellRoot {
    id: root
    readonly property bool reopening: Quickshell.env("PROBE_REOPEN") === "1"
    property int changes: 0
    property bool watching: false
    property bool bounced: false
    function check(value, message) { if (!value) throw new Error(message); }
    TestCase { id: keys; when: false }
    QtObject {
        id: power
        property string armedAction: ""
        property bool busy: false
        property string message: ""
        property string lockReason: ""
        property int refreshes: 0
        // Like the service: Suspend is checked once (the tool's presence, never asked again) and
        // Hibernate each time the button is pressed: asking again leaves its answer pending
        // (unchecked) until `answer()` settles both.
        property bool checked: false
        property bool suspendChecked: false
        function refreshHibernate() { refreshes++; checked = false; }
        function answer() { checked = true; suspendChecked = true; }
        function can(action) { return action !== "hibernate" && action !== "suspend"; }
        function offered(action) {
            if (action === "suspend") return !suspendChecked || can(action);
            return !checked && action === "hibernate" || can(action);
        }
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
    Connections {
        target: panel.applications
        function onPreferencesChanged() { root.changes++; }
        function onMoreOpenChanged() { if (root.watching && panel.applications.moreOpen) root.bounced = true; }
    }
    Timer {
        running: true; interval: 100; repeat: true
        property int phase: 0
        property int ticks: 0
        property int seen: 0
        onTriggered: {
            if (++ticks > 70) { console.error("MORE_TIMEOUT", phase); Qt.exit(1); return; }
            // keys.* spins the event loop: stop so this handler is not re-entered midway.
            running = false;
            try {
                const view = panel.children.find(child => child.children?.some(c => c.objectName === "elevenView"))
                    ?.children.find(child => child.objectName === "elevenView")?.item;
                const categories = () => view.controls().some(c => c.objectName === "eleven-update");
                if (phase === 0) {
                    Theme.themeName = "eleven";
                    phase++;
                } else if (phase === 1 && view && panel.elevenHome && root.changes > 0) {
                    if (root.reopening) {
                        root.check(view.moreOpen && categories(), "More options stays open after reopening");
                        console.log("MORE_OK"); Qt.quit(); return;
                    }
                    root.check(!view.moreOpen, "Categories start collapsed");
                    // The second write waits behind the first, which must not undo it on screen.
                    seen = root.changes;
                    panel.applications.setMoreOpen(true);
                    panel.applications.setMoreOpen(false);
                    root.watching = true;
                    phase++;
                } else if (phase === 2 && root.changes >= seen + 4) {
                    root.check(!root.bounced && !view.moreOpen, "A queued write wins over the one just read");
                    root.watching = false;
                    seen = root.changes;
                    view.controls().find(c => c.objectName === "elevenMoreOptions").forceActiveFocus();
                    keys.keyClick(Qt.Key_Return);
                    root.check(view.moreOpen && categories(), "More options opens");
                    phase++;
                } else if (phase === 3 && root.changes >= seen + 2) {
                    console.log("MORE_OK"); Qt.quit(); return;
                }
                running = true;
            } catch (error) { console.error(error); Qt.exit(1); }
        }
    }
}
'''


PROBE = r'''
import QtQuick
import QtTest
import Quickshell
import qs.core
import "modules/startmenu" as Start
ShellRoot {
    id: root
    function check(value, message) { if (!value) throw new Error(message); }
    TestCase { id: keys; when: false }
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
    QtObject {
        id: power
        property string armedAction: ""
        property bool busy: false
        property string message: ""
        property string lockReason: ""
        property int refreshes: 0
        // Like the service: Suspend is checked once (the tool's presence, never asked again) and
        // Hibernate each time the button is pressed: asking again leaves its answer pending
        // (unchecked) until `answer()` settles both.
        property bool checked: false
        property bool suspendChecked: false
        function refreshHibernate() { refreshes++; checked = false; }
        function answer() { checked = true; suspendChecked = true; }
        function can(action) { return action !== "hibernate" && action !== "suspend"; }
        function offered(action) {
            if (action === "suspend") return !suspendChecked || can(action);
            return !checked && action === "hibernate" || can(action);
        }
        function needsConfirmation(action) { return action !== "lock"; }
        function arm(action) { armedAction = action; }
        function cancel() { armedAction = ""; }
    }
    Start.Widget {
        id: widget
        visible: false
        settings: ({}); screen: null; services: ({})
    }
    BarModule {
        id: originalWidget
        visible: false
        settings: ({}); screen: null; services: ({})
        icon: Icons.glyph("apps")
    }
    Window {
        id: window
        visible: true; width: 800; height: 700
        Start.Panel {
            id: panel
            width: implicitWidth; height: implicitHeight
            settings: ({}); screen: ({width: 800, height: 700}); services: ({power})
        }
    }
    property bool preferencesReady: false
    Connections {
        target: panel.applications
        function onPreferencesChanged() { root.preferencesReady = true; }
    }
    Timer {
        running: true; interval: 100; repeat: true
        property int phase: 0
        property int ticks: 0
        onTriggered: {
            if (++ticks > 70) { console.error("ELEVEN_TIMEOUT", phase); Qt.exit(1); return; }
            // keys.* spins the event loop: stop so this handler is not re-entered midway.
            running = false;
            try {
                if (phase === 0) {
                    root.check(!panel.elevenLayout, "Default must use original layout");
                    Theme.themeName = "eleven";
                    phase++;
                } else if (phase === 1 && panel.elevenHome && panel.applications.entries.length
                        && root.preferencesReady && !panel.applications.loading) {
                    const loader = panel.children.find(child => child.children?.some(c => c.objectName === "elevenView"))
                        ?.children.find(child => child.objectName === "elevenView");
                    root.check(loader?.item, "Eleven view must load");
                    root.check(panel.implicitWidth === 640, "Eleven width");
                    root.check(widget.implicitWidth >= 44 && widget.contentColor === Theme.accent, "Accent and click width");
                    const powerButton = loader.item.controls().slice(-1)[0];
                    powerButton.forceActiveFocus();
                    // The panel's own deferred probe may already have checked once.
                    const before = power.refreshes;
                    keys.keyClick(Qt.Key_Return);
                    root.check(loader.item.energyMenu.visible, "Keyboard opens power menu");
                    root.check(power.refreshes === before + 1, "Opening the menu checks hibernation once");
                    const powerList = loader.item.energyMenu;
                    const entry = id => { for (let i = 0; i < powerList.count; i++) if (powerList.itemAt(i).modelData.id === id) return powerList.itemAt(i); return null; };
                    root.check(powerList.count === 6, "The menu always holds the six actions");
                    // Not checked yet: Suspend and Hibernate are listed but dimmed (the mock cannot do either).
                    root.check(entry("suspend").visible && entry("hibernate").visible, "Sleep actions are listed until checked");
                    root.check(!entry("suspend").enabled && !entry("hibernate").enabled, "Unchecked sleep actions are dimmed");
                    root.check(entry("lock").enabled && entry("reboot").enabled, "The other actions stay enabled");
                    keys.keyClick(Qt.Key_Down);
                    const highlighted = powerList.currentIndex;
                    const hibernate = entry("hibernate");
                    root.check(highlighted >= 0, "The keyboard highlights an action");
                    power.answer();
                    // The check ends with the menu open: the same items stay (and the highlight), two hide.
                    root.check(!entry("suspend").visible && !hibernate.visible, "Unavailable sleep actions hidden once checked");
                    root.check(entry("hibernate") === hibernate && powerList.count === 6, "The open menu keeps its items");
                    root.check(powerList.currentIndex === highlighted, "The keyboard highlight survives the check");
                    root.check(entry("lock").visible && entry("logout").visible && entry("poweroff").visible, "The rest stays listed");
                    keys.keyClick(Qt.Key_Escape);
                    root.check(!loader.item.energyMenu.visible, "Escape closes power menu");
                    keys.keyClick(Qt.Key_Return);
                    root.check(power.refreshes === before + 2, "Each opening checks hibernation again");
                    // Only Hibernate is asked again; Suspend was settled by the first answer and stays hidden.
                    root.check(!entry("suspend").visible, "Suspend is not asked again once its check concluded");
                    root.check(entry("hibernate").visible && !entry("hibernate").enabled,
                        "Asking again counts Hibernate as unchecked: listed and dimmed until the answer");
                    power.answer();
                    root.check(!entry("suspend").visible && !entry("hibernate").visible, "Hibernate hidden again by the new answer");
                    keys.keyClick(Qt.Key_Escape);
                    root.check(!loader.item.energyMenu.visible, "Escape closes power menu again");
                    root.check(panel.categories.some(c => c.id === "update"), "Update category retained");
                    root.check(panel.pages.system.some(c => c.id === "security" && c.submenu), "Security submenu retained in System");
                    root.check(["firewall", "disks", "autologin"].every(id =>
                        panel.pages.security.some(c => c.id === id)), "Security actions retained");
                    panel.applications.preferences = {pinned: [panel.applications.entries[0].id], recent: [panel.applications.entries[1]?.id]};
                    root.check(panel.elevenPinned.length === 1, "Shared pins");
                    const event = {key: Qt.Key_Down, isAutoRepeat: false};
                    panel.handleKey(event);
                    root.check(loader.item.focusedControl?.objectName === "elevenAllApps", "Search down focuses button");
                    keys.keyClick(Qt.Key_Return);
                    root.check(panel.page === "all-apps", "Enter opens All applications");
                    // A plain application row: outside the catalog, so it has no uninstaller.
                    const target = panel.visibleEntries.find(row => row.page === "apps");
                    root.check(!panel.elevenHome && target
                        && (target.detail === "Instalada" || target.detail === "Installed"),
                        "All applications lists installed apps with their status");
                    const field = panel.searchField;
                    field.text = "zzzz-no-such-app";
                    root.check(panel.visibleEntries.length === 0, "All applications search can be empty");
                    const installed = panel.applications.entries;
                    panel.applications.entries = [];
                    root.check(panel.statusMessage === I18n.t("startmenu.no_results"),
                        "A filter without matches says so, even with no launchers");
                    panel.applications.entries = installed;
                    field.text = target.label;
                    const index = panel.visibleEntries.findIndex(row => row.id === target.id);
                    root.check(panel.page === "all-apps" && index >= 0, "All applications search finds an app");
                    const list = root.find(panel, "menuList");
                    list.positionViewAtIndex(index, 4); // ListView.Contain
                    list.forceLayout();
                    const row = root.find(list.itemAtIndex(index), target.id);
                    keys.mouseClick(row, row.width / 2, row.height / 2, Qt.RightButton);
                    const menu = Array.from({length: row.data.length}, (_, i) => row.data[i])
                        .find(child => child?.objectName === "applicationMenu");
                    const remove = Array.from({length: menu.count}, (_, i) => menu.itemAt(i))
                        .find(child => child.objectName === "applicationRemove");
                    root.check(menu.visible && remove && !remove.visible,
                        "An app without an uninstaller offers no Remove");
                    menu.close();
                    field.clear();
                    panel.back();
                    root.check(panel.page === "apps" && panel.visibleEntries[0].id === "all-apps",
                        "Back returns to Applications, led by All applications");
                    panel.setPage("root");
                    panel.activate(Object.assign({page: "energy"}, panel.powerActions.find(c => c.id === "reboot")));
                    root.check(panel.confirming, "Shared power confirmation");
                    panel.handleKey({key: Qt.Key_Escape, isAutoRepeat: false});
                    root.check(!panel.confirming, "Escape cancels power confirmation");
                    const view = loader.item;
                    panel.applications.entries = Array.from({length: 30}, (_, i) => ({
                        id: "app" + i + ".desktop", name: "App " + i, path: "/nonexistent",
                        generic: "Editor", keywords: [], icon: ""
                    }));
                    panel.applications.preferences = {pinned: panel.applications.entries.slice(0, 20).map(e => e.id),
                        recent: ["app25.desktop"]};
                    const names = () => view.controls().map(c => c.objectName);
                    root.check(view.pageSize === view.columns * 3 && view.pageCount === 2, "Three pinned rows per page");
                    root.check(names().includes("elevenPage1"), "Pager is reachable by keyboard");
                    root.check(names().filter(n => n.startsWith("eleven-app")).length === view.pageSize + 6,
                        "First page and six recommendations");
                    const first = view.controls()[1];
                    first.forceActiveFocus();
                    root.check(first.activeFocus && view.focusedControl === first, "First pinned app takes focus");
                    keys.keyClick(Qt.Key_PageDown);
                    root.check(view.pinnedPage === 1, "PageDown turns the page");
                    root.check(view.focusedControl?.objectName === "eleven-app" + view.pageSize + ".desktop"
                        && view.focusedControl.activeFocus, "Focus follows to the new page");
                    keys.keyClick(Qt.Key_PageUp);
                    root.check(view.pinnedPage === 0, "PageUp goes back");
                    const recommended = view.controls().filter(c => c.subtitle);
                    root.check(recommended.length === 6 && recommended[0].objectName === "eleven-app25.desktop",
                        "Recommendations carry subtitles");
                    root.check(recommended[0].subtitle !== "Editor" && recommended[1].subtitle === "Editor",
                        "Recent apps say so");
                    const more = view.controls().find(c => c.objectName === "elevenMoreOptions");
                    // The rest assigns fake preferences: a pending write must not read the real ones over them.
                    panel.applications.preferencesEnabled = false;
                    root.check(!names().includes("eleven-update"), "Categories start collapsed");
                    more.forceActiveFocus();
                    keys.keyClick(Qt.Key_Return);
                    root.check(view.moreOpen && names().includes("eleven-update"), "More options shows categories");
                    keys.keyClick(Qt.Key_Return);
                    root.check(!view.moreOpen && !names().includes("eleven-update"), "More options collapses");

                    panel.searchField.forceActiveFocus();
                    keys.keyClick(Qt.Key_PageDown);
                    root.check(view.pinnedPage === 1 && panel.searchField.activeFocus,
                        "PageDown from search turns the page");
                    keys.keyClick(Qt.Key_PageUp);
                    root.check(view.pinnedPage === 0, "PageUp from search goes back");

                    const control = name => view.controls().find(c => c.objectName === name);
                    const dot = control("elevenPage1");
                    dot.forceActiveFocus();
                    keys.keyClick(Qt.Key_Return);
                    root.check(view.pinnedPage === 1 && dot.Accessible.checked
                        && !control("elevenPage0").Accessible.checked, "Page dot activates and is checked");
                    control("elevenPage0").forceActiveFocus();
                    keys.keyClick(Qt.Key_Return);
                    root.check(view.pinnedPage === 0, "First dot returns");

                    const press = (from, key, expected, message) => {
                        from.forceActiveFocus();
                        keys.keyClick(key);
                        root.check(view.focusedControl === expected && expected.activeFocus,
                            message + ": " + view.focusedControl?.objectName);
                    };
                    const tiles = () => view.controls().filter(c => c.entry && !c.subtitle && c.entry.page === "apps");
                    const recs = view.controls().filter(c => c.subtitle);
                    const moreButton = control("elevenMoreOptions");
                    press(tiles()[view.pageSize - 1], Qt.Key_Down, control("elevenPage1"),
                        "Third pinned row goes down to the dots by column");
                    press(control("elevenPage1"), Qt.Key_Down, recs[0], "Dots go down to Recommended");
                    press(recs[recs.length - 1], Qt.Key_Down, moreButton, "Last recommendation reaches More options");
                    press(recs[recs.length - 2], Qt.Key_Down, moreButton, "Last row reaches More options");
                    press(moreButton, Qt.Key_Up, recs[recs.length - 1], "Up returns to Recommended");
                    moreButton.forceActiveFocus();
                    keys.keyClick(Qt.Key_Return);
                    root.check(moreButton.Accessible.checked, "More options is checked when open");
                    const categories = view.controls().slice(view.controls().indexOf(moreButton) + 1, -2);
                    press(moreButton, Qt.Key_Down, categories[0], "More options leads into categories");
                    press(categories[0], Qt.Key_Up, moreButton, "First category goes up to More options");
                    press(categories[1], Qt.Key_Up, moreButton, "Second column goes up to More options");
                    press(categories[categories.length - 1], Qt.Key_Down, control("elevenProfile"),
                        "Last category goes down to the footer");
                    moreButton.forceActiveFocus();
                    keys.keyClick(Qt.Key_Return);
                    root.check(!moreButton.Accessible.checked, "More options is unchecked when closed");

                    // One full page: no dots, so Pinned leads straight into Recommended.
                    panel.applications.preferences = {
                        pinned: panel.applications.entries.slice(0, view.pageSize).map(e => e.id),
                        recent: ["app25.desktop"]};
                    const full = tiles();
                    const single = view.controls().filter(c => c.subtitle);
                    press(full[view.pageSize - 1], Qt.Key_Down, single[1], "Right column enters the right column");
                    press(full[view.pageSize - view.columns], Qt.Key_Down, single[0],
                        "Left column enters the left column");

                    moreButton.forceActiveFocus();
                    keys.keyClick(Qt.Key_Return);
                    phase++;
                } else if (phase === 2) {
                    const view = root.find(panel, "elevenView").item;
                    const scroll = view.children.find(c => c.contentY !== undefined);
                    root.check(scroll.contentHeight > scroll.height && scroll.contentY > 0
                        && Math.abs(scroll.contentY - (scroll.contentHeight - scroll.height)) < 1,
                        "Opening More options scrolls to its categories");
                    panel.applications.preferences = {pinned: ["app0.desktop"], recent: []};
                    root.check(view.pageCount === 1 && view.pinnedPage === 0
                        && !view.controls().some(c => c.objectName === "elevenPage0"), "One page has no pager");
                    Theme.themeName = "cielo";
                    phase++;
                } else if (phase === 3) {
                    root.check(!panel.elevenLayout && !panel.elevenHome, "Theme changes restore original view");
                    root.check(panel.implicitWidth === Theme.menuWidth, "Original width restored");
                    root.check(widget.implicitWidth === originalWidget.implicitWidth, "Original widget geometry restored");
                    root.check(widget.contentColor === originalWidget.contentColor, "Original widget color restored");
                    console.log("ELEVEN_OK"); Qt.quit();
                }
                running = true;
            } catch (error) { console.error(error); Qt.exit(1); }
        }
    }
}
'''
