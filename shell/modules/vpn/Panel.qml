pragma ComponentBehavior: Bound
import QtCore
import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Dialogs
import qs.core
import qs.ui
import "../../core/Resolved.js" as Resolved

Item {
    id: panel

    required property var settings
    required property var screen
    required property var services

    readonly property var vpn: services.vpn
    readonly property var snapshot: vpn?.snapshot ?? ({ tunnels: [], active: null })
    readonly property bool busy: !vpn || vpn.busy
    readonly property string feedback: fileError || vpn?.launchError || snapshot.message || ""
    readonly property string dependencies: snapshot.dependency || ""
    property bool importing: false
    // PanelHost oculta el panel mientras el selector del sistema está abierto.
    property bool fileDialogOpen: false
    property string fileError: ""
    // Nombre del túnel cuya eliminación espera confirmación.
    property string deleting: ""

    implicitWidth: 28 * Theme.bodyFontSize
    implicitHeight: contents.implicitHeight + 2 * Theme.spacing

    Component.onCompleted: vpn?.run("list")
    // Cualquier cambio de estado invalida una confirmación pendiente.
    onSnapshotChanged: deleting = ""

    // El aviso del selector dura hasta la siguiente acción; las comprobaciones automáticas no lo borran.
    // Las acciones que no leen la VPN (instalar, pedir o cancelar una eliminación) lo borran al pulsarlas.
    Connections {
        target: panel.vpn
        function onRequestsChanged(): void {
            panel.fileError = "";
        }
    }

    function deleteTunnel(): void {
        if (busy || !deleting.length)
            return;
        const name = deleting;
        deleting = "";
        vpn.run("delete", name);
    }

    function importFile(): void {
        if (busy || !path.text.length)
            return;
        vpn.run("import", path.text);
        path.clear();
        importing = false;
    }

    function openFilePicker(): void {
        if (busy || fileDialogOpen)
            return;
        fileError = "";
        configFileDialog.currentFolder = StandardPaths.writableLocation(StandardPaths.HomeLocation);
        fileDialogOpen = true;
        configFileDialog.open();
    }

    function finishFilePicker(file = "") {
        // Solo cuenta el aviso de un selector abierto: una señal tardía no rellena la ruta ni mueve el foco.
        if (!fileDialogOpen)
            return;
        configFileDialog.close();
        fileDialogOpen = false;
        panel.Window.window?.requestActivate();
        path.forceActiveFocus();
        const url = String(file);
        if (!url)
            return;
        let local = "";
        try {
            if (Resolved.localQml(url))
                local = decodeURIComponent(url.slice("file://".length));
        } catch (error) {
            // Una ruta con codificación inválida se rechaza abajo.
        }
        // El campo recortaría una ruta demasiado larga y se importaría otra.
        if (local && local.length <= path.maximumLength)
            path.text = local;
        else
            fileError = "vpn.invalid_file";
    }

    Window {
        id: filePickerWindow
        // Ventana normal para el selector mientras la superposición cede el foco.
        transientParent: null
        flags: Qt.Dialog | Qt.WindowStaysOnTopHint
        visible: panel.fileDialogOpen
        width: 680
        height: 480
        title: I18n.t("vpn.import")
        onClosing: panel.finishFilePicker()

        FileDialog {
            id: configFileDialog
            parentWindow: filePickerWindow
            title: filePickerWindow.title
            fileMode: FileDialog.OpenFile
            nameFilters: [I18n.t("vpn.config_files") + " (*.conf)"]
            onAccepted: panel.finishFilePicker(selectedFile)
            onRejected: panel.finishFilePicker()
        }
    }

    Column {
        id: contents
        anchors.fill: parent
        anchors.margins: Theme.spacing
        spacing: Theme.spacing

        ListRow {
            width: parent.width
            label: I18n.t("module.vpn.name") + " · WireGuard"
            iconSource: Icons.wireguardSource
            iconTone: Icons.wireguardTone
        }

        ListView {
            id: tunnels
            width: parent.width
            height: Math.min(6 * Theme.rowHeight, contentHeight)
            visible: count > 0
            clip: true
            model: panel.snapshot.tunnels
            ScrollBar.vertical: ThemedScrollBar {}

            delegate: Row {
                id: entry
                required property var modelData
                width: tunnels.width - Theme.spacing
                spacing: Theme.spacing

                ListRow {
                    width: entry.width - (remove.visible ? remove.width + entry.spacing : 0)
                    // implicitHeight does not count the second line.
                    height: contextLabel !== "" ? Theme.menuDetailHeight : Math.max(implicitHeight, Theme.rowHeight)
                    label: Theme.plainText(entry.modelData.name, 120)
                    readonly property bool unanswered: entry.modelData.active && !entry.modelData.connected
                    // The second line is a single one: a duplicate that does not answer has its own short text.
                    contextLabel: !entry.modelData.actionable
                        ? I18n.t(unanswered ? "vpn.duplicate_unanswered" : "vpn.duplicate_name")
                        : unanswered ? I18n.t("vpn.state_connecting") : ""
                    switchVisible: true
                    switchChecked: entry.modelData.active
                    switchInteractive: entry.modelData.actionable && !panel.busy
                    onSwitchRequested: panel.vpn.run(entry.modelData.active ? "down" : "up", entry.modelData.name)
                }

                IconButton {
                    id: remove
                    anchors.verticalCenter: parent.verticalCenter
                    visible: entry.modelData.actionable && !entry.modelData.active
                    enabled: !panel.busy
                    label: I18n.t("vpn.delete")
                    description: label + ": " + entry.modelData.name
                    contentColor: Theme.muted
                    onClicked: {
                        panel.fileError = "";
                        panel.deleting = entry.modelData.name;
                    }
                }
            }
        }

        Text {
            width: parent.width
            visible: panel.deleting !== ""
            text: I18n.t("vpn.delete_confirm", {name: Theme.plainText(panel.deleting, 120)})
            textFormat: Text.PlainText
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            color: Theme.warning
            wrapMode: Text.Wrap
        }

        ConfirmationButtons {
            anchors.right: parent.right
            active: panel.deleting !== ""
            canConfirm: !panel.busy
            onCanceled: {
                panel.fileError = "";
                panel.deleting = "";
            }
            onConfirmed: panel.deleteTunnel()
        }

        Text {
            id: notice
            width: parent.width
            visible: text !== ""
            Accessible.role: panel.feedback && !panel.busy ? Accessible.AlertMessage : Accessible.StaticText
            Accessible.name: text
            // Se anuncia a los lectores de pantalla: el foco sigue en otro control.
            onTextChanged: () => {
                if (panel.feedback && !panel.busy && notice.Accessible.announce)
                    notice.Accessible.announce(notice.text);
            }
            // Un aviso puede traer varias claves separadas por espacios.
            text: (panel.busy ? "vpn.loading" : panel.feedback
                || (panel.snapshot.active === false && !tunnels.count ? "vpn.empty" : ""))
                .split(" ").map(key => I18n.t(key)).join(" ")
            textFormat: Text.PlainText
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            color: panel.feedback && !panel.busy ? Theme.warning : Theme.muted
            wrapMode: Text.Wrap
        }

        Text {
            width: parent.width
            visible: text !== ""
            text: I18n.t(panel.dependencies)
            textFormat: Text.PlainText
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            color: Theme.warning
            wrapMode: Text.Wrap
        }

        IconButton {
            visible: panel.dependencies !== ""
            label: I18n.t("vpn.install")
            enabled: !!panel.snapshot.installable && !panel.busy
            onClicked: {
                panel.fileError = "";
                panel.vpn.install();
            }
        }

        Text {
            width: parent.width
            visible: panel.dependencies !== "" && !panel.snapshot.installable
            text: I18n.t("vpn.terminal_required")
            textFormat: Text.PlainText
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            color: Theme.muted
            wrapMode: Text.Wrap
        }

        Row {
            spacing: Theme.spacing

            IconButton {
                label: I18n.t("vpn.refresh")
                enabled: !panel.busy
                onClicked: panel.vpn.run("list")
            }

            IconButton {
                label: I18n.t("vpn.import")
                visible: panel.snapshot.active !== null
                enabled: !panel.busy && (!panel.importing || path.text.length > 0)
                onClicked: {
                    panel.fileError = "";
                    if (panel.importing) {
                        panel.importFile();
                    } else {
                        panel.importing = true;
                        path.forceActiveFocus();
                    }
                }
            }
        }

        TextField {
            id: path

            width: parent.width
            visible: panel.importing
            enabled: !panel.busy
            placeholderText: I18n.t("vpn.path")
            Accessible.name: placeholderText
            maximumLength: 4096
            color: Theme.text
            placeholderTextColor: Theme.muted
            selectionColor: Theme.accent
            selectedTextColor: Theme.accentText
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            background: Rectangle {
                color: Theme.surfaceGlass
                border.color: path.activeFocus ? Theme.accent : Theme.muted
                border.width: Theme.borderWidth
                radius: Theme.controlRadius
            }
            onAccepted: panel.importFile()
        }

        IconButton {
            visible: panel.importing
            enabled: !panel.busy
            label: I18n.t("vpn.choose_file")
            onClicked: panel.openFilePicker()
        }
    }
}
