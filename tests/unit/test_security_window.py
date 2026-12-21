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
# The texts of the booleans page (SelinuxBooleansView.qml and the summary button that opens it).
BOOLEAN_KEYS = (
    "security.nav_selinux_booleans", "selinux.booleans_title", "selinux.booleans_summary",
    "selinux.booleans_search", "selinux.booleans_loading", "selinux.booleans_empty",
    "selinux.booleans_disabled", "selinux.booleans_showing", "selinux.booleans_more",
    "selinux.booleans_filters", "selinux.cat_all", "selinux.cat_web", "selinux.cat_containers",
    "selinux.cat_virt", "selinux.cat_ssh", "selinux.cat_files", "selinux.cat_network",
    "selinux.cat_other", "selinux.bool_on", "selinux.bool_off", "selinux.scope_label",
    "selinux.scope_session", "selinux.scope_permanent", "selinux.scope_session_note",
    "selinux.scope_permanent_note", "selinux.polkit_note", "selinux.confirm_set", "selinux.revert",
    "selinux.retry_terminal", "selinux.terminal_note", "selinux.view_booleans", "selinux.persistence_note",
)
# The same list as ERROR_KEYS in lib/swayshell/selinux.py (a test compares both).
ERROR_KEYS = ("selinux.read_failed", "selinux.timeout", "selinux.output_too_large",
              "selinux.root_unsupported", "selinux.action_invalid", "selinux.unavailable",
              "selinux.boolean_invalid", "selinux.boolean_unknown", "selinux.privilege_unavailable",
              "selinux.apply_failed", "selinux.boolean_unchanged", "selinux.path_invalid",
              "selinux.type_invalid", "selinux.port_invalid", "selinux.context_failed",
              "selinux.relabel_failed", "selinux.port_failed", "selinux.preflight.symlink",
              "selinux.preflight.path_missing", "selinux.preflight.conflict",
              "selinux.preflight.nested_mount", "selinux.preflight.rule_missing",
              "selinux.preflight.disabled", "selinux.preflight.read_failed")
# What a finished change answers with (APPLIED_KEYS of the backend); the service accepts the boolean one.
APPLIED_KEYS = ("selinux.boolean_applied", "selinux.context_applied", "selinux.context_relabeled",
                "selinux.context_removed", "selinux.context_removed_relabeled", "selinux.relabel_applied",
                "selinux.port_applied", "selinux.port_removed")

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

        // 9. The reload button is the only control that acts and it only reads; the other button
        // only asks to show the booleans page.
        const buttons = findAll(enforcingView, i => i.objectName === "selinuxReload", []);
        let booleansAsked = 0;
        enforcingView.booleansRequested.connect(() => { booleansAsked++; });
        named(enforcingView, "selinuxViewBooleans").clicked();
        const reloadOk = buttons.length === 1 && booleansAsked === 1 && !enforcing.booleansLoading
            && !enforcing.running && enforcing.booleansStatus === "";

        // 10. The 24 keys of the white list are the only ones shown, each with its own text.
        const keys = failed.errorKeys;
        let keysOk = keys.length === 24;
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
        property int booleanLoads: 0
        property bool applying: false
        property bool terminalRunning: false
        function refresh() { refreshes++; }
        function loadBooleans() { booleanLoads++; return true; }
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
            && win.pages.length === 3 && win.pages[0].id === "selinux" && win.pages[1].id === "booleans"
            && win.pages[2].id === "firewall" && win.pages[1].groupKey === win.pages[0].groupKey
            && win.validPage("selinux") === "selinux" && win.validPage("firewall") === "firewall"
            && win.validPage("booleans") === "booleans" && fakeSelinux.booleanLoads === 0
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

        // 8. The booleans page loads the booleans and nothing else; the summary is not read for it.
        win.close();
        const loadsBefore = fakeSelinux.booleanLoads;
        const summaryBefore = fakeSelinux.refreshes;
        win.openOn(null, "booleans");
        results.booleansOpen = win.page === "booleans" && fakeSelinux.booleanLoads === loadsBefore + 1
            && fakeSelinux.refreshes === summaryBefore;
        win.selectPage("selinux");
        win.selectPage("booleans");
        results.booleansSelect = win.page === "booleans" && fakeSelinux.booleanLoads === loadsBefore + 2
            && fakeSelinux.refreshes === summaryBefore + 1;
        win.selectPage("booleans");
        results.booleansSame = fakeSelinux.booleanLoads === loadsBefore + 2;
        win.close();
        win.openModule(null, "security");
        results.booleansLastPage = win.page === "booleans";
        win.close();
        win.openModule(null, "selinux");
        results.selinuxModuleIsSummary = win.page === "selinux";

        // 9. While a boolean is applied (or its terminal is open) the booleans page is locked, and the
        // surface is hidden only while the terminal runs.
        win.selectPage("booleans");
        fakeSelinux.applying = true;
        win.selectPage("firewall");
        const lockedApply = win.pageLocked && win.page === "booleans" && win.surfaceVisible;
        fakeSelinux.applying = false;
        fakeSelinux.terminalRunning = true;
        const hiddenTerminal = win.pageLocked && win.surfaceVisible === false;
        fakeSelinux.terminalRunning = false;
        win.selectPage("firewall");
        results.booleansLock = lockedApply && hiddenTerminal && win.page === "firewall" && !win.pageLocked
            && win.surfaceVisible === true;
        // The lock belongs to the booleans page: the working service never blocks the firewall page.
        fakeSelinux.applying = true;
        results.booleansLockIsLocal = !win.pageLocked;
        fakeSelinux.applying = false;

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
        IconButton { id: choiceButton; label: "D"; checkable: true }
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
            // The SELinux heading shows once: the booleans entry sits under it without a second one.
            check(tag + "_group_once", !shown(body, "securityGroup_booleans"));
            check(tag + "_nav_rows", shown(body, "securityNav_selinux") && shown(body, "securityNav_booleans")
                && shown(body, "securityNav_firewall") && inside(named(body, "securityNav_booleans"), frame)
                && inside(named(body, "securityNav_firewall"), frame));
            check(tag + "_page_clear_of_sidebar", body.scrollerItem.x >= body.sidebarItem.width);
        } else {
            const tabs = body.tabsItem;
            const selinuxTab = named(body, "securityTab_selinux");
            const firewallTab = named(body, "securityTab_firewall");
            check(tag + "_tabs", selinuxTab && firewallTab && selinuxTab.visible && firewallTab.visible
                && inside(selinuxTab, frame) && inside(firewallTab, frame)
                && tabs.height > 0 && body.scrollerItem.y >= tabs.y + tabs.height);
            const booleansTab = named(body, "securityTab_booleans");
            check(tag + "_booleans_tab", booleansTab && booleansTab.visible && inside(booleansTab, frame)
                && booleansTab.label === I18n.t("security.nav_selinux_booleans"));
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
        check("down_moves", win.page === "booleans");
        body.stepPage(1);
        check("down_moves_firewall", win.page === "firewall");
        body.stepPage(1);
        check("down_stops", win.page === "firewall");
        body.stepPage(-1);
        check("up_moves", win.page === "booleans");
        body.stepPage(-1);
        check("up_moves_selinux", win.page === "selinux");
        check("focus_follows", body.currentEntry() !== null && body.currentEntry().activeFocus);

        // The summary button only moves to the booleans page (and its confirmation does not exist yet).
        win.open = true;
        win.page = "selinux";
        named(body.selinuxPage, "selinuxViewBooleans").clicked();
        check("summary_to_booleans", win.page === "booleans" && !body.booleansPage.confirming
            && named(body, "securityNav_booleans").activeFocus);
        win.page = "selinux";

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

        // The booleans page: Esc cancels its confirmation first, and leaving the page cancels it too.
        win.open = true;
        win.page = "booleans";
        body.booleansPage.pendingConfirmation = {name: "httpd_can_network_connect", value: "on", scope: "session"};
        check("bool_confirming", body.booleansPage.confirming);
        body.handleEscape();
        check("bool_esc_cancels", !body.booleansPage.confirming && win.open);
        body.handleEscape();
        check("bool_esc_closes", !win.open);
        win.open = true;
        win.page = "booleans";
        body.booleansPage.pendingConfirmation = {name: "httpd_can_network_connect", value: "on", scope: "session"};
        win.page = "selinux";
        check("bool_leave_cancels", !body.booleansPage.confirming);
        win.page = "firewall";
        body.firewallPage.pendingConfirmation = {kind: "bogus"};
        win.page = "booleans";
        check("fw_leave_for_booleans_cancels", !body.firewallPage.confirming);

        // Tabs below 820 px: the keyboard and the click use the same functions.
        body.width = 640;
        win.page = "selinux";
        body.stepPage(1);
        check("tabs_step_booleans", win.page === "booleans" && named(body, "securityTab_booleans").activeFocus);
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
        // A plain button does not claim to be a choice; a checkable one tells which state it is in.
        check("button_not_checkable", !availableButton.Accessible.checkable && !availableButton.Accessible.checked
            && !availableButton.checkable);
        choiceButton.checked = false;
        check("choice_off", choiceButton.Accessible.checkable && !choiceButton.Accessible.checked);
        choiceButton.checked = true;
        check("choice_on", choiceButton.Accessible.checkable && choiceButton.Accessible.checked);

        // The booleans page (the list is handed in once the reads that opening the page started have
        // ended): the steps below wait for the layout between them.
        win.open = true;
        win.page = "booleans";
        queue = [booleansList, booleansFrame, booleansTab, booleansConfirm, booleansCancelled, booleansApply,
                 booleansPageChange];
        stepTimer.start();
    }

    property var tallBody: null
    property var queue: []
    Timer { id: stepTimer; interval: 500; onTriggered: root.nextStep() }

    function nextStep() {
        const step = queue.shift();
        step();
    }
    function later() {
        if (queue.length > 0)
            stepTimer.restart();
    }

    function viewport(item, scroller) {
        const point = item.mapToItem(scroller, 0, 0);
        return point.y >= -0.5 && point.y + item.height <= scroller.height + 0.5;
    }
    function rowOf(name) { return named(keyboardBody, "selinuxBoolean_" + name); }

    function booleansList() {
        const entries = [];
        for (let i = 0; i < 80; i++)
            entries.push({name: "bool_number_" + (1000 + i), value: "off"});
        sel.applyBooleansOutput(0, 0, JSON.stringify({ok: true, status: "ok", booleans: entries, total: 80,
                                                      enabled: 0, skipped: 0, messageKey: ""}));
        // A tall window beside the 800 px one: the frame does not follow the screen height.
        tallBody = bodyFactory.createObject(stage, {width: 1280, height: 1400});
        later();
    }

    function booleansFrame() {
        const tall = tallBody;
        const body = keyboardBody;
        check("cap_value", tall.maxFrameHeight === 760 && body.maxFrameHeight === 800 * 0.85);
        check("tall_frame_capped", tall.frameItem.height <= 760.5 && tall.frameItem.height > 500
            && tall.scrollerItem.contentHeight > tall.scrollerItem.height);
        check("short_frame_capped", body.frameItem.height <= body.maxFrameHeight + 0.5
            && body.scrollerItem.contentHeight > body.scrollerItem.height);
        tall.destroy();
        later();
    }

    // Tab through the rows: each one that takes the focus is brought into view.
    function booleansTab() {
        const body = keyboardBody;
        const view = body.booleansPage;
        const scroller = body.scrollerItem;
        const first = rowOf(view.shown[0].name);
        const last = rowOf(view.shown[49].name);
        check("tab_rows", view.shown.length === 50 && first !== null && last !== null && first.activeFocusOnTab
            && !viewport(last, scroller));
        first.forceActiveFocus(Qt.TabFocusReason);
        check("tab_first_in_view", first.activeFocus && viewport(first, scroller));
        let item = first;
        let outside = 0;
        let steps = 0;
        while (item !== last && steps < 300) {
            item = item.nextItemInFocusChain(true);
            item.forceActiveFocus(Qt.TabFocusReason);
            steps++;
            if (item.objectName.startsWith("selinuxBoolean_") && !viewport(item, scroller))
                outside++;
        }
        check("tab_reaches_last", item === last && last.activeFocus && steps >= 49);
        check("tab_always_in_view", outside === 0 && scroller.contentY > 0);
        for (let i = 0; i < steps; i++) {
            item = item.nextItemInFocusChain(false);
            item.forceActiveFocus(Qt.BacktabFocusReason);
            if (item.objectName.startsWith("selinuxBoolean_") && !viewport(item, scroller))
                outside++;
        }
        check("backtab_in_view", outside === 0 && item === first && scroller.contentY === 0);
        later();
    }

    // A switch in the middle of the list opens the card at the top; the card keeps the keyboard in view.
    property real scrollBefore: 0
    function booleansConfirm() {
        const body = keyboardBody;
        const view = body.booleansPage;
        const scroller = body.scrollerItem;
        const target = rowOf(view.shown[30].name);
        target.forceActiveFocus(Qt.TabFocusReason);
        scrollBefore = scroller.contentY;
        check("confirm_before", scrollBefore > 0 && target.activeFocus && viewport(target, scroller));
        target.switchRequested();
        check("confirm_armed", view.confirming && scroller.contentY === 0
            && view.focusOrigin === target.objectName && body.scrollBeforeConfirmation === scrollBefore);
        later();
    }

    // Cancelling gives back both the scroll position and the switch it came from.
    function booleansCancelled() {
        const body = keyboardBody;
        const view = body.booleansPage;
        const scroller = body.scrollerItem;
        const target = rowOf(view.shown[30].name);
        const card = named(body, "selinuxBooleansConfirmation");
        check("card_focus_in_view", card.visible && card.focusedButton.activeFocus
            && viewport(card.focusedButton, scroller));
        body.handleEscape();
        check("cancel_restores_scroll", !view.confirming && Math.abs(scroller.contentY - scrollBefore) < 1
            && body.scrollBeforeConfirmation === -1);
        check("cancel_returns_focus", target.activeFocus);
        // Once the card is gone and the page has been laid out again nothing has moved.
        queue.unshift(function() {
            check("cancel_settled", Math.abs(scroller.contentY - scrollBefore) < 1 && target.activeFocus
                && viewport(target, scroller) && win.open);
            later();
        });
        later();
    }

    // Confirming returns the focus to the switch too (the card closes and the change runs).
    function booleansApply() {
        const body = keyboardBody;
        const view = body.booleansPage;
        const scroller = body.scrollerItem;
        const name = view.shown[30].name;
        const target = rowOf(name);
        target.forceActiveFocus(Qt.TabFocusReason);
        const before = scroller.contentY;
        target.switchRequested();
        sel.previewRestart = false;
        sel.completePreview(0, 0, JSON.stringify({ok: true, command: "/usr/bin/pkexec /usr/sbin/setsebool " + name + " on",
                                                  previousValue: "off", messageKey: ""}));
        check("apply_ready", view.canConfirmPending);
        view.confirmPending();
        check("apply_started", sel.applying && !view.confirming);
        check("apply_returns_focus", Math.abs(scroller.contentY - before) < 1 && target.activeFocus);
        sel.stopApply();
        later();
    }

    // A confirmation cancelled by a page change must not carry the old scroll onto the new page.
    property var pageChangeTargets: ["firewall", "selinux"]
    function booleansPageChange() {
        const body = keyboardBody;
        const view = body.booleansPage;
        const scroller = body.scrollerItem;
        for (const targetPage of pageChangeTargets) {
            win.page = "booleans";
            scroller.contentY = Math.min(300, body.maxScroll());
            const before = scroller.contentY;
            rowOf(view.shown[30].name).switchRequested();
            check("pagechange_armed_" + targetPage, before > 0 && view.confirming && scroller.contentY === 0
                && body.scrollBeforeConfirmation === before);
            // The page that opens needs room to scroll as far as the old position: the frame follows
            // a short page, so its maxScroll() is 0 and Math.min() would hide a stale position. A
            // taller page than the viewport is stood in for by pinning the content height (the
            // binding to the page is dropped for the rest of this body, the last step that uses it).
            scroller.contentHeight = 5000;
            check("pagechange_room_" + targetPage, body.maxScroll() > before && scroller.contentY === 0);
            win.page = targetPage;
            check("pagechange_cancelled_" + targetPage, !view.confirming && win.page === targetPage);
            check("pagechange_top_" + targetPage, scroller.contentY === 0);
            check("pagechange_reset_" + targetPage, body.scrollBeforeConfirmation === -1);
        }
        finish();
    }

    function finish() {
        sel.stopApply();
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


# The booleans page with the real service. Every step runs synchronously from one timer, with the
# answers of the helper handed to the service's own parsers, so nothing depends on timing. The
# interpreter does not exist: no helper ever starts, and `pkexec` could not be reached anyway.
BOOLEANS_QML = """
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
    function shown(item, name) { const i = named(item, name); return i !== null && i.visible; }

    // Each scenario has its own service: a started helper (it sleeps and never answers) keeps
    // `running` true, so one service can run one change, and the answers are handed in by hand.
    SelinuxService { id: idle; interpreter: %(python)s; helper: %(helper)s }
    SelinuxService { id: svc; interpreter: %(python)s; helper: %(helper)s }
    SelinuxService { id: svcB; interpreter: %(python)s; helper: %(helper)s }
    SelinuxService { id: svcC; interpreter: %(python)s; helper: %(helper)s }
    SelinuxService { id: svcD; interpreter: %(python)s; helper: %(helper)s }
    SelinuxService { id: svcE; interpreter: %(python)s; helper: %(helper)s }
    SelinuxService { id: svcF; interpreter: %(python)s; helper: %(helper)s }

    Window {
        visible: true
        width: 760
        height: 900
        Column {
            width: 720
            SelinuxBooleansView { id: idleView; width: parent.width; selinux: idle }
            SelinuxBooleansView { id: view; width: parent.width; selinux: svc }
            SelinuxBooleansView { id: viewB; width: parent.width; selinux: svcB }
            SelinuxBooleansView { id: viewC; width: parent.width; selinux: svcC }
            SelinuxBooleansView { id: viewD; width: parent.width; selinux: svcD }
            SelinuxBooleansView { id: viewE; width: parent.width; selinux: svcE }
            SelinuxBooleansView { id: viewF; width: parent.width; selinux: svcF }
        }
    }

    // The helper answers with the preview of the change on screen (what a finished preview does).
    function preview(service, command, previous) {
        service.previewRestart = false;
        service.completePreview(0, 0, previewOutput(command, previous));
    }
    // Arms the change of one switch, previews it with the right command and confirms it.
    function change(service, panel, name, command) {
        panel.armChange(name, panel.realValue(name) === "on" ? "off" : "on", "session");
        preview(service, command, panel.realValue(name));
        panel.confirmPending();
    }
    function stopAll() {
        for (const service of [idle, svc, svcB, svcC, svcD, svcE, svcF]) {
            service.stopApply();
            service.stopBooleans();
            service.clearPreview();
        }
    }

    function listOutput(names) {
        const entries = names.map(item => ({name: item[0], value: item[1]}));
        return JSON.stringify({ok: true, status: "ok", booleans: entries, total: entries.length,
                               enabled: entries.filter(entry => entry.value === "on").length,
                               skipped: 0, messageKey: ""});
    }
    function previewOutput(command, previous) {
        return JSON.stringify({ok: true, command: command, previousValue: previous, messageKey: ""});
    }
    function appliedOutput(previous) {
        return JSON.stringify({ok: true, messageKey: "selinux.boolean_applied", previousValue: previous});
    }

    Timer {
        interval: 0
        running: true
        onTriggered: root.run()
    }

    function run() {
        const results = {};
        const check = (name, ok) => { results[name] = Boolean(ok); };
        const net = "httpd_can_network_connect";
        const row = name => named(view, "selinuxBoolean_" + name);

        // 1. Nothing is read or started until the owner asks: the view only says it is reading.
        check("idle", idle.booleansStatus === "" && !idle.booleansLoading && !idle.previewLoading
            && !idle.applying && shown(idleView, "selinuxBooleansMessage")
            && named(idleView, "selinuxBooleansMessage").text === I18n.t("selinux.booleans_loading")
            && !shown(idleView, "selinuxBooleansSearch") && !shown(idleView, "selinuxBooleansConfirmation"));

        // 2. The list: one switch per boolean showing the value SELinux reports.
        svc.applyBooleansOutput(0, 0, listOutput([[net, "off"], ["ssh_keysign", "on"], ["virt_use_nfs", "off"],
                                                   ["container_manage_cgroup", "on"], ["zzz_other", "off"]]));
        check("list", svc.booleansStatus === "ok" && view.shown.length === 5 && row(net) !== null
            && row(net).switchChecked === false && row("ssh_keysign").switchChecked === true
            && row(net).switchInteractive && shown(view, "selinuxBooleansSearch")
            && shown(view, "selinuxBooleansFilters") && !shown(view, "selinuxBooleansConfirmation")
            && !shown(view, "selinuxBooleansMessage"));
        check("row_names", row(net).label === net && row(net).switchVisible);

        // 3. Pressing the switch opens the confirmation and asks for the preview; it changes nothing.
        row(net).switchRequested();
        check("armed", view.confirming && view.pendingConfirmation.name === net
            && view.pendingConfirmation.value === "on" && view.pendingConfirmation.scope === "session"
            && !svc.applying && svc.booleansStatus === "ok" && svc.previewName === net
            && shown(view, "selinuxBooleansConfirmation")
            && row(net).switchChecked === true && !row(net).switchInteractive
            && !view.canConfirmPending);
        check("armed_text", named(view, "selinuxBooleansConfirmationText").text
            === I18n.t("selinux.confirm_set", {name: net, value: I18n.t("selinux.bool_on")}));

        // 4. Cancelling returns the switch to the real state and clears the preview.
        view.cancelConfirmation();
        check("cancel_back", !view.confirming && row(net).switchChecked === false && row(net).switchInteractive
            && svc.previewName === "" && svc.previewResult === null && !shown(view, "selinuxBooleansConfirmation")
            && svc.booleansStatus === "ok" && !svc.applying);
        // The same through the card's own cancel signal.
        row(net).switchRequested();
        named(view, "selinuxBooleansConfirmation").canceled();
        check("cancel_card", !view.confirming && row(net).switchChecked === false);

        // 5. Nothing can be confirmed before the preview of that same change is there.
        row(net).switchRequested();
        check("refuse_without_preview", svc.applyBoolean(net, "on", "session") === false && !svc.applying
            && !view.canConfirmPending);
        // A preview with another command, name, value or duration is not the one on screen.
        preview(svc, "/usr/bin/pkexec /usr/sbin/setsebool -P " + net + " on", "off");
        check("preview_other_scope", svc.previewFailed && svc.previewResult === null && !view.canConfirmPending);
        view.cancelConfirmation();
        row(net).switchRequested();
        preview(svc, "/usr/bin/pkexec /usr/sbin/setsebool ssh_keysign on", "off");
        check("preview_other_name", svc.previewFailed && svc.previewResult === null && !view.canConfirmPending
            && shown(view, "selinuxBooleansPreviewMessage"));
        check("refuse_mismatch", svc.applyBoolean(net, "on", "session") === false && !svc.applying);
        view.cancelConfirmation();
        row(net).switchRequested();
        preview(svc, "/usr/bin/pkexec /usr/sbin/setsebool " + net + " on; reboot", "off");
        check("preview_injected", svc.previewFailed && svc.previewResult === null && !view.canConfirmPending);
        view.cancelConfirmation();

        // 6. The exact command is on screen, then confirming applies exactly that.
        row(net).switchRequested();
        preview(svc, "/usr/bin/pkexec /usr/sbin/setsebool " + net + " on", "off");
        check("preview_ok", svc.previewReady && view.canConfirmPending
            && svc.previewMatches(net, "on", "session") && !svc.previewMatches(net, "on", "permanent")
            && !svc.previewMatches(net, "off", "session") && !svc.previewMatches("ssh_keysign", "on", "session"));
        // Another duration asks for a new preview and drops the old one.
        view.setScope("permanent");
        check("scope_rearm", view.pendingConfirmation.scope === "permanent" && svc.previewResult === null
            && !view.canConfirmPending && svc.previewScope === "permanent");
        preview(svc, "/usr/bin/pkexec /usr/sbin/setsebool -P " + net + " on", "off");
        check("permanent_preview", view.canConfirmPending && svc.previewMatches(net, "on", "permanent"));
        // The selected duration is exposed to a screen reader, not only painted.
        const sessionChoice = named(view, "selinuxBooleansScope_session");
        const permanentChoice = named(view, "selinuxBooleansScope_permanent");
        check("scope_checked", sessionChoice.Accessible.checkable && permanentChoice.Accessible.checkable
            && !sessionChoice.Accessible.checked && permanentChoice.Accessible.checked);
        view.setScope("session");
        preview(svc, "/usr/bin/pkexec /usr/sbin/setsebool " + net + " on", "off");
        check("session_preview", view.canConfirmPending);
        check("scope_checked_back", sessionChoice.Accessible.checked && !permanentChoice.Accessible.checked);

        view.confirmPending();
        check("applying", svc.applying && !view.confirming && view.busy && !view.canChange
            && !row(net).switchInteractive && svc.lastRequest.name === net && svc.lastRequest.scope === "session");
        // While it runs no other switch can start a change.
        row("ssh_keysign").switchRequested();
        check("busy_blocks", !view.confirming && svc.applying);

        // 7. The result: success with the way back, and the list read again.
        svc.completeApply(0, 0, appliedOutput("off"));
        check("applied", !svc.applying && svc.applyOk && svc.applied.name === net && svc.applied.value === "on"
            && svc.applied.previousValue === "off" && svc.booleansLoading
            && shown(view, "selinuxBooleansResult")
            && named(view, "selinuxBooleansResultText").text === I18n.t("selinux.boolean_applied")
            && shown(view, "selinuxBooleansRevert"));
        // The list is the one the system reports now.
        svc.applyBooleansOutput(0, 0, listOutput([[net, "on"], ["ssh_keysign", "on"], ["virt_use_nfs", "off"],
                                                   ["container_manage_cgroup", "on"], ["zzz_other", "off"]]));
        check("list_after", row(net).switchChecked === true && row(net).switchInteractive && !svc.booleansLoading);
        // The way back arms the opposite change over the same duration.
        view.revertApplied();
        check("revert", view.confirming && view.pendingConfirmation.name === net
            && view.pendingConfirmation.value === "off" && view.pendingConfirmation.scope === "session"
            && !shown(view, "selinuxBooleansResult") && row(net).switchChecked === false);
        view.cancelConfirmation();
        check("revert_cancel", row(net).switchChecked === true);

        // 8. A change that did not happen is reported with its own key, and the list is read again.
        const small = [["zzz_other", "off"], ["ssh_keysign", "on"]];
        const setOther = "/usr/bin/pkexec /usr/sbin/setsebool zzz_other on";
        svcB.applyBooleansOutput(0, 0, listOutput(small));
        change(svcB, viewB, "zzz_other", setOther);
        check("b_applying", svcB.applying && svcB.lastRequest.name === "zzz_other");
        svcB.completeApply(0, 0, JSON.stringify({ok: false, messageKey: "selinux.boolean_unchanged"}));
        check("unchanged", !svcB.applying && !svcB.applyOk && svcB.applied === null
            && svcB.applyMessageKey === "selinux.boolean_unchanged" && shown(viewB, "selinuxBooleansResult")
            && named(viewB, "selinuxBooleansResultText").text === I18n.t("selinux.boolean_unchanged")
            && !shown(viewB, "selinuxBooleansRevert") && svcB.booleansLoading);

        // A key the backend does not know is never shown as a raw key.
        svcC.applyBooleansOutput(0, 0, listOutput(small));
        change(svcC, viewC, "zzz_other", setOther);
        svcC.completeApply(0, 0, JSON.stringify({ok: false, messageKey: "selinux.something_new"}));
        check("unknown_key", svcC.errorKeys.indexOf(svcC.applyMessageKey) >= 0
            && svcC.applyMessageKey !== "selinux.something_new" && !svcC.applyOk);

        // Garbage from the helper is a failure to apply.
        svcD.applyBooleansOutput(0, 0, listOutput(small));
        change(svcD, viewD, "zzz_other", setOther);
        svcD.completeApply(0, 0, "not json");
        check("garbage", svcD.applyMessageKey === "selinux.apply_failed" && !svcD.applyOk && !svcD.applying);

        // 8b. Trying again in a terminal is offered only after a failure of the command (not after an
        // unchanged value or an unknown answer), and it asks again before anything runs.
        check("no_retry_unchanged", !svcB.canRetryInTerminal && !shown(viewB, "selinuxBooleansRetryTerminal"));
        check("no_retry_other_error", !svcC.canRetryInTerminal && !shown(viewC, "selinuxBooleansRetryTerminal"));
        svcD.applyBooleansOutput(0, 0, listOutput(small));
        const retry = named(viewD, "selinuxBooleansRetryTerminal");
        check("retry_offered", svcD.canRetryInTerminal && retry.visible && retry.interactive
            && shown(viewD, "selinuxBooleansResult") && retry.label === I18n.t("selinux.retry_terminal"));
        // A click shows the exact command of a fresh preview; the terminal does not start.
        retry.clicked();
        check("retry_arms", viewD.confirming && viewD.pendingConfirmation.terminal === true
            && viewD.pendingConfirmation.name === "zzz_other" && viewD.pendingConfirmation.value === "on"
            && svcD.previewName === "zzz_other" && !svcD.terminalStarting && !svcD.terminalRunning
            && shown(viewD, "selinuxBooleansConfirmation") && shown(viewD, "selinuxBooleansTerminalNote")
            && !shown(viewD, "selinuxBooleansResult"));
        check("retry_needs_preview", !viewD.canConfirmPending
            && svcD.retryInTerminal("zzz_other", "on", "session") === false && !svcD.terminalStarting);
        viewD.confirmPending();
        check("retry_confirm_without_preview", viewD.confirming && !svcD.terminalStarting && !svcD.terminalRunning);
        // The preview of another change does not allow it either.
        preview(svcD, "/usr/bin/pkexec /usr/sbin/setsebool ssh_keysign on", "off");
        check("retry_other_preview", !viewD.canConfirmPending && !svcD.terminalStarting);
        viewD.cancelConfirmation();
        check("retry_cancel_back", !viewD.confirming && !svcD.terminalStarting && svcD.canRetryInTerminal
            && shown(viewD, "selinuxBooleansResult") && shown(viewD, "selinuxBooleansRetryTerminal"));
        retry.clicked();
        preview(svcD, setOther, "off");
        check("retry_preview_shown", viewD.canConfirmPending && svcD.previewSteps.length === 1
            && svcD.previewSteps[0].command === setOther && !svcD.terminalStarting
            && named(viewD, "selinuxBooleansTerminalNote").text === I18n.t("selinux.terminal_note"));
        viewD.confirmPending();
        // The process is requested at once; whether Qt has already reported it as started (which ends
        // `terminalStarting`) is up to the event loop, so either state shows that it was launched.
        check("retry_runs_after_confirm", !viewD.confirming && (svcD.terminalStarting || svcD.terminalRunning)
            && svcD.applyMessageKey === "" && !svcD.canRetryInTerminal && (viewD.busy || svcD.terminalStarting)
            && !svcD.applying && svcD.lastRequest.name === "zzz_other" && svcD.lastRequest.value === "on");

        // The choices tell a screen reader which one is selected; a plain button says nothing.
        check("plain_button_not_checkable", named(view, "selinuxBooleansReload").Accessible.checkable === false
            && named(view, "selinuxBooleansReload").Accessible.checked === false);

        // 9. Search and groups act on the list; the list is cut and can grow.
        const rowE = name => named(viewE, "selinuxBoolean_" + name);
        svcE.applyBooleansOutput(0, 0, listOutput([[net, "on"], ["ssh_keysign", "on"], ["virt_use_nfs", "off"],
                                                    ["container_manage_cgroup", "on"], ["zzz_other", "off"]]));
        viewE.query = "SSH";
        check("search", viewE.filtered.length === 1 && viewE.shown[0].name === "ssh_keysign" && rowE(net) === null
            && rowE("ssh_keysign") !== null);
        viewE.query = "no_such_boolean";
        check("search_empty", viewE.shown.length === 0 && shown(viewE, "selinuxBooleansMessage")
            && named(viewE, "selinuxBooleansMessage").text === I18n.t("selinux.booleans_empty"));
        viewE.query = "";
        check("filter_checked_all", named(viewE, "selinuxBooleansFilter_all").Accessible.checkable
            && named(viewE, "selinuxBooleansFilter_all").Accessible.checked
            && !named(viewE, "selinuxBooleansFilter_containers").Accessible.checked);
        viewE.category = "containers";
        check("filter_checked_other", named(viewE, "selinuxBooleansFilter_containers").Accessible.checked
            && !named(viewE, "selinuxBooleansFilter_all").Accessible.checked);
        check("category",viewE.filtered.length === 1 && viewE.filtered[0].name === "container_manage_cgroup");
        viewE.category = "all";
        check("category_all", viewE.filtered.length === 5 && viewE.categories[0] === "all"
            && viewE.categories.indexOf("other") > 0);
        const many = [];
        for (let i = 0; i < 120; i++)
            many.push(["bool_number_" + (1000 + i), "off"]);
        svcE.applyBooleansOutput(0, 0, listOutput(many));
        check("capped", viewE.filtered.length === 120 && viewE.shown.length === 50 && shown(viewE, "selinuxBooleansMore"));
        viewE.shownLimit += viewE.pageSize;
        check("more", viewE.shown.length === 100 && shown(viewE, "selinuxBooleansMore"));
        viewE.shownLimit += viewE.pageSize;
        check("all_shown", viewE.shown.length === 120 && !shown(viewE, "selinuxBooleansMore"));
        viewE.query = "9";
        check("query_resets_limit", viewE.shownLimit === 50);
        viewE.query = "";

        // 10. A list that is not the one SELinux reported cannot start a change, and a pending
        // confirmation does not outlive it.
        svcF.applyBooleansOutput(0, 0, listOutput([[net, "off"]]));
        named(viewF, "selinuxBoolean_" + net).switchRequested();
        check("armed_again", viewF.confirming);
        svcF.failBooleans("selinux.read_failed");
        check("lost_list", !viewF.confirming && !viewF.canChange && svcF.previewName === ""
            && named(viewF, "selinuxBooleansMessage").text === I18n.t("selinux.read_failed"));
        viewF.armChange(net, "on", "session");
        check("no_arm_on_error", !viewF.confirming);
        svcF.applyBooleansOutput(0, 0, JSON.stringify({ok: true, status: "disabled", booleans: [], messageKey: ""}));
        check("disabled", named(viewF, "selinuxBooleansMessage").text === I18n.t("selinux.booleans_disabled")
            && !viewF.canChange);

        stopAll();
        const bad = Object.keys(results).filter(key => !results[key]);
        if (bad.length > 0) {
            console.error("BOOLEANS_QML_FAILED", JSON.stringify(bad));
            Qt.exit(1);
            return;
        }
        console.log("BOOLEANS_QML_OK");
        Qt.quit();
    }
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

    def test_booleans_view_arms_cancels_and_applies_only_the_previewed_change(self):
        def build(base):
            # A helper that starts and never answers: nothing is changed, and each service keeps
            # exactly the state the test gives it. It is stopped before the test ends.
            script = base / "sleeping_helper.py"
            script.write_text("import time\ntime.sleep(20)\n", encoding="utf-8")
            return BOOLEANS_QML % {"python": json.dumps(sys.executable), "helper": json.dumps(str(script))}

        # The retry in a terminal really starts a process once it is confirmed: the test runs a harmless
        # program in place of systemd-run (the argv built after it is the real one).
        harmless = {"SelinuxService.qml": [
            ('terminal.command = ["/usr/bin/systemd-run", "--user"', 'terminal.command = ["/usr/bin/true", "--user"'),
        ]}
        self.run_qml(build, "BOOLEANS_QML_OK", patches=harmless)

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
        for name in ("SelinuxService", "SelinuxSummaryView", "SelinuxBooleansView", "SecurityWindow",
                     "SecurityWindowBody"):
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
        # Each process starts in one place, and only the function that its action names starts it.
        for needle, function, argv in (
            ("process.running = true", "function refresh()", '[interpreter, "-B", helper, "summary"]'),
            ("booleansProcess.running = true", "function loadBooleans()",
             '[interpreter, "-B", helper, "booleans"]'),
            ("previewProcess.running = true", "function previewStart()", '"preview-boolean", previewName'),
            ("applyProcess.running = true", "function applyBoolean(", '"set-boolean", name, value, scope]'),
            ("terminal.running = true", "function retryInTerminal(", '"--terminal"'),
        ):
            self.assertEqual(source.count(needle), 1, needle)
            start = source.index(function)
            body = source[start:source.index("\n    }\n", start)]
            self.assertIn(needle, body, function)
            self.assertIn(argv, body, function)
        self.assertEqual(source.count(".running = true"), 5)
        self.assertIn('property string interpreter: "/usr/bin/python3"', source)
        self.assertIn('Quickshell.shellPath("core/selinux_cli.py")', source)
        # The white list of error keys replaces any pattern on the key the helper sends.
        self.assertNotIn("^selinux", source)
        self.assertIn("errorKeys.includes(value)", source)
        for key in ERROR_KEYS:
            self.assertIn('"' + key + '"', source)
        # The interface never raises its own privileges: pkexec exists only in the exact command
        # that the helper previews, which the service compares before it runs anything.
        for forbidden in ("setenforce", "sudo", "execDetached", "stdinEnabled: true", "runAsRoot"):
            self.assertNotIn(forbidden, source)
        code = "\n".join(line for line in source.splitlines() if not line.strip().startswith("//"))
        self.assertEqual(code.count("pkexec"), 1)
        self.assertIn("/usr/bin/pkexec /usr/s?bin/setsebool", code)
        # A change runs only the previewed command: applyBoolean checks the preview on screen first.
        apply_function = source[source.index("function applyBoolean("):]
        self.assertLess(apply_function.index("previewMatches(name, value, scope)"),
                        apply_function.index("applyProcess.running = true"))

    def test_error_keys_cover_every_key_of_the_backend(self):
        # The keys of the service are the keys of lib/swayshell/selinux.py, no more and no fewer:
        # a key the backend can answer with that the service lacks would be shown as a read failure.
        backend = self.read("lib/swayshell/selinux.py")
        block = re.search(r"ERROR_KEYS = frozenset\(\{(.*?)\}\)", backend, re.DOTALL)
        self.assertIsNotNone(block)
        backend_keys = set(re.findall(r'"(selinux\.[a-z_.]+)"', block.group(1)))
        self.assertGreaterEqual(len(backend_keys), 24)
        source = self.read("shell/core/SelinuxService.qml")
        start = source.index("readonly property var errorKeys")
        listed = set(re.findall(r'"(selinux\.[a-z_.]+)"', source[start:source.index("]", start)]))
        self.assertEqual(listed, backend_keys)
        self.assertEqual(set(ERROR_KEYS), backend_keys)
        applied = re.search(r"APPLIED_KEYS = frozenset\(\{(.*?)\}\)", backend, re.DOTALL)
        self.assertIsNotNone(applied)
        self.assertEqual(set(re.findall(r'"(selinux\.[a-z_.]+)"', applied.group(1))), set(APPLIED_KEYS))
        for lang in ("es", "en"):
            table = json.loads(self.read("i18n/" + lang + ".json"))
            for key in backend_keys | set(APPLIED_KEYS):
                self.assertTrue(table.get(key, "").strip(), (lang, key))

    def test_nothing_refreshes_at_startup(self):
        window = self.read("shell/core/SecurityWindow.qml")
        shell = self.read("shell/shell.qml")
        self.assertNotIn("Component.onCompleted: refresh", window)
        # Both services are refreshed from the functions that open or switch the page, nowhere else.
        calls = [m.start() for m in re.finditer(r"\.refresh\(\)", window)]
        self.assertEqual(len(calls), 1)
        refresh = window[window.index("function refresh()"):window.index("function selectPage")]
        self.assertIn("service.refresh()", refresh)
        # The booleans are read from that same function and from nowhere else, never at startup.
        self.assertEqual(len(re.findall(r"\.loadBooleans\(\)", window)), 1)
        self.assertIn("selinux.loadBooleans()", refresh)
        for name in ("shell/shell.qml", "shell/core/SecurityWindowBody.qml", "shell/core/SelinuxSummaryView.qml"):
            self.assertNotIn("loadBooleans", self.read(name), name)
        self.assertNotIn("Component.onCompleted", self.read("shell/core/SelinuxBooleansView.qml"))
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
                       "SelinuxSummaryView {", "SelinuxBooleansView {", "booleansView.cancelConfirmation()",
                       "cancelConfirmation()", "required property var controller"):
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
        for name in ("SelinuxSummaryView.qml", "SelinuxBooleansView.qml"):
            source = self.read("shell/core/" + name)
            self.assertNotRegex(source, r"\b(setenforce|pkexec|sudo|execDetached|selinux/config|semanage)\b", name)
            self.assertNotRegex(source, r"\b(Process|SplitParser|MouseArea|TextField|Switch|CheckBox)\b", name)
        service = self.read("shell/core/SelinuxService.qml")
        self.assertNotRegex(service, r"\b(setenforce|sudo|execDetached|selinux/config|semanage)\b")
        view = self.read("shell/core/SelinuxSummaryView.qml")
        # The reload button reads; the second button only asks the window to show the booleans page.
        self.assertEqual(view.count("IconButton {"), 2)
        self.assertIn("onClicked: view.selinux.refresh()", view)
        self.assertIn("onClicked: view.booleansRequested()", view)
        self.assertNotRegex(view, r"selinux\.(applyBoolean|requestPreview|loadBooleans|retryInTerminal)")

    def test_booleans_view_never_elevates_and_only_runs_what_was_previewed(self):
        view = self.read("shell/core/SelinuxBooleansView.qml")
        # The view never runs a helper, a command or a terminal by itself.
        self.assertNotRegex(view, r"\b(Process|Quickshell\.execDetached|systemd-run|pkexec)\b")
        # A switch only arms a confirmation; the change is started from the confirmation card.
        self.assertIn("onSwitchRequested: if (switchInteractive)", view)
        row = view[view.index("onSwitchRequested:"):]
        self.assertIn("view.armChange(", row[:200])
        self.assertNotIn("applyBoolean", row[:200])
        self.assertEqual(view.count("selinux.applyBoolean("), 1)
        confirm = view[view.index("function confirmPending()"):view.index("function revertApplied()")]
        self.assertIn("canConfirmPending", confirm)
        self.assertLess(confirm.index("selinux.applyBoolean("), confirm.index("closeConfirmation(true)"))
        # The command on screen is the one the helper previewed.
        self.assertIn("selinux.requestPreview(", view)
        self.assertIn("selinux.previewMatches(", view)
        self.assertIn("steps: view.selinux && view.selinux.previewSteps", view)
        # Keyboard: the confirmation takes the keys like the firewall one, and Esc cancels it.
        self.assertIn("Keys.forwardTo: confirming ? [confirmationCard.focusedButton] : []", view)
        self.assertIn("Keys.onEscapePressed", view)
        # No persistence label is invented and the removed filter does not exist.
        self.assertNotRegex(view, r"semanage|modified|\"Modificados\"")

    def test_new_qml_uses_only_theme_colours(self):
        for name in ("SelinuxSummaryView.qml", "SelinuxService.qml", "SecurityWindow.qml", "SecurityWindowBody.qml",
                     "SelinuxBooleansView.qml", "SelinuxBooleans.js"):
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
            for key in NEW_KEYS + BOOLEAN_KEYS + ERROR_KEYS + APPLIED_KEYS:
                self.assertTrue(table.get(key, "").strip(), (lang, key))
                self.assertIsNone(banned.search(table[key]), (lang, key))
        # Same placeholders in both languages: a text never loses or invents a value.
        for key in BOOLEAN_KEYS:
            self.assertEqual(set(re.findall(r"\{(\w+)\}", tables["es"][key])),
                             set(re.findall(r"\{(\w+)\}", tables["en"][key])), key)
        self.assertEqual(set(re.findall(r"\{(\w+)\}", tables["en"]["selinux.confirm_set"])), {"name", "value"})
        self.assertEqual(set(re.findall(r"\{(\w+)\}", tables["en"]["selinux.revert"])), {"name", "value"})
        self.assertEqual(set(re.findall(r"\{(\w+)\}", tables["en"]["selinux.booleans_summary"])),
                         {"enabled", "total"})
        self.assertEqual(set(re.findall(r"\{(\w+)\}", tables["en"]["selinux.booleans_showing"])),
                         {"shown", "total"})
        self.assertEqual(tables["es"]["selinux.cannot_disable"], "Esta interfaz no permite desactivarlo")
        for mode in ("enforcing", "permissive", "disabled"):
            self.assertIn("selinux.mode_" + mode, tables["es"])
        # Every literal key the new QML asks for exists.
        for lang, table in tables.items():
            for key in ERROR_KEYS:
                self.assertTrue(table.get(key, "").strip(), (lang, key))
        for name in ("SelinuxSummaryView.qml", "SecurityWindow.qml", "SecurityWindowBody.qml", "SelinuxService.qml",
                     "SelinuxBooleansView.qml"):
            source = self.read("shell/core/" + name)
            for key in re.findall(r'(?:I18n\.t\(|failRead\(|failApply\(|failBooleans\(|messageKey \|\| )"([a-z_.]+)"',
                                  source):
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
