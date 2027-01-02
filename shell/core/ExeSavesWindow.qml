pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import qs.ui

FloatingWindow {
    id: window

    property var inventory: ({})
    property var preview: null
    property string selected: ""
    property string notice: ""
    property string outcome: ""
    property bool confirming: false
    readonly property bool busy: reader.running
    readonly property var entries: preview?.entries ?? inventory.entries ?? []

    title: I18n.t("startmenu.game_exe_saves")
    visible: false
    implicitWidth: Math.min(screen?.width * 0.9 || 700, Theme.menuWidth * 1.8)
    implicitHeight: Math.min(screen?.height * 0.85 || 610, Theme.menuRowHeight * 18)
    color: Theme.panelBackground

    function openOn(target: var): void {
        if (!visible)
            screen = target;
        visible = true;
        if (!busy)
            reload();
    }

    function close(): void {
        visible = false;
        confirming = false;
        preview = null;
    }

    function reload(): void {
        preview = null;
        confirming = false;
        run(["status"]);
    }

    function run(args: var): void {
        if (!busy) {
            notice = "";
            reader.arguments = args;
            reader.running = true;
        }
    }

    function result(process: var): var {
        try {
            return JSON.parse(process.text);
        } catch (error) {
            return {error: "io_error"};
        }
    }

    Process {
        id: reader
        property var arguments: []
        readonly property string text: output.text
        // As with maintenance terminals, the shell's filesystem is read-only.
        readonly property var paths: ["XDG_DATA_HOME", "XDG_STATE_HOME", "WINEPREFIX"]
            .map(name => [name, Quickshell.env(name)])
            .filter(pair => pair[1])
            .map(pair => "--setenv=" + pair.join("="))
        command: ["/usr/bin/systemd-run", "--user", "--quiet", "--pipe", "--wait", "--collect",
            "--expand-environment=no", "-p", "NoNewPrivileges=yes", "-p", "UMask=0077",
            ...paths, "--", "/usr/bin/python3", "-B",
            Quickshell.shellPath("modules/startmenu/exe_saves.py"), ...arguments]
        stdout: StdioCollector { id: output }
        onExited: (code, exitStatus) => {
            const action = reader.arguments[0];
            const data = window.result(reader);
            if (code !== 0 || exitStatus !== 0 || data.error) {
                if (action === "view" || action === "load")
                    window.preview = null;
                window.notice = "exe_saves." + (data.error ?? "io_error");
                return;
            }
            if (action === "view") {
                if (window.visible)
                    window.preview = data;
            } else if (action === "save" || action === "load") {
                window.outcome = action === "save" ? "exe_saves.saved" : "exe_saves.loaded";
                window.selected = data.name;
                Qt.callLater(window.reload);
            } else {
                window.inventory = data;
                folder.text = data.chosen ? data.folder : "";
                window.notice = data.notice ? "exe_saves." + data.notice : "";
                if (!(data.copies ?? []).some(copy => copy.name === window.selected))
                    window.selected = "";
            }
        }
    }

    Item {
        anchors.fill: parent

        Shortcut {
            sequence: "Escape"
            enabled: window.visible
            onActivated: {
                if (window.confirming)
                    window.confirming = false;
                else if (window.preview)
                    window.reload();
                else
                    window.close();
            }
        }

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: Theme.spacing
            spacing: Theme.spacing

            RowLayout {
                Layout.fillWidth: true
                spacing: Theme.spacing

                StatusText {
                    Layout.fillWidth: true
                    text: window.title
                    color: Theme.text
                    elide: Text.ElideRight
                }

                CloseButton {
                    description: I18n.t("common.close_window")
                    onClicked: window.close()
                }
            }

            RowLayout {
                Layout.fillWidth: true
                visible: !window.preview
                enabled: !window.busy

                ThemedField {
                    id: folder
                    Layout.fillWidth: true
                    placeholder: I18n.t("exe_saves.folder")
                    maximumLength: 4096
                    onEdited: value => folder.text = value
                    onAccepted: window.run(["folder", folder.text])
                }

                IconButton {
                    label: I18n.t("settings.apply")
                    onClicked: window.run(["folder", folder.text])
                }
            }

            RowLayout {
                Layout.fillWidth: true
                visible: !window.preview

                StatusText {
                    Layout.fillWidth: true
                    text: Theme.plainText(window.inventory.folder ?? "", 1024)
                    elide: Text.ElideMiddle
                }

                IconButton {
                    label: I18n.t(window.inventory.auto ? "exe_saves.auto_on" : "exe_saves.auto_off")
                    enabled: !window.busy && window.inventory.chosen === true
                    highlighted: window.inventory.auto === true
                    onClicked: window.run(["auto", window.inventory.auto ? "off" : "on"])
                }
            }

            StatusText {
                Layout.fillWidth: true
                visible: !window.preview && (window.inventory.copies ?? []).length > 0
                text: I18n.t("exe_saves.copies")
                color: Theme.text
            }

            ListView {
                id: copies
                Layout.fillWidth: true
                Layout.preferredHeight: Math.min(count, 4) * Theme.menuRowHeight
                visible: !window.preview && count > 0
                clip: true
                model: window.inventory.copies ?? []
                ScrollBar.vertical: ThemedScrollBar {}
                delegate: IconButton {
                    id: copyRow
                    required property var modelData
                    width: copies.width
                    height: Theme.menuRowHeight
                    label: Theme.plainText(modelData.name, 128)
                    highlighted: window.selected === modelData.name
                    enabled: !window.busy
                    onClicked: {
                        window.outcome = "";
                        window.selected = copyRow.modelData.name;
                    }
                }
            }

            StatusText {
                Layout.fillWidth: true
                text: window.preview ? Theme.plainText(window.preview.name, 128) : I18n.t("exe_saves.will_include")
                color: Theme.text
            }

            ListView {
                id: contents
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                model: window.entries
                ScrollBar.vertical: ThemedScrollBar {}
                delegate: StatusText {
                    required property var modelData
                    width: contents.width
                    height: Theme.menuRowHeight
                    verticalAlignment: Text.AlignVCenter
                    text: Theme.plainText(modelData.name, 4096) + (modelData.directory ? "/" : "")
                    elide: Text.ElideMiddle
                }
            }

            StatusText {
                Layout.fillWidth: true
                visible: !window.preview && (window.inventory.skipped ?? 0) > 0
                wrapMode: Text.Wrap
                color: Theme.warning
                text: visible ? I18n.t("exe_saves.skipped", {
                    count: window.inventory.skipped,
                    names: Theme.plainText(window.inventory.skipped_names.join(", "), 512)
                }) : ""
            }

            StatusText {
                Layout.fillWidth: true
                visible: text !== ""
                wrapMode: Text.Wrap
                color: window.confirming || window.notice ? Theme.warning : Theme.muted
                text: I18n.t(window.confirming ? "exe_saves.confirm_load" : window.notice || window.outcome
                    || (window.busy ? "settings.working" : !window.entries.length ? "exe_saves.empty" : ""))
            }

            ConfirmationButtons {
                Layout.alignment: Qt.AlignRight
                active: window.confirming
                canConfirm: !window.busy && !!window.preview
                onCanceled: window.confirming = false
                onConfirmed: {
                    const copy = window.preview;
                    window.confirming = false;
                    window.run(["load", copy.name, copy.token]);
                }
            }

            RowLayout {
                Layout.alignment: Qt.AlignRight
                visible: !window.confirming

                IconButton {
                    label: I18n.t(window.preview ? "common.cancel" : "startmenu.catalog_refresh")
                    enabled: !window.busy
                    onClicked: {
                        window.outcome = "";
                        window.reload();
                    }
                }

                IconButton {
                    visible: !window.preview && (window.inventory.copies ?? []).length > 0
                    label: I18n.t("exe_saves.view")
                    enabled: !window.busy && window.selected !== ""
                    onClicked: window.run(["view", window.selected])
                }

                IconButton {
                    label: I18n.t(window.preview ? "exe_saves.load" : "exe_saves.save")
                    enabled: !window.busy && (window.preview ? window.entries.length > 0
                        : window.entries.length > 0 && !!window.inventory.token)
                    onClicked: {
                        window.outcome = "";
                        if (window.preview)
                            window.confirming = true;
                        else
                            window.run(["save", window.inventory.token]);
                    }
                }
            }
        }
    }

    component StatusText: Text {
        color: Theme.muted
        textFormat: Text.PlainText
        font.family: Theme.fontFamily
        font.pixelSize: Theme.bodyFontSize
    }
}
