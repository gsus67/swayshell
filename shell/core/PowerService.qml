import QtQuick
import qs.core as Core
import "HardwareModel.js" as Model

Item {
    id: service
    readonly property bool available: loginctl.exists || systemctl.exists || swaymsg.exists
    readonly property bool busy: loginctl.busy || systemctl.busy || swaymsg.busy
    property string messageKey: ""
    readonly property string message: Core.I18n.t(messageKey)
    property string armedAction: ""
    property double armedAt: 0
    property double expiresAt: 0
    function can(action): bool {
        const command = Model.powerCommand(action);
        return command !== null && (command[0] === loginctl.executable ? loginctl.exists
            : command[0] === systemctl.executable ? systemctl.exists : swaymsg.exists);
    }
    function cancel(): void {
        armedAction = ""; armedAt = 0; expiresAt = 0; expiry.stop();
    }
    function arm(action): void {
        if (!["reboot", "poweroff", "logout"].includes(action) || !can(action) || busy) return;
        const now = Date.now();
        if (armedAction === action && now < expiresAt) return;
        armedAction = action; armedAt = now; expiresAt = now + 5000;
        expiry.restart();
    }
    function execute(action): void {
        const command = Model.powerCommand(action);
        if (!command || !can(action) || busy) return;
        if (["reboot", "poweroff", "logout"].includes(action)) {
            const now = Date.now();
            if (armedAction !== action || now >= expiresAt) { cancel(); return; }
            if (now - armedAt < 400) return;
        }
        cancel();
        messageKey = "";
        const runner = command[0] === loginctl.executable ? loginctl
            : command[0] === systemctl.executable ? systemctl : swaymsg;
        if (!runner.run(command.slice(1))) messageKey = "common.start_failed";
    }
    function result(code): void { messageKey = code === 0 ? "" : "common.operation_failed"; }
    Timer { id: expiry; interval: 5000; onTriggered: service.cancel() }
    LocalRunner { id: loginctl; executable: "/usr/bin/loginctl"; onFinished: code => service.result(code) }
    LocalRunner { id: systemctl; executable: "/usr/bin/systemctl"; onFinished: code => service.result(code) }
    LocalRunner { id: swaymsg; executable: "/usr/bin/swaymsg"; onFinished: code => service.result(code) }
}
