pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui

Item {
    id: panel
    required property var settings
    required property var screen
    required property var services

    // Null antes de la primera lectura (`read` en false) o sin ningún teclado.
    property var keyboard: null
    property bool read: false
    property bool recheck: false
    property string readError: ""
    property string writeError: ""
    readonly property string error: writeError || readError

    implicitWidth: Math.round(22 * Theme.bodyFontSize) + 2 * Theme.spacing
    implicitHeight: contents.implicitHeight + 2 * Theme.spacing
    Component.onCompleted: refresh()

    function errorKey(key: string): string {
        return key.startsWith("display.error_") ? key : "display.error_swaymsg";
    }

    function refresh(): void {
        if (probe.running)
            recheck = true;
        else
            probe.running = true;
    }

    function next(): void {
        if (writer.running)
            return;
        writeError = "";
        writer.running = true;
    }

    // Vuelve a leer cuando Sway anuncia un cambio.
    DisplayEvents {
        onChanged: panel.refresh()
    }

    // Un disparo que relee al terminar la lectura en curso; muere con el panel.
    Timer {
        id: recheckLater
        interval: 0
        onTriggered: panel.refresh()
    }

    // El CLI de pantallas es el que habla con Sway, también para el teclado.
    ScriptProcess {
        id: probe
        script: "modules/display/display_cli.py"
        arguments: ["status"]
        onExited: code => {
            try {
                const result = JSON.parse(probe.text);
                if (code !== 0 || result.ok !== true)
                    throw new Error(result.error ?? "");
                panel.keyboard = result.keyboard;
                panel.read = true;
                panel.readError = "";
            } catch (failure) {
                panel.readError = panel.errorKey(String(failure.message ?? ""));
            }
            if (panel.recheck) {
                panel.recheck = false;
                recheckLater.start();
            }
        }
    }

    ScriptProcess {
        id: writer
        script: "modules/display/display_cli.py"
        arguments: ["layout-next"]
        onExited: code => {
            try {
                const result = JSON.parse(writer.text);
                if (code !== 0 || result.ok !== true)
                    throw new Error(result.error ?? "");
            } catch (failure) {
                panel.writeError = panel.errorKey(String(failure.message ?? ""));
            }
            panel.refresh();
        }
    }

    component Message: Text {
        width: contents.width
        textFormat: Text.PlainText
        wrapMode: Text.WordWrap
        color: Theme.text
        font.family: Theme.fontFamily
        font.pixelSize: Theme.bodyFontSize
        Accessible.role: Accessible.StaticText
        Accessible.name: text
    }

    Column {
        id: contents
        anchors.top: parent.top
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.margins: Theme.spacing
        spacing: Math.round(Theme.spacing / 2)

        Text {
            width: parent.width
            text: I18n.t("keyboard.title")
            textFormat: Text.PlainText
            elide: Text.ElideRight
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
            font.capitalization: Font.AllUppercase
            Accessible.role: Accessible.Heading
            Accessible.name: text
        }

        Message {
            visible: panel.error !== ""
            text: panel.error !== "" ? I18n.t(panel.error) : ""
            color: Theme.critical
        }

        Message {
            visible: panel.read && panel.keyboard === null
            text: I18n.t("keyboard.none")
        }

        Row {
            width: parent.width
            visible: panel.keyboard !== null
            spacing: Theme.spacing

            Message {
                width: parent.width - nextLayout.width - parent.spacing
                height: Math.max(implicitHeight, Theme.rowHeight)
                verticalAlignment: Text.AlignVCenter
                text: panel.keyboard?.active ?? ""
                wrapMode: Text.WrapAtWordBoundaryOrAnywhere
            }

            IconButton {
                id: nextLayout
                objectName: "keyboardNext"
                icon: Icons.glyph("keyboard")
                label: I18n.t("keyboard.next_layout_short")
                description: I18n.t("keyboard.next_layout_action")
                interactive: !writer.running
                onClicked: panel.next()
            }
        }
    }
}
