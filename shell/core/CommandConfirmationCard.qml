pragma ComponentBehavior: Bound
import QtQuick
import qs.ui

// Confirmation that shows exactly what a privileged change will run, before it runs.
// It starts nothing: the steps arrive already built (a pkexec argv or a D-Bus call),
// and the owner reacts to canceled()/confirmed(). Copy appears only when a step is
// a terminal command (a lone D-Bus call has none); it then copies every step in
// order, a D-Bus call as its gdbus command when there is one.
SecurityCard {
    id: card

    property string summary: ""
    // [{type: "argv", command, details, copyable} | {type: "dbus", bus, destination, path,
    //   interface, method, signature, parameters, interactive, fallbackCommand}]
    property var steps: []
    property bool loading: false
    property bool unavailable: false
    property bool active: true
    property bool canConfirm: false
    property string summaryObjectName: "commandConfirmationSummary"
    property string buttonsObjectName: "commandConfirmationButtons"
    // Items the owner adds (for example the duration selector) appear above the preview.
    default property alias extra: extraSlot.data

    // A control the owner puts in `extra` that the keyboard reaches along with the buttons.
    property Item extraStop: null
    readonly property Item focusedButton: confirmation.focusedButton
    readonly property Item cancelItem: confirmation.cancelItem
    readonly property Item confirmItem: confirmation.confirmItem
    // A step the terminal can run as is: a pkexec argv, or the gdbus command of a D-Bus call.
    function stepCommand(step: var, withDbus: bool): string {
        if (step.type === "argv")
            return step.copyable && step.command ? step.command : "";
        return withDbus && step.type === "dbus" ? (step.fallbackCommand || "") : "";
    }
    // Copy exists when a terminal command runs (a lone D-Bus call has none) and then
    // carries every step in execution order, each D-Bus call as its real gdbus command.
    readonly property bool hasTerminalStep: (steps || []).some(step => stepCommand(step, false) !== "")
    readonly property string copyText: {
        const commands = [];
        // Nothing to copy while the preview is not on screen: Copy never offers a stale command.
        for (const step of previewReady && hasTerminalStep ? steps : []) {
            const command = stepCommand(step, true);
            if (command)
                commands.push(command);
        }
        return commands.join("\n");
    }
    readonly property bool hasCommand: copyText !== ""
    // Only when a step has no command to copy (a D-Bus call without gdbus) does the card
    // say Copy leaves it out, so nobody takes the copied text for the whole change.
    readonly property bool copyIsPartial: hasCommand && (steps || []).some(
        step => stepCommand(step, true) === "")
    readonly property bool previewReady: !loading && !unavailable && (steps || []).length > 0

    signal canceled()
    signal confirmed()

    function copyCommand(): void {
        if (hasCommand)
            Clipboard.copy(copyText);
    }

    border.color: Theme.statusWarn
    implicitHeight: column.implicitHeight + 2 * Theme.spacing

    component Heading: Text {
        textFormat: Text.PlainText
        wrapMode: Text.WordWrap
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.labelFontSize
        font.bold: true
        Accessible.role: Accessible.Heading
        Accessible.name: text
    }

    component PreviewText: Rectangle {
        id: box
        property string value: ""
        property string textName: ""
        width: parent.width
        implicitHeight: edit.implicitHeight + Theme.spacing
        radius: Theme.controlRadius
        color: Theme.panelBackground
        border.width: Theme.borderWidth
        border.color: Theme.muted

        TextEdit {
            id: edit
            objectName: box.textName
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            anchors.margins: Theme.spacing / 2
            readOnly: true
            textFormat: TextEdit.PlainText
            selectByMouse: true
            wrapMode: TextEdit.WrapAnywhere
            text: box.value
            color: Theme.text
            selectionColor: Theme.accent
            selectedTextColor: Theme.accentText
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
        }
    }

    component Field: Row {
        id: field
        property string name: ""
        property string value: ""
        property string valueName: ""
        width: parent.width
        spacing: Theme.spacing

        Text {
            width: Math.min(parent.width / 3, 140)
            text: field.name
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
        }
        Text {
            objectName: field.valueName
            width: Math.max(0, parent.width - Math.min(parent.width / 3, 140) - parent.spacing)
            text: field.value
            textFormat: Text.PlainText
            wrapMode: Text.WrapAnywhere
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
        }
    }

    Column {
        id: column
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: Theme.spacing
        spacing: Theme.spacing

        Row {
            width: parent.width
            spacing: Theme.spacing

            IconGlyph {
                id: warnIcon
                anchors.verticalCenter: parent.verticalCenter
                text: Icons.glyph("warning")
                color: Theme.statusWarn
            }
            Text {
                objectName: card.summaryObjectName
                width: Math.max(0, parent.width - warnIcon.implicitWidth - parent.spacing)
                anchors.verticalCenter: parent.verticalCenter
                text: card.summary
                textFormat: Text.PlainText
                wrapMode: Text.WordWrap
                color: Theme.text
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
            }
        }

        Column {
            id: extraSlot
            width: parent.width
            spacing: Theme.spacing
            visible: children.length > 0
        }

        Text {
            objectName: "commandPreviewStatus"
            width: parent.width
            visible: card.loading || card.unavailable
            text: card.loading ? I18n.t("security.preview_loading") : I18n.t("security.preview_unavailable")
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            color: card.unavailable ? Theme.statusBad : Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
        }

        Repeater {
            model: card.previewReady ? card.steps : []

            Column {
                id: step
                required property var modelData
                required property int index
                property bool detailsOpen: false
                readonly property bool isDbus: modelData.type === "dbus"
                width: column.width
                spacing: Theme.spacing / 2

                Heading {
                    width: parent.width
                    text: step.isDbus ? I18n.t("security.preview_dbus") : I18n.t("security.preview_command")
                }

                PreviewText {
                    visible: !step.isDbus
                    textName: "commandPreviewText"
                    value: step.isDbus ? "" : (step.modelData.command || "")
                }

                Column {
                    objectName: "dbusPreview"
                    width: parent.width
                    visible: step.isDbus
                    spacing: Theme.spacing / 4

                    Field { name: I18n.t("security.dbus_bus"); value: step.modelData.bus || ""; valueName: "dbusBus" }
                    Field { name: I18n.t("security.dbus_destination"); value: step.modelData.destination || ""; valueName: "dbusDestination" }
                    Field { name: I18n.t("security.dbus_path"); value: step.modelData.path || ""; valueName: "dbusPath" }
                    Field {
                        name: I18n.t("security.dbus_method")
                        value: step.isDbus ? step.modelData.interface + "." + step.modelData.method : ""
                        valueName: "dbusMethod"
                    }
                    Field { name: I18n.t("security.dbus_parameters"); value: step.modelData.parameters || ""; valueName: "dbusParameters" }
                    Field { name: I18n.t("security.dbus_signature"); value: step.modelData.signature || ""; valueName: "dbusSignature" }
                    Text {
                        width: parent.width
                        visible: Boolean(step.modelData.interactive)
                        text: I18n.t("security.dbus_polkit")
                        textFormat: Text.PlainText
                        wrapMode: Text.WordWrap
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.labelFontSize
                    }
                }

                IconButton {
                    objectName: "commandDetailsToggle"
                    label: I18n.t(step.detailsOpen ? "security.details_hide" : "security.details_show")
                    visible: step.isDbus ? Boolean(step.modelData.fallbackCommand) : Boolean(step.modelData.details)
                    onClicked: step.detailsOpen = !step.detailsOpen
                }

                // No gdbus on this system: say so instead of showing an invented path.
                Text {
                    objectName: "dbusFallbackMissing"
                    width: parent.width
                    visible: step.isDbus && step.modelData.fallbackAvailable === false
                    text: I18n.t("security.dbus_fallback_missing")
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                }

                Heading {
                    width: parent.width
                    visible: step.detailsOpen && step.isDbus
                    text: I18n.t("security.dbus_fallback")
                }

                PreviewText {
                    visible: step.detailsOpen
                    textName: "commandDetailsText"
                    value: step.isDbus ? (step.modelData.fallbackCommand || "") : (step.modelData.details || "")
                }

                // The details hide session values with "…" on purpose; it is said, not left to guess.
                Text {
                    objectName: "commandDetailsMasked"
                    width: parent.width
                    visible: step.detailsOpen && !step.isDbus && Boolean(step.modelData.detailsMasked)
                    text: I18n.t("security.details_masked")
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                }
            }
        }

        Text {
            objectName: "commandCopyNote"
            width: parent.width
            visible: card.previewReady && card.copyIsPartial
            text: I18n.t("security.copy_partial")
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
        }

        Item {
            width: parent.width
            implicitHeight: Math.max(copyButton.implicitHeight, confirmation.implicitHeight)

            IconButton {
                id: copyButton
                objectName: "commandCopy"
                anchors.left: parent.left
                anchors.verticalCenter: parent.verticalCenter
                visible: card.hasCommand
                icon: Icons.glyph("copy")
                label: I18n.t("security.copy")
                onClicked: card.copyCommand()
            }

            ConfirmationButtons {
                id: confirmation
                objectName: card.buttonsObjectName
                anchors.right: parent.right
                active: card.active
                extraStop: card.extraStop
                canConfirm: card.canConfirm && card.previewReady
                onCanceled: card.canceled()
                onConfirmed: card.confirmed()
            }
        }
    }
}
