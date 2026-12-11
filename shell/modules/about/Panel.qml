pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui
import "../../core/SwayKeys.js" as Sway

Item {
    id: panel

    required property var settings
    required property var screen
    required property var services

    // "menu", "system" o "shortcuts"
    property string view: "menu"

    property string heldModifier: ""
    readonly property int modifierMask: Qt.MetaModifier | Qt.ControlModifier | Qt.AltModifier | Qt.ShiftModifier
    readonly property var modifierBits: ({Mod4: Qt.MetaModifier, Control: Qt.ControlModifier,
                                           Mod1: Qt.AltModifier, Shift: Qt.ShiftModifier})

    KeybindingsService {
        id: keys
    }

    SystemInfoService {
        id: info

        configDir: keys.configDir
    }

    onViewChanged: {
        if (view === "shortcuts") keys.refresh();
        else keys.cancelEdit();
    }

    Connections {
        target: keys

        function onEditIndexChanged(): void {
            panel.heldModifier = "";
            if (keys.editIndex >= 0 || keys.pending !== null) {
                viewport.contentY = 0;
                if (keys.editIndex >= 0) panel.forceActiveFocus();
            }
        }
    }

    implicitWidth: Theme.menuWidth
    implicitHeight: Math.min(panel.screen ? panel.screen.height * Theme.menuMaxHeightRatio : Theme.menuFallbackHeight,
        contents.implicitHeight + 2 * Theme.spacing)

    Keys.onPressed: event => {
        if (event.key === Qt.Key_Escape) {
            event.accepted = true;
            if (event.isAutoRepeat) return;
            if (keys.editIndex >= 0 || keys.pending !== null)
                keys.cancelEdit();
            else if (panel.view !== "menu")
                panel.view = "menu";
            else
                event.accepted = false;
            return;
        }
        if (keys.editIndex < 0) return;
        event.accepted = true;
        if (event.isAutoRepeat) return;

        const mod = Sway.modifierFromQt(event.key);
        const mask = event.modifiers & panel.modifierMask;
        panel.heldModifier = mod && (mask & ~panel.modifierBits[mod]) === 0 ? mod : "";
        if (mod || mask !== 0) return;
        if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter)
            keys.confirmEdit();
        else
            keys.selectKey(event.key);
    }

    Keys.onReleased: event => {
        if (keys.editIndex < 0 || event.isAutoRepeat) return;
        const mod = Sway.modifierFromQt(event.key);
        if (!mod) return;
        event.accepted = true;
        if (panel.heldModifier === mod)
            keys.toggleModifier(mod);
        panel.heldModifier = "";
    }

    Flickable {
        id: viewport

        anchors.fill: parent
        anchors.margins: Theme.spacing
        clip: true
        contentHeight: contents.implicitHeight
        boundsBehavior: Flickable.StopAtBounds

        Column {
            id: contents

            width: parent.width
            spacing: Theme.spacing

            // Menú principal
            IconButton {
                visible: panel.view === "menu"
                width: contents.width
                icon: Icons.glyph("about")
                label: I18n.t("about.menu.system")
                onClicked: panel.view = "system"
            }

            IconButton {
                visible: panel.view === "menu"
                width: contents.width
                icon: Icons.glyph("keyboard")
                label: I18n.t("about.menu.keys")
                onClicked: panel.view = "shortcuts"
            }

            // Información del sistema
            IconButton {
                visible: panel.view === "system" && info.hasFastfetch
                width: contents.width
                icon: Icons.glyph("about")
                label: I18n.t("about.system.open")
                onClicked: info.open()
            }

            Repeater {
                model: panel.view === "system" && !info.hasFastfetch ? info.rows : []

                ListRow {
                    required property var modelData

                    width: contents.width
                    label: I18n.t(modelData.key)
                    detail: modelData.value
                }
            }

            Notice {
                visible: panel.view === "system" && !info.hasFastfetch
                width: contents.width
                text: I18n.t("about.system.fastfetch_package")
            }

            Notice {
                visible: panel.view === "shortcuts"
                width: contents.width
                text: keys.editIndex >= 0
                    ? I18n.t("about.keys.edit", {combo: Sway.displayCombo(keys.bindings[keys.editIndex].combo)})
                    : I18n.t("about.keys.hint")
            }

            Column {
                width: contents.width
                visible: panel.view === "shortcuts" && keys.editIndex >= 0
                spacing: Theme.spacing

                Row {
                    spacing: Theme.spacing

                    Repeater {
                        model: Sway.SWAY_EDITOR_MODS

                        IconButton {
                            required property string modelData

                            width: (contents.width - 3 * Theme.spacing) / 4
                            label: Sway.SWAY_DISPLAY_MODS[modelData] || modelData
                            highlighted: keys.draftModifiers.includes(modelData)
                            onClicked: {
                                keys.toggleModifier(modelData);
                                panel.forceActiveFocus();
                            }
                        }
                    }
                }

                ListRow {
                    width: contents.width
                    label: keys.draft || I18n.t("about.keys.choose_key")
                }

                Row {
                    spacing: Theme.spacing

                    IconButton {
                        label: I18n.t("about.keys.remove_last")
                        interactive: keys.draft !== ""
                        onClicked: {
                            keys.removeLast();
                            panel.forceActiveFocus();
                        }
                    }

                    IconButton {
                        label: I18n.t("common.confirm")
                        interactive: keys.canConfirm && keys.editable
                        onClicked: {
                            panel.forceActiveFocus();
                            keys.confirmEdit();
                        }
                    }

                    IconButton {
                        label: I18n.t("common.cancel")
                        onClicked: keys.cancelEdit()
                    }
                }
            }

            Notice {
                visible: panel.view === "shortcuts" && keys.messageKey !== ""
                width: contents.width
                text: Theme.plainText(I18n.t(keys.messageKey, keys.messageArgs), 256)
            }

            ConfirmationButtons {
                active: panel.view === "shortcuts" && keys.pending !== null
                canConfirm: !keys.busy
                onCanceled: keys.cancelEdit()
                onConfirmed: keys.confirmPending()
            }

            Repeater {
                model: panel.view === "shortcuts" ? keys.bindings : []

                IconButton {
                    id: shortcut

                    required property var modelData
                    required property int index

                    width: contents.width
                    label: Sway.displayCombo(modelData.combo)
                    description: Sway.bindingTitle(modelData, keys.variables)
                    interactive: !modelData.code && Sway.validMode(modelData.mode) && keys.editable && keys.pending === null
                    highlighted: index === keys.editIndex
                    onClicked: keys.beginEdit(index)
                }
            }

            IconButton {
                visible: panel.view !== "menu"
                width: contents.width
                icon: Icons.glyph("previous")
                label: I18n.t("about.back")
                onClicked: panel.view = "menu"
            }
        }
    }
    component Notice: Text {
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.bodyFontSize
    }
}
