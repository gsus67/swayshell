import QtQuick
import qs.core

BarModule {
    id: widget
    property var snapshot: ({outputs: [], keyboard: null})
    readonly property string activeLayout: snapshot.keyboard?.active ?? ""
    icon: Icons.glyph("system")
    tooltip: I18n.t("display.open", {layout: activeLayout || I18n.t("display.unknown_layout")})

    ScriptProcess {
        id: probe
        script: "modules/display/display_cli.py"
        arguments: ["status"]
        onExited: code => {
            try {
                const result = JSON.parse(probe.text);
                if (code === 0 && result.ok === true)
                    widget.snapshot = result;
            } catch (error) {
                // Se conserva el último estado válido.
            }
        }
    }

    Timer {
        interval: 60000
        repeat: true
        running: true
        triggeredOnStart: true
        onTriggered: if (!probe.running) probe.running = true
    }
}
