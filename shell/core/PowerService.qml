import QtQuick
import Quickshell.I3
import qs.core as Core
import "HardwareModel.js" as Model

Item {
    id: service
    property var lockScreen: null
    readonly property var runners: [systemctl, busctl]
    readonly property alias wallpapers: background
    readonly property string lockReason: lockScreen ? "" : background.lockReason
    readonly property bool available: I3.socketPath !== "" || can("lock") || systemctl.exists || can("hibernate")
    readonly property bool busy: runners.some(runner => runner.busy) || background.running
    property string messageKey: ""
    readonly property string message: Core.I18n.t(messageKey)
    property string armedAction: ""
    property double armedAt: 0
    readonly property double expiresAt: armedAt ? armedAt + expiry.interval : 0
    function needsConfirmation(action): bool {
        return action === "logout" || (action !== "lock" && Model.powerCommand(action) !== null);
    }
    function runnerFor(command): var {
        return command ? runners.find(runner => runner.executable === command[0]) : null;
    }
    function can(action): bool {
        if (action === "logout") return I3.socketPath !== "";
        if (action === "lock") return !lockReason;
        if (action === "hibernate" && (hibernateProbe.busy || !hibernateProbe.allowed)) return false;
        return runnerFor(Model.powerCommand(action))?.exists === true;
    }
    // Whether a menu may list the action: true while it has not been checked yet (nothing is
    // checked before a menu opens), false once the check found it unavailable. A check that
    // fails or times out counts as unavailable (allowed stays false once done is set).
    function offered(action): bool {
        const runner = runnerFor(Model.powerCommand(action));
        if (!runner) return can(action);
        if (runner.missing) return false;
        return action !== "hibernate" || !hibernateProbe.done || hibernateProbe.allowed;
    }
    // Called when a panel or menu that lists the actions opens: nothing is checked or read before.
    // Each call asks CanHibernate again: until the new answer arrives hibernation counts as
    // unchecked, so a "no" from an earlier check does not hide it while the menu is open (the
    // answer then settles it). Suspend is not asked again: it depends on systemctl, which is
    // probed once unless that probe outlasts its deadline (a loaded machine): then it decided
    // nothing and the next call asks again.
    function refreshHibernate(): void {
        systemctl.check(); busctl.check();
        const answered = hibernateProbe.done;
        hibernateProbe.done = false;
        if (!hibernateProbe.run(Model.logindArgs(["CanHibernate"])))
            hibernateProbe.done = answered; // a check still running (or none possible): nothing changes
    }
    function cancel(): void {
        armedAction = ""; armedAt = 0; guard.stop(); expiry.stop();
    }
    function arm(action): void {
        if (!needsConfirmation(action) || !can(action) || busy) return;
        const now = Date.now();
        if (armedAction === action && now < expiresAt) return;
        armedAction = action; armedAt = now;
        guard.restart();
        expiry.restart();
    }
    function execute(action): void {
        if (!can(action) || busy) return;
        if (needsConfirmation(action)) {
            // The expiry Timer stands still while suspended: the wall clock ends the confirmation then.
            if (armedAction !== action || Date.now() >= expiresAt) { cancel(); return; }
            if (guard.running) return;
        }
        cancel();
        messageKey = "";
        if (action === "logout") {
            I3.dispatch("exit");
            return;
        }
        if (action === "lock") {
            if (lockScreen)
                lockScreen.lock();
            else
                background.run("lock", []);
            return;
        }
        const command = Model.powerCommand(action);
        if (!runnerFor(command).run(command.slice(1))) messageKey = "common.start_failed";
    }
    function result(code): void { messageKey = code === 0 ? "" : "common.operation_failed"; }
    // Double-click guard. A Timer counts elapsed time, so a clock set back cannot stretch it.
    Timer { id: guard; interval: 400 }
    Timer { id: expiry; interval: 5000; onTriggered: service.cancel() }
    Core.WallpaperService {
        id: background
        probeLock: !service.lockScreen
        onFinished: (action, message) => {
            if (action === "lock")
                service.messageKey = message;
        }
    }
    Connections {
        target: service.lockScreen
        ignoreUnknownSignals: true
        function onFallbackFailed(message): void {
            service.messageKey = message;
        }
    }
    LocalRunner { id: systemctl; executable: "/usr/bin/systemctl"; onFinished: code => service.result(code) }
    LocalRunner { id: busctl; executable: "/usr/bin/busctl"; onFinished: code => service.result(code) }
    LocalRunner {
        id: hibernateProbe
        executable: busctl.executable
        property bool allowed: false
        property bool done: false
        onFinished: (code, data) => { allowed = code === 0 && data.trim() === 's "yes"'; done = true; }
    }
}
