"""The classic Start menu with the keyboard alone: no close button, Escape closes."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.test_settings_page import PROBE_HEAD, QS, run_probe

PROBE = PROBE_HEAD + r'''
    function focused(name, step) {
        check(win.activeFocusItem?.objectName === name,
            step + ": the focus should be on " + name + ", it is on " + win.activeFocusItem?.objectName);
    }
    // Tab (or Shift+Tab) from the search field through the controls of the page and back to it.
    function ring(names) {
        panel.searchField.forceActiveFocus();
        focused("menuSearch", "start");
        for (const name of names.concat("menuSearch")) {
            keys.keyClick(Qt.Key_Tab);
            focused(name, "Tab");
        }
        for (const name of names.slice().reverse().concat("menuSearch")) {
            keys.keyClick(Qt.Key_Backtab, Qt.ShiftModifier);
            focused(name, "Shift+Tab");
        }
    }
    Timer {
        id: poll
        running: true; interval: 100; repeat: true
        property int ticks: 0
        onTriggered: {
            if (++ticks > 100) { console.error("STARTCLOSE_TIMEOUT"); Qt.exit(1); return; }
            if (panel.visibleEntries.length < 2)
                return;
            // keys.* spins the event loop: stop so this handler is not re-entered midway.
            poll.stop();
            try {
                root.check(!panel.homeShown, "The classic layout is under test");
                root.check(!root.find(panel, "menuClose"), "The Start menu has no close button");
                root.ring([]);

                const list = root.find(panel, "menuList");
                root.check(list.currentIndex === 0, "The first entry starts selected");
                keys.keyClick(Qt.Key_Tab);
                root.focused("menuSearch", "Tab before Down");
                keys.keyClick(Qt.Key_Down);
                root.focused("menuSearch", "Down after Tab");
                root.check(list.currentIndex === 1, "Down moves the selection: " + list.currentIndex);
                const selected = panel.visibleEntries[1];
                root.check(selected.submenu, "The selected entry opens a page");
                keys.keyClick(Qt.Key_Return);
                root.check(!panel.closing && panel.page === selected.id, "Enter opens it: " + panel.page);

                panel.setPage("root");
                panel.searchField.forceActiveFocus();
                keys.keyClick(Qt.Key_Tab);
                keys.keyClick("a");
                root.focused("menuSearch", "Typing after Tab");
                root.check(panel.searchField.text === "a", "The letter is typed: " + panel.searchField.text);
                panel.searchField.clear();

                panel.setPage("timezone");
                root.ring(["hourFormat-24", "hourFormat-12"]);

                panel.services = ({power, settingsWriter: writer,
                    appearance: {running: false, messageKey: ""}});
                Theme.panelBackgroundMode = "glass";
                panel.setPage("appearance-panels");
                root.ring(["transparencySlider", "autoTransparency"]);

                panel.setPage("autologin");
                const security = root.find(panel, "startSecurity").item;
                for (let tries = 0; !security.stateKnown && !security.probeError; tries++) {
                    root.check(tries < 100, "The state of the automatic login is never read");
                    keys.wait(50);
                }
                // A fixed state, whatever this machine says. Nothing here confirms a change.
                security.securityState = ({user: "someone", sessions: ["a.desktop", "b.desktop"],
                    enabled: false, canEnable: true, reason: ""});
                security.selectedSession = "a.desktop";
                security.probeError = "";
                security.stateKnown = true;
                keys.wait(50);
                const sessions = ["securitySession-a.desktop", "securitySession-b.desktop"];
                root.ring(sessions.concat("securityToggle"));

                root.find(security, "securityToggle").forceActiveFocus();
                keys.keyClick(Qt.Key_Return);
                root.focused("securityCancel", "Asking to enable");
                root.ring(sessions.concat("securityConfirm", "securityCancel"));
                root.find(security, "securityCancel").forceActiveFocus();
                keys.keyClick(Qt.Key_Return);
                root.focused("securityToggle", "Cancelling");
                keys.keyClick(Qt.Key_Escape);
                root.check(panel.page !== "autologin", "Escape leaves the page: " + panel.page);
                root.focused("menuSearch", "Escape on the page");

                console.log("STARTCLOSE_OK");
                Qt.quit();
            } catch (error) {
                console.error("STARTCLOSE_FAIL", error.message);
                Qt.exit(1);
            }
        }
    }
}
'''


@unittest.skipUnless(QS, "Quickshell requerido")
class StartMenuCloseButtonTests(unittest.TestCase):
    def test_tab_goes_round_the_controls_without_a_close_button(self):
        run_probe(self, PROBE, "STARTCLOSE_OK")


if __name__ == "__main__":
    unittest.main()
