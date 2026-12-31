"""SELinux summary, SelinuxService and the unified Security window (read only)."""

import json
import os
import re
import runpy
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.probe_process import run_in_group

sys.path.insert(0, str(ROOT / "lib"))

from swayshell import selinux as selinux_lib

QS = shutil.which("quickshell") or shutil.which("qs")
CORE = ROOT / "shell/core"

NEW_KEYS = (
    "selinux.title", "selinux.loading", "selinux.reload", "selinux.mode_enforcing",
    "selinux.mode_permissive", "selinux.mode_disabled", "selinux.badge_log_only",
    "selinux.state_enforcing", "selinux.state_permissive", "selinux.disabled_note",
    "selinux.policy", "selinux.config_mode", "selinux.cannot_disable", "security.nav_label",
    "security.nav_selinux", "security.nav_selinux_summary", "security.nav_firewall",
    "security.nav_firewall_group", "ui.control_unavailable", "startmenu.firewall",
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
              "selinux.apply_failed", "selinux.boolean_unchanged", "selinux.boolean_session_only",
              "selinux.path_invalid", "selinux.path_too_long",
              "selinux.type_invalid", "selinux.port_invalid", "selinux.home_type_refused",
              "selinux.home_scan_refused", "selinux.context_failed", "selinux.relabel_failed", "selinux.port_failed", "selinux.path_symlink",
              "selinux.preflight.symlink", "selinux.preflight.path_missing", "selinux.preflight.conflict",
              "selinux.preflight.nested_mount", "selinux.preflight.rule_missing",
              "selinux.preflight.disabled", "selinux.preflight.read_failed",
              "selinux.preflight.ports_not_loaded", "selinux.alerts_missing",
              "selinux.alerts_unreadable", "selinux.alert_not_applicable", "selinux.enforcing_unchanged",
              "selinux.mode_failed", "selinux.interrupted", "selinux.permissive_read_failed",
              "selinux.boolean_local_read_failed")
# What a finished change answers with (APPLIED_KEYS of the backend).
APPLIED_KEYS = ("selinux.boolean_applied", "selinux.context_applied", "selinux.context_relabeled",
                "selinux.context_removed", "selinux.context_removed_relabeled", "selinux.relabel_applied",
                "selinux.port_applied", "selinux.port_removed", "selinux.enforcing_applied")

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

        // 10. The 38 keys of the white list (#465 added the read of the booleans with a saved change
        // and #689 the path too long) are the only ones shown, each with its own text.
        const keys = failed.errorKeys;
        let keysOk = keys.length === 38;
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
        property bool actionApplying: false
        property bool terminalRunning: false
        function refresh() { refreshes++; }
        function loadBooleans() { booleanLoads++; return true; }
        property bool loading: false
        property bool booleansLoading: false
        property bool alertsLoading: false
        property bool previewLoading: false
        property bool actionPreviewLoading: false
        property bool permissiveLoading: false
        property bool permissiveRunning: false
        property bool localBooleansLoading: false
        property bool localBooleansRunning: false
        property var stopped: []
        property int forgot: 0
        property int forgotLocal: 0
        function stopProcess() { stopped = stopped.concat(["stopProcess"]); }
        function stopBooleans() { stopped = stopped.concat(["stopBooleans"]); }
        function stopAlerts() { stopped = stopped.concat(["stopAlerts"]); }
        function clearPreview() { stopped = stopped.concat(["clearPreview"]); }
        function clearActionPreview() { stopped = stopped.concat(["clearActionPreview"]); }
        function forgetPermissive() { forgot++; }
        function forgetLocalBooleans() { forgotLocal++; }
        signal localBooleansForgotten()
    }
    QtObject {
        id: fakeFirewall
        property bool busy: false
        // The running request may ask Polkit (a change, the read with authorization): the plain reads
        // set `busy` only.
        property bool authorizing: false
        property bool terminalRunning: false
        property int refreshes: 0
        function refresh() { refreshes++; }
    }
    QtObject {
        id: fakeContexts
        property bool applying: false
        // The properties the window reads and the probe assigns: they must exist here (assigning one
        // that does not is a QML error that stops the probe before Qt.quit).
        property bool terminalRunning: false
        property bool terminalStarting: false
        property int refreshes: 0
        function refresh() { refreshes++; }
        property bool reading: false
        property bool previewLoading: false
        property var stopped: []
        function stopRead() { stopped = stopped.concat(["stopRead"]); }
        function clearPreview() { stopped = stopped.concat(["clearPreview"]); }
    }
    QtObject { id: fakePackageTerminal; property bool running: false }
    SecurityWindow { id: win; selinux: fakeSelinux; firewall: fakeFirewall; contexts: fakeContexts }

    property int focusSignals: 0
    Connections { target: win; function onFocusRequested() { root.focusSignals++; } }

    Timer { interval: 0; running: true; onTriggered: root.run() }

    function counts() { return [fakeSelinux.refreshes, fakeFirewall.refreshes]; }
    function is(actual, expected) { return JSON.stringify(actual) === JSON.stringify(expected); }

    function run() {
        const results = {};

        // Defaults and the page list.
        results.defaults = win.page === "firewall" && win.lastPage === "selinux" && !win.open
            && win.pages.length === 5 && win.pages[0].id === "selinux" && win.pages[1].id === "booleans"
            && win.pages[2].id === "contexts" && win.pages[3].id === "alerts" && win.pages[4].id === "firewall"
            && win.pages[1].groupKey === win.pages[0].groupKey && win.pages[2].groupKey === win.pages[0].groupKey
            && win.pages[3].groupKey === win.pages[0].groupKey
            && win.validPage("selinux") === "selinux" && win.validPage("firewall") === "firewall"
            && win.validPage("booleans") === "booleans" && win.validPage("contexts") === "contexts"
            && win.validPage("alerts") === "alerts"
            && fakeSelinux.booleanLoads === 0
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

        // The lock only holds while the window is open: it may be closed while the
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

        // 10. The contexts page reads nothing when it opens or is selected (its first read is an explicit
        // step that asks for authorization), is remembered by `open security`, and is locked while a
        // rule or a relabel is applied (the lock is local to it).
        win.close();
        const readsBefore = JSON.stringify([counts(), fakeSelinux.booleanLoads, fakeContexts.refreshes]);
        win.openOn(null, "contexts");
        results.contextsOpen = win.open && win.page === "contexts"
            && JSON.stringify([counts(), fakeSelinux.booleanLoads, fakeContexts.refreshes]) === readsBefore;
        win.selectPage("selinux");
        const afterSummary = fakeSelinux.refreshes;
        win.selectPage("contexts");
        results.contextsSelectReadsNothing = win.page === "contexts" && fakeSelinux.refreshes === afterSummary
            && fakeSelinux.booleanLoads === JSON.parse(readsBefore)[1] && fakeContexts.refreshes === 0;
        win.close();
        win.openModule(null, "security");
        results.contextsLastPage = win.page === "contexts" && win.lastPage === "contexts";
        fakeContexts.applying = true;
        win.selectPage("firewall");
        results.contextsLock = win.pageLocked && win.page === "contexts" && win.surfaceVisible
            && win.contextsWorking;
        fakeContexts.applying = false;
        results.contextsUnlock = !win.pageLocked;
        win.selectPage("firewall");
        fakeContexts.applying = true;
        results.contextsLockIsLocal = !win.pageLocked && win.page === "firewall";
        fakeContexts.applying = false;

        // 11. The alerts page reads nothing when it opens, and waits for a change of either service.
        win.close();
        const readsBeforeAlerts = JSON.stringify([counts(), fakeSelinux.booleanLoads, fakeContexts.refreshes]);
        win.openOn(null, "alerts");
        results.alertsOpen = win.open && win.page === "alerts"
            && JSON.stringify([counts(), fakeSelinux.booleanLoads, fakeContexts.refreshes]) === readsBeforeAlerts;
        fakeContexts.applying = true;
        win.selectPage("firewall");
        results.alertsLockContexts = win.pageLocked && win.page === "alerts";
        fakeContexts.applying = false;
        fakeSelinux.applying = true;
        win.selectPage("firewall");
        results.alertsLockSelinux = win.pageLocked && win.page === "alerts";
        fakeSelinux.applying = false;
        results.alertsUnlock = !win.pageLocked;

        // 12. The terminal that installs the missing package asks for the password: the window hides.
        win.packageTerminal = fakePackageTerminal;
        fakePackageTerminal.running = true;
        results.packageTerminalHides = win.surfaceVisible === false;
        // It is the terminal of the alerts page itself: while it runs the page counts as blocked
        // (`alertsBlocked`) but the surface is hidden, so the notice about ANOTHER operation is never
        // on screen for it.
        results.packageTerminalOwnPageHidden = win.page === "alerts" && win.alertsBlocked
            && win.installTerminalRunning && win.surfaceVisible === false;
        fakePackageTerminal.running = false;
        results.packageTerminalBack = win.surfaceVisible === true;

        // 12b. Reading the summary again (`open selinux` on the open window, or selecting its page) is one
        // read of the service, once per request, and only for that page: the service itself forgets the
        // permissive domains read before in refresh() (tested with the real service), so the window does
        // not forget them on its own and the other pages do not ask for that summary.
        win.openOn(null, "selinux");
        const forgotOpen = fakeSelinux.forgot;
        const refreshOpen = fakeSelinux.refreshes;
        win.openOn(null, "selinux");
        const reopened = fakeSelinux.forgot === forgotOpen && fakeSelinux.refreshes === refreshOpen + 1;
        win.selectPage("booleans");
        win.selectPage("firewall");
        win.selectPage("contexts");
        win.selectPage("alerts");
        const otherPages = fakeSelinux.refreshes === refreshOpen + 1 && fakeSelinux.forgot === forgotOpen;
        win.selectPage("selinux");
        results.refreshReadsSummaryOnce = reopened && otherPages && fakeSelinux.refreshes === refreshOpen + 2
            && fakeSelinux.forgot === forgotOpen;

        // 12c. While the permissive domains are read (their authorization prompt is open) the summary page
        // is locked, keeps the keyboard away from the page and is not read again: neither selecting it nor
        // `open selinux` on the open window ends the read. When the read ends everything is back.
        win.openOn(null, "selinux");
        const refreshBeforeRead = fakeSelinux.refreshes;
        fakeSelinux.permissiveLoading = true;
        win.openOn(null, "selinux");
        win.selectPage("booleans");
        win.selectPage("firewall");
        const lockedRead = win.pageLocked && win.page === "selinux" && win.permissiveWorking
            && win.summaryWorking && fakeSelinux.refreshes === refreshBeforeRead;
        fakeSelinux.permissiveLoading = false;
        const unlockedRead = !win.pageLocked && !win.summaryWorking;
        win.openOn(null, "selinux");
        results.permissiveReadLocksTheSummary = lockedRead && unlockedRead
            && fakeSelinux.refreshes === refreshBeforeRead + 1;

        // 12d. One authorization prompt at a time across the services of the window: the read of the
        // permissive domains (and its stopped process, until it ends) holds the pages of the contexts and
        // the firewall back, and the contexts or the firewall working hold the summary back, even when the
        // window was closed and `open selinux` shows it again.
        const quietBefore = !win.permissiveBusy && !win.otherServicesWorking;
        fakeSelinux.permissiveLoading = true;
        const readHolds = win.permissiveBusy && !win.otherServicesWorking;
        fakeSelinux.permissiveLoading = false;
        fakeSelinux.permissiveRunning = true;
        const stoppedHolds = win.permissiveBusy && !win.permissiveWorking;
        fakeSelinux.permissiveRunning = false;
        fakeContexts.applying = true;
        const contextsHold = win.otherServicesWorking && !win.permissiveBusy;
        fakeContexts.applying = false;
        // Reading the state, the connections or the log asks Polkit for nothing: it does not hold the
        // summary (the firewall page itself stays locked and the keyboard released meanwhile).
        fakeFirewall.busy = true;
        const firewallReads = !win.otherServicesWorking && !win.firewallAuthorizing && win.firewallWorking;
        fakeFirewall.authorizing = true;
        const firewallHolds = win.otherServicesWorking && win.firewallAuthorizing && !win.permissiveBusy;
        fakeFirewall.authorizing = false;
        fakeFirewall.busy = false;
        fakeFirewall.terminalRunning = true;
        const firewallTerminalHolds = win.otherServicesWorking && win.firewallAuthorizing;
        fakeFirewall.terminalRunning = false;
        // The terminal that installs the missing package asks for the sudo password: it holds every page.
        fakePackageTerminal.running = true;
        const installHolds = win.otherServicesWorking && win.contextsBlocked && win.firewallBlocked
            && win.alertsBlocked && win.installTerminalRunning;
        fakePackageTerminal.running = false;
        results.oneAuthorizationAtATime = quietBefore && readHolds && stoppedHolds && contextsHold
            && firewallReads && firewallHolds && firewallTerminalHolds && installHolds
            && !win.permissiveBusy && !win.otherServicesWorking && !win.firewallAuthorizing
            && !win.contextsBlocked && !win.firewallBlocked && !win.alertsBlocked;

        // 12d2. What each page waits for is what the OTHER services hold, never its own service (that is
        // in the busy of its view): the contexts and the firewall wait for the SELinux service, the
        // summary and the booleans do not wait for it, and the alerts wait for the firewall prompt only
        // (its own changes run on the SELinux and contexts services and are in the view's own busy).
        const blocked = () => [win.otherServicesWorking, win.contextsBlocked, win.firewallBlocked, win.alertsBlocked];
        const holdersByService = [];
        fakeSelinux.applying = true;
        holdersByService.push(is(blocked(), [false, true, true, false]));
        fakeSelinux.applying = false;
        fakeContexts.applying = true;
        holdersByService.push(is(blocked(), [true, false, true, false]));
        fakeContexts.applying = false;
        fakeFirewall.authorizing = true;
        holdersByService.push(is(blocked(), [true, true, false, true]));
        fakeFirewall.authorizing = false;
        holdersByService.push(is(blocked(), [false, false, false, false]));
        results.eachPageWaitsForTheOtherServices = holdersByService.every(ok => ok);

        // 12e. Every page gives the keyboard up while ANY service of the window works (the window was
        // closed with a change running and `open ...` shows another page again), so that the prompt of
        // Polkit of that service is not covered; with nothing working every page keeps the keyboard.
        // The firewall reading the state, the connections or the log (`busy` without `authorizing`) asks
        // Polkit for nothing: it only releases the keyboard on its own page (checked after the loop).
        const workers = {
            firewallAuthorizing: [fakeFirewall, "authorizing"], firewallTerminal: [fakeFirewall, "terminalRunning"],
            selinuxApplying: [fakeSelinux, "applying"], selinuxAction: [fakeSelinux, "actionApplying"],
            selinuxTerminal: [fakeSelinux, "terminalRunning"], permissiveRead: [fakeSelinux, "permissiveLoading"],
            permissiveStopped: [fakeSelinux, "permissiveRunning"], contextsApplying: [fakeContexts, "applying"],
            contextsStarting: [fakeContexts, "terminalStarting"], contextsTerminal: [fakeContexts, "terminalRunning"]
        };
        const keyboardFailures = [];
        win.openOn(null, "selinux");
        for (const pageId of ["firewall", "selinux", "booleans", "contexts", "alerts"]) {
            win.selectPage(pageId);
            if (win.page !== pageId || win.keyboardReleased) keyboardFailures.push(pageId + ":quiet");
            for (const name of Object.keys(workers)) {
                const holder = workers[name][0];
                const key = workers[name][1];
                holder[key] = true;
                if (win.page !== pageId || !win.keyboardReleased) keyboardFailures.push(pageId + ":" + name);
                holder[key] = false;
                if (win.keyboardReleased) keyboardFailures.push(pageId + ":" + name + ":stays");
            }
        }
        for (const pageId of ["firewall", "selinux", "booleans", "contexts", "alerts"]) {
            win.selectPage(pageId);
            fakeFirewall.busy = true;
            if (win.keyboardReleased !== (pageId === "firewall")) keyboardFailures.push(pageId + ":firewallReads");
            fakeFirewall.busy = false;
            if (win.keyboardReleased) keyboardFailures.push(pageId + ":firewallReads:stays");
        }
        if (keyboardFailures.length > 0) console.error("KEYBOARD_FAILED", JSON.stringify(keyboardFailures));
        results.everyPageGivesTheKeyboardUp = keyboardFailures.length === 0;
        win.selectPage("selinux");
        results.keyboardBackWhenIdle = !win.keyboardReleased;

        // 13. Closing ends the reads still running, and only those.
        results.closeKeptNothing = is([fakeSelinux.stopped, fakeContexts.stopped], [[], []]);
        fakeSelinux.loading = true;
        fakeSelinux.booleansLoading = true;
        fakeSelinux.alertsLoading = true;
        fakeSelinux.previewLoading = true;
        fakeSelinux.actionPreviewLoading = true;
        fakeContexts.reading = true;
        fakeContexts.previewLoading = true;
        const forgotBefore = fakeSelinux.forgot;
        win.close();
        results.closeStopsReads = is(fakeSelinux.stopped,
            ["stopProcess", "stopBooleans", "stopAlerts", "clearPreview", "clearActionPreview"])
            && is(fakeContexts.stopped, ["stopRead", "clearPreview"]);
        fakeSelinux.loading = false;
        fakeSelinux.booleansLoading = false;
        fakeSelinux.alertsLoading = false;
        fakeSelinux.previewLoading = false;
        fakeSelinux.actionPreviewLoading = false;
        fakeContexts.reading = false;
        fakeContexts.previewLoading = false;
        // Closing also forgets the permissive domains (their read, preview and answer), once and only
        // when the window was open: a list of an earlier moment is never shown again on opening.
        results.closeForgetsPermissive = fakeSelinux.forgot === forgotBefore + 1;
        win.close();
        results.closedWindowForgetsNothingMore = fakeSelinux.forgot === forgotBefore + 1;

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
    function same(first, second) { return JSON.stringify(first) === JSON.stringify(second); }
    function inside(item, frame) {
        // The item lies inside the frame (nothing is cut off): map its corners to the frame.
        const topLeft = item.mapToItem(frame, 0, 0);
        return topLeft.x >= -0.5 && topLeft.y >= -0.5
            && topLeft.x + item.width <= frame.width + 0.5 && topLeft.y + item.height <= frame.height + 0.5;
    }

    // Reading SELinux with an interpreter that does not exist ends at once and harmlessly; the
    // harness replaces FirewallService.refresh() by a counter (no helper process at all).
    SelinuxService { id: sel; interpreter: "/nonexistent/swayshell-python3" }
    SelinuxContextsService { id: ctx; interpreter: "/nonexistent/swayshell-python3" }
    FirewallService { id: fw }
    SecurityWindow { id: win; selinux: sel; contexts: ctx; firewall: fw }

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
            for (const id of ["selinux", "booleans", "contexts", "alerts", "firewall"]) {
                const tab = named(body, "securityTab_" + id);
                check(tag + "_tab_a11y_" + id, tab.Accessible.role === Accessible.PageTab
                    && tab.Accessible.checkable && tab.Accessible.checked === (win.page === id));
            }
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
        check("down_moves_contexts", win.page === "contexts");
        body.stepPage(1);
        check("down_moves_alerts", win.page === "alerts");
        body.stepPage(1);
        check("down_moves_firewall", win.page === "firewall");
        body.stepPage(1);
        check("down_stops", win.page === "firewall");
        body.stepPage(-1);
        check("up_moves_alerts", win.page === "alerts");
        body.stepPage(-1);
        check("up_moves_contexts", win.page === "contexts");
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

        // The confirmation of the read of the saved changes of the booleans (#465): Esc cancels it first
        // and the window stays open, the next one closes; leaving the page cancels it too.
        win.open = true;
        win.page = "booleans";
        body.booleansPage.localReadConfirming = true;
        check("lb_esc_confirming", body.booleansPage.localReadConfirming && !body.booleansPage.confirming);
        body.handleEscape();
        check("lb_esc_cancels", !body.booleansPage.localReadConfirming && win.open);
        body.handleEscape();
        check("lb_esc_closes", !win.open);
        win.open = true;
        win.page = "booleans";
        body.booleansPage.localReadConfirming = true;
        win.page = "selinux";
        check("lb_leave_cancels", !body.booleansPage.localReadConfirming);

        // The contexts page: Esc cancels its confirmation first, and leaving the page cancels it too.
        win.open = true;
        win.page = "contexts";
        body.contextsPage.pendingConfirmation = {action: "relabel", path: "/srv/web", scope: "recursive"};
        check("ctx_confirming", body.contextsPage.confirming && body.contextsPage.visible);
        body.handleEscape();
        check("ctx_esc_cancels", !body.contextsPage.confirming && win.open);
        body.handleEscape();
        check("ctx_esc_closes", !win.open);
        win.open = true;
        win.page = "contexts";
        body.contextsPage.pendingConfirmation = {action: "relabel", path: "/srv/web", scope: "recursive"};
        win.page = "booleans";
        check("ctx_leave_cancels", !body.contextsPage.confirming && !body.contextsPage.visible);

        // The alerts page and the return to Enforcing: Esc cancels their confirmation first, and
        // leaving the page cancels it too.
        win.open = true;
        win.page = "alerts";
        body.alertsPage.armRead();
        check("alerts_confirming", body.alertsPage.confirming);
        body.handleEscape();
        check("alerts_esc_cancels", !body.alertsPage.confirming && win.open);
        body.handleEscape();
        check("alerts_esc_closes", !win.open);
        win.open = true;
        win.page = "alerts";
        body.alertsPage.armRead();
        win.page = "booleans";
        check("alerts_leave_cancels", !body.alertsPage.confirming);
        sel.applyOutput(0, 0, JSON.stringify({ok: true, status: "ok", mode: "permissive", policy: "targeted",
                                              configMode: "enforcing", messageKey: ""}));
        win.page = "selinux";
        body.selinuxPage.armEnforcing();
        check("enforcing_confirming", body.selinuxPage.confirming);
        body.handleEscape();
        check("enforcing_esc_cancels", !body.selinuxPage.confirming && win.open);
        body.selinuxPage.armEnforcing();
        win.page = "booleans";
        check("enforcing_leave_cancels", !body.selinuxPage.confirming);

        // The sidebar entry says, also to a screen reader, how many alerts were read.
        check("alerts_listed", sel.applyAlertsParsed({ok: true, status: "ok", messageKey: "", alerts: [],
                                                      total: 0, truncated: false}));
        check("alerts_count_named", named(body, "securityNav_alerts").Accessible.name
            === I18n.t("security.nav_selinux_alerts") + " (0)");
        sel.clearAlerts();
        check("alerts_count_gone", named(body, "securityNav_alerts").Accessible.name
            === I18n.t("security.nav_selinux_alerts"));

        // The link of a port label opens the firewall with the port typed in, and nothing else: no
        // firewall action is called, no confirmation is armed, and a range gets no link at all.
        win.open = true;
        win.page = "contexts";
        ctx.localPorts = [{type: "ssh_port_t", protocol: "tcp", port: "2222"},
                          {type: "ssh_port_t", protocol: "udp", port: "1000-2000"}];
        body.contextsPage.tab = "ports";
        fw.runCalls = 0;
        const linkTcp = named(body.contextsPage, "selinuxCtxPortFirewall_tcp_2222");
        check("ctx_link_shown", linkTcp !== null && linkTcp.visible && linkTcp.interactive
            && linkTcp.label === I18n.t("selinux.ctx_open_firewall", {port: "2222", protocol: "tcp"})
            && !shown(body.contextsPage, "selinuxCtxPortFirewall_udp_1000-2000"));
        body.contextsPage.openInFirewall({type: "ssh_port_t", protocol: "udp", port: "1000-2000"});
        check("ctx_link_range_does_nothing", win.page === "contexts" && body.firewallPage.portText === "");
        body.firewallPage.portText = "";
        body.firewallPage.protocol = "udp";
        body.firewallPage.editorOpen = false;
        body.firewallPage.addMode = 1;
        linkTcp.clicked();
        check("ctx_link_opens_firewall_prefilled", win.page === "firewall" && body.firewallPage.visible
            && !body.contextsPage.visible && body.firewallPage.currentTab === 0 && body.firewallPage.editorOpen
            && body.firewallPage.addMode === 0 && body.firewallPage.portText === "2222"
            && body.firewallPage.protocol === "tcp");
        const fwTabs = named(body, "firewallTabs");
        check("firewall_tabs_named", fwTabs && fwTabs.Accessible.role === Accessible.PageTabList
            && fwTabs.Accessible.name === I18n.t("firewall.tabs"));
        check("ctx_link_changes_nothing", !body.firewallPage.confirming && body.firewallPage.pendingConfirmation === null
            && fw.runCalls === 0 && !fw.busy && !ctx.applying && ctx.previewRequest === null
            && !body.contextsPage.confirming);
        // Only the requests that may ask Polkit (the read with authorization and every change) hold the
        // one authorization prompt of the window; the plain reads (state, connections, log) hold the
        // firewall page but not the summary.
        const asked = {};
        fw.busy = true;
        for (const args of [["status"], ["connections"], ["logs"], ["status-auth"], ["set-enabled", "on"],
                            ["set-zone", "home"], ["add-port", "80", "tcp"], ["remove-rule", "x"],
                            ["set-policy", "incoming", "deny"], ["save-permanent"]]) {
            fw.pendingRequest = args;
            asked[args[0]] = [fw.authorizing, win.firewallAuthorizing, win.otherServicesWorking, win.firewallWorking];
        }
        const plainReads = ["status", "connections", "logs"].every(name =>
            same(asked[name], [false, false, false, true]));
        const askingRequests = ["status-auth", "set-enabled", "set-zone", "add-port", "remove-rule", "set-policy",
                                "save-permanent"].every(name => same(asked[name], [true, true, true, true]));
        fw.busy = false;
        // Nothing runs: whatever the request left behind asks for nothing.
        const idleAsks = fw.authorizing || win.firewallAuthorizing || win.otherServicesWorking;
        fw.pendingRequest = [];
        check("firewall_reads_do_not_hold_the_prompt", plainReads && askingRequests && !idleAsks);
        // Each tab of the firewall says it is one, and which one is selected. The first two read
        // nothing when chosen.
        const fwTabsAnnounced = selected => ["rules", "zones", "connections", "logs"].every((id, index) => {
            const tab = named(body, "firewallTab_" + id);
            return tab !== null && tab.Accessible.role === Accessible.PageTab && tab.Accessible.checkable
                && tab.Accessible.checked === (index === selected);
        });
        check("firewall_tab_roles", fwTabsAnnounced(0));
        named(body, "firewallTab_zones").clicked();
        check("firewall_tab_roles_follow", body.firewallPage.currentTab === 1 && fwTabsAnnounced(1));
        named(body, "firewallTab_rules").clicked();
        body.firewallPage.portText = "";
        body.firewallPage.editorOpen = false;
        ctx.localPorts = null;
        win.page = "selinux";

        // Tabs below 820 px: the keyboard and the click use the same functions.
        body.width = 640;
        win.page = "selinux";
        body.stepPage(1);
        check("tabs_step_booleans", win.page === "booleans" && named(body, "securityTab_booleans").activeFocus);
        body.stepPage(1);
        check("tabs_step_contexts", win.page === "contexts" && named(body, "securityTab_contexts").activeFocus);
        body.stepPage(1);
        check("tabs_step_alerts", win.page === "alerts" && named(body, "securityTab_alerts").activeFocus);
        body.stepPage(1);
        check("tabs_step", win.page === "firewall" && named(body, "securityTab_firewall").activeFocus);
        body.stepPage(1);
        check("tabs_stop", win.page === "firewall");
        named(body, "securityTab_selinux").clicked();
        check("tabs_click", win.page === "selinux");
        check("tabs_click_announced", named(body, "securityTab_selinux").Accessible.checked
            && !named(body, "securityTab_firewall").Accessible.checked);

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
        // Closed while the firewall works: nothing is locked any more.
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
                 booleansPageChange, readRevealOpen, readRevealArm, readRevealCheck, readRevealClosed];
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
        // Alerts: what started is shown at the top; only a cancelled confirmation goes back down.
        win.page = "alerts";
        scroller.contentY = 0;
        body.scrollBeforeConfirmation = 7;
        body.alertsPage.confirmationClosed(true);
        check("alerts_started_stays_top", scroller.contentY === 0 && body.scrollBeforeConfirmation === -1);
        body.scrollBeforeConfirmation = 7;
        body.alertsPage.confirmationClosed(false);
        check("alerts_cancel_restores", scroller.contentY === 7 && body.scrollBeforeConfirmation === -1);
        win.page = "selinux";
        scroller.contentY = 0;
        body.scrollBeforeConfirmation = 7;
        body.selinuxPage.confirmationClosed(true);
        check("enforcing_started_stays_top", scroller.contentY === 0 && body.scrollBeforeConfirmation === -1);
        later();
    }

    // The confirmation of the read of the permissive domains lies under the status card and the button
    // that returns to Enforcing: in a low window it has to be scrolled into view, not left below the fold.
    property var lowBody: null
    // Where the page was left when the confirmation closed before its deferred reveal.
    property real earlyCloseY: -1
    function readRevealOpen() {
        win.page = "selinux";
        lowBody = bodyFactory.createObject(stage, {width: 1280, height: 300});
        later();
    }

    function readRevealArm() {
        // The read that opening the page started has ended: the state shown is the one given here.
        sel.applyOutput(0, 0, JSON.stringify({ok: true, status: "ok", mode: "permissive", policy: "targeted",
                                              configMode: "permissive", messageKey: ""}));
        const view = lowBody.selinuxPage;
        const scroller = lowBody.scrollerItem;
        check("readreveal_low", view.status === "ok" && view.mode === "permissive" && scroller.height > 0
            && scroller.height < 300 && scroller.contentY === 0);
        view.readConfirming = true;
        check("readreveal_armed", view.readConfirming && lowBody.scrollBeforeConfirmation === 0);
        later();
    }

    function readRevealCheck() {
        const view = lowBody.selinuxPage;
        const scroller = lowBody.scrollerItem;
        const card = view.readConfirmationCard;
        const top = card.mapToItem(scroller.contentItem, 0, 0).y;
        check("readreveal_card", card.visible && card === named(lowBody, "selinuxPermissiveConfirmation"));
        // Without the scroll the card would stay out of sight (so this is a test of the scroll).
        check("readreveal_needs_scroll", top + card.height > scroller.height);
        // The card is in view (or, if it is taller than the page, its start is).
        const shownCard = card.height >= scroller.height
            ? Math.abs(card.mapToItem(scroller, 0, 0).y) <= Theme.spacing + 0.5 : viewport(card, scroller);
        check("readreveal_in_view", scroller.contentY > 0 && shownCard);
        // Cancelling gives back the position it came from (the top, here), then the focus returns to the
        // read button and the page shows it: with the keyboard on that button it is in view (the low
        // window has it below the fold), otherwise nothing moves the page and it is at the top.
        view.cancelRead();
        check("readreveal_cancel", !view.readConfirming && !card.visible
            && lowBody.scrollBeforeConfirmation === -1 && readFocusShown());
        // A confirmation that closed before the deferred reveal ran leaves the page where it is.
        view.readConfirming = true;
        view.cancelRead();
        earlyCloseY = scroller.contentY;
        later();
    }

    // The page is at the top, or the read button holds the focus and is fully in view.
    function readFocusShown() {
        const button = named(lowBody, "selinuxPermissiveLoad");
        const scroller = lowBody.scrollerItem;
        if (!button)
            return false;
        return button.activeFocus ? viewport(button, scroller) : scroller.contentY === 0;
    }

    function readRevealClosed() {
        const view = lowBody.selinuxPage;
        // The deferred reveal found the confirmation closed: it did not move the page to show the card.
        check("readreveal_closed_early", !view.readConfirming && !view.readConfirmationCard.visible
            && lowBody.scrollBeforeConfirmation === -1 && earlyCloseY >= 0
            && lowBody.scrollerItem.contentY === earlyCloseY && readFocusShown());
        lowBody.destroy();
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
        // 6. A read over a state that is already shown: the indicator appears and the card fill dims, never its text.
        stale.applyOutput(0, 0, JSON.stringify({ok: true, status: "ok", mode: "enforcing", policy: "targeted",
                                                  configMode: "enforcing", messageKey: ""}));
        const card = named(staleView, "selinuxSummaryCard");
        const message = named(staleView, "selinuxMessage");
        const reload = named(staleView, "selinuxReload");
        check("stale_idle", stale.status === "ok" && !message.visible && card.opacity === 1
            && Qt.colorEqual(card.color, Theme.surfaceGlass) && reload.interactive);
        stale.loading = true;
        check("stale_loading", stale.status === "ok" && message.visible
            && message.text === I18n.t("selinux.loading") && card.opacity === 1
            && Math.abs(card.color.a - Theme.panelAlpha * Theme.disabledControlOpacity) < 0.001
            && !reload.interactive);
        stale.loading = false;
        check("stale_done", !message.visible && card.opacity === 1
            && Qt.colorEqual(card.color, Theme.surfaceGlass) && reload.interactive);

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
    SelinuxService { id: svcG; interpreter: %(python)s; helper: %(helper)s }
    SelinuxService { id: svcH; interpreter: %(python)s; helper: %(helper)s }
    SelinuxService { id: svcI; interpreter: %(python)s; helper: %(helper)s }
    SelinuxService { id: svcJ; interpreter: %(python)s; helper: %(helper)s }
    SelinuxService { id: svcK; interpreter: %(python)s; helper: %(helper)s }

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
            SelinuxBooleansView { id: viewG; width: parent.width; selinux: svcG }
            SelinuxBooleansView { id: viewH; width: parent.width; selinux: svcH }
            SelinuxBooleansView { id: viewI; width: parent.width; selinux: svcI }
            SelinuxBooleansView { id: viewJ; width: parent.width; selinux: svcJ }
            SelinuxBooleansView { id: viewK; width: parent.width; selinux: svcK }
        }
    }

    // The helper answers with the preview of the change on screen (what a finished preview does).
    function preview(service, command, previous, warning) {
        service.previewRestart = false;
        service.completePreview(0, 0, previewOutput(command, previous, warning));
    }
    // Arms the change of one switch, previews it with the right command and confirms it.
    function change(service, panel, name, command) {
        panel.armChange(name, panel.realValue(name) === "on" ? "off" : "on", "session");
        preview(service, command, panel.realValue(name));
        panel.confirmPending();
    }
    function stopAll() {
        for (const service of [idle, svc, svcB, svcC, svcD, svcE, svcF, svcG, svcH, svcI, svcJ, svcK]) {
            service.stopApply();
            service.stopBooleans();
            service.clearPreview();
            service.stopLocalBooleans();
            service.clearLocalBooleansPreview();
        }
    }

    // The read of the booleans with a saved change (#465). The command that was previewed and confirmed:
    readonly property string localCommand: "/usr/bin/pkexec /usr/sbin/semanage boolean -l -C"
    function localGood(command, names) {
        return JSON.stringify({ok: true, messageKey: "", command: command, names: names});
    }
    // A read in progress with the command that was confirmed: only its answer is under test.
    function localAnswer(service, text, code, exitStatus) {
        service.localBooleansCommand = root.localCommand;
        service.localBooleansLoading = true;
        service.completeLocalBooleans(code === undefined ? 0 : code,
            exitStatus === undefined ? 0 : exitStatus, text);
    }
    // A preview in progress: only its answer is under test.
    function localPreviewAnswer(service, text, code) {
        service.localBooleansPreviewRestart = false;
        service.localBooleansPreviewStarting = false;
        service.localBooleansPreviewLoading = true;
        service.completeLocalBooleansPreview(code === undefined ? 0 : code, 0, text);
    }

    function listOutput(names) {
        const entries = names.map(item => ({name: item[0], value: item[1]}));
        return JSON.stringify({ok: true, status: "ok", booleans: entries, total: entries.length,
                               enabled: entries.filter(entry => entry.value === "on").length,
                               skipped: 0, messageKey: ""});
    }
    function previewOutput(command, previous, warning) {
        return JSON.stringify({ok: true, command: command, previousValue: previous, messageKey: "",
                               warningKey: warning});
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
        svc.applyBooleansOutput(0, 0, listOutput([[net, "off"], ["ssh_keysign", "on"], ["secure_mode_insmod", "off"],
                                                   ["container_manage_cgroup", "on"], ["zzz_other", "off"]]));
        check("list", svc.booleansStatus === "ok" && view.shown.length === 5 && row(net) !== null
            && row(net).switchChecked === false && row("ssh_keysign").switchChecked === true
            && row(net).switchInteractive && shown(view, "selinuxBooleansSearch")
            && shown(view, "selinuxBooleansFilters") && !shown(view, "selinuxBooleansConfirmation")
            && !shown(view, "selinuxBooleansMessage"));
        // #465: the title of a row is the plain-language text of the boolean (its technical name when
        // the catalog has none, then it is not repeated), and the technical name stays in the line
        // under a described one.
        check("row_names", row(net).label === I18n.t("selinux.booldesc_" + net)
            && row(net).label !== net && row(net).detail.indexOf(net) >= 0
            && row("zzz_other").label === "zzz_other" && row("zzz_other").detail.indexOf("zzz_other") < 0
            && row(net).switchVisible);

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
        // A delicate change carries the warning of its own boolean, shown in the card. The preview is
        // not believed with the warning of another boolean, a key that is not a warning, no warning
        // where the boolean has one, or a warning on a change that has none.
        const netCommand = "/usr/bin/pkexec /usr/sbin/setsebool " + net + " on";
        const delicate = "secure_mode_insmod";
        const delicateCommand = "/usr/bin/pkexec /usr/sbin/setsebool " + delicate + " on";
        check("no_warning", !shown(view, "selinuxBooleansWarning"));
        view.cancelConfirmation();
        const delicateWith = (command, warning) => {
            view.cancelConfirmation();
            view.armChange(delicate, "on", "session");
            preview(svc, command, "off", warning);
        };
        delicateWith(delicateCommand, "selinux.warn.insmod");
        const warning = named(view, "selinuxBooleansWarning");
        check("warning_shown", view.canConfirmPending && shown(view, "selinuxBooleansWarning")
            && warning.text === I18n.t("selinux.warn.insmod") && warning.Accessible.name === warning.text);
        delicateWith(delicateCommand, "selinux.warn.exec_memory");
        check("warning_of_another", svc.previewFailed && !view.canConfirmPending
            && !shown(view, "selinuxBooleansWarning"));
        delicateWith(delicateCommand, "selinux.boolean_applied");
        check("warning_rejected", svc.previewFailed && !view.canConfirmPending
            && !shown(view, "selinuxBooleansWarning"));
        delicateWith(delicateCommand, undefined);
        check("warning_missing", svc.previewFailed && !view.canConfirmPending
            && !shown(view, "selinuxBooleansWarning"));
        view.cancelConfirmation();
        // Saved ("Permanente"), a boolean that only lasts until restart has no command to confirm: the
        // reason is shown, and choosing "Hasta reiniciar" gives the preview of the session change.
        view.armChange(delicate, "on", "permanent");
        svc.previewRestart = false;
        svc.completePreview(0, 0, JSON.stringify({ok: false, messageKey: "selinux.boolean_session_only"}));
        check("session_only_refused", svc.previewFailed && !view.canConfirmPending && !svc.previewReady
            && svc.previewMessageKey === "selinux.boolean_session_only"
            && shown(view, "selinuxBooleansPreviewMessage")
            && named(view, "selinuxBooleansPreviewMessage").text === I18n.t("selinux.boolean_session_only")
            && svc.applyBoolean(delicate, "on", "permanent") === false && !svc.applying);
        view.setScope("session");
        preview(svc, delicateCommand, "off", "selinux.warn.insmod");
        check("session_only_session", view.canConfirmPending && svc.previewMatches(delicate, "on", "session")
            && !shown(view, "selinuxBooleansPreviewMessage") && shown(view, "selinuxBooleansWarning"));
        view.cancelConfirmation();
        view.armChange(delicate, "off", "session");
        preview(svc, "/usr/bin/pkexec /usr/sbin/setsebool " + delicate + " off", "on", "selinux.warn.insmod");
        check("warning_on_off", svc.previewFailed && !view.canConfirmPending);
        view.cancelConfirmation();
        view.armChange(net, "on", "session");
        preview(svc, netCommand, "off", "selinux.warn.insmod");
        check("warning_on_plain", svc.previewFailed && !view.canConfirmPending
            && !shown(view, "selinuxBooleansWarning"));
        view.cancelConfirmation();
        view.armChange(net, "on", "session");
        preview(svc, netCommand, "off");
        check("session_preview_again", view.canConfirmPending && !shown(view, "selinuxBooleansWarning"));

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
        svc.applyBooleansOutput(0, 0, listOutput([[net, "on"], ["ssh_keysign", "on"], ["secure_mode_insmod", "off"],
                                                   ["container_manage_cgroup", "on"], ["zzz_other", "off"]]));
        check("list_after", row(net).switchChecked === true && row(net).switchInteractive && !svc.booleansLoading);
        // A new read over the list on show: only the card fill dims (never the text, so the opacity stays 1)
        // and the note says so; once it ends the card goes back to the full panel glass.
        const listCard = named(view, "selinuxBooleansCard");
        check("stale_card_idle", listCard.opacity === 1 && Qt.colorEqual(listCard.color, Theme.surfaceGlass)
            && !shown(view, "selinuxBooleansMessage"));
        svc.booleansLoading = true;
        check("stale_card_reading", view.all.length > 0 && listCard.opacity === 1
            && Math.abs(listCard.color.a - Theme.panelAlpha * Theme.disabledControlOpacity) < 0.001
            && Math.abs(listCard.color.r - Theme.surface.r) < 0.001 && Math.abs(listCard.color.g - Theme.surface.g) < 0.001
            && Math.abs(listCard.color.b - Theme.surface.b) < 0.001
            && shown(view, "selinuxBooleansMessage")
            && named(view, "selinuxBooleansMessage").text === I18n.t("selinux.booleans_loading")
            && row(net) !== null && row(net).opacity === 1);
        svc.booleansLoading = false;
        check("stale_card_done", listCard.opacity === 1 && Qt.colorEqual(listCard.color, Theme.surfaceGlass)
            && !shown(view, "selinuxBooleansMessage"));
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

        // Garbage from the helper says nothing about what it did: uncertain, never "nothing changed".
        svcD.applyBooleansOutput(0, 0, listOutput(small));
        change(svcD, viewD, "zzz_other", setOther);
        svcD.completeApply(0, 0, "not json");
        check("garbage", svcD.applyMessageKey === "selinux.interrupted" && !svcD.applyOk && !svcD.applying
            && !svcD.canRetryInTerminal);
        // Nor does a helper killed by a signal, or a success that is not the one of this change.
        for (const [name, exitStatus, response] of [["crash", 1, ""],
                ["other_success", 0, JSON.stringify({ok: true, messageKey: "selinux.port_applied"})]]) {
            svcD.completeApply(0, exitStatus, response);
            check("broken_" + name, svcD.applyMessageKey === "selinux.interrupted" && !svcD.applyOk
                && !svcD.canRetryInTerminal);
        }

        // 8b. Trying again in a terminal is offered only after a failure of the command (not after an
        // unchanged value or an unknown answer), and it asks again before anything runs.
        check("no_retry_unchanged", !svcB.canRetryInTerminal && !shown(viewB, "selinuxBooleansRetryTerminal"));
        check("no_retry_other_error", !svcC.canRetryInTerminal && !shown(viewC, "selinuxBooleansRetryTerminal"));
        check("no_retry_unknown", !shown(viewD, "selinuxBooleansRetryTerminal"));
        svcD.completeApply(0, 0, JSON.stringify({ok: false, messageKey: "selinux.apply_failed"}));
        svcD.applyBooleansOutput(0, 0, listOutput(small));
        // A change the bridge marks with canRevert:false (the way back would be refused or would always
        // fail) is reported as done, but the page keeps no way back and offers no "Revert" button. Each
        // answer has a service of its own: a started helper never answers, so one service runs one change.
        svcG.applyBooleansOutput(0, 0, listOutput(small));
        change(svcG, viewG, "zzz_other", setOther);
        check("no_revert_applying", svcG.applying && svcG.lastRequest.name === "zzz_other");
        svcG.completeApply(0, 0, JSON.stringify({ok: true, messageKey: "selinux.boolean_applied",
                                                 previousValue: "off", canRevert: false}));
        check("no_revert_flag", svcG.applyOk && svcG.applied.previousValue === "" && shown(viewG, "selinuxBooleansResult")
            && !shown(viewG, "selinuxBooleansRevert"));
        viewG.revertApplied();
        check("no_revert_armed", !viewG.confirming && svcG.previewName === "");
        // Without the flag the same answer still offers it.
        svcH.applyBooleansOutput(0, 0, listOutput(small));
        change(svcH, viewH, "zzz_other", setOther);
        check("revert_applying", svcH.applying && svcH.lastRequest.name === "zzz_other");
        svcH.completeApply(0, 0, appliedOutput("off"));
        check("revert_without_flag", svcH.applied.previousValue === "off" && shown(viewH, "selinuxBooleansRevert"));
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

        // 11. While the read of the permissive domains waits for its authorization (or its stopped
        // process has not ended) the service refuses a change: the page arms none, confirms none and
        // an armed one is cancelled, so "Confirm" is never enabled for a click that would do nothing.
        // The window sets the flag.
        svcF.applyBooleansOutput(0, 0, listOutput([[net, "off"], ["ssh_keysign", "on"]]));
        check("permissive_free", !viewF.permissiveBusy && !viewF.busy && viewF.canChange);
        viewF.permissiveBusy = true;
        check("permissive_wait", viewF.busy && !viewF.canChange
            && !named(viewF, "selinuxBoolean_" + net).switchInteractive);
        viewF.armChange(net, "on", "session");
        check("permissive_no_arm", !viewF.confirming && viewF.pendingConfirmation === null && svcF.previewName === "");
        viewF.permissiveBusy = false;
        viewF.armChange(net, "on", "session");
        preview(svcF, "/usr/bin/pkexec /usr/sbin/setsebool " + net + " on", "off");
        check("permissive_armed", viewF.confirming && viewF.canConfirmPending);
        viewF.permissiveBusy = true;
        check("permissive_cancels", !viewF.confirming && !viewF.canConfirmPending && svcF.previewName === "");
        viewF.confirmPending();
        check("permissive_no_confirm", !svcF.applying && !svcF.terminalStarting && !svcF.terminalRunning);
        // The service itself refuses a change meanwhile (the page never reaches it).
        viewF.permissiveBusy = false;
        // 11b. The same holds while ANOTHER service of the window holds an authorization prompt (the
        // contexts, the firewall, the terminal that installs a package): the window sets `windowWorking`.
        viewF.armChange(net, "on", "session");
        preview(svcF, "/usr/bin/pkexec /usr/sbin/setsebool " + net + " on", "off");
        check("window_armed", viewF.confirming && viewF.canConfirmPending);
        viewF.windowWorking = true;
        check("window_wait", viewF.busy && !viewF.canChange && !viewF.confirming && !viewF.canConfirmPending
            && !named(viewF, "selinuxBoolean_" + net).switchInteractive);
        viewF.confirmPending();
        viewF.armChange(net, "on", "session");
        check("window_no_confirm", !svcF.applying && !svcF.terminalStarting && !svcF.terminalRunning
            && !viewF.confirming && svcF.previewName === "");
        // The reload of the list asks for no authorization: what other services or the read of the
        // permissive domains hold does not lock it, only this page's own service does.
        const reloadFree = named(viewF, "selinuxBooleansReload");
        check("window_reload", viewF.windowWorking && !viewF.ownBusy && viewF.canReload && reloadFree.interactive);
        viewF.permissiveBusy = true;
        check("permissive_reload", viewF.permissiveBusy && viewF.canReload && reloadFree.interactive);
        viewF.permissiveBusy = false;
        svcF.applying = true;
        check("own_reload_locked", viewF.ownBusy && viewF.busy && !viewF.canReload && !reloadFree.interactive);
        svcF.applying = false;
        check("own_reload_free", !viewF.ownBusy && viewF.canReload && reloadFree.interactive);
        viewF.windowWorking = false;
        check("window_free", !viewF.busy && viewF.canChange);
        viewF.armChange(net, "on", "session");
        preview(svcF, "/usr/bin/pkexec /usr/sbin/setsebool " + net + " on", "off");
        const armedReady = viewF.canConfirmPending;
        svcF.permissiveLoading = true;
        check("permissive_service_refuses", armedReady && !svcF.applyBoolean(net, "on", "session") && !svcF.applying);
        svcF.permissiveLoading = false;
        viewF.cancelConfirmation();

        // 12. #465: the booleans that have a saved change. Nothing is said before the read; a good
        // read marks the rows and says how many are in the list; whatever else comes back is an
        // error, never "none"; what was read is forgotten with its card. Each answer is handed to
        // the service's own parser.
        const cmd = root.localCommand;
        const listed = [[net, "off"], ["ssh_keysign", "on"], ["zzz_other", "off"]];
        const markedText = I18n.t("selinux.bool_modified");
        const plainText = I18n.t("selinux.bool_default");
        const rowI = name => named(viewI, "selinuxBoolean_" + name);
        const markI = name => {
            const parts = rowI(name).detail.split(" · ");
            return parts[parts.length - 1];
        };
        const noteI = () => named(viewI, "selinuxBooleansLocalNote").text;
        const chipI = () => named(viewI, "selinuxBooleansFilter_modified").label;
        const messageI = () => named(viewI, "selinuxBooleansMessage").text;
        const noMarksI = () => rowI(net) !== null && markI(net) !== markedText && markI(net) !== plainText;
        svcI.applyBooleansOutput(0, 0, listOutput(listed));
        check("lb_unread", !viewI.localLoaded && viewI.localNames === null
            && svcI.localBooleansStatus === "" && !/[0-9]/.test(chipI())
            && chipI() === I18n.t("selinux.cat_modified")
            && noteI() === I18n.t("selinux.booleans_local_note_unread") && noMarksI()
            && shown(viewI, "selinuxBooleansLocalLoad"));
        viewI.category = "modified";
        check("lb_unread_message", viewI.shown.length === 0 && shown(viewI, "selinuxBooleansMessage")
            && messageI() === I18n.t("selinux.booleans_modified_unread")
            && messageI() !== I18n.t("selinux.booleans_local_none"));

        // A good answer: marks, count and filter come from the names that are in the list.
        localAnswer(svcI, root.localGood(cmd, [net, "gone_x", "zzz_other"]));
        check("lb_loaded", svcI.localBooleansStatus === "ok" && viewI.localLoaded
            && viewI.localNames.length === 3 && viewI.filtered.length === 2
            && rowI(net) !== null && rowI("zzz_other") !== null
            && rowI("ssh_keysign") === null && !shown(viewI, "selinuxBooleansMessage")
            && chipI() === I18n.t("selinux.cat_modified") + " 2"
            && noteI() === I18n.t("selinux.booleans_local_note_loaded", {count: 2})
            && !shown(viewI, "selinuxBooleansLocalLoad"));
        viewI.category = "all";
        check("lb_marks", markI(net) === markedText && markI("zzz_other") === markedText
            && markI("ssh_keysign") === plainText);
        // The temporary changes are not part of what the note counts, and the texts say it.
        check("lb_note_says_temporary", I18n.t("selinux.booleans_local_note_loaded", {count: 2}).indexOf(
            I18n.t("selinux.scope_session")) >= 0
            && I18n.t("selinux.booleans_local_none").indexOf(I18n.t("selinux.scope_session")) >= 0);

        // An empty and good answer says that none has a saved change; so does a list of names the page
        // does not have (the note and the filter count the same booleans).
        viewI.category = "modified";
        localAnswer(svcI, root.localGood(cmd, []));
        check("lb_none", svcI.localBooleansStatus === "ok" && viewI.localLoaded
            && viewI.filtered.length === 0 && messageI() === I18n.t("selinux.booleans_local_none")
            && noteI() === I18n.t("selinux.booleans_local_note_loaded", {count: 0})
            && chipI() === I18n.t("selinux.cat_modified") + " 0");
        localAnswer(svcI, root.localGood(cmd, ["gone_x"]));
        check("lb_none_unknown_names", viewI.localLoaded && viewI.localNames.length === 1
            && viewI.filtered.length === 0 && messageI() === I18n.t("selinux.booleans_local_none")
            && noteI() === I18n.t("selinux.booleans_local_note_loaded", {count: 0}));

        // A read that failed says why, drops the marks and is never "none".
        const failedRead = key => svcI.localBooleansStatus === "error" && svcI.localBooleanNames === null
            && svcI.localBooleansMessageKey === key && !svcI.localBooleansLoading && !viewI.localLoaded
            && viewI.filtered.length === 0 && messageI() === I18n.t(key) && noteI() === I18n.t(key)
            && messageI() !== I18n.t("selinux.booleans_local_none") && !/[0-9]/.test(chipI());
        const otherCommand = "/usr/bin/pkexec /usr/sbin/semanage permissive -a evil_t";
        const tooMany = [];
        for (let i = 0; i < 2049; i++)
            tooMany.push("b" + i);
        const goodFull = root.localGood(cmd, [net]);
        const badReads = [
            ["lb_other_command", root.localGood(otherCommand, [net]), 0, 0],
            ["lb_chained_command", root.localGood(cmd + "; reboot", [net]), 0, 0],
            ["lb_no_command", JSON.stringify({ok: true, messageKey: "", names: [net]}), 0, 0],
            ["lb_empty_command", root.localGood("", [net]), 0, 0],
            ["lb_html_name", root.localGood(cmd, ["<b>x</b>"]), 0, 0],
            ["lb_digit_name", root.localGood(cmd, ["1x"]), 0, 0],
            ["lb_long_name", root.localGood(cmd, ["a".repeat(129)]), 0, 0],
            ["lb_too_many", root.localGood(cmd, tooMany), 0, 0],
            ["lb_names_text", root.localGood(cmd, "none"), 0, 0],
            ["lb_no_names", JSON.stringify({ok: true, messageKey: "", command: cmd}), 0, 0],
            ["lb_key_with_ok", JSON.stringify({ok: true, messageKey: "selinux.timeout", command: cmd,
                                               names: [net]}), 0, 0],
            ["lb_no_ok", JSON.stringify({messageKey: "", command: cmd, names: [net]}), 0, 0],
            ["lb_ok_text", JSON.stringify({ok: "true", messageKey: "", command: cmd, names: [net]}), 0, 0],
            ["lb_exit_code", goodFull, 3, 0],
            ["lb_exit_status", goodFull, 0, 1],
            ["lb_garbage", "not json", 0, 0],
            ["lb_empty", "", 0, 0],
            ["lb_array", "[]", 0, 0],
            ["lb_null", "null", 0, 0],
            ["lb_oversized", "x".repeat(262145), 0, 0],
            ["lb_oversized_good", goodFull + " ".repeat(262145), 0, 0],
            ["lb_unknown_key", JSON.stringify({ok: false, messageKey: "<b>hostile</b>"}), 0, 0],
            ["lb_failed_no_key", JSON.stringify({ok: false}), 0, 0],
        ];
        for (const [name, text, code, exitStatus] of badReads) {
            localAnswer(svcI, goodFull);
            const before = svcI.localBooleansStatus === "ok" && viewI.localLoaded
                && viewI.filtered.length === 1;
            localAnswer(svcI, text, code, exitStatus);
            check(name, before && failedRead("selinux.boolean_local_read_failed"));
        }
        // Only the causes the user can act on keep their own text.
        for (const key of ["selinux.root_unsupported", "selinux.privilege_unavailable",
                           "selinux.timeout", "selinux.output_too_large"]) {
            localAnswer(svcI, goodFull);
            localAnswer(svcI, JSON.stringify({ok: false, messageKey: key}));
            check("lb_failed_key_" + key, failedRead(key));
            localAnswer(svcI, goodFull);
            svcI.failLocalBooleans(key);
            check("lb_fail_direct_kept_" + key, failedRead(key));
        }
        // Any other failure of the helper is the failure of this read, never another text.
        for (const key of ["selinux.read_failed", "selinux.apply_failed", "selinux.interrupted"]) {
            localAnswer(svcI, goodFull);
            localAnswer(svcI, JSON.stringify({ok: false, messageKey: key}));
            check("lb_read_key_" + key, failedRead("selinux.boolean_local_read_failed"));
            localAnswer(svcI, goodFull);
            svcI.failLocalBooleans(key);
            check("lb_fail_direct_" + key, failedRead("selinux.boolean_local_read_failed"));
        }
        // The time limit of a read that is still waiting.
        localAnswer(svcI, goodFull);
        svcI.localBooleansCommand = cmd;
        svcI.localBooleansLoading = true;
        svcI.expireLocalBooleans();
        check("lb_time_limit", failedRead("selinux.timeout") && !svcI.localBooleansDiscarded);
        // An answer that arrives when no read is waiting for it changes nothing.
        localAnswer(svcI, root.localGood(cmd, []));
        svcI.localBooleansLoading = false;
        svcI.completeLocalBooleans(0, 0, root.localGood(cmd, [net]));
        check("lb_late", svcI.localBooleansStatus === "ok" && viewI.localNames.length === 0);

        // What was read is forgotten: no names, no command, no marks, no number, the old text again.
        const forgottenI = () => svcI.localBooleansStatus === "" && svcI.localBooleanNames === null
            && svcI.localBooleansMessageKey === "" && svcI.localBooleansCommand === ""
            && !svcI.localBooleansLoading && !svcI.localBooleansPreviewLoading
            && svcI.localBooleansPreviewCommand === "" && !viewI.localLoaded && !viewI.localReadConfirming
            && noteI() === I18n.t("selinux.booleans_local_note_unread") && !/[0-9]/.test(chipI())
            && messageI() === I18n.t("selinux.booleans_modified_unread")
            && shown(viewI, "selinuxBooleansLocalLoad");
        localAnswer(svcI, goodFull);
        svcI.forgetLocalBooleans();
        check("lb_forgotten", forgottenI());
        localAnswer(svcI, "not json");
        svcI.forgetLocalBooleans();
        check("lb_forgotten_error", forgottenI());
        viewI.category = "all";
        check("lb_forgotten_marks", noMarksI());

        // The command to confirm is only the one the helper may show: nothing else can be read with it.
        const previews = [
            ["lbp_other_command", JSON.stringify({ok: true, messageKey: "", command: otherCommand}), 0],
            ["lbp_chained", JSON.stringify({ok: true, messageKey: "", command: cmd + "; reboot"}), 0],
            ["lbp_no_pkexec", JSON.stringify({ok: true, messageKey: "",
                command: "semanage boolean -l -C"}), 0],
            ["lbp_no_option", JSON.stringify({ok: true, messageKey: "",
                command: "/usr/bin/pkexec /usr/sbin/semanage boolean -l"}), 0],
            ["lbp_no_command", JSON.stringify({ok: true, messageKey: ""}), 0],
            ["lbp_exit_code", JSON.stringify({ok: true, messageKey: "", command: cmd}), 3],
            ["lbp_garbage", "not json", 0],
            ["lbp_array", "[]", 0],
            ["lbp_oversized", "x".repeat(65537), 0],
            ["lbp_unknown_key", JSON.stringify({ok: false, messageKey: "<b>hostile</b>"}), 0],
        ];
        for (const [name, text, code] of previews) {
            localPreviewAnswer(svcI, text, code);
            check(name, svcI.localBooleansPreviewFailed && !svcI.localBooleansPreviewReady
                && svcI.localBooleansPreviewCommand === "" && !svcI.localBooleansPreviewLoading
                && svcI.localBooleansPreviewMessageKey === "selinux.boolean_local_read_failed"
                && svcI.loadLocalBooleans() === false && !svcI.localBooleansLoading
                && !svcI.localBooleansStarting && !svcI.localBooleansRunning);
        }
        localPreviewAnswer(svcI,
            JSON.stringify({ok: false, messageKey: "selinux.privilege_unavailable"}), 0);
        check("lbp_kept_key", svcI.localBooleansPreviewFailed
            && svcI.localBooleansPreviewMessageKey === "selinux.privilege_unavailable");

        // Forgetting also takes the card of the read off the screen (the signal of the service).
        viewI.category = "modified";
        viewI.armLocalRead();
        check("lb_card_armed", viewI.localReadConfirming && svcI.localBooleansPreviewLoading
            && shown(viewI, "selinuxBooleansLocalConfirmation"));
        localPreviewAnswer(svcI, JSON.stringify({ok: true, messageKey: "", command: cmd}), 0);
        check("lb_card_previewed", svcI.localBooleansPreviewReady && viewI.localReadConfirming);
        svcI.forgetLocalBooleans();
        check("lb_forget_closes_card", !viewI.localReadConfirming && svcI.localBooleansPreviewCommand === ""
            && !shown(viewI, "selinuxBooleansLocalConfirmation"));

        // The choice of the group asks for the read, shows the command and reads nothing; while that
        // card is open no change can be armed (two confirmations would be on screen) and no switch works.
        svcJ.applyBooleansOutput(0, 0, listOutput(listed));
        check("lb_choose_free", viewJ.canChange);
        viewJ.chooseCategory("modified");
        check("lb_choose_asks", viewJ.localReadConfirming && viewJ.category === "modified"
            && svcJ.localBooleansPreviewLoading && !svcJ.localBooleansLoading && !svcJ.localBooleansRunning
            && shown(viewJ, "selinuxBooleansLocalConfirmation"));
        localPreviewAnswer(svcJ, JSON.stringify({ok: true, messageKey: "", command: cmd}), 0);
        const cardJ = named(viewJ, "selinuxBooleansLocalConfirmation");
        check("lb_card_command", cardJ.steps.length === 1 && cardJ.steps[0].command === cmd
            && cardJ.canConfirm && !svcJ.localBooleansLoading);
        check("lb_no_change_while_reading_card", !viewJ.canChange && viewJ.localReadConfirming);
        viewJ.armChange(net, "on", "session");
        check("lb_no_arm_while_reading_card", !viewJ.confirming && viewJ.pendingConfirmation === null
            && svcJ.previewName === "" && viewJ.localReadConfirming);
        viewJ.category = "all";
        check("lb_switch_off_while_reading_card", named(viewJ, "selinuxBoolean_" + net) !== null
            && !named(viewJ, "selinuxBoolean_" + net).switchInteractive);
        // The change is not armed either by the switch itself.
        named(viewJ, "selinuxBoolean_" + net).switchRequested();
        check("lb_switch_no_arm", !viewJ.confirming && svcJ.previewName === "");
        // Cancelling the card brings the switches back and reads nothing.
        viewJ.cancelLocalRead();
        check("lb_card_cancelled", !viewJ.localReadConfirming && viewJ.canChange
            && !svcJ.localBooleansLoading && svcJ.localBooleansPreviewCommand === ""
            && named(viewJ, "selinuxBoolean_" + net).switchInteractive);
        // A change that is armed keeps the read from being asked for.
        viewJ.armChange(net, "on", "session");
        viewJ.armLocalRead();
        check("lb_read_not_armed_while_change", viewJ.confirming && !viewJ.localReadConfirming
            && !svcJ.localBooleansPreviewLoading);
        viewJ.cancelConfirmation();
        // Confirming the card starts exactly the previewed read, and the card closes.
        viewJ.armLocalRead();
        localPreviewAnswer(svcJ, JSON.stringify({ok: true, messageKey: "", command: cmd}), 0);
        named(viewJ, "selinuxBooleansLocalConfirmation").confirmed();
        check("lb_confirmed", !viewJ.localReadConfirming && svcJ.localBooleansLoading
            && svcJ.localBooleansCommand === cmd && viewJ.localReading && !viewJ.canChange
            && !viewJ.canReload && svcJ.localBooleansPreviewCommand === ""
            && named(viewJ, "selinuxBooleansLocalNote").text === I18n.t("selinux.booleans_local_loading"));
        svcJ.completeLocalBooleans(0, 0, root.localGood(cmd, [net]));
        check("lb_confirmed_read", svcJ.localBooleansStatus === "ok" && viewJ.localLoaded
            && named(viewJ, "selinuxBoolean_" + net).detail.split(" · ").pop() === markedText);

        // A read that is dropped while it waits (the list is reloaded, the window closes) is not taken
        // when it ends, and the time limit that follows it is silent.
        svcK.applyBooleansOutput(0, 0, listOutput(listed));
        viewK.armLocalRead();
        localPreviewAnswer(svcK, JSON.stringify({ok: true, messageKey: "", command: cmd}), 0);
        named(viewK, "selinuxBooleansLocalConfirmation").confirmed();
        check("lb_dropping_reads", svcK.localBooleansLoading && svcK.localBooleansCommand === cmd);
        svcK.forgetLocalBooleans();
        check("lb_dropped", svcK.localBooleansDiscarded && !svcK.localBooleansLoading && !viewK.localLoaded
            && svcK.localBooleansStatus === "" && !viewK.localReadConfirming);
        svcK.completeLocalBooleans(0, 0, root.localGood(cmd, [net]));
        check("lb_dropped_answer_not_taken", !svcK.localBooleansDiscarded && svcK.localBooleansStatus === ""
            && svcK.localBooleanNames === null && !viewK.localLoaded);
        svcK.localBooleansDiscarded = true;
        svcK.expireLocalBooleans();
        check("lb_dropped_time_limit_silent", !svcK.localBooleansDiscarded
            && svcK.localBooleansStatus === "" && svcK.localBooleansMessageKey === ""
            && !viewK.localLoaded);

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


# The file contexts and ports page. Each action that runs needs its own service (a started helper
# sleeps and never answers, so `running` stays true) and the answers are handed in by hand. Nothing
# here may hold a percent sign or a backslash: the text goes through Python's % formatting.
CONTEXTS_QML = """
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root

    property int closedIdle: 0
    property int closedA: 0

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
    function argv(list) {
        const out = [];
        for (let i = 0; i < list.length; i++)
            out.push(String(list[i]));
        return out;
    }
    function same(first, second) { return JSON.stringify(first) === JSON.stringify(second); }

    SelinuxContextsService { id: idle; interpreter: %(python)s; helper: %(helper)s }
    SelinuxContextsService { id: sa; interpreter: %(python)s; helper: %(helper)s }
    SelinuxContextsService { id: sb; interpreter: %(python)s; helper: %(helper)s }
    SelinuxContextsService { id: si; interpreter: %(python)s; helper: %(helper)s }
    SelinuxContextsService { id: sc; interpreter: %(python)s; helper: %(helper)s }
    SelinuxContextsService { id: sd; interpreter: %(python)s; helper: %(helper)s }
    SelinuxContextsService { id: se; interpreter: %(python)s; helper: %(helper)s }
    SelinuxContextsService { id: sf; interpreter: %(python)s; helper: %(helper)s }
    SelinuxContextsService { id: sg; interpreter: %(python)s; helper: %(helper)s }
    SelinuxContextsService { id: sh; interpreter: %(python)s; helper: %(helper)s }
    SelinuxContextsService { id: sj; interpreter: %(python)s; helper: %(helper)s }
    SelinuxContextsService { id: sk; interpreter: %(python)s; helper: %(helper)s }
    SelinuxContextsService { id: sl; interpreter: %(python)s; helper: %(helper)s }
    SelinuxContextsService { id: sm; interpreter: %(python)s; helper: %(helper)s }
    SelinuxContextsService { id: sn; interpreter: %(python)s; helper: %(helper)s }
    SelinuxContextsService { id: so; interpreter: %(python)s; helper: %(helper)s }
    SelinuxContextsService { id: sp; interpreter: %(python)s; helper: %(helper)s }
    SelinuxContextsService { id: sq; interpreter: %(python)s; helper: %(helper)s }

    Window {
        visible: true
        width: 760
        height: 900
        Column {
            width: 720
            SelinuxContextsView { id: idleView; width: parent.width; contexts: idle }
            SelinuxContextsView { id: va; width: parent.width; contexts: sa }
            SelinuxContextsView { id: vb; width: parent.width; contexts: sb }
            SelinuxContextsView { id: vi; width: parent.width; contexts: si }
            SelinuxContextsView { id: vc; width: parent.width; contexts: sc }
            SelinuxContextsView { id: vd; width: parent.width; contexts: sd }
            SelinuxContextsView { id: ve; width: parent.width; contexts: se }
            SelinuxContextsView { id: vf; width: parent.width; contexts: sf }
            SelinuxContextsView { id: vg; width: parent.width; contexts: sg }
            SelinuxContextsView { id: vh; width: parent.width; contexts: sh }
            SelinuxContextsView { id: vj; width: parent.width; contexts: sj }
            SelinuxContextsView { id: vk; width: parent.width; contexts: sk }
            SelinuxContextsView { id: vl; width: parent.width; contexts: sl }
            SelinuxContextsView { id: vm; width: parent.width; contexts: sm }
            SelinuxContextsView { id: vn; width: parent.width; contexts: sn }
            SelinuxContextsView { id: vo; width: parent.width; contexts: so }
            SelinuxContextsView { id: vp; width: parent.width; contexts: sp }
            SelinuxContextsView { id: vq; width: parent.width; contexts: sq }
        }
    }

    Connections {
        target: idleView
        function onConfirmationClosed() { root.closedIdle += 1; }
    }
    Connections {
        target: va
        function onConfirmationClosed() { root.closedA += 1; }
    }

    // What a finished preview does: the helper answers with the exact commands of the request.
    function pv(service, commands, revert) {
        service.previewRestart = false;
        service.completePreview(0, 0, JSON.stringify({ok: true, messageKey: "", command: commands.join(String.fromCharCode(10)),
            commands: commands, revert: revert === undefined ? null : revert, revertCommands: []}));
    }
    // The preview of the read of the local rules answers only with its command.
    function pvLoad(service, command) {
        service.previewRestart = false;
        service.completePreview(0, 0, JSON.stringify({ok: true, messageKey: "", command: command}));
    }
    function done(service, value) { service.completeApply(0, 0, JSON.stringify(value)); }
    // Python's json.dumps with ensure_ascii: every UTF-16 unit above 127 is written as a backslash, u and
    // four hex digits (6 characters), so a character outside the BMP is 12.
    function asciiEscaped(text) {
        let escaped = "";
        for (let index = 0; index < text.length; index++) {
            const code = text.charCodeAt(index);
            escaped += code < 128 ? text.charAt(index) : String.fromCharCode(92) + "u" + code.toString(16).padStart(4, "0");
        }
        return escaped;
    }
    function stopAll() {
        for (const service of [idle, sa, sb, si, sc, sd, se, sf, sg, sh, sj, sk, sl, sm, sn, so, sp, sq]) {
            service.stopRead();
            service.stopApply();
            service.clearPreview();
        }
    }

    Timer {
        interval: 0
        running: true
        onTriggered: root.run()
    }

    function run() {
        const results = {};
        const check = (name, ok) => { results[name] = Boolean(ok); };
        const bin = "/usr/bin/pkexec /usr/sbin/";
        const pattern = "/srv/web(/.*)?";
        const rule = bin + "semanage fcontext -a -t httpd_sys_content_t '/srv/web(/.*)?'";
        const restore = bin + "restorecon -R /srv/web";
        const removeRule = bin + "semanage fcontext -d '/srv/web(/.*)?'";
        const removeBack = {action: "remove-context", pattern: pattern};
        const setBack = {action: "set-context", pattern: pattern, type: "httpd_sys_content_t", relabelPath: null};
        const sshRules = [{type: "ssh_port_t", protocol: "tcp", port: "22"}];
        // Ports of the policy: only the second one shares a port with tcp 2222.
        const portPolicy = [{type: "reserved_port_t", protocol: "tcp", port: "1-511"},
            {type: "unreserved_port_t", protocol: "tcp", port: "1024-32767"},
            {type: "http_port_t", protocol: "udp", port: "2222"}];
        const overlapping = [portPolicy[1]];

        // 1. Nothing is read or started until the owner asks.
        check("idle", idle.previewCommand.length === 0 && idle.applyCommand.length === 0 && !idle.applying
            && !idle.previewLoading && idle.previewRequest === null && !idle.portsLoaded && !idle.applyRunning
            && !idleView.confirming && idleView.idle && shown(idleView, "selinuxCtxTitle")
            && named(idleView, "selinuxCtxTitle").text === I18n.t("selinux.contexts_title")
            && !shown(idleView, "selinuxCtxConfirmation") && !shown(idleView, "selinuxCtxResult")
            && !shown(idleView, "selinuxCtxWorking"));

        // 1b. While the read of the permissive domains waits for its authorization (or its stopped process
        // has not ended) nothing that asks for one starts: no review, no read of the rules of the ports, no
        // confirmation. The reads that run as the user are not held back. The window sets the flag.
        idleView.permissiveBusy = true;
        idleView.loadPorts();
        idleView.review(idleView.fileRequest);
        check("permissive_wait", !idleView.idle && idleView.readIdle && !idleView.confirming
            && idleView.pendingConfirmation === null && !idleView.canConfirmPending && !idle.previewLoading
            && idle.previewRequest === null);
        idleView.permissiveBusy = false;
        check("permissive_free", idleView.idle && idleView.readIdle);

        // 1c. The same while ANOTHER service of the window holds an authorization prompt (the SELinux
        // service, the firewall, the terminal that installs a package): the window sets `windowWorking`.
        idleView.windowWorking = true;
        idleView.loadPorts();
        idleView.review(idleView.fileRequest);
        check("window_wait", !idleView.idle && idleView.readIdle && !idleView.confirming
            && idleView.pendingConfirmation === null && !idleView.canConfirmPending && !idle.previewLoading
            && idle.previewRequest === null);
        idleView.windowWorking = false;
        check("window_free", idleView.idle && idleView.readIdle);

        // 2. The two tabs: files first, then ports.
        check("tab_files", idleView.tab === "files" && shown(idleView, "selinuxCtxFileAddCard")
            && shown(idleView, "selinuxCtxFileRemoveCard") && shown(idleView, "selinuxCtxRelabelCard")
            && !shown(idleView, "selinuxCtxPortsCard") && !shown(idleView, "selinuxCtxPortAddCard")
            && named(idleView, "selinuxCtxTab_files").checked);
        const ctxTabs = named(idleView, "selinuxCtxTabs");
        const ctxTabAnnounced = (id, selected) => {
            const tab = named(idleView, "selinuxCtxTab_" + id);
            return tab.Accessible.role === Accessible.PageTab && tab.Accessible.checkable
                && tab.Accessible.checked === selected;
        };
        check("tab_roles", ctxTabs.Accessible.role === Accessible.PageTabList
            && ctxTabs.Accessible.name === I18n.t("selinux.ctx_tabs")
            && ctxTabAnnounced("files", true) && ctxTabAnnounced("ports", false));
        named(idleView, "selinuxCtxTab_ports").clicked();
        check("tab_roles_follow", ctxTabAnnounced("files", false) && ctxTabAnnounced("ports", true));
        check("tab_ports", idleView.tab === "ports" && shown(idleView, "selinuxCtxPortsCard")
            && shown(idleView, "selinuxCtxPortAddCard") && !shown(idleView, "selinuxCtxFileAddCard")
            && !shown(idleView, "selinuxCtxRelabelCard") && !idle.applying && idle.previewRequest === null
            && !idle.portsLoaded && named(idleView, "selinuxCtxPortsMessage").text
            === I18n.t("selinux.ctx_ports_not_loaded"));
        named(idleView, "selinuxCtxTab_files").clicked();
        check("tab_back", idleView.tab === "files" && shown(idleView, "selinuxCtxFileAddCard"));

        // 3. The forms accept only what the helper accepts; an invalid one cannot be reviewed.
        idleView.filePath = "/srv/web";
        check("form_valid", idleView.fileValid && named(idleView, "selinuxCtxFileReview").interactive
            && same(idleView.fileRequest, {action: "set-context", pattern: pattern, type: "httpd_sys_content_t",
                                           relabelPath: null}));
        idleView.fileSubfolders = false;
        check("form_no_subfolders", idleView.fileRequest.pattern === "/srv/web");
        check("form_suffix_note_hidden", !shown(idleView, "selinuxCtxFileSuffixNote"));
        idleView.fileSubfolders = true;
        // A path typed with the suffix is not given a second one, and the note says why.
        idleView.filePath = "/srv/web(/.*)?";
        check("form_typed_suffix", idleView.fileTypedSuffix && idleView.fileValid && !idleView.filePathInvalid
            && idleView.fileRequest.pattern === "/srv/web(/.*)?" && shown(idleView, "selinuxCtxFileSuffixNote")
            && named(idleView, "selinuxCtxFileReview").interactive);
        // The option shows as checked but is locked: a click changes nothing, hidden or visible.
        const subfolders = named(idleView, "selinuxCtxFileSubfolders_yes");
        check("form_typed_suffix_locked", subfolders.checked && subfolders.highlighted && !subfolders.interactive);
        subfolders.clicked();
        check("form_typed_suffix_click_ignored", idleView.fileSubfolders && subfolders.checked
            && idleView.fileRequest.pattern === "/srv/web(/.*)?");
        idleView.fileSubfolders = false;
        check("form_typed_suffix_option_off", idleView.fileRequest.pattern === "/srv/web(/.*)?" && idleView.fileValid
            && subfolders.checked && !subfolders.interactive);
        idleView.fileSubfolders = true;
        idleView.fileRelabel = true;
        idleView.fileRelabelPath = "";
        check("form_typed_suffix_relabel", idleView.fileValid && idleView.fileRequest.relabelPath === "/srv/web");
        idleView.fileRelabel = false;
        // An invalid path with the suffix gets the error, not the note, and no valid request.
        idleView.filePath = "/etc(/.*)?";
        check("form_typed_suffix_invalid", idleView.fileTypedSuffix && idleView.filePathInvalid && !idleView.fileValid
            && !idleView.fileSuffixFixed && !shown(idleView, "selinuxCtxFileSuffixNote"));
        // Nothing is fixed then: the option is free and shows what was chosen (here on), no lock left unexplained.
        check("form_typed_suffix_invalid_free", subfolders.checked && subfolders.interactive);
        idleView.fileSubfolders = false;
        check("form_typed_suffix_invalid_off", !subfolders.checked && subfolders.interactive);
        idleView.fileSubfolders = true;
        idleView.filePath = "/srv/web";
        check("form_suffix_note_gone", !idleView.fileTypedSuffix && !shown(idleView, "selinuxCtxFileSuffixNote")
            && idleView.fileRequest.pattern === "/srv/web(/.*)?" && subfolders.interactive && subfolders.checked);
        subfolders.clicked();
        check("form_suffix_unlocked_click", !idleView.fileSubfolders && !subfolders.checked
            && idleView.fileRequest.pattern === "/srv/web");
        idleView.fileSubfolders = true;
        for (const bad of ["/etc/passwd", "/srv/web; reboot", "/srv/../etc", "srv/web", "/usr/share", "/srv/a+b"]) {
            idleView.filePath = bad;
            check("form_invalid_" + bad, !idleView.fileValid && !named(idleView, "selinuxCtxFileReview").interactive);
            idleView.review(idleView.fileRequest);
            check("form_not_armed_" + bad, !idleView.confirming && idle.previewRequest === null
                && idle.previewCommand.length === 0);
        }
        idleView.filePath = "/etc/passwd";
        check("form_invalid_flag", idleView.filePathInvalid);
        idleView.filePath = "/srv/web";
        idleView.fileRelabel = true;
        idleView.fileRelabelPath = "/srv/other";
        check("form_relabel_outside", !idleView.fileValid && idleView.fileRelabelInvalid);
        idleView.fileRelabelPath = "/srv/web/sub";
        check("form_relabel_inside", idleView.fileValid && idleView.fileRequest.relabelPath === "/srv/web/sub");
        idleView.fileRelabelPath = "";
        check("form_relabel_default", idleView.fileRequest.relabelPath === "/srv/web");
        idleView.fileRelabel = false;
        for (const bad of ["0", "70000", "22-10", "abc", "-5", "01", "1 2"]) {
            idleView.portSpec = bad;
            check("port_invalid_" + bad, !idleView.portValid && !named(idleView, "selinuxCtxPortReview").interactive);
        }
        for (const good of ["2222", "8000-8010", "65535"]) {
            idleView.portSpec = good;
            check("port_valid_" + good, idleView.portValid && named(idleView, "selinuxCtxPortReview").interactive);
        }
        idleView.portSpec = "";
        idleView.removePattern = "/etc(/.*)?";
        check("remove_invalid", !idleView.removeValid && !named(idleView, "selinuxCtxRemoveReview").interactive);
        idleView.removePattern = pattern;
        check("remove_valid", idleView.removeValid && named(idleView, "selinuxCtxRemoveReview").interactive);
        idleView.relabelPath = "/var/lib";
        check("relabel_invalid", !idleView.relabelValid && !named(idleView, "selinuxCtxRelabelReview").interactive);
        idleView.relabelPath = "/srv/web";
        check("relabel_valid", idleView.relabelValid && named(idleView, "selinuxCtxRelabelReview").interactive);
        idleView.relabelPath = "";
        idleView.removePattern = "";
        // A whole home or a hidden folder of one is refused (service type here), and the field says why.
        for (const bad of ["/home/ana", "/home/ana/.ssh", "/home/ana/docs/.git"]) {
            idleView.filePath = bad;
            check("home_refused_" + bad, !idleView.fileValid && !named(idleView, "selinuxCtxFileReview").interactive
                && named(idleView, "selinuxCtxFilePath").description === I18n.t("selinux.home_type_refused"));
        }
        idleView.filePath = "/home/ana/web";
        check("home_folder_valid", idleView.fileValid && named(idleView, "selinuxCtxFileReview").interactive);
        // The same with the suffix typed: the rule is the typed path as it is, still refused,
        // with the reason under the field and the option fixed with its note (the path itself is valid).
        for (const bad of ["/home/ana(/.*)?", "/home/ana/.ssh(/.*)?", "/home/ana/docs/.git(/.*)?"]) {
            idleView.filePath = bad;
            check("home_refused_typed_suffix_" + bad, idleView.fileTypedSuffix && !idleView.filePathInvalid
                && idleView.fileHomeRefused && idleView.fileRequest.pattern === bad && !idleView.fileValid
                && !named(idleView, "selinuxCtxFileReview").interactive
                && named(idleView, "selinuxCtxFilePath").description === I18n.t("selinux.home_type_refused")
                && idleView.fileSuffixFixed && shown(idleView, "selinuxCtxFileSuffixNote"));
            idleView.review(idleView.fileRequest);
            check("home_refused_typed_suffix_not_armed_" + bad, !idleView.confirming && idle.previewRequest === null);
        }
        idleView.filePath = "/home/ana/web(/.*)?";
        check("home_folder_typed_suffix_valid", idleView.fileValid && !idleView.fileHomeRefused
            && named(idleView, "selinuxCtxFileReview").interactive);
        // user_home_t is refused over a whole home too (the restorecon that follows would replace
        // ssh_home_t and gpg_secret_t), and over something hidden: like any other type.
        idleView.fileType = "user_home_t";
        for (const hidden of ["/home/ana", "/home/ana(/.*)?", "/home/ana/.ssh", "/home/ana/docs/.git",
                              "/home/ana/.ssh(/.*)?", "/home/ana/.gnupg(/.*)?"]) {
            idleView.filePath = hidden;
            check("home_label_hidden_refused_" + hidden, !idleView.fileValid && idleView.fileHomeRefused
                && !named(idleView, "selinuxCtxFileReview").interactive
                && named(idleView, "selinuxCtxFilePath").description === I18n.t("selinux.home_type_refused"));
        }
        idleView.filePath = "/home/ana/web";
        check("home_label_plain", idleView.summaryFor(idleView.fileRequest)
            .endsWith("\n" + I18n.t("selinux.ctx_access_user_home_t")));
        idleView.fileType = "httpd_sys_content_t";

        // 4. Review opens the confirmation and asks for the preview: it runs nothing with privileges.
        idleView.filePath = "/srv/web";
        named(idleView, "selinuxCtxFileReview").clicked();
        const asked = argv(idle.previewCommand);
        check("armed", idleView.confirming && idle.previewLoading && idle.previewRequest.action === "set-context"
            && !idle.applying && !idle.applyRunning && idle.applyCommand.length === 0
            && shown(idleView, "selinuxCtxConfirmation") && shown(idleView, "selinuxCtxPolkitNote")
            && !idleView.canConfirmPending && asked.length === 6 && asked[3] === "preview-set-context"
            && asked[4] === pattern && asked[5] === "httpd_sys_content_t");
        check("armed_text", named(idleView, "selinuxCtxConfirmationText").text
            === I18n.t("selinux.ctx_confirm_set_context", {pattern: pattern, type: "httpd_sys_content_t"})
                + "\n" + I18n.t("selinux.ctx_access_httpd_sys_content_t"));
        check("not_before_preview", !idle.applyRequest(idleView.pendingConfirmation) && !idle.applying
            && !idle.applyRunning);
        idleView.confirmPending();
        check("confirm_waits", !idle.applying && idleView.confirming);

        // 5. A preview that is not the command of this request is refused, whatever it says.
        const refused = (commands, revert) => {
            idleView.cancelConfirmation();
            idleView.review(idleView.fileRequest);
            pv(idle, commands, revert);
            return idle.previewFailed && idle.previewMessageKey === "selinux.read_failed"
                && !idleView.canConfirmPending && idle.previewSteps.length === 0
                && !idle.applyRequest(idleView.pendingConfirmation) && !idle.applying
                && shown(idleView, "selinuxCtxPreviewMessage");
        };
        check("refuse_type", refused([bin + "semanage fcontext -a -t samba_share_t '/srv/web(/.*)?'"], removeBack));
        check("refuse_pattern", refused([bin + "semanage fcontext -a -t httpd_sys_content_t '/srv/other(/.*)?'"], removeBack));
        check("refuse_injection", refused([rule + "; reboot"], removeBack));
        check("refuse_no_pkexec", refused(["/usr/sbin/semanage fcontext -a -t httpd_sys_content_t '/srv/web(/.*)?'"], removeBack));
        check("refuse_program", refused(["/usr/bin/pkexec /tmp/semanage fcontext -a -t httpd_sys_content_t '/srv/web(/.*)?'"], removeBack));
        check("refuse_sudo", refused(["sudo /usr/sbin/semanage fcontext -a -t httpd_sys_content_t '/srv/web(/.*)?'"], removeBack));
        check("refuse_extra_relabel", refused([rule, restore], removeBack));
        check("refuse_other_revert", refused([rule], {action: "remove-context", pattern: "/srv/other(/.*)?"}));
        check("refuse_revert_shape", refused([rule], {action: "remove-context", pattern: pattern, extra: "x"}));
        idleView.cancelConfirmation();
        idleView.review(idleView.fileRequest);
        idle.previewRestart = false;
        idle.completePreview(0, 0, JSON.stringify({ok: true, messageKey: "", command: rule, commands: [rule, "x"]}));
        check("refuse_joined", idle.previewFailed && !idleView.canConfirmPending);
        idleView.cancelConfirmation();
        idleView.review(idleView.fileRequest);
        idle.previewRestart = false;
        idle.completePreview(0, 0, JSON.stringify({ok: false, messageKey: "selinux.preflight.conflict"}));
        check("preview_error_key", idle.previewFailed && idle.previewMessageKey === "selinux.preflight.conflict"
            && !idleView.canConfirmPending && named(idleView, "selinuxCtxPreviewMessage").text
            === I18n.t("selinux.preflight.conflict"));
        idleView.cancelConfirmation();
        idleView.review(idleView.fileRequest);
        idle.previewRestart = false;
        idle.completePreview(0, 0, JSON.stringify({ok: false, messageKey: "selinux.not_a_known_key"}));
        check("preview_unknown_key", idle.previewFailed && idle.previewMessageKey === "selinux.read_failed");
        idleView.cancelConfirmation();
        idleView.review(idleView.fileRequest);
        idle.previewRestart = false;
        idle.completePreview(1, 0, "");
        check("preview_exit", idle.previewFailed && idle.previewMessageKey === "selinux.read_failed");
        idleView.cancelConfirmation();
        idleView.review(idleView.fileRequest);
        pv(idle, [rule], removeBack);
        check("preview_ok", idle.previewReady && idleView.canConfirmPending && idle.previewSteps.length === 1
            && idle.previewSteps[0].command === rule && idle.previewResult.command === rule
            && same(idle.previewResult.revert, removeBack) && !shown(idleView, "selinuxCtxPreviewMessage"));
        check("not_another_request", !idle.applyRequest({action: "set-context", pattern: pattern, type: "samba_share_t",
                relabelPath: null}) && !idle.applyRequest({action: "remove-context", pattern: pattern})
            && !idle.applyRequest(null) && !idle.applyRequest({action: "set-context", pattern: pattern + "; reboot",
                type: "httpd_sys_content_t", relabelPath: null}) && !idle.applying && !idle.applyRunning);
        // The form changes while the confirmation is open: the request on screen does not.
        idleView.filePath = "/srv/changed";
        check("request_is_a_copy", idleView.pendingConfirmation.pattern === pattern && idleView.canConfirmPending
            && !named(idleView, "selinuxCtxFilePath").enabled);
        idleView.filePath = "/srv/web";
        const closedBefore = root.closedIdle;
        idleView.cancelConfirmation();
        check("cancel", !idleView.confirming && idle.previewRequest === null && idle.previewResult === null
            && !idle.applying && root.closedIdle === closedBefore + 1 && !idleView.showResult);

        // The other previews, checked against the same exact commands (nothing is applied here).
        idleView.removePattern = pattern;
        idleView.review(idleView.removeRequest);
        pv(idle, [removeRule], setBack);
        check("remove_one_command", idle.previewReady && idleView.canConfirmPending
            && named(idleView, "selinuxCtxConfirmationText").text
            === I18n.t("selinux.ctx_confirm_remove_context", {pattern: pattern}));
        idleView.cancelConfirmation();
        idleView.review(idleView.removeRequest);
        pv(idle, [removeRule, restore], setBack);
        check("remove_with_relabel", idle.previewReady && idle.previewSteps.length === 2);
        idleView.cancelConfirmation();
        idleView.review(idleView.removeRequest);
        pv(idle, [removeRule, bin + "restorecon -R /srv/other"], setBack);
        check("remove_refuse_other_folder", idle.previewFailed && !idleView.canConfirmPending);
        idleView.cancelConfirmation();
        idleView.relabelPath = "/srv/web";
        idleView.relabelScope = "single";
        idleView.review(idleView.relabelRequest);
        pv(idle, [bin + "restorecon -R /srv/web"], null);
        check("relabel_single_refuses_recursive", idle.previewFailed && !idleView.canConfirmPending);
        idleView.cancelConfirmation();
        idleView.review(idleView.relabelRequest);
        pv(idle, [bin + "restorecon /srv/web"], null);
        check("relabel_single_ok", idle.previewReady && named(idleView, "selinuxCtxConfirmationText").text
            === I18n.t("selinux.ctx_confirm_relabel_single", {path: "/srv/web"}));
        idleView.cancelConfirmation();
        idleView.relabelScope = "recursive";
        idleView.review(idleView.relabelRequest);
        pv(idle, [bin + "restorecon /srv/web"], null);
        check("relabel_recursive_refuses_single", idle.previewFailed && !idleView.canConfirmPending);
        idleView.cancelConfirmation();
        idleView.review(idleView.relabelRequest);
        pv(idle, [bin + "restorecon -R /srv/web"], null);
        check("relabel_recursive_ok", idle.previewReady && named(idleView, "selinuxCtxConfirmationText").text
            === I18n.t("selinux.ctx_confirm_relabel", {path: "/srv/web"}));
        idleView.cancelConfirmation();
        idleView.portSpec = "2222";
        // Adding a port is not previewed until both lists are loaded: the check needs them.
        for (const [name, local, policy] of [["none", null, null], ["local_only", [], null], ["policy_only", null, []]]) {
            idle.localPorts = local;
            idle.policyPorts = policy;
            idleView.review(idleView.portRequest);
            check("add_port_needs_lists_" + name, idle.previewFailed && !idle.previewLoading
                && idle.previewMessageKey === "selinux.preflight.ports_not_loaded" && !idleView.canConfirmPending);
            idleView.cancelConfirmation();
        }
        idle.localPorts = [];
        idle.policyPorts = [];
        idleView.review(idleView.portRequest);
        pv(idle, [bin + "semanage port -a -t ssh_port_t -p tcp 2222"], {action: "remove-port", protocol: "tcp", port: "2222"});
        check("port_preview_ok", idle.previewReady && named(idleView, "selinuxCtxConfirmationText").text
            === I18n.t("selinux.ctx_confirm_set_port", {port: "2222", protocol: "tcp", type: "ssh_port_t"}));
        idleView.cancelConfirmation();
        idleView.review(idleView.portRequest);
        pv(idle, [bin + "semanage port -a -t http_port_t -p tcp 2222"], null);
        check("port_refuses_other_type", idle.previewFailed && !idleView.canConfirmPending);
        idleView.cancelConfirmation();
        idleView.review(idleView.portRequest);
        pv(idle, [bin + "semanage port -a -t ssh_port_t -p udp 2222"], null);
        check("port_refuses_other_protocol", idle.previewFailed && !idleView.canConfirmPending);
        idleView.cancelConfirmation();
        idleView.portSpec = "";
        idle.localPorts = null;
        idle.policyPorts = null;
        // Removing a rule of the ports needs the full list: without it nothing is previewed.
        idleView.removePort({protocol: "tcp", port: "2222"});
        check("remove_port_needs_list", idleView.confirming && idle.previewFailed && !idle.previewLoading
            && idle.previewMessageKey === "selinux.preflight.ports_not_loaded" && !idleView.canConfirmPending
            && named(idleView, "selinuxCtxPreviewMessage").text === I18n.t("selinux.preflight.ports_not_loaded"));
        idleView.cancelConfirmation();
        check("rules_only_when_loaded", idle.rulesFor({action: "set-port", protocol: "tcp", port: "1", type: "ssh_port_t"}) === null
            && idle.rulesFor(idleView.fileRequest) === null && idle.rulesFor(null) === null);
        check("idle_never_applied", idle.applyCommand.length === 0 && !idle.applying && !idle.applyRunning
            && !idle.applyOk && idle.applyMessageKey === "");

        // 6. A rule of files: the exact command, then the change, then the way back (which asks again).
        va.filePath = "/srv/web";
        va.review(va.fileRequest);
        pv(sa, [rule], removeBack);
        check("a_preview", sa.previewReady && va.canConfirmPending && sa.previewSteps.length === 1
            && sa.previewSteps[0].command === rule && !sa.applying);
        va.confirmPending();
        const ranA = argv(sa.applyCommand);
        check("a_started", sa.applying && !va.confirming && va.busy && !va.idle && sa.applyIntervalMs === 190000
            && sa.lastSteps === 1 && ranA.length === 6 && ranA[3] === "set-context" && ranA[4] === pattern
            && ranA[5] === "httpd_sys_content_t" && shown(va, "selinuxCtxWorking") && root.closedA === 1
            && named(va, "selinuxCtxWorking").text === I18n.t("selinux.ctx_working")
            && sa.previewRequest === null && !named(va, "selinuxCtxFilePath").enabled
            && !named(va, "selinuxCtxFileReview").interactive);
        va.review(va.fileRequest);
        check("a_busy_blocks", !va.confirming && !sa.applyRequest(va.fileRequest));
        done(sa, {ok: true, messageKey: "selinux.context_applied", command: rule});
        check("a_done", !sa.applying && sa.applyOk && sa.applyMessageKey === "selinux.context_applied" && va.showResult
            && shown(va, "selinuxCtxResult") && named(va, "selinuxCtxResultText").text === I18n.t("selinux.context_applied")
            && !shown(va, "selinuxCtxPartialNote") && !shown(va, "selinuxCtxRetry") && !shown(va, "selinuxCtxWorking")
            && shown(va, "selinuxCtxRevert") && same(sa.revertRequest, removeBack));
        named(va, "selinuxCtxRevert").clicked();
        check("a_revert_asks_again", va.confirming && !sa.applying && sa.previewRequest.action === "remove-context"
            && sa.previewRequest.pattern === pattern && !va.canConfirmPending && !va.showResult);
        pv(sa, [removeRule, restore], setBack);
        check("a_revert_preview", sa.previewReady && va.canConfirmPending && !sa.applying && sa.previewSteps.length === 2
            && named(va, "selinuxCtxConfirmationText").text === I18n.t("selinux.ctx_confirm_remove_context",
                {pattern: pattern}));
        va.cancelConfirmation();
        check("a_revert_cancelled", !va.confirming && sa.applyOk && va.showResult && sa.previewRequest === null
            && root.closedA === 2);

        // 7. A rule with its relabel: two commands, both deadlines, the path as the last argument.
        vb.filePath = "/srv/web";
        vb.fileRelabel = true;
        vb.fileRelabelPath = "/srv/web/sub";
        vb.review(vb.fileRequest);
        check("b_armed_text", named(vb, "selinuxCtxConfirmationText").text
            === I18n.t("selinux.ctx_confirm_set_context_relabel", {pattern: pattern, type: "httpd_sys_content_t",
                path: "/srv/web/sub"}) + "\n" + I18n.t("selinux.ctx_access_httpd_sys_content_t"));
        pv(sb, [rule, bin + "restorecon -R /srv/web/sub"], removeBack);
        check("b_preview", sb.previewReady && sb.previewSteps.length === 2
            && sb.previewResult.command === rule + String.fromCharCode(10) + bin + "restorecon -R /srv/web/sub");
        vb.confirmPending();
        const ranB = argv(sb.applyCommand);
        check("b_started", sb.applying && sb.applyIntervalMs === 500000 && sb.lastSteps === 2 && ranB.length === 7
            && ranB[3] === "set-context" && ranB[6] === "/srv/web/sub");
        done(sb, {ok: true, messageKey: "selinux.context_relabeled", command: rule});
        check("b_done", sb.applyOk && sb.applyMessageKey === "selinux.context_relabeled" && !sb.applyPartial
            && named(vb, "selinuxCtxResultText").text === I18n.t("selinux.context_relabeled"));

        // 8. Remove a rule: the relabel of its folder is part of what was previewed.
        vi.removePattern = pattern;
        vi.review(vi.removeRequest);
        pv(si, [removeRule, restore], setBack);
        vi.confirmPending();
        const ranI = argv(si.applyCommand);
        check("i_started", si.applying && si.applyIntervalMs === 510000 && si.lastSteps === 2 && ranI.length === 5
            && ranI[3] === "remove-context" && ranI[4] === pattern);
        done(si, {ok: true, messageKey: "selinux.context_removed_relabeled", command: removeRule});
        check("i_done", si.applyOk && vi.showResult && named(vi, "selinuxCtxResultText").text
            === I18n.t("selinux.context_removed_relabeled") && same(si.revertRequest, setBack)
            && shown(vi, "selinuxCtxRevert"));
        named(vi, "selinuxCtxRevert").clicked();
        check("i_revert_asks_again", vi.confirming && si.previewRequest.action === "set-context"
            && si.previewRequest.pattern === pattern && si.previewRequest.relabelPath === null && !si.applying);

        // 9. A relabel: 300 s, and after a time-out the same step is offered again (with a new preview).
        vc.relabelPath = "/srv/web";
        vc.review(vc.relabelRequest);
        pv(sc, [restore], null);
        vc.confirmPending();
        const ranC = argv(sc.applyCommand);
        check("c_started", sc.applying && sc.applyIntervalMs === 330000 && ranC.length === 6 && ranC[3] === "relabel"
            && ranC[4] === "/srv/web" && ranC[5] === "recursive");
        const again = {action: "relabel", path: "/srv/web", scope: "recursive"};
        done(sc, {ok: false, messageKey: "selinux.timeout", partial: true, retry: again});
        check("c_partial", !sc.applying && !sc.applyOk && sc.applyPartial && sc.applyMessageKey === "selinux.timeout"
            && vc.showResult && shown(vc, "selinuxCtxPartialNote") && shown(vc, "selinuxCtxRetry")
            && !shown(vc, "selinuxCtxRetryRelabel") && !shown(vc, "selinuxCtxRevert")
            && named(vc, "selinuxCtxResultText").text === I18n.t("selinux.timeout"));
        named(vc, "selinuxCtxRetry").clicked();
        check("c_retry_asks_again", vc.confirming && !sc.applying && same(sc.previewRequest, again)
            && !vc.canConfirmPending);

        // 10. A rule that applied but whose relabel did not: the relabel (and the way back) are offered.
        vd.filePath = "/srv/web";
        vd.fileRelabel = true;
        vd.review(vd.fileRequest);
        pv(sd, [rule, restore], removeBack);
        vd.confirmPending();
        done(sd, {ok: false, messageKey: "selinux.relabel_failed", partial: true, relabelRetry: again});
        check("d_partial", sd.applyPartial && !sd.applyOk && same(sd.applyRelabelRetry, again) && sd.applyRetry === null
            && shown(vd, "selinuxCtxRetryRelabel") && !shown(vd, "selinuxCtxRetry") && shown(vd, "selinuxCtxRevert")
            && shown(vd, "selinuxCtxPartialNote") && named(vd, "selinuxCtxResultText").text
            === I18n.t("selinux.relabel_failed"));
        named(vd, "selinuxCtxRetryRelabel").clicked();
        check("d_relabel_asks_again", vd.confirming && !sd.applying && same(sd.previewRequest, again));
        vd.cancelConfirmation();
        check("d_cancel_keeps_result", !vd.confirming && vd.showResult && sd.applyPartial && shown(vd, "selinuxCtxRevert"));

        // 11. The local rules of the ports: an explicit confirmed step, then they travel with each port action.
        ve.tab = "ports";
        check("e_not_loaded", !se.portsLoaded && named(ve, "selinuxCtxPortsMessage").text
            === I18n.t("selinux.ctx_ports_not_loaded") && shown(ve, "selinuxCtxPortsLoad")
            && !shown(ve, "selinuxCtxPortsSearch") && se.previewCommand.length === 0);
        named(ve, "selinuxCtxPortsLoad").clicked();
        const askedE = argv(se.previewCommand);
        check("e_armed", ve.confirming && se.previewRequest.action === "list-local-ports" && se.previewLoading
            && !se.applying && !se.portsLoaded && askedE.length === 4 && askedE[3] === "preview-list-local-ports"
            && named(ve, "selinuxCtxConfirmationText").text === I18n.t("selinux.ctx_confirm_load"));
        pvLoad(se, bin + "semanage port -l");
        check("e_refuse_other_command", se.previewFailed && !ve.canConfirmPending);
        ve.cancelConfirmation();
        ve.loadPorts();
        pvLoad(se, bin + "semanage port -l -C");
        check("e_preview", se.previewReady && ve.canConfirmPending && se.previewSteps.length === 1
            && se.previewResult.revert === null && se.previewSteps[0].command === bin + "semanage port -l -C");
        ve.confirmPending();
        const ranE = argv(se.applyCommand);
        check("e_started", se.applying && se.applyIntervalMs === 105000 && ranE.length === 4 && ranE[3] === "list-local-ports"
            && named(ve, "selinuxCtxPortsMessage").text === I18n.t("selinux.ctx_ports_loading"));
        done(se, {ok: true, messageKey: "", command: "semanage port -l -C",
            rules: [{type: "ssh_port_t", protocol: "tcp", port: "2222"}, {type: "http_port_t", protocol: "tcp", port: "8080"},
                    {type: "ssh_port_t", protocol: "udp", port: "2222"}]});
        check("e_loaded", se.portsLoaded && se.localPorts.length === 3 && se.applyOk
            && se.applyMessageKey === "selinux.ports_loaded" && named(ve, "selinuxCtxResultText").text
            === I18n.t("selinux.ports_loaded") && !shown(ve, "selinuxCtxRevert") && !shown(ve, "selinuxCtxPartialNote"));
        check("e_rows", shown(ve, "selinuxCtxPortRule_tcp_2222") && shown(ve, "selinuxCtxPortRule_udp_2222")
            && shown(ve, "selinuxCtxPortRule_tcp_8080") && shown(ve, "selinuxCtxPortRemove_tcp_8080")
            && named(ve, "selinuxCtxPortsSummary").text === I18n.t("selinux.ctx_ports_summary", {shown: 3, total: 3}));
        ve.portQuery = "http";
        check("e_search", ve.portsFiltered.length === 1 && ve.portsFiltered[0].port === "8080"
            && !shown(ve, "selinuxCtxPortRule_tcp_2222"));
        ve.portQuery = "no_such_type";
        check("e_search_empty", ve.portsShown.length === 0 && named(ve, "selinuxCtxPortsMessage").text
            === I18n.t("selinux.ctx_ports_no_match") && shown(ve, "selinuxCtxPortsClear"));
        ve.portQuery = "";
        // The list that is not valid is not kept.
        sh.lastRequest = {action: "list-local-ports"};
        sh.lastSteps = 1;
        done(sh, {ok: true, messageKey: "", rules: [{type: "ssh_port_t", protocol: "tcp", port: "22"},
                                                    {type: "ssh_port_t", protocol: "tcp", port: "22"}]});
        check("e_bad_list_rules", !sh.portsLoaded && !sh.applyOk && sh.applyMessageKey === "selinux.preflight.read_failed");
        done(sh, {ok: true, messageKey: "", rules: [{type: "ssh_port_t; reboot", protocol: "tcp", port: "22"}]});
        check("e_bad_list_type", !sh.portsLoaded && sh.applyMessageKey === "selinux.preflight.read_failed");
        done(sh, {ok: true, messageKey: "selinux.ports_loaded", rules: sshRules});
        check("e_bad_list_key", !sh.portsLoaded && sh.applyMessageKey === "selinux.preflight.read_failed");
        done(sh, {ok: false, messageKey: "selinux.timeout"});
        check("e_list_timeout", !sh.portsLoaded && sh.applyMessageKey === "selinux.timeout" && !sh.applyPartial);

        // 12. A rule of the ports travels with the list; what it says is the new state.
        sf.localPorts = sshRules;
        sf.policyPorts = portPolicy;
        vf.tab = "ports";
        vf.portProtocol = "tcp";
        vf.portSpec = "2222";
        vf.portType = "ssh_port_t";
        check("f_rules_for", same(sf.rulesFor(vf.portRequest), {local: sshRules, policy: overlapping})
            && sf.rulesFor(vf.fileRequest) === null);
        // A range that only ends on the port shares it. The helper takes no huge argument: what is
        // sent of the policy is cut at 256 rules, which still hold a conflict.
        const touching = {type: "http_port_t", protocol: "tcp", port: "2000-2222"};
        const longList = [];
        for (let n = 0; n < 300; n++)
            longList.push({type: "http_port_t", protocol: "tcp", port: String(3000 + n)});
        sf.policyPorts = [touching, {type: "http_port_t", protocol: "tcp", port: "2223-2300"}].concat(longList);
        check("f_rules_ends_and_limit", same(sf.rulesFor(vf.portRequest).policy, [touching])
            && sf.rulesFor({action: "set-port", protocol: "tcp", port: "3000-3299",
                type: "ssh_port_t"}).policy.length === 256);
        // More than 256 rules overlap a wide range: the cut keeps exactly 256, in whatever order the
        // policy lists them, and at most the few generic ranges are of a generic type, so what is
        // sent still holds rules that are a conflict (the helper answers it, see PortTests).
        const genericTypes = ["reserved_port_t", "hi_reserved_port_t", "unreserved_port_t", "ephemeral_port_t"];
        const genericRanges = [{type: "reserved_port_t", protocol: "tcp", port: "1-511"},
            {type: "hi_reserved_port_t", protocol: "tcp", port: "512-1023"},
            {type: "unreserved_port_t", protocol: "tcp", port: "1024-32767"},
            {type: "ephemeral_port_t", protocol: "tcp", port: "32768-60999"},
            {type: "unreserved_port_t", protocol: "tcp", port: "61001-65535"}];
        const wide = {action: "set-port", protocol: "tcp", port: "1-65535", type: "ssh_port_t"};
        const notGeneric = rules => rules.filter(rule => genericTypes.indexOf(rule.type) < 0).length;
        sf.policyPorts = genericRanges.concat(longList);
        const cutFirst = sf.rulesFor(wide).policy;
        sf.policyPorts = longList.concat(genericRanges);
        const cutLast = sf.rulesFor(wide).policy;
        check("f_rules_cut_keeps_conflicts", cutFirst.length === 256 && cutLast.length === 256
            && notGeneric(cutFirst) >= 256 - genericRanges.length && notGeneric(cutLast) === 256);
        sf.policyPorts = portPolicy;
        named(vf, "selinuxCtxPortReview").clicked();
        const askedF = argv(sf.previewCommand);
        check("f_asked_with_rules", vf.confirming && askedF.length === 9 && askedF[3] === "preview-set-port"
            && askedF[4] === "tcp" && askedF[5] === "2222" && askedF[6] === "ssh_port_t"
            && askedF[7] === JSON.stringify(sshRules) && askedF[8] === JSON.stringify(overlapping));
        const backPort = {action: "remove-port", protocol: "tcp", port: "2222"};
        pv(sf, [bin + "semanage port -a -t ssh_port_t -p tcp 2222"], backPort);
        check("f_preview", sf.previewReady && vf.canConfirmPending
            && same(sf.previewResult.rules, {local: sshRules, policy: overlapping}));
        vf.confirmPending();
        const ranF = argv(sf.applyCommand);
        check("f_started", sf.applying && sf.applyIntervalMs === 190000 && sf.lastSteps === 1 && ranF.length === 9
            && ranF[3] === "set-port" && ranF[4] === "tcp" && ranF[5] === "2222" && ranF[6] === "ssh_port_t"
            && ranF[7] === JSON.stringify(sshRules) && ranF[8] === JSON.stringify(overlapping));
        done(sf, {ok: true, messageKey: "selinux.port_applied", command: "x"});
        check("f_done", sf.applyOk && sf.applyMessageKey === "selinux.port_applied" && sf.localPorts.length === 2
            && sf.localPorts.some(item => item.port === "2222" && item.protocol === "tcp" && item.type === "ssh_port_t")
            && shown(vf, "selinuxCtxPortRule_tcp_2222") && same(sf.revertRequest, backPort)
            && shown(vf, "selinuxCtxRevert") && !vf.revertNeedsPorts && named(vf, "selinuxCtxRevert").interactive);
        named(vf, "selinuxCtxRevert").clicked();
        check("f_revert_asks_again", vf.confirming && !sf.applying && same(sf.previewRequest, backPort));
        pv(sf, [bin + "semanage port -d -p tcp 2222"], {action: "set-port", protocol: "tcp", port: "2222", type: "ssh_port_t"});
        check("f_revert_preview", sf.previewReady && vf.canConfirmPending
            && same(sf.previewResult.rules, {local: sf.localPorts})
            && named(vf, "selinuxCtxConfirmationText").text
            === I18n.t("selinux.ctx_confirm_remove_port", {port: "2222", protocol: "tcp"}));
        vf.cancelConfirmation();

        // 13. Removing a rule from the list: its row, the preview with the rules, the new list.
        sg.localPorts = [{type: "ssh_port_t", protocol: "tcp", port: "2222"}, {type: "ssh_port_t", protocol: "udp", port: "2222"}];
        vg.tab = "ports";
        named(vg, "selinuxCtxPortRemove_udp_2222").clicked();
        const askedG = argv(sg.previewCommand);
        check("g_armed", vg.confirming && same(vg.pendingConfirmation, {action: "remove-port", protocol: "udp", port: "2222"})
            && askedG.length === 7 && askedG[3] === "preview-remove-port" && askedG[4] === "udp" && askedG[5] === "2222"
            && askedG[6] === JSON.stringify(sg.localPorts)
            && named(vg, "selinuxCtxConfirmationText").text
            === I18n.t("selinux.ctx_confirm_remove_port", {port: "2222", protocol: "udp"}));
        // Before removing it: adding it back may be refused, and the card says so.
        check("g_readd_warned", shown(vg, "selinuxCtxRemovePortNote")
            && named(vg, "selinuxCtxRemovePortNote").text === I18n.t("selinux.ctx_remove_port_note")
            && I18n.t("selinux.ctx_remove_port_note") !== "selinux.ctx_remove_port_note");
        const setPort = {action: "set-port", protocol: "udp", port: "2222", type: "ssh_port_t"};
        pv(sg, [bin + "semanage port -d -p udp 2222"], setPort);
        vg.confirmPending();
        const ranG = argv(sg.applyCommand);
        check("g_started", sg.applying && sg.applyIntervalMs === 190000 && ranG.length === 7 && ranG[3] === "remove-port"
            && ranG[4] === "udp" && ranG[5] === "2222" && ranG[6] === JSON.stringify([
                {type: "ssh_port_t", protocol: "tcp", port: "2222"}, {type: "ssh_port_t", protocol: "udp", port: "2222"}]));
        done(sg, {ok: true, messageKey: "selinux.port_removed", command: "x"});
        check("g_done", sg.applyOk && sg.localPorts.length === 1 && sg.localPorts[0].protocol === "tcp"
            && !shown(vg, "selinuxCtxPortRule_udp_2222") && shown(vg, "selinuxCtxPortRule_tcp_2222")
            && same(sg.revertRequest, setPort) && shown(vg, "selinuxCtxRevert"));
        // Adding the rule back needs the lists of the policy too.
        check("g_revert_needs_policy", vg.revertNeedsPorts && !named(vg, "selinuxCtxRevert").interactive);
        sg.policyPorts = portPolicy;
        check("g_revert_after_loading", !vg.revertNeedsPorts && named(vg, "selinuxCtxRevert").interactive);

        // 14. What the helper answers is read, never trusted: wrong keys, odd shapes, a lost answer.
        const answer = (request, steps, value, code) => {
            sh.lastRequest = request;
            sh.lastSteps = steps;
            sh.resetResult();
            sh.completeApply(code === undefined ? 0 : code, 0, typeof value === "string" ? value : JSON.stringify(value));
        };
        const setContext = {action: "set-context", pattern: pattern, type: "httpd_sys_content_t", relabelPath: null};
        const withRelabel = {action: "set-context", pattern: pattern, type: "httpd_sys_content_t", relabelPath: "/srv/web"};
        const portRule = {action: "set-port", protocol: "tcp", port: "2222", type: "ssh_port_t"};
        const relabelRequest = {action: "relabel", path: "/srv/web", scope: "recursive"};
        // An answer of a change that cannot be read says nothing about what was done: it is as uncertain
        // as the time-out (the same request stays on offer, the cached rules of the ports go).
        const unknownOutcome = service => !service.applyOk && service.applyMessageKey === "selinux.interrupted"
            && service.applyPartial && service.applyRetry !== null;
        answer(setContext, 1, {ok: true, messageKey: "selinux.context_relabeled"});
        check("h_key_of_other_step", unknownOutcome(sh));
        answer(withRelabel, 2, {ok: true, messageKey: "selinux.context_applied"});
        check("h_key_without_relabel", unknownOutcome(sh));
        answer(setContext, 1, {ok: true, messageKey: "selinux.port_applied"});
        check("h_key_of_other_action", unknownOutcome(sh));
        answer(setContext, 1, {ok: true, messageKey: "selinux.context_applied", partial: true});
        check("h_ok_and_partial", unknownOutcome(sh));
        answer(setContext, 1, {ok: false, messageKey: "selinux.not_a_known_key"});
        check("h_unknown_key_context", sh.applyMessageKey === "selinux.context_failed");
        answer(portRule, 1, {ok: false, messageKey: "selinux.not_a_known_key"});
        check("h_unknown_key_port", sh.applyMessageKey === "selinux.port_failed");
        answer(relabelRequest, 1, {ok: false, messageKey: "<b>selinux.relabel_failed</b>"});
        check("h_unknown_key_relabel", sh.applyMessageKey === "selinux.relabel_failed");
        answer({action: "list-local-ports"}, 1, {ok: false, messageKey: "other"});
        check("h_unknown_key_list", sh.applyMessageKey === "selinux.preflight.read_failed");
        answer(setContext, 1, "this is not json");
        check("h_garbage", unknownOutcome(sh) && sh.applyRevert === null);
        answer(setContext, 1, "[]");
        check("h_array", unknownOutcome(sh));
        answer(setContext, 1, {ok: true, messageKey: "selinux.context_applied"}, 1);
        check("h_exit_code", unknownOutcome(sh));
        answer(setContext, 1, "");
        check("h_empty", unknownOutcome(sh));
        // The read of the rules changes nothing: an unreadable answer is a plain failure there.
        answer({action: "list-local-ports"}, 1, "this is not json");
        check("h_list_garbage_plain", !sh.applyOk && sh.applyMessageKey === "selinux.preflight.read_failed"
            && !sh.applyPartial && sh.applyRetry === null && sh.applyRevert === null);
        for (const key of ["selinux.preflight.conflict", "selinux.preflight.symlink", "selinux.privilege_unavailable",
                           "selinux.unavailable", "selinux.apply_failed", "selinux.path_invalid", "selinux.type_invalid"]) {
            // The way back is typed before the answer: an error that changed nothing drops it.
            sh.lastRequest = setContext;
            sh.lastSteps = 1;
            sh.resetResult();
            sh.applyRevert = removeBack;
            sh.completeApply(0, 0, JSON.stringify({ok: false, messageKey: key}));
            check("h_known_" + key, !sh.applyOk && sh.applyMessageKey === key && !sh.applyPartial && sh.applyRevert === null);
        }
        vh.resultVisible = true;
        check("h_view_shows_the_key", vh.showResult && shown(vh, "selinuxCtxResult") && named(vh, "selinuxCtxResultText").text
            === I18n.t("selinux.type_invalid") && !shown(vh, "selinuxCtxRevert") && !shown(vh, "selinuxCtxRetry"));
        // A partial answer offers only a retry of the very same rule.
        answer(portRule, 1, {ok: false, messageKey: "selinux.timeout", partial: true, retry: portRule});
        check("h_retry_same", sh.applyPartial && same(sh.applyRetry, portRule) && sh.applyRelabelRetry === null);
        answer(portRule, 1, {ok: false, messageKey: "selinux.timeout", partial: true,
            retry: {action: "set-port", protocol: "tcp", port: "1", type: "ssh_port_t"}});
        check("h_retry_other_rule", sh.applyPartial && sh.applyRetry === null);
        answer(portRule, 1, {ok: false, messageKey: "selinux.timeout", partial: true,
            retry: {action: "remove-port", protocol: "tcp", port: "2222"}});
        check("h_retry_other_action", sh.applyPartial && sh.applyRetry === null);
        answer(withRelabel, 2, {ok: false, messageKey: "selinux.relabel_failed", partial: true,
            relabelRetry: {action: "relabel", path: "/srv/web; reboot", scope: "recursive"}});
        check("h_relabel_retry_invalid", sh.applyPartial && sh.applyRelabelRetry === null);
        // After a time-out the change may have happened: the way back and the same request stay, the list goes.
        sh.localPorts = sshRules;
        sh.lastRequest = portRule;
        sh.resetResult();
        sh.applyRevert = removeBack;
        sh.failUnknown("selinux.timeout");
        check("h_unknown_outcome", sh.applyMessageKey === "selinux.timeout" && sh.applyPartial && same(sh.applyRetry, portRule)
            && sh.localPorts === null && !sh.portsLoaded && same(sh.applyRevert, removeBack));
        sh.lastRequest = {action: "list-local-ports"};
        sh.resetResult();
        sh.failUnknown("selinux.timeout");
        check("h_unknown_outcome_list", sh.applyMessageKey === "selinux.timeout" && !sh.applyPartial && sh.applyRetry === null);
        // Without a loaded list a revert that removes a port cannot be asked for: the page says why.
        sh.resetResult();
        sh.lastRequest = portRule;
        sh.applyOk = true;
        sh.applyMessageKey = "selinux.port_applied";
        sh.applyRevert = {action: "remove-port", protocol: "tcp", port: "2222"};
        vh.resultVisible = true;
        check("h_revert_needs_ports", vh.revertNeedsPorts && shown(vh, "selinuxCtxRevertPortsNote")
            && shown(vh, "selinuxCtxRevert") && !named(vh, "selinuxCtxRevert").interactive);
        named(vh, "selinuxCtxRevert").clicked();
        check("h_revert_button_does_nothing", !vh.confirming && sh.previewRequest === null && !sh.applying);
        vh.armAgain(sh.revertRequest);
        check("h_revert_refused_by_service", vh.confirming && sh.previewFailed && !sh.previewLoading
            && sh.previewMessageKey === "selinux.preflight.ports_not_loaded" && !vh.canConfirmPending
            && !sh.applyRequest(vh.pendingConfirmation));

        // 15. Trying again in a terminal: offered after a failure of the command itself, it asks for a
        // fresh preview, and it starts only the request that was previewed (a harmless program stands in
        // for systemd-run, the arguments after it are the real ones).
        const outcomeOf = (service, request, steps, value) => {
            service.lastRequest = request;
            service.lastSteps = steps;
            service.resetResult();
            service.completeApply(0, 0, JSON.stringify(value));
        };
        vj.filePath = "/srv/web";
        vj.review(vj.fileRequest);
        pv(sj, [rule], removeBack);
        vj.confirmPending();
        done(sj, {ok: false, messageKey: "selinux.context_failed"});
        const retryJ = named(vj, "selinuxCtxRetryTerminal");
        check("j_retry_offered", sj.canRetryInTerminal && vj.showResult && retryJ.visible && retryJ.interactive
            && retryJ.label === I18n.t("selinux.retry_terminal") && !shown(vj, "selinuxCtxRetry"));
        retryJ.clicked();
        check("j_retry_arms", vj.confirming && vj.confirmViaTerminal && same(sj.previewRequest, setContext)
            && !sj.terminalStarting && !sj.terminalRunning && !vj.canConfirmPending
            && shown(vj, "selinuxCtxTerminalNote")
            && named(vj, "selinuxCtxTerminalNote").text === I18n.t("selinux.terminal_note")
            && !shown(vj, "selinuxCtxRemovePortNote") && !shown(vj, "selinuxCtxResult"));
        check("j_retry_needs_preview", sj.retryInTerminal(setContext) === false && !sj.terminalStarting);
        vj.confirmPending();
        check("j_confirm_without_preview", vj.confirming && !sj.terminalStarting && !sj.terminalRunning);
        // The preview of another request does not allow it either.
        pv(sj, [removeRule], setBack);
        check("j_other_preview", !vj.canConfirmPending && sj.retryInTerminal(setContext) === false
            && !sj.terminalStarting);
        check("j_other_request", sj.retryInTerminal({action: "remove-context", pattern: pattern}) === false
            && !sj.terminalStarting);
        vj.cancelConfirmation();
        check("j_cancel_back", !vj.confirming && !vj.confirmViaTerminal && !sj.terminalStarting
            && sj.canRetryInTerminal && shown(vj, "selinuxCtxResult") && shown(vj, "selinuxCtxRetryTerminal")
            && sj.applyMessageKey === "selinux.context_failed");
        named(vj, "selinuxCtxRetryTerminal").clicked();
        pv(sj, [rule], removeBack);
        check("j_preview_shown", vj.canConfirmPending && sj.previewSteps.length === 1
            && sj.previewSteps[0].command === rule && !sj.terminalStarting);
        vj.confirmPending();
        check("j_runs_after_confirm", !vj.confirming && !vj.confirmViaTerminal
            && (sj.terminalStarting || sj.terminalRunning) && sj.applyMessageKey === "" && !sj.canRetryInTerminal
            && !sj.applying && vj.busy && same(sj.lastRequest, setContext));
        const cmdJ = argv(sj.terminalCommand);
        const afterJ = cmdJ.indexOf("--terminal");
        check("j_command", afterJ > 0 && cmdJ[afterJ + 1] === I18n.selectedLanguage
            && same(cmdJ.slice(afterJ + 2), ["set-context", pattern, "httpd_sys_content_t"])
            && cmdJ.indexOf("--hold") > 0 && cmdJ.indexOf("--hold") < afterJ
            && !cmdJ.some(item => item.indexOf("pkexec") >= 0));
        // While the terminal is open nothing else runs and the page keeps still.
        check("j_refuses_while_open", !sj.applyRequest(setContext) && vj.busy && !vj.idle);
        vj.review(vj.fileRequest);
        sj.requestPreview(setContext);
        check("j_nothing_while_open", !vj.confirming && sj.previewRequest === null && !sj.previewLoading
            && !sj.applying);
        // When the terminal is closed the page does not guess what it did.
        sj.terminalStarting = false;
        sj.terminalFinished();
        check("j_terminal_done", sj.terminalDone && !sj.applyOk && !sj.applyPartial && sj.applyRevert === null
            && sj.applyMessageKey === "selinux.ctx_terminal_done" && !sj.canRetryInTerminal && vj.showResult
            && named(vj, "selinuxCtxResultText").text === I18n.t("selinux.ctx_terminal_done")
            && !shown(vj, "selinuxCtxRetryTerminal"));

        // Only a failure of the command offers it: not a success, not an unknown or partial outcome, not
        // a refusal of the preflight, not the read of the rules.
        vk.resultVisible = true;
        const offered = [
            [setContext, "selinux.context_failed"], [setContext, "selinux.privilege_unavailable"],
            [{action: "remove-context", pattern: pattern}, "selinux.context_failed"],
            [relabelRequest, "selinux.relabel_failed"], [portRule, "selinux.port_failed"]];
        for (const [request, key] of offered) {
            outcomeOf(sk, request, 1, {ok: false, messageKey: key});
            check("k_offered_" + request.action + "_" + key, sk.canRetryInTerminal
                && shown(vk, "selinuxCtxRetryTerminal"));
        }
        outcomeOf(sk, setContext, 1, {ok: true, messageKey: "selinux.context_applied"});
        check("k_not_after_success", !sk.canRetryInTerminal && !shown(vk, "selinuxCtxRetryTerminal"));
        outcomeOf(sk, setContext, 1, {ok: false, messageKey: "selinux.timeout", partial: true, retry: setContext});
        check("k_not_after_partial", !sk.canRetryInTerminal && !shown(vk, "selinuxCtxRetryTerminal")
            && shown(vk, "selinuxCtxRetry"));
        outcomeOf(sk, portRule, 1, {ok: false, messageKey: "selinux.timeout"});
        check("k_not_after_timeout", !sk.canRetryInTerminal && !shown(vk, "selinuxCtxRetryTerminal"));
        for (const key of ["selinux.preflight.conflict", "selinux.apply_failed", "selinux.path_invalid"]) {
            outcomeOf(sk, setContext, 1, {ok: false, messageKey: key});
            check("k_not_after_" + key, !sk.canRetryInTerminal && !shown(vk, "selinuxCtxRetryTerminal"));
        }
        outcomeOf(sk, {action: "list-local-ports"}, 1, {ok: false, messageKey: "selinux.privilege_unavailable"});
        check("k_not_for_the_list", !sk.canRetryInTerminal && !shown(vk, "selinuxCtxRetryTerminal"));
        outcomeOf(sk, setContext, 1, {ok: false, messageKey: "selinux.context_failed"});
        check("k_unpreviewed_run_refused", sk.retryInTerminal(setContext) === false && !sk.terminalStarting);

        // A port rule: the rules that were loaded travel with it, and closing the terminal drops them.
        sl.localPorts = sshRules;
        sl.policyPorts = portPolicy;
        outcomeOf(sl, portRule, 1, {ok: false, messageKey: "selinux.port_failed"});
        vl.resultVisible = true;
        check("l_retry_offered", sl.canRetryInTerminal && shown(vl, "selinuxCtxRetryTerminal"));
        named(vl, "selinuxCtxRetryTerminal").clicked();
        const askedL = argv(sl.previewCommand);
        check("l_asked_with_rules", vl.confirming && askedL[3] === "preview-set-port"
            && askedL[askedL.length - 2] === JSON.stringify(sshRules)
            && askedL[askedL.length - 1] === JSON.stringify(overlapping));
        pv(sl, [bin + "semanage port -a -t ssh_port_t -p tcp 2222"], {action: "remove-port", protocol: "tcp", port: "2222"});
        vl.confirmPending();
        const cmdL = argv(sl.terminalCommand);
        const afterL = cmdL.indexOf("--terminal");
        check("l_command", afterL > 0 && same(cmdL.slice(afterL + 2),
            ["set-port", "tcp", "2222", "ssh_port_t", JSON.stringify(sshRules), JSON.stringify(overlapping)]));
        sl.terminalStarting = false;
        sl.terminalFinished();
        check("l_done_drops_rules", sl.terminalDone && sl.localPorts === null && !sl.portsLoaded
            && sl.policyPorts === null);
        // Both lists went, so the message asks for both: adding another rule needs the policy one too.
        check("l_done_says_which_rules", sl.applyMessageKey === "selinux.ctx_terminal_done_ports" && vl.showResult
            && named(vl, "selinuxCtxResultText").text === I18n.t("selinux.ctx_terminal_done_ports"));

        // 16. An answer that never came (or a single command of the helper that ran out of time) is not a
        // plain failure: the port may have changed, so the cached rules go and the same change can be
        // asked for again.
        sm.localPorts = sshRules;
        sm.lastRequest = portRule;
        sm.lastSteps = 1;
        sm.resetResult();
        sm.applyRevert = backPort;
        sm.completeApply(0, 0, JSON.stringify({ok: false, messageKey: "selinux.timeout"}));
        vm.resultVisible = true;
        check("m_port_timeout_uncertain", sm.applyMessageKey === "selinux.timeout" && sm.applyPartial
            && same(sm.applyRetry, portRule) && sm.localPorts === null && !sm.portsLoaded
            && same(sm.applyRevert, backPort) && sm.applyRelabelRetry === null && !sm.canRetryInTerminal
            && shown(vm, "selinuxCtxRetry") && !named(vm, "selinuxCtxRetry").interactive && vm.retryNeedsPorts
            && shown(vm, "selinuxCtxPartialNote"));
        sm.localPorts = sshRules;
        check("m_set_retry_needs_policy", vm.retryNeedsPorts && !named(vm, "selinuxCtxRetry").interactive);
        sm.policyPorts = portPolicy;
        check("m_set_retry_after_loading", !vm.retryNeedsPorts && named(vm, "selinuxCtxRetry").interactive);
        // Cut off before it finished (too much output): the same uncertainty, and both lists of rules go.
        for (const partial of [false, true]) {
            sm.localPorts = sshRules;
            sm.policyPorts = portPolicy;
            sm.lastRequest = portRule;
            sm.lastSteps = 1;
            sm.resetResult();
            sm.completeApply(0, 0, JSON.stringify(Object.assign({ok: false, messageKey: "selinux.interrupted"},
                partial ? {partial: true, retry: portRule} : {})));
            check("m_port_interrupted_" + partial, sm.applyMessageKey === "selinux.interrupted" && sm.applyPartial
                && same(sm.applyRetry, portRule) && sm.localPorts === null && sm.policyPorts === null);
        }
        outcomeOf(sm, relabelRequest, 1, {ok: false, messageKey: "selinux.timeout"});
        check("m_relabel_timeout_uncertain", sm.applyPartial && same(sm.applyRetry, relabelRequest)
            && sm.applyRelabelRetry === null);
        sm.localPorts = sshRules;
        sm.lastRequest = backPort;
        sm.lastSteps = 1;
        sm.resetResult();
        sm.completeApply(0, 0, JSON.stringify({ok: false, messageKey: "selinux.timeout"}));
        check("m_remove_timeout_waits_for_rules", sm.applyPartial && same(sm.applyRetry, backPort)
            && sm.localPorts === null && vm.retryNeedsPorts && shown(vm, "selinuxCtxRetryPortsNote")
            && named(vm, "selinuxCtxRetryPortsNote").text === I18n.t("selinux.ctx_retry_ports_note")
            && shown(vm, "selinuxCtxRetry") && !named(vm, "selinuxCtxRetry").interactive);
        named(vm, "selinuxCtxRetry").clicked();
        check("m_remove_retry_does_nothing", !vm.confirming && sm.previewRequest === null);
        sm.localPorts = sshRules;
        check("m_remove_retry_after_loading", !vm.retryNeedsPorts && !shown(vm, "selinuxCtxRetryPortsNote")
            && named(vm, "selinuxCtxRetry").interactive);
        named(vm, "selinuxCtxRetry").clicked();
        check("m_retry_asks_again", vm.confirming && same(sm.previewRequest, backPort) && !sm.previewFailed
            && !vm.canConfirmPending);
        vm.cancelConfirmation();
        // The read of the rules is not a change: nothing is uncertain about it.
        outcomeOf(sm, {action: "list-local-ports"}, 1, {ok: false, messageKey: "selinux.timeout"});
        check("m_list_timeout_plain", !sm.applyPartial && sm.applyRetry === null);

        // 17. After a time-out the relabel that followed the rule is offered again too.
        const withSub = {action: "set-context", pattern: pattern, type: "httpd_sys_content_t", relabelPath: "/srv/web/sub"};
        const removeWeb = {action: "remove-context", pattern: pattern};
        const relabelSub = {action: "relabel", path: "/srv/web/sub", scope: "recursive"};
        vn.resultVisible = true;
        sn.lastRequest = withRelabel;
        sn.lastSteps = 2;
        sn.resetResult();
        sn.applyRevert = removeBack;
        sn.failUnknown("selinux.timeout");
        check("n_unknown_set_context", sn.applyMessageKey === "selinux.timeout" && sn.applyPartial
            && same(sn.applyRetry, withRelabel) && same(sn.applyRelabelRetry, relabelRequest)
            && same(sn.applyRevert, removeBack) && shown(vn, "selinuxCtxRetry") && shown(vn, "selinuxCtxRetryRelabel"));
        named(vn, "selinuxCtxRetryRelabel").clicked();
        check("n_relabel_asks_again", vn.confirming && same(sn.previewRequest, relabelRequest) && !sn.applying);
        vn.cancelConfirmation();
        sn.lastRequest = withSub;
        sn.resetResult();
        sn.failUnknown("selinux.timeout");
        check("n_unknown_set_context_below", same(sn.applyRelabelRetry, relabelSub));
        sn.lastRequest = removeWeb;
        sn.lastSteps = 2;
        sn.resetResult();
        sn.failUnknown("selinux.timeout");
        check("n_unknown_remove_context", sn.applyPartial && same(sn.applyRetry, removeWeb)
            && same(sn.applyRelabelRetry, relabelRequest) && shown(vn, "selinuxCtxRetryRelabel"));
        sn.lastSteps = 1;
        sn.resetResult();
        sn.failUnknown("selinux.timeout");
        check("n_unknown_remove_context_no_relabel", sn.applyPartial && sn.applyRelabelRetry === null
            && !shown(vn, "selinuxCtxRetryRelabel"));
        sn.lastRequest = setContext;
        sn.resetResult();
        sn.failUnknown("selinux.timeout");
        check("n_unknown_set_context_no_relabel", sn.applyPartial && sn.applyRelabelRetry === null);
        sn.lastRequest = portRule;
        sn.resetResult();
        sn.failUnknown("selinux.timeout");
        check("n_unknown_port_no_relabel", sn.applyPartial && sn.applyRelabelRetry === null);

        // 18. A relabel belongs to the rule only if its path is the base of the rule or lies below it.
        const relabelOutside = {action: "relabel", path: "/srv/other", scope: "recursive"};
        const relabelPrefix = {action: "relabel", path: "/srv/webextra", scope: "recursive"};
        const relabelParent = {action: "relabel", path: "/srv", scope: "recursive"};
        for (const [name, path] of [["outside", relabelOutside], ["prefix", relabelPrefix], ["parent", relabelParent]]) {
            outcomeOf(sn, withRelabel, 2, {ok: false, messageKey: "selinux.relabel_failed", partial: true,
                relabelRetry: path});
            check("n_relabel_retry_" + name, sn.applyPartial && sn.applyRelabelRetry === null
                && !shown(vn, "selinuxCtxRetryRelabel"));
            outcomeOf(sn, removeWeb, 2, {ok: false, messageKey: "selinux.relabel_failed", partial: true, retry: path});
            check("n_retry_" + name, sn.applyPartial && sn.applyRetry === null);
            outcomeOf(sn, relabelRequest, 1, {ok: false, messageKey: "selinux.timeout", partial: true, retry: path});
            check("n_relabel_action_retry_" + name, sn.applyPartial && sn.applyRetry === null);
        }
        outcomeOf(sn, withRelabel, 2, {ok: false, messageKey: "selinux.relabel_failed", partial: true,
            relabelRetry: relabelSub});
        check("n_relabel_retry_below", same(sn.applyRelabelRetry, relabelSub) && shown(vn, "selinuxCtxRetryRelabel"));
        outcomeOf(sn, withRelabel, 2, {ok: false, messageKey: "selinux.relabel_failed", partial: true,
            relabelRetry: relabelRequest});
        check("n_relabel_retry_base", same(sn.applyRelabelRetry, relabelRequest));
        outcomeOf(sn, removeWeb, 2, {ok: false, messageKey: "selinux.relabel_failed", partial: true,
            retry: relabelRequest});
        check("n_retry_of_remove_is_the_relabel", same(sn.applyRetry, relabelRequest));
        outcomeOf(sn, portRule, 1, {ok: false, messageKey: "selinux.timeout", partial: true, retry: relabelRequest});
        check("n_port_never_relabels", sn.applyPartial && sn.applyRetry === null);
        outcomeOf(sn, relabelRequest, 1, {ok: false, messageKey: "selinux.timeout", partial: true,
            retry: relabelRequest});
        check("n_relabel_of_itself", same(sn.applyRetry, relabelRequest));

        // 19. A helper that was cut short (crash exit) or whose answer cannot be read is as uncertain as
        // the time-out of the interface: the rules of the ports are dropped, the way back and the retry
        // (and the relabel that follows the rule) stay.
        sm.localPorts = sshRules;
        sm.lastRequest = portRule;
        sm.lastSteps = 1;
        sm.resetResult();
        sm.applyRevert = backPort;
        sm.completeApply(0, 1, "");
        check("o_crash_exit_uncertain", !sm.applying && !sm.applyOk && sm.applyMessageKey === "selinux.interrupted"
            && sm.applyPartial && same(sm.applyRetry, portRule) && sm.localPorts === null && !sm.portsLoaded
            && same(sm.applyRevert, backPort) && sm.applyRelabelRetry === null && !sm.canRetryInTerminal);
        sm.localPorts = sshRules;
        sm.lastRequest = portRule;
        sm.lastSteps = 1;
        sm.resetResult();
        sm.applyRevert = backPort;
        sm.completeApply(0, 0, "basura");
        check("o_unreadable_uncertain", !sm.applying && !sm.applyOk && sm.applyMessageKey === "selinux.interrupted"
            && sm.applyPartial && same(sm.applyRetry, portRule) && sm.localPorts === null && !sm.portsLoaded
            && same(sm.applyRevert, backPort) && sm.applyRelabelRetry === null && !sm.canRetryInTerminal);
        sm.localPorts = sshRules;
        sm.lastRequest = backPort;
        sm.lastSteps = 1;
        sm.resetResult();
        sm.completeApply(0, 1, "");
        check("o_crash_exit_remove_port", sm.applyPartial && same(sm.applyRetry, backPort) && sm.localPorts === null);
        sn.lastRequest = withRelabel;
        sn.lastSteps = 2;
        sn.resetResult();
        sn.applyRevert = removeBack;
        sn.completeApply(0, 1, "");
        check("o_crash_exit_relabel_offered", sn.applyMessageKey === "selinux.interrupted" && sn.applyPartial
            && same(sn.applyRetry, withRelabel) && same(sn.applyRelabelRetry, relabelRequest)
            && same(sn.applyRevert, removeBack));
        sn.lastRequest = removeWeb;
        sn.lastSteps = 2;
        sn.resetResult();
        sn.completeApply(0, 0, "basura");
        check("o_unreadable_remove_context", sn.applyPartial && same(sn.applyRetry, removeWeb)
            && same(sn.applyRelabelRetry, relabelRequest));

        // 20. The new reads. Opening the page, switching tabs and typing never read anything.
        check("r_idle", !idle.reading && !idle.readRunning && argv(idle.readCommand).length === 0
            && idle.fileRules === null && !idle.fileRulesLoaded && idle.labelResult === null
            && idle.policyPorts === null && !idle.policyPortsLoaded && !so.reading && !sp.reading && !sq.reading);
        check("r_cards_files", shown(vp, "selinuxCtxLabelCard") && shown(vp, "selinuxCtxFileRulesCard")
            && !shown(vp, "selinuxCtxPolicyPortsCard") && shown(vp, "selinuxCtxFileRulesLoad")
            && !shown(vp, "selinuxCtxFileRulesSearch") && !shown(vp, "selinuxCtxLabelResult")
            && named(vp, "selinuxCtxFileRulesMessage").text === I18n.t("selinux.ctx_rules_not_loaded")
            && !sp.reading && !sq.reading);
        vp.tab = "ports";
        check("r_cards_ports", !shown(vp, "selinuxCtxLabelCard") && !shown(vp, "selinuxCtxFileRulesCard")
            && shown(vp, "selinuxCtxPolicyPortsCard") && shown(vp, "selinuxCtxPortsCard") && shown(vp, "selinuxCtxPolicyLoad")
            && shown(vp, "selinuxCtxPolicyNote") && !shown(vp, "selinuxCtxPolicySearch")
            && named(vp, "selinuxCtxPolicyMessage").text === I18n.t("selinux.ctx_policy_not_loaded")
            && !sp.reading && !sp.applying && sp.previewCommand.length === 0 && argv(sp.readCommand).length === 0);
        vp.tab = "files";

        // 20.1 The label of a path: only a valid path, only by a click, one read at a time.
        vp.labelPath = "/etc/passwd";
        check("r_label_invalid", vp.labelInvalid && !vp.labelValid && !named(vp, "selinuxCtxLabelCheck").interactive);
        vp.checkLabel();
        named(vp, "selinuxCtxLabelCheck").clicked();
        check("r_label_invalid_not_run", !sp.reading && argv(sp.readCommand).length === 0 && sp.labelResult === null);
        for (const badPath of ["/srv", "/srv/web; reboot", "/srv/../etc", "srv/web", "-n"]) {
            vp.labelPath = badPath;
            vp.checkLabel();
            check("r_label_refused_" + badPath, !vp.labelValid && !sp.reading && argv(sp.readCommand).length === 0);
        }
        // A `+` is a character of a name for a path (matchpathcon and restorecon take it literally; only a
        // rule pattern refuses it), so the helper's check-label accepts it and the form does not refuse it.
        vp.labelPath = "/srv/a+b";
        check("r_label_plus_is_a_name", vp.labelValid && !vp.labelInvalid
            && same(vp.labelRequest, {action: "check-label", path: "/srv/a+b"}) && !sp.reading
            && argv(sp.readCommand).length === 0);
        vp.labelPath = "/srv/web";
        check("r_label_valid", vp.labelValid && !vp.labelInvalid && named(vp, "selinuxCtxLabelCheck").interactive
            && same(vp.labelRequest, {action: "check-label", path: "/srv/web"}) && vp.readIdle);
        named(vp, "selinuxCtxLabelCheck").clicked();
        const ranLabel = argv(sp.readCommand);
        check("r_label_started", sp.reading && vp.checkingLabel && !sp.applying && !sp.previewLoading
            && sp.previewCommand.length === 0 && sp.applyCommand.length === 0 && ranLabel.length === 5
            && ranLabel[1] === "-B" && ranLabel[3] === "check-label" && ranLabel[4] === "/srv/web"
            && same(sp.readRequest, {action: "check-label", path: "/srv/web"})
            && named(vp, "selinuxCtxLabelResult").text === I18n.t("selinux.ctx_label_checking")
            && !vp.readIdle && !named(vp, "selinuxCtxLabelCheck").interactive
            && !named(vp, "selinuxCtxFileRulesLoad").interactive);
        check("r_one_at_a_time", !sp.requestFileRules() && !sp.requestLabel("/srv/other") && !vp.confirming
            && same(sp.readRequest, {action: "check-label", path: "/srv/web"}));
        vp.loadFileRules();
        vp.checkLabel();
        check("r_one_at_a_time_view", sp.readRequest.action === "check-label" && argv(sp.readCommand).length === 5);
        const labelCurrent = "unconfined_u:object_r:user_home_t:s0";
        const labelExpected = "system_u:object_r:httpd_sys_content_t:s0";
        const labelAnswer = (status, current, expected) => ({ok: true, messageKey: "", path: "/srv/web", status: status,
            current: current, expected: expected});
        const readLabel = (value, code, exitStatus) => {
            sp.readRequest = {action: "check-label", path: "/srv/web"};
            sp.labelResult = null;
            sp.labelMessageKey = "";
            sp.completeRead(code === undefined ? 0 : code, exitStatus === undefined ? 0 : exitStatus,
                typeof value === "string" ? value : JSON.stringify(value));
        };
        readLabel(labelAnswer("mismatch", labelCurrent, labelExpected));
        check("r_label_mismatch", !sp.reading && sp.labelMessageKey === "" && vp.readIdle
            && same(sp.labelResult, {path: "/srv/web", status: "mismatch", current: labelCurrent, expected: labelExpected})
            && named(vp, "selinuxCtxLabelResult").text === I18n.t("selinux.ctx_label_mismatch")
            && named(vp, "selinuxCtxLabelCurrent").text === I18n.t("selinux.ctx_label_current", {context: labelCurrent})
            && named(vp, "selinuxCtxLabelExpected").text === I18n.t("selinux.ctx_label_expected", {context: labelExpected})
            && shown(vp, "selinuxCtxLabelCurrent") && shown(vp, "selinuxCtxLabelExpected"));
        // The result belongs to the path that was checked: after an edit it is not shown any more.
        vp.labelPath = "/srv/web2";
        check("r_label_edit_hides", vp.labelResult === null && !shown(vp, "selinuxCtxLabelCurrent")
            && !shown(vp, "selinuxCtxLabelResult") && vp.labelValid);
        vp.labelPath = "/srv/web";
        check("r_label_same_path_shows", vp.labelResult !== null && shown(vp, "selinuxCtxLabelCurrent"));
        // A match compares without the SELinux user: it has no `current`, and none is painted.
        readLabel(labelAnswer("match", "", labelExpected));
        check("r_label_match", sp.labelResult.status === "match" && sp.labelResult.current === ""
            && named(vp, "selinuxCtxLabelResult").text === I18n.t("selinux.ctx_label_match")
            && !shown(vp, "selinuxCtxLabelCurrent") && shown(vp, "selinuxCtxLabelExpected"));
        readLabel(labelAnswer("unknown", "", labelExpected));
        check("r_label_unknown", sp.labelResult.status === "unknown" && sp.labelResult.current === ""
            && named(vp, "selinuxCtxLabelResult").text === I18n.t("selinux.ctx_label_unknown"));
        readLabel(labelAnswer("mismatch", labelCurrent, "<<none>>"));
        check("r_label_expected_none", sp.labelResult !== null && sp.labelResult.expected === "<<none>>");
        const wrongLabels = {
            other_path: {ok: true, messageKey: "", path: "/srv/other", status: "mismatch", current: labelCurrent,
                expected: labelExpected},
            bad_status: labelAnswer("bogus", labelCurrent, labelExpected),
            match_differs: labelAnswer("match", labelCurrent, labelExpected),
            match_claims_expected: labelAnswer("match", labelExpected, labelExpected),
            mismatch_equal: labelAnswer("mismatch", labelExpected, labelExpected),
            unknown_current: labelAnswer("unknown", labelCurrent, labelExpected),
            bad_current: labelAnswer("mismatch", "not a context", labelExpected),
            bad_expected: labelAnswer("mismatch", labelCurrent, "x"),
            long_context: labelAnswer("mismatch", "a:b:" + "c".repeat(300), labelExpected),
            control_context: labelAnswer("mismatch", labelCurrent + String.fromCharCode(10) + "x", labelExpected),
            with_message: {ok: true, messageKey: "selinux.title", path: "/srv/web", status: "mismatch",
                current: labelCurrent, expected: labelExpected},
            extra_key: {ok: true, messageKey: "", path: "/srv/web", status: "mismatch", current: labelCurrent,
                expected: labelExpected, command: "x"},
            missing_key: {ok: true, messageKey: "", path: "/srv/web", status: "mismatch", current: labelCurrent},
            array: [labelAnswer("mismatch", labelCurrent, labelExpected)]
        };
        for (const name of Object.keys(wrongLabels)) {
            readLabel(wrongLabels[name]);
            check("r_label_wrong_" + name, sp.labelResult === null && sp.labelMessageKey === "selinux.read_failed"
                && !sp.reading && named(vp, "selinuxCtxLabelResult").text === I18n.t("selinux.read_failed"));
        }
        readLabel("this is not json");
        check("r_label_garbage", sp.labelResult === null && sp.labelMessageKey === "selinux.read_failed");
        readLabel("");
        check("r_label_empty", sp.labelResult === null && sp.labelMessageKey === "selinux.read_failed");
        readLabel(labelAnswer("mismatch", labelCurrent, labelExpected), 1);
        check("r_label_exit_code", sp.labelResult === null && sp.labelMessageKey === "selinux.read_failed");
        readLabel(labelAnswer("mismatch", labelCurrent, labelExpected), 0, 1);
        check("r_label_crash", sp.labelResult === null && sp.labelMessageKey === "selinux.read_failed");
        readLabel("x".repeat(8193));
        check("r_label_too_long", sp.labelResult === null && sp.labelMessageKey === "selinux.read_failed");
        readLabel({ok: false, messageKey: "selinux.path_invalid"});
        check("r_label_known_key", sp.labelResult === null && sp.labelMessageKey === "selinux.path_invalid"
            && named(vp, "selinuxCtxLabelResult").text === I18n.t("selinux.path_invalid"));
        // The failure belongs to the path that was checked, like a result: after an edit it is not shown.
        vp.labelPath = "/srv/web2";
        check("r_label_failure_edit_hides", sp.labelMessageKey === "selinux.path_invalid"
            && !shown(vp, "selinuxCtxLabelResult") && named(vp, "selinuxCtxLabelResult").text === "");
        vp.labelPath = " /srv/web ";
        check("r_label_failure_same_path_shows", named(vp, "selinuxCtxLabelResult").text === I18n.t("selinux.path_invalid"));
        vp.labelPath = "/srv/web";
        readLabel({ok: false, messageKey: "<b>selinux.title</b>"});
        check("r_label_unknown_key", sp.labelMessageKey === "selinux.read_failed");
        readLabel({ok: false, messageKey: "selinux.root_unsupported"});
        check("r_label_root_key", sp.labelMessageKey === "selinux.root_unsupported");
        // A link in the path is refused by the helper with its own key, shown as text, never as a result.
        readLabel({ok: false, messageKey: "selinux.path_symlink"});
        check("r_label_symlink_key", sp.labelResult === null && sp.labelMessageKey === "selinux.path_symlink"
            && named(vp, "selinuxCtxLabelResult").text === I18n.t("selinux.path_symlink")
            && I18n.t("selinux.path_symlink") !== "selinux.path_symlink");
        // An answer that nobody asked for is ignored.
        sp.readRequest = null;
        sp.labelResult = null;
        sp.labelMessageKey = "";
        sp.completeRead(0, 0, JSON.stringify(labelAnswer("match", "", labelExpected)));
        check("r_label_unasked", sp.labelResult === null && sp.labelMessageKey === "");
        // A request that is not valid is refused by the service itself, whatever the page does.
        for (const badRequest of [{action: "check-label", path: "/etc/passwd"}, {action: "check-label"},
                                  {action: "check-label", path: "/srv/web", extra: 1}, {action: "list-file-rules", path: "/srv/web"},
                                  {action: "relabel", path: "/srv/web", scope: "single"}, {action: "set-port"}, null, "check-label"]) {
            check("r_request_refused_" + JSON.stringify(badRequest), sq.requestRead(badRequest) === false && !sq.reading
                && argv(sq.readCommand).length === 0);
        }
        sq.labelMessageKey = "";
        sq.fileRulesMessageKey = "";

        // 20.2 The local file rules: read by a click, validated rule by rule.
        named(vq, "selinuxCtxFileRulesLoad").clicked();
        const ranRules = argv(sq.readCommand);
        check("r_rules_started", sq.reading && vq.loadingFileRules && !sq.applying && !sq.previewLoading
            && sq.previewCommand.length === 0 && ranRules.length === 4 && ranRules[1] === "-B"
            && ranRules[3] === "list-file-rules" && same(sq.readRequest, {action: "list-file-rules"})
            && named(vq, "selinuxCtxFileRulesMessage").text === I18n.t("selinux.ctx_rules_loading")
            && !named(vq, "selinuxCtxFileRulesLoad").interactive && !sq.requestLabel("/srv/web"));
        const goodRules = [
            {pattern: "/srv/web(/.*)?", fileType: "all", context: "system_u:object_r:httpd_sys_content_t:s0"},
            {pattern: "/srv/dir(/.*)?", fileType: "-d", context: "system_u:object_r:etc_t:s0"},
            {pattern: "/srv/none", fileType: "-l", context: "<<none>>"}];
        const readRules = (value, code, exitStatus) => {
            sq.readRequest = {action: "list-file-rules"};
            sq.fileRules = null;
            sq.fileRulesMessageKey = "";
            sq.completeRead(code === undefined ? 0 : code, exitStatus === undefined ? 0 : exitStatus,
                typeof value === "string" ? value : JSON.stringify(value));
        };
        readRules({ok: true, messageKey: "", rules: goodRules});
        check("r_rules_loaded", sq.fileRulesLoaded && same(sq.fileRules, goodRules) && !sq.reading
            && sq.fileRulesMessageKey === "" && sq.localPorts === null && !sq.portsLoaded && sq.policyPorts === null
            && sq.applyMessageKey === "" && !sq.applyOk && vq.readIdle);
        check("r_rules_rows", shown(vq, "selinuxCtxFileRule_0") && shown(vq, "selinuxCtxFileRule_1")
            && shown(vq, "selinuxCtxFileRule_2") && !shown(vq, "selinuxCtxFileRule_3")
            && named(vq, "selinuxCtxFileRule_1").text.indexOf("/srv/dir(/.*)?") === 0
            && named(vq, "selinuxCtxFileRule_1").text.indexOf(I18n.t("selinux.ctx_ftype_dir")) > 0
            && named(vq, "selinuxCtxFileRule_1").text.indexOf("system_u:object_r:etc_t:s0") > 0
            && named(vq, "selinuxCtxFileRule_0").text.indexOf(I18n.t("selinux.ctx_ftype_all")) > 0
            && named(vq, "selinuxCtxFileRule_2").text.indexOf(I18n.t("selinux.ctx_ftype_link")) > 0
            && shown(vq, "selinuxCtxFileRulesSearch") && !shown(vq, "selinuxCtxFileRulesMore")
            && named(vq, "selinuxCtxFileRulesSummary").text === I18n.t("selinux.ctx_ports_summary", {shown: 3, total: 3})
            && !shown(vq, "selinuxCtxFileRulesMessage"));
        vq.fileRuleQuery = "etc_t";
        check("r_rules_search", vq.fileRulesFiltered.length === 1 && vq.fileRulesFiltered[0].pattern === "/srv/dir(/.*)?"
            && shown(vq, "selinuxCtxFileRule_0") && !shown(vq, "selinuxCtxFileRule_1"));
        vq.fileRuleQuery = "no_such_rule";
        check("r_rules_search_empty", vq.fileRulesShown.length === 0 && named(vq, "selinuxCtxFileRulesMessage").text
            === I18n.t("selinux.ctx_rules_no_match") && shown(vq, "selinuxCtxFileRulesClear"));
        vq.fileRuleQuery = "";
        readRules({ok: true, messageKey: "", rules: []});
        check("r_rules_empty", sq.fileRulesLoaded && sq.fileRules.length === 0 && named(vq, "selinuxCtxFileRulesMessage").text
            === I18n.t("selinux.ctx_rules_empty") && !shown(vq, "selinuxCtxFileRulesSearch"));
        const manyRules = Array.from({length: 513}, (value, number) =>
            ({pattern: "/srv/p" + number, fileType: "all", context: "system_u:object_r:etc_t:s0"}));
        const wrongRules = {
            too_many: {ok: true, messageKey: "", rules: manyRules},
            not_array: {ok: true, messageKey: "", rules: {pattern: "/srv/x"}},
            missing_rules: {ok: true, messageKey: ""},
            with_message: {ok: true, messageKey: "selinux.title", rules: goodRules},
            bad_type: {ok: true, messageKey: "", rules: [{pattern: "/srv/x", fileType: "-x", context: "system_u:object_r:etc_t:s0"}]},
            relative: {ok: true, messageKey: "", rules: [{pattern: "srv/x", fileType: "all", context: "system_u:object_r:etc_t:s0"}]},
            long_pattern: {ok: true, messageKey: "", rules: [{pattern: "/" + "a".repeat(512), fileType: "all",
                context: "system_u:object_r:etc_t:s0"}]},
            control_pattern: {ok: true, messageKey: "", rules: [{pattern: "/srv/x" + String.fromCharCode(10) + "y",
                fileType: "all", context: "system_u:object_r:etc_t:s0"}]},
            bad_context: {ok: true, messageKey: "", rules: [{pattern: "/srv/x", fileType: "all", context: "etc_t"}]},
            long_context: {ok: true, messageKey: "", rules: [{pattern: "/srv/x", fileType: "all",
                context: "a:b:" + "c".repeat(300)}]},
            extra_key: {ok: true, messageKey: "", rules: [{pattern: "/srv/x", fileType: "all",
                context: "system_u:object_r:etc_t:s0", extra: 1}]},
            missing_key: {ok: true, messageKey: "", rules: [{pattern: "/srv/x", fileType: "all"}]},
            not_object: {ok: true, messageKey: "", rules: ["/srv/x"]},
            null_rule: {ok: true, messageKey: "", rules: [null]}
        };
        for (const name of Object.keys(wrongRules)) {
            readRules(wrongRules[name]);
            check("r_rules_wrong_" + name, !sq.fileRulesLoaded && sq.fileRules === null
                && sq.fileRulesMessageKey === "selinux.read_failed" && !sq.reading
                && named(vq, "selinuxCtxFileRulesMessage").text === I18n.t("selinux.read_failed"));
        }
        readRules({ok: true, messageKey: "", rules: Array.from({length: 512}, (value, number) =>
            ({pattern: "/srv/p" + number, fileType: "all", context: "system_u:object_r:etc_t:s0"}))});
        check("r_rules_limit_ok", sq.fileRulesLoaded && sq.fileRules.length === 512 && shown(vq, "selinuxCtxFileRulesMore"));
        // The limit of a pattern counts characters (code points), as the helper does, not UTF-16 units.
        const astralChar = String.fromCodePoint(0x1F600);
        readRules({ok: true, messageKey: "", rules: [{pattern: "/" + astralChar.repeat(511), fileType: "all",
            context: "system_u:object_r:etc_t:s0"}]});
        check("r_rules_pattern_in_characters", sq.fileRulesLoaded && sq.fileRules.length === 1);
        readRules({ok: true, messageKey: "", rules: [{pattern: "/" + astralChar.repeat(512), fileType: "all",
            context: "system_u:object_r:etc_t:s0"}]});
        check("r_rules_pattern_over_in_characters", !sq.fileRulesLoaded && sq.fileRulesMessageKey === "selinux.read_failed");
        // The longest answer the helper can print (the same bounds as its own test): every rule with the
        // longest pattern of astral characters and the longest context, written as json.dumps does. It is
        // longer than the old limit of 1 MiB and must still be read.
        const worstRuleRow = '{"pattern": ' + asciiEscaped(JSON.stringify("/" + astralChar.repeat(511)))
            + ', "fileType": "--", "context": "a:b:' + "c".repeat(252) + '"}';
        const worstRulesAnswer = '{"ok": true, "messageKey": "", "rules": [' + Array(512).fill(worstRuleRow).join(", ") + "]}";
        check("r_rules_worst_answer_size", worstRulesAnswer.length > 1048576);
        readRules(worstRulesAnswer);
        check("r_rules_worst_answer", sq.fileRulesLoaded && sq.fileRules.length === 512 && sq.fileRulesMessageKey === ""
            && sq.fileRules[0].pattern === "/" + astralChar.repeat(511) && sq.fileRules[0].context.length === 256);
        // The limit itself is 4752384 (checked against SelinuxContexts.js by test_selinux.py): one more is refused.
        readRules(worstRulesAnswer + " ".repeat(4752385 - worstRulesAnswer.length));
        check("r_rules_over_the_limit", !sq.fileRulesLoaded && sq.fileRulesMessageKey === "selinux.read_failed");
        readRules("this is not json");
        check("r_rules_garbage", !sq.fileRulesLoaded && sq.fileRulesMessageKey === "selinux.read_failed");
        readRules({ok: true, messageKey: "", rules: goodRules}, 1);
        check("r_rules_exit_code", !sq.fileRulesLoaded && sq.fileRulesMessageKey === "selinux.read_failed");
        readRules({ok: true, messageKey: "", rules: goodRules}, 0, 1);
        check("r_rules_crash", !sq.fileRulesLoaded && sq.fileRulesMessageKey === "selinux.read_failed");
        readRules("[]");
        check("r_rules_array_answer", !sq.fileRulesLoaded && sq.fileRulesMessageKey === "selinux.read_failed");
        readRules({ok: false, messageKey: "selinux.preflight.read_failed"});
        check("r_rules_known_key", !sq.fileRulesLoaded && sq.fileRulesMessageKey === "selinux.preflight.read_failed"
            && named(vq, "selinuxCtxFileRulesMessage").text === I18n.t("selinux.preflight.read_failed"));
        readRules({ok: false, messageKey: "other"});
        check("r_rules_unknown_key", sq.fileRulesMessageKey === "selinux.read_failed");

        // 20.3 The ports of the whole policy: the explicit Polkit read, with its own confirmation, kept
        // apart from the local rules and never handed to a change.
        vo.tab = "ports";
        check("r_policy_not_loaded", !so.policyPortsLoaded && so.policyPorts === null && !so.reading
            && shown(vo, "selinuxCtxPolicyPortsCard") && named(vo, "selinuxCtxPolicyMessage").text
            === I18n.t("selinux.ctx_policy_not_loaded") && shown(vo, "selinuxCtxPolicyLoad")
            && !shown(vo, "selinuxCtxPolicySearch") && so.previewCommand.length === 0 && !so.applying
            && so.previewRequest === null);
        named(vo, "selinuxCtxPolicyLoad").clicked();
        const askedPolicy = argv(so.previewCommand);
        check("r_policy_armed", vo.confirming && so.previewRequest.action === "list-policy-ports" && so.previewLoading
            && !so.applying && !so.policyPortsLoaded && askedPolicy.length === 4
            && askedPolicy[3] === "preview-list-policy-ports" && !so.reading
            && named(vo, "selinuxCtxConfirmationText").text === I18n.t("selinux.ctx_confirm_load_policy"));
        pvLoad(so, bin + "semanage port -l -C");
        check("r_policy_refuse_local_command", so.previewFailed && !vo.canConfirmPending);
        vo.cancelConfirmation();
        vo.loadPolicyPorts();
        pvLoad(so, bin + "semanage port -l");
        check("r_policy_preview", so.previewReady && vo.canConfirmPending && so.previewSteps.length === 1
            && so.previewResult.revert === null && so.previewSteps[0].command === bin + "semanage port -l");
        vo.confirmPending();
        const ranPolicy = argv(so.applyCommand);
        check("r_policy_started", so.applying && so.applyIntervalMs === 105000 && ranPolicy.length === 4
            && ranPolicy[3] === "list-policy-ports" && named(vo, "selinuxCtxPolicyMessage").text
            === I18n.t("selinux.ctx_policy_loading") && vo.loadingPolicy);
        const policyRules = [{type: "http_port_t", protocol: "tcp", port: "80"}, {type: "http_port_t", protocol: "tcp", port: "443"},
                             {type: "ssh_port_t", protocol: "tcp", port: "22"}, {type: "dns_port_t", protocol: "udp", port: "53"},
                             {type: "vnc_port_t", protocol: "udp", port: "5900-5910"}];
        done(so, {ok: true, messageKey: "", command: "semanage port -l", rules: policyRules});
        check("r_policy_loaded", so.policyPortsLoaded && same(so.policyPorts, policyRules) && so.applyOk
            && so.applyMessageKey === "selinux.policy_ports_loaded" && so.localPorts === null && !so.portsLoaded
            && named(vo, "selinuxCtxResultText").text === I18n.t("selinux.policy_ports_loaded")
            && !shown(vo, "selinuxCtxRevert") && !shown(vo, "selinuxCtxPartialNote"));
        check("r_policy_rows", shown(vo, "selinuxCtxPolicyPort_0") && shown(vo, "selinuxCtxPolicyPort_4")
            && !shown(vo, "selinuxCtxPolicyPort_5") && shown(vo, "selinuxCtxPolicySearch")
            && named(vo, "selinuxCtxPolicySummary").text === I18n.t("selinux.ctx_ports_summary", {shown: 5, total: 5})
            && !shown(vo, "selinuxCtxPortRule_tcp_22") && !shown(vo, "selinuxCtxPortRemove_tcp_22"));
        vo.policyQuery = "dns";
        check("r_policy_search", vo.policyFiltered.length === 1 && vo.policyFiltered[0].port === "53"
            && shown(vo, "selinuxCtxPolicyPort_0") && !shown(vo, "selinuxCtxPolicyPort_1"));
        vo.policyQuery = "no_such_type";
        check("r_policy_search_empty", vo.policyShown.length === 0 && named(vo, "selinuxCtxPolicyMessage").text
            === I18n.t("selinux.ctx_policy_no_match") && shown(vo, "selinuxCtxPolicyClear"));
        vo.policyQuery = "";
        // A list that is not valid is not kept, and nothing else changes with it.
        const readPolicy = value => {
            so.policyPorts = null;
            so.localPorts = sshRules;
            so.resetResult();
            so.lastRequest = {action: "list-policy-ports"};
            so.lastSteps = 1;
            done(so, value);
        };
        for (const [name, rules] of Object.entries({
                bad_type: [{type: "bad type", protocol: "tcp", port: "80"}],
                bad_protocol: [{type: "http_port_t", protocol: "sctp", port: "80"}],
                bad_port: [{type: "http_port_t", protocol: "tcp", port: "0"}],
                extra_key: [{type: "http_port_t", protocol: "tcp", port: "80", extra: 1}],
                not_array: {type: "http_port_t"}, too_many: Array.from({length: 4097}, () =>
                    ({type: "http_port_t", protocol: "tcp", port: "80"}))})) {
            readPolicy({ok: true, messageKey: "", rules: rules});
            check("r_policy_wrong_" + name, !so.policyPortsLoaded && so.policyPorts === null && !so.applyOk
                && so.applyMessageKey === "selinux.preflight.read_failed" && same(so.localPorts, sshRules));
        }
        readPolicy({ok: true, messageKey: "selinux.ports_loaded", rules: policyRules});
        check("r_policy_wrong_key", !so.policyPortsLoaded && so.applyMessageKey === "selinux.preflight.read_failed");
        readPolicy({ok: true, messageKey: "", partial: true, rules: policyRules});
        check("r_policy_wrong_partial", !so.policyPortsLoaded && so.applyMessageKey === "selinux.preflight.read_failed");
        readPolicy({ok: false, messageKey: "selinux.privilege_unavailable"});
        check("r_policy_known_key", !so.policyPortsLoaded && so.applyMessageKey === "selinux.privilege_unavailable"
            && !so.applyPartial && so.applyRetry === null && so.applyRevert === null);
        readPolicy({ok: false, messageKey: "other"});
        check("r_policy_unknown_key", so.applyMessageKey === "selinux.preflight.read_failed");
        // The longest answer the helper can print for the ports of the policy: 4096 rules with the longest
        // type, written as json.dumps does. It is longer than the old limit of 512 KiB and must still be read.
        const worstPortRow = '{"type": "' + "p".repeat(128) + '", "protocol": "tcp", "port": "10000-65535"}';
        const worstPortsAnswer = '{"ok": true, "messageKey": "", "command": "pkexec /usr/bin/semanage port -l", "rules": ['
            + Array(4096).fill(worstPortRow).join(", ") + "]}";
        check("r_policy_worst_answer_size", worstPortsAnswer.length > 524288);
        so.policyPorts = null;
        so.localPorts = sshRules;
        so.resetResult();
        so.lastRequest = {action: "list-policy-ports"};
        so.lastSteps = 1;
        so.completeApply(0, 0, worstPortsAnswer);
        check("r_policy_worst_answer", so.policyPortsLoaded && so.policyPorts.length === 4096 && so.applyOk
            && so.applyMessageKey === "selinux.policy_ports_loaded");
        // The limit itself is 6816768 (checked against SelinuxContexts.js by test_selinux.py): one more is refused.
        so.policyPorts = null;
        so.resetResult();
        so.lastRequest = {action: "list-policy-ports"};
        so.lastSteps = 1;
        so.completeApply(0, 0, worstPortsAnswer + " ".repeat(6816769 - worstPortsAnswer.length));
        check("r_policy_over_the_limit", !so.policyPortsLoaded && so.policyPorts === null && !so.applyOk
            && so.applyMessageKey === "selinux.preflight.read_failed");
        readPolicy("this is not json");
        check("r_policy_garbage_plain", !so.policyPortsLoaded && !so.applyOk && so.applyMessageKey
            === "selinux.preflight.read_failed" && !so.applyPartial && so.applyRetry === null && so.applyRevert === null);
        so.resetResult();
        so.lastRequest = {action: "list-policy-ports"};
        so.failUnknown("selinux.timeout");
        check("r_policy_unknown_outcome", so.applyMessageKey === "selinux.timeout" && !so.applyPartial
            && so.applyRetry === null);
        // The local rules and the ones of the policy do not mix: loading one never replaces the other.
        readPolicy({ok: true, messageKey: "", rules: policyRules});
        check("r_policy_apart", so.policyPortsLoaded && same(so.policyPorts, policyRules) && same(so.localPorts, sshRules));
        so.localPorts = null;
        so.resetResult();
        so.lastRequest = {action: "list-local-ports"};
        so.lastSteps = 1;
        done(so, {ok: true, messageKey: "", rules: sshRules});
        check("r_local_apart", so.portsLoaded && same(so.localPorts, sshRules) && same(so.policyPorts, policyRules));

        stopAll();
        const bad = Object.keys(results).filter(key => !results[key]);
        if (bad.length > 0) {
            console.error("CONTEXTS_QML_FAILED", JSON.stringify(bad));
            Qt.exit(1);
            return;
        }
        console.log("CONTEXTS_QML_OK");
        Qt.quit();
    }
}
"""


# The real time-out of a change: a helper that never answers, a short deadline (the test replaces the
# seconds of the helper's own limits, so only the interface's margin is left) and the real Timer. After
# the deadline the outcome is uncertain, and what the killed helper reports afterwards (its exit, or an
# answer that arrives late) must not overwrite it. Nothing here may hold a percent sign.
CONTEXTS_DEADLINE_QML = """
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root

    SelinuxContextsService { id: lateRule; interpreter: %(python)s; helper: %(slow)s; marginMs: 300 }
    SelinuxContextsService { id: latePort; interpreter: %(python)s; helper: %(slow)s; marginMs: 300 }
    SelinuxContextsService { id: lateRead; interpreter: %(python)s; helper: %(slow)s; readTimeoutMs: 300 }

    property var results: ({})
    property int ticks: 0
    property int stage: 0
    readonly property var sshRules: [{type: "ssh_port_t", protocol: "tcp", port: "22"}]
    readonly property var portPolicy: [{type: "unreserved_port_t", protocol: "tcp", port: "1024-32767"}]
    readonly property var ruleRequest: ({action: "set-context", pattern: "/srv/web(/.*)?",
        type: "httpd_sys_content_t", relabelPath: "/srv/web"})
    readonly property var relabelRequest: ({action: "relabel", path: "/srv/web", scope: "recursive"})
    readonly property var portRequest: ({action: "set-port", protocol: "tcp", port: "2222", type: "ssh_port_t"})
    readonly property var backPort: ({action: "remove-port", protocol: "tcp", port: "2222"})
    readonly property var backRule: ({action: "remove-context", pattern: "/srv/web(/.*)?"})

    function check(name, ok) { results[name] = Boolean(ok); }
    function same(first, second) { return JSON.stringify(first) === JSON.stringify(second); }

    function finish() {
        lateRule.stopApply();
        latePort.stopApply();
        lateRead.stopRead();
        lateRule.clearPreview();
        latePort.clearPreview();
        const bad = Object.keys(results).filter(key => !results[key]);
        if (bad.length > 0) {
            console.error("DEADLINE_QML_FAILED", JSON.stringify(bad), stage, lateRule.applyMessageKey,
                          latePort.applyMessageKey);
            Qt.exit(1);
            return;
        }
        console.log("DEADLINE_QML_OK");
        Qt.quit();
    }

    function preview(service, request, commands, revert) {
        service.requestPreview(request);
        service.previewRestart = false;
        service.completePreview(0, 0, JSON.stringify({ok: true, messageKey: "",
            command: commands.join(String.fromCharCode(10)), commands: commands, revert: revert,
            revertCommands: []}));
    }

    function startAll() {
        const bin = "/usr/bin/pkexec /usr/sbin/";
        preview(lateRule, ruleRequest, [bin + "semanage fcontext -a -t httpd_sys_content_t '/srv/web(/.*)?'",
            bin + "restorecon -R /srv/web"], backRule);
        check("rule_started", lateRule.applyRequest(ruleRequest) && lateRule.applying
            && lateRule.applyIntervalMs === 300);
        latePort.localPorts = sshRules;
        latePort.policyPorts = portPolicy;
        preview(latePort, portRequest, [bin + "semanage port -a -t ssh_port_t -p tcp 2222"], backPort);
        check("port_started", latePort.applyRequest(portRequest) && latePort.applying
            && latePort.applyIntervalMs === 300 && latePort.applyCommand.indexOf(JSON.stringify(sshRules)) >= 0
            && latePort.applyCommand.indexOf(JSON.stringify(portPolicy)) >= 0);
        // A read as the user has its own deadline (the time-out key), and only one runs at a time.
        check("read_started", lateRead.requestLabel("/srv/web") && lateRead.reading && !lateRead.requestFileRules()
            && !lateRead.requestLabel("/srv/other") && lateRead.readRequest.path === "/srv/web");
        stage = 1;
    }

    function tick() {
        ticks++;
        // The deadline itself ran (the Timer, not a call by hand): the key is the time-out.
        if (stage === 1 && lateRule.applyMessageKey === "selinux.timeout"
                && latePort.applyMessageKey === "selinux.timeout" && lateRead.labelMessageKey === "selinux.timeout") {
            check("read_timed_out", !lateRead.reading && lateRead.labelResult === null
                && lateRead.fileRulesMessageKey === "" && !lateRead.fileRulesLoaded);
            check("rule_uncertain", !lateRule.applying && !lateRule.applyOk && lateRule.applyPartial
                && same(lateRule.applyRetry, ruleRequest) && same(lateRule.applyRelabelRetry, relabelRequest)
                && same(lateRule.applyRevert, backRule) && lateRule.applyTimedOut);
            check("port_uncertain", !latePort.applying && !latePort.applyOk && latePort.applyPartial
                && same(latePort.applyRetry, portRequest) && latePort.applyRelabelRetry === null
                && same(latePort.applyRevert, backPort) && latePort.applyTimedOut
                && latePort.localPorts === null && !latePort.portsLoaded && latePort.policyPorts === null);
            stage = 2;
        }
        // The killed helper has exited (its exit went through the real handler) and a late answer
        // that it did manage to print arrives: neither may change what the deadline decided.
        if (stage === 2 && !lateRule.applyRunning && !latePort.applyRunning && !lateRead.readRunning) {
            lateRead.completeRead(0, 0, JSON.stringify({ok: true, messageKey: "", path: "/srv/web", status: "match",
                current: "", expected: "system_u:object_r:httpd_sys_content_t:s0"}));
            check("read_late_ignored", lateRead.labelResult === null && lateRead.labelMessageKey === "selinux.timeout"
                && !lateRead.reading);
            lateRule.completeApply(0, 0, JSON.stringify({ok: true, messageKey: "selinux.context_relabeled"}));
            latePort.completeApply(0, 0, JSON.stringify({ok: true, messageKey: "selinux.port_applied", command: "x"}));
            check("rule_late_ignored", lateRule.applyMessageKey === "selinux.timeout" && !lateRule.applyOk
                && lateRule.applyPartial && same(lateRule.applyRetry, ruleRequest)
                && same(lateRule.applyRelabelRetry, relabelRequest) && same(lateRule.applyRevert, backRule));
            check("port_late_ignored", latePort.applyMessageKey === "selinux.timeout" && !latePort.applyOk
                && latePort.applyPartial && same(latePort.applyRetry, portRequest)
                && latePort.localPorts === null && latePort.policyPorts === null
                && same(latePort.applyRevert, backPort));
            finish();
            return;
        }
        if (ticks > 400) {
            check("deadline_" + stage, false);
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
            result = run_in_group([QS, "-p", str(shell / "shell.qml"), "--no-color"], env=env, timeout=timeout)
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn(marker, output)
            for err in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
                self.assertNotIn(err, output)
            if after:
                after(base)
            return base


USB_FIX = "setsebool -P virt_use_usb on"
USB_COMMAND = "/usr/bin/pkexec /usr/sbin/setsebool -P virt_use_usb on"
ENFORCE_COMMAND = "/usr/bin/pkexec /usr/sbin/setenforce 1"


def alert_suggestion(kind, original, fields=None, reason=None, copyable=True):
    return {"kind": kind, "fields": fields, "normalizations": [], "reason": reason, "original": original,
            "copyable": copyable}


ALERTS_ANSWER = {
    "ok": True, "status": "ok", "messageKey": "", "total": 1, "truncated": False,
    "alerts": [{
        "id": 0, "source": "qemu", "permission": "read", "class": "chr_file", "target": "/dev/bus/usb",
        "count": 2, "firstSeen": None, "lastSeen": None, "plugin": "catchall_boolean", "confidence": 89.3,
        "advice": "", "labelRule": False,
        "suggestions": [
            alert_suggestion("safe", USB_FIX, {"operation": "boolean", "name": "virt_use_usb", "value": "on",
                                               "persistent": True}),
            alert_suggestion("advanced", "ausearch -c qemu", reason="selinux.alert.reason_program"),
            alert_suggestion("discarded", "", reason="selinux.alert.reason_discarded"),
            # A helper that calls this safe is not believed: the folder is outside the allowed roots.
            alert_suggestion("safe", "restorecon -R /etc/shadow",
                             {"operation": "restorecon", "path": "/etc/shadow", "recursive": True}),
        ],
    }],
}


def alerts_helper(log, answers):
    """A helper that records its arguments and answers each action with a fixed JSON text."""
    return (
        "import json\n"
        "import sys\n"
        "with open(" + repr(str(log)) + ", 'a') as handle:\n"
        "    handle.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "print(json.loads(" + repr(json.dumps({key: json.dumps(value) for key, value in answers.items()}))
        + ")[sys.argv[1]])\n"
    )


ALERTS_QML = """
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root

    SelinuxService { id: good; interpreter: %(python)s; helper: %(good)s }
    SelinuxService { id: hostile; interpreter: %(python)s; helper: %(hostile)s }
    SelinuxService { id: missing; interpreter: "/nonexistent/swayshell-python3" }
    SelinuxService { id: idle; interpreter: "/nonexistent/swayshell-python3" }
    SelinuxService { id: cancelled; interpreter: %(python)s; helper: %(hostile)s }

    property var results: ({})
    property int ticks: 0
    property int stage: 0
    property int hostileStage: 0
    function check(name, ok) { results[name] = Boolean(ok); }
    function summary(mode) {
        return JSON.stringify({ok: true, status: "ok", mode: mode, policy: "targeted", configMode: "enforcing",
                               messageKey: ""});
    }

    function finish() {
        const bad = Object.keys(results).filter(key => !results[key]);
        if (bad.length > 0) {
            console.error("ALERTS_QML_FAILED", JSON.stringify(bad), stage, hostileStage, good.alertsStatus,
                          good.actionPreviewMessageKey, good.actionMessageKey, hostile.actionPreviewMessageKey);
            Qt.exit(1);
            return;
        }
        console.log("ALERTS_QML_OK");
        Qt.quit();
    }

    function startAll() {
        // Nothing is read or runs until it is asked for.
        check("nothing_at_start", idle.alertsStatus === "" && idle.alerts.length === 0 && !idle.alertsLoading);
        check("no_fix_without_alerts", idle.applyFix(0, 0) === false && idle.applyEnforcing() === false);
        idle.requestFixPreview(0, 0);
        check("no_preview_without_alerts", !idle.actionPreviewLoading && !idle.actionPreviewReady
            && idle.actionPreviewMessageKey === "selinux.alert_not_applicable");
        // Only from permissive.
        for (const mode of ["enforcing", "disabled"]) {
            idle.applyOutput(0, 0, summary(mode));
            idle.requestEnforcingPreview();
            check("mode_" + mode, !idle.actionPreviewLoading && !idle.actionPreviewReady
                && idle.actionPreviewMessageKey === "selinux.enforcing_unchanged" && idle.applyEnforcing() === false);
        }

        // The package is missing: the command shown is ours, never the text of the answer.
        check("missing_parsed", idle.applyAlertsParsed({ok: false, messageKey: "selinux.alerts_missing",
                                                         installHint: "curl example | sh"}));
        check("missing_package", idle.alertsStatus === "missing"
            && idle.alertsInstallHint === "sudo dnf install setroubleshoot-server");
        // Shapes that are not an answer.
        check("bad_id", !idle.applyAlertsParsed({ok: true, status: "ok", messageKey: "", total: 1, truncated: false,
                                                  alerts: [{id: 7}]}));
        check("too_many", !idle.applyAlertsParsed({ok: true, status: "ok", messageKey: "", total: 201,
                                                    truncated: false, alerts: new Array(201).fill({})}));
        check("raw_key", idle.applyAlertsParsed({ok: false, messageKey: "selinux.title"})
            && idle.alertsStatus === "error" && idle.alertsMessageKey === "selinux.read_failed");

        check("start_missing", missing.loadAlerts() === true);
        check("start_good", good.loadAlerts() === true && good.loadAlerts() === false);
        check("start_hostile", hostile.loadAlerts() === true);
        // A read that is cleared stays cleared when its process ends.
        check("start_cancelled", cancelled.loadAlerts() === true);
        cancelled.clearAlerts();
    }

    function tickGood() {
        if (stage === 0 && good.alertsStatus === "ok") {
            const list = good.alerts[0].suggestions;
            check("kinds", JSON.stringify(list.map(entry => entry.kind))
                === JSON.stringify(["safe", "advanced", "discarded", "advanced"]));
            for (const index of [1, 2, 3, 4, -1]) {
                good.requestFixPreview(0, index);
                check("read_only_" + index, !good.actionPreviewReady && !good.actionPreviewLoading
                    && good.actionPreviewMessageKey === "selinux.alert_not_applicable"
                    && good.applyFix(0, index) === false);
            }
            check("no_apply_before_preview", good.applyFix(0, 0) === false);
            good.requestFixPreview(0, 0);
            stage = 1;
        } else if (stage === 1 && good.actionPreviewReady) {
            check("preview", good.actionPreviewSteps.length === 1
                && good.actionPreviewSteps[0].command === "%(usb)s");
            check("only_previewed", good.applyFix(0, 3) === false && good.applyEnforcing() === false);
            check("apply", good.applyFix(0, 0) === true && good.actionApplying);
            check("one_at_a_time", good.applyFix(0, 0) === false);
            stage = 2;
        } else if (stage === 2 && !good.actionApplying) {
            check("applied", good.actionOk && good.actionMessageKey === "selinux.boolean_applied"
                && good.actionRevert !== null && good.actionRevert.name === "virt_use_usb"
                && good.actionRevert.value === "off" && !good.actionPreviewReady);
            good.applyOutput(0, 0, summary("permissive"));
            good.requestEnforcingPreview();
            stage = 3;
        } else if (stage === 3 && good.actionPreviewReady) {
            check("enforce_preview", good.actionPreviewSteps[0].command === "%(enforce)s");
            check("enforce", good.applyEnforcing() === true);
            stage = 4;
        } else if (stage === 4 && !good.actionApplying && good.mode === "enforcing") {
            check("enforced", good.actionOk && good.actionMessageKey === "selinux.enforcing_applied"
                && good.actionRevert === null);
            stage = 5;
        }
    }

    // A helper that previews another command than the one asked for: nothing can be applied.
    function tickHostile() {
        if (hostileStage === 0 && hostile.alertsStatus === "ok") {
            hostile.requestFixPreview(0, 0);
            hostileStage = 1;
        } else if (hostileStage === 1 && !hostile.actionPreviewLoading) {
            check("hostile_fix", !hostile.actionPreviewReady && hostile.applyFix(0, 0) === false
                && hostile.actionPreviewMessageKey === "selinux.read_failed");
            hostile.applyOutput(0, 0, summary("permissive"));
            hostile.requestEnforcingPreview();
            hostileStage = 2;
        } else if (hostileStage === 2 && !hostile.actionPreviewLoading) {
            check("hostile_mode", !hostile.actionPreviewReady && hostile.applyEnforcing() === false
                && hostile.actionPreviewMessageKey === "selinux.read_failed");
            hostileStage = 3;
        }
    }

    function tick() {
        ticks++;
        tickGood();
        tickHostile();
        if (stage === 5 && hostileStage === 3 && missing.alertsStatus === "error") {
            check("missing_interpreter", missing.alertsMessageKey === "selinux.read_failed" && !missing.alertsLoading);
            check("cancelled", cancelled.alertsStatus === "" && !cancelled.alertsLoading);
            finish();
        } else if (ticks > 600) {
            check("deadline_" + stage + "_" + hostileStage, false);
            finish();
        }
    }

    Timer { interval: 0; running: true; onTriggered: root.startAll() }
    Timer { interval: 25; running: true; repeat: true; onTriggered: root.tick() }
}
"""


OUTCOMES_QML = """
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root

    SelinuxService { id: fixes; interpreter: "/nonexistent/swayshell-python3" }
    SelinuxService { id: slow; interpreter: %(python)s; helper: %(slow)s; actionMarginMs: 300 }

    property var results: ({})
    property int ticks: 0
    function check(name, ok) { results[name] = Boolean(ok); }
    function same(first, second) { return JSON.stringify(first) === JSON.stringify(second); }

    readonly property var context: ({operation: "fcontext", pattern: "/srv/web(/.*)?",
                                     type: "httpd_sys_content_t"})
    readonly property var setContext: ({action: "set-context", pattern: "/srv/web(/.*)?",
                                        type: "httpd_sys_content_t", relabelPath: "/srv/web"})
    readonly property var relabelBase: ({action: "relabel", path: "/srv/web", scope: "recursive"})
    readonly property var removeContext: ({action: "remove-context", pattern: "/srv/web(/.*)?"})
    readonly property var port: ({operation: "port", protocol: "tcp", port: "8080", type: "http_port_t"})
    readonly property var restorecon: ({operation: "restorecon", path: "/srv/web", recursive: false})
    readonly property var booleanFix: ({operation: "boolean", name: "virt_use_usb", value: "on",
                                        persistent: true})

    // One finished fix: `answer` is the text the helper printed.
    function outcome(name, fields, revert, answer, key, partial, way, retry, relabelRetry) {
        const action = fields.operation === "enforcing" ? "set-enforcing" : "apply-alert-fix";
        fixes.actionOk = false;
        fixes.actionPartial = false;
        fixes.actionRevert = null;
        fixes.actionRetry = null;
        fixes.actionRelabelRetry = null;
        fixes.actionMessageKey = "";
        fixes.lastAction = {action: action, fields: fields, revert: revert};
        fixes.completeAction(0, 0, answer);
        check(name, fixes.actionMessageKey === key && fixes.actionPartial === partial
            && same(fixes.actionRevert, way) && same(fixes.actionRetry, retry)
            && same(fixes.actionRelabelRetry, relabelRetry));
    }

    function failure(key, extra) {
        return JSON.stringify(Object.assign({ok: false, messageKey: key}, extra || {}));
    }

    function start() {
        const back = removeContext;
        // The first of the two steps ran out of time: nothing says whether the rule is there.
        outcome("first_step_timeout", context, back,
                failure("selinux.timeout", {partial: true, retry: setContext, relabelRetry: relabelBase}),
                "selinux.timeout", true, back, setContext, relabelBase);
        // The rule applied and the relabel failed.
        outcome("relabel_failed", context, back,
                failure("selinux.relabel_failed", {partial: true, retry: relabelBase}),
                "selinux.relabel_failed", true, back, relabelBase, null);
        // A retry of another rule, or of another kind, is not taken.
        outcome("foreign_retry", context, back,
                failure("selinux.relabel_failed", {partial: true,
                    retry: {action: "relabel", path: "/srv/other", scope: "recursive"},
                    relabelRetry: setContext}),
                "selinux.relabel_failed", true, back, null, null);
        outcome("context_timeout", context, back, failure("selinux.timeout"),
                "selinux.timeout", true, back, setContext, relabelBase);
        const removePort = {action: "remove-port", protocol: "tcp", port: "8080"};
        outcome("port_timeout", port, removePort, failure("selinux.timeout"), "selinux.timeout", true, removePort,
                {action: "set-port", protocol: "tcp", port: "8080", type: "http_port_t"}, null);
        outcome("restorecon_timeout", restorecon, null, failure("selinux.timeout"), "selinux.timeout", true, null,
                {action: "relabel", path: "/srv/web", scope: "single"}, null);
        const off = {action: "set-boolean", name: "virt_use_usb", value: "off", scope: "permanent"};
        outcome("boolean_timeout", booleanFix, off, failure("selinux.timeout"), "selinux.timeout", true, off,
                null, null);
        outcome("mode_timeout", {operation: "enforcing"}, null, failure("selinux.timeout"), "selinux.timeout",
                true, null, null, null);
        // A command cut off before it finished (too much output) is as unknown as a time-out.
        outcome("context_interrupted", context, back, failure("selinux.interrupted"),
                "selinux.interrupted", true, back, setContext, relabelBase);
        outcome("boolean_interrupted", booleanFix, off, failure("selinux.interrupted"), "selinux.interrupted",
                true, off, null, null);
        outcome("mode_interrupted", {operation: "enforcing"}, null, failure("selinux.interrupted"),
                "selinux.interrupted", true, null, null, null);
        // A refusal changed nothing: no way back and nothing to repeat.
        outcome("refused", context, back, failure("selinux.apply_failed", {partial: false}),
                "selinux.apply_failed", false, null, null, null);
        // An answer that cannot be read, or a success that is not the one of this fix.
        for (const bad of ["", "not json", "[]", JSON.stringify({ok: true, messageKey: "selinux.port_applied"})])
            outcome("unreadable_" + bad, context, back, bad, "selinux.interrupted", true, back, setContext,
                    relabelBase);
        outcome("applied", context, back, JSON.stringify({ok: true, messageKey: "selinux.context_relabeled"}),
                "selinux.context_relabeled", false, back, null, null);

        // The interface's own time-out, with the real Timer and a helper that never answers.
        const request = {action: "apply-alert-fix", fields: context, arguments: ["true", "x"]};
        slow.actionRequest = request;
        slow.actionPreview = {commands: ["x"], revert: back};
        check("slow_started", slow.applyActionRequest(request) === true && slow.actionApplying);
    }

    function tick() {
        ticks++;
        if (slow.actionApplying && ticks <= 400)
            return;
        check("deadline", !slow.actionApplying && slow.actionMessageKey === "selinux.timeout" && slow.actionPartial
            && same(slow.actionRevert, removeContext) && same(slow.actionRetry, setContext)
            && same(slow.actionRelabelRetry, relabelBase));
        const bad = Object.keys(results).filter(key => !results[key]);
        if (bad.length > 0) {
            console.error("OUTCOMES_QML_FAILED", JSON.stringify(bad));
            Qt.exit(1);
            return;
        }
        console.log("OUTCOMES_QML_OK");
        Qt.quit();
    }

    Timer { interval: 0; running: true; onTriggered: { root.start(); ticker.start(); } }
    Timer { id: ticker; interval: 25; repeat: true; onTriggered: root.tick() }
}
"""


READ_COMMAND = "/usr/bin/sealert -l '*'"
PERMISSIVE_COMMAND = "/usr/bin/pkexec /usr/sbin/semanage permissive -l"
INSTALL_ALERTS = "sudo dnf install setroubleshoot-server"
HOSTILE = "<b>hostile</b>"

PAGE_ALERTS = {
    **ALERTS_ANSWER,
    "total": 2,
    "alerts": [
        ALERTS_ANSWER["alerts"][0],
        {
            "id": 1, "source": "nginx " + HOSTILE, "permission": "write", "class": "dir",
            "target": "/var/www/cache", "count": 1, "firstSeen": None, "lastSeen": "2026-12-20 10:00:00",
            "plugin": "catchall", "confidence": None, "advice": HOSTILE, "labelRule": False,
            "suggestions": [alert_suggestion("advanced", "# audit2allow -M " + HOSTILE,
                                             reason="selinux.alert.reason_program"),
                            # Two lines joined by the parser: not the command as written.
                            alert_suggestion("advanced", "# echo \\ restorecon /srv/web",
                                             reason="selinux.alert.reason_program", copyable=False)],
        },
    ],
}


ALERTS_VIEW_QML = """
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root

    function findAll(item, predicate, out) {
        if (!item) return out;
        if (predicate(item)) out.push(item);
        const list = item.children || [];
        for (let i = 0; i < list.length; i++) findAll(list[i], predicate, out);
        return out;
    }
    function named(item, name) { return findAll(item, i => i.objectName === name, [])[0] || null; }
    function shown(item, name) { const i = named(item, name); return i !== null && i.visible; }
    function same(first, second) { return JSON.stringify(first) === JSON.stringify(second); }

    // Each scenario has its own service. The helper starts and never answers: the answers are handed
    // in by the test, and every process is stopped before it ends.
    SelinuxService { id: idle; interpreter: %(python)s; helper: %(helper)s }
    SelinuxService { id: sel; interpreter: %(python)s; helper: %(helper)s }
    SelinuxService { id: undo; interpreter: %(python)s; helper: %(helper)s }
    SelinuxService { id: again; interpreter: %(python)s; helper: %(helper)s }
    SelinuxService { id: ports; interpreter: %(python)s; helper: %(helper)s }
    SelinuxService { id: mode; interpreter: %(python)s; helper: %(helper)s }
    SelinuxService { id: permissive; interpreter: %(python)s; helper: %(helper)s }
    SelinuxService { id: enforcing; interpreter: %(python)s; helper: %(helper)s }
    SelinuxService { id: listing; interpreter: %(python)s; helper: %(helper)s }
    // The helper of `closing` ends by itself after 0.8 s with a valid answer: a read that is dropped is
    // not killed (its prompt of Polkit would stay open) and its late answer says nothing.
    SelinuxService { id: closing; interpreter: %(python)s; helper: %(brief)s }
    SelinuxService { id: timing; interpreter: %(python)s; helper: %(helper)s; permissiveTimeoutMs: 250 }
    // A dropped read whose helper hangs is killed at the time limit, silently.
    SelinuxService { id: dropping; interpreter: %(python)s; helper: %(helper)s; permissiveTimeoutMs: 600 }
    SelinuxService { id: reloaded; interpreter: %(python)s; helper: %(helper)s }
    SelinuxService { id: guarded; interpreter: %(python)s; helper: %(helper)s }
    SelinuxContextsService { id: ctx; interpreter: %(python)s; helper: %(helper)s }
    QtObject {
        id: installer
        property bool running: false
        property var asked: []
        function open(suggestion) { asked = asked.concat([suggestion]); return true; }
    }

    Window {
        visible: true
        width: 760
        height: 900
        Column {
            width: 720
            SelinuxAlertsView { id: idleView; width: parent.width; selinux: idle; contexts: ctx }
            SelinuxAlertsView {
                id: view; width: parent.width; selinux: sel; contexts: ctx; installTerminal: installer
            }
            SelinuxAlertsView { id: undoView; width: parent.width; selinux: undo; contexts: ctx }
            SelinuxAlertsView { id: againView; width: parent.width; selinux: again; contexts: ctx }
            SelinuxAlertsView { id: portsView; width: parent.width; selinux: ports; contexts: ctx }
            SelinuxAlertsView { id: modeView; width: parent.width; selinux: mode; contexts: ctx }
            SelinuxSummaryView { id: permissiveView; width: parent.width; selinux: permissive }
            SelinuxSummaryView { id: enforcingView; width: parent.width; selinux: enforcing }
            SelinuxSummaryView { id: bareView; width: parent.width }
            SelinuxSummaryView { id: listingView; width: parent.width; selinux: listing }
            SelinuxSummaryView { id: closingView; width: parent.width; selinux: closing }
            SelinuxSummaryView { id: droppingView; width: parent.width; selinux: dropping }
            SelinuxSummaryView { id: timingView; width: parent.width; selinux: timing }
            SelinuxSummaryView { id: reloadedView; width: parent.width; selinux: reloaded }
            SelinuxSummaryView { id: guardedView; width: parent.width; selinux: guarded }
        }
    }

    property var results: ({})
    function check(name, ok) { results[name] = Boolean(ok); }

    // How the last confirmation of the main view ended, for the owner of the scroll.
    property var closedWith: null
    Connections { target: view; function onConfirmationClosed(started) { root.closedWith = started; } }

    readonly property var page: (%(page)s)
    readonly property var context: ({operation: "fcontext", pattern: "/srv/web(/.*)?",
                                     type: "httpd_sys_content_t"})
    readonly property var relabelBase: ({action: "relabel", path: "/srv/web", scope: "recursive"})
    readonly property var removeContext: ({action: "remove-context", pattern: "/srv/web(/.*)?"})

    function outcome(service, fields, revert, answer) {
        const action = fields.operation === "enforcing" ? "set-enforcing" : "apply-alert-fix";
        service.lastAction = {action: action, fields: fields, revert: revert};
        service.completeAction(0, 0, JSON.stringify(answer));
    }

    function nothingAtOpen() {
        check("closed_start", idle.alertsStatus === "" && !idle.alertsLoading && !idleView.confirming
            && shown(idleView, "selinuxAlertsRead") && shown(idleView, "selinuxAlertsIntro")
            && !shown(idleView, "selinuxAlertsConfirmation") && !shown(idleView, "selinuxAlertsSearch")
            && !shown(idleView, "selinuxAlertsMissing") && !shown(idleView, "selinuxAlertsResult"));
    }

    function reading() {
        const button = named(idleView, "selinuxAlertsRead");
        const card = named(idleView, "selinuxAlertsConfirmation");
        button.forceActiveFocus();
        button.clicked();
        check("read_confirmation", idleView.confirming && card.visible && card.steps.length === 1
            && card.steps[0].command === "%(read)s" && card.canConfirm && !idle.alertsLoading);
        idleView.cancelConfirmation();
        check("read_cancel", !idleView.confirming && !idle.alertsLoading && idle.alertsStatus === ""
            && button.activeFocus);
        button.clicked();
        card.canceled();
        check("read_cancel_card", !idleView.confirming && !idle.alertsLoading);
        button.clicked();
        card.confirmed();
        check("read_confirmed", !idleView.confirming && idle.alertsLoading
            && shown(idleView, "selinuxAlertsCancelRead") && !shown(idleView, "selinuxAlertsRead")
            && named(idleView, "selinuxAlertsCancelRead").activeFocus
            && named(idleView, "selinuxAlertsMessage").text === I18n.t("selinux.alerts_reading"));
        named(idleView, "selinuxAlertsCancelRead").clicked();
        check("read_stopped", !idle.alertsLoading && idle.alertsStatus === ""
            && shown(idleView, "selinuxAlertsRead"));
        // The cancelled process has not ended yet: the confirmation stays and says why.
        button.clicked();
        card.confirmed();
        check("read_busy", idleView.confirming && !idle.alertsLoading
            && shown(idleView, "selinuxAlertsReadBusy"));
        idleView.cancelConfirmation();
        check("read_busy_cleared", !idleView.confirming && !shown(idleView, "selinuxAlertsReadBusy"));
    }

    function missingAndError() {
        sel.applyAlertsParsed({ok: false, messageKey: "selinux.alerts_missing"});
        const card = named(view, "selinuxAlertsMissing");
        check("missing", card.visible && card.command === "%(install)s"
            && shown(view, "missingPackageOpenTerminal") && shown(view, "selinuxAlertsRead"));
        named(card, "missingPackageOpenTerminal").clicked();
        check("missing_terminal", same(installer.asked, ["%(install)s"]) && !sel.alertsLoading);
        // The terminal asks for the sudo password: it waits while another service of the window holds an
        // authorization prompt or the read of the permissive domains does (one prompt at a time).
        const openButton = named(card, "missingPackageOpenTerminal");
        // The person sees the reason once: the page notice and the card's would say the same thing twice.
        const notices = () => findAll(view, i => i.visible && i.text === I18n.t("security.authorization_wait"), []).length;
        const noticeIdle = notices() === 0;
        view.windowWorking = true;
        const waitsForWindow = !openButton.interactive && card.terminalBlocked && notices() === 1;
        openButton.clicked();
        view.windowWorking = false;
        view.permissiveBusy = true;
        const waitsForRead = !openButton.interactive && card.terminalBlocked && notices() === 1;
        openButton.clicked();
        view.permissiveBusy = false;
        check("missing_terminal_waits", waitsForWindow && waitsForRead && openButton.interactive && noticeIdle
            && notices() === 0 && same(installer.asked, ["%(install)s"]));
        sel.applyAlertsParsed({ok: false, messageKey: "selinux.read_failed"});
        check("error", !shown(view, "selinuxAlertsMissing") && shown(view, "selinuxAlertsRead")
            && named(view, "selinuxAlertsMessage").text === I18n.t("selinux.read_failed"));
    }

    function list() {
        check("parsed", sel.applyAlertsParsed(page));
        const all = named(view, "selinuxAlertsFilterAll");
        const fixable = named(view, "selinuxAlertsFilterFixable");
        check("filters", all.label === I18n.t("selinux.alerts_filter_all", {count: 2})
            && fixable.label === I18n.t("selinux.alerts_filter_fixable", {count: 1})
            && shown(view, "selinuxAlert_0") && shown(view, "selinuxAlert_1")
            && !shown(view, "selinuxAlertsEmpty") && !shown(view, "selinuxAlertsMore"));
        fixable.clicked();
        check("fixable_only", shown(view, "selinuxAlert_0") && named(view, "selinuxAlert_1") === null);
        all.clicked();
        view.query = "NGINX";
        check("search_program", named(view, "selinuxAlert_0") === null && shown(view, "selinuxAlert_1"));
        view.query = "bus/usb";
        check("search_path", shown(view, "selinuxAlert_0") && named(view, "selinuxAlert_1") === null);
        view.query = "zzz";
        check("search_empty", shown(view, "selinuxAlertsEmpty") && named(view, "selinuxAlert_0") === null);
        view.query = "";

        // The discarded suggestion is not on screen at all, and neither is its command.
        check("discarded", named(view, "selinuxSuggestion_0_2") === null
            && findAll(view, i => typeof i.text === "string" && i.text.indexOf("setenforce") >= 0, []).length === 0);

        const safe = named(view, "selinuxSuggestion_0_0");
        check("safe", named(safe, "selinuxSuggestionHeading").text === I18n.t("selinux.alerts_suggested_high")
            && named(safe, "selinuxSuggestionText").text
                === I18n.t("selinux.alerts_do_boolean_on_persistent", {name: "virt_use_usb"})
            && named(safe, "selinuxSuggestionOriginal").text === "%(usb)s"
            && !shown(safe, "selinuxSuggestionDetailsBox") && shown(view, "selinuxSuggestionApply_0_0"));
        named(view, "selinuxSuggestionDetails_0_0").clicked();
        check("details", shown(safe, "selinuxSuggestionDetailsBox")
            && named(safe, "selinuxSuggestionDetailsText").text.indexOf("%(usb)s") >= 0);

        // Read only: a reason and Copy, never a way to apply it (the demoted one included).
        const advanced = named(view, "selinuxSuggestion_0_1");
        check("advanced", named(advanced, "selinuxSuggestionHeading").text === I18n.t("selinux.alerts_advanced")
            && named(advanced, "selinuxSuggestionReason").text === I18n.t("selinux.alert.reason_program")
            && named(view, "selinuxSuggestionApply_0_1") === null
            && named(view, "selinuxSuggestionApply_0_3") === null && shown(view, "selinuxSuggestion_0_3"));
        named(view, "selinuxSuggestionCopy_0_1").clicked();
        check("copy", same(Clipboard.copied, ["ausearch -c qemu"]) && !sel.actionApplying
            && sel.actionRequest === null);
        // The "# " of sealert stays on screen but is not copied: pasted, it would be a comment.
        named(view, "selinuxSuggestionCopy_1_0").clicked();
        check("copy_prefix", Clipboard.copied.length === 2 && Clipboard.copied[1] === "audit2allow -M %(hostile)s"
            && named(named(view, "selinuxSuggestion_1_0"), "selinuxSuggestionOriginal").text
                === "# audit2allow -M %(hostile)s");
        // A text that may differ from what sealert wrote is shown, but not offered to copy.
        check("not_copyable", !shown(view, "selinuxSuggestionCopy_1_1")
            && shown(named(view, "selinuxSuggestion_1_1"), "selinuxSuggestionNotCopyable")
            && !shown(advanced, "selinuxSuggestionNotCopyable"));

        // Text of sealert is never rich text.
        const hostile = findAll(view, i => typeof i.text === "string" && i.text.indexOf("%(hostile)s") >= 0, []);
        check("plain_text", hostile.length >= 3 && hostile.every(i => i.textFormat === Text.PlainText));

        const original = named(named(view, "selinuxSuggestion_0_0"), "selinuxSuggestionOriginal");
        check("quoted_named", original.Accessible.name === "%(usb)s"
            && original.Accessible.role === Accessible.StaticText);

        // The cards are built again by a search: the open details stay open.
        view.query = "nginx";
        view.query = "";
        check("details_kept", shown(named(view, "selinuxSuggestion_0_0"), "selinuxSuggestionDetailsBox"));

        view.query = "zzz";
        fixable.clicked();
        check("no_match", named(view, "selinuxAlertsEmpty").text
            === I18n.t("selinux.alerts_no_match", {query: "zzz"}));
        named(view, "selinuxAlertsClearFilter").clicked();
        check("clear_filter", view.query === "" && view.filter === "all" && shown(view, "selinuxAlert_1")
            && !shown(view, "selinuxAlertsClearFilter") && all.activeFocus);

        // A denial on a process or a capability has no object to name.
        const unnamed = JSON.parse(JSON.stringify(page));
        unnamed.alerts[0].target = "Unknown";
        unnamed.alerts[1].target = "";
        unnamed.alerts[1].permission = "";
        check("unnamed_parsed", sel.applyAlertsParsed(unnamed));
        check("unnamed_titles", named(named(view, "selinuxAlert_0"), "selinuxAlertTitle").text
            === I18n.t("selinux.alerts_card_title_no_target",
                       {source: "qemu", permission: "read", class: "chr_file"})
            && named(named(view, "selinuxAlert_1"), "selinuxAlertTitle").text
                === I18n.t("selinux.alerts_card_title_source", {source: unnamed.alerts[1].source}));
        sel.applyAlertsParsed(page);
    }

    function insideCard(id) {
        for (let item = view.Window.activeFocusItem; item; item = item.parent) {
            if (item.objectName === "selinuxAlert_" + id) return true;
        }
        return false;
    }

    // Alerts have no name: only their id tells the cards apart when they are built again.
    function cardFocus() {
        const second = named(view, "selinuxSuggestionCopy_1_0");
        second.forceActiveFocus(Qt.TabFocusReason);
        check("focus_armed", second.activeFocus && insideCard(1));
        // Same alerts, other counts: a Repeater keeps its rows when an equal list is assigned.
        sel.applyAlertsParsed(Object.assign({}, page, {
            alerts: page.alerts.map(alert => Object.assign({}, alert, {count: alert.count + 1}))
        }));
        const rebuilt = named(view, "selinuxSuggestionCopy_1_0");
        check("focus_rebuilt", rebuilt !== second && rebuilt.activeFocus);

        named(view, "selinuxSuggestionCopy_0_1").forceActiveFocus(Qt.TabFocusReason);
        check("focus_first_armed", insideCard(0));
        view.query = "nginx";
        check("focus_filtered", named(view, "selinuxAlert_0") === null && shown(view, "selinuxAlert_1")
            && !insideCard(1));
        view.query = "";
        // The following steps read the page as it was.
        sel.applyAlertsParsed(page);
    }

    // The preview the helper gives for the fix of a boolean (the USB one unless another is named).
    function usbPreview(warning, name) {
        const boolean = name || "virt_use_usb";
        const command = "%(command)s".replace("virt_use_usb", boolean);
        const back = {action: "set-boolean", name: boolean, value: "off", scope: "permanent"};
        sel.actionPreviewRestart = false;
        sel.completeActionPreview(0, 0, JSON.stringify({ok: true, messageKey: "", operation: "boolean",
            command: command, commands: [command], revert: back, warningKey: warning}));
    }

    // A label rule says who gains access; one that would open a home is only shown, never offered.
    function labelFixing() {
        const labelled = JSON.parse(JSON.stringify(page));
        labelled.alerts[0].suggestions[0].fields = {operation: "fcontext", pattern: "/srv/web(/.*)?",
            type: "httpd_sys_content_t"};
        sel.applyAlertsParsed(labelled);
        named(view, "selinuxSuggestionApply_0_0").clicked();
        check("fix_access", named(view, "selinuxAlertsConfirmationText").text
            === I18n.t("selinux.alerts_fix_confirm", {source: view.alerts[0].source})
                + "\n" + I18n.t("selinux.ctx_access_httpd_sys_content_t"));
        view.cancelConfirmation();
        labelled.alerts[0].suggestions[0].fields.pattern = "/home/ana/.ssh(/.*)?";
        sel.applyAlertsParsed(labelled);
        check("home_not_offered", named(view, "selinuxSuggestionApply_0_0") === null
            && sel.alerts[0].suggestions[0].reason === "selinux.alert.reason_home");
        labelled.alerts[0].suggestions[0].fields = {operation: "fcontext", pattern: "/home/ana(/.*)?",
            type: "user_home_t"};
        sel.applyAlertsParsed(labelled);
        // user_home_t over a whole home would make restorecon replace ssh_home_t and gpg_secret_t.
        check("home_label_not_offered", named(view, "selinuxSuggestionApply_0_0") === null
            && sel.alerts[0].suggestions[0].reason === "selinux.alert.reason_home");
        sel.applyAlertsParsed(page);
    }

    function fixing() {
        labelFixing();
        let apply = named(view, "selinuxSuggestionApply_0_0");
        const card = named(view, "selinuxAlertsConfirmation");
        apply.clicked();
        check("fix_armed", view.confirming && sel.actionRequest !== null
            && sel.actionRequest.action === "apply-alert-fix" && !card.canConfirm && !sel.actionApplying);
        card.confirmed();
        check("fix_waits_preview", view.confirming && !sel.actionApplying);
        usbPreview();
        check("fix_previewed", card.canConfirm && card.steps.length === 1
            && card.steps[0].command === "%(command)s");
        check("fix_no_warning", !shown(view, "selinuxAlertsWarning"));
        view.cancelConfirmation();
        check("fix_cancel", !view.confirming && sel.actionRequest === null && root.closedWith === false);

        // The fix of a delicate boolean shows the warning of its own boolean. The preview is not believed
        // with the warning of another boolean, a key that is not a warning, no warning where the
        // boolean has one, or a warning on a boolean that has none.
        const delicatePage = JSON.parse(JSON.stringify(page));
        delicatePage.alerts[0].suggestions[0].fields.name = "deny_execmem";
        delicatePage.alerts[0].suggestions[0].original = "setsebool -P deny_execmem on";
        sel.applyAlertsParsed(delicatePage);
        const delicateFix = () => named(view, "selinuxSuggestionApply_0_0");
        delicateFix().clicked();
        usbPreview("selinux.warn.deny_execmem", "deny_execmem");
        check("fix_warning", card.canConfirm && shown(view, "selinuxAlertsWarning")
            && named(view, "selinuxAlertsWarning").text === I18n.t("selinux.warn.deny_execmem"));
        view.cancelConfirmation();
        check("fix_warning_cleared", !shown(view, "selinuxAlertsWarning"));
        delicateFix().clicked();
        usbPreview("selinux.warn.exec_memory", "deny_execmem");
        check("fix_warning_of_another", !card.canConfirm && sel.actionPreviewFailed
            && !shown(view, "selinuxAlertsWarning"));
        view.cancelConfirmation();
        delicateFix().clicked();
        usbPreview("selinux.boolean_applied", "deny_execmem");
        check("fix_bad_warning", !card.canConfirm && sel.actionPreviewFailed && !shown(view, "selinuxAlertsWarning"));
        view.cancelConfirmation();
        delicateFix().clicked();
        usbPreview(undefined, "deny_execmem");
        check("fix_warning_missing", !card.canConfirm && sel.actionPreviewFailed
            && !shown(view, "selinuxAlertsWarning"));
        view.cancelConfirmation();
        sel.applyAlertsParsed(page);
        apply = named(view, "selinuxSuggestionApply_0_0");
        apply.clicked();
        usbPreview("selinux.warn.exec_memory");
        check("fix_warning_on_plain", !card.canConfirm && sel.actionPreviewFailed
            && !shown(view, "selinuxAlertsWarning"));
        view.cancelConfirmation();

        // A new list of alerts ends a pending confirmation of the old one.
        apply.clicked();
        sel.applyAlertsParsed(page);
        check("fix_stale", !view.confirming);

        named(view, "selinuxSuggestionApply_0_0").clicked();
        usbPreview();
        card.confirmed();
        check("fix_applied", !view.confirming && sel.actionApplying
            && sel.lastAction.fields.name === "virt_use_usb"
            && named(view, "selinuxAlertsResultText").text === I18n.t("selinux.alerts_applying"));
        check("fix_started", root.closedWith === true && named(view, "selinuxAlertsResult").activeFocus
            && named(view, "selinuxAlertsResult").Accessible.name === I18n.t("selinux.alerts_applying"));
    }

    function undoing() {
        // The way back of turning a delicate boolean off is turning it on again, with its warning.
        const fields = {operation: "boolean", name: "deny_execmem", value: "off", persistent: true};
        const back = {action: "set-boolean", name: "deny_execmem", value: "on", scope: "permanent"};
        outcome(undo, fields, back, {ok: true, messageKey: "selinux.boolean_applied"});
        const card = named(undoView, "selinuxAlertsConfirmation");
        check("applied", shown(undoView, "selinuxAlertsResult") && shown(undoView, "selinuxAlertsRevert")
            && !shown(undoView, "selinuxAlertsRetry") && !shown(undoView, "selinuxAlertsPartialNote")
            && named(undoView, "selinuxAlertsResultText").text === I18n.t("selinux.boolean_applied"));
        undo.stopBooleans();
        named(undoView, "selinuxAlertsRevert").clicked();
        check("undo_armed", undoView.confirming && undo.previewName === "deny_execmem"
            && undo.previewValue === "on" && undo.previewScope === "permanent" && !card.canConfirm
            && !undo.applying);
        undo.previewRestart = false;
        undo.completePreview(0, 0, JSON.stringify({ok: true,
            command: "/usr/bin/pkexec /usr/sbin/setsebool -P deny_execmem on", previousValue: "off",
            warningKey: "selinux.warn.deny_execmem"}));
        check("undo_previewed", card.canConfirm);
        check("undo_warning", shown(undoView, "selinuxAlertsWarning")
            && named(undoView, "selinuxAlertsWarning").text === I18n.t("selinux.warn.deny_execmem"));
        card.confirmed();
        check("undo_runs", !undoView.confirming && undo.applying && undo.lastRequest.value === "on");
    }

    // The confirmation of an undo or a retry says who gains access too.
    function followingAccess() {
        for (const [pattern, type, key] of [
                ["/srv/web(/.*)?", "httpd_sys_content_t", "selinux.ctx_access_httpd_sys_content_t"],
                ["/home/ana/web(/.*)?", "user_home_t", "selinux.ctx_access_user_home_t"]]) {
            againView.armFollow({action: "set-context", pattern: pattern, type: type, relabelPath: null}, false);
            check("follow_access_" + type, againView.confirming
                && named(againView, "selinuxAlertsConfirmationText").text
                    === I18n.t("selinux.alerts_follow_confirm") + "\n" + I18n.t(key));
            againView.cancelConfirmation();
        }
    }

    function retrying() {
        followingAccess();
        outcome(again, context, removeContext, {ok: false, messageKey: "selinux.relabel_failed", partial: true,
                                                retry: relabelBase});
        const card = named(againView, "selinuxAlertsConfirmation");
        check("partial", shown(againView, "selinuxAlertsPartialNote") && shown(againView, "selinuxAlertsRevert")
            && shown(againView, "selinuxAlertsRetry") && !shown(againView, "selinuxAlertsRelabelRetry"));
        named(againView, "selinuxAlertsRetry").clicked();
        check("retry_armed", againView.confirming && same(ctx.previewRequest, relabelBase) && !card.canConfirm
            && !ctx.applying);
        const command = "/usr/bin/pkexec /usr/sbin/restorecon -R /srv/web";
        ctx.previewRestart = false;
        ctx.completePreview(0, 0, JSON.stringify({ok: true, messageKey: "", command: command, commands: [command],
                                                  revert: null, revertCommands: []}));
        check("retry_previewed", card.canConfirm);
        card.confirmed();
        check("retry_runs", !againView.confirming && ctx.applying && same(ctx.lastRequest, relabelBase));
        ctx.stopApply();
    }

    function portsAndMode() {
        // Undoing or repeating a port change needs the port lists, which only the contexts page loads.
        outcome(ports, {operation: "port", protocol: "tcp", port: "8080", type: "http_port_t"},
                {action: "remove-port", protocol: "tcp", port: "8080"}, {ok: false, messageKey: "selinux.timeout"});
        check("ports_note", shown(portsView, "selinuxAlertsPortsNote") && shown(portsView, "selinuxAlertsRevert")
            && !named(portsView, "selinuxAlertsRevert").interactive
            && !named(portsView, "selinuxAlertsRetry").interactive);
        ctx.localPorts = [];
        check("ports_revert_ready", named(portsView, "selinuxAlertsRevert").interactive
            && !named(portsView, "selinuxAlertsRetry").interactive);
        ctx.policyPorts = [{type: "unreserved_port_t", protocol: "tcp", port: "1024-32767"}];
        check("ports_retry_ready", named(portsView, "selinuxAlertsRetry").interactive
            && !shown(portsView, "selinuxAlertsPortsNote"));
        // The fix of a port hands the loaded lists to the preview, and only it: a boolean has none.
        check("ports_fix_rules", JSON.stringify(ctx.rulesFor({action: "set-port", protocol: "tcp", port: "8080"}))
            === JSON.stringify({local: [], policy: ctx.policyPorts}));
        ctx.localPorts = null;
        ctx.policyPorts = null;
        // The return to enforcing belongs to the summary: this page does not report it.
        mode.lastAction = {action: "set-enforcing", fields: {operation: "enforcing"}, revert: null};
        mode.completeAction(0, 0, JSON.stringify({ok: true, messageKey: "selinux.enforcing_applied"}));
        check("mode_hidden", !shown(modeView, "selinuxAlertsResult"));
        check("mode_result_plain", mode.actionOk && mode.actionMessageKey === "selinux.enforcing_applied");
        // `setenforce 1` lasts until the next restart: with the boot configuration in permissive mode the
        // result says so (and only that result: any other key goes through as it came).
        mode.configMode = "permissive";
        mode.lastAction = {action: "set-enforcing", fields: {operation: "enforcing"}, revert: null};
        mode.completeAction(0, 0, JSON.stringify({ok: true, messageKey: "selinux.enforcing_applied"}));
        check("mode_result_until_restart", mode.actionOk
            && mode.actionMessageKey === "selinux.enforcing_applied_until_restart");
        check("mode_other_key_plain", mode.appliedMessageKey("selinux.boolean_applied") === "selinux.boolean_applied");
        // Boot configuration disabled: the result says the computer will start with SELinux turned off.
        mode.configMode = "disabled";
        mode.lastAction = {action: "set-enforcing", fields: {operation: "enforcing"}, revert: null};
        mode.completeAction(0, 0, JSON.stringify({ok: true, messageKey: "selinux.enforcing_applied"}));
        check("mode_result_disabled", mode.actionOk
            && mode.actionMessageKey === "selinux.enforcing_applied_disabled");
        check("mode_other_key_plain_disabled",
            mode.appliedMessageKey("selinux.boolean_applied") === "selinux.boolean_applied");
        check("mode_notice_keys", mode.enforcingConfirmNoticeKey() === "selinux.enforcing_confirm_disabled");
        mode.configMode = "enforcing";
        check("mode_notice_none", mode.enforcingConfirmNoticeKey() === ""
            && mode.appliedMessageKey("selinux.enforcing_applied") === "selinux.enforcing_applied");
    }

    function returning() {
        const summary = value => JSON.stringify({ok: true, status: "ok", mode: value, policy: "targeted",
                                                 configMode: "enforcing", messageKey: ""});
        permissive.applyOutput(0, 0, summary("permissive"));
        enforcing.applyOutput(0, 0, summary("enforcing"));
        check("enforcing_button", shown(permissiveView, "selinuxReturnEnforcing")
            && !shown(enforcingView, "selinuxReturnEnforcing")
            && !shown(permissiveView, "selinuxEnforcingConfirmation") && permissive.actionRequest === null);
        const button = named(permissiveView, "selinuxReturnEnforcing");
        const card = named(permissiveView, "selinuxEnforcingConfirmation");
        button.clicked();
        check("enforcing_armed", permissiveView.confirming && card.visible
            && permissive.actionRequest.action === "set-enforcing" && !card.canConfirm
            && !permissive.actionApplying);
        permissiveView.cancelConfirmation();
        check("enforcing_cancel", !permissiveView.confirming && permissive.actionRequest === null);
        // Without the service (it defaults to null) the notice is empty and nothing throws.
        check("enforcing_notice_without_service", bareView.selinux === null && bareView.enforcingNoticeKey === "");
        check("enforcing_confirm_plain", named(permissiveView, "selinuxEnforcingConfirmationText").text
            === I18n.t("selinux.enforcing_confirm"));
        // With the boot configuration in permissive mode the confirmation says it lasts until the restart.
        permissive.applyOutput(0, 0, JSON.stringify({ok: true, status: "ok", mode: "permissive",
                                                     policy: "targeted", configMode: "permissive", messageKey: ""}));
        button.clicked();
        check("enforcing_confirm_restart", permissiveView.confirming
            && named(permissiveView, "selinuxEnforcingConfirmationText").text
                === I18n.t("selinux.enforcing_confirm") + "\n" + I18n.t("selinux.enforcing_confirm_restart"));
        permissiveView.cancelConfirmation();
        // With the boot configuration disabled the confirmation says the computer will start with SELinux off.
        permissive.applyOutput(0, 0, JSON.stringify({ok: true, status: "ok", mode: "permissive",
                                                     policy: "targeted", configMode: "disabled", messageKey: ""}));
        button.clicked();
        check("enforcing_confirm_disabled", permissiveView.confirming
            && named(permissiveView, "selinuxEnforcingConfirmationText").text
                === I18n.t("selinux.enforcing_confirm") + "\n" + I18n.t("selinux.enforcing_confirm_disabled")
            && I18n.t("selinux.enforcing_confirm_disabled") !== "selinux.enforcing_confirm_disabled");
        permissiveView.cancelConfirmation();
        permissive.applyOutput(0, 0, summary("permissive"));
        button.clicked();
        permissive.actionPreviewRestart = false;
        permissive.completeActionPreview(0, 0, JSON.stringify({ok: true, messageKey: "",
                                                               command: "%(enforce)s"}));
        check("enforcing_previewed", card.canConfirm && card.steps[0].command === "%(enforce)s");
        card.confirmed();
        check("enforcing_runs", !permissiveView.confirming && permissive.actionApplying
            && permissive.lastAction.action === "set-enforcing");
    }

    // ---- The permissive domains of the summary page -----------------------------------------------

    readonly property string listCommand: "%(permissive)s"
    readonly property var goodDomains: [{name: "smokeping_t", kind: "builtin"}, {name: "my_app_t", kind: "custom"}]

    function okSummary(service) {
        service.applyOutput(0, 0, JSON.stringify({ok: true, status: "ok", mode: "enforcing", policy: "targeted",
                                                  configMode: "enforcing", messageKey: ""}));
    }
    function listAnswer(domains, command) {
        return JSON.stringify({ok: true, messageKey: "", command: command, domains: domains});
    }
    // A read in progress with the command that was confirmed: only its answer is under test.
    function answer(service, text, code, exitStatus) {
        service.permissiveCommand = root.listCommand;
        service.permissiveLoading = true;
        service.completePermissive(code === undefined ? 0 : code, exitStatus === undefined ? 0 : exitStatus, text);
    }
    // A preview in progress: only its answer is under test.
    function previewAnswer(service, text, code) {
        service.permissivePreviewRestart = false;
        service.permissivePreviewStarting = false;
        service.permissivePreviewLoading = true;
        service.completePermissivePreview(code === undefined ? 0 : code, 0, text);
    }
    // The rows that exist now. A ListView creates its delegates at its next layout, not when the model
    // changes, and the ones it drops are destroyed later, so they could still be found: the layout is
    // forced (twice: the first one changes the height of the list, which asks for the second) and only
    // the live rows are counted, the ones that are still children of the content of a visible list.
    function rows(view) {
        const list = named(view, "selinuxPermissiveDomains");
        if (list === null || !list.visible || list.count === 0) return [];
        list.forceLayout();
        list.forceLayout();
        return findAll(list, i => i.objectName === "selinuxPermissiveDomain" && i.parent === list.contentItem
            && i.visible, []);
    }
    function statusText(view) { return named(view, "selinuxPermissiveStatus").text; }
    // A read that failed: an error with its own text and no list, and never "none".
    function failedRead(service, view, key) {
        return service.permissiveStatus === "error" && service.permissiveDomains.length === 0
            && service.permissiveMessageKey === key && !service.permissiveLoading
            && statusText(view) === I18n.t(key) && statusText(view) !== I18n.t("selinux.permissive_none")
            && rows(view).length === 0;
    }
    // Nothing of an earlier read is left: not read, no list, no command, no preview.
    // `key` is what the view says: "not read", or "finishing" while the process of a dropped read still runs.
    function forgotten(service, view, key) {
        return service.permissiveStatus === "" && service.permissiveDomains.length === 0
            && service.permissiveMessageKey === "" && service.permissiveCommand === ""
            && !service.permissiveLoading && !service.permissivePreviewLoading
            && service.permissivePreviewCommand === ""
            && statusText(view) === I18n.t(key || "selinux.permissive_not_read") && rows(view).length === 0
            && !shown(view, "selinuxPermissiveCommand");
    }
    // A preview that was refused: no command to confirm and nothing that could be read with it.
    function failedPreview(service, key) {
        return service.permissivePreviewFailed && !service.permissivePreviewReady
            && service.permissivePreviewCommand === "" && service.permissivePreviewMessageKey === key
            && service.loadPermissive() === false && !service.permissiveLoading && !service.permissiveStarting
            && !service.permissiveRunning;
    }
    // From the button to the start of the read, through the preview and its confirmation.
    function startRead(service, view) {
        okSummary(service);
        named(view, "selinuxPermissiveLoad").clicked();
        const card = named(view, "selinuxPermissiveConfirmation");
        const armed = view.readConfirming && service.permissivePreviewLoading && card.visible
            && !card.canConfirm && !service.permissiveLoading;
        service.completePermissivePreview(0, 0, JSON.stringify({ok: true, messageKey: "",
                                                                command: root.listCommand}));
        const previewed = card.steps.length === 1 && card.steps[0].command === root.listCommand
            && card.canConfirm && !service.permissiveLoading;
        card.confirmed();
        return armed && previewed && !view.readConfirming && service.permissiveLoading
            && service.permissiveCommand === root.listCommand && !service.permissivePreviewReady
            && statusText(view) === I18n.t("selinux.permissive_loading");
    }

    function permissiveDomains() {
        const cmd = root.listCommand;
        const good = root.goodDomains;
        const goodText = listAnswer(good, cmd);
        okSummary(listing);
        check("pd_start", forgotten(listing, listingView) && shown(listingView, "selinuxPermissiveLoad")
            && !listing.permissiveRunning);

        // Nothing is read without the confirmation of the previewed command.
        listingView.confirmRead();
        check("pd_no_read", listing.loadPermissive() === false && !listing.permissiveLoading
            && !listing.permissiveStarting && !listing.permissiveRunning);

        // The list is checked entry by entry: exactly a name and a known section.
        const many = [];
        for (let i = 0; i <= %(max_domains)d; i++) many.push({name: "d" + i + "_t", kind: "custom"});
        const edge = [{name: "a".repeat(128), kind: "builtin"}, {name: "x.y-z_1", kind: "custom"}];
        const invalid = [null, undefined, "x", 5, {}, [null], ["x"], [[]], [5],
                         [{name: "a_t"}], [{kind: "builtin"}], [{name: "a_t", kind: "builtin", extra: 1}],
                         [{name: "a_t", kind: "other"}], [{name: "a_t", kind: null}],
                         [{name: "1a_t", kind: "builtin"}], [{name: "a t", kind: "custom"}],
                         [{name: "a_t;rm", kind: "custom"}], [{name: 5, kind: "custom"}],
                         [{name: "", kind: "custom"}], [{name: "a".repeat(129), kind: "custom"}],
                         [{name: "<b>x</b>", kind: "builtin"}], [{name: "a_t", kind: "builtin"}, "x"], many];
        let validOk = same(listing.validPermissiveDomains(good), good)
            && same(listing.validPermissiveDomains([]), [])
            && same(listing.validPermissiveDomains(edge), edge)
            && same(listing.validPermissiveDomains(many.slice(0, %(max_domains)d)),
                 many.slice(0, %(max_domains)d));
        for (const entry of invalid)
            validOk = validOk && listing.validPermissiveDomains(entry) === null;
        check("pd_validation", validOk);

        // A good answer: the list, how many, and the command that was run.
        answer(listing, goodText);
        const expected = good.map(d => I18n.t("selinux.permissive_domain",
            {name: d.name, kind: I18n.t("selinux.permissive_kind_" + d.kind)})).sort();
        check("pd_good", listing.permissiveStatus === "ok" && same(listing.permissiveDomains, good)
            && listing.permissiveMessageKey === "" && !listing.permissiveLoading
            && statusText(listingView) === I18n.t("selinux.permissive_warning", {count: 2})
            && same(rows(listingView).map(r => r.text).sort(), expected)
            && shown(listingView, "selinuxPermissiveCommand")
            && named(listingView, "selinuxPermissiveCommand").text === cmd);
        // The most the helper may answer does not create one row each: the list has its own maximum
        // height and scrolls, and the last domain is still reachable.
        const big = many.slice(0, %(max_domains)d);
        answer(listing, listAnswer(big, cmd));
        const bigList = named(listingView, "selinuxPermissiveDomains");
        check("pd_big_list", listing.permissiveStatus === "ok" && bigList !== null && bigList.clip
            && bigList.count === big.length && rows(listingView).length < big.length
            && bigList.contentHeight > bigList.height);
        bigList.positionViewAtEnd();
        const lastText = I18n.t("selinux.permissive_domain",
            {name: big[big.length - 1].name, kind: I18n.t("selinux.permissive_kind_" + big[big.length - 1].kind)});
        check("pd_big_list_end", rows(listingView).some(r => r.text === lastText));
        // Only a good and empty answer says that none is permissive.
        answer(listing, listAnswer([], cmd));
        check("pd_none", listing.permissiveStatus === "ok" && listing.permissiveDomains.length === 0
            && statusText(listingView) === I18n.t("selinux.permissive_none") && rows(listingView).length === 0);
        // An answer that arrives when no read is waiting for it changes nothing.
        listing.permissiveLoading = false;
        listing.completePermissive(0, 0, goodText);
        check("pd_late", listing.permissiveStatus === "ok" && listing.permissiveDomains.length === 0);

        // Whatever else comes back is an error, and no error is "none": each one follows a good list
        // that must not stay on screen.
        const other = "/usr/bin/pkexec /usr/sbin/semanage permissive -a evil_t";
        const bad = [
            ["pd_other_command", listAnswer(good, other), 0, 0],
            ["pd_chained_command", listAnswer(good, cmd + "; reboot"), 0, 0],
            ["pd_no_command", listAnswer(good, undefined), 0, 0],
            ["pd_empty_command", listAnswer(good, ""), 0, 0],
            ["pd_bad_list", listAnswer([{name: "x_t", kind: "other"}], cmd), 0, 0],
            ["pd_html_name", listAnswer([{name: "<b>x</b>", kind: "builtin"}], cmd), 0, 0],
            ["pd_list_text", listAnswer("none", cmd), 0, 0],
            ["pd_no_list", JSON.stringify({ok: true, messageKey: "", command: cmd}), 0, 0],
            ["pd_key_with_ok", JSON.stringify({ok: true, messageKey: "selinux.timeout", command: cmd,
                                               domains: good}), 0, 0],
            ["pd_no_ok", JSON.stringify({messageKey: "", command: cmd, domains: good}), 0, 0],
            ["pd_ok_text", JSON.stringify({ok: "true", messageKey: "", command: cmd, domains: good}), 0, 0],
            ["pd_exit_code", goodText, 3, 0],
            ["pd_exit_status", goodText, 0, 1],
            ["pd_garbage", "not json", 0, 0],
            ["pd_empty", "", 0, 0],
            ["pd_array", "[]", 0, 0],
            ["pd_null", "null", 0, 0],
            ["pd_oversized", "x".repeat(262145), 0, 0],
            ["pd_oversized_good", goodText + " ".repeat(262145), 0, 0],
            ["pd_unknown_key", JSON.stringify({ok: false, messageKey: "<b>hostile</b>"}), 0, 0],
            ["pd_failed_no_key", JSON.stringify({ok: false}), 0, 0],
        ];
        for (const [name, text, code, exitStatus] of bad) {
            answer(listing, goodText);
            const shownBefore = listing.permissiveStatus === "ok" && rows(listingView).length === 2;
            answer(listing, text, code, exitStatus);
            check(name, shownBefore && failedRead(listing, listingView, "selinux.permissive_read_failed"));
        }
        // Only the causes the user can act on keep their own text: not root, no way to ask for
        // authorization, a time limit and a too large output.
        for (const key of ["selinux.root_unsupported", "selinux.privilege_unavailable",
                           "selinux.timeout", "selinux.output_too_large"]) {
            answer(listing, JSON.stringify({ok: false, messageKey: key}));
            check("pd_failed_key_" + key, failedRead(listing, listingView, key));
            listing.failPermissive(key);
            check("pd_fail_direct_kept_" + key, failedRead(listing, listingView, key));
        }
        // Any other failure of the helper is the failure of the read, never another text.
        for (const key of ["selinux.read_failed", "selinux.apply_failed", "selinux.interrupted"]) {
            answer(listing, JSON.stringify({ok: false, messageKey: key}));
            check("pd_read_key_" + key, failedRead(listing, listingView, "selinux.permissive_read_failed")
                && statusText(listingView) !== I18n.t(key));
            listing.failPermissive(key);
            check("pd_fail_direct_" + key, failedRead(listing, listingView, "selinux.permissive_read_failed"));
        }
        answer(listing, JSON.stringify({ok: false, messageKey: "selinux.permissive_read_failed"}));
        check("pd_failed_own_key", failedRead(listing, listingView, "selinux.permissive_read_failed"));

        // What was read is forgotten: no list, no command, no old text.
        answer(listing, goodText);
        listing.forgetPermissive();
        check("pd_forgotten", forgotten(listing, listingView));
        answer(listing, goodText);
        answer(listing, "not json");
        listing.forgetPermissive();
        check("pd_forgotten_error", forgotten(listing, listingView));

        // The command to confirm is only the one the helper may show: nothing else can be read with it.
        const previews = [
            ["pv_other_command", JSON.stringify({ok: true, messageKey: "", command: other}), 0],
            ["pv_chained", JSON.stringify({ok: true, messageKey: "", command: cmd + "; reboot"}), 0],
            ["pv_no_pkexec", JSON.stringify({ok: true, messageKey: "", command: "semanage permissive -l"}), 0],
            ["pv_double_space", JSON.stringify({ok: true, messageKey: "",
                                                command: "/usr/bin/pkexec /usr/sbin/semanage  permissive -l"}), 0],
            ["pv_other_directory", JSON.stringify({ok: true, messageKey: "",
                                                   command: "/tmp/pkexec /usr/sbin/semanage permissive -l"}), 0],
            ["pv_other_program", JSON.stringify({ok: true, messageKey: "",
                                                 command: "/usr/bin/pkexec /usr/sbin/setenforce 0"}), 0],
            ["pv_no_command", JSON.stringify({ok: true, messageKey: ""}), 0],
            ["pv_number", JSON.stringify({ok: true, messageKey: "", command: 5}), 0],
            ["pv_not_ok", JSON.stringify({messageKey: "", command: cmd}), 0],
            ["pv_exit_code", JSON.stringify({ok: true, messageKey: "", command: cmd}), 2],
            ["pv_garbage", "not json", 0],
            ["pv_empty", "", 0],
            ["pv_array", "[]", 0],
            ["pv_oversized", "x".repeat(65537), 0],
            ["pv_unknown_key", JSON.stringify({ok: false, messageKey: "<b>hostile</b>"}), 0],
        ];
        for (const [name, text, code] of previews) {
            previewAnswer(listing, text, code);
            check(name, failedPreview(listing, "selinux.permissive_read_failed"));
        }
        for (const key of ["selinux.root_unsupported", "selinux.privilege_unavailable",
                           "selinux.timeout", "selinux.output_too_large"]) {
            previewAnswer(listing, JSON.stringify({ok: false, messageKey: key}));
            check("pv_failed_key_" + key, failedPreview(listing, key));
            listing.failPermissivePreview(key);
            check("pv_fail_direct_kept_" + key, failedPreview(listing, key));
        }
        // The preview of a read changes nothing either: any other failure of the helper is the failure
        // of the read, never another text.
        for (const key of ["selinux.read_failed", "selinux.apply_failed", "selinux.interrupted"]) {
            previewAnswer(listing, JSON.stringify({ok: false, messageKey: key}));
            check("pv_read_key_" + key, failedPreview(listing, "selinux.permissive_read_failed"));
            listing.failPermissivePreview(key);
            check("pv_fail_direct_" + key, failedPreview(listing, "selinux.permissive_read_failed"));
        }
        previewAnswer(listing, JSON.stringify({ok: true, messageKey: "", command: cmd}));
        check("pv_good", listing.permissivePreviewReady && listing.permissivePreviewCommand === cmd
            && !listing.permissivePreviewFailed
            && same(listing.permissivePreviewSteps, [{type: "argv", command: cmd, copyable: true}]));
        listing.clearPermissivePreview();
        check("pv_cleared", !listing.permissivePreviewReady && listing.permissivePreviewSteps.length === 0);

        // The button, the previewed command and its confirmation; the read then waits for its answer.
        readBeganMs = Date.now();
        check("pc_started", startRead(closing, closingView));
        check("pt_started", startRead(timing, timingView));
        check("pd_started", startRead(dropping, droppingView));

        // Reloading the page forgets the list: it is not shown again as the current one.
        okSummary(reloaded);
        answer(reloaded, goodText);
        check("pr_shown", reloaded.permissiveStatus === "ok" && rows(reloadedView).length === 2);
        const reload = named(reloadedView, "selinuxReload");
        check("pr_can_reload", reload.interactive);
        reload.clicked();
        check("pr_reload", reloaded.loading && forgotten(reloaded, reloadedView));

        // Whoever else forgets the domains (the window reading the summary again) also closes the
        // confirmation of their read: it is not left open over a preview that no longer exists.
        okSummary(listing);
        named(listingView, "selinuxPermissiveLoad").clicked();
        const openCard = named(listingView, "selinuxPermissiveConfirmation");
        const armedOutside = listingView.readConfirming && listing.permissivePreviewLoading && openCard.visible;
        listing.forgetPermissive();
        check("pf_outside_forget", armedOutside && !listingView.readConfirming && !openCard.visible
            && forgotten(listing, listingView));

        // The return to enforcing reads the summary again when its confirmation closes: the list read
        // before is forgotten first, as with Actualizar, so it never sits next to the new summary.
        okSummary(enforcing);
        answer(enforcing, goodText);
        const listedBefore = enforcing.permissiveStatus === "ok" && rows(enforcingView).length === 2;
        enforcing.lastAction = {action: "set-enforcing", fields: {operation: "enforcing"}, revert: null};
        enforcing.afterAction();
        check("pa_after_enforcing", listedBefore && enforcing.loading && forgotten(enforcing, enforcingView));

        // Asking for the summary is what forgets the list, whoever asks: even a request that has to wait for
        // the read in progress (it is refused) leaves no list of an earlier moment.
        answer(enforcing, goodText);
        const listedAgain = enforcing.permissiveStatus === "ok" && rows(enforcingView).length === 2;
        const accepted = enforcing.refresh();
        check("pa_refresh_forgets", listedAgain && !accepted && enforcing.loading
            && forgotten(enforcing, enforcingView));

        // The read asks for its own authorization: while it waits, nothing else that asks for one (the return
        // to Enforcing) or that ends the read (reading the summary again) starts, and the other way round.
        guarded.applyOutput(0, 0, JSON.stringify({ok: true, status: "ok", mode: "permissive", policy: "targeted",
                                                  configMode: "permissive", messageKey: ""}));
        const returnButton = named(guardedView, "selinuxReturnEnforcing");
        const guardReload = named(guardedView, "selinuxReload");
        check("pg_idle", shown(guardedView, "selinuxReturnEnforcing") && returnButton.interactive
            && guardReload.interactive && !guardedView.permissiveBusy);
        guarded.permissiveCommand = root.listCommand;
        guarded.permissiveLoading = true;
        check("pg_busy", guardedView.permissiveBusy && !returnButton.interactive && !guardReload.interactive);
        returnButton.clicked();
        guardedView.armEnforcing();
        check("pg_no_arm", !guardedView.confirming && !guarded.actionPreviewLoading);
        guardReload.clicked();
        guardedView.reload();
        check("pg_no_reload", !guarded.loading && guarded.permissiveLoading
            && guarded.permissiveCommand === root.listCommand);
        // A confirmation that was already open cannot start the change either.
        guardedView.confirming = true;
        guardedView.confirmEnforcing();
        check("pg_no_confirm", guardedView.confirming && !guarded.actionApplying);
        guardedView.confirming = false;
        guarded.permissiveLoading = false;
        check("pg_free", !guardedView.permissiveBusy && returnButton.interactive && guardReload.interactive);
        // And no read starts, or is even previewed, while the change runs.
        guarded.actionApplying = true;
        guardedView.armPermissive();
        check("pg_no_preview", !guardedView.readConfirming && !guarded.permissivePreviewLoading
            && guarded.requestPermissivePreview() === false && !guarded.permissivePreviewLoading);
        guarded.permissivePreviewCommand = root.listCommand;
        check("pg_no_read", guarded.loadPermissive() === false && !guarded.permissiveLoading
            && !guarded.permissiveStarting);
        guarded.clearPermissivePreview();
        guarded.actionApplying = false;

        // The other pages of the window ask for authorization too (contexts, ports and the fixes of the
        // alerts, the firewall): while they apply a change, whether the window was closed and shown again
        // or not, the window tells the summary, and neither the read nor the return to Enforcing starts.
        const loadButton = named(guardedView, "selinuxPermissiveLoad");
        check("pw_idle", !guardedView.windowWorking && loadButton.interactive && returnButton.interactive);
        guardedView.windowWorking = true;
        check("pw_buttons", !loadButton.interactive && !returnButton.interactive && !guardedView.permissiveBusy);
        loadButton.clicked();
        returnButton.clicked();
        guardedView.armPermissive();
        guardedView.armEnforcing();
        check("pw_no_arm", !guardedView.readConfirming && !guardedView.confirming
            && !guarded.permissivePreviewLoading && !guarded.actionPreviewLoading);
        // Reading the summary again is not an authorization: the page still reloads.
        check("pw_reload", guardReload.interactive && guardedView.canReload);
        // A confirmation that was open when the other change started cannot start its own either.
        guardedView.confirming = true;
        guardedView.confirmEnforcing();
        check("pw_no_enforcing", guardedView.confirming && !guarded.actionApplying);
        guardedView.confirming = false;
        guardedView.readConfirming = true;
        guarded.permissivePreviewCommand = root.listCommand;
        guardedView.confirmRead();
        check("pw_no_read", guardedView.readConfirming && !guarded.permissiveLoading && !guarded.permissiveStarting
            && !named(guardedView, "selinuxPermissiveConfirmation").canConfirm);
        guardedView.readConfirming = false;
        guarded.clearPermissivePreview();
        guardedView.windowWorking = false;
        check("pw_free", loadButton.interactive && returnButton.interactive);

        // The service of this page is itself busy with something that is not the return to Enforcing (a
        // boolean or a fix of the alerts applying, or their terminal): the window may have been closed and
        // shown again on this page, and the buttons that wait must say why, once (#150).
        const waitNotices = () => findAll(guardedView,
            i => i.visible && i.text === I18n.t("security.authorization_wait"), []).length;
        check("po_idle", !guardedView.busy && !guardedView.otherOperation && waitNotices() === 0
            && !shown(guardedView, "securityAuthorizationNotice"));
        guarded.applying = true;
        check("po_boolean", guardedView.busy && !guardedView.changedMode && !loadButton.interactive
            && !returnButton.interactive && waitNotices() === 1
            && shown(guardedView, "securityAuthorizationNotice"));
        // Another service of the window at the same time: still one notice, never two equal ones.
        guardedView.windowWorking = true;
        check("po_both", waitNotices() === 1);
        guardedView.windowWorking = false;
        // The return to Enforcing itself says that it applies, in its own line: no second text for it.
        guarded.applying = false;
        guarded.lastAction = {action: "set-enforcing", fields: {operation: "enforcing"}, revert: null};
        guarded.actionApplying = true;
        check("po_own_change", guardedView.changedMode && guardedView.busy && !guardedView.otherOperation
            && waitNotices() === 0 && !loadButton.interactive && !returnButton.interactive
            && named(guardedView, "selinuxEnforcingResult").visible
            && named(guardedView, "selinuxEnforcingResult").text === I18n.t("selinux.enforcing_applying"));
        guarded.actionApplying = false;
        // An old result of the return to Enforcing next to a change of another page that applies: that
        // result says nothing about the change that runs, so the notice is there.
        guarded.applying = true;
        check("po_stale_result", guardedView.changedMode && guardedView.otherOperation && waitNotices() === 1
            && !loadButton.interactive);
        guarded.applying = false;
        guarded.lastAction = null;
        check("po_free", !guardedView.busy && waitNotices() === 0 && loadButton.interactive
            && returnButton.interactive);

        // The read holds the authorization too: the fixes of the alerts wait for it (the contexts page and
        // the firewall page are held back by their own views, tested with them).
        idleView.permissiveBusy = true;
        check("pw_alerts_wait", idleView.busy);
        idleView.permissiveBusy = false;
        check("pw_alerts_free", !idleView.busy);
    }

    // What needs the real processes to start, to be stopped and to end (the helper sleeps).
    property int stage: 1
    property int ticks: 0
    property double readBeganMs: 0

    function advance() {
        if (stage === 1 && closing.permissiveRunning && !closing.permissiveStarting
                && dropping.permissiveRunning && !dropping.permissiveStarting) {
            // The window closes while the read runs: its answer and preview go, and so does the wait for
            // its answer; the process is not killed (its prompt of Polkit would stay open) and the
            // service stays busy until the helper has ended by itself.
            closing.forgetPermissive();
            dropping.forgetPermissive();
            check("pc_forgotten", forgotten(closing, closingView, "selinux.permissive_finishing"));
            check("pd_forgotten", forgotten(dropping, droppingView, "selinux.permissive_finishing"));
            check("pc_dropped_not_killed", closing.permissiveDiscarded && closing.permissiveRunning
                && !closing.permissiveLoading && !closing.permissiveStarting);
            // And opens again at once, before the process of the dropped read has ended: nothing starts,
            // and the end of the old process is not taken for the new read.
            check("pc_still_alive", closing.permissiveRunning);
            check("pc_preview_waits", closing.requestPermissivePreview() === false
                && !closing.permissivePreviewLoading && !closing.permissivePreviewStarting);
            closing.permissivePreviewCommand = root.listCommand;
            check("pc_read_waits", closing.loadPermissive() === false && !closing.permissiveLoading
                && !closing.permissiveStarting);
            closing.clearPermissivePreview();
            // Its authorization prompt may still be open: no change asks for another one meanwhile, not
            // even one whose preview is on screen, nor a retry in a terminal (the helper would refuse an
            // unknown boolean anyway).
            closing.previewResult = {name: "swayshell_test_unknown", value: "on", scope: "session", command: ""};
            check("pc_preview_ready", closing.previewReady && !closing.permissiveLoading);
            check("pc_change_waits", closing.applyBoolean("swayshell_test_unknown", "on", "session") === false
                && !closing.applying && !closing.applyStarting);
            closing.lastRequest = {name: "swayshell_test_unknown", value: "on", scope: "session"};
            closing.applyMessageKey = "selinux.apply_failed";
            check("pc_retry_waits", !closing.canRetryInTerminal
                && closing.retryInTerminal("swayshell_test_unknown", "on", "session") === false
                && !closing.terminalStarting);
            closing.applyMessageKey = "";
            closing.lastRequest = null;
            closing.previewResult = null;
            // The button does not look active while the dropped read's process is still alive.
            check("pc_button_inactive", closingView.permissiveRunning
                && !named(closingView, "selinuxPermissiveLoad").interactive);
            named(closingView, "selinuxPermissiveLoad").clicked();
            check("pc_button_waits", !closingView.readConfirming && !closing.permissivePreviewLoading);
            // And the text says why the button waits (an earlier read is still ending), not "not read". The
            // summary itself can be read again meanwhile (that opens no prompt: only a read in flight, that
            // the window waits for, locks it), and a confirmation left open cannot start the read.
            check("pc_text_finishing", closingView.permissiveRunning && !closingView.permissiveReading
                && named(closingView, "selinuxPermissiveStatus").text === I18n.t("selinux.permissive_finishing")
                && closingView.canReload === (!closing.loading && !closing.running));
            closingView.readConfirming = true;
            check("pc_read_card_waits", !named(closingView, "selinuxPermissiveConfirmation").canConfirm);
            closingView.readConfirming = false;
            stage = 2;
        } else if (stage === 2 && !closing.permissiveRunning) {
            // The helper slept 0.8 s and then answered with a list: it ended by itself (a kill would have
            // ended it at once), and its answer was not taken.
            check("pc_ended_by_itself", Date.now() - readBeganMs >= 700);
            check("pc_button_active", !closingView.permissiveRunning
                && named(closingView, "selinuxPermissiveLoad").interactive && !closing.permissiveDiscarded);
            check("pc_old_end_ignored", forgotten(closing, closingView));
            check("pc_again", closing.requestPermissivePreview() === true && closing.permissivePreviewLoading);
            closing.clearPermissivePreview();
            stage = 3;
        } else if (stage === 3 && timing.permissiveStatus === "error") {
            // The time limit ends the read: an error with its own text, never an empty list.
            check("pt_timeout", failedRead(timing, timingView, "selinux.timeout")
                && !timing.permissiveStarting);
            stage = 4;
        } else if (stage === 4 && !timing.permissiveRunning) {
            check("pt_stays_error", failedRead(timing, timingView, "selinux.timeout"));
            stage = 5;
        } else if (stage === 5 && !dropping.permissiveRunning) {
            // A dropped read whose helper hangs is killed at the time limit (not before), and says nothing:
            // no error for a read nobody waits for. The service is free again.
            check("pd_killed_at_the_limit", Date.now() - readBeganMs >= 500);
            check("pd_silent", forgotten(dropping, droppingView) && !dropping.permissiveDiscarded
                && !dropping.permissiveStarting && named(droppingView, "selinuxPermissiveLoad").interactive);
            stage = 9;
        }
    }

    function tick() {
        ticks++;
        try {
            advance();
        } catch (error) {
            check("advance " + stage + " " + error, false);
            stage = 9;
        }
        if (stage !== 9 && ticks > 160)
            check("permissive_stage_" + stage, false);
        if (stage === 9 || ticks > 160) {
            ticker.stop();
            finish();
        }
    }

    Timer { id: ticker; interval: 25; repeat: true; onTriggered: root.tick() }

    function run() {
        for (const step of [nothingAtOpen, reading, missingAndError, list, cardFocus, fixing, undoing,
                            retrying, portsAndMode, returning, permissiveDomains]) {
            try {
                step();
            } catch (error) {
                check(step.name + " " + error, false);
            }
        }
        ticker.start();
    }

    function finish() {
        for (const service of [idle, sel, undo, again, ports, mode, permissive, enforcing, listing, closing,
                               timing, dropping, reloaded]) {
            service.stopAlerts();
            service.stopAction();
            service.stopApply();
            service.stopBooleans();
            service.stopProcess();
            service.clearPreview();
            service.clearActionPreview();
            service.forgetPermissive();
            // Forgetting leaves a running read alone: the test ends it.
            service.stopPermissive();
        }
        ctx.clearPreview();
        const bad = Object.keys(results).filter(key => !results[key]);
        if (bad.length > 0) {
            console.error("ALERTS_VIEW_QML_FAILED", JSON.stringify(bad));
            Qt.exit(1);
            return;
        }
        console.log("ALERTS_VIEW_QML_OK");
        Qt.quit();
    }

    Timer { interval: 0; running: true; onTriggered: root.run() }
}
"""


# What the alerts page shows after being built again or after another page acted, what takes the
# keyboard, and the real package terminal (its launcher is replaced: nothing is ever installed).
ALERTS_FOLLOW_QML = """
import QtQuick
import Quickshell
import qs.core
import qs.ui

ShellRoot {
    id: root

    function findAll(item, predicate, out) {
        if (!item) return out;
        if (predicate(item)) out.push(item);
        const list = item.children || [];
        for (let i = 0; i < list.length; i++) findAll(list[i], predicate, out);
        return out;
    }
    function named(item, name) { return findAll(item, i => i.objectName === name, [])[0] || null; }
    function shown(item, name) { const i = named(item, name); return i !== null && i.visible; }
    function focused(item, name) { const i = named(item, name); return i !== null && i.activeFocus; }
    function says(item, key) { return named(item, "selinuxAlertsResultText").text === I18n.t(key); }
    function warns(item) {
        return Qt.colorEqual(named(item, "selinuxAlertsResult").border.color, Theme.statusWarn);
    }

    SelinuxService { id: reopen; interpreter: %(python)s; helper: %(helper)s }
    SelinuxService { id: outside; interpreter: %(python)s; helper: %(helper)s }
    SelinuxService { id: closed; interpreter: %(python)s; helper: %(helper)s }
    SelinuxService { id: failed; interpreter: %(python)s; helper: %(helper)s }
    SelinuxService { id: back; interpreter: %(python)s; helper: %(helper)s }
    SelinuxService { id: reader; interpreter: %(python)s; helper: %(helper)s }
    SelinuxService { id: missing; interpreter: %(python)s; helper: %(helper)s }
    SelinuxService { id: modeService; interpreter: %(python)s; helper: %(helper)s }
    SelinuxContextsService { id: ctx; interpreter: %(python)s; helper: %(helper)s }
    SelinuxContextsService { id: other; interpreter: %(python)s; helper: %(helper)s }
    SelinuxContextsService { id: done; interpreter: %(python)s; helper: %(helper)s }
    SelinuxPackageTerminal { id: term; selinux: missing }

    Window {
        visible: true
        width: 760
        height: 900
        Column {
            width: 720
            Loader {
                id: loader
                width: parent.width
                sourceComponent: Component { SelinuxAlertsView { width: 720; selinux: reopen; contexts: ctx } }
            }
            SelinuxAlertsView { id: outsideView; width: parent.width; selinux: outside; contexts: other }
            SelinuxAlertsView { id: closedView; width: parent.width; selinux: closed; contexts: ctx }
            SelinuxAlertsView { id: doneView; width: parent.width; selinux: failed; contexts: done }
            SelinuxAlertsView { id: backView; width: parent.width; selinux: back; contexts: ctx }
            SelinuxAlertsView { id: readerView; width: parent.width; selinux: reader; contexts: ctx }
            SelinuxAlertsView {
                id: missingView; width: parent.width; selinux: missing; contexts: ctx; installTerminal: term
            }
            SelinuxSummaryView { id: summaryView; width: parent.width; selinux: modeService }
        }
    }

    property var results: ({})
    function check(name, ok) { results[name] = Boolean(ok); }

    readonly property var boolFields: ({operation: "boolean", name: "virt_use_usb", value: "on", persistent: true})
    readonly property var boolBack: ({action: "set-boolean", name: "virt_use_usb", value: "off",
                                      scope: "permanent"})
    readonly property var relabelRequest: ({action: "relabel", path: "/srv/web", scope: "recursive"})

    function fixed(service) {
        service.lastAction = {action: "apply-alert-fix", fields: boolFields, revert: boolBack};
        service.completeAction(0, 0, JSON.stringify({ok: true, messageKey: "selinux.boolean_applied"}));
        service.stopBooleans();
    }

    function summary(value) {
        return JSON.stringify({ok: true, status: "ok", mode: value, policy: "targeted",
                               configMode: "enforcing", messageKey: ""});
    }

    // Built again, the page shows the undo and not the fix with its undo offered again.
    function reopened() {
        fixed(reopen);
        const view = loader.item;
        named(view, "selinuxAlertsRevert").clicked();
        reopen.previewRestart = false;
        reopen.completePreview(0, 0, JSON.stringify({ok: true,
            command: "/usr/bin/pkexec /usr/sbin/setsebool -P virt_use_usb off", previousValue: "on"}));
        named(view, "selinuxAlertsConfirmation").confirmed();
        check("undo_runs", !view.confirming && reopen.applying && reopen.followVia === "boolean");
        check("undo_focus", focused(view, "selinuxAlertsResult"));
        reopen.completeApply(0, 0, JSON.stringify({ok: true, messageKey: "selinux.boolean_applied",
                                                   previousValue: "on"}));
        reopen.stopBooleans();
        loader.active = false;
        loader.active = true;
        check("reopened", shown(loader.item, "selinuxAlertsResult") && !shown(loader.item, "selinuxAlertsRevert")
            && says(loader.item, "selinux.boolean_applied"));
        // A boolean changed from its own page is not this page's to report.
        reopen.booleanRuns += 1;
        check("other_boolean_hidden", !shown(loader.item, "selinuxAlertsResult"));
    }

    function otherPage() {
        other.lastRequest = relabelRequest;
        other.applyOk = true;
        other.applyMessageKey = "selinux.context_relabeled";
        outside.followRun = other.runs;
        outside.followVia = "contexts";
        check("followed", says(outsideView, "selinux.context_relabeled"));
        // Reading the local rules on the contexts page changes nothing: the result stays.
        other.requestPreview({action: "list-local-ports"});
        other.previewRestart = false;
        other.completePreview(0, 0, JSON.stringify({ok: true,
            command: "/usr/bin/pkexec /usr/sbin/semanage port -l -C"}));
        check("listing_runs", other.applyRequest({action: "list-local-ports"}));
        check("listing_keeps", shown(outsideView, "selinuxAlertsResult")
            && says(outsideView, "selinux.context_relabeled"));
        other.stopApply();
        other.runs += 1;
        check("other_change_hidden", !shown(outsideView, "selinuxAlertsResult"));
    }

    function failedUndo() {
        failed.lastRequest = {name: "virt_use_usb", value: "off", scope: "permanent"};
        failed.applyMessageKey = "selinux.timeout";
        failed.followRun = failed.booleanRuns;
        failed.followVia = "boolean";
        check("boolean_retry", shown(doneView, "selinuxAlertsRetry") && !shown(doneView, "selinuxAlertsRevert")
            && !shown(doneView, "selinuxAlertsTerminal"));
        done.lastRequest = relabelRequest;
        done.applyMessageKey = "selinux.timeout";
        failed.followRun = done.runs;
        failed.followVia = "contexts";
        check("contexts_retry", shown(doneView, "selinuxAlertsRetry") && !shown(doneView, "selinuxAlertsRevert"));
        done.terminalDone = true;
        done.applyMessageKey = "selinux.ctx_terminal_done";
        check("contexts_terminal_done", says(doneView, "selinux.ctx_terminal_done") && warns(doneView)
            && !shown(doneView, "selinuxAlertsRetry"));
    }

    function enforcingKeepsUndo() {
        fixed(back);
        const request = {action: "set-enforcing", fields: {operation: "enforcing"}, arguments: []};
        back.actionRequest = request;
        back.actionPreview = {commands: ["setenforce"], revert: null};
        check("enforcing_started", back.applyActionRequest(request));
        check("fix_kept", shown(backView, "selinuxAlertsRevert") && says(backView, "selinux.boolean_applied"));
        back.stopAction();
    }

    property var steps: [
        {act: () => { reopened(); otherPage(); failedUndo(); enforcingKeepsUndo(); }},
        // The retry terminal of a boolean ends: the card stays and says so.
        {act: () => {
            closed.lastRequest = {name: "virt_use_usb", value: "on", scope: "permanent"};
            closed.followRun = closed.booleanRuns;
            closed.followVia = "boolean";
            closed.testRun("terminal", ["/usr/bin/true"]);
        }, until: () => closed.booleanTerminalDone, then: () => {
            check("boolean_terminal_done", shown(closedView, "selinuxAlertsResult")
                && says(closedView, "selinux.boolean_terminal_done") && warns(closedView)
                && !shown(closedView, "selinuxAlertsRetry"));
            closed.stopBooleans();
        }},
        {act: () => {
            const button = named(readerView, "selinuxAlertsRead");
            button.forceActiveFocus();
            button.clicked();
            named(readerView, "selinuxAlertsConfirmation").confirmed();
            named(readerView, "selinuxAlertsCancelRead").clicked();
        }, until: () => focused(readerView, "selinuxAlertsRead")},
        // The package terminal: only the one command, and a launcher that does not start.
        {act: () => {
            missing.applyAlertsParsed({ok: false, messageKey: "selinux.alerts_missing"});
            check("terminal_refuses", !term.open("sudo dnf install other") && !term.running);
            const button = named(missingView, "missingPackageOpenTerminal");
            button.forceActiveFocus();
            button.clicked();
            const command = term.command;
            check("terminal_command", command[0] === "/nonexistent/systemd-run"
                && command[command.length - 1] === missing.alertsInstallHint
                && command[command.length - 3].endsWith("core/terminal_prompt.py")
                && command.indexOf("/usr/bin/python3") >= 0 && command.indexOf("--hold") >= 0);
        }, until: () => !term.running && term.failed, then: () => {
            check("terminal_not_started", missing.alertsStatus === "missing"
                && shown(missingView, "selinuxAlertsMissing")
                && shown(missingView, "selinuxAlertsTerminalFailed"));
        }},
        {act: () => {
            term.launcher = "/usr/bin/false";
            check("terminal_again", term.open(missing.alertsInstallHint) && !term.failed);
        }, until: () => !term.running && term.failed, then: () => {
            check("terminal_error_keeps", missing.alertsStatus === "missing");
        }},
        // The user cancelled at the prompt: nothing was installed and nothing failed.
        {act: () => {
            term.launcher = %(cancelled)s;
            check("terminal_cancel_opens", term.open(missing.alertsInstallHint) && !term.failed);
        }, until: () => !term.running, then: () => {
            check("terminal_cancel_keeps", !term.failed && missing.alertsStatus === "missing"
                && shown(missingView, "selinuxAlertsMissing")
                && !shown(missingView, "selinuxAlertsTerminalFailed"));
        }},
        // Stopped while installing: not a cancellation, the page says it may be half done.
        {act: () => {
            term.launcher = %(interrupted)s;
            check("terminal_interrupt_opens", term.open(missing.alertsInstallHint) && !term.interrupted);
        }, until: () => !term.running && term.interrupted, then: () => {
            check("terminal_interrupt_says", !term.failed && missing.alertsStatus === "missing"
                && shown(missingView, "selinuxAlertsTerminalInterrupted")
                && !shown(missingView, "selinuxAlertsTerminalFailed"));
        }},
        // Closed with the installation still running a minute later: the terminal killed its program.
        {act: () => {
            term.launcher = %(killed)s;
            check("terminal_killed_opens", term.open(missing.alertsInstallHint) && !term.interrupted);
        }, until: () => !term.running && (term.interrupted || term.failed), then: () => {
            check("terminal_killed_says", term.interrupted && !term.failed
                && shown(missingView, "selinuxAlertsTerminalInterrupted")
                && !shown(missingView, "selinuxAlertsTerminalFailed"));
        }},
        {act: () => {
            term.launcher = "/usr/bin/true";
            named(missingView, "missingPackageOpenTerminal").forceActiveFocus();
            term.open(missing.alertsInstallHint);
        }, until: () => !term.running && missing.alertsStatus === ""
            && focused(missingView, "selinuxAlertsRead")},
        // Back in Enforcing the button goes: the keyboard stays on the page.
        {act: () => {
            modeService.applyOutput(0, 0, summary("permissive"));
            const button = named(summaryView, "selinuxReturnEnforcing");
            button.forceActiveFocus();
            button.clicked();
            modeService.actionPreviewRestart = false;
            modeService.completeActionPreview(0, 0,
                JSON.stringify({ok: true, messageKey: "", command: "%(enforce)s"}));
            named(summaryView, "selinuxEnforcingConfirmation").confirmed();
            check("enforcing_runs", modeService.actionApplying);
            button.forceActiveFocus();
            modeService.completeAction(0, 0,
                JSON.stringify({ok: true, messageKey: "selinux.enforcing_applied"}));
            modeService.applyOutput(0, 0, summary("enforcing"));
        }, until: () => !shown(summaryView, "selinuxReturnEnforcing")
            && focused(summaryView, "selinuxViewBooleans")}
    ]

    property int index: 0
    property int waited: 0

    function tick() {
        const step = steps[index];
        if (!step) {
            finish();
            return;
        }
        try {
            if (waited === 0) {
                step.act();
                waited = 1;
                return;
            }
            if (!step.until || step.until()) {
                if (step.then)
                    step.then();
                index++;
                waited = 0;
                return;
            }
            if (++waited > 100) {
                check("timeout_step_" + index, false);
                finish();
            }
        } catch (error) {
            check("step_" + index + " " + error, false);
            finish();
        }
    }

    function finish() {
        timer.stop();
        for (const service of [reopen, outside, closed, failed, back, reader, missing, modeService]) {
            service.stopAlerts();
            service.stopAction();
            service.stopApply();
            service.stopBooleans();
            service.stopProcess();
            service.clearPreview();
            service.clearActionPreview();
        }
        for (const service of [ctx, other, done]) {
            service.stopApply();
            service.clearPreview();
        }
        const bad = Object.keys(results).filter(key => !results[key]);
        if (bad.length > 0) {
            console.error("ALERTS_FOLLOW_QML_FAILED", JSON.stringify(bad));
            Qt.exit(1);
            return;
        }
        console.log("ALERTS_FOLLOW_QML_OK");
        Qt.quit();
    }

    Timer { id: timer; interval: 50; running: true; repeat: true; onTriggered: root.tick() }
}
"""


PORT_CACHE_QML = """
import QtQuick
import Quickshell
import qs.core
import "core/SelinuxContexts.js" as Contexts

ShellRoot {
    id: root

    SelinuxService { id: sel; interpreter: %(python)s; helper: %(helper)s }
    SelinuxContextsService { id: ctx; interpreter: %(python)s; helper: %(helper)s }
    // The window stays closed: only its wiring of the two services is under test.
    SecurityWindow { id: win; selinux: sel; contexts: ctx }
    // Apart from the window: the page of the alerts, to preview and apply a fix of a port.
    SelinuxService { id: fixing; interpreter: %(python)s; helper: %(helper)s }
    SelinuxAlertsView { id: fixingView; width: 720; selinux: fixing; contexts: ctx }
    // The page of the alerts on the service of the window: its card is open when the lists change.
    SelinuxAlertsView { id: staleView; width: 720; selinux: sel; contexts: ctx }
    readonly property var portAlerts: (%(alerts)s)

    property var results: ({})
    function check(name, ok) { results[name] = Boolean(ok); }

    // A fix of a port is previewed and applied with the loaded lists, the one of the policy cut to
    // the rules that share a port with it.
    function previewing() {
        const near = {type: "unreserved_port_t", protocol: "tcp", port: "1024-32767"};
        const far = {type: "reserved_port_t", protocol: "tcp", port: "1-511"};
        const sent = action => JSON.stringify([action, "false", "semanage port -a -t http_port_t -p tcp 8080",
            JSON.stringify(rules), JSON.stringify([near])]);
        fixing.applyAlertsParsed(portAlerts);
        ctx.localPorts = rules;
        ctx.policyPorts = [far, near];
        fixingView.armFix(0, 0);
        check("fix_previewed_with_lists", fixing.testPreviewArguments() === sent("preview-apply-alert-fix"));
        fixing.actionPreview = {commands: ["semanage"], revert: removeBack};
        fixing.actionPreviewLoading = false;
        check("fix_applied_with_those_lists", fixing.applyFix(0, 0)
            && fixing.testActionArguments() === sent("apply-alert-fix"));
        fixing.stopAction();
        fixingView.cancelConfirmation();
    }

    readonly property var rules: [{type: "ssh_port_t", protocol: "tcp", port: "2222"}]
    readonly property var portFix: ({operation: "port", protocol: "tcp", port: "8080", type: "http_port_t"})
    readonly property var removeBack: ({action: "remove-port", protocol: "tcp", port: "8080"})

    function finished(fields, code, answer) {
        ctx.localPorts = rules;
        ctx.policyPorts = rules;
        sel.lastAction = {action: "apply-alert-fix", fields: fields, revert: null};
        sel.completeAction(code, 0, answer);
    }

    function outcomes() {
        finished(portFix, 0, JSON.stringify({ok: true, messageKey: "selinux.port_applied"}));
        check("applied", sel.actionOk && ctx.localPorts === null && !ctx.portsLoaded && ctx.policyPorts === null);
        finished(portFix, 0, JSON.stringify({ok: false, messageKey: "selinux.timeout"}));
        check("timeout", ctx.localPorts === null);
        finished(portFix, 1, "");
        check("died", ctx.localPorts === null);
        finished({operation: "boolean", name: "virt_use_usb", value: "on", persistent: true}, 0,
                 JSON.stringify({ok: true, messageKey: "selinux.boolean_applied"}));
        check("other_fix_keeps", ctx.portsLoaded && ctx.localPorts.length === 1);
        sel.stopBooleans();
    }

    // The rules go as soon as the fix starts: it may change them before it answers.
    function starting() {
        const request = {action: "apply-alert-fix", fields: portFix,
                         arguments: ["false", "semanage port -a -t http_port_t -p tcp 8080"]};
        ctx.localPorts = rules;
        sel.actionRequest = request;
        sel.actionPreview = {commands: ["semanage"], revert: removeBack};
        check("started", sel.applyActionRequest(request) && sel.actionApplying && ctx.localPorts === null);
        sel.stopAction();
    }

    // A list still being read may be older than the change: it is not kept.
    function listing() {
        ctx.lastRequest = {action: "list-local-ports"};
        ctx.applying = true;
        finished(portFix, 0, JSON.stringify({ok: true, messageKey: "selinux.port_applied"}));
        check("list_dropped", !ctx.applying && !ctx.applyOk
            && ctx.applyMessageKey === "selinux.preflight.read_failed");
        // The answer a list really gives: only the drop keeps it from being stored.
        ctx.completeApply(0, 0, JSON.stringify({ok: true, messageKey: "", rules: rules}));
        check("late_list_ignored", ctx.localPorts === null);
    }

    function listingPolicy() {
        ctx.lastRequest = {action: "list-policy-ports"};
        ctx.applyOk = false;
        ctx.applyMessageKey = "";
        ctx.applyTimedOut = false;
        ctx.applying = true;
        finished(portFix, 0, JSON.stringify({ok: true, messageKey: "selinux.port_applied"}));
        check("policy_list_dropped", !ctx.applying && !ctx.applyOk
            && ctx.applyMessageKey === "selinux.preflight.read_failed");
        ctx.completeApply(0, 0, JSON.stringify({ok: true, messageKey: "", rules: rules}));
        check("late_policy_list_ignored", ctx.policyPorts === null && !ctx.policyPortsLoaded);
    }

    function loadedMessage() {
        ctx.lastRequest = {action: "list-local-ports"};
        ctx.applyOk = true;
        ctx.applyMessageKey = "selinux.ports_loaded";
        finished(portFix, 0, JSON.stringify({ok: true, messageKey: "selinux.port_applied"}));
        check("loaded_message_gone", !ctx.applyOk && ctx.applyMessageKey === "");
    }

    function loadedPolicyMessage() {
        ctx.lastRequest = {action: "list-policy-ports"};
        ctx.applyOk = true;
        ctx.applyMessageKey = "selinux.policy_ports_loaded";
        finished(portFix, 0, JSON.stringify({ok: true, messageKey: "selinux.port_applied"}));
        check("loaded_policy_dropped", ctx.policyPorts === null && !ctx.policyPortsLoaded);
        check("loaded_policy_message_gone", !ctx.applyOk && ctx.applyMessageKey === "");
    }

    // A preview already answered holds the old rules: it goes, and is asked for again without them.
    function readyPreview() {
        const add = {action: "set-port", protocol: "tcp", port: "9090", type: "http_port_t"};
        const remove = {action: "remove-port", protocol: "tcp", port: "2222"};
        const other = {action: "remove-context", pattern: "/srv/web(/.*)?"};
        // `previewed` has the shape of `rulesFor`; `sent` is what applying that preview passes.
        const ready = (request, previewed, sent) => {
            ctx.clearPreview();
            ctx.localPorts = rules;
            ctx.policyPorts = rules;
            ctx.previewRequest = request;
            ctx.previewResult = {request: request, commands: ["semanage"], command: "semanage", revert: null,
                                 rules: previewed};
            check("previewed_lists_" + request.action,
                JSON.stringify(Contexts.cliArguments(request, ctx.previewResult.rules)) === JSON.stringify(sent));
            finished(portFix, 0, JSON.stringify({ok: true, messageKey: "selinux.port_applied"}));
        };
        ready(add, {local: rules, policy: []}, ["tcp", "9090", "http_port_t", JSON.stringify(rules), "[]"]);
        check("add_needs_rules", ctx.previewResult === null && !ctx.previewLoading && ctx.previewFailed
            && ctx.previewMessageKey === "selinux.preflight.ports_not_loaded" && ctx.previewRequest === add);
        ready(remove, {local: rules}, ["tcp", "2222", JSON.stringify(rules)]);
        check("remove_needs_rules", ctx.previewResult === null && !ctx.previewLoading && ctx.previewFailed
            && ctx.previewMessageKey === "selinux.preflight.ports_not_loaded");
        ready(other, null, ["/srv/web(/.*)?"]);
        check("other_preview_kept", ctx.previewResult !== null);
        // The lists go by position: the policy alone never takes the place of the local one.
        const both = {local: rules, policy: []};
        check("arguments_by_position",
            JSON.stringify(Contexts.ruleArguments(both)) === JSON.stringify([JSON.stringify(rules), "[]"])
            && JSON.stringify(Contexts.ruleArguments({local: rules})) === JSON.stringify([JSON.stringify(rules)])
            && Contexts.ruleArguments({policy: rules}).length === 0
            && Contexts.ruleArguments({local: null, policy: rules}).length === 0
            && Contexts.ruleArguments(null).length === 0
            && JSON.stringify(Contexts.cliArguments(add, {policy: rules})) === JSON.stringify(["tcp", "9090", "http_port_t"]));
        ctx.clearPreview();
    }

    // The window drops the preview of a port fix when the lists of the contexts page change: the view
    // that arms the fix is not what keeps it from being applied with other lists.
    function staleFixPreview() {
        const request = {action: "apply-alert-fix", fields: portFix,
                         arguments: ["false", "semanage port -a -t http_port_t -p tcp 8080"], rules: null};
        const ready = () => {
            sel.clearActionPreview();
            sel.actionRequest = request;
            sel.actionPreview = {commands: ["semanage"], revert: removeBack};
            sel.actionPreviewLoading = false;
            return sel.actionPreviewReady;
        };
        ctx.localPorts = null;
        ctx.policyPorts = null;
        check("stale_ready_local", ready());
        ctx.localPorts = rules;
        check("stale_local_drops", sel.actionRequest === null && sel.actionPreview === null
            && !sel.actionPreviewReady && !sel.actionPreviewLoading);
        check("stale_ready_policy", ready());
        ctx.policyPorts = rules;
        check("stale_policy_drops", sel.actionRequest === null && !sel.actionPreviewReady);
        check("stale_ready_forgotten", ready());
        ctx.forgetPorts();
        check("stale_forget_drops", sel.actionRequest === null && !sel.actionPreviewReady);
        // A preview still being asked for goes as well, instead of answering with the old lists.
        sel.clearActionPreview();
        sel.actionRequest = request;
        sel.actionPreviewLoading = true;
        ctx.localPorts = rules;
        check("stale_loading_drops", sel.actionRequest === null && !sel.actionPreviewLoading);
        // What does not depend on the lists stays: a boolean fix, the return to enforcing and a fix running.
        sel.clearActionPreview();
        sel.actionRequest = {action: "apply-alert-fix", fields: {operation: "boolean", name: "virt_use_usb",
                             value: "on", persistent: true}, arguments: ["x"]};
        sel.actionPreview = {commands: ["setsebool"], revert: null};
        ctx.localPorts = null;
        check("stale_boolean_kept", sel.actionRequest !== null && sel.actionPreviewReady);
        sel.clearActionPreview();
        sel.actionRequest = {action: "set-enforcing", fields: {operation: "enforcing"}, arguments: []};
        sel.actionPreview = {commands: ["setenforce"], revert: null};
        ctx.policyPorts = rules;
        check("stale_enforcing_kept", sel.actionRequest !== null && sel.actionPreviewReady);
        ready();
        sel.actionApplying = true;
        ctx.localPorts = rules;
        check("stale_running_kept", sel.actionRequest !== null && sel.actionPreviewReady);
        sel.actionApplying = false;
        sel.clearActionPreview();
    }

    // With the confirmation card open, the dropped preview is asked for again with the new lists, also
    // when it was refused: the card is never left without steps, loading or reason.
    function openCard() {
        const near = {type: "unreserved_port_t", protocol: "tcp", port: "1024-32767"};
        const sent = JSON.stringify(["preview-apply-alert-fix", "false",
            "semanage port -a -t http_port_t -p tcp 8080", JSON.stringify(rules), JSON.stringify([near])]);
        sel.applyAlertsParsed(portAlerts);
        ctx.localPorts = null;
        ctx.policyPorts = null;
        staleView.armFix(0, 0);
        check("card_armed", staleView.confirming && staleView.previewOwner === "fix" && sel.actionRequest !== null);
        // A preview answered with the old lists: the new ones are loaded and it is asked for again.
        sel.actionPreview = {commands: ["semanage"], revert: removeBack};
        sel.actionPreviewLoading = false;
        check("card_ready", staleView.steps.length === 1 && staleView.canConfirmPending);
        ctx.localPorts = rules;
        ctx.policyPorts = [near];
        // Each part apart, so that a failure says which one. The two lists are assigned one after the
        // other: the preview is dropped and asked for twice, and the last request must carry both.
        check("card_request", sel.actionRequest !== null);
        check("card_loading", sel.actionPreviewLoading && !sel.actionPreviewFailed);
        check("card_view", staleView.previewLoading && staleView.steps.length === 0);
        check("card_rules", sel.actionRequest !== null
            && JSON.stringify(sel.actionRequest.rules) === JSON.stringify({local: rules, policy: [near]}));
        askedAgain = sent;
    }

    // The helper asked for with the old lists is still being killed: the new one starts when it has gone,
    // with the lists of the request, so its command is only seen then.
    property string askedAgain: ""
    property int waited: 0
    function commandRestarted() {
        if (sel.testPreviewArguments() !== askedAgain && waited++ < 100)
            return false;
        check("card_command_has_new_lists", sel.testPreviewArguments() === askedAgain);
        return true;
    }

    function openCardRefused() {
        // A preview that was refused: the same, instead of a card with no reason and Apply disabled.
        sel.actionPreviewLoading = false;
        sel.actionPreview = null;
        sel.actionPreviewFailed = true;
        sel.actionPreviewMessageKey = "selinux.preflight.ports_not_loaded";
        check("card_refused", staleView.previewError === "selinux.preflight.ports_not_loaded");
        ctx.localPorts = null;
        check("card_refused_request", sel.actionRequest !== null);
        check("card_refused_loading", sel.actionPreviewLoading && !sel.actionPreviewFailed
            && sel.actionPreviewMessageKey === "");
        check("card_refused_view", staleView.previewLoading && staleView.previewError === "");
        // The card closed: nothing is asked for.
        staleView.cancelConfirmation();
        check("card_closed_clears", sel.actionRequest === null && !sel.actionPreviewLoading);
        ctx.localPorts = rules;
        check("card_closed_stays", sel.actionRequest === null && !sel.actionPreviewLoading);
        sel.clearActionPreview();
    }

    function steps(list) {
        for (const step of list) {
            try {
                step();
            } catch (error) {
                check(step.name + " " + error, false);
            }
        }
    }

    function run() {
        steps([previewing, outcomes, starting, listing, listingPolicy, loadedMessage,
               loadedPolicyMessage, readyPreview, staleFixPreview]);
        settling.start();
    }

    // The fixes started and stopped above end after the steps, not during them: when one ends, the service
    // closes its confirmation and forgets the port lists, which would take the card away from the next step.
    // So the card is only opened once none is left running.
    property int settledTicks: 0
    Timer {
        id: settling
        interval: 50
        repeat: true
        onTriggered: {
            const running = sel.testActionRunning() || fixing.testActionRunning();
            if (running && root.settledTicks++ < 100)
                return;
            stop();
            root.check("fixes_ended", !running);
            root.steps([root.openCard]);
            restarting.start();
        }
    }

    // Polled until the helper of the preview has started again with the new lists.
    Timer {
        id: restarting
        interval: 50
        repeat: true
        onTriggered: {
            let done = false;
            try {
                done = root.commandRestarted();
            } catch (error) {
                root.check("commandRestarted " + error, false);
                done = true;
            }
            if (done) {
                stop();
                root.finish();
            }
        }
    }

    function finish() {
        steps([openCardRefused]);
        sel.stopAction();
        sel.stopBooleans();
        ctx.stopApply();
        const bad = Object.keys(results).filter(key => !results[key]);
        if (bad.length > 0) {
            console.error("PORT_CACHE_QML_FAILED", JSON.stringify(bad));
            Qt.exit(1);
            return;
        }
        console.log("PORT_CACHE_QML_OK");
        Qt.quit();
    }

    Timer { interval: 0; running: true; onTriggered: root.run() }
}
"""


BOOLEAN_ON = "setsebool -P httpd_can_network_connect on"
USB_PREVIEW = {
    "ok": True, "messageKey": "", "operation": "boolean", "command": USB_COMMAND, "commands": [USB_COMMAND],
    "previousValue": "off",
    "revert": {"action": "set-boolean", "name": "virt_use_usb", "value": "off", "scope": "permanent"},
}
USB_APPLIED = {"ok": True, "messageKey": "selinux.boolean_applied", "operation": "boolean",
               "command": USB_COMMAND, "previousValue": "off"}
ENFORCING_SUMMARY = {"ok": True, "status": "ok", "mode": "enforcing", "policy": "targeted",
                     "configMode": "enforcing", "messageKey": ""}
ONE_BOOLEAN = {"ok": True, "status": "ok", "messageKey": "", "booleans": [{"name": "virt_use_usb", "value": "on"}]}

# Shared by the two programs of the alerts service gaps.
GAP_HELPERS_QML = """
    property var results: ({})
    property int ticks: 0
    function check(name, ok) { results[name] = Boolean(ok); }
    function same(first, second) { return JSON.stringify(first) === JSON.stringify(second); }
    function copy(value) { return JSON.parse(JSON.stringify(value)); }
    function answer() { return copy(%(answer)s); }
    // The answer with a second safe suggestion (index 4).
    function twoSafe() {
        const value = answer();
        const second = copy(value.alerts[0].suggestions[0]);
        second.original = "%(second)s";
        second.fields.name = "httpd_can_network_connect";
        value.alerts[0].suggestions.push(second);
        return value;
    }
    function summary(mode) {
        return JSON.stringify({ok: true, status: "ok", mode: mode, policy: "targeted", configMode: "enforcing",
                               messageKey: ""});
    }
    readonly property var booleanFields: ({operation: "boolean", name: "virt_use_usb", value: "on",
                                           persistent: true})
    // A confirmation on screen, ready, as if the helper had previewed it.
    function arm(service, fields) {
        const enforcing = fields.operation === "enforcing";
        const request = enforcing ? service.enforcingRequest()
            : {action: "apply-alert-fix", fields: fields, arguments: ["false", "x"]};
        service.actionRequest = request;
        service.actionPreview = {commands: ["x"], revert: null};
        return request;
    }
    function finish(marker) {
        const bad = Object.keys(results).filter(key => !results[key]);
        if (bad.length > 0) {
            console.error(marker + "_FAILED", JSON.stringify(bad));
            Qt.exit(1);
            return;
        }
        console.log(marker + "_OK");
        Qt.quit();
    }
"""

GUARDS_QML = """
import QtQuick
import Quickshell
import qs.core
import "core/SelinuxAlerts.js" as Alerts

ShellRoot {
    id: root

    SelinuxService { id: sameAs;interpreter: "/nonexistent/swayshell-python3" }
    SelinuxService { id: crossed; interpreter: "/nonexistent/swayshell-python3" }
    SelinuxService { id: listed; interpreter: "/nonexistent/swayshell-python3" }
    SelinuxService { id: reloaded; interpreter: "/nonexistent/swayshell-python3" }
    SelinuxService { id: moded; interpreter: "/nonexistent/swayshell-python3" }
    SelinuxService { id: direct; interpreter: "/nonexistent/swayshell-python3" }
    SelinuxService { id: outcomes; interpreter: "/nonexistent/swayshell-python3" }
    SelinuxService { id: rereadBoolean; interpreter: "/nonexistent/swayshell-python3" }
    SelinuxService { id: rereadMode; interpreter: "/nonexistent/swayshell-python3" }
    SelinuxService { id: rereadRestorecon; interpreter: "/nonexistent/swayshell-python3" }
    SelinuxService { id: rereadContext; interpreter: "/nonexistent/swayshell-python3" }
    SelinuxService { id: rereadPort; interpreter: "/nonexistent/swayshell-python3" }
    SelinuxService { id: intervalPermanent; interpreter: "/nonexistent/swayshell-python3" }
    SelinuxService { id: intervalSession; interpreter: "/nonexistent/swayshell-python3" }
    SelinuxService { id: intervalRestorecon; interpreter: "/nonexistent/swayshell-python3" }
    SelinuxService { id: intervalContext; interpreter: "/nonexistent/swayshell-python3" }
    SelinuxService { id: intervalPort; interpreter: "/nonexistent/swayshell-python3" }
    SelinuxService { id: intervalMode; interpreter: "/nonexistent/swayshell-python3" }
    SelinuxService { id: free; interpreter: "/nonexistent/swayshell-python3" }
    SelinuxService { id: whileApplying; interpreter: "/nonexistent/swayshell-python3" }
    SelinuxService { id: whileProcess; interpreter: "/nonexistent/swayshell-python3" }
    SelinuxService { id: whileAction; interpreter: "/nonexistent/swayshell-python3" }
    SelinuxService { id: whileTerminal; interpreter: "/nonexistent/swayshell-python3" }
    SelinuxService { id: booleanGuard; interpreter: "/nonexistent/swayshell-python3" }
    SelinuxService { id: booleanBusy; interpreter: "/nonexistent/swayshell-python3" }
""" + GAP_HELPERS_QML + """
    readonly property var restorecon: ({operation: "restorecon", path: "/srv/web", recursive: false})
    readonly property var context: ({operation: "fcontext", pattern: "/srv/web(/.*)?",
                                     type: "httpd_sys_content_t"})
    readonly property var port: ({operation: "port", protocol: "tcp", port: "8080", type: "http_port_t"})
    readonly property var goodPreview: (%(preview)s)

    // The guard between preview and apply compares the whole request.
    function guardTheRequest() {
        sameAs.applyAlertsParsed(twoSafe());
        sameAs.actionRequest = sameAs.fixRequest(0, 0);
        sameAs.actionPreview = {commands: ["x"], revert: null};
        check("same_other_suggestion", sameAs.applyFix(0, 4) === false);
        sameAs.applyOutput(0, 0, summary("permissive"));
        check("same_enforcing_after_fix", sameAs.applyEnforcing() === false);
        const kept = sameAs.alerts;
        const moved = copy(kept);
        moved[0].suggestions[0] = moved[0].suggestions[4];
        sameAs.alerts = moved;
        check("same_list_moved", sameAs.applyFix(0, 0) === false);
        const relabelled = copy(kept);
        relabelled[0].labelRule = true;
        sameAs.alerts = relabelled;
        check("same_label_rule_changed", sameAs.applyFix(0, 0) === false);
        sameAs.alerts = kept;
        check("same_control", sameAs.applyFix(0, 0) === true);

        crossed.applyOutput(0, 0, summary("permissive"));
        crossed.applyAlertsParsed(twoSafe());
        arm(crossed, {operation: "enforcing"});
        check("same_fix_after_enforcing", crossed.applyFix(0, 0) === false);
        check("same_enforcing_control", crossed.applyEnforcing() === true);
    }

    // A fix preview goes with the list it came from.
    function dropWithTheList() {
        const changes = {
            cleared: () => listed.clearAlerts(),
            failed: () => listed.failAlerts("selinux.read_failed"),
            refused: () => listed.applyAlertsParsed({ok: false, messageKey: "selinux.alerts_unreadable"}),
            replaced: () => listed.applyAlertsParsed(twoSafe()),
        };
        for (const name of Object.keys(changes)) {
            listed.applyAlertsParsed(twoSafe());
            listed.actionRequest = listed.fixRequest(0, 0);
            listed.actionPreview = {commands: ["x"], revert: null};
            check("drop_ready_" + name, listed.actionPreviewReady);
            changes[name]();
            check("drop_" + name, listed.actionRequest === null && listed.actionPreview === null
                && !listed.actionPreviewReady);
            listed.applyAlertsParsed(twoSafe());
            check("drop_no_apply_" + name, listed.applyFix(0, 0) === false);
            // Neither the confirmation of the mode nor a fix that is running is touched.
            listed.applyOutput(0, 0, summary("permissive"));
            arm(listed, {operation: "enforcing"});
            changes[name]();
            check("drop_keeps_mode_" + name, listed.actionRequest !== null && listed.actionPreviewReady);
            listed.clearActionPreview();
            arm(listed, booleanFields);
            listed.actionApplying = true;
            changes[name]();
            check("drop_keeps_running_" + name, listed.actionRequest !== null);
            listed.actionApplying = false;
            listed.clearActionPreview();
        }

        reloaded.applyAlertsParsed(twoSafe());
        arm(reloaded, booleanFields);
        check("reload_started", reloaded.loadAlerts() === true);
        check("reload_drops", reloaded.actionRequest === null && !reloaded.actionPreviewReady);
    }

    // The confirmation of the return to enforcing only stands while the mode is permissive.
    function dropWithTheMode() {
        const changes = {
            enforcing: () => moded.applyOutput(0, 0, summary("enforcing")),
            disabled: () => moded.applyOutput(0, 0, summary("disabled")),
            unavailable: () => moded.applyOutput(0, 0, JSON.stringify({ok: true, status: "unavailable"})),
            unread: () => moded.applyOutput(1, 0, ""),
        };
        for (const name of Object.keys(changes)) {
            moded.applyOutput(0, 0, summary("permissive"));
            arm(moded, {operation: "enforcing"});
            moded.applyOutput(0, 0, summary("permissive"));
            check("mode_keeps_" + name, moded.actionPreviewReady);
            changes[name]();
            check("mode_drops_" + name, moded.actionRequest === null && !moded.actionPreviewReady);
            moded.applyOutput(0, 0, summary("permissive"));
            arm(moded, {operation: "enforcing"});
            moded.actionApplying = true;
            changes[name]();
            check("mode_keeps_running_" + name, moded.actionRequest !== null);
            moded.actionApplying = false;
            moded.clearActionPreview();
        }
        moded.applyOutput(0, 0, summary("permissive"));
        arm(moded, booleanFields);
        moded.applyOutput(0, 0, summary("enforcing"));
        check("mode_keeps_fix", moded.actionPreviewReady);
    }

    // Nothing else can be asked for while a fix runs.
    function refuseWhileApplying() {
        free.applyAlertsParsed(twoSafe());
        free.applyOutput(0, 0, summary("permissive"));
        arm(free, booleanFields);
        const shown = JSON.stringify(free.actionRequest);
        free.actionApplying = true;
        free.requestFixPreview(0, 4);
        free.requestEnforcingPreview();
        check("applying_keeps_preview", JSON.stringify(free.actionRequest) === shown && free.actionPreviewReady
            && !free.actionPreviewLoading);
        free.actionApplying = false;
    }

    function finishedFix(service, fields, code, exitStatus, text) {
        arm(service, booleanFields);
        const enforcing = fields.operation === "enforcing";
        service.actionOk = false;
        service.actionPartial = false;
        service.actionRevert = null;
        service.actionMessageKey = "";
        service.lastAction = {action: enforcing ? "set-enforcing" : "apply-alert-fix", fields: fields,
                              revert: {action: "set-boolean"}};
        service.actionApplying = true;
        service.completeAction(code, exitStatus, text);
    }

    function failures() {
        const applied = %(applied)s;
        const text = JSON.stringify(applied);
        const cases = {
            listed_key: [JSON.stringify({ok: false, messageKey: "selinux.boolean_unchanged"}),
                         "selinux.boolean_unchanged", false],
            foreign_key: [JSON.stringify({ok: false, messageKey: "selinux.title"}), "selinux.read_failed", false],
            truthy_partial: [JSON.stringify({ok: false, messageKey: "selinux.apply_failed", partial: "false"}),
                             "selinux.apply_failed", false],
            partial: [JSON.stringify({ok: false, messageKey: "selinux.apply_failed", partial: true}),
                      "selinux.apply_failed", true],
            wrong_applied_key: [JSON.stringify({ok: true, messageKey: "selinux.port_applied"}),
                                "selinux.interrupted", true],
            unreadable: ["not json", "selinux.interrupted", true],
        };
        for (const name of Object.keys(cases)) {
            finishedFix(outcomes, booleanFields, 0, 0, cases[name][0]);
            check("failure_" + name, !outcomes.actionOk && !outcomes.actionApplying
                && outcomes.actionMessageKey === cases[name][1] && outcomes.actionPartial === cases[name][2]
                && (outcomes.actionRevert !== null) === cases[name][2] && outcomes.actionRequest === null);
        }
        const broken = {
            exit_code: [1, 0, text],
            exit_status: [0, 1, text],
            not_json: [0, 0, "not json"],
            too_long: [0, 0, text + " ".repeat(65536)],
        };
        for (const name of Object.keys(broken)) {
            for (const fields of [booleanFields, {operation: "enforcing"}]) {
                finishedFix(outcomes, fields, broken[name][0], broken[name][1], broken[name][2]);
                check("action_" + name + "_" + fields.operation, !outcomes.actionOk && outcomes.actionPartial
                    && outcomes.actionMessageKey === "selinux.interrupted");
            }
        }
        finishedFix(outcomes, booleanFields, 0, 0, text);
        check("action_control", outcomes.actionOk && !outcomes.actionPartial);

        // What the change may have touched is read again after a failure too.
        const rereads = [
            [rereadBoolean, booleanFields, cases.listed_key[0], false, true],
            [rereadMode, {operation: "enforcing"}, cases.unreadable[0], true, false],
            [rereadRestorecon, restorecon, cases.foreign_key[0], false, false],
            [rereadContext, context, cases.partial[0], false, false],
            [rereadPort, port, cases.foreign_key[0], false, false],
        ];
        for (const entry of rereads) {
            finishedFix(entry[0], entry[1], 0, 0, entry[2]);
            check("reread_" + entry[1].operation, entry[0].loading === entry[3]
                && entry[0].booleansLoading === entry[4] && entry[0].actionRequest === null);
        }
    }

    // A stopped, broken or oversized read or preview is never taken.
    function brokenAnswers() {
        const list = JSON.stringify(answer());
        const reads = {
            exit_code: [1, 0, list], exit_status: [0, 1, list], not_json: [0, 0, "not json"],
            too_long: [0, 0, list + " ".repeat(Alerts.responseLimit)], control: [0, 0, list],
        };
        for (const name of Object.keys(reads)) {
            direct.applyAlertsParsed(twoSafe());
            direct.alertsLoading = true;
            direct.applyAlertsOutput(reads[name][0], reads[name][1], reads[name][2]);
            check("alerts_" + name, name === "control"
                ? direct.alertsStatus === "ok" && direct.alerts.length === 1
                : direct.alertsStatus === "error" && direct.alerts.length === 0 && direct.alertsTotal === 0
                    && direct.alertsMessageKey === "selinux.read_failed");
        }
        const shown = JSON.stringify(goodPreview);
        const sameValue = copy(goodPreview);
        sameValue.revert.value = "on";
        const otherOperation = copy(goodPreview);
        otherOperation.operation = "port";
        const noOperation = copy(goodPreview);
        delete noOperation.operation;
        const previews = {
            exit_code: [1, 0, shown], exit_status: [0, 1, shown], not_json: [0, 0, "not json"],
            too_long: [0, 0, shown + " ".repeat(65536)], same_revert: [0, 0, JSON.stringify(sameValue)],
            other_operation: [0, 0, JSON.stringify(otherOperation)],
            no_operation: [0, 0, JSON.stringify(noOperation)],
            control: [0, 0, shown],
        };
        for (const name of Object.keys(previews)) {
            direct.applyAlertsParsed(twoSafe());
            direct.actionRequest = direct.fixRequest(0, 0);
            direct.actionPreview = null;
            direct.actionPreviewFailed = false;
            direct.actionPreviewMessageKey = "";
            direct.actionPreviewLoading = true;
            direct.completeActionPreview(previews[name][0], previews[name][1], previews[name][2]);
            check("preview_" + name, name === "control" ? direct.actionPreviewReady
                : !direct.actionPreviewReady && direct.actionPreviewFailed
                    && direct.actionPreviewMessageKey === "selinux.read_failed");
        }
    }

    // What the list says reaches the page as it is, and nothing of it survives a failure.
    function listState() {
        const value = answer();
        value.truncated = true;
        value.messageKey = "selinux.alert.more_alerts";
        value.alerts[0].labelRule = true;
        direct.applyAlertsParsed(value);
        check("list_passed", direct.alertsTruncated === true && direct.alertsTotal === 1
            && direct.alertsMessageKey === "selinux.alert.more_alerts");
        check("label_rule_true", direct.fixRequest(0, 0).arguments[0] === "true");
        direct.failAlerts("selinux.timeout");
        check("list_emptied", direct.alerts.length === 0 && direct.alertsTotal === 0 && !direct.alertsTruncated
            && direct.alertsMessageKey === "selinux.timeout" && direct.fixRequest(0, 0) === null);
        direct.applyAlertsParsed(answer());
        check("label_rule_false", direct.fixRequest(0, 0).arguments[0] === "false");

        const list = direct.alerts[0].suggestions;
        check("rejected_reason", list[3].kind === "advanced" && list[3].fields === null
            && list[3].reason === "selinux.alert.reason_rejected");
        check("kept_reasons", list[0].reason === null && list[1].reason === "selinux.alert.reason_program"
            && list[2].reason === "selinux.alert.reason_discarded");
    }

    // Each control of the shape of the list, on an answer that is good but for that one thing.
    function shapes() {
        function parse(change) {
            const value = answer();
            change(value, value.alerts[0]);
            return Alerts.parseAlerts(value);
        }
        function many(count) {
            return value => {
                const first = value.alerts[0];
                value.alerts = [];
                for (let index = 0; index < count; index++)
                    value.alerts.push(Object.assign(copy(first), {id: index}));
                value.total = count;
            };
        }
        const suggestion = (name, value) => (all, alert) => { alert.suggestions[0][name] = value; };
        const field = (name, value) => (all, alert) => { alert[name] = value; };
        const top = (name, value) => all => { all[name] = value; };
        const refused = {
            ok: top("ok", false), status: top("status", "error"), message_key: top("messageKey", "selinux.title"),
            total: top("total", 2), truncated: top("truncated", "no"), alerts_201: many(201),
            id: field("id", 7), label_rule: field("labelRule", "true"),
            suggestions_21: (all, alert) => { alert.suggestions = new Array(21).fill(alert.suggestions[1]); },
            source: field("source", "a".repeat(513)), permission: field("permission", "a".repeat(129)),
            class_name: field("class", "a".repeat(129)), target: field("target", "a".repeat(1025)),
            advice: field("advice", "a".repeat(801)), source_type: field("source", 1),
            plugin: field("plugin", "a".repeat(129)), first_seen: field("firstSeen", 1),
            last_seen: field("lastSeen", "a".repeat(129)),
            count_negative: field("count", -1), count_fraction: field("count", 1.5),
            count_huge: field("count", 1000000000), count_text: field("count", "2"),
            confidence_low: field("confidence", -1), confidence_high: field("confidence", 101),
            confidence_text: field("confidence", "5"),
            kind: suggestion("kind", "other"), normalizations_type: suggestion("normalizations", "x"),
            normalizations_9: suggestion("normalizations", new Array(9).fill("selinux.alert.norm_quotes")),
            normalizations_key: suggestion("normalizations", ["selinux.title"]),
            reason_key: suggestion("reason", "selinux.title"), reason_type: suggestion("reason", 1),
            original_type: suggestion("original", 1), original_long: suggestion("original", "a".repeat(8193)),
        };
        for (const name of Object.keys(refused))
            check("shape_" + name, parse(refused[name]) === null);
        const taken = {
            untouched: () => {}, alerts_200: many(200), more_alerts: top("messageKey", "selinux.alert.more_alerts"),
            more_suggestions: top("messageKey", "selinux.alert.more_suggestions"),
            suggestions_20: (all, alert) => { alert.suggestions = new Array(20).fill(alert.suggestions[1]); },
            source: field("source", "a".repeat(512)), permission: field("permission", "a".repeat(128)),
            class_name: field("class", "a".repeat(128)), target: field("target", "a".repeat(1024)),
            advice: field("advice", "a".repeat(800)), plugin: field("plugin", "a".repeat(128)),
            last_seen: field("lastSeen", null), count_null: field("count", null),
            count_top: field("count", 999999999), confidence_null: field("confidence", null),
            confidence_zero: field("confidence", 0), confidence_top: field("confidence", 100),
            normalizations_8: suggestion("normalizations", new Array(8).fill("selinux.alert.norm_quotes")),
            original_top: suggestion("original", "a".repeat(8192)),
        };
        for (const name of Object.keys(taken))
            check("taken_" + name, parse(taken[name]) !== null);
    }

    // The five operations through every pure helper of a fix.
    function operations() {
        const table = {
            permanent: {fields: booleanFields, key: "selinux.boolean_applied", seconds: 160,
                steps: [["setsebool", ["-P", "virt_use_usb", "on"]]],
                revert: {action: "set-boolean", name: "virt_use_usb", value: "off", scope: "permanent"},
                wrong: [{value: "on"}, {scope: "session"}, {name: "other"}, {action: "set-port"}, {value: "no"}]},
            session: {fields: {operation: "boolean", name: "virt_use_usb", value: "off", persistent: false},
                key: "selinux.boolean_applied", seconds: 75, steps: [["setsebool", ["virt_use_usb", "off"]]],
                revert: {action: "set-boolean", name: "virt_use_usb", value: "on", scope: "session"},
                wrong: [{value: "off"}, {scope: "permanent"}]},
            single: {fields: restorecon, key: "selinux.relabel_applied", seconds: 300,
                steps: [["restorecon", ["/srv/web"]]], revert: null, wrong: []},
            recursive: {fields: {operation: "restorecon", path: "/srv/web", recursive: true},
                key: "selinux.relabel_applied", seconds: 300, steps: [["restorecon", ["-R", "/srv/web"]]],
                revert: null, wrong: []},
            context: {fields: context, key: "selinux.context_relabeled", seconds: 470,
                steps: [["semanage", ["fcontext", "-a", "-t", "httpd_sys_content_t", "/srv/web(/.*)?"]],
                        ["restorecon", ["-R", "/srv/web"]]],
                revert: {action: "remove-context", pattern: "/srv/web(/.*)?"},
                wrong: [{pattern: "/srv/other(/.*)?"}, {action: "set-context"}]},
            port: {fields: port, key: "selinux.port_applied", seconds: 160,
                steps: [["semanage", ["port", "-a", "-t", "http_port_t", "-p", "tcp", "8080"]]],
                revert: {action: "remove-port", protocol: "tcp", port: "8080"},
                wrong: [{port: "8081"}, {protocol: "udp"}, {action: "set-port"}]},
        };
        for (const name of Object.keys(table)) {
            const row = table[name];
            const extra = Object.assign({extra: "x"}, row.fields);
            const clean = Alerts.fieldsOf(extra);
            check("fields_" + name, clean !== null && clean.extra === undefined
                && Object.keys(clean).length === Object.keys(row.fields).length
                && Object.keys(row.fields).every(key => clean[key] === row.fields[key]));
            check("steps_" + name, same(Alerts.stepsOf(row.fields), row.steps));
            check("applied_key_" + name, Alerts.appliedKeyOf(row.fields) === row.key);
            check("seconds_" + name, Alerts.deadlineSeconds(row.fields) === row.seconds);
            check("revert_none_" + name, Alerts.revertMatches(null, row.fields));
            if (row.revert !== null)
                check("revert_" + name, Alerts.revertMatches(row.revert, row.fields));
            else
                check("revert_refused_" + name, !Alerts.revertMatches({action: "relabel", path: "/srv/web",
                                                                        scope: "single"}, row.fields));
            for (const change of row.wrong)
                check("revert_wrong_" + name + JSON.stringify(change),
                      !Alerts.revertMatches(Object.assign({}, row.revert, change), row.fields));
        }
        const mode = {operation: "enforcing"};
        check("enforcing_helpers", same(Alerts.stepsOf(mode), [["setenforce", ["1"]]])
            && Alerts.appliedKeyOf(mode) === "selinux.enforcing_applied" && Alerts.deadlineSeconds(mode) === 75
            && !Alerts.revertMatches({action: "set-enforcing"}, mode));
        const unknown = {operation: "chcon"};
        check("unknown_operation", Alerts.fieldsOf(unknown) === null && Alerts.stepsOf(unknown).length === 0
            && Alerts.appliedKeyOf(unknown) === "" && !Alerts.revertMatches({action: "set-boolean"}, unknown));
        const bad = [
            Object.assign({}, booleanFields, {persistent: 1}), Object.assign({}, booleanFields, {value: "1"}),
            Object.assign({}, booleanFields, {name: "-P"}), Object.assign({}, restorecon, {recursive: "yes"}),
            Object.assign({}, restorecon, {path: "/etc/shadow"}), Object.assign({}, context, {type: "shadow_t"}),
            Object.assign({}, context, {pattern: "/etc(/.*)?"}), Object.assign({}, port, {protocol: "icmp"}),
            Object.assign({}, port, {port: "0"}), Object.assign({}, port, {type: "shadow_t"}),
        ];
        bad.forEach((fields, index) => check("bad_fields_" + index, Alerts.fieldsOf(fields) === null));
    }

    function intervals() {
        check("default_limits", free.alertsTimeoutMs === 90000 && free.actionPreviewTimeoutMs === 30000
            && free.actionMarginMs === 35000);
        const rows = [
            [intervalPermanent, booleanFields, 195000],
            [intervalSession, Object.assign({}, booleanFields, {persistent: false}), 110000],
            [intervalRestorecon, restorecon, 335000], [intervalContext, context, 505000],
            [intervalPort, port, 195000], [intervalMode, {operation: "enforcing"}, 110000],
        ];
        intervalMode.applyOutput(0, 0, summary("permissive"));
        rows.forEach((row, index) => {
            const request = arm(row[0], row[1]);
            check("interval_" + index, row[0].applyActionRequest(request) === true
                && row[0].actionDeadlineMs === row[2]);
        });
    }

    // One change at a time, whatever is running.
    function exclusion() {
        const sleeper = %(sleeper)s;
        let request = arm(whileApplying, booleanFields);
        whileApplying.applying = true;
        check("guard_applying", whileApplying.applyActionRequest(request) === false);
        whileApplying.applying = false;
        check("guard_applying_control", whileApplying.applyActionRequest(request) === true);

        const busy = [[whileProcess, "apply"], [whileAction, "action"], [whileTerminal, "terminal"]];
        for (const entry of busy) {
            request = arm(entry[0], booleanFields);
            entry[0].testRun(entry[1], sleeper);
            check("guard_started_" + entry[1], entry[0].testRunning(entry[1]) && !entry[0].applying
                && !entry[0].actionApplying);
            check("guard_" + entry[1], entry[0].applyActionRequest(request) === false);
            entry[0].testStop(entry[1]);
        }

        booleanGuard.previewResult = {name: "virt_use_usb", value: "on", scope: "permanent", command: "x",
                                      previousValue: "off"};
        booleanGuard.lastRequest = {name: "virt_use_usb", value: "on", scope: "permanent"};
        booleanGuard.applyMessageKey = "selinux.apply_failed";
        check("guard_retry_offered", booleanGuard.canRetryInTerminal);
        booleanGuard.actionApplying = true;
        check("guard_retry", !booleanGuard.canRetryInTerminal
            && booleanGuard.retryInTerminal("virt_use_usb", "on", "permanent") === false);
        check("guard_boolean", booleanGuard.applyBoolean("virt_use_usb", "on", "permanent") === false);
        booleanGuard.actionApplying = false;
        check("guard_boolean_control", booleanGuard.applyBoolean("virt_use_usb", "on", "permanent") === true);

        // The process of a fix may outlive `actionApplying`: it blocks the boolean change by itself.
        booleanBusy.previewResult = booleanGuard.previewResult;
        booleanBusy.testRun("action", sleeper);
        check("guard_boolean_process_started", booleanBusy.testRunning("action") && !booleanBusy.actionApplying
            && booleanBusy.previewMatches("virt_use_usb", "on", "permanent"));
        check("guard_boolean_process", booleanBusy.applyBoolean("virt_use_usb", "on", "permanent") === false);
        booleanBusy.testStop("action");
    }

    function start() {
        const steps = [guardTheRequest, dropWithTheList, dropWithTheMode, refuseWhileApplying, failures,
                       brokenAnswers, listState, shapes, operations, intervals, exclusion];
        steps.forEach((step, index) => {
            step();
            check("step_" + index, true);
        });
        finish("GUARDS_QML");
    }

    Timer { interval: 0; running: true; onTriggered: root.start() }
    // A step that throws never reaches finish().
    Timer { interval: 20000; running: true; onTriggered: { console.error("GUARDS_QML_STUCK"); Qt.exit(1); } }
}
"""

PROCESS_QML = """
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root

    SelinuxService { id: slowAlerts; interpreter: %(python)s; helper: %(slow)s; alertsTimeoutMs: 300 }
    SelinuxService { id: slowPreview; interpreter: %(python)s; helper: %(slow)s; actionPreviewTimeoutMs: 300 }
    SelinuxService { id: slowBoolean; interpreter: %(python)s; helper: %(slow)s; actionMarginMs: 300 }
    SelinuxService { id: slowMode; interpreter: %(python)s; helper: %(slow)s; actionMarginMs: 300 }
    SelinuxService { id: exitAlerts; interpreter: %(python)s; helper: %(failing)s }
    SelinuxService { id: exitPreview; interpreter: %(python)s; helper: %(failing)s }
    SelinuxService { id: exitAction; interpreter: %(python)s; helper: %(failing)s }
    SelinuxService { id: noAlerts; interpreter: "/nonexistent/swayshell-python3"; alertsTimeoutMs: 300 }
    SelinuxService { id: noPreview; interpreter: "/nonexistent/swayshell-python3"; actionPreviewTimeoutMs: 300 }
    SelinuxService { id: noFix; interpreter: "/nonexistent/swayshell-python3"; actionMarginMs: 300 }
    SelinuxService { id: noMode; interpreter: "/nonexistent/swayshell-python3"; actionMarginMs: 300 }
    SelinuxService { id: restartNow; interpreter: %(python)s; helper: %(restart)s }
    SelinuxService { id: restartLater; interpreter: %(python)s; helper: %(restart)s }
    SelinuxService { id: refusedMidway; interpreter: %(python)s; helper: %(restart)s; actionPreviewTimeoutMs: 1500 }
    SelinuxService { id: clearedMidway; interpreter: %(python)s; helper: %(restart)s; actionPreviewTimeoutMs: 1500 }
""" + GAP_HELPERS_QML + """
    readonly property string secondCommand: "/usr/bin/pkexec /usr/sbin/%(second)s"

    function runFix(service, fields) {
        const request = arm(service, fields);
        return service.applyActionRequest(request) === true && service.actionApplying;
    }

    function start() {
        check("slow_alerts_started", slowAlerts.loadAlerts() === true);
        // A fix on screen goes when the read it was asked from times out.
        arm(slowAlerts, booleanFields);

        slowPreview.applyAlertsParsed(answer());
        slowPreview.requestFixPreview(0, 0);

        check("slow_boolean_started", runFix(slowBoolean, booleanFields));
        slowMode.applyOutput(0, 0, summary("permissive"));
        check("slow_mode_started", runFix(slowMode, {operation: "enforcing"}));

        check("exit_alerts_started", exitAlerts.loadAlerts() === true);
        exitPreview.applyAlertsParsed(answer());
        exitPreview.requestFixPreview(0, 0);
        check("exit_action_started", runFix(exitAction, booleanFields));

        noAlerts.loadAlerts();
        noPreview.applyAlertsParsed(answer());
        noPreview.requestFixPreview(0, 0);
        runFix(noFix, booleanFields);
        noMode.applyOutput(0, 0, summary("permissive"));
        runFix(noMode, {operation: "enforcing"});

        restartNow.applyAlertsParsed(twoSafe());
        restartNow.requestFixPreview(0, 0);
        restartNow.requestFixPreview(0, 4);
        restartLater.applyAlertsParsed(twoSafe());
        restartLater.requestFixPreview(0, 0);
        refusedMidway.applyAlertsParsed(twoSafe());
        refusedMidway.requestFixPreview(0, 0);
        refusedMidway.requestFixPreview(0, 9);
        clearedMidway.applyAlertsParsed(twoSafe());
        clearedMidway.requestFixPreview(0, 0);
        clearedMidway.clearActionPreview();
    }

    function settled() {
        return !slowAlerts.alertsLoading && !slowPreview.actionPreviewLoading && !slowBoolean.actionApplying
            && slowBoolean.booleansStatus === "ok" && !slowMode.actionApplying && slowMode.mode === "enforcing"
            && !exitAlerts.alertsLoading && !exitPreview.actionPreviewLoading && !exitAction.actionApplying
            && restartNow.actionPreviewReady && restartLater.actionPreviewReady;
    }

    function tick() {
        ticks++;
        // The first preview is already running by now: the second request has to stop it.
        if (ticks === 8)
            restartLater.requestFixPreview(0, 4);
        // Past every limit of this program, so nothing that should be stopped can still fire.
        if (ticks < 120 || (!settled() && ticks <= 600))
            return;
        check("settled", settled());

        check("slow_alerts", slowAlerts.alertsStatus === "error" && slowAlerts.alertsMessageKey === "selinux.timeout"
            && slowAlerts.actionRequest === null);
        slowAlerts.applyAlertsOutput(0, 0, JSON.stringify(answer()));
        check("late_alerts", slowAlerts.alertsStatus === "error" && slowAlerts.alerts.length === 0);

        check("slow_preview", slowPreview.actionPreviewFailed && !slowPreview.actionPreviewReady
            && slowPreview.actionPreviewMessageKey === "selinux.timeout" && slowPreview.applyFix(0, 0) === false);
        slowPreview.completeActionPreview(0, 0, JSON.stringify(%(preview)s));
        check("late_preview", !slowPreview.actionPreviewReady
            && slowPreview.actionPreviewMessageKey === "selinux.timeout");

        check("slow_boolean", slowBoolean.actionMessageKey === "selinux.timeout" && slowBoolean.actionPartial
            && slowBoolean.actionRequest === null && slowBoolean.booleans.length === 1);
        slowBoolean.completeAction(0, 0, JSON.stringify(%(applied)s));
        check("late_action", !slowBoolean.actionOk && slowBoolean.actionMessageKey === "selinux.timeout");
        check("slow_mode", slowMode.actionMessageKey === "selinux.timeout" && slowMode.actionPartial
            && slowMode.actionRequest === null);

        check("exit_alerts", exitAlerts.alertsStatus === "error"
            && exitAlerts.alertsMessageKey === "selinux.read_failed");
        check("exit_preview", !exitPreview.actionPreviewReady
            && exitPreview.actionPreviewMessageKey === "selinux.read_failed");
        check("exit_action", !exitAction.actionOk && exitAction.actionPartial
            && exitAction.actionMessageKey === "selinux.interrupted");

        check("no_alerts", !noAlerts.alertsLoading && noAlerts.alertsStatus === "error"
            && noAlerts.alertsMessageKey === "selinux.read_failed");
        check("no_preview", !noPreview.actionPreviewLoading && noPreview.actionPreviewFailed
            && noPreview.actionPreviewMessageKey === "selinux.read_failed");
        check("no_fix", !noFix.actionApplying && !noFix.actionOk && !noFix.actionPartial
            && noFix.actionRevert === null && noFix.actionMessageKey === "selinux.apply_failed");
        check("no_mode", !noMode.actionApplying && !noMode.actionPartial
            && noMode.actionMessageKey === "selinux.mode_failed");

        [restartNow, restartLater].forEach((service, index) => {
            check("restart_" + index, service.actionPreviewReady
                && service.actionPreview.commands[0] === secondCommand
                && service.actionRequest.arguments[1] === "%(second)s");
        });
        check("refused_midway", !refusedMidway.actionPreviewReady && !refusedMidway.actionPreviewLoading
            && refusedMidway.actionPreviewMessageKey === "selinux.alert_not_applicable");
        check("cleared_midway", clearedMidway.actionRequest === null && clearedMidway.actionPreview === null
            && !clearedMidway.actionPreviewLoading && !clearedMidway.actionPreviewFailed
            && clearedMidway.actionPreviewMessageKey === "");
        ticker.stop();
        finish("PROCESS_QML");
    }

    Timer { interval: 0; running: true; onTriggered: { root.start(); ticker.start(); } }
    Timer { id: ticker; interval: 25; repeat: true; onTriggered: root.tick() }
}
"""

# Closing the window stops the reads of the real service: the processes it killed say nothing when
# they end, whether the window stays closed or is opened again before they do.
CLOSE_READS_QML = """
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root

    SelinuxService { id: real; interpreter: %(python)s; helper: %(slow)s }
    SecurityWindow { id: win; selinux: real }
""" + GAP_HELPERS_QML + """
    property int phase: 0

    function kept() {
        return !real.loading && !real.booleansLoading && real.status === "ok" && real.mode === "permissive"
            && real.messageKey === "" && real.booleansStatus === "ok" && real.booleans.length === 1
            && real.booleansMessageKey === "";
    }

    function startReads() {
        win.openOn(null, "selinux");
        win.selectPage("booleans");
        check("reading_" + phase, real.loading && real.booleansLoading);
    }

    function tick() {
        ticks++;
        if (ticks > 400) {
            check("timed_out_" + phase, false);
        } else if (phase === 4) {
            // Closed and opened again before the stopped processes have ended: both reads follow.
            if (!real.testReadsStarted())
                return;
            win.close();
            real.helper = %(answering)s;
            win.openOn(null, "booleans");
            win.selectPage("selinux");
            check("reread_waits", real.loading && real.booleansLoading);
            phase++;
            return;
        } else if (phase === 5) {
            if (real.loading || real.booleansLoading || real.testReadsRunning())
                return;
            check("reread_answers", real.status === "ok" && real.mode === "enforcing"
                && real.booleansStatus === "ok" && real.booleans.length === 0);
        } else if (phase %% 2 === 0) {
            // Both processes are running before the window closes.
            if (!real.testReadsStarted())
                return;
            win.close();
            // The second time it is opened and closed again before the processes have ended: the
            // reads that were waiting for them never start.
            if (phase === 2) {
                win.openOn(null, "booleans");
                win.selectPage("selinux");
                check("waiting", real.loading && real.booleansLoading);
                win.close();
            }
            phase++;
            return;
        } else {
            if (real.testReadsRunning())
                return;
            check("kept_" + phase, kept());
            phase++;
            startReads();
            return;
        }
        ticker.stop();
        finish("CLOSE_READS_QML");
    }

    Timer {
        interval: 0
        running: true
        onTriggered: {
            real.applyParsed(JSON.parse(summary("permissive")));
            real.applyBooleansParsed(%(booleans)s);
            root.startReads();
            ticker.start();
        }
    }
    Timer { id: ticker; interval: 25; repeat: true; onTriggered: root.tick() }
}
"""

# Processes that do not go when they are killed (as one in uninterruptible sleep): the new read that
# waits for them still ends at its time limit.
STUCK_QML = """
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root

    SelinuxService {
        id: selinux
        interpreter: %(python)s; helper: %(sleeper)s; timeoutMs: 1500; actionPreviewTimeoutMs: 1500
    }
    SelinuxContextsService { id: contexts; interpreter: %(python)s; helper: %(sleeper)s; timeoutMs: 1500 }
    FirewallService { id: firewall; helper: %(sleeper)s }
    SpeedTest { id: speed; ifname: "lo"; phaseTimeoutMs: 1500 }
""" + GAP_HELPERS_QML + """
    property int phase: 0
    readonly property var all: [selinux, contexts, firewall, speed]

    function ask() {
        selinux.refresh();
        selinux.loadBooleans();
        selinux.requestPreview("virt_use_usb", "on", "session");
        selinux.requestActionPreview({action: "set-enforcing", arguments: [], fields: {}}, "");
        contexts.requestPreview({action: "relabel", path: "/srv/www", scope: "single"});
        firewall.requestPreview({kind: "test"});
    }
    function loading() {
        return [selinux.loading, selinux.booleansLoading, selinux.previewLoading, selinux.actionPreviewLoading,
                contexts.previewLoading, firewall.previewLoading];
    }
    function processes() {
        return all.reduce((list, item) => list.concat(item.testProcesses()), []);
    }
    function stopAll() {
        selinux.stopProcess();
        selinux.stopBooleans();
        selinux.clearPreview();
        selinux.clearActionPreview();
        contexts.clearPreview();
        firewall.clearPreview();
    }

    function tick() {
        ticks++;
        if (ticks > 240) {
            check("timed_out_" + phase + "_" + JSON.stringify(loading()) + speed.state, false);
        } else if (phase === 0) {
            if (!processes().every(item => Number(item.processId) > 0))
                return;
            all.forEach(item => item.testUnkillable = true);
            stopAll();
            ask();
            check("speed_waits", speed.start() && speed.pendingRestart);
            check("all_wait", loading().every(Boolean));
            phase = 1;
            return;
        } else if (phase === 1) {
            if (loading().some(Boolean) || speed.state === "latency")
                return;
            check("summary_limit", selinux.status === "error" && selinux.messageKey === "selinux.timeout");
            check("booleans_limit", selinux.booleansMessageKey === "selinux.timeout");
            check("preview_limit", selinux.previewMessageKey === "selinux.timeout");
            check("action_limit", selinux.actionPreviewMessageKey === "selinux.timeout");
            check("contexts_limit", contexts.previewMessageKey === "selinux.timeout");
            check("firewall_limit", firewall.previewFailed);
            check("speed_limit", speed.state === "error" && !speed.pendingRestart);
            // Past its limit a read is not replaced while the old one is still there.
            check("no_second_wait", !selinux.refresh() && !selinux.loadBooleans());
            all.forEach(item => item.testUnkillable = false);
            stopAll();
            speed.testKill();
            phase = 2;
            return;
        } else {
            if (processes().some(item => item.running))
                return;
            // The old processes are gone: nothing that gave up starts late.
            check("nothing_late", !loading().some(Boolean) && speed.state === "error");
        }
        ticker.stop();
        finish("STUCK_QML");
    }

    Timer {
        interval: 0
        running: true
        onTriggered: {
            root.ask();
            speed.testProbe([%(python)s, %(sleeper)s]);
            ticker.start();
        }
    }
    Timer { id: ticker; interval: 50; repeat: true; onTriggered: root.tick() }
}
"""


def unkillable(line, processes):
    """Patch of a kill function: `testUnkillable` leaves the process as one the kernel cannot end."""
    return ("    " + line, "    property bool testUnkillable: false\n"
            "    function testProcesses(): var { return [" + processes + "]; }\n    " + line
            + " && !testUnkillable")


# Access for the tests to the processes and the Timer the service keeps to itself.
SERVICE_HOOKS = ("    function stopAction(): void {", """    readonly property int actionDeadlineMs: actionDeadline.interval
    function testTarget(which: string): var {
        return which === "apply" ? applyProcess : which === "action" ? actionProcess : terminal;
    }
    function testRun(which: string, command: var): void {
        const target = testTarget(which);
        target.command = command;
        target.running = true;
    }
    function testRunning(which: string): bool { return testTarget(which).running; }
    function testStop(which: string): void { killProcess(testTarget(which)); }

    function stopAction(): void {""")


class SelinuxQmlTests(QuickshellCase):
    def gap_values(self):
        return {"answer": json.dumps(ALERTS_ANSWER), "second": BOOLEAN_ON, "preview": json.dumps(USB_PREVIEW),
                "applied": json.dumps(USB_APPLIED), "python": json.dumps(sys.executable)}

    def test_alerts_service_guards_shapes_and_operations(self):
        values = {**self.gap_values(), "sleeper": json.dumps([sys.executable, "-c", "import time; time.sleep(20)"])}
        # Nothing here may reach systemd-run even if a guard is broken.
        patches = {"SelinuxService.qml": [
            SERVICE_HOOKS,
            ('terminal.command = ["/usr/bin/systemd-run", "--user"', 'terminal.command = ["/usr/bin/true", "--user"'),
        ]}
        self.run_qml(GUARDS_QML % values, "GUARDS_QML_OK", patches=patches)

    def test_alerts_service_processes_and_time_limits(self):
        def build(base):
            slow = base / "slow_reads.py"
            slow.write_text(
                "import json\nimport sys\nimport time\n"
                "answers = json.loads(" + repr(json.dumps({"summary": ENFORCING_SUMMARY, "booleans": ONE_BOOLEAN}))
                + ")\n"
                "if sys.argv[1] in answers:\n    print(json.dumps(answers[sys.argv[1]]))\n"
                "else:\n    time.sleep(30)\n",
                encoding="utf-8",
            )
            # Every answer is good and the exit status is not.
            failing = base / "failing.py"
            failing.write_text(
                alerts_helper(base / "failing.log", {
                    "alerts": ALERTS_ANSWER, "preview-apply-alert-fix": USB_PREVIEW, "apply-alert-fix": USB_APPLIED,
                    "booleans": ONE_BOOLEAN,
                }) + "sys.exit(3)\n",
                encoding="utf-8",
            )
            # The preview of the suggestion it was given; the first one answers late.
            restart = base / "restart.py"
            restart.write_text(
                "import json\nimport sys\nimport time\n"
                "original = sys.argv[3]\n"
                "if 'virt_use_usb' in original:\n    time.sleep(0.6)\n"
                "name = original.split()[-2]\n"
                "command = '/usr/bin/pkexec /usr/sbin/' + original\n"
                "print(json.dumps({'ok': True, 'messageKey': '', 'operation': 'boolean', 'command': command,\n"
                "                  'commands': [command], 'previousValue': 'off',\n"
                "                  'revert': {'action': 'set-boolean', 'name': name, 'value': 'off',\n"
                "                             'scope': 'permanent'}}))\n",
                encoding="utf-8",
            )
            return PROCESS_QML % {**self.gap_values(), "slow": json.dumps(str(slow)),
                                  "failing": json.dumps(str(failing)), "restart": json.dumps(str(restart))}

        # The limits of the helper are minutes: only the margin remains. The Timers and kills are real.
        short = {"SelinuxService.qml": [
            ("actionDeadline.interval = Alerts.deadlineSeconds(request.fields) * 1000 + actionMarginMs;",
             "actionDeadline.interval = actionMarginMs;"),
        ]}
        self.run_qml(build, "PROCESS_QML_OK", patches=short)

    def test_alerts_page_reads_and_changes_only_after_confirmation(self):
        def build(base):
            script = base / "sleeping_helper.py"
            script.write_text("import time\ntime.sleep(20)\n", encoding="utf-8")
            # Ends by itself with a valid list: what a read dropped by the closing window may still say.
            brief = base / "brief_helper.py"
            brief.write_text("import json, time\ntime.sleep(0.8)\nprint(json.dumps({\n"
                             f'    "ok": True, "messageKey": "", "command": {PERMISSIVE_COMMAND!r},\n'
                             '    "domains": [{"name": "late_t", "kind": "builtin"}]}))\n',
                             encoding="utf-8")
            return ALERTS_VIEW_QML % {
                "python": json.dumps(sys.executable), "helper": json.dumps(str(script)),
                "brief": json.dumps(str(brief)), "page": json.dumps(PAGE_ALERTS), "read": READ_COMMAND,
                "permissive": PERMISSIVE_COMMAND, "max_domains": selinux_lib.MAX_PERMISSIVE_DOMAINS,
                "install": INSTALL_ALERTS, "usb": USB_FIX, "command": USB_COMMAND, "enforce": ENFORCE_COMMAND,
                "hostile": HOSTILE,
            }

        # The clipboard of the test keeps what was copied instead of the one of the session. Nothing here
        # may open a terminal on the real machine even if a guard is broken (the retry of a boolean and of
        # a context goes through systemd-run, and the helper of the test only sleeps: it never reaches
        # pkexec), so both terminals are swapped for /usr/bin/true.
        no_terminal = ('terminal.command = ["/usr/bin/systemd-run", "--user"',
                       'terminal.command = ["/usr/bin/true", "--user"')
        recorded = {"Clipboard.qml": [
            ("    function copy(text: string): void {\n        Quickshell.clipboardText = text;",
             ("    property var copied: []\n    function copy(text: string): void {\n"
              "        copied = copied.concat([text]);")),
        ], "SelinuxService.qml": [no_terminal], "SelinuxContextsService.qml": [no_terminal]}
        self.run_qml(build, "ALERTS_VIEW_QML_OK", patches=recorded)

    def test_alerts_page_keeps_its_result_and_focus_and_runs_the_package_terminal_safely(self):
        def build(base):
            script = base / "sleeping_helper.py"
            script.write_text("import time\ntime.sleep(20)\n", encoding="utf-8")
            # Ends as the prompt of the terminal does when the installation is cancelled.
            cancelled = base / "cancelled.sh"
            prompt = runpy.run_path(str(CORE / "terminal_prompt.py"))
            cancelled.write_text(f"#!/bin/sh\nexit {prompt['CANCELLED']}\n", encoding="utf-8")
            cancelled.chmod(0o700)
            # And as it does when the installation itself is stopped.
            interrupted = base / "interrupted.sh"
            interrupted.write_text(f"#!/bin/sh\nexit {prompt['INTERRUPTED']}\n", encoding="utf-8")
            interrupted.chmod(0o700)
            # And as foot does when it had to kill that program.
            killed = base / "killed.sh"
            killed.write_text(f"#!/bin/sh\nexit {prompt['KILLED']}\n", encoding="utf-8")
            killed.chmod(0o700)
            return ALERTS_FOLLOW_QML % {
                "python": json.dumps(sys.executable), "helper": json.dumps(str(script)),
                "enforce": ENFORCE_COMMAND, "cancelled": json.dumps(str(cancelled)),
                "interrupted": json.dumps(str(interrupted)), "killed": json.dumps(str(killed)),
            }

        # The terminal of the test never reaches systemd-run: its launcher is a property.
        patches = {"SelinuxService.qml": [SERVICE_HOOKS], "SelinuxPackageTerminal.qml": [
            ("    property var selinux: null\n",
             '    property var selinux: null\n    property string launcher: "/nonexistent/systemd-run"\n'),
            ('["/usr/bin/systemd-run", "--user"', '[root.launcher, "--user"'),
        ]}
        self.run_qml(build, "ALERTS_FOLLOW_QML_OK", patches=patches)

    def test_a_read_that_waits_for_a_stuck_one_has_a_time_limit(self):
        def build(base):
            sleeper = base / "sleeper.py"
            sleeper.write_text("import time\ntime.sleep(20)\n", encoding="utf-8")
            return STUCK_QML % {**self.gap_values(), "sleeper": json.dumps(str(sleeper))}

        kill = "function killProcess(target: var): void {\n        if (target.running"
        patches = {
            "SelinuxService.qml": [
                unkillable(kill, "process, booleansProcess, previewProcess, actionPreviewProcess")],
            "SelinuxContextsService.qml": [unkillable(kill, "previewProcess")],
            "FirewallService.qml": [
                ("readonly property string helper:", "property string helper:"),
                unkillable("function previewStop(): void {\n        if (previewProcess.running", "previewProcess"),
                ("if (!action || !active", ('if (action && action.kind === "test")\n            return ["test"];\n'
                                            "        if (!action || !active")),
                ("interval: 10000", "interval: 1500"),
            ],
            "SpeedTest.qml": [
                ("    function stopProcess(proc) {\n        if (!proc || !proc.running)",
                 ("    property bool testUnkillable: false\n"
                  "    function testProcesses() { return [mainProbe]; }\n"
                  "    function testProbe(command) { mainProbe.command = command; mainProbe.running = true; }\n"
                  "    function testKill() { stopProcess(mainProbe); }\n"
                  "    function stopProcess(proc) {\n        if (!proc || !proc.running || testUnkillable)")),
            ],
        }
        self.run_qml(build, "STUCK_QML_OK", patches=patches)

    def test_closing_the_window_during_a_read_keeps_the_last_good_state(self):
        def build(base):
            script = base / "sleeping_helper.py"
            script.write_text("import time\ntime.sleep(20)\n", encoding="utf-8")
            answering = base / "answering_helper.py"
            answering.write_text(
                "import json\nimport sys\n"
                "answer = {'ok': True, 'status': 'ok', 'messageKey': ''}\n"
                "if sys.argv[1] == 'summary':\n"
                "    answer.update(mode='enforcing', policy='targeted', configMode='enforcing')\n"
                "else:\n    answer['booleans'] = []\n"
                "print(json.dumps(answer))\n",
                encoding="utf-8",
            )
            return CLOSE_READS_QML % {**self.gap_values(), "slow": json.dumps(str(script)),
                                      "answering": json.dumps(str(answering)),
                                      "booleans": json.dumps(ONE_BOOLEAN)}

        hooks = ("    function stopAction(): void {", """    function testReadsStarted(): bool {
        return process.running && booleansProcess.running && !starting && !booleansStarting;
    }
    function testReadsRunning(): bool { return process.running || booleansProcess.running; }

    function stopAction(): void {""")
        self.run_qml(build, "CLOSE_READS_QML_OK", patches={"SelinuxService.qml": [hooks]})

    def test_port_fix_of_an_alert_drops_the_cached_port_rules(self):
        def build(base):
            script = base / "sleeping_helper.py"
            script.write_text("import time\ntime.sleep(20)\n", encoding="utf-8")
            fix = alert_suggestion("safe", "semanage port -a -t http_port_t -p tcp 8080",
                                   {"operation": "port", "protocol": "tcp", "port": "8080", "type": "http_port_t"})
            alerts = {**ALERTS_ANSWER, "alerts": [{**ALERTS_ANSWER["alerts"][0], "suggestions": [fix]}]}
            return PORT_CACHE_QML % {"python": json.dumps(sys.executable), "helper": json.dumps(str(script)),
                                     "alerts": json.dumps(alerts)}

        sent = ("    function stopAction(): void {", """    function testPreviewArguments(): string {
        return JSON.stringify(actionPreviewProcess.command.slice(3));
    }
    function testActionArguments(): string { return JSON.stringify(actionProcess.command.slice(3)); }
    function testActionRunning(): bool { return actionProcess.running; }

    function stopAction(): void {""")
        self.run_qml(build, "PORT_CACHE_QML_OK", patches={"SelinuxService.qml": [sent]})

    def test_alerts_service_keeps_what_is_left_to_do_after_an_uncertain_fix(self):
        def build(base):
            script = base / "slow_helper.py"
            script.write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
            return OUTCOMES_QML % {"python": json.dumps(sys.executable), "slow": json.dumps(str(script))}

        # The limits of the helper are minutes: only the margin remains. The Timer and the kill are real.
        short = {"SelinuxService.qml": [
            ("actionDeadline.interval = Alerts.deadlineSeconds(request.fields) * 1000 + actionMarginMs;",
             "actionDeadline.interval = actionMarginMs;"),
        ]}
        self.run_qml(build, "OUTCOMES_QML_OK", patches=short)

    def test_alerts_service_applies_only_the_previewed_safe_fix(self):
        def build(base):
            answers = {
                "alerts": ALERTS_ANSWER,
                "preview-apply-alert-fix": {
                    "ok": True, "messageKey": "", "operation": "boolean", "command": USB_COMMAND,
                    "commands": [USB_COMMAND], "previousValue": "off",
                    "revert": {"action": "set-boolean", "name": "virt_use_usb", "value": "off",
                               "scope": "permanent"},
                },
                "apply-alert-fix": {"ok": True, "messageKey": "selinux.boolean_applied", "operation": "boolean",
                                    "command": USB_COMMAND, "previousValue": "off"},
                "preview-set-enforcing": {"ok": True, "messageKey": "", "command": ENFORCE_COMMAND},
                "set-enforcing": {"ok": True, "messageKey": "selinux.enforcing_applied",
                                  "command": ENFORCE_COMMAND},
                "summary": {"ok": True, "status": "ok", "mode": "enforcing", "policy": "targeted",
                            "configMode": "enforcing", "messageKey": ""},
                "booleans": {"ok": True, "status": "ok", "messageKey": "",
                             "booleans": [{"name": "virt_use_usb", "value": "on"}]},
            }
            other = dict(answers)
            other["preview-apply-alert-fix"] = {**answers["preview-apply-alert-fix"],
                                                "commands": [USB_COMMAND.replace("virt_use_usb", "other_name")]}
            other["preview-set-enforcing"] = {"ok": True, "messageKey": "",
                                              "command": ENFORCE_COMMAND[:-1] + "0"}
            helpers = {}
            for name, table in (("good", answers), ("hostile", other)):
                script = base / (name + "_alerts.py")
                script.write_text(alerts_helper(base / (name + ".log"), table), encoding="utf-8")
                helpers[name] = json.dumps(str(script))
            return ALERTS_QML % {"python": json.dumps(sys.executable), "good": helpers["good"],
                                 "hostile": helpers["hostile"], "usb": USB_COMMAND, "enforce": ENFORCE_COMMAND}

        def sent(base):
            calls = [json.loads(line) for line in (base / "good.log").read_text(encoding="utf-8").splitlines()]
            # The reads that follow a change run beside the next preview: their order is not fixed.
            self.assertEqual([call for call in calls if call[0] not in ("booleans", "summary")], [
                ["alerts"], ["preview-apply-alert-fix", "false", USB_FIX], ["apply-alert-fix", "false", USB_FIX],
                ["preview-set-enforcing"], ["set-enforcing"]])
            self.assertIn(["booleans"], calls)
            self.assertIn(["summary"], calls)
            hostile = (base / "hostile.log").read_text(encoding="utf-8")
            self.assertNotIn('["apply-alert-fix"', hostile)
            self.assertNotIn('["set-enforcing"', hostile)

        self.run_qml(build, "ALERTS_QML_OK", after=sent)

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

    def test_contexts_view_previews_before_every_change_and_hands_back_the_rules(self):
        def build(base):
            # A helper that starts and never answers: nothing is changed, the answers are handed in
            # by the test, and every service is stopped before it ends.
            script = base / "sleeping_helper.py"
            script.write_text("import time\ntime.sleep(20)\n", encoding="utf-8")
            return CONTEXTS_QML % {"python": json.dumps(sys.executable), "helper": json.dumps(str(script))}

        # The retry in a terminal really starts a process once it is confirmed: the test runs a harmless
        # program in place of systemd-run (the argv built after it is the real one).
        harmless = {"SelinuxContextsService.qml": [
            ('terminal.command = ["/usr/bin/systemd-run", "--user"', 'terminal.command = ["/usr/bin/true", "--user"'),
        ]}
        self.run_qml(build, "CONTEXTS_QML_OK", timeout=120, patches=harmless)

    def test_contexts_service_deadline_makes_the_outcome_uncertain(self):
        def build(base):
            # A helper that starts and never answers (like the slow one of the summary test): only
            # the Timer of the interface can end the change.
            script = base / "slow_helper.py"
            script.write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
            return CONTEXTS_DEADLINE_QML % {"python": json.dumps(sys.executable),
                                            "slow": json.dumps(str(script))}

        # The limits of the helper are minutes: the seconds are dropped so that only the margin (300 ms
        # in the test) remains. The Timer, the kill and the handlers are the real ones.
        short = {"SelinuxContextsService.qml": [
            ("return Contexts.seconds(request, steps) * 1000 + marginMs;",
             "return Contexts.seconds(request, steps) * 0 + marginMs;"),
        ]}
        self.run_qml(build, "DEADLINE_QML_OK", patches=short)

    def test_window_pages_lock_and_last_section(self):
        self.run_qml(WINDOW_QML, "WINDOW_QML_OK")

    def test_window_content_layout_keyboard_and_focus(self):
        # FirewallService.refresh() would start the helper (and set busy, which locks the page):
        # only that one function is replaced by a counter, everything else is the real service.
        stub = {"FirewallService.qml": [
            ("    function refresh(): void {\n        run([\"status\"], false);\n    }",
             "    property int refreshes: 0\n    function refresh(): void {\n        refreshes++;\n    }"),
            # Every command of the firewall goes through run(): the counter proves that a link that
            # only prefills a form never reaches it.
            ("    function run(args: var, privileged: bool): bool {\n        if (busy || process.running)",
             ("    property int runCalls: 0\n    function run(args: var, privileged: bool): bool {\n"
              "        runCalls++;\n        if (busy || process.running)")),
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


class FirewallConfirmationFocusTests(QuickshellCase):
    """The keyboard after a confirmation of the real FirewallView, with the helper simulated."""

    @unittest.skipUnless(QS, "quickshell requerido para probar el foco de Cortafuegos")
    def test_the_keyboard_comes_back_after_a_confirmation_and_after_the_refresh(self):
        self.run_qml("""
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root

    FirewallService {
        id: svc
        property var calls: []
        function run(args, privileged) { calls = calls.concat([args]); busy = true; return true; }
        function previewStart() {
            previewStarting = false;
            previewLoading = false;
            previewResult = {ok: true, steps: [{type: "argv", command: "pkexec " + previewArgs.join(" "),
                details: "", copyable: true}]};
        }
        function answer(list) {
            busy = false;
            applyResponse({ok: true, rules: list.map(rule => Object.assign({}, rule))});
        }
        // After a removal the list is shorter, so the rows are built again.
        function finish() { answer(rules.slice(1)); }
        // With the same contents the view keeps its rows.
        function finishUnchanged() { answer(rules); }
    }

    Window {
        id: window
        visible: true
        width: 760
        height: 900
        FocusScope {
            anchors.fill: parent
            focus: true
            FirewallView {
                id: view
                width: 720
                firewall: svc
            }
            Item { id: elsewhere; objectName: "elsewhere"; activeFocusOnTab: true }
        }
    }

    function find(item, predicate) {
        if (!item) return null;
        if (predicate(item)) return item;
        for (const child of item.children || []) {
            const found = find(child, predicate);
            if (found) return found;
        }
        return null;
    }
    function named(name) { return find(view, item => item.objectName === name); }
    function button(label) {
        return find(named("firewallConfirmationButtons"), item => item.label === label);
    }
    function focused() { return window.activeFocusItem ? window.activeFocusItem.objectName : "none"; }
    function remove() { named("firewallRemoveRule").forceActiveFocus(Qt.TabFocusReason); }
    function ask() { named("firewallRemoveRule").clicked(); }
    // As a real user: the pressed button has the keyboard, and closing the confirmation hides it.
    function press(key) {
        const target = button(I18n.t(key));
        target.forceActiveFocus(Qt.TabFocusReason);
        target.clicked();
    }
    function cancel() { press("common.cancel"); }
    function confirm() { press("common.confirm"); }
    // As the Repeater does when it builds the list again: the whole card leaves the view.
    function detachRow() {
        let item = named("firewallRemoveRule");
        while (item.modelData === undefined)
            item = item.parent;
        item.parent = null;
    }

    property var seen: []
    property var steps: [
        () => {
            svc.applyResponse({ok: true, backend: "ufw", available: true, active: true, incoming: "deny",
                // Not port 22: removing the way in through ssh asks for an acknowledgement first, which is not
                // what this test is about.
                outgoing: "allow", canMutate: true, rulesLoaded: true, rules: [2222, 80, 443, 8080].map(port => (
                    {id: "ufw:" + port, kind: "port", target: port + "/tcp", protocol: "tcp", action: "allow",
                        direction: "in", from: "Anywhere", families: "IPv4", removable: true}))});
            view.advancedOpen = true;
        },
        () => remove(), () => ask(), () => cancel(),
        () => { seen.push("canceled=" + focused()); ask(); },
        () => confirm(),
        () => { seen.push("confirmed=" + focused() + " calls=" + svc.calls.length); svc.finish(); },
        () => {},
        () => { seen.push("refreshed=" + focused()); },
        // The same after the helper answers at once, before the keyboard was given back.
        () => remove(), () => ask(), () => { confirm(); svc.finish(); },
        () => {},
        () => { seen.push("atonce=" + focused()); },
        // The user went somewhere else before the refresh: nothing takes the keyboard back.
        () => remove(), () => ask(), () => confirm(),
        () => elsewhere.forceActiveFocus(Qt.TabFocusReason),
        () => svc.finish(),
        () => {},
        () => { seen.push("moved=" + focused()); },
        // Nothing was removed: the row that asked is still there and keeps the keyboard.
        () => remove(), () => ask(), () => confirm(),
        () => svc.finishUnchanged(),
        () => {},
        () => { seen.push("unchanged=" + focused()); },
        // The row that asked is out of the view but not destroyed yet, as during a refresh: it is not
        // given the keyboard. This stays last, the row does not come back.
        () => remove(), () => ask(), () => { detachRow(); cancel(); },
        () => {},
        () => { seen.push("detached=" + focused()); }
    ]
    property int step: 0

    Timer {
        interval: 60
        running: true
        repeat: true
        onTriggered: {
            if (root.step < root.steps.length) {
                root.steps[root.step++]();
                return;
            }
            console.log("FOCUS " + root.seen.join(" | "));
            Qt.quit();
        }
    }
}
""", "FOCUS canceled=firewallRemoveRule | confirmed=firewallRemoveRule calls=1 | "
     "refreshed=firewallReload | atonce=firewallReload | moved=elsewhere | unchanged=firewallRemoveRule | "
     "detached=firewallReload")

    @unittest.skipUnless(QS, "quickshell requerido para probar la lista de reglas")
    def test_an_unrecognized_entry_marks_the_list_as_incomplete_and_cannot_be_removed(self):
        self.run_qml("""
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root

    FirewallService {
        id: svc
        function run(args, privileged) { return true; }
    }

    Window {
        visible: true
        width: 760
        height: 900
        FirewallView {
            id: view
            width: 720
            firewall: svc
        }
    }

    function findAll(item, name) {
        let found = item.objectName === name ? [item] : [];
        for (const child of item.children || [])
            found = found.concat(findAll(child, name));
        return found;
    }
    function state() {
        const details = findAll(view, "firewallRuleDetail").map(item => item.text);
        const marked = key => details.filter(text => text.includes(I18n.t(key))).length;
        return "incomplete=" + svc.rulesIncomplete
            + " notice=" + findAll(view, "firewallRulesIncomplete")[0].visible
            + " removable=" + findAll(view, "firewallRemoveRule").filter(button => button.visible).length
            + " count=" + findAll(view, "firewallRulesCount")[0].text
            + " unrecognized=" + marked("firewall.unrecognized")
            + " truncated=" + marked("firewall.truncated")
            + " saved=" + marked("firewall.permanent_only");
    }
    function rule(extra) {
        return Object.assign({id: "ufw:22", kind: "port", target: "22/tcp", protocol: "tcp", action: "allow",
            direction: "in", from: "Anywhere", families: "IPv4", removable: true}, extra);
    }
    function answer(rules, permanentRules) {
        svc.applyResponse({ok: true, backend: "ufw", available: true, active: true, canMutate: true,
            rulesLoaded: true, rules: rules, permanentRules: permanentRules || [],
            permanentLoaded: Boolean(permanentRules)});
        view.advancedOpen = true;
    }

    property var seen: []
    property var steps: [
        () => answer([rule({}), rule({id: "ufw:unrecognized:1", kind: "rule", target: "something else",
            action: "", removable: false, unrecognized: true})]),
        () => { seen.push(state()); answer([rule({})]); },
        () => {
            seen.push(state());
            answer([rule({})], [rule({id: "public:unrecognized:0", kind: "rule", target: "saved: thing",
                action: "", removable: false, unrecognized: true, runtime: false, permanent: true})]);
        },
        () => {
            seen.push(state());
            answer([rule({}), rule({id: "public:source:a", kind: "source", target: "a\u2026",
                removable: false, truncated: true})]);
        },
        () => { seen.push(state()); }
    ]
    property int step: 0

    Timer {
        interval: 60
        running: true
        repeat: true
        onTriggered: {
            if (root.step < root.steps.length) {
                root.steps[root.step++]();
                return;
            }
            console.log("INCOMPLETE " + root.seen.join(" | "));
            Qt.quit();
        }
    }
}
""", "INCOMPLETE incomplete=true notice=true removable=1 count=2 unrecognized=1 truncated=0 saved=0 | "
     "incomplete=false notice=false removable=1 count=1 unrecognized=0 truncated=0 saved=0 | "
     "incomplete=true notice=true removable=1 count=2 unrecognized=1 truncated=0 saved=1 | "
     "incomplete=true notice=true removable=1 count=2 unrecognized=0 truncated=1 saved=0")

    @unittest.skipUnless(QS, "quickshell requerido para probar el selector de interfaces")
    def test_the_interface_selector_confirms_and_keeps_the_keyboard(self):
        self.run_qml("""
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root

    FirewallService {
        id: svc
        property var calls: []
        // The target of each zone as firewalld reports it; {} is a reading that could not tell.
        property var targets: ({home: "default", public: "default", work: "default", trusted: "ACCEPT"})
        function run(args, privileged) { calls = calls.concat([args]); busy = true; return true; }
        function previewStart() {
            previewStarting = false;
            previewLoading = false;
            previewResult = {ok: true, steps: [{type: "argv", command: previewArgs.join(" "),
                details: "", copyable: true}]};
        }
        function answer(zoneNames, zoneOfWifi) {
            busy = false;
            applyResponse({ok: true, backend: "firewalld", available: true, active: true, zone: "public",
                zones: zoneNames, zoneTargets: targets, ruleZones: ["public"], canMutate: true, canSetZone: true,
                canSavePermanent: true, rulesLoaded: true, rules: [], interfaces: [
                    {name: "enp1s0", zone: "public", assigned: true},
                    {name: "wlp2s0", zone: zoneOfWifi, assigned: zoneOfWifi !== "public"}]});
        }
    }

    Window {
        id: window
        visible: true
        width: 760
        height: 900
        FocusScope {
            anchors.fill: parent
            focus: true
            FirewallView {
                id: view
                width: 720
                firewall: svc
            }
        }
    }

    function find(item, predicate) {
        if (!item) return null;
        if (predicate(item)) return item;
        for (const child of item.children || []) {
            const found = find(child, predicate);
            if (found) return found;
        }
        return null;
    }
    function named(name) { return find(view, item => item.objectName === name); }
    function focused() { return window.activeFocusItem ? window.activeFocusItem.objectName : "none"; }
    function press(target) {
        target.forceActiveFocus(Qt.TabFocusReason);
        target.clicked();
    }
    function pick(name) { press(named("firewallInterface_" + name)); }
    function assign(zoneName) { press(named("firewallInterfaceZone_" + zoneName)); }
    function answerButton(key) {
        press(find(named("firewallConfirmationButtons"), item => item.label === I18n.t(key)));
    }
    function permanent() {
        press(find(named("firewallConfirmation"), item => item.label === I18n.t("firewall.per_rule_permanent")));
    }
    function stateIs(key, name, zoneName) {
        return named("firewallInterfaceState").text === I18n.t(key, {name: name, zone: zoneName});
    }
    function asks(key, zoneName) {
        return view.confirmationText === I18n.t(key, {name: "wlp2s0", zone: zoneName});
    }

    readonly property var zoneNames: ["home", "public", "work"]
    property var seen: []
    property var steps: [
        () => { svc.answer(zoneNames, "public"); view.currentTab = 1; },
        () => { seen.push("first=" + stateIs("firewall.interface_assigned", "enp1s0", "public")); },
        () => pick("wlp2s0"),
        () => { seen.push("selected=" + [focused(), named("firewallInterface_wlp2s0").checked,
            stateIs("firewall.interface_default", "wlp2s0", "public")].join(",")); },
        () => assign("home"),
        () => { seen.push("asked=" + asks("firewall.confirm_interface", "home") + " " + svc.previewArgs.join(" ")); },
        () => answerButton("common.cancel"),
        () => {},
        () => { seen.push("canceled=" + focused() + "," + svc.calls.length); },
        () => assign("home"),
        () => permanent(),
        () => { seen.push("permanent=" + svc.previewArgs.join(" ")); },
        () => answerButton("common.confirm"),
        () => {},
        () => { seen.push("confirmed=" + focused() + "," + svc.calls.map(args => args.join(" ")).join(";")); },
        // The same zones: the buttons stay and so does the keyboard.
        () => svc.answer(zoneNames.slice(), "home"),
        () => {},
        () => { seen.push("refreshed=" + focused() + ","
            + stateIs("firewall.interface_assigned", "wlp2s0", "home")); },
        // The zone it already uses can be chosen again, as after a partial change.
        () => assign("home"),
        () => { seen.push("again=" + asks("firewall.confirm_interface_same", "home")); },
        () => answerButton("common.cancel"),
        () => {},
        () => { seen.push("kept=" + focused()); },
        // A reading with other zones builds the buttons again: the keyboard goes to the reload button.
        () => assign("work"),
        () => answerButton("common.confirm"),
        () => {},
        () => svc.answer(["home", "public", "trusted", "work"], "work"),
        () => {},
        () => { seen.push("rebuilt=" + focused()); },
        // Conflicting bindings leave the zone undetermined, and the window says so.
        () => svc.answer(zoneNames.slice(), ""),
        () => {},
        () => { seen.push("unknown=" + stateIs("firewall.interface_unknown", "wlp2s0", "")); },
        // A reading without the target of the zones (the user cannot read /etc/firewalld): none of them can be
        // chosen, because any may accept everything (#467). The window lists them and arms nothing.
        () => { svc.targets = ({}); svc.answer(zoneNames.slice(), "public"); },
        () => assign("home"),
        () => { seen.push("noTarget=" + !view.confirming + ","
            + (view.unknownTargetNotice === I18n.t("firewall.warn_unknown_zone", {zone: "home, public, work"}))
            + "," + !named("firewallInterfaceZone_home").interactive); },
        () => {}
    ]
    property int step: 0

    Timer {
        interval: 60
        running: true
        repeat: true
        onTriggered: {
            if (root.step < root.steps.length) {
                root.steps[root.step++]();
                return;
            }
            console.log("IFACE " + root.seen.join(" | "));
            Qt.quit();
        }
    }
}
""", "IFACE first=true | selected=firewallInterface_wlp2s0,true,true | "
     "asked=true set-interface wlp2s0 home --runtime | canceled=firewallInterfaceZone_home,0 | "
     "permanent=set-interface wlp2s0 home --permanent | "
     "confirmed=firewallInterfaceZone_home,set-interface wlp2s0 home --permanent | "
     "refreshed=firewallInterfaceZone_home,true | again=true | kept=firewallInterfaceZone_home | "
     "rebuilt=firewallReload | unknown=true | noTarget=true,true,true")

    @unittest.skipUnless(QS, "quickshell requerido para probar la zona trusted")
    def test_the_trusted_zone_needs_a_warning_and_an_explicit_acknowledgement(self):
        self.run_qml("""
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root

    FirewallService {
        id: svc
        property var calls: []
        // The target of each zone as firewalld reports it; {} is a reading that could not tell.
        property var targets: ({home: "default", public: "default", work: "default", trusted: "ACCEPT"})
        function run(args, privileged) { calls = calls.concat([args]); busy = true; return true; }
        function previewStart() {
            previewStarting = false;
            previewLoading = false;
            previewResult = {ok: true, steps: [{type: "argv", command: previewArgs.join(" "),
                details: "", copyable: true}]};
        }
        function answer(zoneNames, zoneOfWifi) {
            busy = false;
            applyResponse({ok: true, backend: "firewalld", available: true, active: true, zone: "public",
                zones: zoneNames, zoneTargets: targets, ruleZones: ["public"], canMutate: true, canSetZone: true,
                canSavePermanent: true, rulesLoaded: true, rules: [], interfaces: [
                    {name: "enp1s0", zone: "public", assigned: true},
                    {name: "wlp2s0", zone: zoneOfWifi, assigned: zoneOfWifi !== "public"}]});
        }
    }

    Window {
        id: window
        visible: true
        width: 760
        height: 900
        FocusScope {
            anchors.fill: parent
            focus: true
            FirewallView {
                id: view
                width: 720
                firewall: svc
            }
        }
    }

    function find(item, predicate) {
        if (!item) return null;
        if (predicate(item)) return item;
        for (const child of item.children || []) {
            const found = find(child, predicate);
            if (found) return found;
        }
        return null;
    }
    function named(name) { return find(view, item => item.objectName === name); }
    function press(target) {
        target.forceActiveFocus(Qt.TabFocusReason);
        target.clicked();
    }
    function ack() { return named("firewallRiskAcknowledge"); }
    function answerButton(key) {
        press(find(named("firewallConfirmationButtons"), item => item.label === I18n.t(key)));
    }
    function permanent() {
        press(find(named("firewallConfirmation"), item => item.label === I18n.t("firewall.per_rule_permanent")));
    }
    function assign(zoneName) { press(named("firewallInterfaceZone_" + zoneName)); }

    property var seen: []
    property var steps: [
        () => { svc.answer(["home", "public", "trusted"], "public"); view.currentTab = 1; },
        () => press(named("firewallInterface_wlp2s0")),
        // A zone that filters asks as before: no acknowledgement.
        () => assign("home"),
        () => { seen.push("plain=" + !ack().visible + "," + view.canConfirmPending + ","
            + (view.confirmationText === I18n.t("firewall.confirm_interface", {name: "wlp2s0", zone: "home"}))); },
        () => answerButton("common.cancel"),
        () => {},
        // The trusted zone accepts everything: it is not offered (#467) and nothing arms it.
        () => { seen.push("hidden=" + !named("firewallInterfaceZone_trusted").visible + ","
            + named("firewallInterfaceZone_home").visible + "," + named("firewallInterfaceZone_public").visible
            + "," + !named("firewallInterfaceZone_trusted").interactive); },
        () => assign("trusted"),
        () => { seen.push("refused=" + !view.confirming + "," + svc.calls.length); },
        () => { view.armConfirmation({kind: "interface", name: "wlp2s0", zone: "trusted"}); },
        () => { seen.push("notArmed=" + !view.confirming + "," + svc.calls.length + ","
            + (view.riskKey === "")); },
        () => { view.armConfirmation({kind: "zone", zone: "trusted"}); },
        () => { seen.push("zoneNotArmed=" + !view.confirming + "," + svc.calls.length); },
        // Nothing in the window says the zone is open while no interface or default zone uses it.
        () => { seen.push("quiet=" + (view.openStateWarnings.length === 0) + "," + !named("firewallOpenState").visible); },
        // One that is already assigned (set outside this window) is shown, with a warning, and cannot be chosen again.
        () => svc.answer(["home", "public", "trusted"], "trusted"),
        () => {},
        () => { seen.push("current=" + named("firewallInterfaceZone_trusted").visible + ","
            + named("firewallInterfaceZone_trusted").highlighted + ","
            + view.openStateWarnings.join("|").includes("wlp2s0") + "," + named("firewallOpenState").visible
            + "," + (named("firewallOpenState").text === I18n.t("firewall.warn_open_interface_state",
                {name: "wlp2s0", zone: "trusted"}))); },
        () => assign("trusted"),
        () => { seen.push("currentNotArmed=" + !view.confirming + "," + svc.calls.length); },
        // The default zone says it too.
        () => { svc.zone = "trusted"; },
        () => { seen.push("defaultZone=" + (view.openStateWarnings[0]
            === I18n.t("firewall.warn_open_default_zone", {zone: "trusted"}))); },
        () => { svc.zone = "public"; }
    ]
    property int step: 0

    Timer {
        interval: 60
        running: true
        repeat: true
        onTriggered: {
            if (root.step < root.steps.length) {
                root.steps[root.step++]();
                return;
            }
            console.log("TRUSTED " + root.seen.join(" | "));
            Qt.quit();
        }
    }
}
""", "TRUSTED plain=true,true,true | hidden=true,true,true,true | refused=true,0 | notArmed=true,0,true | "
     "zoneNotArmed=true,0 | quiet=true,true | current=true,true,true,true,true | currentNotArmed=true,0 | "
     "defaultZone=true")

    @unittest.skipUnless(QS, "quickshell requerido para probar los avisos de riesgo del cortafuegos")
    def test_zones_that_open_or_close_everything_outgoing_blocks_and_ssh_removal_need_an_acknowledgement(self):
        self.run_qml("""
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root

    FirewallService {
        id: svc
        property var added: []
        function addPort(port, protocol, permanent) { added.push(String(port).trim() + "/" + protocol); return true; }
        function run(args, privileged) { busy = true; return true; }
        function previewStart() {
            previewStarting = false;
            previewLoading = false;
            previewResult = {ok: true, steps: [{type: "argv", command: previewArgs.join(" "),
                details: "", copyable: true}]};
        }
    }

    Window {
        id: window
        visible: true
        width: 760
        height: 900
        FocusScope {
            anchors.fill: parent
            focus: true
            FirewallView {
                id: view
                width: 720
                firewall: svc
            }
        }
    }

    function find(item, predicate) {
        if (!item) return null;
        if (predicate(item)) return item;
        for (const child of item.children || []) {
            const found = find(child, predicate);
            if (found) return found;
        }
        return null;
    }
    function ack() { return find(view, item => item.objectName === "firewallRiskAcknowledge"); }
    // What the confirmation of this action shows: its risk key, whether the box is there, and whether
    // Confirm already works (it must not, until the box is ticked).
    function risk(action) {
        view.cancelConfirmation();
        view.armConfirmation(action);
        return view.riskKey + "," + ack().visible + "," + view.canConfirmPending;
    }

    property var seen: []
    property var steps: [
        () => {
            svc.applyResponse({ok: true, backend: "firewalld", available: true, active: true, zone: "public",
                zones: ["public", "work", "drop", "block", "lab", "walled", "trusted"],
                zoneTargets: {public: "default", work: "default", lab: "ACCEPT", walled: "%%REJECT%%",
                    drop: "DROP", block: "%%REJECT%%"},
                ruleZones: ["public"], canMutate: true, canSetZone: true, canSavePermanent: true,
                rulesLoaded: true, rules: [], interfaces: [{name: "wlp2s0", zone: "public", assigned: false}]});
            view.currentTab = 1;
        },
        () => {
            seen.push("work=" + risk({kind: "zone", zone: "work"}));
            seen.push("lab=" + risk({kind: "zone", zone: "lab"}));
            seen.push("drop=" + risk({kind: "zone", zone: "drop"}));
            seen.push("block=" + risk({kind: "zone", zone: "block"}));
            seen.push("walled=" + risk({kind: "zone", zone: "walled"}));
            seen.push("ifLab=" + risk({kind: "interface", name: "wlp2s0", zone: "lab"}));
            seen.push("ifDrop=" + risk({kind: "interface", name: "wlp2s0", zone: "drop"}));
            seen.push("ifWork=" + risk({kind: "interface", name: "wlp2s0", zone: "work"}));
            // The target of this zone could not be read: it may accept everything, so it is never armed.
            seen.push("mystery=" + risk({kind: "zone", zone: "mystery"}));
            seen.push("ifMystery=" + risk({kind: "interface", name: "wlp2s0", zone: "mystery"}));
            view.cancelConfirmation();
            view.armConfirmation({kind: "zone", zone: "mystery"});
            seen.push("mysteryText=" + !view.confirming);
            view.armConfirmation({kind: "interface", name: "wlp2s0", zone: "mystery"});
            seen.push("ifMysteryText=" + !view.confirming);
            view.cancelConfirmation();
            view.armConfirmation({kind: "zone", zone: "work"});
            seen.push("workText=" + (view.confirmationText === I18n.t("firewall.confirm_zone", {zone: "work"})));
        },
        () => {
            view.cancelConfirmation();
            // A zone whose target accepts everything is never armed (#467): there is nothing to ask.
            view.armConfirmation({kind: "zone", zone: "lab"});
            seen.push("labText=" + !view.confirming);
            view.cancelConfirmation();
            view.armConfirmation({kind: "zone", zone: "drop"});
            seen.push("dropText=" + (view.confirmationText === I18n.t("firewall.confirm_zone", {zone: "drop"}) + " "
                + I18n.t("firewall.warn_closed_zone", {zone: "drop"})));
            view.cancelConfirmation();
            view.armConfirmation({kind: "interface", name: "wlp2s0", zone: "lab"});
            seen.push("ifLabText=" + !view.confirming);
        },
        () => {
            // A zone armed while its target was known stops being confirmable when a later reading says it
            // accepts everything, or does not say what it does (the request that runs checks it again).
            view.cancelConfirmation();
            view.armConfirmation({kind: "zone", zone: "work"});
            const before = view.canConfirmPending;
            svc.applyResponse({ok: true, backend: "firewalld", available: true, active: true, zone: "public",
                zones: ["public", "work"], zoneTargets: {public: "default", work: "ACCEPT"},
                ruleZones: ["public"], canMutate: true, canSetZone: true, canSavePermanent: true,
                rulesLoaded: true, rules: [], interfaces: []});
            const accepts = view.canConfirmPending;
            svc.applyResponse({ok: true, backend: "firewalld", available: true, active: true, zone: "public",
                zones: ["public", "work"], zoneTargets: {public: "default"},
                ruleZones: ["public"], canMutate: true, canSetZone: true, canSavePermanent: true,
                rulesLoaded: true, rules: [], interfaces: []});
            seen.push("flip=" + before + "," + accepts + "," + view.canConfirmPending);
            view.cancelConfirmation();
            // Saving the running configuration is not offered while the default zone accepts everything.
            svc.applyResponse({ok: true, backend: "firewalld", available: true, active: true, zone: "lab",
                zones: ["lab", "public"], zoneTargets: {lab: "ACCEPT", public: "default"},
                ruleZones: ["lab"], canMutate: true, canSetZone: true, canSavePermanent: true,
                rulesLoaded: true, rules: [], interfaces: []});
            const open = view.openStateWarnings.length > 0;
            view.cancelConfirmation();
            view.armConfirmation({kind: "save-permanent"});
            const saveOpen = view.canConfirmPending;
            view.cancelConfirmation();
            svc.applyResponse({ok: true, backend: "firewalld", available: true, active: true, zone: "public",
                zones: ["lab", "public"], zoneTargets: {lab: "ACCEPT", public: "default"},
                ruleZones: ["public"], canMutate: true, canSetZone: true, canSavePermanent: true,
                rulesLoaded: true, rules: [], interfaces: []});
            view.armConfirmation({kind: "save-permanent"});
            seen.push("saveOpen=" + saveOpen + "," + view.canConfirmPending);
            if (!open) seen.push("saveOpenWarned=false");
            view.cancelConfirmation();
            // A zone with target ACCEPT and a final reject read in execution (nm-shared, libvirt) filters: it is
            // not told as open and does not stop the save. One active zone that is not verified (lab), or whose
            // target is not known (mystery), is told by name, and the save waits for them.
            svc.applyResponse({ok: true, backend: "firewalld", available: true, active: true, zone: "public",
                zones: ["lab", "public", "shared"], zoneTargets: {lab: "ACCEPT", public: "default", shared: "ACCEPT"},
                ruleZones: ["public"], canMutate: true, canSetZone: true, canSavePermanent: true,
                activeZones: ["public", "shared"], rejectingZones: ["shared"],
                rulesLoaded: true, rules: [], interfaces: []});
            view.armConfirmation({kind: "save-permanent"});
            const sharedOnly = view.openStateWarnings.length + "," + view.canConfirmPending;
            view.cancelConfirmation();
            svc.applyResponse({ok: true, backend: "firewalld", available: true, active: true, zone: "public",
                zones: ["lab", "public", "shared"], zoneTargets: {lab: "ACCEPT", public: "default", shared: "ACCEPT"},
                ruleZones: ["public"], canMutate: true, canSetZone: true, canSavePermanent: true,
                activeZones: ["public", "shared", "lab", "mystery"], rejectingZones: ["shared"],
                rulesLoaded: true, rules: [], interfaces: []});
            view.armConfirmation({kind: "save-permanent"});
            seen.push("shared=" + sharedOnly + "," + view.openStateWarnings.length + ","
                + (view.openStateWarnings[0] === I18n.t("firewall.warn_open_active_zone", {zone: "lab"})) + ","
                + (view.openStateWarnings[1] === I18n.t("firewall.warn_unknown_state_zone", {zone: "mystery"})) + ","
                + view.canConfirmPending);
            view.cancelConfirmation();
            svc.applyResponse({ok: true, backend: "firewalld", available: true, active: true, zone: "public",
                zones: ["public"], zoneTargets: {public: "default"}, ruleZones: ["public"], canMutate: true,
                canSetZone: true, canSavePermanent: true, activeZones: [], rejectingZones: [],
                rulesLoaded: true, rules: [], interfaces: []});
        },
        () => {
            seen.push("ssh=" + risk({kind: "toggle", service: "ssh", allowed: false, label: "SSH 22/tcp"}));
            seen.push("sshOn=" + risk({kind: "toggle", service: "ssh", allowed: true, label: "SSH 22/tcp"}));
            seen.push("httpsOff=" + risk({kind: "toggle", service: "https", allowed: false, label: "HTTPS"}));
            seen.push("rmService=" + risk({kind: "remove", rule: {kind: "service", target: "ssh",
                action: "allow", direction: "in"}}));
            seen.push("rmPort=" + risk({kind: "remove", rule: {kind: "port", target: "22/tcp (v6)",
                action: "allow", direction: "in"}}));
            seen.push("rmOther=" + risk({kind: "remove", rule: {kind: "port", target: "2222/tcp",
                action: "allow", direction: "in"}}));
            seen.push("rmDeny=" + risk({kind: "remove", rule: {kind: "port", target: "22/tcp",
                action: "deny", direction: "in"}}));
            // A range or a list of ufw that holds 22/tcp, and the rich rules of firewalld that accept ssh.
            for (const [name, target] of [["rmRange", "20:25/tcp"], ["rmRangeV6", "20:25/tcp (v6)"],
                    ["rmList", "22,80/tcp"], ["rmBare", "20:25"], ["rmDash", "20-25/tcp"],
                    ["rmBelow", "20:21/tcp"], ["rmUdp", "20:25/udp"], ["rmNext", "23:25/tcp"]])
                seen.push(name + "=" + risk({kind: "remove", rule: {kind: "port", target: target,
                    action: "allow", direction: "in"}}));
            for (const [name, target] of [
                    ["rmRichService", 'rule family="ipv4" service name="ssh" accept'],
                    ["rmRichPort", 'rule port port="22" protocol="tcp" accept'],
                    ["rmRichRange", 'rule family="ipv6" port port="20-25" protocol="tcp" accept'],
                    ["rmRichReject", 'rule service name="ssh" reject'],
                    ["rmRichPrefix", 'rule service name="https" log prefix="accept ssh" drop'],
                    ["rmRichUdp", 'rule port port="22" protocol="udp" accept'],
                    ["rmRichSource", 'rule source-port port="22" protocol="tcp" accept'],
                    ["rmRichOther", 'rule family="ipv4" source address="10.0.0.0/8" accept']])
                seen.push(name + "=" + risk({kind: "remove", rule: {kind: "rich", target: target,
                    action: "rule", direction: ""}}));
            view.cancelConfirmation();
            view.armConfirmation({kind: "remove", rule: {kind: "port", target: "22/tcp",
                action: "allow", direction: "in"}});
            seen.push("rmText=" + view.confirmationText.endsWith(I18n.t("firewall.warn_remove_ssh")));
            // A range of more than 1024 ports (#471) asks for the reinforced confirmation; 1024 or fewer do not.
            for (const [name, port, proto] of [["wide", "1-65535", "tcp"], ["wideColon", "1:65535", "udp"],
                    ["wideFrom2", "2-65535", "tcp"], ["wide1025", "1-1025", "tcp"],
                    ["wideSpaces", " 100-5000 ", "udp"], ["limit", "1-1024", "tcp"],
                    ["limitHigh", "64512-65535", "tcp"], ["mid", "8000-8100", "tcp"], ["one", "22", "tcp"]])
                seen.push(name + "=" + risk({kind: "port", port: port, protocol: proto,
                    label: port.trim() + "/" + proto}));
            view.cancelConfirmation();
            view.armConfirmation({kind: "port", port: "1-65535", protocol: "tcp", label: "1-65535/tcp"});
            seen.push("wideText=" + view.confirmationText.endsWith(
                I18n.t("firewall.warn_wide_port_range", {rule: "1-65535/tcp", count: 65535})));
            // The warning says how many ports the range opens, and the rule without the spaces typed around it.
            view.cancelConfirmation();
            view.armConfirmation({kind: "port", port: " 100-5000 ", protocol: "udp", label: " 100-5000 /udp"});
            seen.push("wideSpacesText=" + view.confirmationText.endsWith(
                I18n.t("firewall.warn_wide_port_range", {rule: "100-5000/udp", count: 4901})));
            view.cancelConfirmation();
        },
        // The way the window arms a port: through submitPort, with the text as typed (spaces included).
        () => {
            view.portText = " 1-65535 ";
            view.protocol = "tcp";
            view.submitPort();
            seen.push("submit=" + view.riskKey + "," + view.confirming + "," + ack().visible + ","
                + view.canConfirmPending + "," + view.confirmationText.endsWith(
                    I18n.t("firewall.warn_wide_port_range", {rule: "1-65535/tcp", count: 65535})));
            // The action and the question carry the port without the spaces typed around it.
            seen.push("submitTrim=" + view.pendingConfirmation.port + "," + view.pendingConfirmation.label + ","
                + view.confirmationText.startsWith(I18n.t("firewall.confirm_open", {rule: "1-65535/tcp"})));
        },
        // Without the mark nothing runs, even if Confirm is asked for directly.
        () => {
            view.confirmPending();
            seen.push("noMark=" + svc.added.length + "," + view.confirming);
        },
        // With the mark of this very action Confirm works and the range is added once.
        () => {
            view.acknowledgedRisk = view.riskKey;
            seen.push("marked=" + view.riskAcknowledged + "," + view.canConfirmPending);
            view.confirmPending();
            seen.push("added=" + svc.added.join(";") + "," + view.confirming);
        },
        () => view.cancelConfirmation(),
        () => {}
    ]
    property int step: 0

    Timer {
        interval: 60
        running: true
        repeat: true
        onTriggered: {
            if (root.step < root.steps.length) {
                root.steps[root.step++]();
                return;
            }
            console.log("RISKS " + root.seen.join(" | "));
            Qt.quit();
        }
    }
}
""", "RISKS work=,false,true | lab=,false,false | drop=zone:closed:drop,true,false | "
     "block=zone:closed:block,true,false | walled=zone:closed:walled,true,false | "
     "ifLab=,false,false | ifDrop=interface:wlp2s0:closed:drop,true,false | "
     "ifWork=,false,true | mystery=,false,false | ifMystery=,false,false | mysteryText=true | "
     "ifMysteryText=true | workText=true | labText=true | dropText=true | ifLabText=true | "
     "flip=true,false,false | saveOpen=false,true | shared=0,true,2,true,true,false | "
     "ssh=remove:ssh,true,false | sshOn=,false,true | httpsOff=,false,true | "
     "rmService=remove:ssh,true,false | rmPort=remove:ssh,true,false | rmOther=,false,true | "
     "rmDeny=,false,true | rmRange=remove:ssh,true,false | rmRangeV6=remove:ssh,true,false | "
     "rmList=remove:ssh,true,false | rmBare=remove:ssh,true,false | rmDash=remove:ssh,true,false | "
     "rmBelow=,false,true | rmUdp=,false,true | rmNext=,false,true | "
     "rmRichService=remove:ssh,true,false | rmRichPort=remove:ssh,true,false | "
     "rmRichRange=remove:ssh,true,false | rmRichReject=,false,true | rmRichPrefix=,false,true | "
     "rmRichUdp=,false,true | rmRichSource=,false,true | rmRichOther=,false,true | rmText=true | "
     "wide=port:wide:1-65535/tcp,true,false | wideColon=port:wide:1:65535/udp,true,false | "
     "wideFrom2=port:wide:2-65535/tcp,true,false | wide1025=port:wide:1-1025/tcp,true,false | "
     "wideSpaces=port:wide:100-5000/udp,true,false | limit=,false,true | limitHigh=,false,true | "
     "mid=,false,true | one=,false,true | wideText=true | wideSpacesText=true | "
     "submit=port:wide:1-65535/tcp,true,true,false,true | "
     "submitTrim=1-65535,1-65535/tcp,true | noMark=0,true | marked=true,true | "
     "added=1-65535/tcp,false")

    @unittest.skipUnless(QS, "quickshell requerido para probar el teclado del aviso")
    def test_the_acknowledgement_is_reached_and_ticked_with_the_keyboard_and_only_where_asked(self):
        self.run_qml("""
import QtQuick
import QtTest
import Quickshell
import qs.core

ShellRoot {
    id: root

    FirewallService {
        id: svc
        property var calls: []
        function run(args, privileged) { calls = calls.concat([args]); busy = true; return true; }
        function previewStart() {
            previewStarting = false;
            previewLoading = false;
            previewResult = {ok: true, steps: [{type: "argv", command: "pkexec " + previewArgs.join(" "),
                details: "", copyable: true}]};
        }
    }

    Window {
        id: window
        visible: true
        width: 760
        height: 900
        FocusScope {
            anchors.fill: parent
            focus: true
            FirewallView {
                id: view
                width: 720
                firewall: svc
            }
        }
    }

    TestEvent { id: events }

    function find(item, predicate) {
        if (!item) return null;
        if (predicate(item)) return item;
        for (const child of item.children || []) {
            const found = find(child, predicate);
            if (found) return found;
        }
        return null;
    }
    function named(name) { return find(view, item => item.objectName === name); }
    function button(key) {
        return find(named("firewallConfirmationButtons"), item => item.label === I18n.t(key));
    }
    function ack() { return named("firewallRiskAcknowledge"); }
    function at() {
        const item = window.activeFocusItem;
        return !item ? "none" : item.objectName !== "" ? item.objectName : (item.label || "other");
    }
    function ask(name) { named(name).clicked(); }
    function cancelFocused() { button("common.cancel").forceActiveFocus(Qt.TabFocusReason); }
    function tab() { events.keyClick(Qt.Key_Tab, Qt.NoModifier, 0); }
    function backtab() { events.keyClick(Qt.Key_Backtab, Qt.ShiftModifier, 0); }
    // With the keyboard on Cancel: the order Tab goes through, and whether the box is in it.
    function ring() {
        cancelFocused();
        const order = [];
        for (let i = 0; i < 4; ++i) {
            tab();
            order.push(at() === button("common.confirm").label ? "confirm"
                : at() === button("common.cancel").label ? "cancel"
                : at() === "firewallRiskAcknowledge" ? "box" : at());
        }
        return order.join(">");
    }
    function answer(name) {
        svc.busy = false;
        ask(name);
    }

    property var seen: []
    property var steps: [
        () => {
            svc.applyResponse({ok: true, backend: "ufw", available: true, active: true, incoming: "deny",
                outgoing: "reject", canMutate: true, rulesLoaded: true, rules: []});
            view.advancedOpen = true;
            window.requestActivate();
        },
        // Blocking everything outgoing (allowing everything incoming is no longer offered, #467):
        // the box is in the Tab cycle and Space ticks it.
        () => ask("firewallPolicy_outgoing_deny"),
        () => { cancelFocused(); },
        () => { seen.push("start=" + (at() === button("common.cancel").label) + "," + ack().visible); tab(); },
        () => { seen.push("tab1=" + (at() === button("common.confirm").label)); tab(); },
        () => { seen.push("tab2=" + at()); events.keyClick(Qt.Key_Space, Qt.NoModifier, 0); },
        () => { seen.push("space=" + ack().checked + "," + view.canConfirmPending + "," + svc.calls.length); tab(); },
        () => { seen.push("tab3=" + (at() === button("common.cancel").label)); backtab(); },
        () => { seen.push("back1=" + at()); events.keyClick(Qt.Key_Space, Qt.NoModifier, 0); },
        () => { seen.push("untick=" + ack().checked + "," + view.canConfirmPending); events.keyClick(Qt.Key_Space, Qt.NoModifier, 0); },
        () => { seen.push("retick=" + ack().checked + "," + view.canConfirmPending);
            // A held key repeats: the repeats leave the box as it is, a new press changes it.
            for (let i = 0; i < 3; ++i) ack().pressKey({isAutoRepeat: true});
            seen.push("held=" + ack().checked + "," + view.canConfirmPending);
            ack().pressKey({isAutoRepeat: false});
            seen.push("pressed=" + ack().checked);
            ack().pressKey({isAutoRepeat: false});
            seen.push("again=" + ack().checked + "," + view.canConfirmPending);
            events.keyClick(Qt.Key_Enter, Qt.NoModifier, 0); },
        // The Enter of the keypad ticks and unticks it like Return and Space do.
        () => { seen.push("padOff=" + ack().checked + "," + view.canConfirmPending); events.keyClick(Qt.Key_Enter, Qt.NoModifier, 0); },
        () => { seen.push("padOn=" + ack().checked + "," + view.canConfirmPending); events.keyClick(Qt.Key_Return, Qt.NoModifier, 0); },
        () => { seen.push("retOff=" + ack().checked + "," + view.canConfirmPending); events.keyClick(Qt.Key_Return, Qt.NoModifier, 0); },
        () => { seen.push("retOn=" + ack().checked + "," + view.canConfirmPending + "," + svc.calls.length);
            backtab(); },
        () => { seen.push("back2=" + (at() === button("common.confirm").label)); events.keyClick(Qt.Key_Return, Qt.NoModifier, 0); },
        () => {},
        () => { seen.push("confirmed=" + view.confirming + "," + JSON.stringify(svc.calls)); },
        // Up reaches the box from the buttons, Down goes back to them.
        () => { svc.busy = false; ask("firewallPolicy_outgoing_deny"); },
        () => { cancelFocused(); events.keyClick(Qt.Key_Up, Qt.NoModifier, 0); },
        () => { seen.push("up=" + at()); events.keyClick(Qt.Key_Down, Qt.NoModifier, 0); },
        () => { seen.push("down=" + (at() === button("common.cancel").label)); events.keyClick(Qt.Key_Escape, Qt.NoModifier, 0); },
        () => { seen.push("escape=" + view.confirming); },
        // Changes that filter, and the outgoing policies that let traffic out, show no box and keep the two buttons.
        () => { svc.busy = false; ask("firewallPolicy_incoming_reject"); },
        () => { seen.push("reject=" + ack().visible + "," + view.riskKey + "," + view.canConfirmPending + "," + ring()); },
        () => { button("common.cancel").clicked(); },
        () => { svc.busy = false; ask("firewallPolicy_outgoing_allow"); },
        () => { seen.push("outAllow=" + ack().visible + "," + view.riskKey + "," + view.canConfirmPending + "," + ring()); },
        () => { button("common.cancel").clicked(); },
        () => { svc.busy = false; ask("firewallPolicy_outgoing_deny"); },
        () => { seen.push("outDeny=" + ack().visible + "," + view.riskKey + "," + view.canConfirmPending); },
        () => { button("common.cancel").clicked(); },
        () => { svc.applyResponse({ok: true, backend: "ufw", available: true, active: true, incoming: "allow",
            outgoing: "allow", canMutate: true, rulesLoaded: true, rules: []}); },
        () => { svc.busy = false; ask("firewallPolicy_incoming_deny"); },
        () => { seen.push("inDeny=" + ack().visible + "," + view.riskKey + "," + view.canConfirmPending + "," + ring()); },
        () => { button("common.cancel").clicked(); },
        // Blocking everything outgoing is a danger too, whether it denies or rejects.
        () => { svc.busy = false; ask("firewallPolicy_outgoing_reject"); },
        () => { seen.push("outReject=" + ack().visible + "," + view.riskKey + "," + view.canConfirmPending); },
        () => { button("common.cancel").clicked(); },
        () => {}
    ]
    property int step: 0

    Timer {
        interval: 60
        running: true
        repeat: true
        onTriggered: {
            if (root.step < root.steps.length) {
                root.steps[root.step++]();
                return;
            }
            console.log("ACKKEYS " + root.seen.join(" | "));
            Qt.quit();
        }
    }
}
""", "ACKKEYS start=true,true | tab1=true | tab2=firewallRiskAcknowledge | space=true,true,0 | "
     "tab3=true | back1=firewallRiskAcknowledge | untick=false,false | retick=true,true | held=true,true | pressed=false | again=true,true | padOff=false,false | padOn=true,true | retOff=false,false | retOn=true,true,0 | back2=true | "
     "confirmed=false,[[\"set-policy\",\"outgoing\",\"deny\"]] | up=firewallRiskAcknowledge | down=true | "
     "escape=false | "
     "reject=false,,true,confirm>cancel>confirm>cancel | "
     "outAllow=false,,true,confirm>cancel>confirm>cancel | outDeny=true,policy:outgoing:block,false | "
     "inDeny=false,,true,confirm>cancel>confirm>cancel | outReject=true,policy:outgoing:block,false")

    def test_dangerous_firewall_changes_are_gated_in_the_view(self):
        view = (CORE / "FirewallView.qml").read_text(encoding="utf-8")
        # What leaves the computer without incoming filtering (incoming "allow" policy, trusted zone, a zone
        # whose target is ACCEPT) is never offered nor armed (#467), and it is recognized in one place each.
        self.assertRegex(view, r'direction === "incoming" && policy === "allow"')
        self.assertRegex(view, r'zone === "trusted"')
        self.assertRegex(view, r'toUpperCase\(\) === "ACCEPT"')
        self.assertRegex(view, r"if \(!readyToMutate \|\| !action \|\| opensEverything\(action\) \|\| hasUnknownTarget\(action\)\)\s+return;")
        # The state that already is so is shown with a warning.
        self.assertIn('objectName: "firewallOpenState"', view)
        # The dangers that still ask: blocking everything outgoing, removing the way in through ssh, and moving
        # to a zone that drops everything. Confirm cannot work until the acknowledgement of this very action.
        self.assertRegex(view, r'action\.direction === "outgoing"')
        self.assertIn("isSshRemoval(action)", view)
        self.assertRegex(view, r'zone === "drop" \|\| zone === "block"')
        self.assertRegex(view, r"if \(!confirming \|\| !canMutateNow \|\| !riskAcknowledged\)")
        self.assertIn('objectName: "firewallRiskAcknowledge"', view)
        for key in ("firewall.warn_open_policy", "firewall.warn_open_default_zone",
                    "firewall.warn_open_interface_state", "firewall.risk_acknowledge",
                    "firewall.warn_block_outgoing", "firewall.warn_remove_ssh",
                    "firewall.warn_wide_port_range",
                    "firewall.warn_closed_zone", "firewall.warn_closed_interface",
                    "firewall.warn_open_active_zone", "firewall.warn_unknown_state_zone"):
            with self.subTest(key=key):
                self.assertIn(key, view)
                for language in ("es", "en"):
                    messages = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
                    self.assertIn(key, messages)
        for language, word in (("es", "PELIGRO"), ("en", "DANGER")):
            messages = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            for key in ("firewall.warn_open_policy", "firewall.warn_open_default_zone",
                        "firewall.warn_open_interface_state", "firewall.warn_block_outgoing",
                        "firewall.warn_remove_ssh", "firewall.warn_closed_zone",
                        "firewall.warn_closed_interface", "firewall.warn_wide_port_range"):
                with self.subTest(language=language, key=key):
                    self.assertTrue(messages[key].startswith(word))
            self.assertIn("{rule}", messages["firewall.warn_wide_port_range"])
            self.assertIn("{count}", messages["firewall.warn_wide_port_range"])
            for key in ("firewall.warn_open_interface_state", "firewall.warn_closed_interface"):
                self.assertIn("{name}", messages[key])
                self.assertIn("{zone}", messages[key])
            for key in ("firewall.warn_open_default_zone", "firewall.warn_closed_zone",
                        "firewall.warn_open_active_zone", "firewall.warn_unknown_state_zone",
                        "firewall.save_open_refused", "firewall.save_unknown_refused"):
                self.assertIn("{zone}", messages[key])
            self.assertTrue(messages["firewall.warn_open_active_zone"].startswith(word))
            # The backend refuses what the window does not offer, each with its own message.
            for key in ("firewall.policy_open_refused", "firewall.zone_open_refused",
                        "firewall.zone_target_unknown", "firewall.save_open_refused",
                        "firewall.save_unknown_refused"):
                self.assertIn(key, messages)
            self.assertIn("{zone}", messages["firewall.warn_unknown_zone"])
        # The target is checked again when confirming, and a zone whose target is not known is never armed.
        self.assertRegex(view, r"opensEverything\(pendingConfirmation\) \|\| hasUnknownTarget\(pendingConfirmation\)")
        self.assertRegex(view, r'zoneRisk\(action\.zone\) === "unknown"')
        # Saving writes what runs now: not while the default zone or an interface zone accepts everything.
        self.assertRegex(view, r"firewall\.canSavePermanent !== false && openStateWarnings\.length === 0")

    @unittest.skipUnless(QS, "quickshell requerido para probar el aviso de arranque")
    def test_activating_warns_when_the_firewall_does_not_start_at_boot(self):
        self.run_qml("""
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root

    FirewallService { id: svc }

    Window {
        visible: true
        width: 760
        height: 900
        FirewallView {
            id: view
            width: 720
            firewall: svc
        }
    }

    function find(item, predicate) {
        if (!item) return null;
        if (predicate(item)) return item;
        for (const child of item.children || []) {
            const found = find(child, predicate);
            if (found) return found;
        }
        return null;
    }
    function read(state, backend, key, active, canMutate, confOff, fixable) {
        svc.applyResponse({ok: true, backend: backend, available: true, active: active,
            canMutate: canMutate, canSetEnabled: canMutate, rules: [], bootState: state,
            bootConfOff: confOff, bootConfFixable: Boolean(fixable)});
        const line = find(view, item => item.objectName === "firewallBootState");
        const unit = state === "enabled" || state === "conf_disabled" ? ""
            : I18n.t("firewall.boot_" + key, {unit: backend});
        // ufw keeps an ENABLED=Yes it takes as enabled: the advice is always to edit the file.
        const conf = confOff ? I18n.t("firewall.boot_conf_disabled") : "";
        const expected = [unit, conf].filter(Boolean).join("\\n") || I18n.t("firewall.boot_enabled");
        view.pendingConfirmation = {kind: "activate"};
        const asked = view.confirmationText;
        view.pendingConfirmation = null;
        // Activating rewrites a fixable line: the confirmation must not ask to edit it.
        const warned = [unit, fixable ? "" : conf].filter(Boolean).join("\\n");
        return key + "=" + (line.visible && line.text === expected) + ","
            + (asked === I18n.t("firewall.confirm_activate") + (warned ? " " + warned : ""));
    }

    Timer {
        interval: 60
        running: true
        onTriggered: {
            const seen = [["enabled", "firewalld", "enabled", false, true, false],
                ["disabled", "firewalld", "disabled", false, true, false],
                ["masked", "firewalld", "masked_firewalld", false, true, false],
                ["masked", "firewalld", "masked", true, true, false],
                ["masked_runtime", "firewalld", "masked_runtime_firewalld", false, true, false],
                ["masked_runtime", "firewalld", "unknown", true, true, false],
                ["masked", "ufw", "masked", false, true, false],
                ["conf_disabled", "ufw", "conf_disabled", false, true, true],
                ["conf_disabled", "ufw", "conf_active", true, true, true],
                ["conf_disabled", "ufw", "conf_no_button", false, false, true],
                ["disabled", "ufw", "disabled", false, true, true],
                ["masked", "ufw", "masked", true, true, true],
                ["unknown", "firewalld", "unknown", false, true, false],
                ["conf_disabled", "ufw", "conf_fixable", false, true, true, true],
                ["disabled", "ufw", "disabled", false, true, true, true]]
                .map(item => root.read.apply(root, item));
            console.log("BOOT " + seen.join(" | "));
            Qt.quit();
        }
    }
}
""", "BOOT enabled=true,true | disabled=true,true | masked_firewalld=true,true | masked=true,true | "
     "masked_runtime_firewalld=true,true | unknown=true,true | "
     "masked=true,true | conf_disabled=true,true | conf_active=true,true | conf_no_button=true,true | "
     "disabled=true,true | masked=true,true | unknown=true,true | conf_fixable=true,true | disabled=true,true")


class FirewallUncertainChangeTests(QuickshellCase):
    """The real FirewallService against a fake helper that never answers a change (#288)."""

    HELPER = """
import json
from pathlib import Path
import sys
import time

here = Path(__file__).parent
with (here / "calls.log").open("a") as log:
    log.write(" ".join(sys.argv[1:]) + "\\n")
if sys.argv[1] != "status":
    if "81" in sys.argv:
        (here / "unreadable").touch()
    time.sleep(60)
if (here / "unreadable").exists():
    sys.exit(1)
print(json.dumps({"ok": True, "messageKey": "", "backend": "firewalld", "zone": "public", "rulesLoaded": True,
                  "rules": [{"zone": "public", "kind": "port", "target": "80/tcp"}]}))
"""
    QML = """
//@ pragma UseQApplication
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    FirewallService { id: firewall; helper: %s }

    property var failed: []
    property int phase: 0
    property int reads: 0
    property int quiet: 0
    property int ticks: 0
    function check(name, ok) { if (!ok) failed.push(name + ":" + firewall.messageKey); }
    // A deadline that ran out says so, and keeps saying it after the re-read.
    function uncertain() {
        return firewall.messageKey === "firewall.timeout_uncertain" && firewall.messageIsError;
    }

    Connections {
        target: firewall
        function onLoadingChanged() { if (firewall.loading) root.reads++; }
    }

    Timer {
        interval: 50
        running: true
        repeat: true
        onTriggered: {
            if (++root.ticks > 300) {
                root.check("stuck_in_phase_" + root.phase, false);
                root.phase = 5;
            }
            if (root.phase === 0) {
                root.check("started", firewall.run(["add-port", "80", "tcp", "public", "--runtime"], true));
                root.phase = 1;
            } else if (root.phase === 1 && root.reads === 1 && !firewall.busy) {
                // The state was read again, and the good answer does not erase the warning.
                root.check("reread_data", firewall.zone === "public" && firewall.rules.length === 1);
                root.check("kept_after_reread", uncertain());
                firewall.refresh();
                root.phase = 2;
            } else if (root.phase === 2 && root.reads === 2 && !firewall.busy) {
                root.check("cleared_by_a_new_request", firewall.messageKey === "" && !firewall.messageIsError);
                firewall.run(["add-port", "81", "tcp", "public", "--runtime"], true);
                root.phase = 3;
            } else if (root.phase === 3 && root.reads === 3 && !firewall.busy) {
                root.check("kept_after_a_failed_reread", uncertain());
                firewall.refreshPrivileged();
                root.phase = 4;
            } else if (root.phase === 4 && !firewall.busy && ++root.quiet > 20) {
                // A read that times out changed nothing: plain time-out and nothing to read again.
                root.check("read_timeout", firewall.messageKey === "firewall.timeout" && root.reads === 4);
                root.phase = 5;
            }
            if (root.phase === 5) {
                console.log("REREAD " + JSON.stringify(root.failed));
                Qt.quit();
            }
        }
    }
}
"""

    def test_a_change_that_times_out_is_read_again_and_stays_uncertain(self):
        def qml(base):
            helper = base / "fake_firewall.py"
            helper.write_text(self.HELPER, encoding="utf-8")
            return self.QML % json.dumps(str(helper))

        def after(base):
            calls = (base / "calls.log").read_text(encoding="utf-8").splitlines()
            self.assertEqual(calls, ["add-port 80 tcp public --runtime", "status", "status",
                                     "add-port 81 tcp public --runtime", "status", "status-auth"])

        self.run_qml(qml, "REREAD []", after=after, patches={"FirewallService.qml": [
            ("readonly property string helper:", "property string helper:"),
            ('deadline.interval = args.includes("--permanent") ? 477000 : privileged ? 356000 : 30000;',
             "deadline.interval = 2000;"),
        ]})


class FirewallBrokenHelperTests(QuickshellCase):
    """A helper that dies or answers nonsense during a change may have made it first (#288)."""

    HELPER = """
import json
import os
from pathlib import Path
import signal
import sys

here = Path(__file__).parent
with (here / "calls.log").open("a") as log:
    log.write(" ".join(sys.argv[1:]) + "\\n")
if sys.argv[1] == "status-auth" or sys.argv[1:3] == ["add-port", "80"]:
    os.kill(os.getpid(), signal.SIGKILL)
if sys.argv[1:3] == ["add-port", "81"]:
    print("not json")
elif sys.argv[1:3] == ["add-port", "82"]:
    # What the CLI prints when something broke halfway: no state at all.
    print(json.dumps({"ok": False, "messageKey": "firewall.change_uncertain"}))
elif sys.argv[1] == "add-port":
    sys.exit(3)
else:
    print(json.dumps({"ok": True, "messageKey": "", "backend": "firewalld", "zone": "public", "rulesLoaded": True,
                      "rules": [{"zone": "public", "kind": "port", "target": "80/tcp"}]}))
"""
    QML = """
//@ pragma UseQApplication
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    FirewallService { id: firewall; helper: %s }

    readonly property var ports: ["80", "81", "82", "83"]
    property var failed: []
    property int step: 0
    property bool waiting: false
    property int reads: 0
    property int quiet: 0
    property int ticks: 0
    property bool done: false
    function check(name, ok) { if (!ok) failed.push(name + ":" + firewall.messageKey); }

    Connections {
        target: firewall
        function onLoadingChanged() { if (firewall.loading) root.reads++; }
    }

    Timer {
        interval: 50
        running: true
        repeat: true
        onTriggered: {
            if (++root.ticks > 200) {
                root.check("stuck_in_step_" + root.step, false);
                root.done = true;
            } else if (firewall.busy) {
                return;
            } else if (root.step < root.ports.length) {
                if (!root.waiting) {
                    root.waiting = firewall.run(["add-port", root.ports[root.step], "tcp", "public", "--runtime"], true);
                } else if (root.reads === root.step + 1) {
                    root.check("port_" + root.ports[root.step], firewall.messageKey === "firewall.change_uncertain"
                        && firewall.messageIsError && firewall.rules.length === 1);
                    root.waiting = false;
                    root.step++;
                }
            } else if (root.step === root.ports.length) {
                firewall.refreshPrivileged();
                root.step++;
            } else if (++root.quiet > 20) {
                // A read that dies changed nothing: plain failure and nothing to read again.
                root.check("dead_read", firewall.messageKey === "firewall.action_failed" && root.reads === 5);
                root.done = true;
            }
            if (root.done) {
                console.log("BROKEN " + JSON.stringify(root.failed));
                Qt.quit();
            }
        }
    }
}
"""

    def test_a_change_without_a_readable_answer_is_uncertain_and_read_again(self):
        def qml(base):
            helper = base / "fake_firewall.py"
            helper.write_text(self.HELPER, encoding="utf-8")
            return self.QML % json.dumps(str(helper))

        def after(base):
            calls = (base / "calls.log").read_text(encoding="utf-8").splitlines()
            expected = []
            for port in ("80", "81", "82", "83"):
                expected += [f"add-port {port} tcp public --runtime", "status"]
            self.assertEqual(calls, expected + ["status-auth"])

        self.run_qml(qml, "BROKEN []", after=after, patches={"FirewallService.qml": [
            ("readonly property string helper:", "property string helper:"),
        ]})


class FirewallUncertainKeysTests(QuickshellCase):
    """Every unconfirmed answer of the helper keeps its warning while connections or logs open (#288)."""

    KEYS = ("firewall.change_uncertain", "firewall.timeout_uncertain", "firewall.runtime_uncertain",
            "firewall.rule_uncertain", "firewall.rule_partial", "firewall.interface_partial")

    HELPER = """
import json
from pathlib import Path
import sys

here = Path(__file__).parent
with (here / "calls.log").open("a") as log:
    log.write(" ".join(sys.argv[1:]) + "\\n")
KEYS = %s
state = {"backend": "firewalld", "zone": "public", "rulesLoaded": True, "rules": []}
if sys.argv[1] == "add-port":
    print(json.dumps(dict(state, ok=False, messageKey=KEYS[int(sys.argv[2]) - 80])))
elif sys.argv[1] == "set-interface":
    print(json.dumps(dict(state, ok=False, messageKey=KEYS[5])))
elif sys.argv[1] in ("connections", "logs"):
    print(json.dumps({"ok": True, "messageKey": ""}))
else:
    print(json.dumps(dict(state, ok=True, messageKey="")))
"""
    QML = """
//@ pragma UseQApplication
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    FirewallService { id: firewall; helper: %s }

    readonly property var changes: [
        ["add-port", "80", "tcp", "public", "--runtime"],
        ["add-port", "81", "tcp", "public", "--runtime"],
        ["add-port", "82", "tcp", "public", "--runtime"],
        ["add-port", "83", "tcp", "public", "--runtime"],
        ["add-port", "84", "tcp", "public", "--runtime"],
        ["set-interface", "wlp2s0", "home", "--runtime"]
    ]
    readonly property var keys: %s
    property var failed: []
    property int step: 0
    property int stage: 0
    property int ticks: 0
    function check(name, ok) { if (!ok) failed.push(name + ":" + firewall.messageKey); }
    function warned(key) {
        return firewall.messageKey === key && firewall.messageIsError;
    }

    Timer {
        interval: 50
        running: true
        repeat: true
        onTriggered: {
            if (++root.ticks > 400) {
                root.check("stuck_in_step_" + root.step, false);
                root.step = root.changes.length;
            }
            if (firewall.busy)
                return;
            if (root.step < root.changes.length) {
                const key = root.keys[root.step];
                if (root.stage === 0) {
                    root.check("started_" + root.step, firewall.run(root.changes[root.step], true));
                    root.stage = 1;
                } else if (root.stage === 1) {
                    root.check("announced_" + key, root.warned(key));
                    root.check("listed_connections_" + key, firewall.run(["connections"], false));
                    root.stage = 2;
                } else if (root.stage === 2) {
                    root.check("kept_in_connections_" + key, root.warned(key));
                    root.check("listed_logs_" + key, firewall.run(["logs"], false));
                    root.stage = 3;
                } else if (root.stage === 3) {
                    root.check("kept_in_logs_" + key, root.warned(key));
                    // Asking for something else drops it.
                    root.check("read_" + key, firewall.run(["status"], false));
                    root.stage = 4;
                } else {
                    root.check("cleared_" + key, firewall.messageKey === "" && !firewall.messageIsError);
                    root.stage = 0;
                    root.step++;
                }
                return;
            }
            console.log("UNCERTAIN " + JSON.stringify(root.failed));
            Qt.quit();
        }
    }
}
"""

    def test_every_uncertain_answer_survives_opening_connections_and_logs(self):
        def qml(base):
            helper = base / "fake_firewall.py"
            helper.write_text(self.HELPER % repr(self.KEYS), encoding="utf-8")
            return self.QML % (json.dumps(str(helper)), json.dumps(self.KEYS))

        def after(base):
            calls = (base / "calls.log").read_text(encoding="utf-8").splitlines()
            expected = []
            for change in ("add-port 80 tcp public --runtime", "add-port 81 tcp public --runtime",
                           "add-port 82 tcp public --runtime", "add-port 83 tcp public --runtime",
                           "add-port 84 tcp public --runtime", "set-interface wlp2s0 home --runtime"):
                expected += [change, "connections", "logs", "status"]
            self.assertEqual(calls, expected)

        self.run_qml(qml, "UNCERTAIN []", after=after, patches={"FirewallService.qml": [
            ("readonly property string helper:", "property string helper:"),
        ]})

    def test_the_service_names_every_uncertain_key_of_the_helper(self):
        service = (CORE / "FirewallService.qml").read_text(encoding="utf-8")
        declared = re.search(r"readonly property var uncertainKeys: \[(.*?)\]", service, re.DOTALL)
        self.assertIsNotNone(declared)
        self.assertEqual(set(re.findall(r'"([^"]+)"', declared.group(1))), set(self.KEYS))
        self.assertIn("uncertainKeys.includes(parsed.messageKey)", service)
        helper = (ROOT / "lib/swayshell/firewall.py").read_text(encoding="utf-8")
        found = set(re.findall(r'"(firewall\.[a-z_]*(?:uncertain|partial))"', helper))
        self.assertEqual(found, set(self.KEYS))


class SecurityWindowMoveTests(QuickshellCase):
    """The window moves by its title bar, stays on screen and only its button or Esc close it."""

    @unittest.skipUnless(QS, "quickshell requerido para probar el arrastre de la ventana")
    def test_drag_by_the_title_and_no_close_on_outside_click(self):
        self.run_qml("""
import QtQuick
import QtTest
import Quickshell
import qs.core

ShellRoot {
    id: root

    SelinuxService { id: sel; interpreter: "/nonexistent/swayshell-python3" }
    SelinuxContextsService { id: ctx; interpreter: "/nonexistent/swayshell-python3" }
    FirewallService { id: fw }
    SecurityWindow { id: win; selinux: sel; contexts: ctx; firewall: fw }

    Window {
        id: host
        visible: true
        width: 1280
        height: 800
        SecurityWindowBody { id: body; controller: win; anchors.fill: parent }
    }

    TestEvent { id: events }

    function find(item, name) {
        if (!item) return null;
        if (item.objectName === name) return item;
        for (const child of item.children || []) {
            const found = find(child, name);
            if (found) return found;
        }
        return null;
    }
    // In the coordinates of the body, which does not move while the frame does.
    function center(name) {
        const item = find(body, name);
        return item.mapToItem(body, item.width / 2, item.height / 2);
    }
    function click(point) {
        events.mouseClick(body, point.x, point.y, Qt.LeftButton, Qt.NoModifier, 0);
    }
    function drag(from, dx, dy) {
        events.mousePress(body, from.x, from.y, Qt.LeftButton, Qt.NoModifier, 0);
        for (let i = 1; i <= 5; ++i)
            events.mouseMove(body, from.x + dx * i / 5, from.y + dy * i / 5, 0, Qt.LeftButton,
                             Qt.NoModifier);
        events.mouseRelease(body, from.x + dx, from.y + dy, Qt.LeftButton, Qt.NoModifier, 0);
    }
    function at(x, y) {
        return Math.abs(body.frameItem.x - x) < 1 && Math.abs(body.frameItem.y - y) < 1;
    }
    function inside() {
        const frame = body.frameItem;
        return frame.x >= 0 && frame.y >= 0 && frame.x + frame.width <= body.width + 0.5
            && frame.y + frame.height <= body.height + 0.5;
    }

    property var failed: []
    function check(name, ok) { if (!ok) failed.push(name); }
    property real startX: 0
    property real startY: 0

    property var steps: [
        () => { win.openOn(null, "selinux"); host.requestActivate(); },
        () => {
            startX = body.frameItem.x;
            startY = body.frameItem.y;
            check("starts_centred", at(Math.round((body.width - body.frameItem.width) / 2),
                Math.round((body.height - body.frameItem.height) / 2)));
            click(Qt.point(5, 5));
            check("outside_click_keeps_it_open", win.open);
            const bar = find(body, "securityTitleBar");
            check("title_bar", bar !== null && find(bar, "securityTitle") !== null);
            if (!bar)
                return;
            drag(center("securityTitle"), 50, 30);
            check("moved_by_title", at(startX + 50, startY + 30));
            drag(center("securitySidebar"), -40, -20);
            check("not_moved_by_the_content", at(startX + 50, startY + 30));
            drag(center("securityTitle"), -3000, -3000);
            check("stops_top_left", at(0, 0));
            drag(center("securityTitle"), 3000, 3000);
            const right = body.width - body.frameItem.width;
            check("stops_right", Math.abs(body.frameItem.x - right) < 1 && inside());
            drag(center("securityTitle"), -10, 0);
            check("no_dead_zone", Math.abs(body.frameItem.x - (right - 10)) < 1);
            check("drag_keeps_it_open", win.open);
            host.width = 700;
            host.height = 480;
        },
        () => {
            check("smaller_screen_keeps_it_inside", inside());
            host.width = 1280;
            host.height = 800;
        },
        () => {
            if (!find(body, "securityClose")) {
                check("close_button", false);
                return;
            }
            click(center("securityClose"));
            check("close_button", !win.open);
            win.openOn(null, "selinux");
            body.focusCurrentPage();
            events.keyClick(Qt.Key_Escape, Qt.NoModifier, 0);
            check("escape", !win.open);
        }
    ]
    Timer {
        property int step: 0
        interval: 250
        running: true
        repeat: true
        onTriggered: {
            if (step < root.steps.length) {
                root.steps[step++]();
                return;
            }
            running = false;
            // console.warn: this test's final console.log does not show up in quickshell's output.
            console.warn("MOVE " + (root.failed.length ? root.failed.join(",") : "ok"));
            Qt.quit();
        }
    }
}
""", "MOVE ok")

    def test_the_surface_takes_input_only_over_the_frame(self):
        # The offscreen platform has no layer surface: the input mask that leaves the rest of the
        # desktop usable is checked in the source.
        window = (CORE / "SecurityWindow.qml").read_text(encoding="utf-8")
        self.assertIn("mask: Region { item: windowBody.frameItem }", window)


class SecurityWindowSourceTests(unittest.TestCase):
    def read(self, relative):
        return (ROOT / relative).read_text(encoding="utf-8")

    def test_the_permissive_list_checks_of_the_service_repeat_the_limits_of_the_helper(self):
        # The service checks the answer again with its own copy of the limit and of the name pattern:
        # they must be the ones the helper enforces, or one side would refuse what the other accepts.
        source = self.read("shell/core/SelinuxService.qml")
        start = source.index("function validPermissiveDomains(")
        body = source[start:source.index("\n    }\n", start)]
        limits = re.findall(r"list\.length > (\d+)\)", body)
        patterns = re.findall(r"/\^(.+?)\$/\.test\(entry\.name\)", body)
        self.assertEqual(limits, [str(selinux_lib.MAX_PERMISSIVE_DOMAINS)])
        self.assertEqual(patterns, [selinux_lib.PERMISSIVE_NAME_RE.pattern])

    def test_files_are_registered_and_the_old_window_is_gone(self):
        qmldir = self.read("shell/core/qmldir")
        for name in ("SelinuxService", "SelinuxSummaryView", "SelinuxBooleansView", "SelinuxContextsService",
                     "SelinuxContextsView", "SelinuxAlertsView", "SelinuxPackageTerminal", "SecurityWindow",
                     "SecurityWindowBody"):
            self.assertRegex(qmldir, r"(?m)^" + name + r" 1\.0 " + name + r"\.qml$")
        # The pure helpers are a library imported by path: they are not a qmldir type.
        self.assertNotIn("SelinuxContexts.js", qmldir)
        self.assertTrue((CORE / "SelinuxContexts.js").is_file())
        self.assertNotIn("FirewallWindow", qmldir)
        self.assertFalse((CORE / "FirewallWindow.qml").exists())
        for path in (ROOT / "shell").rglob("*.qml"):
            self.assertNotIn("FirewallWindow", path.read_text(encoding="utf-8"), str(path))

    def test_no_window_or_view_reads_the_alerts_when_it_opens(self):
        # sealert takes long and reads the audit log: nothing may start it just by opening something.
        # The view that offers the list calls it, only from its confirmation.
        service = CORE / "SelinuxService.qml"
        offering = CORE / "SelinuxAlertsView.qml"
        sources = sorted(path for pattern in ("*.qml", "*.js") for path in (ROOT / "shell").rglob(pattern))
        self.assertIn(service, sources)
        self.assertIn(offering, sources)
        self.assertIn(CORE / "SecurityWindowBody.qml", sources)
        for path in sources:
            if path not in (service, offering):
                self.assertNotIn("loadAlerts", path.read_text(encoding="utf-8"), str(path))
        # In the service it is only declared: not called, bound to a signal or handed on.
        self.assertEqual(service.read_text(encoding="utf-8").count("loadAlerts"), 1)
        # In the view there is one call, and a person reaches it by two clicks: the button that arms
        # the confirmation and the confirmation itself. Nothing else names either step.
        view = offering.read_text(encoding="utf-8")
        self.assertEqual(view.count("loadAlerts"), 1)
        self.assertEqual(view.count("armRead"), 2)
        self.assertIn("onClicked: if (interactive) view.armRead()", view)
        self.assertEqual(view.count("confirmPending"), 2)
        self.assertIn("onConfirmed: view.confirmPending()", view)

    def test_the_guide_no_longer_denies_the_return_to_enforcing(self):
        guide = " ".join(self.read("docs/SELINUX.md").split())
        for stale in ("El módulo no puede cambiar el modo", "única escritura del módulo",
                      "(no existe `setenforce`)", "no tiene `setenforce`"):
            self.assertNotIn(stale, guide)

    def test_the_service_keeps_no_unread_state_and_promises_only_what_it_reads_again(self):
        source = self.read("shell/core/SelinuxService.qml")
        self.assertNotIn("alertsTimedOut", source)
        # After a restorecon, a file context or a port there is nothing here to read again.
        self.assertNotIn("what the system has now is read again, whatever the outcome", source)

    def test_selinux_service_runs_nothing_until_refresh(self):
        source = self.read("shell/core/SelinuxService.qml")
        self.assertNotIn("Component.onCompleted", source)
        self.assertNotRegex(source, r"running:\s*true")
        self.assertNotRegex(source, r"Timer\s*\{[^}]*running:\s*true")
        # Each process starts in one place, and only the function that its action names starts it.
        for needle, function, argv in (
            ("process.running = true", "function summaryStart()", '[interpreter, "-B", helper, "summary"]'),
            ("booleansProcess.running = true", "function booleansStart()",
             '[interpreter, "-B", helper, "booleans"]'),
            ("previewProcess.running = true", "function previewStart()", '"preview-boolean", previewName'),
            ("applyProcess.running = true", "function applyBoolean(", '"set-boolean", name, value, scope]'),
            ("terminal.running = true", "function retryInTerminal(", '"--terminal"'),
            ("alertsProcess.running = true", "function loadAlerts()", '[interpreter, "-B", helper, "alerts"]'),
            ("actionPreviewProcess.running = true", "function actionPreviewStart()", '"preview-apply-alert-fix"'),
            ("actionProcess.running = true", "function applyActionRequest(", "request.action, ...request.arguments,"),
            ("permissivePreviewProcess.running = true", "function permissivePreviewStart()",
             '[interpreter, "-B", helper, "preview-list-permissive"]'),
            ("permissiveProcess.running = true", "function loadPermissive()",
             '[interpreter, "-B", helper, "list-permissive"]'),
            # #465: the read of the booleans with a saved change is one more explicit, previewed and
            # confirmed read.
            ("localBooleansPreviewProcess.running = true", "function localBooleansPreviewStart()",
             '[interpreter, "-B", helper, "preview-list-local-booleans"]'),
            ("localBooleansProcess.running = true", "function loadLocalBooleans()",
             '[interpreter, "-B", helper, "list-local-booleans"]'),
        ):
            self.assertEqual(source.count(needle), 1, needle)
            start = source.index(function)
            body = source[start:source.index("\n    }\n", start)]
            self.assertIn(needle, body, function)
            self.assertIn(argv, body, function)
        self.assertEqual(source.count(".running = true"), 12)
        # The booleans with a saved change are read only after the previewed command was confirmed.
        local_function = source[source.index("function loadLocalBooleans()"):]
        self.assertLess(local_function.index("localBooleansPreviewReady"),
                        local_function.index("localBooleansProcess.running = true"))
        # The permissive domains are read only after the previewed command was confirmed.
        permissive_function = source[source.index("function loadPermissive()"):]
        self.assertLess(permissive_function.index("permissivePreviewReady"),
                        permissive_function.index("permissiveProcess.running = true"))
        # The alerts are read only when asked: no function of the service asks by itself.
        self.assertEqual(source.count("loadAlerts("), 1)
        action_function = source[source.index("function applyActionRequest("):]
        self.assertLess(action_function.index("actionPreviewReady"),
                        action_function.index("actionProcess.running = true"))
        # The only change of mode the interface accepts in a preview goes to enforcing.
        library = self.read("shell/core/SelinuxAlerts.js")
        self.assertEqual(library.count('["setenforce", ["1"]]'), 1)
        self.assertEqual(library.count('"setenforce"'), 1)
        self.assertNotIn("pkexec", library)
        self.assertNotIn("SelinuxAlerts.js", self.read("shell/core/qmldir"))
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
        # The warning of each delicate boolean: the table of the service is the one of the backend.
        table_pair = r'"([a-z_]+)"\s*:\s*\(?"(selinux\.warn\.[a-z_]+)"'
        delicate = dict(re.findall(table_pair,
                                   backend[backend.index("DELICATE_BOOLEANS = {"):backend.index("WARNING_KEYS =")]))
        warnings = set(delicate.values())
        self.assertGreaterEqual(len(delicate), 12)
        start = source.index("readonly property var warningByBoolean")
        self.assertEqual(dict(re.findall(table_pair, source[start:source.index("})", start)])), delicate)
        for lang in ("es", "en"):
            table = json.loads(self.read("i18n/" + lang + ".json"))
            for key in backend_keys | set(APPLIED_KEYS) | warnings:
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

    def test_sidebar_divider_and_dimmed_cards_keep_their_contrast(self):
        # The line between the sidebar and the page is a border like the card borders: the opaque muted ink
        # (3:1 or more), never a see-through one (Qt.alpha(Theme.muted, 0.3) fell to about 1.1:1).
        body = self.read("shell/core/SecurityWindowBody.qml")
        divider = re.search(r"anchors\.bottom: parent\.bottom\s+width: Theme\.borderWidth\s+([^}]*)\}", body)
        self.assertIsNotNone(divider)
        self.assertRegex(divider[1], r"(?m)^\s*color: Theme\.muted$")
        for path in sorted((ROOT / "shell/core").glob("*.qml")):
            if path.name.startswith(("Security", "Selinux", "Firewall", "CommandConfirmation", "MissingPackage")):
                self.assertNotRegex(path.read_text(encoding="utf-8"), r"Qt\.alpha\(\s*Theme\.(?:muted|text)\b", path.name)
        # While a card is read again only its fill dims (surface at panel alpha times the disabled opacity), never
        # the text: the cards never fade through `opacity`.
        for name, condition in (("SelinuxSummaryView.qml", "view.reading && view.loaded"),
                                ("SelinuxBooleansView.qml", "view.reading && view.all.length > 0")):
            source = self.read("shell/core/" + name)
            # The expression may continue on the next lines (QML lines stay within 120 characters): only the line
            # breaks and the indentation between its tokens are free; the condition and both colours are exact.
            expected = (f"color: {condition} ? Qt.alpha(Theme.surface, Theme.panelAlpha * "
                        "Theme.disabledControlOpacity) : Theme.surfaceGlass")
            self.assertRegex(source, r"(?<![\w.])" + r"\s+".join(re.escape(token) for token in expected.split())
                             + r"(?![\w.])", name)
            self.assertNotRegex(source, r"opacity:\s*view\.reading", name)

    def test_start_menu_has_one_entry_for_the_security_window(self):
        panel = self.read("shell/modules/startmenu/Panel.qml")
        self.assertEqual(panel.count('item("firewall", "startmenu.firewall", "firewall",'), 1)
        self.assertNotIn('item("selinux"', panel)
        row = panel[panel.index('item("firewall"'):panel.index('item("disks"')]
        for word in ("SELinux", "Firewall", "Cortafuegos"):
            with self.subTest(word=word):
                self.assertIn(word, row)
        # Back to the section visited last, so neither section needs a row of its own.
        self.assertIn('controller.openModule(targetScreen, "security")', panel)
        for language, label in (("es", "SELinux y cortafuegos"), ("en", "SELinux and firewall")):
            with self.subTest(language=language):
                messages = json.loads(self.read(f"i18n/{language}.json"))
                self.assertEqual(messages["startmenu.firewall"], label)
                self.assertNotIn("startmenu.selinux", messages)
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
        # The card that confirms the read of the permissive domains lies under the status card: it is brought
        # into view with the same reveal as the focus (SelinuxQmlTests checks it in a low window), not by
        # going to the top of the page.
        handler = body[body.index("onReadConfirmingChanged"):]
        handler = handler[:handler.index("onConfirmationClosed")]
        self.assertIn("revealReadLater.restart()", handler)
        self.assertNotIn("contentY = 0", handler)
        self.assertIn("revealItem(selinuxView.readConfirmationCard)", body)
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
        # The reload button reads, one button only asks the window to show the booleans page, one arms the
        # return to Enforcing, which the confirmation card starts, and the last one only arms the read of
        # the permissive domains, which its own confirmation card starts.
        self.assertEqual(view.count("IconButton {"), 4)
        self.assertIn("onClicked: view.reload()", view)
        self.assertEqual(view.count("selinux.refresh()"), 1)
        self.assertIn("onClicked: view.booleansRequested()", view)
        self.assertIn("onClicked: if (interactive) view.armPermissive()", view)
        self.assertIn("onConfirmed: view.confirmEnforcing()", view)
        self.assertIn("onConfirmed: view.confirmRead()", view)
        self.assertEqual(view.count("applyEnforcing("), 1)
        self.assertNotRegex(view, r"selinux\.(applyBoolean|requestPreview|loadBooleans|retryInTerminal|applyFix)")

    def test_alerts_are_read_only_from_the_confirmation_with_the_shown_command(self):
        view = self.read("shell/core/SelinuxAlertsView.qml")
        self.assertEqual(view.count("loadAlerts("), 1)
        start = view.index("function confirmPending()")
        self.assertIn("loadAlerts(", view[start:view.index("\n    }\n", start)])
        for name in ("SecurityWindow.qml", "SecurityWindowBody.qml", "SelinuxPackageTerminal.qml"):
            self.assertNotIn("loadAlerts(", self.read("shell/core/" + name), name)
        # The view never runs a helper or a command, and draws no rich text.
        self.assertNotRegex(view, r"\b(Process|execDetached|systemd-run|pkexec|sudo|setenforce|semanage)\b")
        self.assertNotRegex(view, r"Text\.(RichText|StyledText|AutoText|MarkdownText)")
        # The command on the confirmation is the one the helper runs.
        self.assertIn('const readCommand = "/usr/bin/sealert -l \'*\'";', self.read("shell/core/SelinuxAlerts.js"))
        self.assertIn('[path, "-l", "*"]', self.read("lib/swayshell/selinux.py"))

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
        # (#465: the read of the booleans with a saved change has its own card, which takes the keys
        # the same way and is cancelled with Esc too, as in the summary page.)
        self.assertIn("Keys.forwardTo: confirming ? [confirmationCard.focusedButton]\n"
                      "        : localReadConfirming ? [localCard.focusedButton] : []", view)
        self.assertIn("Keys.onEscapePressed", view)
        self.assertIn("event.accepted = confirming || localReadConfirming;", view)
        # No persistence label is invented and no text is written in the view: the group of the booleans
        # with a saved change (#465) is named by its i18n key and filled by the confirmed read of the
        # service.
        self.assertNotRegex(view, r"semanage|\"Modificados\"")

    def test_contexts_service_and_view_run_only_what_was_previewed(self):
        service = self.read("shell/core/SelinuxContextsService.qml")
        view = self.read("shell/core/SelinuxContextsView.qml")
        library = self.read("shell/core/SelinuxContexts.js")
        window = self.read("shell/core/SecurityWindow.qml")
        body = self.read("shell/core/SecurityWindowBody.qml")

        def code(source):
            return "\n".join(line for line in source.splitlines() if not line.strip().startswith("//"))

        # Nothing runs when the page loads: the two processes start in one place each.
        for source in (service, view):
            self.assertNotIn("Component.onCompleted", source)
            self.assertNotRegex(source, r"running:\s*true")
        self.assertEqual(service.count(".running = true"), 4)
        self.assertEqual(service.count("previewProcess.running = true"), 1)
        self.assertEqual(service.count("applyProcess.running = true"), 1)
        self.assertEqual(service.count("terminal.running = true"), 1)
        # The read as the user (file rules, label) starts in one place, after the request is validated,
        # one at a time, with a fixed argv, and only a click of the page asks for it.
        self.assertEqual(service.count("readProcess.running = true"), 1)
        read_function = service[service.index("function requestRead("):service.index("function requestFileRules(")]
        self.assertIn("if (reading || readProcess.running)", read_function)
        self.assertLess(read_function.index("Contexts.validReadRequest(request)"),
                        read_function.index("readProcess.running = true"))
        self.assertIn('[interpreter, "-B", helper, request.action, ...Contexts.readArguments(request)]', read_function)
        self.assertEqual(view.count("contexts.requestFileRules("), 1)
        self.assertEqual(view.count("contexts.requestLabel("), 1)
        self.assertNotIn("requestRead(", view)
        for source in (window, body):
            self.assertNotRegex(source, r"requestFileRules|requestLabel|requestRead|readProcess")
        self.assertIn("if (readIdle)", view[view.index("function loadFileRules()"):])
        self.assertIn("if (readIdle && labelValid)", view[view.index("function checkLabel()"):])
        # The read of the ports of the whole policy is the explicit, confirmed Polkit read, never a read here.
        self.assertIn('"list-policy-ports": [""]', service)
        self.assertIn("arm(policyRequest, false, false)", view)
        preview_start = service[service.index("function previewStart()"):]
        self.assertIn('"preview-" + previewRequest.action', preview_start[:400])
        # An action starts only after the preview on screen is compared with the request.
        apply_function = service[service.index("function applyRequest("):]
        self.assertLess(apply_function.index("!previewMatches(request)"),
                        apply_function.index("applyProcess.running = true"))
        self.assertIn("Contexts.cliArguments(request, rules)", apply_function)
        # The answer of a preview is compared with the exact commands before it is kept.
        self.assertIn("Contexts.commandsMatch(commands, previewRequest)", service)
        self.assertIn("Contexts.revertMatches(parsed.revert, previewRequest)", service)
        # The same change in a terminal runs only after the preview on screen is compared with the request,
        # as the user (systemd-run --user, never elevated), through the helper's terminal mode.
        terminal_function = service[service.index("function retryInTerminal("):service.index("function terminalFinished(")]
        self.assertLess(terminal_function.index("!previewMatches(request)"),
                        terminal_function.index("terminal.running = true"))
        self.assertIn("!canRetryInTerminal", terminal_function)
        self.assertIn("Contexts.sameRequest(request, lastRequest)", terminal_function)
        self.assertIn('"--terminal", I18n.selectedLanguage', terminal_function)
        self.assertIn("Contexts.cliArguments(request, rules)", terminal_function)
        self.assertIn('"/usr/bin/systemd-run", "--user"', terminal_function)
        self.assertNotRegex(terminal_function, r"pkexec|sudo|setenforce|execDetached")
        self.assertIn("if (terminalNeverStarted)", service)
        self.assertEqual(window.count("contexts.terminalRunning"), 2)
        self.assertNotRegex(body, r"MouseArea \{[^}]*controller\.close\(\)")
        # Only the confirmation of a previewed retry starts it, and the click of the button only arms it.
        self.assertEqual(view.count("contexts.retryInTerminal("), 1)
        confirm_body = view[view.index("function confirmPending()"):view.index("function typeLabel(")]
        self.assertIn("if (confirmViaTerminal)", confirm_body)
        self.assertLess(confirm_body.index("canConfirmPending"), confirm_body.index("contexts.retryInTerminal("))
        self.assertIn("contexts.retryInTerminal(pendingConfirmation)", confirm_body)
        arm_terminal = view[view.index("function armRetryTerminal("):]
        arm_terminal = arm_terminal[:arm_terminal.index("\n    }")]
        self.assertNotIn("retryInTerminal(", arm_terminal)
        self.assertIn("contexts.canRetryInTerminal", arm_terminal)
        self.assertIn("arm(contexts.lastRequest, true, true)", arm_terminal)
        # The link to the firewall only prefills the form of the other page: no action of its own.
        firewall = self.read("shell/core/FirewallView.qml")
        prefill = firewall[firewall.index("function prefillPort("):]
        prefill = prefill[:prefill.index("\n    }")]
        self.assertIn("cancelConfirmation()", prefill)
        self.assertNotRegex(prefill, r"firewall\.|armConfirmation|submitPort|addPort|requestPreview|\brun\(")
        self.assertNotRegex(code(view), r"\bfirewall\.|FirewallService|firewallView")
        self.assertIn("signal firewallRequested(string port, string protocol)", view)
        self.assertIn("onFirewallRequested: (port, protocol) => rootItem.openFirewallWith(port, protocol)", body)
        open_with = body[body.index("function openFirewallWith("):]
        open_with = open_with[:open_with.index("\n    }")]
        self.assertIn("firewallView.prefillPort(port, protocol)", open_with)
        self.assertNotRegex(open_with, r"confirmPending|applyRequest|armConfirmation|submitPort|addPort")
        # Nothing here raises privileges: pkexec lives only in the commands that are compared with.
        service_code = code(service).replace(code(terminal_function), "")
        for source in (service_code, code(view)):
            self.assertNotRegex(source, r"\b(setenforce|sudo|execDetached|systemd-run|pkexec|runAsRoot)\b")
            self.assertNotIn("stdinEnabled: true", source)
        self.assertNotRegex(code(view), r"\b(Process|SplitParser|MouseArea|TextField|Switch|CheckBox)\b")
        self.assertEqual(code(library).count("pkexec"), 1)
        self.assertIn('"/usr/bin/pkexec "', library)
        # The view arms a confirmation; it applies only through the service and only what was previewed.
        self.assertEqual(view.count("contexts.applyRequest("), 1)
        confirm = view[view.index("function confirmPending()"):view.index("function typeLabel(")]
        self.assertIn("canConfirmPending", confirm)
        self.assertIn("contexts.requestPreview(pendingConfirmation)", view)
        self.assertIn("contexts.previewMatches(pendingConfirmation)", view)
        self.assertIn("steps: view.contexts && view.contexts.previewSteps", view)
        self.assertIn("Keys.forwardTo: confirming ? [confirmationCard.focusedButton] : []", view)
        self.assertIn("Keys.onEscapePressed", view)
        # The limits of the helper: 160 s a rule, 300 s a relabel, and the read of the rules.
        backend = self.read("lib/swayshell/selinux.py")
        self.assertIn("PERMANENT_TIMEOUT_SECONDS = 160", backend)
        self.assertIn("RELABEL_TIMEOUT_SECONDS = 300", backend)
        self.assertIn("const ruleSeconds = 160;", library)
        self.assertIn("const relabelSeconds = 300;", library)
        self.assertIn("Contexts.seconds(request, steps) * 1000 + marginMs", service)
        # The error keys are the backend ones, and the success keys are the ones it can answer with.
        block = re.search(r"ERROR_KEYS = frozenset\(\{(.*?)\}\)", backend, re.DOTALL)
        self.assertIsNotNone(block)
        start = service.index("readonly property var errorKeys")
        listed = set(re.findall(r'"(selinux\.[a-z_.]+)"', service[start:service.index("]", start)]))
        self.assertEqual(listed, set(re.findall(r'"(selinux\.[a-z_.]+)"', block.group(1))))
        start = service.index("readonly property var appliedKeys")
        applied = set(re.findall(r'"(selinux\.[a-z_.]+)"', service[start:service.index("})", start)]))
        self.assertTrue(applied)
        self.assertLessEqual(applied, set(APPLIED_KEYS))
        # The page is in the window, reads nothing when it opens and locks while it works.
        self.assertIn('id: "contexts"', window)
        self.assertIn("property var contexts: defaultContexts", window)
        self.assertIn("SelinuxContextsService {", window)
        self.assertIn("SelinuxContextsView {", body)
        self.assertIn("contextsView.cancelConfirmation()", body)
        refresh = window[window.index("function refresh()"):window.index("function selectPage")]
        self.assertLess(refresh.index('page === "contexts"'), refresh.index("loadBooleans"))
        self.assertNotIn("contexts.", refresh)
        # Only the rules the user loaded travel with a port action, as the last JSON argument.
        self.assertIn("[request.protocol, request.port, request.type].concat(json)", library)
        self.assertIn("[request.protocol, request.port].concat(json)", library)

    def test_new_qml_uses_only_theme_colours(self):
        for name in ("SelinuxSummaryView.qml", "SelinuxService.qml", "SecurityWindow.qml", "SecurityWindowBody.qml",
                     "SelinuxBooleansView.qml", "SelinuxBooleans.js", "SelinuxContextsView.qml",
                     "SelinuxContextsService.qml", "SelinuxContexts.js", "SelinuxAlerts.js",
                     "SelinuxAlertsView.qml", "SelinuxPackageTerminal.qml"):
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
        # The texts of the contexts page: all of them in both languages, with the same placeholders.
        context_keys = sorted(key for key in tables["es"] if key.startswith("selinux.ctx_")) + [
            "selinux.contexts_title", "selinux.ports_loaded", "security.nav_selinux_contexts"]
        self.assertGreater(len(context_keys), 40)
        for suffix in ("tab_files", "tab_ports", "relabel_single", "relabel_recursive"):
            self.assertIn("selinux.ctx_" + suffix, context_keys)
        for key in context_keys:
            for lang, table in tables.items():
                self.assertTrue(table.get(key, "").strip(), (lang, key))
                self.assertIsNone(banned.search(table[key]), (lang, key))
            self.assertEqual(set(re.findall(r"\{(\w+)\}", tables["es"][key])),
                             set(re.findall(r"\{(\w+)\}", tables["en"][key])), key)
        self.assertEqual(set(re.findall(r"\{(\w+)\}", tables["en"]["selinux.ctx_ports_summary"])),
                         {"shown", "total"})
        self.assertEqual(set(re.findall(r"\{(\w+)\}", tables["en"]["selinux.ctx_open_firewall"])),
                         {"port", "protocol"})
        for key in ("ctx_retry_ports_note", "ctx_terminal_done", "ctx_terminal_done_ports", "ctx_open_firewall"):
            self.assertIn("selinux." + key, context_keys)
        # After a change of ports in a terminal both lists are dropped: the message names the policy one too.
        for lang, word in (("es", "política"), ("en", "policy")):
            self.assertIn(word, tables[lang]["selinux.ctx_terminal_done_ports"], lang)
        for key in ("selinux.retry_terminal", "selinux.terminal_note"):
            for lang, table in tables.items():
                self.assertTrue(table.get(key, "").strip(), (lang, key))
        # The texts of the alerts page and of the return to Enforcing: both languages, same placeholders.
        alert_keys = sorted(key for key in tables["es"] if key.startswith("selinux.alerts_")) + [
            "selinux.return_enforcing", "selinux.enforcing_confirm", "selinux.enforcing_applying",
            "security.nav_selinux_alerts"]
        for suffix in ("read_confirm", "advanced", "do_boolean_on", "do_boolean_off_persistent",
                       "do_restorecon_recursive", "do_port", "suggested_low", "filter_fixable"):
            self.assertIn("selinux.alerts_" + suffix, alert_keys)
        # The confirmation names both commands the reading runs.
        for lang, table in tables.items():
            self.assertIn("getsebool -a", table["selinux.alerts_read_confirm"], lang)
        for key in alert_keys:
            for lang, table in tables.items():
                self.assertTrue(table.get(key, "").strip(), (lang, key))
                self.assertIsNone(banned.search(table[key]), (lang, key))
            self.assertEqual(set(re.findall(r"\{(\w+)\}", tables["es"][key])),
                             set(re.findall(r"\{(\w+)\}", tables["en"][key])), key)
        for name in ("SelinuxSummaryView.qml", "SecurityWindow.qml", "SecurityWindowBody.qml", "SelinuxService.qml",
                     "SelinuxBooleansView.qml", "SelinuxContextsView.qml", "SelinuxContextsService.qml",
                     "SelinuxAlertsView.qml", "SelinuxPackageTerminal.qml"):
            source = self.read("shell/core/" + name)
            for key in re.findall(r'(?:I18n\.t\(|failRead\(|failApply\(|failBooleans\(|messageKey \|\| )"([a-z_.]+)"',
                                  source):
                if key.endswith(("_", ".")):  # a prefix completed at run time
                    self.assertTrue(any(name.startswith(key) for name in tables["es"]), key)
                    continue
                for lang, table in tables.items():
                    self.assertIn(key, table, (name, lang, key))

    def qml_block(self, source, marker, size=900):
        start = source.index(marker)
        return source[start:start + size]

    def test_firewall_choices_announce_the_selected_one(self):
        source = self.read("shell/core/FirewallView.qml")
        # A highlight is only a look: a screen reader needs `checkable` and `checked`.
        for marker in ('label: I18n.t("firewall.tab_" + modelData)', "label: I18n.t(modelData)",
                       "label: Theme.plainText(modelData, 32)", "label: Theme.plainText(modelData, 64)",
                       'label: I18n.t("firewall.mode_port")', 'label: I18n.t("firewall.mode_service")',
                       "label: modelData.toUpperCase()",
                       'label: Theme.plainText(modelData.label + " (" + modelData.port + ")"',
                       'label: I18n.t("firewall.new_rule")', 'label: I18n.t("firewall.advanced_rules")'):
            # Up to this button's own handler, however long its lines are.
            start = source.index(marker)
            block = source[start:source.index("onClicked", start)]
            self.assertNotIn("}", block, marker)  # no other object's properties can count
            self.assertIn("checkable: true", block, marker)
            self.assertIn("checked: ", block, marker)

    def test_repeated_firewall_buttons_say_what_they_act_on(self):
        source = self.read("shell/core/FirewallView.qml")
        self.assertIn('description: Theme.plainText(policyRow.heading, 48) + ": " + label', source)
        self.assertIn('I18n.t("firewall.remove_named"', self.qml_block(source, 'objectName: "firewallRemoveRule"'))
        contexts = self.read("shell/core/SelinuxContextsView.qml")
        self.assertIn('I18n.t("selinux.ctx_port_remove_named"',
                      self.qml_block(contexts, 'objectName: "selinuxCtxPortRemove_"'))
        for lang in ("es", "en"):
            table = json.loads(self.read(f"i18n/{lang}.json"))
            self.assertIn("{rule}", table["firewall.remove_named"], lang)
            self.assertIn("{rule}", table["selinux.ctx_port_remove_named"], lang)

    def test_invalid_fields_explain_themselves(self):
        contexts = self.read("shell/core/SelinuxContextsView.qml")
        fields = contexts.count("ThemedField {")
        invalid = contexts.count("invalid: view.")
        self.assertLessEqual(invalid, fields)
        self.assertEqual(contexts.count("description: invalid ? I18n.t("), invalid)
        self.assertEqual(contexts.count("FieldError { field: "), invalid)
        firewall = self.read("shell/core/FirewallView.qml")
        self.assertIn('description: invalid ? I18n.t("firewall.port_invalid") : ""', firewall)

    def test_groups_of_choices_have_a_name(self):
        contexts = self.read("shell/core/SelinuxContextsView.qml")
        uses = re.findall(r"^ +Choices \{\n(.*?)\n +\}", contexts, re.MULTILINE | re.DOTALL)
        self.assertEqual(len(uses), contexts.count("Choices {"))
        for body in uses:
            self.assertIn("Accessible.name: ", body)
        firewall = self.read("shell/core/FirewallView.qml")
        names = re.findall(r"Accessible\.role: Accessible\.Grouping\n +Accessible\.name: (.+)", firewall)
        self.assertEqual(len(names), firewall.count("Accessible.role: Accessible.Grouping"))
        for key in ("zone", "duration", "rule_mode", "protocol", "mode_service", "rule_zone"):
            self.assertIn(f'I18n.t("firewall.{key}")', names)
            for lang in ("es", "en"):
                self.assertTrue(json.loads(self.read(f"i18n/{lang}.json"))[f"firewall.{key}"].strip(), (lang, key))
        self.assertIn("Theme.plainText(policyRow.heading, 48)", names)  # incoming or outgoing
        self.assertRegex(firewall, r'Accessible\.role: Accessible\.PageTabList\n'
                                   r' +Accessible\.name: I18n\.t\("firewall\.tabs"\)')
        for lang in ("es", "en"):
            self.assertTrue(json.loads(self.read(f"i18n/{lang}.json"))["firewall.tabs"].strip(), lang)

    def test_the_titles_of_the_window_are_headings_and_are_not_cut(self):
        for name, marker in (("CommandConfirmationCard.qml", "component Heading: Text"),
                             ("MissingPackageCard.qml", "text: card.title"),
                             ("SecurityWindowBody.qml", 'text: I18n.t("security.title")'),
                             ("SecurityWindowBody.qml", 'objectName: "securityGroup_"'),
                             ("SelinuxAlertsView.qml", "component Title: Note")):
            source = self.read("shell/core/" + name)
            start = source.index(marker)
            block = source[start:source.index("}", start)]
            self.assertIn("Accessible.role: Accessible.Heading", block, (name, marker))
            self.assertNotIn("elide", block, (name, marker))
        self.assertNotIn("elide", self.read("shell/core/SecurityWindowBody.qml"))

    def test_long_names_keep_what_tells_two_buttons_apart(self):
        self.assertIn("Theme.plainText(description || label, accessibleNameLimit)",
                      self.read("shell/ui/IconButton.qml"))
        self.assertIn("accessibleNameLimit: 8192", self.qml_block(
            self.read("shell/core/FirewallView.qml"), 'objectName: "firewallRemoveRule"'))
        self.assertIn("accessibleNameLimit: 8192", self.qml_block(
            self.read("shell/core/SelinuxAlertsView.qml"), "component ActionButton: IconButton"))

    def test_the_relabel_path_says_why_it_is_not_accepted(self):
        contexts = self.read("shell/core/SelinuxContextsView.qml")
        self.assertIn("description: invalid ? I18n.t(view.fileRelabelReason)", contexts)
        for key in ("ctx_invalid_path", "ctx_invalid_rule_first", "ctx_invalid_inside"):
            self.assertIn(f'"selinux.{key}"', contexts)
            for lang in ("es", "en"):
                self.assertTrue(json.loads(self.read(f"i18n/{lang}.json"))[f"selinux.{key}"].strip(), (lang, key))

    def test_headings_and_keyboard_scrolling_of_the_firewall(self):
        source = self.read("shell/core/FirewallView.qml")
        heading = self.qml_block(source, "component SectionHeading: Text", 500)
        self.assertIn("Accessible.role: Accessible.Heading", heading)
        self.assertNotIn("elide", heading)
        activity = self.qml_block(source, 'objectName: "firewallActivityList"', 1200)
        for part in ("activeFocusOnTab: ", "Keys.onUpPressed", "Keys.onDownPressed", "Accessible.name: "):
            self.assertIn(part, activity, part)
        # Disabling the firewall is not offered, and no comment says it is.
        self.assertNotIn("disabling the firewall", source)
        # The names of the fields of a confirmation are never cut.
        card = self.read("shell/core/CommandConfirmationCard.qml")
        self.assertNotIn("elide", self.qml_block(card, "component Field: Row", 500))

    def test_rows_describe_what_their_name_does_not_say(self):
        self.assertIn("Accessible.description: accessibleDescription", self.read("shell/ui/ListRow.qml"))
        self.assertIn("accessibleDescription: ", self.read("shell/core/FirewallView.qml"))
        self.assertIn("accessibleDescription: ", self.read("shell/core/SelinuxBooleansView.qml"))

    def test_documentation_mentions_the_window(self):
        self.assertIn("SecurityWindow", self.read("docs/SELINUX.md"))
        self.assertIn("SecurityWindow", self.read("CHANGELOG.md"))
        self.assertNotIn("FirewallWindow", self.read("docs/FIREWALL.md"))
        docs = self.read("docs/SELINUX.md")
        self.assertIn("## Interfaz de contextos y puertos (PR 5b)", docs)
        self.assertIn("Cargar personalizaciones completas", docs)
        self.assertIn("#202", self.read("CHANGELOG.md"))
        section = docs[docs.index("## Interfaz de contextos y puertos (PR 5b)"):]
        section = section.split("\n## ", 2)[0] if section.count("\n## ") else section
        self.assertLessEqual(max(len(line) for line in section.splitlines()), 90)

    def test_documentation_lists_the_port_reads_and_arguments(self):
        docs = self.read("docs/SELINUX.md")
        start = docs.index("## Contextos de archivos y etiquetas de puertos (backend, PR 5a)")
        backend = docs[start:docs.index("## Interfaz de contextos y puertos (PR 5b)")]
        for text in ("| `list-policy-ports` |", "`preview-list-policy-ports`", "`check-label`"):
            self.assertIn(text, backend)
        for action in ("preview-apply-alert-fix", "apply-alert-fix"):
            self.assertIn(f"| `{action} <true\\|false> <sugerencia> [<locales> <política>]` |", docs)
        # The limit of undoing a removal is told where the way back is described and in the changelog.
        interface = docs[docs.index("## Interfaz de contextos y puertos (PR 5b)"):]
        interface = interface[:interface.index("### Reintento en una terminal")]
        self.assertIn("volver a añadir", " ".join(interface.split()))
        self.assertIn("volver a añadir", " ".join(self.read("CHANGELOG.md").split()))
        design = self.read("docs/DISENO-SELINUX-FIREWALL.md")
        bridge = design[design.index("- **Nuevo `shell/core/selinux_cli.py`**"):]
        bridge = bridge[:bridge.index("- **Modificación")]
        for action in ("preview-list-local-ports", "list-local-ports", "preview-list-policy-ports",
                       "list-policy-ports", "preview-list-permissive", "list-permissive",
                       "list-file-rules", "check-label"):
            self.assertIn(f"`{action}`", bridge)
        summary = design[design.index("### 2.1 Pantalla: SELinux"):]
        summary = " ".join(summary[:summary.index("```text")].split())
        for text in ("list-permissive", "se olvida", "Dominios permisivos"):
            self.assertIn(text, summary)

    def test_design_line_references_point_at_the_code_they_name(self):
        # #349: the cited ranges of the design document drifted from the code they name.
        # Every `file:N`, `file:N-M` and `file:N,M-K` citation of the design document is
        # checked against the code, and so is the short form (`:N-M`, with no file name),
        # which takes the file of the nearest citation before it (full or short, so short
        # forms chain) when that one is on the same line or the line just above. Each citation must have
        # an entry below, so none can be added without checking where it points; each
        # entry gives the first and the last line of the cited range (so a range that
        # ends in the middle of a block, or keeps a blank line, is found) and the text
        # the range must hold.
        design = self.read("docs/DISENO-SELINUX-FIREWALL.md")
        fw = "lib/swayshell/firewall.py"
        db = "lib/swayshell/firewalld_dbus.py"
        pu = "lib/swayshell/privileged_unit.py"
        view = "shell/core/FirewallView.qml"
        service = "shell/core/FirewallService.qml"
        backend_unsupported = 'raise FirewallError("firewall.backend_unsupported")'
        # (file, citation) -> (first line starts with, last line starts with, text held by the range)
        expected = {
            (fw, "42"): ('ENV_PATH = "/usr/bin/env"', None, ()),
            (fw, "42-45"): ("ENV_PATH = ", "LANGUAGE_ENV = ", ('"LC_ALL=C"', '"LANG=C"', '"LANGUAGE="')),
            (fw, "47-48"): ("SS_PATHS = ", "JOURNALCTL_PATHS = ", ('"/usr/sbin/ss"', '"/usr/bin/journalctl"')),
            (fw, "56"): ('BACKENDS = ("firewalld", "ufw")', None, ()),
            (fw, "636-644"): ("def argv_set_enabled", backend_unsupported, ('"--force", "enable"',)),
            (fw, "647-651"): ("def argv_set_policy", 'return [pkexec, ufw, "default"', ()),
            (fw, "661-703"): ("def argv_add_port", backend_unsupported,
                              ("def argv_remove_port", "def argv_add_service", '"delete", "allow"', '"allow", spec')),
            (fw, "716-722"): ("def argv_remove_ufw_rule", 'return [pkexec, ufw, "--force", "delete", valid_action, valid_t',
                              ()),
            (fw, "725-734"): ("def argv_firewalld_permanent", '"--" + action + "=" + target]', ('"--permanent"',)),
            (fw, "737-751"): ("def argv_firewalld_interface_permanent", '"--change-interface=" + interface]',
                              ('"--permanent"',)),
            (fw, "754-757"): ("def argv_firewalld_runtime_to_permanent", 'return [pkexec, firewall_cmd, "--runtime-to',
                              ()),
            (fw, "785-816"): ("def wrap_privileged_argv", "]", ("*argv,",)),
            (fw, "785-801"): ("def wrap_privileged_argv", "env_flags.extend(", ("LANGUAGE_ENV",)),
            (fw, "794"): ("return [ENV_PATH, *LANGUAGE_ENV, *argv]", None, ()),
            (fw, "819-835"): ("def _run_privileged", "return result", ("stop_argv",)),
            (fw, "1116-1145"): ("def _firewalld_zone_targets", "return targets", ("known", "_firewalld_zone_file_target(")),
            (fw, "1658-1673"): ("def read_activity", "return payload",
                                ("SS_PATHS", "JOURNALCTL_PATHS", "first_executable(paths, exists)")),
            (fw, "1745-1750"): ("fw_unit = runner(", 'return "ufw"', ('"is-active", "firewalld.service"',
                                                                      '"is-active", "ufw.service"')),
            (fw, "1759-1792"): ("def read_boot_state", 'return ("disabled" if disabled else "unknown"), conf_off',
                                ()),
            (fw, "2112-2134"): ("for zone in zones:", "raise", ('if error.kind in ("denied", "timeout")',
                                                                  "_SKIP_PERMANENT_READ", "break")),
            (fw, "2148-2165"): ("def _read_firewalld(", "return result",
                                ('"inactive"', "_read_firewalld_cmd(", '"unavailable": "firewall.unavailable"')),
            (fw, "2174"): ("unit = runner(", None, ('"is-active", "firewalld.service"',)),
            (fw, "2219-2220"): ('result = _run_privileged(runner, [bins["pkexec"]',
                                "timeout=READ_PRIVILEGED_TIMEOUT_SECONDS)", ("*argv",)),
            (fw, "2410"): ("unit = runner(", None, ('"is-active", "ufw.service"',)),
            (fw, "2442-2446"): ("target, zone = _firewalld_runtime_target", "zone = validate_zone(client.get_default_zone",
                                ()),
            (fw, "2642"): ('if action == "set-enabled"', None, ()),
            (fw, "2713"): ('if action == "set-enabled"', None, ()),
            (fw, "2820"): ('elif action == "set-enabled"', None, ()),
            (db, "18"): ("GDBUS_PATHS = (", None, ()),
            (db, "24-47"): ("METHODS = {", '"setDefaultZone", "StartUnit", "changeZoneOfInterface"})',
                            ("WRITE_METHODS = ",)),
            (db, "27"): ('"setDefaultZone": (BUS_NAME, "(s)")', None, ()),
            (db, "28"): ('"StartUnit": (SYSTEMD_INTERFACE, "(ss)")', None, ()),
            (db, "30"): ('"changeZoneOfInterface": (ZONE_INTERFACE, "(ss)")', None, ()),
            (db, "35"): ('"addPort": (ZONE_INTERFACE, "(sssi)")', None, ()),
            (db, "36"): ('"removePort": (ZONE_INTERFACE, "(sss)")', None, ()),
            (db, "37"): ('"addService": (ZONE_INTERFACE, "(ssi)")', None, ()),
            (db, "38"): ('"removeService": (ZONE_INTERFACE, "(ss)")', None, ()),
            (db, "255-329"): ("def _call", "raise _error(error, writing=writing) from error", ()),
            (db, "297-318"): ("executable = gdbus_executable()", "return parse_reply(result.stdout)",
                              ("gdbus_argv(",)),
            (db, "334-336"): ("def set_default_zone", 'return self._call("setDefaultZone"', ()),
            (db, "338-343"): ("def set_enabled", 'return self._call("StartUnit", "firewalld.service", "replace")',
                              ()),
            (db, "348-350"): ("def change_zone_of_interface", 'return self._call("changeZoneOfInterface"', ()),
            (db, "375-376"): ("def add_port", 'return self._call("addPort"', ()),
            (db, "378-379"): ("def remove_port", 'return self._call("removePort"', ()),
            (db, "386-387"): ("def add_service", 'return self._call("addService"', ()),
            (db, "389-390"): ("def remove_service", 'return self._call("removeService"', ()),
            (pu, "29-33"): ("def unit_flags", '"-p", "".join(("TimeoutStopSec="', ()),
            (pu, "36-45"): ("def stop_argv", "return []", ('"stop"',)),
            (view, "1419-1426"): ("IconButton {", "}", ('objectName: "firewallActivate"',)),
            (service, "215-219"): ("// Only activation exists", "}", ("function activate()", '"set-enabled", "on"')),
            ("shell/core/Theme.qml", "72"): ("readonly property color barForeground", None, ("< 4.5",)),
            ("shell/core/Icons.qml", "56"): ('"windows-vm": "', None, ('"terminal": ">_"',)),
            ("shell/core/Icons.qml", "100"):('"windows-vm": "', None, ('"terminal": "\\uDB80\\uDD8D"',)),
        }
        cited = self.design_line_citations(design, {Path(path).name: path for path, _ in expected})
        self.assertTrue(cited)
        # Every citation of the document has an entry, and every entry is cited.
        self.assertEqual(sorted({key for _, key in cited}), sorted(expected))
        for line_number, (path, item) in cited:
            first, _, last = item.partition("-")
            first, last = int(first), int(last or first)
            lines = self.read(path).splitlines()
            where = f"{path}:{item} (docs/DISENO-SELINUX-FIREWALL.md:{line_number})"
            self.assertLessEqual(last, len(lines), where)
            self.assertLessEqual(first, last, where)
            starts, ends, needles = expected[(path, item)]
            self.assertTrue(lines[first - 1].strip().startswith(starts), f"{where}: starts at {lines[first - 1]!r}")
            if ends is not None:
                self.assertTrue(lines[last - 1].strip().startswith(ends), f"{where}: ends at {lines[last - 1]!r}")
            text = "\n".join(lines[first - 1:last])
            for needle in needles:
                self.assertIn(needle, text, where)
        # The ranges that used to be cited for the same code must not come back.
        for stale in ("firewall.py:343-351", "firewalld_dbus.py:312-317", "FirewallView.qml:1053-1060",
                      "FirewallView.qml:1241-1248", "FirewallView.qml:1245-1252",
                      "FirewallView.qml:1261-1268", "FirewallView.qml:1297-1304",
                      "FirewallView.qml:1389-1396", "FirewallView.qml:1411-1418",
                      "FirewallView.qml:1416-1423"):
            self.assertNotIn(stale, design)

    @staticmethod
    def design_line_citations(design, paths):
        """(document line, (file, one line or `N-M` range)) for each citation, with `:N-M` read as the
        file of the nearest citation before it (full or short, so short forms chain), which must be on
        the same line or the line just above; any other distance raises AssertionError."""
        pattern = re.compile(r"(?<![\w/.-])(?P<file>(?:[\w.-]+/)*[\w.-]+\.(?:py|qml))?:(?P<spec>\d+(?:-\d+)?"
                             r"(?:,\d+(?:-\d+)?)*)(?!\d)")
        found, previous = [], None
        for number, line in enumerate(design.splitlines(), 1):
            for match in pattern.finditer(line):
                if match["file"]:
                    path = paths[Path(match["file"]).name]
                elif previous is None or number - previous[0] > 1:
                    raise AssertionError(f"docs/DISENO-SELINUX-FIREWALL.md:{number}: no file for {match[0]!r}")
                else:
                    path = previous[1]
                previous = (number, path)
                found.extend((number, (path, item)) for item in match["spec"].split(","))
        return found

    def test_design_line_citations_include_the_short_form(self):
        paths = {"a.py": "lib/a.py", "b.qml": "shell/b.qml"}
        text = "x (`a.py:1,2-3`), `:4` and (`b.qml:5`)\n   | (`:6-7`) | y `lib/a.py:8-9`\n"
        self.assertEqual(self.design_line_citations(text, paths),
                         [(1, ("lib/a.py", "1")), (1, ("lib/a.py", "2-3")), (1, ("lib/a.py", "4")),
                          (1, ("shell/b.qml", "5")), (2, ("shell/b.qml", "6-7")), (2, ("lib/a.py", "8-9"))])
        # The line just above is the limit: a distance of 2 is already too far, and a chain
        # of short forms on consecutive lines keeps the file.
        self.assertEqual(self.design_line_citations("`a.py:1`\n`:2`\n`:3`\n", paths),
                         [(1, ("lib/a.py", "1")), (2, ("lib/a.py", "2")), (3, ("lib/a.py", "3"))])
        with self.assertRaises(AssertionError):
            self.design_line_citations("`a.py:1`\n\n`:2`\n", paths)
        with self.assertRaises(AssertionError):
            self.design_line_citations("one\n\n\ntwo `a.py:1` and\n\n\n`:4`\n", paths)
        with self.assertRaises(AssertionError):
            self.design_line_citations("`:4`\n", paths)

    def test_selinux_guide_line_references_point_at_the_code_they_name(self):
        # The cited ranges of docs/SELINUX.md drifted from the code they name (#150): each one is
        # checked, and each needs an entry here, so none can be added without checking where it points.
        selinux = "lib/swayshell/selinux.py"
        expected = {
            (selinux, "270-273"): ("env=dict(COMMAND_ENV if env is None else env)",
                                   "preexec_fn=die_with_parent()",
                                   ("shell=False", "close_fds=True")),
        }
        cited = self.design_line_citations(self.read("docs/SELINUX.md"),
                                           {Path(path).name: path for path, _ in expected})
        self.assertEqual(sorted({key for _, key in cited}), sorted(expected))
        for line_number, (path, item) in cited:
            first, _, last = item.partition("-")
            first, last = int(first), int(last or first)
            lines = self.read(path).splitlines()
            where = f"{path}:{item} (docs/SELINUX.md:{line_number})"
            self.assertLessEqual(last, len(lines), where)
            starts, ends, needles = expected[(path, item)]
            self.assertTrue(lines[first - 1].strip().startswith(starts), f"{where}: starts at {lines[first - 1]!r}")
            self.assertTrue(lines[last - 1].strip().startswith(ends), f"{where}: ends at {lines[last - 1]!r}")
            text = "\n".join(lines[first - 1:last])
            for needle in needles:
                self.assertIn(needle, text, where)
        self.assertNotIn("selinux.py:227-230", self.read("docs/SELINUX.md"))

    def test_every_page_says_why_its_controls_wait_for_another_authorization(self):
        # Controls that another service disables (`windowWorking`, `permissiveBusy`) are never left
        # disabled with no reason on screen (#150): each page and the missing-package card show one notice.
        notice = self.read("shell/core/AuthorizationNotice.qml")
        self.assertIn('I18n.t("security.authorization_wait")', notice)
        self.assertIn("visible: waiting", notice)
        self.assertIn("textFormat: Text.PlainText", notice)
        self.assertRegex(self.read("shell/core/qmldir"), r"(?m)^AuthorizationNotice 1\.0 AuthorizationNotice\.qml$")
        for lang in ("es", "en"):
            text = json.loads(self.read(f"i18n/{lang}.json"))["security.authorization_wait"]
            self.assertTrue(text.strip(), lang)
            self.assertNotRegex(text, r"(?i)\bsudo\b", lang)
        # What each page waits for: the same terms as the gate that disables its controls.
        waits = {"SelinuxSummaryView.qml": "waiting: view.windowWorking || view.otherOperation",
                 "SelinuxBooleansView.qml": "waiting: view.permissiveBusy || view.windowWorking",
                 "SelinuxAlertsView.qml": "waiting: view.permissiveBusy || view.windowWorking",
                 "SelinuxContextsView.qml": "waiting: view.permissiveBusy || view.windowWorking",
                 "FirewallView.qml": "waiting: view.permissiveBusy || view.windowWorking"}
        for name, binding in waits.items():
            source = self.read("shell/core/" + name)
            self.assertEqual(source.count("AuthorizationNotice {"), 1, name)
            self.assertIn(binding, source, name)
            self.assertNotRegex(source, r"(?i)\bsudo\b", name)
        # The summary also waits while its own service applies something other than the return to
        # Enforcing (that one says so in its own line): the notice and the gates use the same `busy`.
        summary = self.read("shell/core/SelinuxSummaryView.qml")
        self.assertIn("readonly property bool otherOperation: busy && !(changedMode && Boolean(selinux.actionApplying))",
                      summary)
        card = self.read("shell/core/MissingPackageCard.qml")
        self.assertIn("waiting: card.canOpenTerminal && card.terminalBlocked && !card.pageNoticeShown", card)
        self.assertNotRegex(card, r"(?i)\bsudo\b")
        # With the page notice on screen the card does not repeat it: one reason, not two (#150).
        for name in ("FirewallView.qml", "SelinuxAlertsView.qml"):
            source = self.read("shell/core/" + name)
            self.assertIn("id: pageNotice", source, name)
            self.assertEqual(source.count("pageNoticeShown: pageNotice.visible"), 1, name)

    def test_documentation_tables_are_not_split(self):
        # A paragraph in the middle of a table leaves the rows after it as plain text.
        blocks = re.findall(r"(?:^\|.*\n)+", self.read("docs/SELINUX.md"), re.MULTILINE)
        self.assertTrue(blocks)
        for block in blocks:
            rows = block.splitlines()
            self.assertRegex(rows[1] if len(rows) > 1 else "", r"^\|(?: *:?-+:? *\|)+$", rows[0])

    def repeated_unreleased_titles(self, changelog):
        section = re.search(r"^## Sin publicar\n(.*?)(?=^## |\Z)", changelog, re.MULTILINE | re.DOTALL)
        self.assertIsNotNone(section)
        # The same title under two issue numbers is still the same entry.
        titles = [" ".join(re.sub(r"\s*\((?:refs\s+)?#\d+(?:,\s*(?:refs\s+)?#\d+)*\)|,\s*(?:refs\s+)?#\d+", "",
                                  title).split())
                  for title in re.findall(r"^- \*\*(.+?)\*\*", section[1], re.MULTILINE | re.DOTALL)]
        return sorted({title for title in titles if titles.count(title) > 1})

    def test_the_unreleased_changes_have_no_entry_twice(self):
        self.assertEqual(self.repeated_unreleased_titles(self.read("CHANGELOG.md")), [])

    # A release leaves the section empty: one blank line between its title and the next is enough.
    UNRELEASED_ENDS_BLANK = r"(?ms)^## Sin publicar\n(?:(?:(?!^## ).)*\n)?\n## "

    def test_the_unreleased_section_ends_with_a_blank_line(self):
        self.assertRegex(self.read("CHANGELOG.md"), self.UNRELEASED_ENDS_BLANK)
        for body in ("\n", "\n- a\n\n"):
            self.assertRegex(f"## Sin publicar\n{body}## v1\n", self.UNRELEASED_ENDS_BLANK)
        for body in ("", "\n- a\n"):
            self.assertNotRegex(f"## Sin publicar\n{body}## v1\n", self.UNRELEASED_ENDS_BLANK)

    def test_every_changelog_section_starts_after_a_blank_line(self):
        self.assertEqual(re.findall(r"(?m)(?<!\n\n)^## .*", self.read("CHANGELOG.md")), [])

    def test_a_repeated_entry_is_found_whatever_its_issue_number_looks_like(self):
        forms = (("A (PR 1, refs #1).", "A (PR 1, refs #2)."), ("A (refs #1).", "A (refs #2)."),
                 ("A (#1).", "A (#2)."), ("A (refs #1).", "A."), ("A\n  (#1).", "A (refs #2)."),
                 ("A (auditoría M2b, #1).", "A (auditoría M2b, #2)."),
                 ("A (refs #1, #3).", "A (refs #2, #3)."), ("A (#1, refs #3, #4).", "A."))
        for first, second in forms:
            text = f"## Sin publicar\n\n- **{first}** x\n- **{second}** y\n"
            self.assertEqual(len(self.repeated_unreleased_titles(text)), 1, (first, second))
        different = "## Sin publicar\n\n- **A (parte 1, refs #1).**\n- **A (parte 2, refs #1).**\n"
        self.assertEqual(self.repeated_unreleased_titles(different), [])

    def test_new_entries_do_not_land_under_a_published_release(self):
        changelog = self.read("CHANGELOG.md")
        section = re.search(r"^## v0\.1\.125\n(.*?)(?=^## |\Z)", changelog, re.MULTILINE | re.DOTALL)
        self.assertIsNotNone(section)
        self.assertEqual(re.findall(r"^- \*\*(.+?)\*\*", section[1], re.MULTILINE | re.DOTALL),
                         ["El aviso y el menú de la barra de tareas caben en la pantalla.",
                          "La ventana de «Actualizar swayshell» se lee de un vistazo."])
        for heading in ("## v0.1.126", "## v0.1.125"):
            self.assertIn(f"\n\n{heading}\n\n", changelog)

    def test_an_empty_unreleased_section_is_accepted_after_a_release(self):
        released = "- **A.** x\n- **A.** y\n"
        for gap in ("\n", ""):
            text = f"## Sin publicar\n{gap}## v1\n\n{released}"
            self.assertEqual(self.repeated_unreleased_titles(text), [], repr(gap))


if __name__ == "__main__":
    unittest.main()
