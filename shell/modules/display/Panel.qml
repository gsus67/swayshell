pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui

Item {
    id: panel
    required property var settings
    required property var screen
    required property var services

    readonly property var scales: [1, 1.2, 1.5, 2]
    property var outputs: []
    property var keyboard: null
    property string readError: ""
    property string writeError: ""
    readonly property string error: writeError || readError
    // Tras escribir, la vista no es fiable hasta la siguiente lectura.
    property bool stale: false
    // Lectura pedida mientras otra seguía en curso (podría ser anterior a la escritura).
    property bool recheck: false
    // Cambio de modo a la espera de confirmación: {name, mode, previous}.
    property var pendingMode: null
    // Pantalla -> último modo confirmado, mientras pueda no ser el aplicado. Se borra al
    // conservar un modo o cuando una escritura acierta a restablecerlo.
    property var confirmedModes: ({})
    readonly property int revertSeconds: 15
    property int revertLeft: 0
    readonly property bool confirmingMode: pendingMode !== null && revertCountdown.running
    readonly property bool busy: writer.running || stale || pendingMode !== null

    implicitWidth: Math.round(Theme.fieldWidth * 1.5) + 2 * Theme.spacing
    implicitHeight: contents.implicitHeight + 2 * Theme.spacing

    function errorKey(key: string): string {
        return key.startsWith("display.error_") ? key : "display.error_swaymsg";
    }

    function refresh(): void {
        if (probe.running)
            recheck = true;
        else
            probe.running = true;
    }

    function apply(args: var): void {
        if (writer.running)
            return;
        writeError = "";
        writer.arguments = args;
        writer.running = true;
    }

    // Solo se cambia el modo si el anterior se puede reponer: el CLI no acepta uno no anunciado.
    function revertible(output: var): bool {
        return (output.modes ?? []).includes(confirmedModes[output.name] ?? output.mode);
    }

    function changeMode(output: var): void {
        const mode = nextMode(output);
        if (busy || mode === "" || output.mode === "" || mode === output.mode || !revertible(output))
            return;
        // Volver al modo confirmado reintenta la restauración: no hay nada que confirmar.
        if (mode !== confirmedModes[output.name]) {
            if (confirmedModes[output.name] === undefined)
                confirmedModes[output.name] = output.mode;
            pendingMode = {name: output.name, mode: mode, previous: confirmedModes[output.name]};
        }
        apply(["mode", output.name, mode]);
    }

    function keepMode(): void {
        revertCountdown.stop();
        if (pendingMode !== null)
            delete confirmedModes[pendingMode.name];
        pendingMode = null;
    }

    function revertMode(): void {
        const pending = pendingMode;
        revertCountdown.stop();
        pendingMode = null;
        if (pending !== null)
            apply(["mode", pending.name, pending.previous]);
    }

    function nextScale(current: real): string {
        const index = scales.findIndex(value => Math.abs(value - current) < 0.01);
        return String(scales[(index + 1) % scales.length]);
    }

    function nextMode(output: var): string {
        const modes = output.modes ?? [];
        if (modes.length === 0)
            return "";
        return modes[(modes.indexOf(output.mode) + 1) % modes.length];
    }

    Component.onCompleted: refresh()
    // Al cerrar el panel se restaura todo modo sin confirmar (cuenta atrás, restauración en
    // curso o fallida): el escritor muere con el panel, así que se lanza por separado.
    Component.onDestruction: {
        for (const [name, mode] of Object.entries(confirmedModes)) {
            reverter.arguments = ["mode", name, mode];
            reverter.startDetached();
        }
    }

    // Vuelve a leer cuando Sway anuncia un cambio de pantallas o de teclado.
    DisplayEvents {
        onChanged: panel.refresh()
    }

    Timer {
        id: revertCountdown
        interval: 1000
        repeat: true
        onTriggered: {
            panel.revertLeft -= 1;
            if (panel.revertLeft <= 0)
                panel.revertMode();
        }
    }

    // Un disparo que relee al terminar la lectura en curso; muere con el panel.
    Timer {
        id: recheckLater
        interval: 0
        onTriggered: panel.refresh()
    }

    ScriptProcess {
        id: probe
        script: "modules/display/display_cli.py"
        arguments: ["status"]
        onExited: code => {
            try {
                const result = JSON.parse(probe.text);
                if (code !== 0 || result.ok !== true)
                    throw new Error(result.error ?? "");
                // Sin cambios no se recrean las filas: un evento no debe quitar el foco.
                if (JSON.stringify(result.outputs) !== JSON.stringify(panel.outputs))
                    panel.outputs = result.outputs;
                panel.keyboard = result.keyboard;
                panel.readError = "";
            } catch (failure) {
                panel.readError = panel.errorKey(String(failure.message ?? ""));
            }
            if (panel.recheck) {
                panel.recheck = false;
                recheckLater.start();
                return;
            }
            panel.stale = false;
        }
    }

    ScriptProcess {
        id: writer
        script: "modules/display/display_cli.py"
        onExited: code => {
            let ok = false;
            try {
                const result = JSON.parse(writer.text);
                ok = code === 0 && result.ok === true;
                if (!ok)
                    panel.writeError = panel.errorKey(result.error ?? "");
            } catch (failure) {
                panel.writeError = panel.errorKey("");
            }
            // Reversión o reintento logrado: la pantalla ya está en su modo confirmado.
            const [command, name, value] = writer.arguments;
            if (ok && command === "mode" && value === panel.confirmedModes[name])
                delete panel.confirmedModes[name];
            if (panel.pendingMode !== null && !revertCountdown.running) {
                if (ok) {
                    panel.revertLeft = panel.revertSeconds;
                    revertCountdown.start();
                } else {
                    // Sway pudo aplicar el modo antes del fallo: su entrada sigue pendiente.
                    panel.pendingMode = null;
                }
            }
            panel.stale = true;
            panel.refresh();
        }
    }

    ScriptProcess {
        id: reverter
        script: "modules/display/display_cli.py"
    }

    Column {
        id: contents
        anchors.fill: parent
        anchors.margins: Theme.spacing
        spacing: Math.round(Theme.spacing / 2)

        Text {
            width: parent.width
            text: I18n.t("display.title")
            textFormat: Text.PlainText
            elide: Text.ElideRight
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
            font.capitalization: Font.AllUppercase
            Accessible.role: Accessible.Heading
            Accessible.name: text
        }

        Text {
            width: parent.width
            visible: panel.error !== ""
            text: I18n.t(panel.error)
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            color: Theme.critical
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            Accessible.role: Accessible.StaticText
            Accessible.name: text
        }

        Text {
            width: parent.width
            text: I18n.t("display.keyboard")
            textFormat: Text.PlainText
            elide: Text.ElideRight
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
            font.capitalization: Font.AllUppercase
            Accessible.role: Accessible.Heading
            Accessible.name: text
        }

        Text {
            width: parent.width
            visible: panel.keyboard === null
            text: I18n.t("display.no_keyboard")
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            Accessible.role: Accessible.StaticText
            Accessible.name: text
        }

        IconButton {
            width: parent.width
            visible: panel.keyboard !== null
            elideLabel: true
            icon: Icons.glyph("keyboard")
            label: I18n.t("display.next_layout_action")
            interactive: !panel.busy
            onClicked: panel.apply(["layout-next"])
        }

        Text {
            width: parent.width
            visible: panel.keyboard !== null
            text: panel.keyboard?.active ?? ""
            textFormat: Text.PlainText
            wrapMode: Text.WrapAtWordBoundaryOrAnywhere
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            Accessible.role: Accessible.StaticText
            Accessible.name: text
        }

        Text {
            width: parent.width
            text: I18n.t("display.outputs")
            textFormat: Text.PlainText
            elide: Text.ElideRight
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
            font.capitalization: Font.AllUppercase
            Accessible.role: Accessible.Heading
            Accessible.name: text
        }

        Text {
            width: parent.width
            visible: panel.outputs.length === 0
            text: I18n.t("display.no_outputs")
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            Accessible.role: Accessible.StaticText
            Accessible.name: text
        }

        Repeater {
            model: panel.outputs

            Column {
                id: entry
                required property var modelData
                width: contents.width
                spacing: Math.round(Theme.spacing / 4)

                Text {
                    width: parent.width
                    text: I18n.t("display.output_name", {
                        name: entry.modelData.name,
                        device: [entry.modelData.make, entry.modelData.model].filter(part => part !== "").join(" ")
                    })
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    color: Theme.text
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }

                Text {
                    width: parent.width
                    visible: !entry.modelData.active
                    text: I18n.t("display.output_off")
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }

                IconButton {
                    width: parent.width
                    visible: entry.modelData.active
                    elideLabel: true
                    label: I18n.t("display.scale_value", {scale: entry.modelData.scale})
                    description: I18n.t("display.scale_change", {scale: entry.modelData.scale})
                    interactive: !panel.busy
                    onClicked: panel.apply(["scale", entry.modelData.name, panel.nextScale(entry.modelData.scale)])
                }

                IconButton {
                    width: parent.width
                    visible: entry.modelData.active
                    elideLabel: true
                    label: I18n.t("display.mode_value", {mode: entry.modelData.mode})
                    description: I18n.t("display.mode_change", {mode: entry.modelData.mode})
                    interactive: !panel.busy && entry.modelData.modes.length > 1 && entry.modelData.mode !== ""
                        && panel.revertible(entry.modelData)
                    onClicked: panel.changeMode(entry.modelData)
                }

                Text {
                    readonly property bool shown: panel.confirmingMode && panel.pendingMode.name === entry.modelData.name
                    width: parent.width
                    visible: shown
                    text: shown ? I18n.t("display.mode_keep", {
                        mode: panel.pendingMode.mode,
                        previous: panel.pendingMode.previous,
                        seconds: panel.revertLeft
                    }) : ""
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    color: Theme.text
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }

                ConfirmationButtons {
                    anchors.right: parent.right
                    active: panel.confirmingMode && panel.pendingMode.name === entry.modelData.name
                    canConfirm: active
                    onCanceled: panel.revertMode()
                    onConfirmed: panel.keepMode()
                }
            }
        }
    }
}
