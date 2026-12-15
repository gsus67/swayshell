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
    property string error: ""
    readonly property bool busy: probe.running || writer.running

    implicitWidth: Math.round(Theme.fieldWidth * 1.5) + 2 * Theme.spacing
    implicitHeight: contents.implicitHeight + 2 * Theme.spacing

    function fail(key: string): void {
        error = key.startsWith("display.error_") ? key : "display.error_swaymsg";
    }

    function refresh(): void {
        if (!probe.running)
            probe.running = true;
    }

    function apply(args: var): void {
        if (writer.running)
            return;
        error = "";
        writer.arguments = args;
        writer.running = true;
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

    ScriptProcess {
        id: probe
        script: "modules/display/display_cli.py"
        arguments: ["status"]
        onExited: code => {
            try {
                const result = JSON.parse(probe.text);
                if (code !== 0 || result.ok !== true)
                    throw new Error(result.error ?? "");
                panel.outputs = result.outputs;
                panel.keyboard = result.keyboard;
            } catch (failure) {
                panel.fail(String(failure.message ?? ""));
            }
        }
    }

    ScriptProcess {
        id: writer
        script: "modules/display/display_cli.py"
        onExited: code => {
            try {
                const result = JSON.parse(writer.text);
                if (code !== 0 || result.ok !== true)
                    panel.fail(result.error ?? "");
            } catch (failure) {
                panel.fail("");
            }
            panel.refresh();
        }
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
            label: I18n.t("display.next_layout", {layout: panel.keyboard?.active ?? ""})
            interactive: !panel.busy
            onClicked: panel.apply(["layout-next"])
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

                IconButton {
                    width: parent.width
                    elideLabel: true
                    label: I18n.t("display.scale_value", {scale: entry.modelData.scale})
                    description: I18n.t("display.scale_change", {scale: entry.modelData.scale})
                    interactive: !panel.busy
                    onClicked: panel.apply(["scale", entry.modelData.name, panel.nextScale(entry.modelData.scale)])
                }

                IconButton {
                    width: parent.width
                    elideLabel: true
                    label: I18n.t("display.mode_value", {mode: entry.modelData.mode})
                    description: I18n.t("display.mode_change", {mode: entry.modelData.mode})
                    interactive: !panel.busy && entry.modelData.modes.length > 1
                    onClicked: panel.apply(["mode", entry.modelData.name, panel.nextMode(entry.modelData)])
                }
            }
        }
    }
}
