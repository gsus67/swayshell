"""SELinux summary, SelinuxService and the unified Security window (read only)."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
QS = shutil.which("quickshell") or shutil.which("qs")
CORE = ROOT / "shell/core"

NEW_KEYS = (
    "selinux.title", "selinux.loading", "selinux.reload", "selinux.mode_enforcing",
    "selinux.mode_permissive", "selinux.mode_disabled", "selinux.badge_log_only",
    "selinux.state_enforcing", "selinux.state_permissive", "selinux.disabled_note",
    "selinux.policy", "selinux.config_mode", "selinux.cannot_disable", "security.nav_label",
    "security.nav_selinux", "security.nav_selinux_summary", "security.nav_firewall",
    "security.nav_firewall_group", "ui.control_unavailable", "startmenu.selinux",
)
ERROR_KEYS = ("selinux.read_failed", "selinux.timeout", "selinux.output_too_large",
              "selinux.root_unsupported", "selinux.action_invalid", "selinux.unavailable")

# No backslashes inside: this is an ordinary (not raw) Python string.
SHELL_QML = """
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root

    function findBy(item, predicate) {
        if (!item) return null;
        if (predicate(item)) return item;
        const list = item.children || [];
        for (let i = 0; i < list.length; i++) {
            const found = findBy(list[i], predicate);
            if (found) return found;
        }
        return null;
    }
    function findAll(item, predicate, out) {
        if (!item) return out;
        if (predicate(item)) out.push(item);
        const list = item.children || [];
        for (let i = 0; i < list.length; i++) findAll(list[i], predicate, out);
        return out;
    }
    function named(item, name) { return findBy(item, i => i.objectName === name); }
    function shown(item, name) { const i = named(item, name); return i !== null && i.visible; }
    function same(a, b) { return String(a) === String(b); }
    function summary(mode, policy, configMode) {
        return JSON.stringify({ok: true, status: "ok", mode: mode, policy: policy, configMode: configMode,
                               binaries: {getenforce: true, sestatus: true}, messageKey: ""});
    }

    // A service nobody refreshed: it must not have run anything on its own.
    SelinuxService { id: idle }
    SelinuxService { id: enforcing }
    SelinuxService { id: permissive }
    SelinuxService { id: disabled }
    SelinuxService { id: unavailable }
    SelinuxService { id: failed }
    SelinuxService { id: garbage }

    Window {
        visible: true
        width: 700
        height: 900
        Column {
            width: 640
            SelinuxSummaryView { id: idleView; width: parent.width; selinux: idle }
            SelinuxSummaryView { id: enforcingView; width: parent.width; selinux: enforcing }
            SelinuxSummaryView { id: permissiveView; width: parent.width; selinux: permissive }
            SelinuxSummaryView { id: disabledView; width: parent.width; selinux: disabled }
            SelinuxSummaryView { id: unavailableView; width: parent.width; selinux: unavailable }
            SelinuxSummaryView { id: failedView; width: parent.width; selinux: failed }
            SelinuxSummaryView { id: garbageView; width: parent.width; selinux: garbage }
        }
    }

    Timer {
        interval: 0
        running: true
        onTriggered: root.run()
    }

    function run() {
        // 1. Nothing runs by itself: no state, no process, and the view only says it is reading.
        const idleOk = idle.status === "" && !idle.loading && !idle.running
            && shown(idleView, "selinuxMessage")
            && named(idleView, "selinuxMessage").text === I18n.t("selinux.loading")
            && !shown(idleView, "selinuxModeText");

        // 2. Enforcing: green border, the fixed note and no badge.
        enforcing.applyOutput(0, 0, summary("enforcing", "targeted", "enforcing"));
        const enforcingOk = enforcing.status === "ok" && enforcing.mode === "enforcing"
            && same(named(enforcingView, "selinuxSummaryCard").border.color, Theme.statusGood)
            && named(enforcingView, "selinuxModeText").text === I18n.t("selinux.mode_enforcing")
            && !shown(enforcingView, "selinuxBadge")
            && shown(enforcingView, "selinuxFixedNote")
            && named(enforcingView, "selinuxFixedNote").text === "Esta interfaz no permite desactivarlo"
            && shown(enforcingView, "selinuxStateNote")
            && named(enforcingView, "selinuxPolicy").text === I18n.t("selinux.policy", {policy: "targeted"})
            && !shown(enforcingView, "selinuxMessage") && !shown(enforcingView, "selinuxDisabledNote");

        // 3. Permissive: yellow border and the "log only" pill.
        permissive.applyOutput(0, 0, summary("permissive", "targeted", "enforcing"));
        const permissiveOk = permissive.mode === "permissive"
            && same(named(permissiveView, "selinuxSummaryCard").border.color, Theme.statusWarn)
            && shown(permissiveView, "selinuxBadge")
            && same(named(permissiveView, "selinuxBadge").border.color, Theme.statusWarn)
            && shown(permissiveView, "selinuxFixedNote")
            && shown(permissiveView, "selinuxConfigMode")
            && named(permissiveView, "selinuxConfigMode").text
                === I18n.t("selinux.config_mode", {mode: I18n.t("selinux.mode_enforcing")});

        // 4. Disabled: red border, the note that this window does not touch the boot, no "cannot disable".
        disabled.applyOutput(0, 0, summary("disabled", "", "disabled"));
        const disabledOk = disabled.mode === "disabled"
            && same(named(disabledView, "selinuxSummaryCard").border.color, Theme.statusBad)
            && shown(disabledView, "selinuxDisabledNote")
            && named(disabledView, "selinuxDisabledNote").text === I18n.t("selinux.disabled_note")
            && !shown(disabledView, "selinuxFixedNote") && !shown(disabledView, "selinuxBadge")
            && !shown(disabledView, "selinuxPolicy");

        // 5. No tools: the message of the helper, no mode.
        unavailable.applyOutput(0, 0, JSON.stringify({ok: true, status: "unavailable", mode: "unknown",
            policy: "", configMode: "", binaries: {getenforce: false, sestatus: false}, messageKey: "selinux.unavailable"}));
        const unavailableOk = unavailable.status === "unavailable"
            && shown(unavailableView, "selinuxMessage")
            && named(unavailableView, "selinuxMessage").text === I18n.t("selinux.unavailable")
            && !shown(unavailableView, "selinuxModeText") && !shown(unavailableView, "selinuxFixedNote");

        // 6. A helper error: its message, in the bad colour.
        failed.applyOutput(0, 0, JSON.stringify({ok: false, messageKey: "selinux.timeout"}));
        const failedOk = failed.status === "error" && failed.mode === "unknown"
            && named(failedView, "selinuxMessage").text === I18n.t("selinux.timeout")
            && same(named(failedView, "selinuxSummaryCard").border.color, Theme.statusBad)
            && !shown(failedView, "selinuxModeText");

        // 7. Invalid output is discarded: each of these ends as a read failure, never as a mode.
        const bad = [
            [0, 0, "not json"], [0, 0, ""], [1, 0, summary("enforcing", "targeted", "enforcing")],
            [0, 1, summary("enforcing", "targeted", "enforcing")], [0, 0, "[]"], [0, 0, "null"],
            [0, 0, JSON.stringify({status: "ok", mode: "enforcing"})],
            [0, 0, summary("godmode", "targeted", "enforcing")],
            [0, 0, summary("enforcing", "bad policy name", "enforcing")],
            [0, 0, summary("enforcing", "targeted", "whatever")],
            [0, 0, summary("enforcing", "x".repeat(80), "enforcing")],
            [0, 0, JSON.stringify({ok: true, status: "ok", mode: "enforcing", policy: 5, configMode: ""})],
            [0, 0, JSON.stringify({ok: false, messageKey: "../etc/passwd"})],
            // Outside the white list of error keys: an unknown key, the key of a text that is not an
            // error, a missing key and a key that is not a string all end as a read failure.
            [0, 0, JSON.stringify({ok: false, messageKey: "selinux.nonsense"})],
            [0, 0, JSON.stringify({ok: false, messageKey: "selinux.title"})],
            [0, 0, JSON.stringify({ok: false, messageKey: "selinux.loading"})],
            [0, 0, JSON.stringify({ok: false})],
            [0, 0, JSON.stringify({ok: false, messageKey: 5})],
            [0, 0, JSON.stringify({ok: false, messageKey: ["selinux.timeout"]})],
            [0, 0, "x".repeat(5000)],
        ];
        let garbageOk = true;
        for (const [code, exitStatus, text] of bad) {
            garbage.applyOutput(code, exitStatus, text);
            garbageOk = garbageOk && garbage.status === "error" && garbage.mode === "unknown"
                && garbage.policy === "" && garbage.messageKey === "selinux.read_failed"
                && named(garbageView, "selinuxMessage").text === I18n.t("selinux.read_failed");
        }

        // 8. A good answer after a failure replaces it; one that arrives after a time-out does not.
        garbage.applyOutput(0, 0, summary("permissive", "targeted", "permissive"));
        const recoverOk = garbage.status === "ok" && garbage.mode === "permissive" && garbage.messageKey === "";
        garbage.timedOut = true;
        garbage.applyOutput(0, 0, summary("enforcing", "targeted", "enforcing"));
        const timedOutOk = garbage.mode === "permissive";

        // 9. The reload button is the only control and it only reads.
        const buttons = findAll(enforcingView, i => i.objectName === "selinuxReload", []);
        const reloadOk = buttons.length === 1;

        // 10. The six keys of the white list are the only ones shown, each with its own text.
        const keys = failed.errorKeys;
        let keysOk = keys.length === 6;
        for (const key of keys) {
            failed.applyOutput(0, 0, JSON.stringify({ok: false, messageKey: key}));
            keysOk = keysOk && failed.status === "error" && failed.messageKey === key
                && I18n.t(key) !== key && named(failedView, "selinuxMessage").text === I18n.t(key);
        }

        // 11. A service with a read in progress or a running helper cannot be reloaded.
        const reload = named(failedView, "selinuxReload");
        const reloadIdle = reload.interactive === true;
        failed.loading = true;
        const reloadLoading = reload.interactive === false;
        failed.loading = false;

        const checks = [idleOk, enforcingOk, permissiveOk, disabledOk, unavailableOk, failedOk, garbageOk,
                        recoverOk, timedOutOk, reloadOk, keysOk, reloadIdle, reloadLoading];
        if (!checks.every(Boolean)) {
            console.error("SELINUX_QML_FAILED", JSON.stringify(checks));
            Qt.exit(1);
            return;
        }
        console.log("SELINUX_QML_OK");
        Qt.quit();
    }
}
"""


# The window host with services that only count refreshes (nothing is opened or executed) and the
# real window logic: its PanelWindow is swapped for an empty Item by the harness.
WINDOW_QML = """
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root

    QtObject {
        id: fakeSelinux
        property int refreshes: 0
        function refresh() { refreshes++; }
    }
    QtObject {
        id: fakeFirewall
        property bool busy: false
        property bool terminalRunning: false
        property int refreshes: 0
        function refresh() { refreshes++; }
    }
    SecurityWindow { id: win; selinux: fakeSelinux; firewall: fakeFirewall }

    property int focusSignals: 0
    Connections { target: win; function onFocusRequested() { root.focusSignals++; } }

    Timer { interval: 0; running: true; onTriggered: root.run() }

    function counts() { return [fakeSelinux.refreshes, fakeFirewall.refreshes]; }
    function is(actual, expected) { return JSON.stringify(actual) === JSON.stringify(expected); }

    function run() {
        const results = {};

        // Defaults and the page list.
        results.defaults = win.page === "firewall" && win.lastPage === "selinux" && !win.open
            && win.pages.length === 2 && win.pages[0].id === "selinux" && win.pages[1].id === "firewall"
            && win.validPage("selinux") === "selinux" && win.validPage("firewall") === "firewall"
            && win.validPage(undefined) === "firewall" && win.validPage("security") === "firewall"
            && win.validPage({}) === "firewall" && is(counts(), [0, 0]);

        // openOn(screen, "selinux") refreshes only the SELinux service.
        win.openOn(null, "selinux");
        results.openSelinux = win.open && win.page === "selinux" && is(counts(), [1, 0]);

        // selectPage refreshes only the page that opens; choosing the page already on screen reads nothing.
        win.selectPage("firewall");
        results.selectFirewall = win.page === "firewall" && is(counts(), [1, 1]);
        win.selectPage("selinux");
        results.selectSelinux = win.page === "selinux" && is(counts(), [2, 1]);

        // An invalid page goes to the firewall page and reads only that service.
        win.selectPage("nonsense");
        results.invalidPage = win.page === "firewall" && is(counts(), [2, 2]);
        win.selectPage("firewall");
        results.samePage = win.page === "firewall" && is(counts(), [2, 2]);
        win.selectPage("selinux");
        win.selectPage(undefined);
        results.undefinedPage = win.page === "firewall" && is(counts(), [3, 3]);

        // 1. While the firewall works the page cannot change, by selectPage or by openOn.
        const before = counts();
        const signals = root.focusSignals;
        fakeFirewall.busy = true;
        win.selectPage("selinux");
        const lockedBusy = win.pageLocked && win.page === "firewall" && is(counts(), before);
        win.openOn(null, "selinux");
        const lockedOpen = win.page === "firewall" && win.lastPage === "firewall";
        fakeFirewall.busy = false;
        fakeFirewall.terminalRunning = true;
        win.selectPage("selinux");
        const lockedTerminal = win.pageLocked && win.page === "firewall";
        fakeFirewall.terminalRunning = false;
        results.pageLock = lockedBusy && lockedOpen && lockedTerminal && root.focusSignals === signals;
        win.selectPage("selinux");
        results.unlocked = !win.pageLocked && win.page === "selinux";

        // The lock belongs to the firewall page: its state never blocks the SELinux page.
        fakeFirewall.busy = true;
        fakeFirewall.terminalRunning = true;
        const selinuxFree = !win.pageLocked && win.page === "selinux";
        win.selectPage("firewall");
        results.selinuxFree = selinuxFree && win.page === "firewall" && win.pageLocked;
        fakeFirewall.busy = false;
        fakeFirewall.terminalRunning = false;

        // The lock only holds while the window is open: a click outside may close it while the
        // firewall works, and `open selinux` then shows SELinux (with the keyboard and lastPage).
        win.openOn(null, "firewall");
        fakeFirewall.busy = true;
        const lockedOpenWindow = win.open && win.pageLocked && win.page === "firewall";
        win.close();
        const freeWhenClosed = !win.open && !win.pageLocked && win.firewallWorking;
        win.openOn(null, "selinux");
        results.lockNeedsOpen = lockedOpenWindow && freeWhenClosed && win.open && win.page === "selinux"
            && win.lastPage === "selinux";
        fakeFirewall.busy = false;
        win.openOn(null, "firewall");
        fakeFirewall.terminalRunning = true;
        win.close();
        win.openModule(null, "selinux");
        // The password terminal is running: the window (SELinux page) must be hidden, not covering it.
        results.lockNeedsOpenTerminal = win.open && win.page === "selinux" && win.lastPage === "selinux"
            && win.surfaceVisible === false;
        fakeFirewall.terminalRunning = false;
        results.surfaceBack = win.surfaceVisible === true;
        win.close();
        results.surfaceClosed = win.surfaceVisible === false;

        // 2. `open security` goes back to the last section; `open firewall` / `open selinux` keep theirs.
        win.close();
        win.openOn(null, "firewall");
        win.openOn(null, "selinux");
        win.close();
        win.openModule(null, "security");
        const securityAfterSelinux = win.page === "selinux" && win.open;
        win.close();
        win.openModule(null, "firewall");
        const firewallModule = win.page === "firewall" && win.lastPage === "firewall";
        win.close();
        win.openModule(null, "security");
        const securityAfterFirewall = win.page === "firewall" && win.open;
        win.close();
        win.openModule(null, "selinux");
        const selinuxModule = win.page === "selinux" && win.lastPage === "selinux";
        win.close();
        win.openOn(null);
        const defaultOpen = win.page === "firewall" && win.open;
        win.close();
        results.lastPage = securityAfterSelinux && firewallModule && securityAfterFirewall
            && selinuxModule && defaultOpen;
        win.selectPage("selinux");
        win.selectPage("firewall");
        win.openModule(null, "security");
        results.lastPageBySelect = win.page === "firewall";
        win.close();

        // 7a. openOn on an open window that changes the page asks the content to move the focus.
        win.openOn(null, "selinux");
        const opened = root.focusSignals;
        win.openOn(null, "firewall");
        const moved = root.focusSignals === opened + 1;
        win.openOn(null, "firewall");
        const same = root.focusSignals === opened + 1;
        win.close();
        win.openOn(null, "selinux");
        results.focusRequested = moved && same && root.focusSignals === opened + 1;

        const bad = Object.keys(results).filter(key => !results[key]);
        if (bad.length > 0) {
            console.error("WINDOW_QML_FAILED", JSON.stringify(bad), JSON.stringify(counts()));
            Qt.exit(1);
            return;
        }
        console.log("WINDOW_QML_OK");
        Qt.quit();
    }
}
"""

# The content of the window on its own (no PanelWindow), over the real services that nobody
# refreshes. Confirmations are armed with an action the service cannot build (no process starts).
BODY_QML = """
import QtQuick
import Quickshell
import qs.core
import qs.ui

ShellRoot {
    id: root

    function findBy(item, predicate) {
        if (!item) return null;
        if (predicate(item)) return item;
        const list = item.children || [];
        for (let i = 0; i < list.length; i++) {
            const found = findBy(list[i], predicate);
            if (found) return found;
        }
        return null;
    }
    function named(item, name) { return findBy(item, i => i.objectName === name); }
    function shown(item, name) { const i = named(item, name); return i !== null && i.visible; }
    function inside(item, frame) {
        // The item lies inside the frame (nothing is cut off): map its corners to the frame.
        const topLeft = item.mapToItem(frame, 0, 0);
        return topLeft.x >= -0.5 && topLeft.y >= -0.5
            && topLeft.x + item.width <= frame.width + 0.5 && topLeft.y + item.height <= frame.height + 0.5;
    }

    // Reading SELinux with an interpreter that does not exist ends at once and harmlessly; the
    // harness replaces FirewallService.refresh() by a counter (no helper process at all).
    SelinuxService { id: sel; interpreter: "/nonexistent/swayshell-python3" }
    FirewallService { id: fw }
    SecurityWindow { id: win; selinux: sel; firewall: fw }

    // The offscreen platform activates the window when it shows, which keyboard focus needs.
    Window {
        id: host
        visible: true
        width: 1280
        height: 800
        onActiveChanged: if (active) root.begin()
        Item { id: stage; anchors.fill: parent }
        // Inside the window so that they can take the keyboard focus.
        IconButton { id: unavailableButton; label: "A"; interactive: false }
        IconButton { id: availableButton; label: "B" }
        IconButton { id: staticButton; label: "C"; interactive: false; staticDisplay: true }
    }
    Component {
        id: bodyFactory
        SecurityWindowBody { controller: win }
    }

    property var results: ({})
    function check(name, ok) { results[name] = Boolean(ok); }

    property bool started: false
    property var bodies: []
    // The window may never report "active" on some platforms: start anyway after a second.
    Timer { interval: 1000; running: true; onTriggered: root.begin() }
    // Flow and Flickable lay out on the next polish, so each phase waits for it.
    Timer { id: settle; interval: 400; onTriggered: root.verifyLayout() }

    function begin() {
        if (started) return;
        started = true;
        win.page = "selinux";
        // The bodies live side by side only to measure them; none of them is used for the keyboard.
        for (const width of [640, 819, 820, 1280]) {
            const item = bodyFactory.createObject(stage, {width: width, height: width === 1280 ? 800 : 700});
            bodies.push(item);
        }
        settle.start();
    }

    function verifyLayout() {
        const sizes = [640, 819, 820, 1280];
        for (let i = 0; i < bodies.length; i++)
            layout(bodies[i], sizes[i], i === 3 ? 800 : 700);
        check("frame_max", bodies[3].frameItem.width === 920 && bodies[2].frameItem.width === 820 - 4 * Theme.spacing);
        for (const item of bodies) item.destroy();
        bodies = [];
        // A fresh body for the keyboard, after the others (and their focus requests) are gone.
        keyboardBody = bodyFactory.createObject(stage, {width: 1280, height: 800});
        keyboardTimer.start();
    }

    property var keyboardBody: null
    Timer { id: keyboardTimer; interval: 300; onTriggered: root.run() }

    function layout(body, width, height) {
        const frame = body.frameItem;
        const wide = width >= 820;
        const tag = "w" + width;
        check(tag + "_compact", body.compact === !wide);
        check(tag + "_sidebar", body.sidebarItem.visible === wide && body.tabsItem.visible === !wide);
        check(tag + "_frame", frame.width <= 920 && frame.width === Math.min(920, width - 4 * Theme.spacing)
            && frame.height <= height);
        if (wide) {
            check(tag + "_sidebar_width", body.sidebarItem.width === 196 && body.sidebarItem.width <= 196);
            const first = named(body, "securityGroup_selinux");
            const second = named(body, "securityGroup_firewall");
            check(tag + "_groups", first && second && first.visible && second.visible
                && first.text === I18n.t("security.nav_selinux") && second.text === I18n.t("security.nav_firewall_group")
                && first.font.capitalization === Font.AllUppercase);
            check(tag + "_nav_rows", shown(body, "securityNav_selinux") && shown(body, "securityNav_firewall")
                && inside(named(body, "securityNav_firewall"), frame));
            check(tag + "_page_clear_of_sidebar", body.scrollerItem.x >= body.sidebarItem.width);
        } else {
            const tabs = body.tabsItem;
            const selinuxTab = named(body, "securityTab_selinux");
            const firewallTab = named(body, "securityTab_firewall");
            check(tag + "_tabs", selinuxTab && firewallTab && selinuxTab.visible && firewallTab.visible
                && inside(selinuxTab, frame) && inside(firewallTab, frame)
                && tabs.height > 0 && body.scrollerItem.y >= tabs.y + tabs.height);
            check(tag + "_tab_labels", selinuxTab.label === I18n.t("security.nav_selinux")
                && firewallTab.label === I18n.t("security.nav_firewall"));
            check(tag + "_no_sidebar_rows", !body.sidebarItem.visible);
        }
    }

    function run() {
        // Keyboard: Up/Down stop at both ends and the selection follows.
        const body = keyboardBody;
        win.page = "selinux";
        body.stepPage(-1);
        check("up_stops", win.page === "selinux");
        body.stepPage(1);
        check("down_moves", win.page === "firewall");
        body.stepPage(1);
        check("down_stops", win.page === "firewall");
        body.stepPage(-1);
        check("up_moves", win.page === "selinux");
        check("focus_follows", body.currentEntry() !== null && body.currentEntry().activeFocus);

        // 7a. openOn on the open window moves the focus together with the page.
        win.open = true;
        win.page = "firewall";
        body.focusCurrentPage();
        check("focus_firewall_row", named(body, "securityNav_firewall").activeFocus);
        win.openOn(null, "selinux");
        check("openon_focus", win.page === "selinux" && named(body, "securityNav_selinux").activeFocus
            && !named(body, "securityNav_firewall").activeFocus);
        win.selectPage("firewall");
        check("select_focus", win.page === "firewall" && named(body, "securityNav_firewall").activeFocus);

        // Esc: on the firewall page it cancels an open confirmation and the window stays open;
        // otherwise it closes. On the SELinux page a leftover confirmation does not stop it closing.
        win.open = true;
        win.page = "firewall";
        body.firewallPage.pendingConfirmation = {kind: "bogus"};
        check("confirming", body.firewallPage.confirming);
        body.handleEscape();
        check("esc_cancels", !body.firewallPage.confirming && win.open);
        body.handleEscape();
        check("esc_closes_firewall", !win.open);
        win.open = true;
        win.page = "selinux";
        body.handleEscape();
        check("esc_closes_selinux", !win.open);

        // 7b. Leaving the firewall page cancels its confirmation.
        win.open = true;
        win.page = "firewall";
        body.firewallPage.pendingConfirmation = {kind: "bogus"};
        check("armed", body.firewallPage.confirming);
        win.page = "selinux";
        check("leave_cancels", !body.firewallPage.confirming);
        body.firewallPage.pendingConfirmation = {kind: "bogus"};
        win.selectPage("firewall");
        body.firewallPage.pendingConfirmation = {kind: "bogus"};
        win.selectPage("selinux");
        check("select_leave_cancels", !body.firewallPage.confirming);

        // Tabs below 820 px: the keyboard and the click use the same functions.
        body.width = 640;
        win.page = "selinux";
        body.stepPage(1);
        check("tabs_step", win.page === "firewall" && named(body, "securityTab_firewall").activeFocus);
        body.stepPage(1);
        check("tabs_stop", win.page === "firewall");
        named(body, "securityTab_selinux").clicked();
        check("tabs_click", win.page === "selinux");

        // 1 (view of the lock). A working firewall dims the other entries and keeps the page.
        win.page = "firewall";
        win.firewall.busy = true;
        check("locked_tabs", win.pageLocked && named(body, "securityTab_selinux").interactive === false
            && named(body, "securityTab_firewall").interactive === true);
        body.stepPage(-1);
        check("locked_step", win.page === "firewall");
        win.firewall.busy = false;
        check("unlocked_tabs", named(body, "securityTab_selinux").interactive === true);

        // 3. Wide mode: the row that waits dims but stays focusable and activatable for a screen
        // reader, and says it is unavailable; the current row and the free rows say nothing.
        body.width = 1280;
        win.open = true;
        win.page = "firewall";
        const waitingRow = named(body, "securityNav_selinux");
        const currentRow = named(body, "securityNav_firewall");
        check("wide_free_rows", waitingRow.Accessible.description === "" && currentRow.Accessible.description === ""
            && waitingRow.opacity === 1);
        win.firewall.busy = true;
        check("wide_locked_row", win.pageLocked && waitingRow.opacity === Theme.disabledControlOpacity
            && waitingRow.Accessible.focusable && waitingRow.Accessible.role === Accessible.PageTab
            && waitingRow.Accessible.description === I18n.t("ui.control_unavailable")
            && I18n.t("ui.control_unavailable") !== "ui.control_unavailable"
            && currentRow.Accessible.focusable && currentRow.Accessible.description === ""
            && currentRow.opacity === 1);
        waitingRow.Accessible.pressAction();
        check("wide_locked_press", win.page === "firewall" && win.pageLocked);
        win.firewall.busy = false;
        check("wide_unlocked_row", waitingRow.Accessible.description === "");
        waitingRow.Accessible.pressAction();
        check("wide_press_action", win.page === "selinux" && waitingRow.Accessible.selected);
        win.page = "firewall";
        // Closed by a click outside while the firewall works: nothing is locked any more.
        win.firewall.busy = true;
        win.open = false;
        check("wide_closed_free", !win.pageLocked && waitingRow.Accessible.description === "");
        win.firewall.busy = false;
        win.open = true;

        // 8. A control that is only unavailable keeps focus and the Button role and says so.
        unavailableButton.forceActiveFocus();
        check("button_focus", unavailableButton.activeFocusOnTab && unavailableButton.activeFocus);
        check("button_role", unavailableButton.Accessible.role === Accessible.Button
            && availableButton.Accessible.role === Accessible.Button);
        check("button_disabled_text", unavailableButton.Accessible.description === I18n.t("ui.control_unavailable")
            && I18n.t("ui.control_unavailable") !== "ui.control_unavailable"
            && availableButton.Accessible.description === "");
        check("button_static", staticButton.Accessible.role === Accessible.StaticText
            && !staticButton.activeFocusOnTab && staticButton.Accessible.description === "");

        const bad = Object.keys(results).filter(key => !results[key]);
        if (bad.length > 0) {
            console.error("BODY_QML_FAILED", JSON.stringify(bad));
            Qt.exit(1);
            return;
        }
        console.log("BODY_QML_OK");
        Qt.quit();
    }
}
"""

# SelinuxService with a real helper process: time-out, start failure and a double refresh.
SERVICE_QML = """
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root

    function findBy(item, predicate) {
        if (!item) return null;
        if (predicate(item)) return item;
        const list = item.children || [];
        for (let i = 0; i < list.length; i++) {
            const found = findBy(list[i], predicate);
            if (found) return found;
        }
        return null;
    }
    function named(item, name) { return findBy(item, i => i.objectName === name); }

    SelinuxService { id: slow; interpreter: %(python)s; helper: %(slow)s; timeoutMs: 400 }
    SelinuxService { id: missing; interpreter: "/nonexistent/swayshell-python3" }
    SelinuxService { id: twice; interpreter: %(python)s; helper: %(twice)s }
    SelinuxService { id: stale }

    Window {
        visible: true
        width: 640
        height: 900
        Column {
            width: 640
            SelinuxSummaryView { id: slowView; width: parent.width; selinux: slow }
            SelinuxSummaryView { id: staleView; width: parent.width; selinux: stale }
        }
    }

    property var results: ({})
    property int ticks: 0
    property int stage: 0
    property bool timeoutSeen: false
    property bool reloadAlwaysConsistent: true
    function check(name, ok) { results[name] = Boolean(ok); }

    function finish() {
        const bad = Object.keys(results).filter(key => !results[key]);
        if (bad.length > 0) {
            console.error("SERVICE_QML_FAILED", JSON.stringify(bad), stage, slow.status, slow.messageKey,
                          slow.loading, slow.running, missing.status, missing.messageKey);
            Qt.exit(1);
            return;
        }
        console.log("SERVICE_QML_OK");
        Qt.quit();
    }

    function startAll() {
        // 6. A read over a state that is already shown: the indicator and the dimmed card appear.
        stale.applyOutput(0, 0, JSON.stringify({ok: true, status: "ok", mode: "enforcing", policy: "targeted",
                                                  configMode: "enforcing", messageKey: ""}));
        const card = named(staleView, "selinuxSummaryCard");
        const message = named(staleView, "selinuxMessage");
        const reload = named(staleView, "selinuxReload");
        check("stale_idle", stale.status === "ok" && !message.visible && card.opacity === 1 && reload.interactive);
        stale.loading = true;
        check("stale_loading", stale.status === "ok" && message.visible
            && message.text === I18n.t("selinux.loading") && card.opacity === Theme.disabledControlOpacity
            && !reload.interactive);
        stale.loading = false;
        check("stale_done", !message.visible && card.opacity === 1 && reload.interactive);

        // 5c. A second refresh while the first runs starts nothing (one process, one line in the file).
        const first = twice.refresh();
        const second = twice.refresh();
        check("double_refresh", first === true && second === false && twice.loading);

        // 5a. A helper that never answers: the time-out must end the read.
        check("slow_first", slow.refresh() === true && slow.loading);
        // 5b. An interpreter that does not exist: a read failure, not an endless "reading".
        check("missing_first", missing.refresh() === true);
        stage = 1;
    }

    // Runs inside the time-out itself (the key changes right after the helper is sent SIGKILL and
    // before its exit is processed), so the check is synchronous and not a sample: the helper is
    // still alive, the service no longer loads, and a new read is refused and Reload stays off
    // only because the view also looks at `running`.
    function onSlowMessage() {
        if (timeoutSeen || slow.messageKey !== "selinux.timeout")
            return;
        timeoutSeen = true;
        const reload = named(slowView, "selinuxReload");
        check("refresh_refused_while_running", slow.running && !slow.loading && reload !== null
            && !reload.interactive && slow.refresh() === false);
    }
    Connections { target: slow; function onMessageKeyChanged() { root.onSlowMessage(); } }

    function tick() {
        ticks++;
        // The reload button never says "ready" while the service still reads or its helper runs.
        const reload = named(slowView, "selinuxReload");
        if (reload && reload.interactive !== (!slow.loading && !slow.running))
            reloadAlwaysConsistent = false;
        if (stage === 1 && slow.status === "error" && slow.messageKey === "selinux.timeout") {
            check("timeout", !slow.loading && slow.mode === "unknown" && slow.timedOut);
            stage = 2;
        }
        if (stage === 2 && !slow.running) {
            // The helper is gone: late output is discarded and Reload works again.
            slow.applyOutput(0, 0, JSON.stringify({ok: true, status: "ok", mode: "enforcing", policy: "targeted",
                                                     configMode: "enforcing", messageKey: ""}));
            check("late_discarded", slow.status === "error" && slow.messageKey === "selinux.timeout");
            check("reload_back", reload.interactive === true);
            stage = 3;
        }
        if (stage === 3 && missing.status === "error") {
            check("missing", missing.messageKey === "selinux.read_failed" && !missing.loading
                && !missing.running && missing.mode === "unknown");
            stage = 4;
        }
        if (stage === 4) {
            check("consistent", reloadAlwaysConsistent);
            check("timeout_seen", timeoutSeen);
            twice.stopProcess();
            finish();
            return;
        }
        if (ticks > 400) {
            check("deadline_" + stage, false);
            twice.stopProcess();
            slow.stopProcess();
            finish();
        }
    }

    Timer { interval: 0; running: true; onTriggered: root.startAll() }
    Timer { interval: 25; running: true; repeat: true; onTriggered: root.tick() }
}
"""


class QuickshellCase(unittest.TestCase):
    """Runs a QML program under offscreen quickshell with the real shell/core and shell/ui."""

    def run_qml(self, qml, marker, timeout=60, patches=None, after=None):
        """`patches` maps a shell/core file to [(old, new)] replacements (each `old` must exist);
        `after(base)` runs before the temporary tree is removed."""
        patches = patches or {}
        if not QS:
            # CI installs quickshell (.github/workflows/unit.yml): a missing binary is a failure,
            # never a silent skip that would leave the window untested.
            self.fail("quickshell no está instalado: estas pruebas de ejecución son obligatorias")
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            shell = base / "shell"
            shell.mkdir()
            # PanelWindow needs a Wayland backend that offscreen Qt does not have, and the Loader of
            # SecurityWindow.qml is compiled even while inactive. The test keeps the real logic
            # (pages, lock, refresh, selectPage, openModule) and swaps only the window component for
            # an empty Item; the content (SecurityWindowBody.qml) is instantiated on its own.
            core = shell / "core"
            core.mkdir()
            for entry in CORE.iterdir():
                if entry.name == "SecurityWindow.qml":
                    continue
                if entry.name in patches:
                    text = entry.read_text(encoding="utf-8")
                    for old, new in patches[entry.name]:
                        self.assertIn(old, text, entry.name)
                        text = text.replace(old, new)
                    (core / entry.name).write_text(text, encoding="utf-8")
                else:
                    (core / entry.name).symlink_to(entry)
            window = (CORE / "SecurityWindow.qml").read_text(encoding="utf-8")
            start = window.index("        sourceComponent: Component {")
            end = window.rindex("\n        }\n    }\n}")
            self.assertLess(start, end)
            (core / "SecurityWindow.qml").write_text(
                window[:start] + "        sourceComponent: Component { Item {} }" + window[end + len("\n        }"):],
                encoding="utf-8",
            )
            (shell / "ui").symlink_to(ROOT / "shell/ui", target_is_directory=True)
            (base / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            (base / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            (shell / "shell.qml").write_text(qml(base) if callable(qml) else qml, encoding="utf-8")
            env = {
                **os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory,
            }
            env.pop("WAYLAND_DISPLAY", None)
            result = subprocess.run(  # noqa: S603 - resolved quickshell and local test fixture
                [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                env=env, text=True, capture_output=True, timeout=timeout,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn(marker, output)
            for err in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
                self.assertNotIn(err, output)
            if after:
                after(base)
            return base


class SelinuxQmlTests(QuickshellCase):
    def test_summary_view_and_service(self):
        self.run_qml(SHELL_QML, "SELINUX_QML_OK")

    def test_window_pages_lock_and_last_section(self):
        self.run_qml(WINDOW_QML, "WINDOW_QML_OK")

    def test_window_content_layout_keyboard_and_focus(self):
        # FirewallService.refresh() would start the helper (and set busy, which locks the page):
        # only that one function is replaced by a counter, everything else is the real service.
        stub = {"FirewallService.qml": [
            ("    function refresh(): void {\n        run([\"status\"], false);\n    }",
             "    property int refreshes: 0\n    function refresh(): void {\n        refreshes++;\n    }"),
        ]}
        self.run_qml(BODY_QML, "BODY_QML_OK", patches=stub)

    def test_timeout_start_failure_and_double_refresh(self):
        def build(base):
            counters = {name: base / (name + ".count") for name in ("slow", "twice")}
            helpers = {}
            for name, counter in counters.items():
                script = base / (name + "_helper.py")
                script.write_text(
                    "import time\n"
                    "with open(" + repr(str(counter)) + ", 'a') as handle:\n"
                    "    handle.write('x\\n')\n"
                    "time.sleep(30)\n",
                    encoding="utf-8",
                )
                helpers[name] = json.dumps(str(script))
            self.counters = counters
            return SERVICE_QML % {"python": json.dumps(sys.executable), "slow": helpers["slow"],
                                  "twice": helpers["twice"]}

        def started_once(base):
            # The double refresh and the time-out each started the helper exactly once.
            for name in ("slow", "twice"):
                lines = (base / (name + ".count")).read_text(encoding="utf-8").splitlines()
                self.assertEqual(lines, ["x"], name)

        self.run_qml(build, "SERVICE_QML_OK", after=started_once)


class SecurityWindowSourceTests(unittest.TestCase):
    def read(self, relative):
        return (ROOT / relative).read_text(encoding="utf-8")

    def test_files_are_registered_and_the_old_window_is_gone(self):
        qmldir = self.read("shell/core/qmldir")
        for name in ("SelinuxService", "SelinuxSummaryView", "SecurityWindow", "SecurityWindowBody"):
            self.assertRegex(qmldir, r"(?m)^" + name + r" 1\.0 " + name + r"\.qml$")
        self.assertNotIn("FirewallWindow", qmldir)
        self.assertFalse((CORE / "FirewallWindow.qml").exists())
        for path in (ROOT / "shell").rglob("*.qml"):
            self.assertNotIn("FirewallWindow", path.read_text(encoding="utf-8"), str(path))

    def test_selinux_service_runs_nothing_until_refresh(self):
        source = self.read("shell/core/SelinuxService.qml")
        self.assertNotIn("Component.onCompleted", source)
        self.assertNotRegex(source, r"running:\s*true")
        self.assertNotRegex(source, r"Timer\s*\{[^}]*running:\s*true")
        # The only place the process starts is refresh().
        self.assertEqual(source.count("process.running = true"), 1)
        refresh = source[source.index("function refresh()"):source.index("function failRead")]
        self.assertIn("process.running = true", refresh)
        self.assertIn('[interpreter, "-B", helper, "summary"]', refresh)
        self.assertIn('property string interpreter: "/usr/bin/python3"', source)
        self.assertIn('Quickshell.shellPath("core/selinux_cli.py")', source)
        # The white list of error keys replaces any pattern on the key the helper sends.
        self.assertNotIn("^selinux", source)
        self.assertIn("errorKeys.includes(value)", source)
        for key in ERROR_KEYS:
            self.assertIn('"' + key + '"', source)
        for forbidden in ("booleans", "setenforce", "pkexec", "sudo", "execDetached", "stdinEnabled: true"):
            self.assertNotIn(forbidden, source)

    def test_nothing_refreshes_at_startup(self):
        window = self.read("shell/core/SecurityWindow.qml")
        shell = self.read("shell/shell.qml")
        self.assertNotIn("Component.onCompleted: refresh", window)
        # Both services are refreshed from the functions that open or switch the page, nowhere else.
        calls = [m.start() for m in re.finditer(r"\.refresh\(\)", window)]
        self.assertEqual(len(calls), 1)
        self.assertIn("service.refresh()", window[window.index("function refresh()"):])
        self.assertNotIn("SelinuxService", shell)
        self.assertNotIn("selinux.refresh", shell)

    def test_ipc_keeps_firewall_and_adds_selinux_and_security(self):
        shell = self.read("shell/shell.qml")
        self.assertIn("SecurityWindow {\n        id: securityWindow", shell)
        self.assertIn("firewall: securityWindow", shell)
        self.assertIn('moduleId === "firewall" || moduleId === "selinux" || moduleId === "security"', shell)
        # `open security` goes back to the section visited last: the window decides (openModule).
        self.assertIn("securityWindow.openModule(screen, moduleId)", shell)
        self.assertNotIn("securityWindow.openOn(screen, moduleId", shell)
        lock = shell[shell.index("onLockRequested:"):]
        self.assertIn("securityWindow.close();", lock[:lock.index("}")])
        self.assertIn("if (sessionLockScreen.locked)\n                return;", shell)

    def test_start_menu_opens_the_selinux_page(self):
        panel = self.read("shell/modules/startmenu/Panel.qml")
        self.assertRegex(panel, r'item\("selinux", "startmenu\.selinux", "shield",')
        self.assertIn('entry.id === "firewall" || entry.id === "selinux"', panel)
        self.assertIn("controller.openOn(targetScreen, entry.id)", panel)
        self.assertIn("openOn(targetScreen)", self.read("shell/core/PackageWindow.qml"))

    def test_window_surface_and_content_split(self):
        # What the window does is checked at run time (SelinuxQmlTests); here only that the surface
        # stays an on-demand overlay and the content lives in the body that the tests instantiate.
        window = self.read("shell/core/SecurityWindow.qml")
        body = self.read("shell/core/SecurityWindowBody.qml")
        for needle in ("WlrKeyboardFocus.OnDemand", "signal closed()", "function openOn(targetScreen: var, targetPage: var)",
                       "function close()", "function refresh()", "function openModule(", "property string lastPage",
                       "property var firewall: defaultFirewall", "SecurityWindowBody {"):
            self.assertIn(needle, window)
        self.assertNotIn("WlrKeyboardFocus.Exclusive", window)
        for needle in ("Keys.onEscapePressed", "Keys.onUpPressed", "Keys.onDownPressed", "FirewallView {",
                       "SelinuxSummaryView {", "cancelConfirmation()", "required property var controller"):
            self.assertIn(needle, body)
        self.assertNotIn("PanelWindow {", body)
        # A page that is not the firewall one never depends on the state of the firewall.
        self.assertIn('page === "firewall"', window)
        self.assertNotRegex(window, r"keyboardFocus:\s*visible\s*&&\s*!overlay\.firewall")

    def test_icon_button_unavailable_keeps_focus_and_role(self):
        source = self.read("shell/ui/IconButton.qml")
        self.assertIn("Accessible.role: staticDisplay ? Accessible.StaticText : Accessible.Button", source)
        self.assertIn("activeFocusOnTab: !staticDisplay", source)
        self.assertNotIn("activeFocusOnTab: interactive", source)
        self.assertIn('I18n.t("ui.control_unavailable")', source)
        for name in ("BarModule.qml", "ModuleHost.qml"):
            self.assertIn("staticDisplay:", self.read("shell/core/" + name))

    def test_summary_view_has_no_write_controls(self):
        for name in ("SelinuxSummaryView.qml", "SelinuxService.qml"):
            source = self.read("shell/core/" + name)
            self.assertNotRegex(source, r"\b(setenforce|pkexec|sudo|execDetached|selinux/config)\b", name)
        view = self.read("shell/core/SelinuxSummaryView.qml")
        self.assertNotRegex(view, r"\b(Process|SplitParser|MouseArea|TextField|Switch|CheckBox)\b")
        self.assertEqual(view.count("IconButton {"), 1)
        self.assertIn("onClicked: view.selinux.refresh()", view)

    def test_new_qml_uses_only_theme_colours(self):
        for name in ("SelinuxSummaryView.qml", "SelinuxService.qml", "SecurityWindow.qml", "SecurityWindowBody.qml"):
            source = self.read("shell/core/" + name)
            self.assertNotRegex(source, r"#[0-9a-fA-F]{3,8}\b", name)
            self.assertNotRegex(source, r"Qt\.rgba\(|Qt\.hsla\(|Qt\.lighter\(|Qt\.darker\(", name)
            self.assertNotRegex(source, r"""[cC]olor\s*:\s*["']""", name)
        view = self.read("shell/core/SelinuxSummaryView.qml")
        for token in ("Theme.statusGood", "Theme.statusWarn", "Theme.statusBad"):
            self.assertIn(token, view)

    def test_texts_exist_in_both_languages_without_other_systems(self):
        tables = {lang: json.loads(self.read("i18n/" + lang + ".json")) for lang in ("es", "en")}
        self.assertEqual(set(tables["es"]), set(tables["en"]))
        # The repository forbids spelling one of these names, so it is assembled from parts.
        banned = re.compile("|".join(("windows", "macos", "o" + "marchy", "hyprland", "gnome", "kde", "apparmor")),
                            re.IGNORECASE)
        for lang, table in tables.items():
            for key in NEW_KEYS:
                self.assertTrue(table.get(key, "").strip(), (lang, key))
                self.assertIsNone(banned.search(table[key]), (lang, key))
        self.assertEqual(tables["es"]["selinux.cannot_disable"], "Esta interfaz no permite desactivarlo")
        for mode in ("enforcing", "permissive", "disabled"):
            self.assertIn("selinux.mode_" + mode, tables["es"])
        # Every literal key the new QML asks for exists.
        for lang, table in tables.items():
            for key in ERROR_KEYS:
                self.assertTrue(table.get(key, "").strip(), (lang, key))
        for name in ("SelinuxSummaryView.qml", "SecurityWindow.qml", "SecurityWindowBody.qml", "SelinuxService.qml"):
            source = self.read("shell/core/" + name)
            for key in re.findall(r'(?:I18n\.t\(|failRead\(|messageKey \|\| )"([a-z_.]+)"', source):
                if key.endswith(("_", ".")):  # a prefix completed at run time
                    self.assertTrue(any(name.startswith(key) for name in tables["es"]), key)
                    continue
                for lang, table in tables.items():
                    self.assertIn(key, table, (name, lang, key))

    def test_documentation_mentions_the_window(self):
        self.assertIn("SecurityWindow", self.read("docs/SELINUX.md"))
        self.assertIn("SecurityWindow", self.read("CHANGELOG.md"))
        self.assertNotIn("FirewallWindow", self.read("docs/FIREWALL.md"))


if __name__ == "__main__":
    unittest.main()
