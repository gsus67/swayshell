pragma Singleton
import QtQuick
import Quickshell
import "SettingsModel.js" as Model

// The reload asked for in Settings. It lives here, not in the panel, so that closing the panel
// neither cuts it short nor loses its answer. Nothing runs until run() is called.
Singleton {
    id: service

    property string message: ""
    property var errors: []
    readonly property bool busy: runner.busy
    // Pages showing the answer: with none, it is sent as a notification.
    property int viewers: 0

    function run(): void {
        errors = [];
        message = "settings.reloading";
        if (!runner.run(["-B", Quickshell.shellPath("core/sway_reload.py"), "--errors"]))
            message = "settings.reload_unconfirmed";
    }

    LocalRunner {
        id: runner

        executable: "/usr/bin/python3"
        // Above the helper's own deadlines: lock, query, validation and reload.
        timeoutMs: 45000
        onFinished: (code, data) => {
            const result = Model.reloadResult(code, data);
            service.errors = result.errors;
            service.message = result.message;
            if (service.viewers === 0)
                Quickshell.execDetached(["/usr/bin/notify-send", "--", I18n.t("settings.reload_sway"), I18n.t(result.message)]);
        }
    }
}
