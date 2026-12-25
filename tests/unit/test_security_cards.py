"""CommandConfirmationCard / MissingPackageCard under an offscreen quickshell."""

import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
QS = shutil.which("quickshell") or shutil.which("qs")
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.probe_process import run_in_group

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
    function visibleNamed(item, name) {
        return findAll(item, i => i.objectName === name && i.visible, []);
    }

    readonly property var argv: ({type: "argv", command: "pkexec /usr/bin/ufw allow 8080/tcp",
        details: "systemd-run --user -- pkexec /usr/bin/ufw allow 8080/tcp", copyable: true})
    readonly property var dbusStep: ({type: "dbus", bus: "system", destination: "org.freedesktop.systemd1",
        path: "/org/freedesktop/systemd1", interface: "org.freedesktop.systemd1.Manager",
        method: "StartUnit", signature: "(ss)", parameters: "('firewalld.service', 'replace')",
        interactive: true, fallbackCommand: "/usr/bin/gdbus call --system", copyable: false})
    // A realistic firewalld write step, as firewalld_dbus.preview_call("addPort", "public", "8080", "tcp", 0)
    // describes it (shlex.join quotes the repr of each argument for the gdbus fallback).
    readonly property var permanentDbusStep: ({type: "dbus", bus: "system", destination: "org.fedoraproject.FirewallD1",
        path: "/org/fedoraproject/FirewallD1", interface: "org.fedoraproject.FirewallD1.zone",
        method: "addPort", signature: "(sssi)", parameters: "('public', '8080', 'tcp', 0)",
        arguments: ["'public'", "'8080'", "'tcp'", "0"], interactive: true, fallbackAvailable: true,
        fallbackCommand: "/usr/bin/gdbus call --interactive --system --dest org.fedoraproject.FirewallD1" +
            " --object-path /org/fedoraproject/FirewallD1 --method org.fedoraproject.FirewallD1.zone.addPort" +
            " --timeout 60 ''\\"'\\"'public'\\"'\\"'' ''\\"'\\"'8080'\\"'\\"'' ''\\"'\\"'tcp'\\"'\\"'' 0",
        copyable: false})
    readonly property var maskedArgv: ({type: "argv", command: "pkexec /usr/bin/ufw allow 8080/tcp",
        details: "systemd-run --setenv=DISPLAY=… -- pkexec /usr/bin/ufw allow 8080/tcp",
        detailsMasked: true, copyable: true})
    readonly property var noGdbusStep: ({type: "dbus", bus: "system", destination: "org.fedoraproject.FirewallD1",
        path: "/org/fedoraproject/FirewallD1", interface: "org.fedoraproject.FirewallD1",
        method: "setDefaultZone", signature: "(s)", parameters: "('home',)",
        interactive: true, fallbackAvailable: false, fallbackCommand: "", copyable: false})
    readonly property var permanentArgv: ({type: "argv", command: "pkexec /usr/bin/firewall-cmd --permanent --add-port=80/tcp",
        details: "", copyable: true})

    Window {
        visible: true
        width: 600
        height: 900
        Column {
            width: 560
            spacing: 8
            CommandConfirmationCard {
                id: argvCard
                width: parent.width
                summary: "Add port?"
                steps: [root.argv]
                canConfirm: true
            }
            CommandConfirmationCard {
                id: dbusCard
                width: parent.width
                summary: "Activate?"
                steps: [root.dbusStep]
                canConfirm: true
            }
            CommandConfirmationCard {
                id: mixedCard
                width: parent.width
                summary: "Permanent?"
                steps: [root.permanentDbusStep, root.permanentArgv]
                canConfirm: true
            }
            CommandConfirmationCard {
                id: maskedCard
                width: parent.width
                summary: "Masked"
                steps: [root.maskedArgv]
                canConfirm: true
            }
            CommandConfirmationCard {
                id: partialCard
                width: parent.width
                summary: "Permanent without gdbus"
                steps: [root.noGdbusStep, root.permanentArgv]
                canConfirm: true
            }
            CommandConfirmationCard {
                id: noGdbusCard
                width: parent.width
                summary: "No gdbus"
                steps: [root.noGdbusStep]
                canConfirm: true
            }
            CommandConfirmationCard {
                id: loadingCard
                width: parent.width
                summary: "Loading"
                steps: [root.argv]
                loading: true
                canConfirm: true
            }
            CommandConfirmationCard {
                id: failedCard
                width: parent.width
                summary: "Failed"
                steps: []
                unavailable: true
                canConfirm: true
            }
            CommandConfirmationCard {
                id: emptyCard
                width: parent.width
                summary: "Empty"
                steps: []
                canConfirm: true
            }
            CommandConfirmationCard {
                id: blockedCard
                width: parent.width
                summary: "Blocked"
                steps: [root.argv]
                canConfirm: false
            }
            CommandConfirmationCard {
                id: extraCard
                width: parent.width
                summary: "Extra"
                steps: [root.argv]
                canConfirm: true
                Rectangle { objectName: "extraChild"; width: 10; height: 10 }
            }
            MissingPackageCard {
                id: missingCard
                width: parent.width
                title: "Missing"
                description: "Install it"
                command: "sudo dnf install firewalld"
                canOpenTerminal: true
            }
            MissingPackageCard {
                id: missingBlocked
                width: parent.width
                title: "Missing"
                command: "dnf install firewalld"
                canOpenTerminal: true
                terminalBlocked: true
            }
            MissingPackageCard {
                id: missingPageNotice
                width: parent.width
                title: "Missing"
                command: "dnf install firewalld"
                canOpenTerminal: true
                terminalBlocked: true
                pageNoticeShown: true
            }
            MissingPackageCard {
                id: missingPlain
                width: parent.width
                title: "Missing"
                command: ""
                canOpenTerminal: false
            }
        }
    }

    property int terminals: 0

    Timer {
        interval: 60
        running: true
        repeat: false
        onTriggered: root.check()
    }

    function buttons(card) { return named(card, "commandConfirmationButtons"); }

    function check(): void {
        missingCard.openTerminalRequested.connect(() => root.terminals += 1);

        // An argv step: the exact command in a selectable box and a Copy button.
        const argvText = visibleNamed(argvCard, "commandPreviewText");
        const argvOk = argvText.length === 1
            && argvText[0].text === root.argv.command
            && argvCard.copyText === root.argv.command
            && argvCard.hasCommand
            && visibleNamed(argvCard, "commandCopy").length === 1
            && visibleNamed(argvCard, "dbusPreview").length === 0
            && named(argvCard, "commandConfirmationSummary").text === "Add port?"
            && buttons(argvCard).canConfirm === true
            && argvCard.previewReady;

        // D-Bus only (firewalld activation): the real call, no command box, no Copy.
        const dbusOk = visibleNamed(dbusCard, "commandPreviewText").length === 0
            && visibleNamed(dbusCard, "commandCopy").length === 0
            && !dbusCard.hasCommand
            && dbusCard.copyText === ""
            && visibleNamed(dbusCard, "dbusPreview").length === 1
            && named(dbusCard, "dbusMethod").text === "org.freedesktop.systemd1.Manager.StartUnit"
            && named(dbusCard, "dbusParameters").text === "('firewalld.service', 'replace')"
            && named(dbusCard, "dbusSignature").text === "(ss)"
            && named(dbusCard, "dbusBus").text === "system"
            && named(dbusCard, "dbusDestination").text === "org.freedesktop.systemd1"
            && named(dbusCard, "dbusPath").text === "/org/freedesktop/systemd1"
            && buttons(dbusCard).canConfirm === true;

        // The fallback command is behind a toggle and is not copyable either.
        const toggle = visibleNamed(dbusCard, "commandDetailsToggle");
        const detailsClosed = visibleNamed(dbusCard, "commandDetailsText").length === 0;
        if (toggle.length === 1) toggle[0].clicked();
        const detailsText = visibleNamed(dbusCard, "commandDetailsText");
        const detailsOk = toggle.length === 1 && detailsClosed && detailsText.length === 1
            && detailsText[0].text === "/usr/bin/gdbus call --system"
            && visibleNamed(dbusCard, "commandCopy").length === 0;

        // D-Bus call then command: Copy carries every step, in execution order (the D-Bus
        // call as its gdbus command, then the pkexec command), and needs no partial note.
        const mixedOk = mixedCard.copyText === root.permanentDbusStep.fallbackCommand + "\n" + root.permanentArgv.command
            && mixedCard.copyText.indexOf("/usr/bin/gdbus call --interactive --system") === 0
            && mixedCard.copyText.indexOf("zone.addPort") > 0
            && mixedCard.copyText.split("\n")[1] === root.permanentArgv.command
            && mixedCard.copyText.split("\n").length === 2
            && visibleNamed(mixedCard, "commandPreviewText").length === 1
            && visibleNamed(mixedCard, "dbusPreview").length === 1
            && visibleNamed(mixedCard, "commandCopy").length === 1
            && !mixedCard.copyIsPartial && visibleNamed(mixedCard, "commandCopyNote").length === 0;
        // Only a step without a command to copy (no gdbus) is left out, and then the card says so;
        // a lone command or a lone D-Bus call (no Copy at all) needs no such note.
        const copyNote = visibleNamed(partialCard, "commandCopyNote");
        const partialCopyOk = partialCard.copyText === root.permanentArgv.command
            && partialCard.copyIsPartial && copyNote.length === 1
            && copyNote[0].text === I18n.t("security.copy_partial")
            && !argvCard.copyIsPartial && visibleNamed(argvCard, "commandCopyNote").length === 0
            && !dbusCard.copyIsPartial && visibleNamed(dbusCard, "commandCopyNote").length === 0;

        // Hidden session values are explained, only when they were hidden and details are open.
        const maskedBefore = visibleNamed(maskedCard, "commandDetailsMasked").length === 0;
        const maskedToggle = visibleNamed(maskedCard, "commandDetailsToggle");
        if (maskedToggle.length === 1) maskedToggle[0].clicked();
        const maskedNote = visibleNamed(maskedCard, "commandDetailsMasked");
        const maskedOk = maskedBefore && maskedToggle.length === 1 && maskedNote.length === 1
            && maskedNote[0].text === I18n.t("security.details_masked")
            && visibleNamed(argvCard, "commandDetailsMasked").length === 0;

        // Without gdbus nothing is invented: no fallback toggle, and the card says it is missing.
        const noGdbusOk = visibleNamed(noGdbusCard, "commandDetailsToggle").length === 0
            && visibleNamed(noGdbusCard, "dbusFallbackMissing").length === 1
            && visibleNamed(noGdbusCard, "dbusPreview").length === 1
            && visibleNamed(dbusCard, "dbusFallbackMissing").length === 0;

        // No confirming without a loaded preview, and no stale command to copy.
        const loadingOk = !loadingCard.previewReady
            && buttons(loadingCard).canConfirm === false
            && visibleNamed(loadingCard, "commandPreviewText").length === 0
            && visibleNamed(loadingCard, "commandCopy").length === 0
            && loadingCard.copyText === ""
            && visibleNamed(loadingCard, "commandPreviewStatus").length === 1;
        const failedOk = !failedCard.previewReady
            && buttons(failedCard).canConfirm === false
            && visibleNamed(failedCard, "commandPreviewStatus").length === 1;
        const emptyOk = !emptyCard.previewReady
            && buttons(emptyCard).canConfirm === false
            && visibleNamed(emptyCard, "commandCopy").length === 0;
        const blockedOk = buttons(blockedCard).canConfirm === false
            && visibleNamed(blockedCard, "commandCopy").length === 1;
        const statusHiddenWhenReady = visibleNamed(argvCard, "commandPreviewStatus").length === 0;

        // The owner's extra content sits inside the card.
        const extraOk = named(extraCard, "extraChild") !== null;

        // Missing package: the command to run by hand; terminal button only if allowed.
        const missingOk = named(missingCard, "missingPackageCommand").text === "sudo dnf install firewalld"
            && visibleNamed(missingCard, "missingPackageOpenTerminal").length === 1
            && visibleNamed(missingPlain, "missingPackageOpenTerminal").length === 0
            && visibleNamed(missingPlain, "missingPackageCommand").length === 0;
        // A blocked terminal button says why: another operation may be waiting for an authorization.
        const waiting = visibleNamed(missingBlocked, "missingPackageWaiting");
        const waitingOk = waiting.length === 1 && waiting[0].text === I18n.t("security.authorization_wait")
            && waiting[0].text !== "security.authorization_wait"
            && visibleNamed(missingCard, "missingPackageWaiting").length === 0
            && visibleNamed(missingPlain, "missingPackageWaiting").length === 0
            && named(missingBlocked, "missingPackageOpenTerminal").interactive === false
            // The page already shows the same notice: the card does not repeat it, but its button still waits.
            && visibleNamed(missingPageNotice, "missingPackageWaiting").length === 0
            && named(missingPageNotice, "missingPackageOpenTerminal").interactive === false;
        const terminalBtn = named(missingCard, "missingPackageOpenTerminal");
        if (terminalBtn) terminalBtn.clicked();
        const terminalOk = root.terminals === 1;

        const checks = [argvOk, dbusOk, detailsOk, mixedOk, partialCopyOk, maskedOk, noGdbusOk, loadingOk, failedOk, emptyOk,
                        blockedOk, statusHiddenWhenReady, extraOk, missingOk, waitingOk, terminalOk];
        if (!checks.every(Boolean)) {
            console.error("CARDS_QML_FAILED", JSON.stringify(checks));
            Qt.exit(1);
            return;
        }
        console.log("CARDS_QML_OK");
        Qt.quit();
    }
}
"""


class SecurityCardQmlTests(unittest.TestCase):
    @unittest.skipUnless(QS, "quickshell requerido para probar las tarjetas")
    def test_command_confirmation_and_missing_package_cards(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            shell = base / "shell"
            shell.mkdir()
            (shell / "core").symlink_to(ROOT / "shell/core", target_is_directory=True)
            (shell / "ui").symlink_to(ROOT / "shell/ui", target_is_directory=True)
            (base / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            (base / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            (shell / "shell.qml").write_text(SHELL_QML, encoding="utf-8")
            env = {
                **os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory,
            }
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                env=env, timeout=10,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("CARDS_QML_OK", output)
            for err in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
                self.assertNotIn(err, output)


class SecurityCardSourceTests(unittest.TestCase):
    def read(self, name):
        return (ROOT / "shell/core" / name).read_text(encoding="utf-8")

    def test_cards_are_registered_in_qmldir(self):
        qmldir = self.read("qmldir")
        for name in ("SecurityCard", "CommandConfirmationCard", "MissingPackageCard"):
            self.assertRegex(qmldir, r"(?m)^" + name + r" 1\.0 " + name + r"\.qml$")

    def test_cards_never_run_anything_or_build_commands(self):
        for name in ("SecurityCard.qml", "CommandConfirmationCard.qml", "MissingPackageCard.qml"):
            source = self.read(name)
            self.assertNotRegex(source, r"\b(Process|SplitParser|execDetached|Quickshell\.exec)\b", name)
            self.assertNotIn('"pkexec', source, name)
            self.assertNotIn('"sudo', source, name)

    def test_copy_only_exists_for_terminal_commands(self):
        source = self.read("CommandConfirmationCard.qml")
        self.assertRegex(source, r'objectName: "commandCopy"\s+anchors\.left: parent\.left\s+anchors\.verticalCenter: parent\.verticalCenter\s+visible: card\.hasCommand')
        self.assertIn('step.type === "argv"', source)
        self.assertIn("step.copyable && step.command", source)
        self.assertIn("hasTerminalStep", source)
        self.assertEqual(len(re.findall(r"Clipboard\.copy\(", source)), 1)

    def test_copy_says_when_it_does_not_carry_every_step(self):
        source = self.read("CommandConfirmationCard.qml")
        self.assertIn("readonly property bool copyIsPartial", source)
        self.assertIn('I18n.t("security.copy_partial")', source)
        self.assertIn('I18n.t("security.details_masked")', source)
        self.assertIn('I18n.t("security.dbus_fallback_missing")', source)

    def test_new_card_texts_exist_in_both_languages(self):
        import json
        keys = ("security.copy_partial", "security.details_masked", "security.dbus_fallback_missing")
        for language in ("es", "en"):
            table = json.loads((ROOT / "i18n" / (language + ".json")).read_text(encoding="utf-8"))
            for key in keys:
                self.assertTrue(table.get(key, "").strip(), (language, key))

    def test_firewall_view_runs_only_what_was_previewed(self):
        view = self.read("FirewallView.qml")
        confirm = view[view.index("function confirmPending()"):]
        confirm = confirm[:confirm.index("component Card")]
        self.assertIn("previewMatchesAction(pendingConfirmation)", confirm)
        self.assertLess(confirm.index("previewMatchesAction"), confirm.index("firewall.savePermanent()"))
        self.assertIn("firewall.requestPreview(pendingConfirmation)", confirm)
        matches = view[view.index("function previewMatchesAction"):view.index("function confirmPending()")]
        self.assertIn("firewall.previewBackend === firewall.backend", matches)
        self.assertIn("firewall.previewZone === firewall.zone", matches)
        self.assertIn("JSON.stringify(firewall.previewArgs)", view)
        self.assertIn("firewall.actionArgs(action)", view)

    def test_firewall_view_uses_the_cards(self):
        view = self.read("FirewallView.qml")
        self.assertIn("CommandConfirmationCard {", view)
        self.assertIn("MissingPackageCard {", view)


if __name__ == "__main__":
    unittest.main()
