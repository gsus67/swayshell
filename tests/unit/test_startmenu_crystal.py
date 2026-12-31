"""The live Crystal home view of Start."""

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
QS = shutil.which("quickshell")
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.probe_process import probe_clock, run_in_group, with_probe_clock


class CrystalLayoutTests(unittest.TestCase):
    # Seconds. The probe gives up at the limit, counted from the launch of qs, before the test is killed.
    PROBE_LIMIT = 7
    PROBE_TIMEOUT = 15

    @unittest.skipUnless(QS, "Quickshell requerido")
    def test_live_layout_keyboard_shared_actions_sizes_and_theme_change(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = root / "shell"
            session.mkdir()
            for name in ("core", "ui", "modules", "icons"):
                (session / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            for name in ("i18n", "themes", "bin", "lib"):
                (root / name).symlink_to(ROOT / name, target_is_directory=True)
            (session / "shell.qml").write_text(PROBE, encoding="utf-8")
            # The probe waits for installed applications; a bare system may have none.
            applications = root / "data" / "applications"
            applications.mkdir(parents=True)
            for name in ("editor", "files"):
                (applications / f"swayshell-probe-{name}.desktop").write_text(
                    f"[Desktop Entry]\nType=Application\nName=Probe {name}\nExec=/usr/bin/true\n", encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": str(root / "config"),
                   "XDG_STATE_HOME": str(root / "state"), "XDG_DATA_HOME": str(root / "data"),
                   # The probe counts its 7 s from the launch of qs, not from its first tick (#436).
                   **probe_clock(self.PROBE_LIMIT, self.PROBE_TIMEOUT)}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(session / "shell.qml"), "--no-color"],
                timeout=self.PROBE_TIMEOUT, env=env)
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("CRYSTAL_OK", output)
            self.assertNotIn("TypeError", output)
            self.assertNotIn("ReferenceError", output)


PROBE = with_probe_clock(r'''
import QtQuick
import QtTest
import Quickshell
import qs.core
import "modules/startmenu" as Start
ShellRoot {
    id: root
    function check(value, message) { if (!value) throw new Error(message); }
    TestCase { id: keys; when: false }
    // Positioners (the category strip's Grid, the page Columns) only place their children on the
    // next polish, and a slow first frame can come after the poll. pinnedRows reads the strip's
    // height and the pages read their contents, so the tree is placed first, inner ones first.
    // The walk is depth-first, so a Flickable is placed before the strip that comes after it; a
    // strip that was out of date changes pinnedRows and the pinned grid's height once placed, and
    // the contents measured before that are stale. The second pass measures them again.
    function placeAll(item) {
        for (const child of item.children)
            placeAll(child);
        if (typeof item.forceLayout === "function")
            item.forceLayout();
    }
    function layOut(item) {
        placeAll(item);
        placeAll(item);
    }
    // What decides the page grid, read when a check fails so that a failure in CI explains itself:
    // columns come from the width; pinnedRows from the height, the tile and header heights (the font)
    // and the footer strip (its Grid's rows); pageCount from the pinned apps.
    function describe(view) {
        const footer = root.find(view, "crystalFooter");
        const strip = root.find(view, "crystalStrip");
        const scroll = root.find(view, "crystalScroll");
        return JSON.stringify({
            width: view.width, height: view.height, columns: view.columns,
            pinnedRows: view.pinnedRows, pageSize: view.pageSize, pageCount: view.pageCount,
            pinned: view.controller.elevenPinned.length, tileHeight: view.tileHeight,
            headerHeight: view.headerHeight, recentTileHeight: view.recentTileHeight,
            bodyLine: view.bodyLine, labelLine: view.labelLine, font: Theme.fontFamily,
            footerHeight: footer?.height, stripHeight: strip?.height, stripColumns: strip?.columns,
            stripWidth: strip?.width, scrollHeight: scroll?.height,
            contentHeight: scroll?.contentHeight, panelHeight: panel.implicitHeight, panelSetHeight: panel.height,
            panelWidth: panel.implicitWidth, textScale: Theme.textScale,
            needed: root.rowsNeeded(view), expected: root.expectedRows(view)
        });
    }
    // The heights must follow from the measured text lines, which stay within fixed bounds for the
    // 100 % sizes: a font gone wrong or an inflated height fails here instead of quietly lowering
    // the number of rows the menu can show. With the minimum metrics (a body line of up to 16 px)
    // the anchored tiles and the header have fixed sizes, whatever the formula in the product says;
    // the recent tiles only have a maximum.
    function checkMetrics(view) {
        const body = view.bodyLine;
        const label = view.labelLine;
        const shown = "bodyLine " + body + ", labelLine " + label + ", tile " + view.tileHeight
            + ", recent " + view.recentTileHeight + ", header " + view.headerHeight;
        root.check(body >= 12 && body <= 20 && label >= 10 && label <= 20,
            "The text lines are out of bounds: " + shown);
        root.check(view.tileHeight === Math.max(92, 2 * 8 + 36 + 6 + 2 * body)
            && view.recentTileHeight === Math.max(72, 2 * 8 + 28 + 6 + 2 * body)
            && view.headerHeight === Math.max(28, label + 8),
            "The heights do not follow from the text lines: " + shown);
        if (body <= 16)
            root.check(view.tileHeight === 92 && view.recentTileHeight <= 82
                && view.headerHeight === 28, "Sizes with minimum metrics (recent: maximum only): " + shown);
    }
    // The height the view needs for three pinned rows, from what it measured (the font decides it).
    function rowsNeeded(view) {
        const footer = root.find(view, "crystalFooter");
        root.check(footer, "The footer strip must exist");
        return 3 * view.tileHeight + view.headerHeight + view.recentTileHeight + 80 + footer.height;
    }
    // Three rows where the measured height allows them and two otherwise: with a taller font the same
    // screen holds two. Comparing pinnedRows === expectedRows(view) only checks coherence: both come from the
    // same measured heights, so it does not prove that the rule itself (three rows or two) is right; that is
    // what fitRows, with its fixed 3 and 2, and the explicit row counts of the checks below do.
    function expectedRows(view) {
        return view.height >= root.rowsNeeded(view) ? 3 : 2;
    }
    // Sizes the menu from the measured heights so that exactly three rows fit (3) or one pixel less
    // (2), whatever the font, and checks the rows and that the contents fit without scrolling.
    function fitRows(view, rows) {
        root.checkMetrics(view);
        const chrome = panel.height - view.height;
        panel.height = chrome + root.rowsNeeded(view) - (rows === 3 ? 0 : 1);
        root.layOut(view);
        const scroll = root.find(view, "crystalScroll");
        root.check(view.pinnedRows === rows && root.expectedRows(view) === rows
            && scroll.contentHeight <= scroll.height,
            rows + " pinned rows fit without overflow: " + root.describe(view));
    }
    function restoreHeight() {
        panel.height = Qt.binding(() => panel.implicitHeight);
    }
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
        // PROBE_CLOCK
        onTriggered: {
            if (clockMissing())
                return;
            if (Date.now() - launchedAt > limit) {
                console.error("CRYSTAL_TIMEOUT", phase, "after", Date.now() - launchedAt, "ms");
                Qt.exit(1);
                return;
            }
            // keys.* spins the event loop: stop so this handler is not re-entered midway.
            running = false;
            try {
                if (phase === 0) {
                    root.check(!panel.homeLayout, "Default must use original layout");
                    Theme.themeName = "crystalshell";
                    phase++;
                } else if (phase === 1 && panel.homeShown && panel.applications.entries.length
                        && root.preferencesReady && !panel.applications.loading) {
                    const loader = root.find(panel, "crystalView");
                    root.check(loader?.item, "Crystal view must load");
                    root.check(!panel.elevenLayout && !panel.elevenHome, "Crystal is not Eleven");
                    root.check(panel.implicitWidth === 720 && panel.implicitHeight === 600, "Crystal size");
                    root.check(widget.implicitWidth >= 40 && widget.contentColor === Theme.accent, "Accent and click width");
                    const powerButton = loader.item.controls().slice(-1)[0];
                    root.check(powerButton.objectName === "crystalPower", "Power closes the strip");
                    powerButton.forceActiveFocus();
                    // The panel's own deferred probe may already have checked once.
                    const before = power.refreshes;
                    keys.keyClick(Qt.Key_Return);
                    root.check(loader.item.energyMenu.visible, "Keyboard opens power menu");
                    root.check(power.refreshes === before + 1, "Opening the menu checks hibernation once");
                    const menu = loader.item.energyMenu;
                    const entry = id => { for (let i = 0; i < menu.count; i++) if (menu.itemAt(i).modelData.id === id) return menu.itemAt(i); return null; };
                    root.check(menu.count === 6, "The menu always holds the six actions");
                    // Not checked yet: Suspend and Hibernate are listed but dimmed (the mock cannot do either).
                    root.check(entry("suspend").visible && entry("hibernate").visible, "Sleep actions are listed until checked");
                    root.check(!entry("suspend").enabled && !entry("hibernate").enabled, "Unchecked sleep actions are dimmed");
                    root.check(entry("lock").enabled && entry("reboot").enabled, "The other actions stay enabled");
                    keys.keyClick(Qt.Key_Down);
                    const highlighted = menu.currentIndex;
                    const hibernate = entry("hibernate");
                    root.check(highlighted >= 0, "The keyboard highlights an action");
                    power.answer();
                    // The check ends with the menu open: the same items stay (and the highlight), two hide.
                    root.check(!entry("suspend").visible && !hibernate.visible, "Unavailable sleep actions hidden once checked");
                    root.check(entry("hibernate") === hibernate && menu.count === 6, "The open menu keeps its items");
                    root.check(menu.currentIndex === highlighted, "The keyboard highlight survives the check");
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
                    const strip = loader.item.controls().map(c => c.objectName);
                    root.check(panel.categories.filter(c => c.id !== "energy")
                        .every(c => strip.includes("crystal-" + c.id)), "Every category is in the strip");
                    root.check(panel.pages.system.some(c => c.id === "security" && c.submenu), "Security submenu retained in System");
                    root.check(["firewall", "disks", "autologin"].every(id =>
                        panel.pages.security.some(c => c.id === id)), "Security actions retained");
                    panel.applications.preferences = {pinned: [panel.applications.entries[0].id], recent: [panel.applications.entries[1]?.id]};
                    root.check(panel.elevenPinned.length === 1, "Shared pins");
                    panel.handleKey({key: Qt.Key_Down, isAutoRepeat: false});
                    root.check(loader.item.focusedControl?.objectName === "crystalAllApps", "Search down focuses button");
                    keys.keyClick(Qt.Key_Return);
                    root.check(panel.page === "all-apps", "Enter opens All applications");
                    const target = panel.visibleEntries.find(row => row.page === "apps");
                    root.check(!panel.homeShown && target, "All applications lists installed apps");
                    const field = panel.searchField;
                    field.text = "zzzz-no-such-app";
                    root.check(panel.visibleEntries.length === 0, "All applications search can be empty");
                    field.text = target.label;
                    root.check(panel.visibleEntries.some(row => row.id === target.id), "All applications search finds an app");
                    field.clear();
                    panel.back();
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
                        recent: ["app25.desktop", "app26.desktop", "app0.desktop"]};
                    const names = () => view.controls().map(c => c.objectName);
                    const control = name => view.controls().find(c => c.objectName === name);
                    // How many rows fit depends on the font: the expected count is worked out from the
                    // measured heights and the content must not overflow. Both branches run in this
                    // execution, sizing the menu from those heights: exactly three rows, and one pixel short.
                    root.layOut(view);
                    const natural = root.find(view, "crystalScroll");
                    root.check(view.columns === 6 && view.pinnedRows === root.expectedRows(view)
                        && view.pageCount === 2 && view.pageCount === Math.ceil(20 / view.pageSize)
                        && natural.contentHeight <= natural.height,
                        "Six columns, the rows that fit per page, no overflow: " + root.describe(view));
                    const exercise = rows => {
                        root.fitRows(view, rows);
                        root.check(view.pageSize === 6 * rows && view.pageCount === 2,
                            rows + " rows per page of six: " + root.describe(view));
                        root.check(names().includes("crystalPage1"), "Pager is reachable by keyboard");
                        root.check(view.recentRows.map(e => e.id).join() === "app25.desktop,app26.desktop",
                            "Recent row skips pinned apps");
                        const tiles = () => view.controls().filter(c => c.objectName.startsWith("crystal-app")
                            && c.objectName.endsWith(".desktop"));
                        root.check(tiles().length === view.pageSize, "First page is full: " + root.describe(view));
                        const first = tiles()[0];
                        first.forceActiveFocus();
                        root.check(first.activeFocus && view.focusedControl === first, "First pinned app takes focus");
                        keys.keyClick(Qt.Key_PageDown);
                        root.check(view.pinnedPage === 1, "PageDown turns the page");
                        root.check(view.focusedControl?.objectName === "crystal-app" + view.pageSize + ".desktop"
                            && view.focusedControl.activeFocus, "Focus follows to the new page");
                        keys.keyClick(Qt.Key_PageUp);
                        root.check(view.pinnedPage === 0, "PageUp goes back");

                        panel.searchField.forceActiveFocus();
                        keys.keyClick(Qt.Key_PageDown);
                        root.check(view.pinnedPage === 1 && panel.searchField.activeFocus,
                            "PageDown from search turns the page");
                        keys.keyClick(Qt.Key_PageUp);
                        root.check(view.pinnedPage === 0, "PageUp from search goes back");

                        const dot = control("crystalPage1");
                        dot.forceActiveFocus();
                        keys.keyClick(Qt.Key_Return);
                        root.check(view.pinnedPage === 1 && dot.Accessible.checked
                            && !control("crystalPage0").Accessible.checked, "Page dot activates and is checked");
                        control("crystalPage0").forceActiveFocus();
                        keys.keyClick(Qt.Key_Return);
                        root.check(view.pinnedPage === 0, "First dot returns");

                        const press = (from, key, expected, message) => {
                            from.forceActiveFocus();
                            keys.keyClick(key);
                            root.check(view.focusedControl === expected && expected.activeFocus,
                                message + ": " + view.focusedControl?.objectName);
                        };
                        const recent = () => view.controls().filter(c => c.objectName.startsWith("crystal-recent-"));
                        press(tiles()[0], Qt.Key_Right, tiles()[1], "Right moves along the row");
                        press(tiles()[1], Qt.Key_Left, tiles()[0], "Left moves back");
                        press(tiles()[0], Qt.Key_Down, tiles()[view.columns], "Down moves by row");
                        press(tiles()[view.pageSize - view.columns], Qt.Key_Down, control("crystalPage0"),
                            "Last pinned row goes down to the dots");
                        press(control("crystalPage1"), Qt.Key_Down, recent()[1], "Dots go down to Recent");
                        press(recent()[0], Qt.Key_Down, control("crystal-apps"), "Recent goes down to the strip");
                        press(control("crystal-apps"), Qt.Key_Up, recent()[0], "The strip goes up to Recent");
                        press(control("crystalPower"), Qt.Key_Down, control("crystalAllApps"), "Down wraps to the top");
                        control("crystalPower").forceActiveFocus();
                        keys.keyClick(Qt.Key_Tab);
                        root.check(panel.closeButton.activeFocus, "Tab reaches the close button");
                        keys.keyClick(Qt.Key_Tab);
                        root.check(control("crystalAllApps").activeFocus, "Tab wraps to the top");
                        panel.searchField.forceActiveFocus();
                        keys.keyClick(Qt.Key_Backtab, Qt.ShiftModifier);
                        root.check(panel.closeButton.activeFocus, "Shift+Tab from search reaches the close button");
                        keys.keyClick(Qt.Key_Backtab, Qt.ShiftModifier);
                        root.check(control("crystalPower").activeFocus,
                            "Shift+Tab from the close button reaches the last control");
                        control("crystalAllApps").forceActiveFocus();
                        keys.keyClick(Qt.Key_Up);
                        root.check(panel.searchField.activeFocus, "Up from the header returns to search");

                        tiles()[0].forceActiveFocus();
                        keys.keyClick("a");
                        root.check(panel.searchField.text === "a" && panel.searchField.activeFocus && !panel.homeShown,
                            "Typing on a tile starts a search");
                        panel.searchField.clear();
                        root.check(panel.homeShown, "Clearing the search returns home");
                    };
                    exercise(3);
                    exercise(2);
                    root.restoreHeight();

                    // Screens of 1366x768 and 1024x600: the menu fits and nothing needs scrolling.
                    panel.screen = {width: 1366, height: 768};
                    phase++;
                } else if (phase === 2) {
                    const view = root.find(panel, "crystalView").item;
                    const scroll = root.find(view, "crystalScroll");
                    root.layOut(view);
                    root.checkMetrics(view);
                    // The menu keeps its 600 px; three rows or two depending on the font, never
                    // overflowing.
                    root.check(panel.implicitHeight === 600
                        && view.pinnedRows === root.expectedRows(view)
                        && scroll.contentHeight <= scroll.height,
                        "1366x768 fits its rows: " + root.describe(view));
                    // A fixed expectation, independent of the formula: with the minimum metrics (a
                    // body line of up to 16 px) the view holds three rows.
                    root.check(view.bodyLine > 16 || view.pinnedRows === 3,
                        "1366x768 holds three rows with minimum metrics: " + root.describe(view));
                    panel.screen = {width: 1024, height: 600};
                    phase++;
                } else if (phase === 3) {
                    const view = root.find(panel, "crystalView").item;
                    const scroll = root.find(view, "crystalScroll");
                    root.layOut(view);
                    root.checkMetrics(view);
                    // The view is shorter than the height its three rows need with any font, so
                    // it shows two.
                    root.check(panel.implicitHeight <= 600 && view.pinnedRows === root.expectedRows(view)
                        && view.pinnedRows === 2 && scroll.contentHeight <= scroll.height,
                        "1024x600 fits two rows: " + root.describe(view));
                    const power = view.controls().slice(-1)[0];
                    root.check(power.mapToItem(view, 0, power.height).y <= view.height + 0.5, "The strip stays inside");
                    panel.screen = {width: 800, height: 700};
                    Theme.themeName = "eleven";
                    phase++;
                } else if (phase === 4) {
                    root.check(panel.elevenHome && root.find(panel, "elevenView")?.item
                        && !root.find(panel, "crystalView"), "Switching to Eleven rebuilds the view");
                    root.check(panel.searchField.activeFocus, "The search keeps the keyboard");
                    Theme.themeName = "cielo";
                    phase++;
                } else if (phase === 5) {
                    root.check(!panel.homeLayout && !panel.homeShown, "Theme changes restore original view");
                    root.check(panel.implicitWidth === Theme.menuWidth, "Original width restored");
                    console.log("CRYSTAL_OK"); Qt.quit();
                }
                running = true;
            } catch (error) { console.error(error); Qt.exit(1); }
        }
    }
}
''', "CRYSTAL")
